#!/usr/bin/env python
"""
100,000-Booking Performance Benchmark Script
BookMySeat Admin Analytics Dashboard & Query Aggregation

CRITICAL SAFETY RULE:
This script executes in an ISOLATED temporary database and NEVER alters or writes to db.sqlite3.
"""

import os
import sys
import time
import random
import uuid
from decimal import Decimal
from datetime import datetime, timedelta

# Safety guard: ensure isolated temporary database
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCHMARK_DB_FILE = os.path.join(BASE_DIR, 'temp_benchmark_100k.sqlite3')
os.environ['DATABASE_URL'] = f'sqlite:///{BENCHMARK_DB_FILE}'

# Setup standalone Django environment
sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')

import django
django.setup()

from django.conf import settings
from django.core.management import call_command
from django.db import connection, transaction
from django.utils import timezone


def setup_isolated_db():
    print(f"[*] Initializing isolated benchmark database: {BENCHMARK_DB_FILE}")
    connection.close()
    if os.path.exists(BENCHMARK_DB_FILE):
        try:
            os.remove(BENCHMARK_DB_FILE)
        except OSError:
            pass

    # Ensure connection points to isolated file
    connection.settings_dict['NAME'] = BENCHMARK_DB_FILE
    call_command('migrate', verbosity=0)
    print(f"[+] Isolated database verified and migrated: {connection.settings_dict['NAME']}")


def teardown_isolated_db():
    print(f"[*] Cleaning up isolated benchmark database...")
    connection.close()
    if os.path.exists(BENCHMARK_DB_FILE):
        try:
            os.remove(BENCHMARK_DB_FILE)
            print("[+] Disposable benchmark database removed cleanly.")
        except OSError as e:
            print(f"[-] Could not delete {BENCHMARK_DB_FILE}: {e}")


