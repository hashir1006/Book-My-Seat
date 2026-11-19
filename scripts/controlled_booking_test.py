"""
scripts/controlled_booking_test.py
Phase 4: Controlled Live Booking-to-Ticket Email End-to-End Test.
Executes ONE controlled booking through the standard application UI/view layer,
observes Celery task execution, Brevo SMTP delivery, and idempotency protection.
"""

import os
import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import json
import time
from datetime import datetime
from django.utils import timezone as dj_timezone

import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')
django.setup()

from django.conf import settings

from django.test import Client
from django.contrib.auth.models import User
from movies.models import Theater, Seat, ShowSeat, Booking, PaymentTransaction, TicketDeliveryLog, SeatReservation
from bookmyseat.celery import app

def run_controlled_test():
    print("=" * 72)
    print("PHASE 4: CONTROLLED LIVE BOOKING-TO-TICKET EMAIL END-TO-END TEST")
    print("=" * 72)

    # 1. Step 1: Pre-test Audit
    user = User.objects.filter(username='hashir1006').first()
    assert user is not None, "Test user 'hashir1006' not found!"
    assert user.email, "Test user has no email address configured!"
    print(f"1. Test User Audit:")
    print(f"   Username:   {user.username}")
    print(f"   Email:      {user.email}")
    print(f"   Is Active:  {user.is_active}")

    # Find candidate theater and available seat
    theater = Theater.objects.filter(time__gte=dj_timezone.now()).select_related('movie').first()
    assert theater is not None, "No upcoming theater shows found!"
    
    avail_show_seat = ShowSeat.objects.filter(theater=theater, status=ShowSeat.STATUS_AVAILABLE).select_related('seat').first()
    assert avail_show_seat is not None, "No available seats found in show!"
    seat = avail_show_seat.seat

    print(f"\n2. Target Show & Seat Audit:")
    print(f"   Theater ID:    {theater.id} ({theater.name})")
    print(f"   Movie:         {theater.movie.name}")
    print(f"   Show Time:     {theater.time}")
    print(f"   Seat ID:       {seat.id} (Seat Number: {seat.seat_number})")
    print(f"   ShowSeat Price: Rs. {avail_show_seat.price}")

    b_before = Booking.objects.count()
    p_before = PaymentTransaction.objects.count()
    d_before = TicketDeliveryLog.objects.count()
    print(f"\n3. Baseline DB Counts:")
    print(f"   Bookings: {b_before}, Payments: {p_before}, DeliveryLogs: {d_before}")

    # 2. Step 2: Execute Genuine Checkout via Client
    print("\n4. Executing Checkout Flow via Django Client...")
    client = Client()
    client.force_login(user)

    # Step 2a: Reserve Seat
    reserve_url = f"/movies/theater/{theater.id}/seats/reserve-api/"
    resp_reserve = client.post(
        reserve_url,
        data=json.dumps({'seats': [seat.id]}),
        content_type='application/json'
    )
    assert resp_reserve.status_code == 200, f"Reservation failed: {resp_reserve.content}"
    reserve_data = resp_reserve.json()
    assert reserve_data.get('success') is True, f"Reserve API returned error: {reserve_data}"
    reservation_id = reserve_data['reservation_id']
    print(f"   [OK] Seat Reserved. Reservation ID: {reservation_id}")

    # Step 2b: Initiate Payment & Generate Payload
    pay_url = f"/movies/reservations/{reservation_id}/pay/"
    resp_pay = client.get(pay_url)
    assert resp_pay.status_code == 200, f"Payment checkout view failed: {resp_pay.status_code}"
    payment = PaymentTransaction.objects.filter(reservation_id=reservation_id).first()
    assert payment is not None, "PaymentTransaction was not created!"
    print(f"   [OK] PaymentTransaction Created: {payment.id} (Amount: Rs. {payment.amount})")

    import hmac
    import hashlib
    gateway_order_id = payment.gateway_order_id
    sim_payment_id = f"pay_sim_{payment.id.hex[:12]}"
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
    if key_secret:
        msg = f"{gateway_order_id}|{sim_payment_id}".encode('utf-8')
        sim_signature = hmac.new(key_secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()
    else:
        sim_signature = "mock_test_signature_valid"

    print(f"   [OK] Order ID: {gateway_order_id} | Payment ID: {sim_payment_id}")

    # Step 2c: Submit Payment Callback (triggers server-side verification and booking confirmation)
    print("\n5. Submitting Payment Callback (Cryptographic HMAC-SHA256 Verification)...")
    callback_url = f"/movies/payments/{payment.id}/callback/"
    resp_callback = client.post(
        callback_url,
        data={
            'razorpay_order_id': gateway_order_id,
            'razorpay_payment_id': sim_payment_id,
            'razorpay_signature': sim_signature,
        }
    )
    print(f"   Callback Response Status: {resp_callback.status_code} (Redirect: {resp_callback.get('Location', '')})")
    assert resp_callback.status_code == 302, f"Payment callback failed with status {resp_callback.status_code}"
    assert 'success' in resp_callback.get('Location', ''), "Payment callback did not redirect to success page!"

    # Refresh payment & bookings
    payment.refresh_from_db()
    assert payment.status == PaymentTransaction.STATUS_PAID, f"Payment status is {payment.status}, expected PAID!"
    print(f"   [OK] Payment Verified Server-Side -> Status: {payment.status}")

    new_bookings = list(Booking.objects.filter(payment=payment))
    assert len(new_bookings) > 0, "No bookings found for confirmed payment!"
    booking = new_bookings[0]
    booking_ref = booking.booking_reference
    print(f"   [OK] Booking Confirmed -> ID: {booking.id} | Ref: {booking_ref} | Token: {booking.ticket_token[:8]}***")
    print(f"   [OK] Seat Status in DB: is_booked={booking.seat.is_booked}")

    # 3. Step 3 & 4: Observe Celery Execution & TicketDeliveryLog Lifecycle
    print("\n6. Observing Celery Background Delivery Execution...")
    idempotency_key = f"ticket_email_{booking_ref}"
    
    # Poll TicketDeliveryLog for up to 25 seconds for the Celery worker to complete
    log = None
    max_wait = 25
    poll_start = time.time()
    while time.time() - poll_start < max_wait:
        log = TicketDeliveryLog.objects.filter(idempotency_key=idempotency_key).first()
        if log and log.status == TicketDeliveryLog.STATUS_SENT:
            break
        time.sleep(1)

    assert log is not None, f"TicketDeliveryLog was not created for {idempotency_key}!"
    print(f"   TicketDeliveryLog Ref:      {log.booking_reference}")
    print(f"   TicketDeliveryLog Status:   {log.status}")
    print(f"   TicketDeliveryLog Attempts: {log.attempts}")
    print(f"   TicketDeliveryLog Sent At:  {log.sent_at}")
    print(f"   TicketDeliveryLog Error:    {log.error_message}")
    assert log.status == TicketDeliveryLog.STATUS_SENT, f"Expected STATUS_SENT, got {log.status} (Error: {log.error_message})"
    print(f"   [OK] Celery Background Worker picked up task and Brevo SMTP accepted the ticket email!")

    # 4. Step 5: Verification of PDF and QR
    print("\n7. Verifying Ticket Pass Artifacts:")
    verif_url = booking.get_verification_url()
    print(f"   Verification URL Host: {verif_url.split('/movies/')[0]}")
    print(f"   Verification URL Path: /movies/{verif_url.split('/movies/')[1][:20]}***")
    
    from movies.tickets import generate_ticket_pdf
    pdf_bytes = generate_ticket_pdf(booking)
    print(f"   Generated PDF Size:    {len(pdf_bytes)} bytes")
    print(f"   PDF Header Check:      {pdf_bytes[:8]}")
    assert pdf_bytes.startswith(b'%PDF-'), "PDF bytes do not begin with %PDF header!"
    print("   [OK] PDF Generated successfully from real database records.")

    # 5. Step 6: Verify Idempotency Protection
    print("\n8. Testing Idempotency Protection on Duplicate Dispatch...")
    from movies.emails import send_ticket_confirmation_email
    duplicate_result = send_ticket_confirmation_email(booking_ref)
    log_after_dup = TicketDeliveryLog.objects.filter(idempotency_key=idempotency_key).first()
    print(f"   Duplicate Dispatch Call Result: {duplicate_result}")
    print(f"   Attempts Count After Duplicate: {log_after_dup.attempts} (Unchanged)")
    assert log_after_dup.attempts == log.attempts, "Attempt count was incremented on duplicate dispatch!"
    print("   [OK] Idempotency Verified: Duplicate send skipped cleanly without duplicate email transmission.")

    # 6. Final Record Count Delta
    b_after = Booking.objects.count()
    p_after = PaymentTransaction.objects.count()
    d_after = TicketDeliveryLog.objects.count()
    print(f"\n9. Database Record Audit:")
    print(f"   Bookings:     {b_before} -> {b_after} (+{b_after - b_before})")
    print(f"   Payments:     {p_before} -> {p_after} (+{p_after - p_before})")
    print(f"   DeliveryLogs: {d_before} -> {d_after} (+{d_after - d_before})")

    print("\n" + "=" * 72)
    print("PHASE 4 CONTROLLED TEST COMPLETED SUCCESSFULLY")
    print("=" * 72)

if __name__ == '__main__':
    run_controlled_test()
