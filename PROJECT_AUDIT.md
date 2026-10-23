# BookMySeat Training Project — Architectural & Technical Audit (Phase 0)

**Date:** October 24, 2026  
**Auditor:** Senior Django Architect & Security Lead  
**Repository Root:** `c:\Users\hashir\OneDrive\Desktop\MHSSCE\Projects\djnago-bookmyshow-clone-main`  
**Git Commit Baseline:** `77f545e` ("chore: initial commit of unmodified training project state")

---

## 1. Environment & Stack Baseline

| Component | Audit Observation | Status / Note |
|---|---|---|
| **Python Version** | Python 3.13.7 (Windows x86_64) | Active runtime |
| **Django Framework** | Django 6.1.2 installed in runtime (`requirements.txt` originally requested `Django==3.2.19`) | Compatible with Django 4.2+ / 5.x / 6.x ORM standards |
| **Database Driver** | `psycopg2-binary` 2.9.12 installed; `sqlite3` built-in | Dual support required (SQLite for local/testing, PostgreSQL for production) |
| **Async & Task Queue** | `celery==5.6.3`, `redis==8.1.0` installed in environment | Available for Task 6 background tasks |
| **Image Processing** | `Pillow==13.0.0` (installed during Phase 0 audit) | Required for `models.ImageField` |
| **Deployment Target** | `vercel.json` present targeting `@vercel/python` python3.9 runtime | Outdated serverless config; needs production architecture review |

---

## 2. Codebase Structure & Component Inventory

### 2.1 Applications
1. **`bookmyseat/` (Project Root App):**
   - `settings.py`: Contains configuration, database definition, installed apps, static/media paths.
   - `urls.py`: Routes `admin/`, `users/` and root `''` to `users.urls`, and `movies/` to `movies.urls`.
   - `wsgi.py` & `asgi.py`: Standard entry points.
2. **`movies/` (Ticketing & Film Domain App):**
   - `models.py`: Defines `Movie`, `Theater`, `Seat`, `Booking`.
   - `views.py`: Defines `movie_list`, `theater_list`, `book_seats`.
   - `urls.py`: Routes for movie listing, theater view, seat booking.
   - `admin.py`: Basic `ModelAdmin` registrations.
   - `migrations/0001_initial.py`: Initial migration for Movie, Theater, Seat, Booking.
   - `tests.py`: Blank boilerplate.
3. **`users/` (Authentication & User Management App):**
   - `models.py`: Empty; relies directly on `django.contrib.auth.models.User`.
   - `views.py`: `home`, `register`, `login_view`, `profile`, `reset_password`.
   - `forms.py`: `UserRegisterForm`, `UserUpdateForm`, `ProfileUpdateForm`.
   - `urls.py`: Auth paths (login, logout, register, profile, password reset).
   - `tests.py`: Blank boilerplate.

### 2.2 Database Inspection (`db.sqlite3` vs Remote PostgreSQL)
- **Hardcoded Remote DB in `settings.py`:**
  ```python
  DATABASES['default'] = dj_database_url.parse('postgresql://django_bookmyshow_user:...@dpg-cshi84o8fa8c739dsme0-a.oregon-postgres.render.com/django_bookmyshow')
  ```
  *Audit Finding:* Fails with `psycopg2.OperationalError: connection to server ... failed: SSL connection has been closed unexpectedly`. The Render instance is expired/inactive.
- **Local Pre-seeded `db.sqlite3`:**
  - `movies_movie`: 5 records (`avengers`, `movie1`, `movie 3`, `movie4`, `ergeg`)
  - `movies_theater`: 3 records
  - `movies_seat`: 6 records
  - `movies_booking`: 5 records
  - `auth_user`: 1 record (`girish`, superuser/staff)
  *Remediation Plan:* Parameterize database configuration via `DATABASE_URL` environment variable with fallback to `db.sqlite3` so local data and test environments execute cleanly while allowing external PostgreSQL in production.

---

## 3. Security & Code Quality Deficiencies Identified

