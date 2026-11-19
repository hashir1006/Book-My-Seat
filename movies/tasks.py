"""
movies/tasks.py
Celery background tasks for asynchronous ticket email processing with bounded retries.
"""

import logging
from celery import shared_task
from celery.exceptions import MaxRetriesExceededError

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=5,
    default_retry_delay=15,
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True
)
def send_ticket_email_task(self, booking_reference, force=False):
    """
    Asynchronous task to generate and deliver ticket confirmation emails with PDF attachments.
    Enforces bounded retries (up to 5 attempts with exponential backoff and jitter)
    on transient SMTP/network failures, while halting immediately on permanent errors.
    """
    import smtplib
    from .emails import send_ticket_confirmation_email
    from .models import TicketDeliveryLog

    try:
        logger.info(f"Executing send_ticket_email_task for reference: {booking_reference} (Attempt {self.request.retries + 1}/5)")
        success = send_ticket_confirmation_email(booking_reference, force=force)
        return success
    except Exception as exc:
        # Distinguish permanent SMTP errors (5xx client errors, syntax errors, invalid addresses)
        is_permanent = False
        if isinstance(exc, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused)):
            is_permanent = True
        elif hasattr(exc, 'smtp_code') and str(exc.smtp_code).startswith('5'):
            is_permanent = True
        elif hasattr(exc, 'args') and any(isinstance(a, int) and 500 <= a < 600 for a in exc.args):
            is_permanent = True

        if is_permanent:
            logger.error(f"Permanent SMTP rejection for {booking_reference}: {exc}. Halting retries.")
            idempotency_key = f"ticket_email_{booking_reference}"
            TicketDeliveryLog.objects.update_or_create(
                idempotency_key=idempotency_key,
                defaults={
                    'booking_reference': booking_reference,
                    'status': TicketDeliveryLog.STATUS_FAILED,
                    'error_message': f"Permanent SMTP failure (no retry): {str(exc)}"
                }
            )
            return False

        logger.warning(
            f"Transient error in send_ticket_email_task for {booking_reference}: {exc}. "
            f"Retrying (attempt {self.request.retries + 1}/5)..."
        )
        try:
            # Exponential backoff countdown: 15s, 30s, 60s, 120s, 240s
            countdown = min(2 ** self.request.retries * 15, 300)
            raise self.retry(exc=exc, countdown=countdown)
        except MaxRetriesExceededError:
            logger.error(f"Max retries exceeded for ticket email {booking_reference}. Marking as failed in delivery log.")
            TicketDeliveryLog.objects.filter(booking_reference=booking_reference).update(
                status=TicketDeliveryLog.STATUS_FAILED,
                error_message=f"Max retries exceeded: {str(exc)}"
            )
            return False


@shared_task
def retry_undelivered_ticket_emails_task():
    """
    Automated background worker task to sweep and retry any ticket emails that previously failed
    or remained in pending state due to mail server outages or network disconnects.
    """
    from .models import TicketDeliveryLog
    failed_logs = TicketDeliveryLog.objects.filter(
        status__in=[TicketDeliveryLog.STATUS_FAILED, TicketDeliveryLog.STATUS_PENDING],
        attempts__lt=5
    ).order_by('last_attempt_at')[:50]

    retried_count = 0
    for log in failed_logs:
        send_ticket_email_task.delay(log.booking_reference)
        retried_count += 1

    logger.info(f"Retried {retried_count} undelivered ticket emails.")
    return retried_count