def run_benchmark():
    from django.contrib.auth.models import User
    from movies.models import Movie, Theater, Seat, ShowSeat, SeatReservation, Booking, PaymentTransaction
    from movies.analytics import (
        parse_date_range,
        get_admin_dashboard_metrics,
        get_revenue_and_booking_trends,
        get_theater_occupancy_stats,
        get_most_booked_movies,
        get_peak_booking_hours
    )

    print("\n" + "=" * 70)
    print("BOOKMYSEAT: 100,000-BOOKING ANALYTICS PERFORMANCE BENCHMARK")
    print("=" * 70)

    # 1. Seed base catalog in isolated database
    print("\n[Phase 1] Seeding isolated catalog (Users, Movies, Theaters, Seats)...")
    t0 = time.perf_counter()

    users = [
        User(username=f"bench_user_{i}", email=f"user_{i}@bench.local")
        for i in range(100)
    ]
    User.objects.bulk_create(users)
    all_users = list(User.objects.all())

    movies = [
        Movie(name=f"Benchmark Blockbuster {i}", rating=8.5, is_published=True)
        for i in range(1, 11)
    ]
    Movie.objects.bulk_create(movies)
    all_movies = list(Movie.objects.all())

    now = timezone.now()
    theaters = []
    for m in all_movies:
        for day in range(30):
            show_time = now - timedelta(days=15) + timedelta(days=day, hours=random.randint(10, 22))
            theaters.append(Theater(movie=m, name=f"Hall {day % 4 + 1}", city="Mumbai", time=show_time))
    Theater.objects.bulk_create(theaters)
    all_theaters = list(Theater.objects.all())

    # Create physical seats for each theater
    seats = []
    for th in all_theaters[:20]:  # Seed detailed seats for first 20 active theaters
        for s_idx in range(50):
            seats.append(Seat(theater=th, seat_number=f"R{(s_idx // 10) + 1}-C{(s_idx % 10) + 1}"))
    Seat.objects.bulk_create(seats)
    all_seats = list(Seat.objects.all())

    # Create ShowSeat records
    show_seats = [
        ShowSeat(theater=s.theater, seat=s, status=ShowSeat.STATUS_AVAILABLE, price=Decimal("250.00"))
        for s in all_seats
    ]
    ShowSeat.objects.bulk_create(show_seats)
    print(f"[+] Base catalog seeded: {len(all_users)} users, {len(all_movies)} movies, {len(all_theaters)} shows, {len(all_seats)} seats in {time.perf_counter() - t0:.2f}s")

    # 2. Bulk generate 100,000 synthetic bookings and transactions
    TARGET_RECORDS = 100000
    BATCH_SIZE = 10000
    print(f"\n[Phase 2] Generating {TARGET_RECORDS:,} synthetic bookings & payment transactions...")
    t_gen_start = time.perf_counter()

    # Pre-create a shared reservation for batch references
    dummy_reservation = SeatReservation.objects.create(
        user=all_users[0],
        theater=all_theaters[0],
        status=SeatReservation.STATUS_CONFIRMED,
        expires_at=now + timedelta(days=365)
    )

    total_created = 0
    # Use batches of 10,000 for fast bulk SQLite inserts
    while total_created < TARGET_RECORDS:
        batch_count = min(BATCH_SIZE, TARGET_RECORDS - total_created)
        batch_theaters = [random.choice(all_theaters) for _ in range(batch_count)]
        
        # 1. Pre-generate Seat batch with explicit IDs
        seats_batch = [
            Seat(id=total_created + i + 10000, theater=batch_theaters[i], seat_number=f"S{total_created + i}")
            for i in range(batch_count)
        ]
        
        # 2. Pre-generate Payments and Bookings in lockstep in memory
        payments_batch = []
        bookings_batch = []
        for b_idx in range(batch_count):
            u = random.choice(all_users)
            days_ago = random.uniform(0, 60)
            booked_dt = now - timedelta(days=days_ago)

            is_paid = random.random() < 0.88
            status_pay = PaymentTransaction.STATUS_PAID if is_paid else PaymentTransaction.STATUS_CANCELLED
            pt_id = uuid.uuid4()

            pt = PaymentTransaction(
                id=pt_id,
                user=u,
                reservation=dummy_reservation,
                amount=Decimal("250.00"),
                currency="INR",
                status=status_pay,
                verified_at=booked_dt if is_paid else None,
                created_at=booked_dt
            )
            payments_batch.append(pt)

            b_status = Booking.STATUS_CONFIRMED if is_paid else Booking.STATUS_CANCELLED
            s = seats_batch[b_idx]
            th = s.theater
            bookings_batch.append(Booking(
                id=total_created + b_idx + 10000,
                user=u,
                seat=s,
                movie=th.movie,
                theater=th,
                reservation=dummy_reservation,
                payment=pt,
                status=b_status,
                booking_reference=f"BMS-{uuid.uuid4().hex[:8].upper()}",
                booked_at=booked_dt
            ))

        # Perform atomic bulk inserts
        with transaction.atomic():
            Seat.objects.bulk_create(seats_batch)
            PaymentTransaction.objects.bulk_create(payments_batch)
            Booking.objects.bulk_create(bookings_batch)

        total_created += batch_count
        print(f"  -> Generated {total_created:,} / {TARGET_RECORDS:,} records...", flush=True)

    t_gen_total = time.perf_counter() - t_gen_start
    print(f"[+] Total {TARGET_RECORDS:,} bookings and payment records generated in {t_gen_total:.2f}s.", flush=True)

    # 3. Benchmark Analytics Queries
    print("\n" + "-" * 70)
    print("[Phase 3] Benchmarking Admin Dashboard ORM Aggregations on 100,000 Records")
    print("-" * 70)

    start_dt, end_dt, s_date, e_date, _ = parse_date_range(
        (now - timedelta(days=30)).strftime('%Y-%m-%d'),
        now.strftime('%Y-%m-%d')
    )

    # Benchmark 1: Core KPI Aggregation
    t1 = time.perf_counter()
    metrics = get_admin_dashboard_metrics(start_dt, end_dt)
    t1_dur = (time.perf_counter() - t1) * 1000
    print(f"1. Executive KPI Summary (Sum, Count, Filter):")
    print(f"   - Execution Time: {t1_dur:.2f} ms")
    print(f"   - Gross Revenue: INR {metrics['gross_revenue']}")
    print(f"   - Confirmed Tickets: {metrics['confirmed_tickets']:,}")
    print(f"   - Cancelled Bookings: {metrics['cancelled_bookings']:,}")

    # Benchmark 2: Revenue & Booking Trends
    t2 = time.perf_counter()
    trends, interval_label = get_revenue_and_booking_trends(start_dt, end_dt)
    t2_dur = (time.perf_counter() - t2) * 1000
    print(f"\n2. Periodic Trend Aggregation ({interval_label} Truncation):")
    print(f"   - Execution Time: {t2_dur:.2f} ms")
    print(f"   - Intervals Computed: {len(trends)}")

    # Benchmark 3: Peak Booking Hours
    t3 = time.perf_counter()
    peak_hours, max_h = get_peak_booking_hours(start_dt, end_dt)
    t3_dur = (time.perf_counter() - t3) * 1000
    print(f"\n3. Peak Hours 24-Bucket Distribution (ExtractHour):")
    print(f"   - Execution Time: {t3_dur:.2f} ms")
    print(f"   - Max Hourly Activity: {max_h:,} tickets")

    # Benchmark 4: Top Movies Ranking
    t4 = time.perf_counter()
    top_movies = get_most_booked_movies(start_dt, end_dt, limit=5)
    t4_dur = (time.perf_counter() - t4) * 1000
    print(f"\n4. Most-Booked Movies (Top 5 Ranking):")
    print(f"   - Execution Time: {t4_dur:.2f} ms")
    print(f"   - #1 Movie: {top_movies[0]['name']} ({top_movies[0]['tickets_sold']:,} tickets)")

    # 4. EXPLAIN QUERY PLAN verification
    print("\n" + "-" * 70)
    print("[Phase 4] Database Index Utilization Analysis (EXPLAIN QUERY PLAN)")
    print("-" * 70)
    with connection.cursor() as cursor:
        cursor.execute(
            "EXPLAIN QUERY PLAN SELECT COUNT(*) FROM movies_booking "
            "WHERE status = 'CONFIRMED' AND booked_at BETWEEN %s AND %s",
            [start_dt, end_dt]
        )
        plan = cursor.fetchall()
        print("Query Plan (Booking Date & Status Index):")
        for row in plan:
            print(f"   {row}")

        cursor.execute(
            "EXPLAIN QUERY PLAN SELECT SUM(amount) FROM movies_paymenttransaction "
            "WHERE status = 'PAID' AND verified_at BETWEEN %s AND %s",
            [start_dt, end_dt]
        )
        plan_pay = cursor.fetchall()
        print("Query Plan (Payment Verified & Status Index):")
        for row in plan_pay:
            print(f"   {row}")

    print("\n" + "=" * 70)
    print(f"BENCHMARK COMPLETE: Total Dashboard Aggregation Suite Executed in {t1_dur + t2_dur + t3_dur + t4_dur:.2f} ms")
    print("=" * 70)


if __name__ == '__main__':
    try:
        setup_isolated_db()
        run_benchmark()
    finally:
        teardown_isolated_db()
