"""
users/emails.py
Email generation, delivery, and audit logging service for BookMySeat customer OTP verification.
Supports direct Brevo SMTP delivery, Celery queueing with fallbacks, and durable delivery logging.
"""

import logging
import email.utils
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone
from .models import OtpDeliveryLog

logger = logging.getLogger(__name__)


def perform_otp_email_delivery(user, otp):
    """
    Directly renders and transmits the verification OTP email through the configured
    email backend (Brevo SMTP in staging/production, LocMem in automated tests).
    Logs the result to OtpDeliveryLog and returns (success: bool, error_message: str | None).
    """
    if not user or not user.email:
        err = f"User {getattr(user, 'username', 'unknown')} has no valid email address."
        logger.warning(err)
        return False, err

    subject = "BookMySeat Verification Code"
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'BookMySeat <noreply@bookmyseat.com>')
    recipient_email = user.email.strip()

    context = {
        'user': user,
        'user_display_name': user.get_full_name() or user.username,
        'otp': otp,
        'expiry_minutes': 5,
        'site_url': getattr(settings, 'SITE_URL', 'http://127.0.0.1:8000'),
    }

    try:
        html_content = render_to_string('emails/email_verification_otp.html', context)
        text_content = render_to_string('emails/email_verification_otp.txt', context)

        # Transactional verification headers to maximize inbox placement
        headers = {
            'X-Entity-Ref-ID': f"otp-{user.id}-{int(timezone.now().timestamp())}",
            'Auto-Submitted': 'auto-generated',
            'X-Auto-Response-Suppress': 'All',
        }

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=from_email,
            to=[recipient_email],
            headers=headers,
        )
        msg.attach_alternative(html_content, "text/html")
        msg.send(fail_silently=False)

        # Record successful gateway delivery
        OtpDeliveryLog.objects.create(
            user=user,
            recipient_email=recipient_email,
            status=OtpDeliveryLog.STATUS_SENT,
            sent_at=timezone.now(),
        )
        logger.info(f"Verification OTP email dispatched successfully to {recipient_email} for patron {user.id}.")
        return True, None

    except Exception as exc:
        err_msg = str(exc)
        OtpDeliveryLog.objects.create(
            user=user,
            recipient_email=recipient_email,
            status=OtpDeliveryLog.STATUS_FAILED,
            error_message=err_msg,
        )
        logger.error(f"Failed to deliver verification OTP to {recipient_email} for patron {user.id}: {err_msg}")
        return False, err_msg


def send_verification_otp_email(user, otp, async_dispatch=False):
    """
    Dispatches OTP verification email with optional Celery task delegation.
    Falls back safely to local synchronous delivery if the Celery/Redis broker is offline.
    """
    if async_dispatch and not getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False):
        try:
            from .tasks import send_verification_otp_email_task
            send_verification_otp_email_task.apply_async(args=[user.id, otp], expires=120)
            logger.info(f"Queued Celery OTP email task for user {user.id}.")
            return True, None
        except Exception as queue_exc:
            logger.warning(f"Celery queueing failed ({queue_exc}), falling back to direct delivery.")

    # Direct synchronous delivery (reliable for local dev, console, or direct SMTP)
    return perform_otp_email_delivery(user, otp)
