import os
import sys
import time

BASE_DIR = r"c:\Users\hashir\OneDrive\Desktop\MHSSCE\Projects\djnago-bookmyshow-clone-main"
sys.path.insert(0, BASE_DIR)
os.chdir(BASE_DIR)

import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')
django.setup()

from movies.models import PaymentTransaction, Booking, TicketDeliveryLog, PaymentEventLog, SeatReservation

initial_booking_count = Booking.objects.count()
initial_payment_count = PaymentTransaction.objects.count()
initial_log_count = TicketDeliveryLog.objects.count()
initial_event_count = PaymentEventLog.objects.count()

print(f"=== INITIAL STATE (BASELINE) ===")
print(f"Bookings: {initial_booking_count} | Payments: {initial_payment_count} | DeliveryLogs: {initial_log_count} | WebhookEvents: {initial_event_count}")
print("Monitoring for new test checkout transaction... (Waiting for payment completion)")

start_time = time.time()
new_payment = None

# Poll for up to 90 seconds
while time.time() - start_time < 90:
    recent_payments = PaymentTransaction.objects.filter(
        created_at__gte=django.utils.timezone.now() - django.utils.timezone.timedelta(minutes=3)
    ).order_by('-created_at')

    if recent_payments.exists():
        p = recent_payments.first()
        if p.status == PaymentTransaction.STATUS_PAID:
            new_payment = p
            break
    time.sleep(2)

if not new_payment:
    print("No newly paid transaction detected within monitoring window.")
    sys.exit(0)

print("\n=== STAGE 3: PAYMENT VERIFICATION EVIDENCE ===")
print(f"Payment ID: {str(new_payment.id)[:8]}... (UUID)")
print(f"Razorpay Order ID: {new_payment.gateway_order_id[:10]}***")
print(f"Razorpay Payment ID: {new_payment.gateway_payment_id[:10]}***" if new_payment.gateway_payment_id else "None")
print(f"Amount: ₹{new_payment.amount} {new_payment.currency}")
print(f"PaymentTransaction Status: {new_payment.status}")
print(f"Verified At: {new_payment.verified_at}")

print("\n=== STAGE 4: BOOKING & SEAT VERIFICATION ===")
bookings = Booking.objects.filter(payment=new_payment)
print(f"Bookings created: {bookings.count()}")
for b in bookings:
    masked_ref = f"{b.booking_reference[:4]}****" if b.booking_reference else "N/A"
    print(f"Booking ID: {b.id} | Masked Ref: {masked_ref} | Status: {b.status}")
    print(f"Seat: {b.seat.seat_number} (is_booked: {b.seat.is_booked})")
    print(f"Movie: {b.movie.name} | Theater: {b.theater.name}")
    print(f"Ticket Token Present: {bool(b.ticket_token)}")

print("\n=== STAGE 5: CELERY & EMAIL DELIVERY VERIFICATION ===")
time.sleep(3) # allow celery worker to process if needed
logs = TicketDeliveryLog.objects.filter(booking_reference=bookings.first().booking_reference) if bookings.exists() else []
for log in logs:
    print(f"DeliveryLog ID: {log.id} | Status: {log.status} | Attempts: {log.attempt_count}")
    print(f"Recipient: {log.recipient_email[:3]}***@***")
    print(f"PDF Size: {log.pdf_size_bytes} bytes")
    print(f"Provider Message ID: {log.provider_message_id[:10]}***" if log.provider_message_id else "None")
    print(f"Sent At: {log.sent_at}")

print("\n=== STAGE 6: WEBHOOK EVENTS RECEIVED ===")
recent_events = PaymentEventLog.objects.filter(
    processed_at__gte=django.utils.timezone.now() - django.utils.timezone.timedelta(minutes=3)
)
print(f"Recent webhook events received: {recent_events.count()}")
for evt in recent_events:
    print(f"Event ID: {evt.event_id[:10]}*** | Type: {evt.event_type} | Status: {evt.status}")

print("\n=== STAGE 7: DATABASE RECORD AUDIT ===")
print(f"New Bookings: {Booking.objects.count() - initial_booking_count} (Expected: 1)")
print(f"New Payments: {PaymentTransaction.objects.count() - initial_payment_count} (Expected: 1)")
print(f"New DeliveryLogs: {TicketDeliveryLog.objects.count() - initial_log_count} (Expected: 1)")

