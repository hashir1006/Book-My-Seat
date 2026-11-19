"""
scripts/celery_smoke_test.py
Phase 2C: Comprehensive Celery worker smoke test.
Dispatches a harmless debug task to the running Celery worker via Docker Redis,
verifies execution and result storage in DB 1, and verifies DB preservation.
"""

import os
import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import json
import time
from datetime import datetime, timezone

import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')
django.setup()

from django.conf import settings
from bookmyseat.celery import app, debug_task
from movies.models import Booking, PaymentTransaction, SeatReservation, TicketDeliveryLog
import redis

def run_smoke_test():
    print("=" * 70)
    print("CELERY WORKER SMOKE TEST: PHASE 2C")
    print("=" * 70)

    # 1. Inspect Settings
    broker_url = getattr(settings, 'CELERY_BROKER_URL', '')
    result_backend = getattr(settings, 'CELERY_RESULT_BACKEND', '')
    always_eager = getattr(settings, 'CELERY_TASK_ALWAYS_EAGER', True)

    print(f"1. Settings Verification:")
    print(f"   CELERY_BROKER_URL:        {broker_url}")
    print(f"   CELERY_RESULT_BACKEND:    {result_backend}")
    print(f"   CELERY_TASK_ALWAYS_EAGER: {always_eager}")
    assert always_eager is False, "CELERY_TASK_ALWAYS_EAGER must be False for background execution."
    assert "127.0.0.1:6379/0" in broker_url or "localhost:6379/0" in broker_url, "Broker must use DB 0."
    assert "127.0.0.1:6379/1" in result_backend or "localhost:6379/1" in result_backend, "Backend must use DB 1."

    # 2. Worker Ping & Discovery
    print("\n2. Worker Ping & Inspect:")
    inspect = app.control.inspect()
    ping_resp = inspect.ping()
    print(f"   Worker Ping Response:     {ping_resp}")
    assert ping_resp, "No active Celery worker found responding to ping."
    worker_node = list(ping_resp.keys())[0]
    print(f"   Active Worker Node:       {worker_node}")

    stats = inspect.stats()
    worker_stats = stats.get(worker_node, {}) if stats else {}
    print(f"   Worker PID:               {worker_stats.get('pid')}")
    print(f"   Worker Pool:              {worker_stats.get('pool', {}).get('implementation')}")
    print(f"   Worker Total Processed:   {worker_stats.get('total')}")

    # 3. Baseline Database State
    b_count_before = Booking.objects.count()
    p_count_before = PaymentTransaction.objects.count()
    r_count_before = SeatReservation.objects.count()
    d_count_before = TicketDeliveryLog.objects.count()
    print(f"\n3. Baseline DB Record Counts:")
    print(f"   Bookings: {b_count_before}, Payments: {p_count_before}, Reservations: {r_count_before}, DeliveryLogs: {d_count_before}")

    # 4. Dispatch Background Task
    print("\n4. Dispatching Background Task to Redis Broker (DB 0)...")
    dispatch_time = datetime.now(timezone.utc)
    async_result = debug_task.apply_async(ignore_result=False)
    task_id = async_result.id
    print(f"   Task ID:                  {task_id}")
    print(f"   Initial State:            {async_result.state}")
    print(f"   Dispatched At:            {dispatch_time.isoformat()}")

    # 5. Wait for Worker Execution via Result Backend (DB 1)
    print("\n5. Awaiting Execution by Running Celery Worker...")
    try:
        task_return_value = async_result.get(timeout=10)
        completion_time = datetime.now(timezone.utc)
        print(f"   Final State:              {async_result.state}")
        print(f"   Completed At:             {completion_time.isoformat()}")
        print(f"   Duration:                 {(completion_time - dispatch_time).total_seconds():.3f}s")
        print(f"   Task Return Value:        {task_return_value}")
    except Exception as e:
        print(f"   ERROR: Task did not complete within timeout: {e}")
        sys.exit(1)

    # 6. Verify Result Backend Direct Storage in Redis DB 1
    print("\n6. Inspecting Raw Result in Redis DB 1:")
    r_backend = redis.Redis(host='127.0.0.1', port=6379, db=1)
    meta_key = f"celery-task-meta-{task_id}"
    raw_meta = r_backend.get(meta_key)
    print(f"   Redis DB 1 Key:           {meta_key}")
    if raw_meta:
        meta_dict = json.loads(raw_meta.decode('utf-8'))
        print(f"   Redis DB 1 Stored Meta:   {json.dumps(meta_dict, indent=6)}")
        print(f"   Date Done Recorded:       {meta_dict.get('date_done')}")
        print(f"   Status Recorded:          {meta_dict.get('status')}")
    else:
        print(f"   WARNING: Key {meta_key} not found in DB 1.")

    # 7. Post-Test Worker Stats
    updated_stats = inspect.stats()
    if updated_stats and worker_node in updated_stats:
        print(f"\n7. Worker Stats After Execution:")
        print(f"   Updated Task Totals:      {updated_stats[worker_node].get('total')}")

    # 8. Post-Test Database State Verification
    b_count_after = Booking.objects.count()
    p_count_after = PaymentTransaction.objects.count()
    r_count_after = SeatReservation.objects.count()
    d_count_after = TicketDeliveryLog.objects.count()
    print(f"\n8. Post-Test DB Record Counts:")
    print(f"   Bookings: {b_count_after}, Payments: {p_count_after}, Reservations: {r_count_after}, DeliveryLogs: {d_count_after}")
    assert b_count_before == b_count_after, "Booking count modified!"
    assert p_count_before == p_count_after, "Payment count modified!"
    assert r_count_before == r_count_after, "Reservation count modified!"
    assert d_count_before == d_count_after, "DeliveryLog count modified!"
    print(f"   CONFIRMED: Database completely untouched. Zero side-effects.")

    print("\n" + "=" * 70)
    print("SMOKE TEST COMPLETE: ALL CRITERIA PASSED SUCCESSFULLY")
    print("=" * 70)

if __name__ == '__main__':
    run_smoke_test()
