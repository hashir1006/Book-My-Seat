# TASK 6 IMPLEMENTATION PLAN: PDF TICKET GENERATION AND EMAIL DELIVERY

## 1. Architectural Overview & Objectives
Task 6 is the final milestone of the BookMySeat Django platform. It implements an end-to-end, enterprise-grade ticket generation, cryptographic QR code verification, and asynchronous email delivery pipeline:
1. **ReportLab PDF Ticket Engine:** Polished, cinema-grade PDF tickets with high-resolution layout, BookMySeat visual identity, movie details, theater auditoriums, show dates & timezone-formatted times, seat allocations, payment references, price breakdowns, and explicit CANCELLED/REFUNDED watermarks for revoked bookings.
2. **Cryptographic QR Verification Endpoint:** High-entropy, collision-resistant token (`secrets.token_urlsafe(32)`) embedded in a QR code linking to an authenticated or public read-only server verification route (`/movies/tickets/verify/<token>/`). The endpoint distinguishes between `VALID`, `CANCELLED`, `REFUNDED`, and `INVALID` tickets without exposing private customer data.
3. **Authorized Ticket Downloads:** Secure user-authorized downloads integrated into User Profile booking history and Payment Confirmation receipts. Strict ownership validation (`request.user == booking.user` or `request.user.is_staff`) prevents unauthorized ticket access (IDOR protection).
4. **Asynchronous Email Pipeline (Celery + Outbox Pattern):**
   - Background delivery via Celery worker (`movies.tasks.send_ticket_confirmation_email_task`) with Redis broker.
   - Decoupled from HTTP requests via `transaction.on_commit()`.
   - `TicketDeliveryLog` outbox table enforcing idempotency (prevents duplicate emails on gateway webhook replays), tracking retry attempts (capped at 3 with exponential backoff), recording error messages, and halting dispatch if a booking is cancelled before the task executes.
   - Dual-format emails (responsive HTML + plain text fallback) with the generated PDF ticket attached.
   - Graceful fallback in environments where Celery or external SMTP is not active, ensuring checkout flow never blocks or crashes.

---

## 2. Component Design & Schema Extensions

### 2.1 Model Extensions (`movies/models.py`)
1. **`Booking` Model:**
   - Add `ticket_token = models.CharField(max_length=64, unique=True, null=True, blank=True, db_index=True)`: High-entropy verification token.
   - Helper methods:
     - `ensure_ticket_token()`: Generates collision-resistant token if missing.
     - `get_verification_url(request=None)`: Constructs absolute or relative verification URL.
2. **`TicketDeliveryLog` Model:**
   - Tracks every email dispatch attempt:
     - `booking_reference = models.CharField(max_length=64, db_index=True)`
     - `recipient_email = models.EmailField()`
     - `idempotency_key = models.CharField(max_length=120, unique=True, db_index=True)`
     - `status = models.CharField(choices=['PENDING', 'SENT', 'FAILED', 'CANCELLED'], default='PENDING', db_index=True)`
     - `attempts = models.PositiveIntegerField(default=0)`
     - `max_retries = models.PositiveIntegerField(default=3)`
     - `last_attempt_at = models.DateTimeField(null=True, blank=True)`
     - `sent_at = models.DateTimeField(null=True, blank=True)`
     - `error_message = models.TextField(blank=True, null=True)`
     - `created_at = models.DateTimeField(auto_now_add=True)`

### 2.2 Dedicated Ticket Generation Service (`movies/tickets.py`)
- `generate_ticket_pdf(booking, request=None) -> bytes`:
  - Uses `reportlab.platypus` (SimpleDocTemplate, Paragraph, Table, Image, Spacer) and `reportlab.lib.colors`.
  - Dynamically builds QR code in-memory using `qrcode` and embeds it directly into the PDF flowable.
  - Generates single or multi-seat ticket passes depending on the booking group.
  - Handles missing posters, long titles, special characters, and timezone-aware timestamps safely.
  - Checks booking/payment status: if `CANCELLED` or `REFUNDED`, stamps the ticket with a bold red `CANCELLED / REFUNDED — NOT VALID FOR ADMISSION` banner and watermark.

### 2.3 QR Code Generation & Verification (`movies/views.py` & `templates/movies/ticket_verify.html`)
- URL: `path('tickets/verify/<str:token>/', views.verify_ticket_view, name='verify_ticket')`
- Logic:
  - Fetches `Booking` by `ticket_token`.
  - Read-only: does NOT confirm bookings, modify payments, or alter seat inventory.
  - Displays ticket status clearly:
    - `VALID`: Booking is confirmed and payment is PAID.
    - `CANCELLED`: Booking was cancelled by user/admin.
    - `REFUNDED`: Payment was refunded.
    - `INVALID / UNRECOGNIZED`: Token not found or malformed.
  - Privacy-safe: Displays movie name, theater, screen, showtime, seat numbers, and booking reference. Excludes user email, phone number, card details, or sensitive identifiers.

### 2.4 Ticket Download View
- URL: `path('bookings/<int:booking_id>/ticket/', views.download_ticket_view, name='download_ticket')`
- Also supports `path('bookings/ref/<str:booking_reference>/ticket/', views.download_ticket_by_ref_view, name='download_ticket_by_ref')`
- `@login_required` enforcement:
  - Ensures `booking.user == request.user` or `request.user.is_staff`.
  - Re-validates payment and booking eligibility on every request.
  - Returns `HttpResponse(pdf_bytes, content_type='application/pdf')` with `Content-Disposition: attachment; filename="BookMySeat_Ticket_<ref>.pdf"`.

