import os
import sys
import uuid
from decimal import Decimal

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')

import django
django.setup()

from django.test import Client
from django.contrib.auth.models import User
from django.utils import timezone
from movies.models import Movie, Theater, Seat, ShowSeat, SeatReservation, PaymentTransaction, Booking, verify_razorpay_signature
import hmac, hashlib
from django.conf import settings

def run_e2e():
    print("=" * 60)
    print("STARTING END-TO-END BOOKING FLOW FOR SHIDDAT")
    print("=" * 60)

    # 1. User
    user = User.objects.filter(username='hashir1006').first()
    if not user:
        user = User.objects.first()
    print(f"Patron: {user.username} ({user.email})")

    # 2. Movie
    movie = Movie.objects.get(slug='shiddat')
    print(f"Movie: {movie.name} (ID: {movie.id})")
    print(f"Trailer URL: {movie.trailer_url}")
    print(f"Video ID: {movie.get_youtube_video_id()}")
    assert movie.get_youtube_video_id() == 'vSIdhL_IQIU', "Trailer ID mismatch!"

    # 3. Theater & Show Date/Time
    theaters = Theater.objects.filter(movie=movie, city='Mumbai', time__gte=timezone.now()).order_by('time')
    theater = theaters.first()
    if not theater:
        theater = Theater.objects.filter(movie=movie).order_by('time').first()
    print(f"Selected Theater: {theater.name}")
    print(f"Location: {theater.city}")
    print(f"Showtime: {theater.time.strftime('%A, %d %b %Y at %I:%M %p')}")

    # 4. Seat Selection
    # Find available seats in row C or D
    available_show_seats = ShowSeat.objects.filter(
        theater=theater,
        status=ShowSeat.STATUS_AVAILABLE
    ).select_related('seat')

    selected_seats = [ss for ss in available_show_seats if ss.seat.seat_number in ['C4', 'C5']]
    if len(selected_seats) < 2:
        selected_seats = list(available_show_seats[:2])

    seat_numbers = [ss.seat.seat_number for ss in selected_seats]
    seat_ids = [ss.seat.id for ss in selected_seats]
    print(f"Selected Seats: {seat_numbers}")

    # 5. Execute using Django Client (logged in as user)
    client = Client()
    client.force_login(user)

    # Step A: Movie Details Page
    res_movie = client.get(f'/movies/{movie.id}/')
    assert res_movie.status_code == 200, f"Movie detail returned {res_movie.status_code}"
    print(f"Step 1: Movie detail page loaded successfully (HTTP 200)")

    # Step B: Theaters Listing Page for Date
    show_date_str = theater.time.date().strftime('%Y-%m-%d')
    res_theaters = client.get(f'/movies/{movie.id}/theaters/?date={show_date_str}')
    assert res_theaters.status_code == 200, f"Theaters listing returned {res_theaters.status_code}"
    print(f"Step 2: Theater showtimes page loaded successfully for {show_date_str} (HTTP 200)")

    # Step C: Seat Selection Page
    res_seatmap = client.get(f'/movies/theater/{theater.id}/seats/book/')
    assert res_seatmap.status_code == 200, f"Seat map returned {res_seatmap.status_code}"
    print(f"Step 3: Interactive seat selection page loaded (HTTP 200)")

    # Step D: Reserve Seats via API
    import json
    res_reserve = client.post(
        f'/movies/theater/{theater.id}/seats/reserve-api/',
        data=json.dumps({'seats': seat_ids}),
        content_type='application/json'
    )
    assert res_reserve.status_code == 200, f"Reserve API returned {res_reserve.status_code}"
    reserve_data = res_reserve.json()
    assert reserve_data.get('success'), f"Reservation failed: {reserve_data}"
    reservation_id = reserve_data['reservation_id']
    total_price = reserve_data['total_price']
    print(f"Step 4: Seats reserved successfully! Reservation ID: {reservation_id}, Total: ₹{total_price}")

    # Step E: Checkout Page
    res_checkout = client.get(f'/movies/reservations/{reservation_id}/checkout/')
    assert res_checkout.status_code == 200, f"Checkout page returned {res_checkout.status_code}"
    print(f"Step 5: Checkout page loaded with reservation summary (HTTP 200)")

    # Step F: Initiate Payment View
    res_initiate = client.get(f'/movies/reservations/{reservation_id}/pay/')
    print(f"res_initiate status: {res_initiate.status_code}")
    if res_initiate.status_code in [301, 302]:
        print(f"res_initiate redirected to: {res_initiate.url}")
        res_initiate = client.get(res_initiate.url)
        print(f"Followed redirect status: {res_initiate.status_code}")
    payment_ctx = PaymentTransaction.objects.filter(reservation_id=reservation_id).order_by('-created_at').first()
    print(f"Found PaymentTransaction: {payment_ctx.id}, Order: {payment_ctx.gateway_order_id}")
    gateway_order_id = payment_ctx.gateway_order_id
    amount_in_paise = int(payment_ctx.amount * 100)
    print(f"Step 6: Payment initialized! Gateway Order ID: {gateway_order_id}, Amount: {amount_in_paise} paise")

    # Step G: Payment Callback Verification (Simulation)
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
    sim_payment_id = f"pay_test_{uuid.uuid4().hex[:12]}"
    if key_secret:
        msg = f"{gateway_order_id}|{sim_payment_id}".encode('utf-8')
        sim_signature = hmac.new(key_secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()
    else:
        sim_signature = "mock_test_signature_valid"

    res_callback = client.post(
        f'/movies/payments/{payment_ctx.id}/callback/',
        data={
            'razorpay_order_id': gateway_order_id,
            'razorpay_payment_id': sim_payment_id,
            'razorpay_signature': sim_signature,
        },
        follow=True
    )
    assert res_callback.status_code == 200, f"Callback returned {res_callback.status_code}"
    print(f"Step 7: Payment verified and confirmed! (HTTP 200)")

    # Step H: Verify Database State
    payment_ctx.refresh_from_db()
    assert payment_ctx.status == PaymentTransaction.STATUS_PAID, f"Payment status: {payment_ctx.status}"
    
    confirmed_bookings = Booking.objects.filter(payment=payment_ctx)
    print(f"Step 8: Confirmed Bookings count: {confirmed_bookings.count()}")
    for b in confirmed_bookings:
        print(f"   -> Booking Ref: {b.booking_reference}, Movie: {b.movie.name}, Seat: {b.seat.seat_number}, Status: {b.status}")

    # Step I: Check My Bookings Page
    res_my_bookings = client.get('/my-bookings/')
    assert res_my_bookings.status_code == 200, f"My Bookings returned {res_my_bookings.status_code}"
    assert 'Shiddat' in res_my_bookings.content.decode('utf-8'), "Shiddat not found in My Bookings!"
    print(f"Step 9: My Bookings page displays confirmed Shiddat tickets!")

    print("=" * 60)
    print("END-TO-END FLOW COMPLETED 100% SUCCESSFULLY!")
    print("=" * 60)

if __name__ == '__main__':
    run_e2e()