1. **Hardcoded Secrets:** `SECRET_KEY` and remote Render database credentials with plaintext passwords committed directly into `settings.py`.
2. **Permissive/Restricted Hosts:** `DEBUG = True` with `ALLOWED_HOSTS = ['.vercel.app']`, preventing local execution on `localhost`/`127.0.0.1` unless debugged or changed.
3. **Syntax / Runtime Bugs in Existing Views:**
   - In `movies/views.py`:
     - Line 47: `error_message=f"The following seats are already booked:{',',join(error_seats)}"` contains an invalid syntax bug (comma instead of dot `','.join`).
     - Line 29 & 48: References variable `theater` when the variable defined at line 23 is `theaters`, causing an `UnboundLocalError`.
4. **Lack of Concurrency / Transaction Controls:**
   - `book_seats` executes iterative individual `Booking.objects.create()` and `seat.is_booked=True` without `transaction.atomic()` or row locking (`select_for_update()`), leading to race conditions and duplicate bookings under concurrent load.
5. **No Reservation Lifecyle:** Seats are either booked or unbooked (`is_booked = models.BooleanField()`). No 2-minute temporary hold state, no expiration worker, and no recovery.
6. **No Automated Tests:** Both `movies/tests.py` and `users/tests.py` contain zero test cases.

---

## 4. Audit of Official Internship Tasks (Tasks 1 to 6)

| Task | Title | Codebase Status | Key Gaps Identified |
|---|---|---|---|
| **Task 1** | Movie Management with Trailer, Reviews & Ratings | **Partial (25%)** | Movie model lacks genre, language, age certification, runtime, release date, trailer URL validation, multiple poster galleries. No Review or Rating models. No verified viewer checks. No moderation or reporting. |
| **Task 2** | Smart Seat Reservation | **Partial (20%)** | Seat booking exists but lacks temporary reservation status, 2-minute TTL expiry, row-level locking, atomic transactions, and contiguous seat integrity. |
| **Task 3** | Payment & Booking Management | **Missing (0%)** | No Razorpay/Stripe integration, no webhook signature verification, no payment states (pending/success/failed), no idempotent handling. |
| **Task 4** | Admin Analytics | **Missing (0%)** | No reporting dashboard, revenue aggregations, occupancy analytics, peak hour calculation, or CSV export. |
| **Task 5** | Movie Discovery | **Partial (15%)** | Basic query filtering (`name__icontains`) exists; lacks genre/language/city/theater/rating filters, sorting, dynamic counts, and pagination. |
| **Task 6** | PDF Tickets & Asynchronous Email | **Missing (0%)** | No PDF generator, no QR verification tokens, no Celery task worker, and no download authorization checks. |

---

## 5. REA (Reverse Engineer Anything) Setup & Connectivity Audit

- **REA Skill Status:** Installed in `C:\Users\hashir\.gemini\config\skills\reverse-engineer-anything\SKILL.md`.
- **REA MCP Server Status:** Registered in Antigravity IDE MCP configuration under server name `rea`. Lazy-loaded tools (`inspect_web_page`, `list_browser_targets`, `analyze_web_bundle`, etc.) are recognized.
- **CDP Loopback Connectivity Test:**
  - Command: `call_mcp_tool(ServerName="rea", ToolName="list_browser_targets", Arguments={"cdp_endpoint": "http://127.0.0.1:9222"})`
  - Result: Returned error `provider_unavailable: list_browser_targets could not reach the selected loopback debugging endpoint. Verify that the target process is running with debugging enabled and that the endpoint's port matches it.`
- **Root Cause:** REA CDP tools inspect live browser instances running with `--remote-debugging-port=9222`. The user's active desktop Chrome sessions run without debugging flags, and detached headless spawns cannot bind the port across isolated sessions.
- **Remediation & Compliance Strategy (Phase 0 Rule C & 4):**
  - We strictly adhere to Rule 4 ("Never fabricate research findings or claim a website was inspected if it was not") and Rule C ("Explain the required setup/reconnection steps instead of pretending to use REA").
  - Setup requirement for REA CDP inspection: User or system must launch Chrome via `chrome.exe --remote-debugging-port=9222 --user-data-dir="<temp_profile>"`.
  - Fallback Research Methodology: Conduct comprehensive, observable research on BookMyShow, AMC Theatres, Fandango, and Flicks using verified public documentation, live web retrieval, and standards-compliant architectural analysis documented in `RESEARCH_FINDINGS.md`.
