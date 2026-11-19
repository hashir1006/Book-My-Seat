"""
movies/management/commands/test_ticket_email.py
Diagnostic tool to verify Brevo SMTP connectivity, authenticate, and send test ticket emails safely.
"""

from django.core.management.base import BaseCommand
from django.core.mail import get_connection, EmailMultiAlternatives
from django.conf import settings
from django.utils import timezone
import socket


class Command(BaseCommand):
    help = (
        "Diagnose and test Brevo SMTP connectivity, credentials, and send test ticket confirmation emails "
        "without generating dummy bookings or modifying payment states."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--to',
            dest='recipient',
            type=str,
            help='Recipient email address to deliver the diagnostic test message to.',
        )
        parser.add_argument(
            '--from-email',
            dest='from_email',
            type=str,
            default=None,
            help='Optional custom sender email address (must be a verified sender in Brevo). Defaults to DEFAULT_FROM_EMAIL.',
        )
        parser.add_argument(
            '--check-only',
            action='store_true',
            help='Perform configuration inspection and SMTP handshake without sending an email message.',
        )
        parser.add_argument(
            '--booking-ref',
            dest='booking_ref',
            type=str,
            help='Optional reference of an existing booking to test real ticket PDF rendering and email dispatch.',
        )
        parser.add_argument(
            '--attach-sample-pdf',
            action='store_true',
            help='Attach a sample PDF generated from an existing confirmed booking without modifying database state.',
        )

    def mask_string(self, val):
        if not val or 'placeholder' in val.lower():
            return '[Not Configured / Placeholder]'
        if '@' in val:
            parts = val.split('@')
            user_part = parts[0]
            masked_user = (user_part[:2] + '***') if len(user_part) > 2 else '***'
            return f"{masked_user}@{parts[1]}"
        return f"{val[:2]}***{val[-2:]}" if len(val) > 4 else '***'

    def handle(self, *args, **options):
        recipient = options.get('recipient')
        from_email_opt = options.get('from_email')
        check_only = options.get('check_only', False)
        booking_ref = options.get('booking_ref')
        attach_sample_pdf = options.get('attach_sample_pdf', False)

        self.stdout.write("=" * 68)
        self.stdout.write(self.style.MIGRATE_HEADING("BOOKMYSEAT: Brevo SMTP Configuration & Diagnostic Inspector"))
        self.stdout.write("=" * 68)

        # 1. Display Configuration (NEVER printing secrets)
        backend = getattr(settings, 'EMAIL_BACKEND', '')
        host = getattr(settings, 'EMAIL_HOST', '')
        port = getattr(settings, 'EMAIL_PORT', 587)
        use_tls = getattr(settings, 'EMAIL_USE_TLS', False)
        use_ssl = getattr(settings, 'EMAIL_USE_SSL', False)
        host_user = getattr(settings, 'EMAIL_HOST_USER', '')
        has_password = bool(getattr(settings, 'EMAIL_HOST_PASSWORD', ''))
        is_placeholder_pass = 'placeholder' in getattr(settings, 'EMAIL_HOST_PASSWORD', '').lower()
        default_from = from_email_opt or getattr(settings, 'DEFAULT_FROM_EMAIL', '')
        site_url = getattr(settings, 'SITE_URL', '')

        self.stdout.write(f"Email Backend:       {backend}")
        self.stdout.write(f"SMTP Host:           {host}")
        self.stdout.write(f"SMTP Port:           {port}")
        self.stdout.write(f"Security:            {'STARTTLS (EMAIL_USE_TLS=True)' if use_tls else ('SSL (EMAIL_USE_SSL=True)' if use_ssl else 'Plain/Unencrypted')}")
        self.stdout.write(f"Host User:           {self.mask_string(host_user)}")
        self.stdout.write(f"Host Password:       {'[Configured]' if (has_password and not is_placeholder_pass) else '[Missing or Placeholder]'}")
        self.stdout.write(f"Sender From:         {default_from}")
        self.stdout.write(f"Site URL:            {site_url or '[Not Configured]'}")
        self.stdout.write("-" * 68)

        # 2. Check if using console backend
        if 'console.EmailBackend' in backend:
            self.stdout.write(self.style.WARNING("NOTICE: EMAIL_BACKEND is set to ConsoleEmailBackend. Messages will print to console, not send via network."))
            if not check_only and recipient:
                self.stdout.write(f"Simulating email dispatch to {recipient} via Console backend...")
                from django.core.mail import send_mail
                send_mail(
                    subject="[BookMySeat] Console Email Backend Diagnostic",
                    message="Diagnostic test email from BookMySeat console backend.",
                    from_email=default_from,
                    recipient_list=[recipient],
                    fail_silently=False
                )
                self.stdout.write(self.style.SUCCESS("[OK] Output written to console successfully."))
            return

        # 3. Basic pre-connection sanity
        if is_placeholder_pass or not has_password or not host_user or 'placeholder' in host_user.lower():
            self.stdout.write(self.style.ERROR("ABORTED: Brevo SMTP credentials in .env are missing or set to placeholder values."))
            self.stdout.write("Please configure real Brevo credentials in .env:\n"
                              "  EMAIL_HOST_USER=<your-brevo-login-email>\n"
                              "  EMAIL_HOST_PASSWORD=<your-brevo-smtp-key>\n")
            return

        # 4. Attempt SMTP Handshake
        self.stdout.write(f"Connecting to {host}:{port} via {'TLS' if use_tls else ('SSL' if use_ssl else 'plain')}...")
        connection = get_connection(fail_silently=False)
        try:
            connection.open()
            self.stdout.write(self.style.SUCCESS(f"[OK] Successfully connected and authenticated SMTP session with {host}:{port}!"))
        except (socket.error, OSError) as sock_err:
            self.stdout.write(self.style.ERROR(f"[FAIL] Network connection to {host}:{port} failed: {sock_err}"))
            return
        except Exception as auth_err:
            self.stdout.write(self.style.ERROR(f"[FAIL] SMTP Authentication failed: {auth_err}"))
            self.stdout.write("Double-check your Brevo SMTP login email and API/SMTP master key.")
            return

        # If check-only, close and exit
        if check_only or not recipient:
            connection.close()
            if not recipient:
                self.stdout.write("\n(To deliver an actual test email, specify: --to recipient@example.com)")
            return

        # 5. Send Real Test Email
        try:
            from movies.models import Booking
            from movies.tickets import generate_ticket_pdf

            target_booking = None
            if booking_ref:
                target_booking = Booking.objects.filter(booking_reference=booking_ref).select_related('movie', 'theater', 'user', 'payment').first()
                if not target_booking:
                    self.stdout.write(self.style.ERROR(f"Booking reference '{booking_ref}' was not found in database."))
                    connection.close()
                    return
            elif attach_sample_pdf:
                target_booking = Booking.objects.filter(status=Booking.STATUS_CONFIRMED).select_related('movie', 'theater', 'user', 'payment').first()

            if target_booking:
                ref = target_booking.booking_reference or f"BMS-{target_booking.id}"
                self.stdout.write(f"Generating authentic PDF ticket for existing confirmed Booking Ref: {ref}...")
                pdf_bytes = generate_ticket_pdf(target_booking)
                verif_url = target_booking.get_verification_url()

                subject = f"[BookMySeat] Live Brevo SMTP Ticket Test: {target_booking.movie.name} [{ref}]"
                now_str = timezone.now().strftime("%Y-%m-%d %H:%M:%S UTC")
                body = (
                    f"Hi {target_booking.user.username},\n\n"
                    f"This is an official Brevo SMTP transactional email test from BookMySeat.\n"
                    f"Timestamp: {now_str}\n"
                    f"Movie: {target_booking.movie.name}\n"
                    f"Theater: {target_booking.theater.name}, {target_booking.theater.city}\n"
                    f"Booking Reference: {ref}\n"
                    f"Verification URL: {verif_url}\n\n"
                    f"The authentic PDF ticket pass has been attached to this message.\n"
                    f"Please confirm receipt and verify that the attached PDF opens cleanly."
                )

                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=body,
                    from_email=default_from,
                    to=[recipient],
                    connection=connection
                )
                msg.attach(f"BookMySeat_Ticket_{ref}.pdf", pdf_bytes, "application/pdf")
                msg.send(fail_silently=False)

                self.stdout.write(self.style.SUCCESS(f"[OK] Live ticket email with attached PDF successfully accepted by Brevo SMTP for transmission to: {recipient}"))
                self.stdout.write(f"  Attached PDF Name: BookMySeat_Ticket_{ref}.pdf ({len(pdf_bytes)} bytes)")
                self.stdout.write(f"  Verification URL embedded: {verif_url}")

            else:
                # Diagnostic probe email without attachment
                subject = "[BookMySeat] Brevo SMTP Connection Verification Test"
                now_str = timezone.now().strftime("%Y-%m-%d %H:%M:%S UTC")
                body = (
                    f"BookMySeat Diagnostic Delivery\n"
                    f"===============================\n\n"
                    f"Timestamp: {now_str}\n"
                    f"Host: {host}:{port}\n"
                    f"Security: {'STARTTLS' if use_tls else 'SSL'}\n"
                    f"Status: Authenticated & Delivered\n\n"
                    f"This confirms your Brevo SMTP transactional mail pipeline is operational!"
                )

                msg = EmailMultiAlternatives(
                    subject=subject,
                    body=body,
                    from_email=default_from,
                    to=[recipient],
                    connection=connection
                )
                msg.send(fail_silently=False)

                self.stdout.write(self.style.SUCCESS(f"[OK] Diagnostic email accepted by Brevo SMTP for transmission to: {recipient}"))

            self.stdout.write("-" * 68)
            self.stdout.write("NOTE: Message was accepted by smtp-relay.brevo.com for delivery.")
            self.stdout.write(f"Recipient: {recipient}")
            self.stdout.write("Please check the recipient inbox (and Spam/Junk folder) to confirm end-to-end receipt.")

        except Exception as send_err:
            self.stdout.write(self.style.ERROR(f"[FAIL] Failed to transmit message through Brevo SMTP: {send_err}"))
        finally:
            connection.close()
