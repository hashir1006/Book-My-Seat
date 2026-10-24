"""
movies/tasks.py
Celery background tasks for asynchronous ticket email processing with bounded retries.
"""

import logging
from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def send_ticket_email_task(self, booking_reference):
    """
    Asynchronous task to generate and deliver ticket confirmation emails with PDF attachments.
    Enforces bounded retries (3 attempts) on transient SMTP/network failures.
    """
    from .emails import send_ticket_confirmation_email
    try:
        logger.info(f"Executing send_ticket_email_task for reference: {booking_reference}")
        success = send_ticket_confirmation_email(booking_reference)
        return success
    except Exception as exc:
        logger.warning(f"Transient error in send_ticket_email_task for {booking_reference}: {exc}. Retrying...")
        raise self.retry(exc=exc)
