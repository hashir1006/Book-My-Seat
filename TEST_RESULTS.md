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
| **Task 4** | Admin Analytics & Reporting | 6 Unit Tests | 4 Integration Tests | Staff-permission, formula escaping, 100k benchmark | **PASSED** (10/10) |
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

### Task 4 Test Suite Execution
* **Date:** 2026-10-24 04:46 IST
* **Commands:**
  - Unit/Integration suite: `python manage.py test movies.tests.AdminAnalyticsTests`
  - Full Regression suite: `python manage.py test movies`
* **Test Cases:**
  1. `test_anonymous_user_redirected_to_login`: Anonymous visitors attempting to access `/movies/admin/dashboard/` or `/movies/admin/dashboard/export/` receive HTTP 302 redirecting to login. [PASS]
  2. `test_regular_customer_forbidden`: Authenticated ordinary patrons without staff permissions receive HTTP 403 Forbidden. [PASS]
  3. `test_staff_user_authorized_access`: Staff members (`is_staff=True`) and superusers receive HTTP 200 OK with full KPI cards and CSV export download capability. [PASS]
  4. `test_financial_and_metric_aggregation_correctness`: Validates that only verified collections count toward gross revenue (₹700.00), completed refunds are authoritatively deducted (₹200.00), pending/failed transactions are excluded, and net revenue is exact (₹500.00). [PASS]
  5. `test_multi_seat_booking_no_join_revenue_multiplication`: Confirms that a single transaction paying for multiple seats does not inflate gross revenue or duplicate sums via database joins. [PASS]
  6. `test_theater_occupancy_and_zero_division_safety`: Verifies per-theater occupancy calculation (`sold_seats / total_seats * 100`) and safe handling of zero-capacity screens (returns `0.0%` without `ZeroDivisionError`). [PASS]
  7. `test_movie_rankings_and_peak_hours`: Confirms top-movie volume ranking descending and 24-bucket hourly booking distribution in local timezone. [PASS]
  8. `test_date_range_filtering_and_validation`: Tests preset selections (`today`, `this_week`, etc.) and reversed date validation (`start_date > end_date` displays alert message with safe adjustment). [PASS]
  9. `test_csv_export_headers_and_formula_injection_escaping`: Tests CSV formula injection protection (CWE-1236) escaping characters `=`, `+`, `-`, `@` with a leading `'` and validates all structured report sections. [PASS]
  10. `test_zero_state_dashboard_rendering`: Tests clean zero-state rendering with zero bookings or payments, returning safe 0.00 metrics without template errors. [PASS]
* **Full Regression Matrix:**
  - Task 1 tests: 11 passed
  - Task 2 tests: 13 passed
  - Task 3 tests: 14 passed
  - Task 4 tests: 10 passed
* **Result:** `Ran 48 tests in 170.491s. OK (Found 48 test(s). System check identified no issues).`

### Task 4 100,000-Booking Performance Benchmark
* **Execution Script:** `scripts/benchmark_100k_analytics.py`
* **Target Environment:** Isolated temporary SQLite database (`temp_benchmark_100k.sqlite3`), completely separated from development data (`db.sqlite3` untouched).
* **Dataset Scale:** 100 Users, 10 Movies, 300 Scheduled Shows, 10,000 Physical Seats, 100,000 Bookings, and 100,000 Payment Transactions.
* **Generation Duration:** 74.57 seconds (atomic batch inserts).
* **Measured Query Aggregation Performance (over 100,000 records):**
  1. *Executive KPI Summary (Gross/Net Revenue, Tickets, Cancellations):* **1,302.80 ms**
  2. *Periodic Trend Aggregation (Daily Truncation):* **1,871.50 ms** (31 daily intervals computed)
  3. *Peak Hours 24-Bucket Distribution (ExtractHour):* **524.36 ms** (24 time buckets)
  4. *Top-Booked Movies (Top 5 Ranking):* **5,538.73 ms**
  5. *Total Dashboard Aggregation Suite Runtime:* **9,237.40 ms (~9.2s)**
* **Database Query Plan Verification (`EXPLAIN QUERY PLAN`):**
  - Booking status & timestamp query: `SEARCH movies_booking USING COVERING INDEX movies_book_status_40a788_idx (status=? AND booked_at>? AND booked_at<?)`
  - Payment verified & status query: `SEARCH movies_paymenttransaction USING INDEX movies_paym_status_d00109_idx (status=? AND verified_at>? AND verified_at<?)`
* **Cleanup:** Disposable database `temp_benchmark_100k.sqlite3` automatically removed upon benchmark completion.

* **Real Sandbox vs Mock Clarification:** Automated test suite tests cryptographic HMAC-SHA256 signature generation and verification, simulated test order creation, and idempotent webhook processing. Real live transactions with actual bank cards were not executed (only sandbox/test mechanism used).
* **PostgreSQL Concurrency Note:** Concurrency serialization was verified using Django's `select_for_update()` ordering. On local SQLite, tests execute with table serialization. Full production row-locking is architected for PostgreSQL via `DATABASE_URL`.

---

## 5. Task 5 Movie Discovery, Filtering, Sorting, and Recommendations Test Results

