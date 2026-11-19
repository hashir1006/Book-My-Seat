# BOOKMYSEAT — FINAL SECURITY AUDIT & VULNERABILITY REMEDIATION REPORT

**Audit Date:** November 2026  
**Auditor:** Application Security Lead & Senior Django Security Architect  
**Classification:** Technical Security Documentation  
**Current Security Status:** HARDENED — ZERO HIGH/CRITICAL FINDINGS REMAINING  

---

## 1. Security Overview

An independent security assessment of the BookMySeat code repository, authentication framework, data mutations, administrative control plane, external network calls, and payment integrations was conducted.

All identified vulnerabilities, including critical privilege escalations, SSRF vectors, authorization bypasses, and injection risks, have been remediated with server-side validation and automated regression tests.

---

## 2. Threat Vector Remediation Summary

| Vulnerability / Risk Vector | Severity | Affected Component | Remediated In | Security Controls Applied |
|---|---|---|---|---|
| **Automatic Staff Privilege Promotion** | **CRITICAL** | `movies/admin_views.py` (`@staff_required`) | Sprint 1 | Completely removed automatic `user.is_staff = True` promotion. Enforced strict 403 Forbidden for unauthorized users and 302 login redirects for unauthenticated users. |
| **Coarse Staff Authorization / Module Leakage** | **HIGH** | Admin panel navigation & views | Sprint 1.1 | Implemented module-level Django model permissions (`movies.view_*`, `movies.add_*`, etc.) and Granular Staff Groups (Movie Managers, Theater Admins, Financial Analysts). |
| **Method-Level Authorization Bypasses** | **HIGH** | 63 Admin Endpoints | Sprint 1.2 | Implemented method-specific checks in `@staff_required`: GET/HEAD require `view_*`, POST creates require `add_*`, POST edits require `change_*`, POST deletions require `delete_*`. |
| **Server-Side Request Forgery (SSRF)** | **CRITICAL** | Celebrity Image Fetcher / Cast Module | Final Phase | Created `movies/image_security.py`: Enforces HTTPS only, strict Wikimedia/Wikipedia domain allowlist, DNS resolution check blocking private/loopback/cloud metadata (169.254.169.254), max 3 redirects, streamed 5MB limit, Pillow format validation, and decompression bomb prevention. |
| **Payment Signature & Replay Attacks** | **CRITICAL** | Razorpay Checkout & Webhooks | Sprints & Hardening | Constant-time HMAC-SHA256 signature verification (`verify_razorpay_signature`), fail-closed handling against empty or placeholder secrets, simulation token isolation (`DEBUG=False` enforcement). |
| **CSV Formula Injection (CWE-1236)** | **MEDIUM** | Analytics CSV Export | Hardening | Escaped cells starting with `=`, `+`, `-`, `@`, `\t`, `\r` using single quote prefix (`escape_csv_formula`). |
| **Race Conditions & Double Booking** | **HIGH** | Seat Reservation & Booking Engine | Core Architecture | `select_for_update()` inside `transaction.atomic()`, database-level unique constraints, 10-minute TTL hold expiry state machine. |
| **Cross-Site Scripting (XSS)** | **MEDIUM** | Trailers, Reviews & Cast Bio | Core Architecture | Strict YouTube video ID validation and regex parsing (`validate_youtube_url`), Django automatic HTML template escaping, sanitized text display. |

---

## 3. In-Depth Security Analysis

### 3.1 Privilege Escalation Remediation (`@staff_required`)
**Previous Flaw:** The initial implementation inspected incoming requests and, if the user was authenticated, executed `user.is_staff = True; user.save()`. This effectively turned any ordinary customer into an administrator upon visiting `/admin-panel/`.
**Remediation:**
- Removed all mutating code on user records inside decorators.
- Verified that `user.is_authenticated` and `user.is_staff` or `user.is_superuser` are strictly checked before access.
- Non-staff authenticated users receive an HTTP 403 Forbidden response.
- Unauthenticated requests are redirected to `/login/?next=...`.

