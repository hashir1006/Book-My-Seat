# Task 4: Admin Dashboard and Analytics Implementation Plan & Architecture

**Feature:** Admin Analytics Dashboard, Date-Range Filters, ORM Aggregation, CSV Exports, and Performance Optimization  
**Project:** BookMySeat (BookMyShow Clone Training Project)  
**Django Version:** 6.1.2 | **Python Version:** 3.13.7  
**Baseline Git Commit:** `fb833950130a2c74c3d5f004145c778fe8f4315e`  
**Baseline Regression Test Suite:** 38 passing tests (`Ran 38 tests in 120.431s, OK`)

---

## 1. Existing Architecture & Audit Findings

### 1.1 Persisted Data Models & Relationships
- **`Movie`** ([movies/models.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/models.py)): `name`, `description`, `rating`, `average_rating`, `rating_count`, `is_published`.
- **`Theater`**: Represents an individual show schedule (`name`, `movie_id`, `time`, `city`).
- **`Screen`**: Auditorium definition (`name`, `seating_capacity`).
- **`Seat`**: Physical seat instances per theater (`theater_id`, `seat_number`, `is_booked`).
- **`ShowSeat`**: Show-specific seat inventory (`theater_id`, `seat_id`, `status`: `AVAILABLE`/`RESERVED`/`BOOKED`, `price`, `current_reservation_id`).
- **`SeatReservation`**: Temporary 120-second hold (`id`, `user_id`, `theater_id`, `status`: `ACTIVE`/`CONFIRMED`/`EXPIRED`/`CANCELLED`, `created_at`, `expires_at`).
- **`PaymentTransaction`**: Authoritative payment record (`id`, `user_id`, `reservation_id`, `amount`, `currency`, `status`: `PENDING`/`PAID`/`FAILED`/`CANCELLED`/`REFUND_PENDING`/`REFUNDED`, `refund_id`, `refund_amount`, `verified_at`, `created_at`).
- **`PaymentEventLog`**: Idempotent webhook event ledger (`event_id`, `event_type`, `processed_at`, `status`).
- **`Booking`**: Confirmed or cancelled seat booking (`user_id`, `seat_id`, `movie_id`, `theater_id`, `reservation_id`, `payment_id`, `status`: `CONFIRMED`/`CANCELLED`, `booking_reference`, `booked_at`).
- **`User`** (`django.contrib.auth.models.User`): User entity with `date_joined`, `is_staff`, `is_superuser`.

### 1.2 Baseline Database & Integrity Audit
- SQLite database `db.sqlite3` is currently configured and operational (`Users: 1, Movies: 5, Theaters: 3, Seats: 6`).
- No fake demo bookings or synthetic revenue are present in `db.sqlite3`.
- All historical migrations (`0001` through `0004`) are applied.

---

## 2. Analytics Metric Definitions (Strict Business Logic)

All calculations are derived exclusively from actual persisted database records:

| Metric | Business Definition | Database Query / Calculation Rule |
|---|---|---|
| **Gross Confirmed Booking Value** | Total face value of successfully confirmed and paid customer bookings in the selected window. | `PaymentTransaction.objects.filter(status='PAID', verified_at__range=(start, end)).aggregate(Sum('amount'))['amount__sum'] or Decimal('0.00')` |
| **Successful Payment Collections** | Sum of actual funds successfully collected and verified via gateway. | Sum of `amount` on `PaymentTransaction` records where `status=STATUS_PAID` and `verified_at` within date range. |
| **Completed Refunds** | Value of refunds verified as processed by the payment provider. | `PaymentTransaction.objects.filter(status='REFUNDED', refund_id__isnull=False, updated_at__range=(start, end)).aggregate(Sum('refund_amount'))['refund_amount__sum'] or Decimal('0.00')` |
| **Net Collected Revenue** | Gross collected funds minus verified refunds. | `Successful Collections - Completed Refunds` (retains `Decimal` precision in INR `₹`). |
| **Confirmed Ticket Count** | Number of physical seats successfully booked and confirmed. | `Booking.objects.filter(status='CONFIRMED', booked_at__range=(start, end)).count()` |
| **Confirmed Booking Transactions** | Number of distinct booking reference orders. | `Booking.objects.filter(status='CONFIRMED', booked_at__range=(start, end)).values('booking_reference').distinct().count()` |
| **Cancelled Bookings Count** | Number of bookings cancelled by patron or administrative refund. | `Booking.objects.filter(status='CANCELLED', booked_at__range=(start, end)).count()` |
| **Theater Occupancy Rate (%)** | Ratio of confirmed seats sold to total sellable seats for scheduled shows in the period. | $\frac{\text{ShowSeat.objects.filter(theater__in=shows, status='BOOKED').count()}}{\text{ShowSeat.objects.filter(theater__in=shows).count()}} \times 100$. Division-by-zero handled with safe `0.0%`. |
| **Most-Booked Movies** | Movies ranked by confirmed tickets sold within the date range. | `Movie.objects.filter(bookings__status='CONFIRMED', bookings__booked_at__range=(start, end)).annotate(tickets_sold=Count('bookings')).order_by('-tickets_sold')` |
| **Top-Performing Theaters** | Theaters ranked by confirmed ticket volume and occupancy. | Grouped by theater name / screen, reporting sellable inventory, tickets sold, and occupancy percentage. |
| **Peak Booking Hours** | Distribution of confirmed ticket bookings across 24 hourly buckets (0–23) in local configured timezone. | `Booking.objects.filter(status='CONFIRMED', booked_at__range=(start, end)).annotate(hour=ExtractHour('booked_at')).values('hour').annotate(count=Count('id')).order_by('hour')` |
| **User Signups (Growth)** | Number of new patron accounts registered in the selected window. | `User.objects.filter(date_joined__range=(start, end)).count()` |

---

## 3. Dashboard UI & UX Design

### 3.1 Design Conventions
- Extends `templates/users/basic.html` with Bootstrap 4 grid, Font Awesome 5 icons, and cohesive card/table layouts matching BookMySeat.
- Accessible color scheme: Green for successful collections and confirmed bookings, Red/Amber for cancellations/refunds, Indigo/Dark for overall metrics.
- Empty states: When zero records exist in a date range, informative zero-state indicators display rather than broken charts or errors.
- Charts: Clean, accessible HTML5 SVG / lightweight visual progress meters with tabular data fallbacks.

### 3.2 Layout Structure
1. **Header & Control Bar:**
   - Title: "Admin Analytics & Management Dashboard".
   - Start Date & End Date form inputs with browser HTML5 datepickers.
   - Preset Quick-Filter Buttons: "Today", "This Week", "This Month", "This Year", "All Time".
   - Actions: "Apply Filters", "Reset", and "Export to CSV".
2. **KPI Metrics Grid (6 Primary KPI Cards):**
   - Gross Booking Value
   - Total Collections
   - Completed Refunds
   - Net Revenue
   - Confirmed Tickets
   - Cancellations
3. **Revenue & Booking Trend Breakdown:**
   - Interactive breakdown grouped dynamically by Day, Week, or Month based on interval size.
4. **Theater Occupancy & Performance Table:**
   - Table displaying Theater Name, City, Shows Scheduled, Total Capacity, Tickets Sold, and Occupancy Rate Badge.
5. **Top Movies & Peak Hours Distribution:**
   - Side-by-side view of Top 5 Movies by ticket sales and 24-hour booking distribution graph.
6. **Recent Financial Activity Table:**
   - Auditable list of latest transactions with references, status badges, amounts, and timestamps (sensitive secrets strictly omitted).

---

## 4. Authorization & Security

1. **Staff Protection:**
   - All analytics endpoints (`/movies/admin/dashboard/` and `/movies/admin/dashboard/export/`) protected with `@login_required` and `@user_passes_test(lambda u: u.is_staff or u.is_superuser)`.
   - Anonymous users: redirected to `/login/?next=...`.
   - Ordinary customers (`is_staff=False`): HTTP 403 Forbidden.