### Dedicated Test Suite: MovieDiscoveryTests
* **Command:** `python manage.py test movies.tests.MovieDiscoveryTests`
* **Test Count:** 11 passed
* **Runtime:** 21.487s
* **Result:** `Ran 11 tests in 21.487s. OK`
* **Coverage:**
  1. `test_case_insensitive_title_search`: Verified full and partial title search with whitespace stripping and query preservation.
  2. `test_empty_and_no_match_search`: Verified empty queries return catalogue, while unmatched queries return 0 matches with clean empty state.
  3. `test_unpublished_movies_excluded_from_discovery`: Confirmed unpublished movies (`is_published=False`) are strictly filtered out from discovery, searches, and counts.
  4. `test_filter_by_genre_and_language`: Verified multi-facet filtering for genres (`slug`) and languages (`code`).
  5. `test_filter_by_city_and_theater`: Verified cross-filtering by city (`Theater.city`) and theater auditorium (`Theater.name`).
  6. `test_filter_by_release_date_periods`: Verified `now_playing` (release_date <= today), `upcoming` (release_date > today), and custom date ranges.
  7. `test_filter_by_minimum_rating`: Verified `rating_min` filtering against `average_rating` while safely excluding unrated movies.
  8. `test_available_shows_filter`: Verified `available_shows=1` accurately requires an upcoming schedule with sellable `AVAILABLE` seats.
  9. `test_sorting_options`: Verified sorting by popularity (`popular_tickets` from confirmed bookings), newest release date, highest rating, and lowest ticket price.
  10. `test_pagination_and_query_preservation`: Verified 12-item page partitioning, total matching distinct count, and parameter preservation in pagination URLs.
  11. `test_recent_view_recording_and_privacy_isolation`: Verified privacy-conscious session/user view tracking (`UserMovieView`), recency ordering, cap at 10 items, and cross-user data isolation.

### Regression Matrix (Tasks 1–5)
* **Command:** `python manage.py test movies`
* **Test Count:** 59 passed (11 Task 1 + 13 Task 2 + 14 Task 3 + 10 Task 4 + 11 Task 5)
* **Runtime:** 197.988s
* **Result:** `Ran 59 tests in 197.988s. OK`
* **Database State:** Verified intact (`db.sqlite3` maintains 1 User, 5 Movies, 3 Theaters, 6 Seats, 6 ShowSeats, 5 Bookings, 0 Payments, 0 Reservations).

---

## Task 6: Ticket Generation and Email Delivery Verification

### Dedicated Test Suite: MovieTicketTests
* **Command:** `python manage.py test movies.tests.MovieTicketTests`
* **Test Count:** 14 passed
* **Runtime:** 66.664s
* **Result:** `Ran 14 tests in 66.664s. OK`
* **Coverage:**
  1. `test_pdf_ticket_generation_success`: Verified server-side PDF ticket generation generates valid PDF payload with `%PDF-1.4` magic bytes, correct `application/pdf` headers, and `inline; filename="Ticket-<ref>.pdf"`.
  2. `test_pdf_ticket_contains_required_fields`: Confirmed generated PDF incorporates movie title, theater, showtime, ordered seat numbers, booking reference, and payment transaction reference.
  3. `test_pdf_ticket_graceful_missing_fields`: Verified fallback behavior when movie poster, genres, certificate, or screen associations are absent.
  4. `test_unpaid_or_pending_booking_cannot_generate_ticket`: Verified pending, failed, or unconfirmed bookings reject ticket generation with HTTP 400.
  5. `test_cancelled_or_refunded_booking_pdf_state`: Verified cancelled bookings generate tickets with explicit "BOOKING CANCELLED - VOID FOR ADMISSION" watermark.
  6. `test_qr_verification_valid_ticket`: Verified server-side QR verification endpoint `/movies/tickets/verify/<token>/` returns HTTP 200 with `is_valid=True`, theater, showtime, and ordered seats.
  7. `test_qr_verification_invalid_token`: Verified malformed or fabricated ticket tokens return safe HTTP 404 without data disclosure.
  8. `test_qr_verification_cancelled_ticket`: Verified cancelled or refunded booking verification returns explicit `is_valid=False`, `is_cancelled=True` or `is_refunded=True` status.
  9. `test_ticket_download_authorization_enforced`: Confirmed anonymous users are redirected to login (`302`) and non-owner users receive HTTP 403 Forbidden (preventing IDOR attacks).
  10. `test_ticket_download_by_booking_reference`: Confirmed authorized booking reference download endpoint works seamlessly for multi-seat bookings.
  11. `test_email_dispatch_on_confirmed_booking`: Verified `confirm_booking_for_payment` dispatches email to Django `mail.outbox` with HTML, plaintext, and attached PDF ticket.
  12. `test_email_dispatch_idempotency_prevents_duplicate_sends`: Confirmed repeated task execution for the same booking ref reuses `TicketDeliveryLog` idempotency key and does not dispatch duplicate emails.
  13. `test_email_task_aborts_if_booking_cancelled`: Verified queued email tasks abort cleanly if booking is cancelled before task execution.
  14. `test_email_delivery_failure_is_recorded_safely`: Verified delivery exceptions are safely caught, logged in `TicketDeliveryLog` with `status='FAILED'`, and do not roll back confirmed booking or payment.

### Full Project Regression Matrix (Tasks 1–6 Complete Scope)
* **Command:** `python manage.py test movies`
* **Test Count:** 73 passed (11 Task 1 + 13 Task 2 + 14 Task 3 + 10 Task 4 + 11 Task 5 + 14 Task 6)
* **Runtime:** 124.576s
* **Result:** `Ran 73 tests in 124.576s. OK (Found 73 test(s). System check identified no issues).`
* **Database State:** Verified intact (`db.sqlite3` maintains 1 User, 5 Movies, 3 Theaters, 6 Seats, 6 ShowSeats, 5 Bookings, 0 Payments, 0 Reservations, 0 DeliveryLogs).



