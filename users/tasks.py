"""
users/tasks.py
Celery background tasks for asynchronous OTP email delivery with bounded retries.
"""

import logging
from celery import shared_task
from celery.exceptions import MaxRetriesExceededError
from django.utils import timezone
from .models import OtpDeliveryLog

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=10,
    retry_backoff=True,
    retry_backoff_max=120,
    retry_jitter=True
)
def send_verification_otp_email_task(self, user_id, otp):
    """
    Asynchronous Celery task delivering OTP emails via Brevo SMTP.
    Enforces bounded retries on transient errors while halting immediately on permanent errors.
    """
    from django.contrib.auth.models import User
    from .emails import perform_otp_email_delivery

    try:
        user = User.objects.filter(id=user_id).first()
        if not user:
            logger.error(f"Cannot deliver OTP: user {user_id} not found.")
            return False

        logger.info(f"Executing send_verification_otp_email_task for user {user.id} (Attempt {self.request.retries + 1}/3)")
        success, error_msg = perform_otp_email_delivery(user, otp)
        return success
    except Exception as exc:
        import smtplib
        is_permanent = False
        if isinstance(exc, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused)):
            is_permanent = True
        elif hasattr(exc, 'smtp_code') and str(exc.smtp_code).startswith('5'):
            is_permanent = True

        if is_permanent:
            logger.error(f"Permanent SMTP failure for user {user_id}: {exc}. Halting retries.")
            OtpDeliveryLog.objects.create(
                user_id=user_id,
                recipient_email="unknown",
                status=OtpDeliveryLog.STATUS_FAILED,
                error_message=f"Permanent SMTP rejection: {str(exc)}",
                sent_at=timezone.now()
            )
            return False

        try:
            countdown = min(2 ** self.request.retries * 10, 120)
            raise self.retry(exc=exc, countdown=countdown)
        except MaxRetriesExceededError:
            logger.error(f"Max retries exceeded for OTP email user {user_id}: {exc}")
            return False
