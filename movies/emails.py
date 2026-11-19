"""
movies/emails.py
Email generation, template rendering, and delivery service for confirmed ticket bookings.
Supports Celery task queue integration, idempotent logging, and graceful fallbacks.
"""

import logging
import threading
import os
import io
import email.utils
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.image import MIMEImage
from email.mime.application import MIMEApplication
from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.utils import timezone

from .models import Booking, TicketDeliveryLog, PaymentTransaction
from .tickets import generate_ticket_pdf, generate_ticket_qr_image_bytes

logger = logging.getLogger(__name__)


class RelatedEmailMessage(EmailMessage):
    """
    RFC 2387-compliant email message with proper multipart/related wrapping for
    CID inline images, and multipart/mixed wrapping for attachments (PDF ticket).
    This guarantees that webmail clients (specifically Gmail) display inline
    CID images properly without broken image placeholders.
    """
    def __init__(self, subject, body_text, body_html, from_email, to, inline_images=None, attachments=None):
        super().__init__(subject=subject, from_email=from_email, to=to, attachments=attachments)
        self.body_text = body_text
        self.body_html = body_html
        self.inline_images = inline_images or []
        self.extra_attachments = attachments or []

    def message(self, policy=None, **kwargs):
        root = MIMEMultipart('mixed')
        if policy is not None:
            root.policy = policy
        root['Subject'] = self.subject
        root['From'] = self.from_email
        root['To'] = ', '.join(self.to)
        root['Date'] = email.utils.formatdate(localtime=True)
        root['Message-ID'] = email.utils.make_msgid(domain='bookmyseat.local')

        for name, value in self.extra_headers.items():
            root[name] = value

        # The HTML part with its related inline images (CID)
        related = MIMEMultipart('related')

        # Alternative plain text and HTML bodies
        alt = MIMEMultipart('alternative')
        alt.attach(MIMEText(self.body_text, 'plain', 'utf-8'))
        alt.attach(MIMEText(self.body_html, 'html', 'utf-8'))
        related.attach(alt)

        # Add inline images directly into multipart/related
        for img_part in self.inline_images:
            related.attach(img_part)

        root.attach(related)

        # Add PDF attachments to the outer multipart/mixed
        for filename, content, mimetype in self.extra_attachments:
            maintype, subtype = mimetype.split('/', 1)
            att = MIMEApplication(content, _subtype=subtype)
            att.add_header('Content-Disposition', 'attachment', filename=filename)
            root.attach(att)

        return root


def trigger_ticket_email_dispatch(booking_reference):
    """
    Decoupled trigger that schedules asynchronous email processing via Celery.
    Submits send_ticket_email_task to Redis queue without blocking transaction commit.
    If Celery/Redis broker is unavailable, durable failure is logged to TicketDeliveryLog
    for automated recovery via retry_undelivered_ticket_emails_task.
    """
    if not booking_reference:
        return

    try:
        from .tasks import send_ticket_email_task
        # If running in unit tests or CELERY_TASK_ALWAYS_EAGER is enabled
        if getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', False):
            send_ticket_email_task(booking_reference)
            return

        # Attempt asynchronous task dispatch to Celery (fail-fast without blocking request thread)
        result = send_ticket_email_task.apply_async(
            args=[booking_reference],
            retry=False,
            expires=60
        )
        logger.info(f"Queued Celery ticket email task {result.id} for ref {booking_reference}")
    except Exception as exc:
        logger.error(f"Celery worker/broker unavailable for {booking_reference} ({exc}).")

        # Record dispatch failure in TicketDeliveryLog for durable recovery
        try:
            booking = Booking.objects.filter(booking_reference=booking_reference).select_related('user').first()
            recipient_email = (booking.user.email or f"{booking.user.username}@example.com") if booking else "unknown"
            idempotency_key = f"ticket_email_{booking_reference}"
            TicketDeliveryLog.objects.update_or_create(
                idempotency_key=idempotency_key,
                defaults={
                    'booking_reference': booking_reference,
                    'recipient_email': recipient_email,
                    'status': TicketDeliveryLog.STATUS_FAILED,
                    'error_message': f"Broker dispatch failed: {str(exc)}",
                    'last_attempt_at': timezone.now(),
                }
            )
        except Exception as log_err:
            logger.error(f"Failed to record delivery log dispatch failure: {log_err}")

        # In development mode only, provide non-blocking thread fallback so local dev flows do not halt
        if getattr(settings, 'DEBUG', False):
            logger.warning("Development mode active: running local threaded fallback for ticket email.")
            threading.Thread(
                target=send_ticket_confirmation_email,
                args=(booking_reference,),
                daemon=True
            ).start()


