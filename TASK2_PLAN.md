# Task 2: Smart Seat Reservation Implementation Plan & Acceptance Checklist

**Feature:** Smart Show-Specific Seat Reservation System with 120-Second TTL Hold  
**Author:** Senior Full-Stack Django Architect & Security Engineer  
**Date:** October 24, 2026  

---

## 1. Scope & Architectural Objectives

1. **Show-Specific Seat Inventory:**
   - Decouple seat availability from static theater seats so a seat's status (`AVAILABLE`, `RESERVED`, `BOOKED`) is strictly bound to a specific showtime.
   - Introduce `ShowSeat` model bridging `(theater, seat)` with uniqueness constraint.
   - Maintain backward compatibility with existing `Seat` and `Booking` models.

2. **Temporary 120-Second Reservation Hold:**
   - Introduce `SeatReservation` model with UUID primary key, `user`, `theater`, `status` (`ACTIVE`, `CONFIRMED`, `EXPIRED`, `CANCELLED`), `created_at`, and `expires_at` (120-second TTL).
   - Atomic multi-seat selection with consistent row locking order (`select_for_update()`) to prevent deadlocks under PostgreSQL/production databases.
   - All-or-nothing rollback: if any seat in a multi-seat batch is unavailable, no partial locks remain.

3. **Active Selection Modification & Ownership:**
   - Allow a user to modify their active reservation (adding or dropping seats).
   - Removed seats are released atomically back to `AVAILABLE`.
   - Prevent unauthorized modification: users can only modify reservations they own (enforce HTTP 403 Forbidden).

4. **Self-Healing Expiry & Background Cleanup:**
   - Reclaim expired holds on every availability read and reservation write.
   - Implement `python manage.py cleanup_expired_reservations` management command for crontab/schedulers.
   - Prepare Celery task integration hook.

5. **Live Seat Map & Handoff:**
   - JSON API endpoint for live polling of seat states.
   - Interactive SVG/CSS responsive seat map with visual states: Available (green/outline), Selected (primary/blue), Reserved (warning/amber with countdown), Booked (dark/disabled).
   - Safe reservation handoff page to Payment Gateway (Task 3).

---

## 2. Acceptance Checklist

- [ ] `ShowSeat` model created with `unique_together = ('theater', 'seat')` and status choices (`AVAILABLE`, `RESERVED`, `BOOKED`).
- [ ] `SeatReservation` model created with UUID, owner, theater, status, and 120s TTL `expires_at`.
- [ ] Database migrations generated and applied cleanly without breaking existing data.
- [ ] `transaction.atomic()` and `select_for_update()` applied with numerical seat ID ordering.
- [ ] Multi-seat atomic reservation: all requested seats reserved or entire transaction rolled back.
- [ ] Seat modification: dropping a seat releases it atomically; adding requires availability.
- [ ] Ownership security: modifying another user's reservation raises `PermissionDenied` (403).
- [ ] Expired hold recovery: unexpired reservations hold seats; expired reservations (>= 120s) are automatically reclaimed.
- [ ] Management command `cleanup_expired_reservations` implemented and functional.
- [ ] Live availability API endpoint `/movies/theater/<id>/seats/availability/` returning real-time status.
- [ ] Reservation handoff checkout view `/movies/reservations/<id>/checkout/`.
- [ ] Responsive seat selection UI with countdown timer, visual states, and error handling.
- [ ] Comprehensive automated tests for single-seat, multi-seat, collision, rollback, expiration, ownership, and concurrency.
- [ ] All Task 1 tests still passing (zero regressions).
