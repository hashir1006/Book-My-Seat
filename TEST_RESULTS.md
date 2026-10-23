# BookMySeat Automated Test Matrix & Verification Log

**Environment:** Python 3.13.7 | Django 6.1.2 | SQLite3 (Test DB) / PostgreSQL Ready  
**Execution Command:** `python manage.py test`

---

## Task Verification Matrix

| Task ID | Task Scope | Unit Tests | Integration Tests | Security & Concurrency Checks | Status |
|---|---|---|---|---|---|
| **Phase 0** | Baseline & System Check | Django system check (`manage.py check`) | Existing models & DB integrity | Credential isolation audit | **PASSED** |
| **Task 1** | Movie Management, Trailers, Reviews & Ratings | 6 Unit Tests | 5 Integration Tests | YouTube regex validation & ownership checks | **PASSED** (11/11) |
| **Task 2** | Smart Seat Reservation (120s Hold) | 7 Unit Tests | 6 Integration Tests | Atomic rollback, row-locking & concurrency | **PASSED** (13/13) |
| **Task 3** | Payment & Booking Lifecycle | 7 Unit Tests | 7 Integration Tests | Webhook signature, replay attack & auto-refund | **PASSED** (14/14) |
| **Task 4** | Admin Analytics & Reporting | Pending | Pending | Staff-permission & query benchmark | *Pending* |
| **Task 5** | Movie Discovery & Filtering | Pending | Pending | SQL injection & facet boundary tests | *Pending* |
| **Task 6** | PDF Tickets & Celery Worker | Pending | Pending | QR cryptographic tamper tests | *Pending* |

---

## Log of Executed Test Suites

### Task 1 Test Suite Execution
* **Date:** 2026-10-24 03:22 IST
* **Command:** `python manage.py test movies`
* **Test Cases:** 11 passing tests (CRUD, trailer validation, rating recalculation, verified reviews, duplicate review prevention, report queue, and recommendations).
* **Result:** `Ran 11 tests in 40.025s. OK.`

### Task 2 Test Suite Execution
* **Date:** 2026-10-24 03:50 IST
* **Command:** `python manage.py test movies`
* **Test Cases:**
  1. `test_reserve_single_seat`: Validates atomic single-seat hold, 120s TTL assignment, price tallying. [PASS]
  2. `test_reserve_multiple_seats`: Multi-seat atomic reservation (A1, A2); verify status transition and total calculation. [PASS]
  3. `test_reject_unavailable_booked_seat`: Confirms rejection with ValidationError when seat is already BOOKED. [PASS]
  4. `test_reject_unavailable_reserved_seat_different_user`: Confirms rejection when another user holds the seat. [PASS]
  5. `test_atomic_rollback_on_partial_unavailability`: All-or-nothing atomicity; if one seat in a batch is unavailable, no partial locks or phantom holds remain. [PASS]
  6. `test_reservation_expires_after_120_seconds`: Expired holds (> 120s) automatically revert to AVAILABLE and become reclaimable by subsequent users. [PASS]
  7. `test_modify_selection_and_release_removed_seats`: User modifying reservation releases dropped seats back to AVAILABLE while holding new seats atomically. [PASS]
  8. `test_prevent_unauthorized_modification`: Non-owners cannot modify or hijack another user's reservation (raises `PermissionDenied`). [PASS]
  9. `test_prevent_unauthorized_checkout_access`: Non-owners cannot access another user's checkout page (HTTP 403). [PASS]
  10. `test_management_command_cleanup_expired`: Validates `python manage.py cleanup_expired_reservations` batch release. [PASS]
  11. `test_availability_api_endpoint`: Validates real-time JSON availability feed and active user reservation mapping. [PASS]
  12. `test_release_reservation_view`: Validates voluntary user release via POST to release endpoint. [PASS]
  13. `test_concurrency_race_condition`: Multi-threaded collision simulation; verifies that simultaneous requests on the exact same seat allow only one winner and reject the competitor cleanly. [PASS]