def send_ticket_confirmation_email(booking_reference, request=None, force=False):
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

    if not created and delivery_log.status == TicketDeliveryLog.STATUS_SENT and not force:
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

        # 5. Build Comprehensive Ticket Presentation Context
        mins = booking.movie.duration_minutes or 120
        hours = mins // 60
        rem_mins = mins % 60
        duration_formatted = f"{hours}h {rem_mins}m" if rem_mins else f"{hours}h"

        genres = [g.name for g in booking.movie.genres.all()[:2]]
        genres_formatted = " • ".join(genres) if genres else "Cinema Feature"

        languages = [l.name for l in booking.movie.languages.all()[:2]]
        languages_formatted = ", ".join(languages) if languages else "Standard"

        first_screen = booking.theater.screens.first() if hasattr(booking.theater, 'screens') and booking.theater.screens.exists() else None
        screen_name = first_screen.name if first_screen else "Screen 1 (Main Hall)"

        show_time = booking.theater.time
        if timezone.is_naive(show_time):
            show_time = timezone.make_aware(show_time)
        show_date_str = show_time.strftime("%a, %d %b %Y")
        show_time_str = show_time.strftime("%I:%M %p")

        if booking.payment:
            pay_id = booking.payment.gateway_payment_id or f"PAY_{str(booking.payment.id)[:10].upper()}"
            amt_num = booking.payment.amount
            amount_formatted = f"{int(amt_num):,}" if amt_num == int(amt_num) else f"{amt_num:,.2f}"
        else:
            pay_id = f"PAY_{booking.id:08d}"
            amount_formatted = "250"

        booked_at_time = booking.booked_at or timezone.now()
        booked_at_formatted = booked_at_time.strftime("%d %b %Y, %I:%M %p")

        # Scannable Ticket QR Code Bytes & MIMEImage
        import base64
        import os
        from email.mime.image import MIMEImage
        from .tickets import generate_ticket_qr_image_bytes

        verification_url = booking.get_verification_url(request=request)
        qr_buf = generate_ticket_qr_image_bytes(verification_url)
        qr_bytes = qr_buf.getvalue()

        # Movie Poster Check & MIMEImage
        has_poster = False
        poster_mime = None
        if booking.movie.image:
            try:
                poster_path = booking.movie.image.path
                if os.path.exists(poster_path):
                    with open(poster_path, 'rb') as pf:
                        poster_data = pf.read()
                        ext = os.path.splitext(poster_path)[1].lower().replace('.', '')
                        subtype = 'jpeg' if ext in ('jpg', 'jpeg') else ('png' if ext == 'png' else 'octet-stream')
                        poster_mime = MIMEImage(poster_data, _subtype=subtype)
                        poster_mime.add_header('Content-ID', '<movie_poster>')
                        poster_mime.add_header('Content-Disposition', 'inline', filename=f'poster.{ext}')
                        has_poster = True
            except Exception as pe:
                logger.warning(f"Could not load movie poster for inline attachment: {pe}")

        subject = f"Your BookMySeat Ticket Confirmation: {booking.movie.name} [{booking_reference}]"
        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'BookMySeat <tickets@bookmyseat.local>')

        context = {
            'booking': booking,
            'user': user,
            'movie': booking.movie,
            'theater': booking.theater,
            'seat_str': seat_str,
            'ticket_count': ticket_count,
            'amount': amount_formatted,
            'booking_reference': booking_reference,
            'gateway_ref': pay_id,
            'duration_formatted': duration_formatted,
            'genres_formatted': genres_formatted,
            'languages_formatted': languages_formatted,
            'screen_name': screen_name,
            'show_date_str': show_date_str,
            'show_time_str': show_time_str,
            'booked_at_formatted': booked_at_formatted,
            'has_poster': has_poster,
        }

        html_body = render_to_string('emails/ticket_confirmation.html', context)
        text_body = render_to_string('emails/ticket_confirmation.txt', context)

        # Build inline images for multipart/related container
        qr_mime = MIMEImage(qr_bytes, _subtype='png')
        qr_mime.add_header('Content-ID', '<ticket_qr>')
        qr_mime.add_header('Content-Disposition', 'inline', filename='ticket_qr.png')

        inline_images = [qr_mime]
        if has_poster and poster_mime:
            inline_images.append(poster_mime)

        # PDF admission pass attachment
        filename = f"BookMySeat_Ticket_{booking_reference}.pdf"
        attachments = [(filename, pdf_bytes, "application/pdf")]

        # Dispatch via RelatedEmailMessage (RFC 2387 compliant)
        msg = RelatedEmailMessage(
            subject=subject,
            body_text=text_body,
            body_html=html_body,
            from_email=from_email,
            to=[recipient_email],
            inline_images=inline_images,
            attachments=attachments
        )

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
