# BookMySeat Automated Test Matrix & Verification Log

**Environment:** Python 3.13.7 | Django 6.1.2 | SQLite3 (Test DB) / PostgreSQL Ready  
**Execution Command:** `python manage.py test`

---

## Task Verification Matrix

| Task ID | Task Scope | Unit Tests | Integration Tests | Security Checks | Status |
|---|---|---|---|---|---|
| **Phase 0** | Baseline & System Check | Django system check (`manage.py check`) | Existing models & DB integrity | Credential isolation audit | **PASSED** |
| **Task 1** | Movie Management, Trailers, Reviews & Ratings | 6 Unit Tests | 5 Integration Tests | YouTube regex validation & ownership checks | **PASSED** (11/11) |
| **Task 2** | Smart Seat Reservation (2-Min Hold) | Pending | Pending | Race-condition & row-lock tests | *Pending* |
| **Task 3** | Payment & Booking Lifecycle | Pending | Pending | Webhook signature & replay attack tests | *Pending* |
| **Task 4** | Admin Analytics & Reporting | Pending | Pending | Staff-permission & query benchmark | *Pending* |
| **Task 5** | Movie Discovery & Filtering | Pending | Pending | SQL injection & facet boundary tests | *Pending* |
| **Task 6** | PDF Tickets & Celery Worker | Pending | Pending | QR cryptographic tamper tests | *Pending* |

---

## Log of Executed Test Suites

### Task 1 Test Suite Execution
* **Date:** 2026-10-24 03:22 IST
* **Command:** `python manage.py test movies`
* **Test Cases:**
  1. `test_movie_creation_and_defaults`: Verifies movie attributes, durations, certifications, published flags. [PASS]
  2. `test_youtube_url_validator`: Validates standard watch, short URL, embed URLs; rejects invalid or arbitrary domains. [PASS]
  3. `test_youtube_embed_url_generation`: Ensures sanitized `youtube-nocookie.com/embed/<id>` generation. [PASS]
  4. `test_movie_poster_gallery`: Verifies multiple gallery posters linked via ForeignKeys. [PASS]
  5. `test_rating_constraints_and_recalculation`: Verifies average rating and count updates upon review creation, update, and deletion via signal handlers. [PASS]
  6. `test_review_submission_eligibility_enforcement`: Rejects unauthenticated, booking-less, and future showtime users; permits confirmed past attendees with Verified Viewer badge. [PASS]
  7. `test_review_duplicate_protection`: Prevents users submitting multiple reviews on the same film. [PASS]
  8. `test_review_editing_and_ownership`: Enforces 403 Forbidden for non-owners; permits owner updates. [PASS]
  9. `test_review_reporting_and_duplicate_prevention`: Enforces reason choices and blocks duplicate reports from the same user. [PASS]
  10. `test_recommendations_rules`: Validates genre similarity, booking-based trending calculations, and recent release order. [PASS]
  11. `test_admin_crud_permissions`: Verifies Django admin changelist endpoints for movies, genres, reviews, and reports. [PASS]
* **Result:** `Ran 11 tests in 40.025s. OK (Found 11 test(s). System check identified no issues).`