### 2.5 Asynchronous Email Delivery (`movies/tasks.py` & `movies/emails.py`)
- Task: `send_ticket_email_task(booking_reference)`
- Steps:
  1. Idempotency check via `TicketDeliveryLog`. If already `SENT`, skips execution immediately.
  2. Authoritative status re-check: If booking is `CANCELLED`, marks log `CANCELLED` and does not send a valid ticket email.
  3. Generates PDF ticket in-memory.
  4. Renders HTML (`templates/emails/ticket_confirmation.html`) and plain-text templates.
  5. Attaches PDF ticket (`BookMySeat_Ticket_<ref>.pdf`).
  6. Dispatches via Django `EmailMultiAlternatives`.
  7. Updates `TicketDeliveryLog` with `status='SENT'` and timestamp.
  8. If transient failure occurs: logs error, increments `attempts`, and triggers Celery retry with backoff (capped at 3).
  9. If Celery is not running: fallback dispatch runs asynchronously in thread or safely logs without failing booking confirmation.

---

## 3. UI/UX Enhancements
1. **User Profile Booking History (`templates/users/profile.html`):**
   - Prominent "Download PDF Ticket" button on confirmed bookings.
   - Visual email status indicator ("Ticket Emailed" / "Download Ticket Available").
   - Cancellation badge and disabled admission state on cancelled bookings.
2. **Payment Success Receipt (`templates/movies/payment_success.html`):**
   - Added direct "Download PDF Ticket" button alongside "Print Ticket".
3. **Verification Page (`templates/movies/ticket_verify.html`):**
   - Clean, mobile-responsive scanner verification card.
   - Prominent green/red badge for admission gate staff.

---

## 4. Test Strategy (`MovieTicketTests` in `movies/tests.py`)
1. **PDF Generation Tests:**
   - Valid confirmed booking produces well-formed `%PDF` byte stream with proper headers.
   - Cancelled booking generates PDF stamped with `CANCELLED` status.
   - Multi-seat bookings correctly include all seat numbers.
   - Graceful handling when movie poster or optional fields are missing.
2. **QR Verification Tests:**
   - Valid token returns HTTP 200 with `VALID TICKET` confirmation.
   - Cancelled booking token returns HTTP 200 with `TICKET CANCELLED` warning.
   - Refunded payment token returns HTTP 200 with `TICKET REFUNDED` warning.
   - Invalid or tampered token returns safe error page without leaking database details.
   - Verification endpoint does not mutate database records.
3. **Download Authorization Tests:**
   - Owner can download ticket.
   - Non-owner receives HTTP 403 Forbidden.
   - Anonymous user is redirected to login.
   - Admin/staff can download ticket.
   - Invalid booking ID returns HTTP 404.
4. **Email Delivery & Idempotency Tests:**
   - Booking confirmation dispatches email with attached PDF ticket to `mail.outbox`.
   - Email contents include movie, theater, showtime, seat, and reference.
   - Task idempotency prevents duplicate emails when triggered multiple times.
   - Email task halts if booking is cancelled prior to task execution.
   - Email failure records failure in `TicketDeliveryLog` without reversing confirmed booking or payment.
5. **Full Regression Suite (Tasks 1–5):**
   - 100% pass on all 59 existing tests.

---

## 5. Acceptance Checklist
- [x] `TASK6_PLAN.md` created prior to application edits.
- [x] `reportlab` and `qrcode` installed and working cleanly.
- [x] Migration `0007` created and applied (`0007_booking_ticket_token_ticketdeliverylog`).
- [x] PDF generator produces professional cinema tickets with QR codes (`movies/tickets.py`).
- [x] Server-side QR verification endpoint implemented and secure (`movies/views.py` `verify_ticket_view`).
- [x] Ticket download view enforces strict authorization (`download_ticket_view`, `download_ticket_by_ref_view`).
- [x] Asynchronous email delivery implemented with idempotency logging (`movies/tasks.py`, `movies/emails.py`).
- [x] UI updated with ticket download links in Profile and Payment Success.
- [x] All 14 new Task 6 tests pass (`MovieTicketTests`).
- [x] Full regression suite (Tasks 1–6: 73 total tests) passes with 0 errors (`Ran 73 tests in 124.576s, OK`).
- [x] Django system checks pass (`python manage.py check`: 0 issues).
- [x] Database records in `db.sqlite3` preserved (`Users: 1, Movies: 5, Theaters: 3, Seats: 6, Bookings: 5, Payments: 0, Reservations: 0`).
- [x] Documentation updated (`TEST_RESULTS.md`, `INTERNSHIP_PROGRESS.md`, `INTERNSHIP_ROADMAP.md`).
- [x] Git commit created and Task 6 locked.

---

## 6. Verification Summary & Test Outcomes
- **New Task 6 Tests:** 14/14 tests passed in 66.664s (`python manage.py test movies.tests.MovieTicketTests`).
- **Full Regression Suite:** 73/73 tests passed in 124.576s (`python manage.py test movies`).
- **System Integrity:** 0 system check issues, 0 migration errors, full database state intact.
- **Task 6 Status:** COMPLETE AND LOCKED.
