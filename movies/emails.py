"""
movies/emails.py
Email generation, template rendering, and delivery service for confirmed ticket bookings.
Supports Celery task queue integration, idempotent logging, and graceful fallbacks.
"""

import logging
import threading
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone

from .models import Booking, TicketDeliveryLog, PaymentTransaction
from .tickets import generate_ticket_pdf

logger = logging.getLogger(__name__)


def trigger_ticket_email_dispatch(booking_reference):
    """
    Decoupled trigger that schedules asynchronous email processing.
    Attempts Celery task dispatch first; if broker is offline or eager, falls back safely.
    """
    if not booking_reference:
        return

    try:
        from .tasks import send_ticket_email_task
        # If running in unit tests or CELERY_TASK_ALWAYS_EAGER is enabled
        if getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False):
            send_ticket_email_task(booking_reference)
            return

        # Attempt asynchronous task dispatch
        result = send_ticket_email_task.delay(booking_reference)
        logger.info(f"Queued Celery ticket email task {result.id} for ref {booking_reference}")
    except Exception as exc:
        logger.warning(f"Celery worker/broker unavailable ({exc}). Falling back to threaded async dispatch.")
        # Background thread fallback so HTTP request/transaction confirmation never blocks
        threading.Thread(
            target=send_ticket_confirmation_email,
            args=(booking_reference,),
            daemon=True
        ).start()


def send_ticket_confirmation_email(booking_reference, request=None):
    """
    Renders and sends a ticket confirmation email with the PDF ticket attached.
    Enforces idempotency, authoritative status re-checking, and delivery logging.
    """
    if not booking_reference:
        return False

    booking = Booking.objects.filter(
        booking_reference=booking_reference
    ).select_related('user', 'movie', 'theater', 'payment').first()

    if not booking:
        logger.warning(f"Cannot send ticket email: Booking ref {booking_reference} not found.")
        return False

    user = booking.user
    recipient_email = user.email or f"{user.username}@example.com"
    idempotency_key = f"ticket_email_{booking_reference}"

    # 1. Idempotency Check via TicketDeliveryLog
    delivery_log, created = TicketDeliveryLog.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={
            'booking_reference': booking_reference,
            'recipient_email': recipient_email,
            'status': TicketDeliveryLog.STATUS_PENDING,
        }
    )

    if not created and delivery_log.status == TicketDeliveryLog.STATUS_SENT:
        logger.info(f"Ticket email for {booking_reference} already sent. Skipping duplicate send.")
        return True

    # 2. Authoritative Status Re-check:
    # If the booking was cancelled or refunded before task execution, do NOT send a valid ticket
    if booking.status == Booking.STATUS_CANCELLED or (booking.payment and booking.payment.status == PaymentTransaction.STATUS_REFUNDED):
        delivery_log.status = TicketDeliveryLog.STATUS_CANCELLED
        delivery_log.error_message = "Booking was cancelled prior to email dispatch."
        delivery_log.save(update_fields=['status', 'error_message'])
        logger.info(f"Booking {booking_reference} is cancelled/refunded. Ticket email suppressed.")
        return False

    delivery_log.attempts += 1
    delivery_log.last_attempt_at = timezone.now()
    delivery_log.save(update_fields=['attempts', 'last_attempt_at'])

    try:
        # 3. Collect related seats and details
        related_bookings = list(
            Booking.objects.filter(booking_reference=booking_reference).select_related('seat')
        )
        seat_numbers = [b.seat.seat_number for b in related_bookings]
        seat_str = ", ".join(seat_numbers) if seat_numbers else booking.seat.seat_number
        ticket_count = len(related_bookings)

        # 4. Generate PDF ticket
        pdf_bytes = generate_ticket_pdf(booking, request=request)

        # 5. Build Email Content
        subject = f"Your BookMySeat Ticket Confirmation: {booking.movie.name} [{booking_reference}]"
        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'BookMySeat <tickets@bookmyseat.local>')

        context = {
            'booking': booking,
            'user': user,
            'movie': booking.movie,
            'theater': booking.theater,
            'seat_str': seat_str,
            'ticket_count': ticket_count,
            'amount': booking.payment.amount if booking.payment else 'Paid',
            'booking_reference': booking_reference,
            'gateway_ref': booking.payment.gateway_payment_id if booking.payment else 'VERIFIED',
            'verification_url': booking.get_verification_url(request=request),
        }

        html_body = render_to_string('emails/ticket_confirmation.html', context)
        text_body = render_to_string('emails/ticket_confirmation.txt', context)

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=from_email,
            to=[recipient_email]
        )
        msg.attach_alternative(html_body, "text/html")

        # Attach PDF
        filename = f"BookMySeat_Ticket_{booking_reference}.pdf"
        msg.attach(filename, pdf_bytes, "application/pdf")

        msg.send(fail_silently=False)

        # 6. Mark Delivery Successful
        delivery_log.status = TicketDeliveryLog.STATUS_SENT
        delivery_log.sent_at = timezone.now()
        delivery_log.error_message = None
        delivery_log.save(update_fields=['status', 'sent_at', 'error_message'])
        logger.info(f"Ticket email successfully sent to {recipient_email} for booking {booking_reference}")
        return True

    except Exception as exc:
        delivery_log.status = TicketDeliveryLog.STATUS_FAILED
        delivery_log.error_message = str(exc)
        delivery_log.save(update_fields=['status', 'error_message'])
        logger.error(f"Failed to deliver ticket email for {booking_reference}: {exc}")
        raise exc
