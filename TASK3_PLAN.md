# Task 3: Payment and Booking Management Implementation Plan & Architecture

**Feature:** Test-Mode Payment Gateway, Webhooks, Idempotency, and Atomic Booking Lifecycle  
**Author:** Senior Full-Stack Django Architect & Security Engineer  
**Date:** October 24, 2026  
**Target Gateway:** **Razorpay (Test Mode)**

---

## 1. Project Audit & Gateway Selection Rationale

### 1.1 Existing Architecture Trace
* **Domain:** Indian cinema ticketing platform (BookMyShow clone) with Mumbai theaters, Hindi/English movies, and INR (`₹`) prices (standard ₹250.00).
* **Task 2 Handoff:** In [movies/views.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/views.py) and [reservation_checkout.html](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/templates/movies/reservation_checkout.html), the user has a validated `SeatReservation` with active status, 120-second TTL countdown, and associated `ShowSeat` records.
* **Pre-existing Booking Model:** [Booking](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/models.py#L368) has `user`, `seat`, `movie`, `theater`, `reservation`, and `booked_at`. It lacks payment references, transaction IDs, statuses (e.g. `CONFIRMED`, `CANCELLED`), and booking reference codes.

### 1.2 Gateway Choice: Razorpay
* **Selected Provider:** Razorpay API (Test Mode / Sandbox).
* **Rationale:**
  1. Matches the BookMyShow Indian cinema ticketing domain (INR currency, UPI, NetBanking, Card checkout UI).
  2. Native support for server-side orders (`client.order.create`), callback HMAC-SHA256 signature verification, and webhook signature verification (`client.utility.verify_webhook_signature`).
  3. Integrated fallback: Even in offline test environments without internet access or real API keys, our implementation will use standard HMAC-SHA256 signature calculation using Python's built-in `hmac` and `hashlib`, ensuring test suites run deterministically without external network flakiness.
* **Official Documentation References:**
  - Razorpay Orders API: `https://razorpay.com/docs/api/orders/`
  - Standard Checkout: `https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/`
  - Payment Verification: `https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/build-integration/#step-4-verify-signature`
  - Webhooks & Signature Verification: `https://razorpay.com/docs/webhooks/validate-test/`
  - Refunds API: `https://razorpay.com/docs/api/refunds/`

---

## 2. Payment Data Model & State Machine Design

### 2.1 State Transitions
```
                ┌───────────────────────────────────┐
                │             PENDING               │
                └──────┬────────────┬───────────┬───┘
                       │            │           │
         Success & Sig │   User     │ Gateway   │
              Verified │ Cancelled  │ Failed    │
                       ▼            ▼           ▼
                ┌────────────┐┌───────────┐┌──────────┐
                │    PAID    ││ CANCELLED ││  FAILED  │
                └──────┬─────┘└───────────┘└────┬─────┘
                       │                        │ Retry
                       │ Cancellation           ▼
                       │ / Refund         ┌───────────┐
                       ▼                  │  PENDING  │ (New Attempt)
                ┌──────────────┐          └───────────┘
                │REFUND_PENDING│
                └──────┬───────┘
                       │ Confirmed Refund
                       ▼
                ┌──────────────┐
                │   REFUNDED   │
                └──────────────┘
```

### 2.2 Models
1. **`PaymentTransaction`:**
   - `id`: UUID primary key.
   - `user`: Foreign key to `User`.
   - `reservation`: Foreign key to `SeatReservation`.
   - `gateway`: CharField (`RAZORPAY`).
   - `gateway_order_id`: CharField (e.g. `order_K1234567890abc`).
   - `gateway_payment_id`: CharField (e.g. `pay_K1234567890xyz`).
   - `gateway_signature`: CharField.
   - `amount`: DecimalField (in INR).
   - `currency`: CharField (`INR`).
   - `status`: CharField (`PENDING`, `PAID`, `FAILED`, `CANCELLED`, `REFUND_PENDING`, `REFUNDED`).
   - `failure_reason`: CharField (sanitized error message).
   - `refund_id`: CharField.
   - `refund_amount`: DecimalField.
   - `created_at`, `updated_at`, `verified_at`.
   - `idempotency_key`: CharField unique.
2. **`PaymentEventLog` (Webhook Idempotency):**
   - `event_id`: CharField unique (e.g., `event_xxx` from Razorpay webhook).
   - `event_type`: CharField.
   - `processed_at`: DateTimeField.
3. **`Booking` Enhancements:**
   - `payment`: ForeignKey to `PaymentTransaction` (nullable).
   - `status`: CharField (`CONFIRMED`, `CANCELLED`).
   - `booking_reference`: CharField (unique human-readable ticket code e.g. `BMS-XYZ123`).

---

## 3. Security, Expiry & Concurrency Architecture

1. **Amount Calculation:**
   - Amount is **never** accepted from the browser. It is strictly computed on the server: `sum(ss.price for ss in reservation.show_seats.all())`.
2. **Hold Verification Before Charge:**
   - Before order creation, verify `reservation.status == 'ACTIVE'` and `not reservation.is_expired`.
3. **Signature Verification:**
   - Official HMAC-SHA256 signature verification over `${order_id}|${payment_id}` using `RAZORPAY_KEY_SECRET`.
   - Webhook signature verification over raw request bytes using `X-Razorpay-Signature` and `RAZORPAY_WEBHOOK_SECRET`.
4. **Critical Expiry & Reconciliation Flow:**
   - If payment succeeded on gateway but the 120s seat hold expired before callback and seats were claimed by another patron:
     - Detect collision during atomic booking confirmation.
     - Move payment to `REFUND_PENDING` / `REFUNDED` and trigger gateway refund.
     - Do NOT allocate duplicate seats or invent false bookings.
5. **Idempotency & Duplicate Prevention:**
   - `PaymentEventLog` records incoming webhook `event_id`.
   - Unique constraints prevent multiple `Booking` rows for the same `(seat, theater)`.
   - Atomic `transaction.atomic()` with row-level locks prevents race conditions.

---

## 4. Acceptance Checklist

- [ ] `PaymentTransaction` model created with legal state transitions and uniqueness constraints.
- [ ] `PaymentEventLog` model created for idempotent webhook processing.
- [ ] `Booking` model extended with payment link, booking reference, and confirmation status.
- [ ] Database migrations generated and applied cleanly without breaking existing data.
- [ ] Server-side order creation endpoint calculating amount strictly from DB.
- [ ] Razorpay checkout integration with secure callback handling.
- [ ] Authoritative signature verification rejecting tampered or invalid signatures.
- [ ] Webhook endpoint reading raw bytes, verifying HMAC-SHA256 signature, and ensuring idempotency.
- [ ] Atomic booking confirmation: locks records, updates `ShowSeat.status='BOOKED'`, `Seat.is_booked=True`, `SeatReservation.status='CONFIRMED'`, `PaymentTransaction.status='PAID'`.
- [ ] Expiry handling: protects against delayed callbacks on expired holds; initiates refund/reconciliation.
- [ ] Booking cancellation & refund workflow within gateway capabilities.
- [ ] User profile / booking history page showing confirmed tickets, payment status, and references.
- [ ] Automated test suite covering initiation, verification, invalid signatures, webhooks, idempotency, expiry, rollback, and Task 1/2 regressions.