* **Task 1 Regression Check:** All 11 Task 1 tests executed in parallel and passed with zero regressions.
* **Result:** `Ran 24 tests in 79.709s. OK (Found 24 test(s). System check identified no issues).`

### Task 3 Test Suite Execution
* **Date:** 2026-10-24 04:16 IST
* **Command:** `python manage.py test movies`
* **Test Cases:**
  1. `test_initiate_payment_authenticated_active_reservation`: Authenticated patron successfully initiates payment for held seats; creates `PaymentTransaction` with `STATUS_PENDING` and trusted DB amount ₹500.00. [PASS]
  2. `test_initiate_payment_anonymous_redirects`: Unauthenticated patrons redirected to login. [PASS]
  3. `test_initiate_payment_different_user_rejected`: Unauthorized access to another user's reservation raises HTTP 403. [PASS]
  4. `test_initiate_payment_expired_reservation_rejected`: Initiating payment after hold expiry releases seats and redirects to selection. [PASS]
  5. `test_verify_signature_valid_and_invalid`: HMAC-SHA256 signature verification accepts valid signatures and rejects forged/tampered hex digests. [PASS]
  6. `test_payment_callback_success_confirms_booking`: Valid gateway payment callback completes transaction: marks `PaymentTransaction` as `PAID`, reservation as `CONFIRMED`, `ShowSeat` as `BOOKED`, `Seat.is_booked=True`, generates unique `booking_reference`, and creates `Booking` records. [PASS]
  7. `test_payment_callback_tampered_signature_rejected`: Tampered callback signature rejected; transaction marked `FAILED` with safe explanation, zero bookings confirmed. [PASS]
  8. `test_payment_callback_order_id_mismatch_rejected`: Mismatched gateway order reference rejected safely. [PASS]
  9. `test_payment_callback_idempotency_repeated_callbacks`: Repeated execution of payment confirmation (replay attack / duplicate network push) creates zero duplicate bookings. [PASS]
  10. `test_payment_webhook_valid_signature_and_idempotency`: Cryptographically verified webhook with `HTTP_X_RAZORPAY_SIGNATURE` confirms booking and records event in `PaymentEventLog`. Repeated webhook delivery returns HTTP 200 without duplicate processing. [PASS]
  11. `test_payment_webhook_invalid_signature_rejected`: Unsigned / forged webhook returns HTTP 400 Bad Request. [PASS]
  12. `test_delayed_payment_on_expired_reservation_triggers_auto_refund`: Critical expiry scenario: if a 120s hold elapsed and seats were reallocated before callback arrives, the system does not allocate sold seats; it marks transaction `REFUNDED` with `refund_id` and `refund_amount=500.00`. [PASS]
  13. `test_booking_cancellation_and_refund_workflow`: Patron cancellation via profile triggers full refund, marks bookings `CANCELLED`, releases seats and `ShowSeat` records back to `AVAILABLE`. [PASS]
  14. `test_user_cannot_view_another_users_payment_receipt`: Cross-tenant authorization guard; HTTP 403 when inspecting another user's receipt. [PASS]
* **Full Regression Matrix:**
  - Task 1 tests: 11 passed
  - Task 2 tests: 13 passed
  - Task 3 tests: 14 passed
* **Result:** `Ran 38 tests in 113.542s. OK (Found 38 test(s). System check identified no issues).`
* **Real Sandbox vs Mock Clarification:** Automated test suite tests cryptographic HMAC-SHA256 signature generation and verification, simulated test order creation, and idempotent webhook processing. Real live transactions with actual bank cards were not executed (only sandbox/test mechanism used).
* **PostgreSQL Concurrency Note:** Concurrency serialization was verified using Django's `select_for_update()` ordering. On local SQLite, tests execute with table serialization. Full production row-locking is architected for PostgreSQL via `DATABASE_URL`.