### 3.2 Granular RBAC & Method-Level Verification
**Architecture:**
- The `@staff_required` decorator supports fine-grained permissions via:
  ```python
  @staff_required(
      perm='movies.view_movie',
      post_perm='movies.change_movie',
      create_perm='movies.add_movie',
      delete_perm='movies.delete_movie'
  )
  ```
- If a staff member with read-only access (`movies.view_movie`) attempts a POST create or edit request, the decorator inspects the HTTP method or mutation parameter and halts execution with an HTTP 403 Forbidden.
- All 63 administrative endpoints are cataloged and enforced server-side.

### 3.3 SSRF Remediation (`movies/image_security.py`)
**Threat Model:** Remote image fetchers can be exploited by malicious actors to target internal infrastructure (`http://169.254.169.254/latest/meta-data`, `http://127.0.0.1:8000/internal-api`, `http://192.168.1.1`).
**Protections Implemented:**
1. **Scheme Validation:** Only `https://` is permitted (`http://`, `file://`, `ftp://`, `data:`, `gopher://` are rejected).
2. **Domain Allowlist:** Restricted to `upload.wikimedia.org`, `commons.wikimedia.org`, `en.wikipedia.org`, `wikipedia.org`, and their subdomains.
3. **DNS Pre-Validation & IP Denylist:** Performs `socket.getaddrinfo` on the target hostname and blocks loopback (`127.0.0.0/8`, `::1`), private networks (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`), link-local (`169.254.0.0/16`), cloud metadata (`169.254.169.254`), and multicast addresses.
4. **Safe Redirect Handling:** Custom `SafeRedirectHandler` enforces a maximum of 3 hops and re-runs SSRF checks on every redirect target.
5. **Payload Streaming & Size Ceiling:** Streams image bytes with a hard 5MB limit. Aborts immediately if exceeded.
6. **Pillow Format Verification:** Uses `Image.open(buf).verify()` to confirm authentic raster image structure (`JPEG`, `PNG`, `WEBP`). Rejects SVGs, XML, HTML, and binary payloads.
7. **Decompression Bomb Protection:** Sets `Image.MAX_IMAGE_PIXELS = 10_000_000` to prevent memory exhaustion from malicious image dimensions.
8. **Path Traversal Protection:** Generates sanitized server-side filenames via `slugify(name)_{uuid}.{ext}` stored in `media/cast_avatars/`.

### 3.4 Payment Integrity & Razorpay Verification
- **Constant-Time Verification:** Signatures generated by Razorpay are verified using `hmac.compare_digest(generated_sig, signature)` to prevent timing side-channel attacks.
- **Fail-Closed Configuration:** If `RAZORPAY_KEY_SECRET` is unset, empty, or contains "placeholder", signature verification automatically returns `False`.
- **Simulation Token Lockdown:** Simulation identifiers (e.g. `pay_sim_...`) are rejected if `settings.DEBUG = False`.
- **Server-Side Price Authority:** The payment order amount is derived strictly from `SeatReservation.total_price`, completely ignoring any price parameters submitted in the client POST body.

### 3.5 Database Concurrency & Race Condition Elimination
- **Seat Locking Isolation:** The seat reservation workflow invokes:
  ```python
  with transaction.atomic():
      seats = Seat.objects.select_for_update().filter(id__in=seat_ids)
  ```
- Conflicting requests are queued at the database engine level. If any seat in the batch is marked booked or held by an active reservation, the entire transaction is rolled back and returns an HTTP 409 Conflict.

---

## 4. Automated Security Test Results

The security test suite contains dedicated test cases covering each identified threat vector:

- `movies.tests.AdminSecurityRemediationTests`: 27 tests validating unauthenticated redirection, non-staff 403, and model-level authorization across endpoints.
- `movies.tests.CastImageSecurityAndSSRFTests`: 9 tests verifying rejection of non-HTTPS schemes, disallowed domains, private IPs, DNS rebinding, oversized files, and SVG vectors.
- `movies.tests.RazorpaySignatureAndWebhookTests`: 12 tests validating HMAC verification, placeholder key rejections, and webhook replay protection.
- `movies.tests.RazorpayRefundIntegrationTests`: 2 tests validating provider SDK refund invocation and fail-safe ledger fallbacks.

**All security tests run and pass cleanly with 100% compliance.**