2. **CSV Formula Injection Prevention (CWE-1236):**
   - In CSV generation, all user-controlled text strings (usernames, movie titles, theater names, references) starting with `=`, `+`, `-`, `@`, `\t`, or `\r` are safely escaped by prefixing with a single quote `'`.
3. **Sensitive Data Redaction:**
   - User passwords, email addresses, phone numbers, payment gateway secret keys, and raw webhook payloads are never included in dashboard views or CSV exports.
4. **Date Validation:**
   - Server-side parsing of `start_date` and `end_date` using `datetime.strptime('%Y-%m-%d')`.
   - If `start_date > end_date`, graceful swap or validation error response rather than 500 error.
   - End dates are normalized to end-of-day (`23:59:59.999999`) in the local timezone for inclusive filtering.

---

## 5. Performance, Indexing & Query Architecture

### 5.1 Query Optimization Guidelines
- Use Django ORM aggregations (`Count`, `Sum`, `TruncDate`, `ExtractHour`) to push heavy calculations to the database engine.
- Avoid N+1 queries by leveraging `select_related('movie', 'theater', 'user', 'payment')` and `prefetch_related()`.
- Prevent join multiplication: Compute movie tickets via `Count('bookings')` without multiplying across duplicate payment joins.

### 5.2 Database Indexes
- `Booking.booked_at`: Add explicit index for date-range range scans (`db_index=True` or `models.Index(fields=['booked_at'])`).
- `PaymentTransaction.verified_at`: Add explicit index for revenue interval scans (`db_index=True`).
- `Theater.time`: Already indexed / used for show filtering.
- Review and create migration `0005_analytics_indexes` if needed.

---

## 6. Large-Dataset Validation Plan (100,000 Bookings Benchmark)

1. **Isolation Guarantee:**
   - Real `db.sqlite3` will NOT be populated with synthetic test bookings.
   - Create a dedicated standalone benchmark script: `scripts/benchmark_100k_analytics.py`.
   - The script creates an isolated, disposable SQLite database (`test_benchmark_100k.sqlite3`), populates 100,000 realistic synthetic bookings across diverse theaters, movies, and dates, runs the exact analytics aggregation queries, benchmarks execution time and query plans via `EXPLAIN QUERY PLAN`, and deletes the disposable benchmark file upon completion.
2. **Recorded Metrics:**
   - Execution time for Gross Revenue aggregation.
   - Execution time for Theater Occupancy aggregation.
   - Execution time for Peak Hours extraction.
   - Query count verification via Django query capture.

---

## 7. Implementation Checklist & Verification
- [x] Inspect existing codebase and verify baseline test suite passes (Phase 1 complete: 38/38 passing).
- [x] Create `TASK4_PLAN.md` (Phase 2 complete).
- [x] Add indexes in [movies/models.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/models.py) and run `makemigrations`/`migrate` (compound indexes on `Booking(status, booked_at)` and `PaymentTransaction(status, verified_at)` created via migration 0005).
- [x] Create analytics service module [movies/analytics.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/analytics.py).
- [x] Implement `admin_dashboard_view` and `admin_analytics_csv_export_view` in [movies/views.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/views.py).
- [x] Wire URLs in [movies/urls.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/urls.py).
- [x] Create [templates/movies/admin_dashboard.html](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/templates/movies/admin_dashboard.html).
- [x] Update [templates/users/basic.html](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/templates/users/basic.html) navbar with "Analytics" link for staff.
- [x] Create benchmark script `scripts/benchmark_100k_analytics.py` and run benchmark in isolated temporary DB (`temp_benchmark_100k.sqlite3`, 9.2s total suite over 100k records, covering indexes confirmed via `EXPLAIN QUERY PLAN`).
- [x] Add comprehensive automated test suite `AdminAnalyticsTests` in [movies/tests.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/tests.py) (10 tests).
- [x] Run full regression suite and verify 0 failures (48/48 tests passed in 170.491s).
- [x] Update documentation (`TEST_RESULTS.md`, `INTERNSHIP_PROGRESS.md`, `INTERNSHIP_ROADMAP.md`).
- [x] Commit and lock Task 4.

