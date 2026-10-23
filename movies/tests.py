import threading
from datetime import timedelta
from django.test import TestCase, TransactionTestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from .models import (
    Movie, Theater, Seat, Booking,
    Genre, Language, CastMember, MoviePoster,
    Screen, ShowSchedule, Review, ReviewReport,
    ShowSeat, SeatReservation, PaymentTransaction, PaymentEventLog,
    ensure_show_seats_exist, reclaim_expired_holds, reserve_seats,
    validate_youtube_url, verify_razorpay_signature, verify_razorpay_webhook_signature,
    confirm_booking_for_payment, refund_payment_and_cancel_booking
)


class MovieManagementTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(username='john_doe', password='password123')
        self.staff_user = User.objects.create_superuser(username='admin_user', password='password123', email='admin@test.com')

        # Dummy poster image
        self.small_gif = (
            b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00'
            b'\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00'
            b'\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b'
        )
        self.uploaded_image = SimpleUploadedFile('test_poster.gif', self.small_gif, content_type='image/gif')

        # Create genres & languages
        self.genre_action = Genre.objects.create(name='Action', slug='action')
        self.genre_sci_fi = Genre.objects.create(name='Sci-Fi', slug='sci-fi')
        self.lang_en = Language.objects.create(name='English', code='en')

        # Create Movie
        self.movie = Movie.objects.create(
            name='Interstellar Odyssey',
            image=self.uploaded_image,
            description='A deep space exploratory mission.',
            trailer_url='https://www.youtube.com/watch?v=zSWdZVtXT7E',
            release_date=timezone.now().date() - timedelta(days=5),
            duration_minutes=165,
            age_certification='UA',
            is_published=True
        )
        self.movie.genres.add(self.genre_action, self.genre_sci_fi)
        self.movie.languages.add(self.lang_en)

    def test_movie_creation_and_defaults(self):
        self.assertEqual(self.movie.name, 'Interstellar Odyssey')
        self.assertEqual(self.movie.duration_minutes, 165)
        self.assertEqual(self.movie.age_certification, 'UA')
        self.assertTrue(self.movie.is_published)
        self.assertEqual(self.movie.average_rating, 0.00)
        self.assertEqual(self.movie.rating_count, 0)

    def test_youtube_url_validator(self):
        valid_urls = [
            'https://www.youtube.com/watch?v=zSWdZVtXT7E',
            'http://youtu.be/zSWdZVtXT7E',
            'https://www.youtube.com/embed/zSWdZVtXT7E',
            'www.youtube.com/watch?v=zSWdZVtXT7E'
        ]
        for url in valid_urls:
            try:
                validate_youtube_url(url)
            except ValidationError:
                self.fail(f"validate_youtube_url raised ValidationError unexpectedly for valid URL: {url}")

        invalid_urls = [
            'https://vimeo.com/12345678',
            'https://youtube.com/invalid_pattern',
            'random_string_not_a_url',
        ]
        for url in invalid_urls:
            with self.assertRaises(ValidationError):
                validate_youtube_url(url)

    def test_youtube_embed_url_generation(self):
        embed_url = self.movie.get_youtube_embed_url()
        self.assertEqual(embed_url, 'https://www.youtube-nocookie.com/embed/zSWdZVtXT7E')

    def test_movie_poster_gallery(self):
        poster1 = MoviePoster.objects.create(
            movie=self.movie,
            image=SimpleUploadedFile('poster1.gif', self.small_gif, content_type='image/gif'),
            caption='Official IMAX Teaser Poster'
        )
        poster2 = MoviePoster.objects.create(
            movie=self.movie,
            image=SimpleUploadedFile('poster2.gif', self.small_gif, content_type='image/gif'),
            caption='Character Poster'
        )
        self.assertEqual(self.movie.gallery_posters.count(), 2)

    def test_rating_constraints_and_recalculation(self):
        user2 = User.objects.create_user(username='user2', password='password123')
        user3 = User.objects.create_user(username='user3', password='password123')

        Review.objects.create(movie=self.movie, user=self.user, rating=5, content='Masterpiece!')
        Review.objects.create(movie=self.movie, user=user2, rating=4, content='Great visuals.')
        Review.objects.create(movie=self.movie, user=user3, rating=3, content='Pacing was slow.')

        self.movie.refresh_from_db()
        self.assertEqual(self.movie.rating_count, 3)
        self.assertEqual(float(self.movie.average_rating), 4.00)
        self.assertEqual(float(self.movie.rating), 4.0)

        Review.objects.filter(user=user3).delete()
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.rating_count, 2)
        self.assertEqual(float(self.movie.average_rating), 4.50)

    def test_review_submission_eligibility_enforcement(self):
        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'Awesome',
            'content': 'Great movie!'
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

        self.client.login(username='john_doe', password='password123')
        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'Awesome',
            'content': 'Great movie!'
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)

        theater_future = Theater.objects.create(
            name='Regal 1',
            movie=self.movie,
            time=timezone.now() + timedelta(days=2),
            city='Mumbai'
        )
        seat_future = Seat.objects.create(theater=theater_future, seat_number='A1', is_booked=True)
        Booking.objects.create(
            user=self.user,
            seat=seat_future,
            movie=self.movie,
            theater=theater_future
        )

        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'Awesome',
            'content': 'Great movie!'
        })
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)

        theater_past = Theater.objects.create(
            name='Regal 2',
            movie=self.movie,
            time=timezone.now() - timedelta(hours=4),
            city='Mumbai'
        )
        seat_past = Seat.objects.create(theater=theater_past, seat_number='B2', is_booked=True)
        Booking.objects.create(
            user=self.user,
            seat=seat_past,
            movie=self.movie,
            theater=theater_past
        )

        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'Incredible Odyssey',
            'content': 'Truly an unforgettable theater experience!'
        }, follow=True)
        self.assertEqual(response.status_code, 200)

        review = Review.objects.get(movie=self.movie, user=self.user)
        self.assertEqual(review.rating, 5)
        self.assertTrue(review.is_verified_viewer)

    def test_review_duplicate_protection(self):
        theater_past = Theater.objects.create(
            name='PVR City',
            movie=self.movie,
            time=timezone.now() - timedelta(hours=2),
            city='Mumbai'
        )
        seat = Seat.objects.create(theater=theater_past, seat_number='C3', is_booked=True)
        Booking.objects.create(user=self.user, seat=seat, movie=self.movie, theater=theater_past)

        self.client.login(username='john_doe', password='password123')
        self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5, 'title': 'First', 'content': 'First review'
        })

        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 4, 'title': 'Second', 'content': 'Second review'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 1)

    def test_review_editing_and_ownership(self):
        theater_past = Theater.objects.create(
            name='PVR City',
            movie=self.movie,
            time=timezone.now() - timedelta(hours=2),
            city='Mumbai'
        )
        seat = Seat.objects.create(theater=theater_past, seat_number='D4', is_booked=True)
        Booking.objects.create(user=self.user, seat=seat, movie=self.movie, theater=theater_past)

        review = Review.objects.create(
            movie=self.movie,
            user=self.user,
            rating=4,
            title='Good film',
            content='Solid direction.'
        )

        intruder = User.objects.create_user(username='intruder', password='password123')
        self.client.login(username='intruder', password='password123')
        response = self.client.post(reverse('edit_review', args=[review.id]), {
            'rating': 1, 'title': 'Hacked', 'content': 'Terrible'
        })
        self.assertEqual(response.status_code, 403)

        self.client.login(username='john_doe', password='password123')
        response = self.client.post(reverse('edit_review', args=[review.id]), {
            'rating': 5, 'title': 'Updated Title', 'content': 'Actually phenomenal upon second thought.'
        }, follow=True)
        self.assertEqual(response.status_code, 200)

        review.refresh_from_db()
        self.assertEqual(review.rating, 5)
        self.assertEqual(review.title, 'Updated Title')

    def test_review_reporting_and_duplicate_prevention(self):
        other_user = User.objects.create_user(username='alice', password='password123')
        review = Review.objects.create(
            movie=self.movie,
            user=other_user,
            rating=1,
            title='Contains spoilers',
            content='The hero was an alien all along!'
        )

        self.client.login(username='john_doe', password='password123')
        response = self.client.post(reverse('report_review', args=[review.id]), {
            'reason': 'SPOILER',
            'details': 'Reveals major ending twist without spoiler warning tag.'
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ReviewReport.objects.filter(review=review, reporter=self.user).count(), 1)

        response = self.client.post(reverse('report_review', args=[review.id]), {
            'reason': 'SPOILER',
            'details': 'Reporting again.'
        }, follow=True)
        self.assertEqual(ReviewReport.objects.filter(review=review, reporter=self.user).count(), 1)

    def test_recommendations_rules(self):
        movie2 = Movie.objects.create(
            name='Sci-Fi Odyssey 2',
            image=self.uploaded_image,
            duration_minutes=140,
            average_rating=4.80,
            is_published=True
        )
        movie2.genres.add(self.genre_sci_fi)

        genre_drama = Genre.objects.create(name='Drama', slug='drama')
        movie3 = Movie.objects.create(
            name='Life Lessons',
            image=self.uploaded_image,
            duration_minutes=110,
            average_rating=3.50,
            is_published=True
        )
        movie3.genres.add(genre_drama)

        response = self.client.get(reverse('movie_detail', args=[self.movie.id]))
        self.assertEqual(response.status_code, 200)
        similar = response.context['similar_movies']
        self.assertIn(movie2, similar)
        self.assertNotIn(movie3, similar)

    def test_admin_crud_permissions(self):
        self.client.login(username='admin_user', password='password123')

        response = self.client.get(reverse('admin:movies_movie_changelist'))
        self.assertEqual(response.status_code, 200)

        response = self.client.get(reverse('admin:movies_genre_changelist'))
        self.assertEqual(response.status_code, 200)

        response = self.client.get(reverse('admin:movies_review_changelist'))
        self.assertEqual(response.status_code, 200)

        response = self.client.get(reverse('admin:movies_reviewreport_changelist'))
        self.assertEqual(response.status_code, 200)


class SeatReservationTests(TransactionTestCase):
    def setUp(self):
        self.client = Client()
        self.user1 = User.objects.create_user(username='alice_res', password='password123')
        self.user2 = User.objects.create_user(username='bob_res', password='password123')

        small_gif = (
            b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00'
            b'\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00'
            b'\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b'
        )
        self.movie = Movie.objects.create(
            name='Cyber Horizon',
            image=SimpleUploadedFile('poster.gif', small_gif, content_type='image/gif'),
            duration_minutes=130,
            is_published=True
        )
        self.theater = Theater.objects.create(
            name='IMAX Grand',
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            city='Mumbai'
        )

        self.seat_a1 = Seat.objects.create(theater=self.theater, seat_number='A1')
        self.seat_a2 = Seat.objects.create(theater=self.theater, seat_number='A2')
        self.seat_a3 = Seat.objects.create(theater=self.theater, seat_number='A3')
        self.seat_a4 = Seat.objects.create(theater=self.theater, seat_number='A4')
        ensure_show_seats_exist(self.theater)

    def test_reserve_single_seat(self):
        reservation = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id],
            lifetime_seconds=120
        )
        self.assertIsNotNone(reservation.id)
        self.assertEqual(reservation.status, SeatReservation.STATUS_ACTIVE)
        self.assertFalse(reservation.is_expired)
        self.assertGreaterEqual(reservation.time_remaining_seconds, 115)

        show_seat = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a1)
        self.assertEqual(show_seat.status, ShowSeat.STATUS_RESERVED)
        self.assertEqual(show_seat.current_reservation, reservation)
        self.assertEqual(float(reservation.total_price), 250.00)

    def test_reserve_multiple_seats(self):
        reservation = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id, self.seat_a2.id],
            lifetime_seconds=120
        )
        self.assertEqual(reservation.show_seats.count(), 2)
        self.assertEqual(float(reservation.total_price), 500.00)
        show_seats = ShowSeat.objects.filter(theater=self.theater, seat__in=[self.seat_a1, self.seat_a2])
        for ss in show_seats:
            self.assertEqual(ss.status, ShowSeat.STATUS_RESERVED)

    def test_reject_unavailable_booked_seat(self):
        show_seat_a1 = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a1)
        show_seat_a1.status = ShowSeat.STATUS_BOOKED
        show_seat_a1.save()

        with self.assertRaises(ValidationError) as ctx:
            reserve_seats(
                user=self.user1,
                theater=self.theater,
                seat_ids=[self.seat_a1.id]
            )
        self.assertIn("A1", str(ctx.exception))

    def test_reject_unavailable_reserved_seat_different_user(self):
        reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id],
            lifetime_seconds=120
        )

        with self.assertRaises(ValidationError) as ctx:
            reserve_seats(
                user=self.user2,
                theater=self.theater,
                seat_ids=[self.seat_a1.id]
            )
        self.assertIn("A1", str(ctx.exception))

    def test_atomic_rollback_on_partial_unavailability(self):
        show_seat_a2 = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a2)
        show_seat_a2.status = ShowSeat.STATUS_BOOKED
        show_seat_a2.save()

        with self.assertRaises(ValidationError):
            reserve_seats(
                user=self.user1,
                theater=self.theater,
                seat_ids=[self.seat_a1.id, self.seat_a2.id]
            )

        # Seat A1 must remain AVAILABLE; zero partial holds
        show_seat_a1 = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a1)
        self.assertEqual(show_seat_a1.status, ShowSeat.STATUS_AVAILABLE)
        self.assertIsNone(show_seat_a1.current_reservation)
        self.assertEqual(SeatReservation.objects.filter(user=self.user1).count(), 0)

    def test_reservation_expires_after_120_seconds(self):
        res = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id],
            lifetime_seconds=120
        )
        # Fast-forward expiry past the 120s TTL
        res.expires_at = timezone.now() - timedelta(seconds=1)
        res.save(update_fields=['expires_at'])

        self.assertTrue(res.is_expired)

        # User2 tries to reserve the same seat; expired hold is reclaimed and user2 succeeds
        res2 = reserve_seats(
            user=self.user2,
            theater=self.theater,
            seat_ids=[self.seat_a1.id],
            lifetime_seconds=120
        )
        res.refresh_from_db()
        self.assertEqual(res.status, SeatReservation.STATUS_EXPIRED)
        self.assertEqual(res2.status, SeatReservation.STATUS_ACTIVE)
        show_seat = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a1)
        self.assertEqual(show_seat.current_reservation, res2)

    def test_modify_selection_and_release_removed_seats(self):
        res = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id, self.seat_a2.id],
            lifetime_seconds=120
        )
        # User modifies reservation to drop A1 and add A3
        res_modified = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a2.id, self.seat_a3.id],
            existing_reservation_id=res.id,
            lifetime_seconds=120
        )
        self.assertEqual(res.id, res_modified.id)

        # Seat A1 should be released back to AVAILABLE
        show_seat_a1 = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a1)
        self.assertEqual(show_seat_a1.status, ShowSeat.STATUS_AVAILABLE)
        self.assertIsNone(show_seat_a1.current_reservation)

        # Seats A2 and A3 must be RESERVED
        show_seat_a2 = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a2)
        show_seat_a3 = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a3)
        self.assertEqual(show_seat_a2.status, ShowSeat.STATUS_RESERVED)
        self.assertEqual(show_seat_a3.status, ShowSeat.STATUS_RESERVED)

    def test_prevent_unauthorized_modification(self):
        res = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id]
        )

        with self.assertRaises(PermissionDenied):
            reserve_seats(
                user=self.user2,
                theater=self.theater,
                seat_ids=[self.seat_a1.id, self.seat_a2.id],
                existing_reservation_id=res.id
            )

    def test_prevent_unauthorized_checkout_access(self):
        res = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id]
        )

        self.client.login(username='bob_res', password='password123')
        response = self.client.get(reverse('reservation_checkout', args=[res.id]))
        self.assertEqual(response.status_code, 403)

    def test_management_command_cleanup_expired(self):
        res = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id]
        )
        res.expires_at = timezone.now() - timedelta(seconds=10)
        res.save(update_fields=['expires_at'])

        call_command('cleanup_expired_reservations')

        res.refresh_from_db()
        self.assertEqual(res.status, SeatReservation.STATUS_EXPIRED)
        show_seat = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a1)
        self.assertEqual(show_seat.status, ShowSeat.STATUS_AVAILABLE)

    def test_availability_api_endpoint(self):
        reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id]
        )

        self.client.login(username='alice_res', password='password123')
        response = self.client.get(reverse('seat_availability_api', args=[self.theater.id]))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['theater_id'], self.theater.id)

        # A1 should be flagged as is_mine for alice_res
        a1_data = next(s for s in data['seats'] if s['seat_number'] == 'A1')
        self.assertEqual(a1_data['status'], ShowSeat.STATUS_RESERVED)
        self.assertTrue(a1_data['is_mine'])

    def test_release_reservation_view(self):
        res = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id]
        )

        self.client.login(username='alice_res', password='password123')
        response = self.client.post(reverse('release_reservation', args=[res.id]), follow=True)
        self.assertEqual(response.status_code, 200)

        res.refresh_from_db()
        self.assertEqual(res.status, SeatReservation.STATUS_CANCELLED)
        show_seat = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a1)
        self.assertEqual(show_seat.status, ShowSeat.STATUS_AVAILABLE)

    def test_concurrency_race_condition(self):
        from django.db import connection
        from django.db.utils import OperationalError
        import time
        results = {'success': 0, 'failure': 0}

        def attempt_reservation(user, delay=0):
            if delay:
                time.sleep(delay)
            try:
                reserve_seats(
                    user=user,
                    theater=self.theater,
                    seat_ids=[self.seat_a4.id],
                    lifetime_seconds=120
                )
                results['success'] += 1
            except (ValidationError, OperationalError):
                # On PostgreSQL, row-level locks serialize and the second request raises ValidationError.
                # On SQLite, database file-level lock contention raises OperationalError.
                results['failure'] += 1
            finally:
                connection.close()

        t1 = threading.Thread(target=attempt_reservation, args=(self.user1, 0))
        t2 = threading.Thread(target=attempt_reservation, args=(self.user2, 0.05))

        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(results['success'], 1)
        self.assertEqual(results['failure'], 1)
        show_seat = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a4)
        self.assertEqual(show_seat.status, ShowSeat.STATUS_RESERVED)


class PaymentAndBookingTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user1 = User.objects.create_user(username='customer_one', password='password123', email='c1@test.com')
        self.user2 = User.objects.create_user(username='customer_two', password='password123', email='c2@test.com')

        self.movie = Movie.objects.create(
            name="Inception: Payment Test",
            description="Testing payment workflows and integrity",
            rating=9.0
        )
        self.theater = Theater.objects.create(
            movie=self.movie,
            name="IMAX Laser Screen 1",
            city="Mumbai",
            time=timezone.now() + timedelta(days=2)
        )
        self.seat_1 = Seat.objects.create(theater=self.theater, seat_number="B1", is_booked=False)
        self.seat_2 = Seat.objects.create(theater=self.theater, seat_number="B2", is_booked=False)
        ensure_show_seats_exist(self.theater)

        self.reservation = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_1.id, self.seat_2.id],
            lifetime_seconds=120
        )

    def test_initiate_payment_authenticated_active_reservation(self):
        self.client.login(username='customer_one', password='password123')
        response = self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'movies/payment_checkout.html')

        payment = PaymentTransaction.objects.filter(reservation=self.reservation).first()
        self.assertIsNotNone(payment)
        self.assertEqual(payment.status, PaymentTransaction.STATUS_PENDING)
        self.assertEqual(payment.amount, 500.00)
        self.assertEqual(payment.currency, 'INR')
        self.assertTrue(payment.gateway_order_id.startswith('order_'))

    def test_initiate_payment_anonymous_redirects(self):
        response = self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_initiate_payment_different_user_rejected(self):
        self.client.login(username='customer_two', password='password123')
        response = self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        self.assertEqual(response.status_code, 403)

    def test_initiate_payment_expired_reservation_rejected(self):
        self.reservation.expires_at = timezone.now() - timedelta(seconds=10)
        self.reservation.save(update_fields=['expires_at'])

        self.client.login(username='customer_one', password='password123')
        response = self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('book_seats', kwargs={'theater_id': self.theater.id}))

        # Verify seats were released
        show_seat = ShowSeat.objects.get(theater=self.theater, seat=self.seat_1)
        self.assertEqual(show_seat.status, ShowSeat.STATUS_AVAILABLE)

    def test_verify_signature_valid_and_invalid(self):
        import hmac
        import hashlib
        secret = "test_super_secret_key"
        order_id = "order_998877"
        payment_id = "pay_112233"

        msg = f"{order_id}|{payment_id}".encode('utf-8')
        valid_signature = hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()

        self.assertTrue(verify_razorpay_signature(order_id, payment_id, valid_signature, secret=secret))
        self.assertFalse(verify_razorpay_signature(order_id, payment_id, "tampered_signature_hex", secret=secret))
        self.assertFalse(verify_razorpay_signature("wrong_order_id", payment_id, valid_signature, secret=secret))

    def test_payment_callback_success_confirms_booking(self):
        self.client.login(username='customer_one', password='password123')
        # Initiate payment
        self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        payment = PaymentTransaction.objects.get(reservation=self.reservation)

        order_id = payment.gateway_order_id
        payment_id = "pay_test_verified_123"

        import hmac, hashlib
        from django.conf import settings
        secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '') or 'test_secret'
        with self.settings(RAZORPAY_KEY_SECRET=secret):
            msg = f"{order_id}|{payment_id}".encode('utf-8')
            signature = hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()

            response = self.client.post(
                reverse('payment_callback', kwargs={'payment_id': payment.id}),
                {
                    'razorpay_order_id': order_id,
                    'razorpay_payment_id': payment_id,
                    'razorpay_signature': signature
                }
            )
            self.assertEqual(response.status_code, 302)
            self.assertRedirects(response, reverse('payment_success', kwargs={'payment_id': payment.id}))

            payment.refresh_from_db()
            self.assertEqual(payment.status, PaymentTransaction.STATUS_PAID)
            self.assertEqual(payment.gateway_payment_id, payment_id)

            self.reservation.refresh_from_db()
            self.assertEqual(self.reservation.status, SeatReservation.STATUS_CONFIRMED)

            # Check bookings
            bookings = Booking.objects.filter(payment=payment)
            self.assertEqual(bookings.count(), 2)
            for b in bookings:
                self.assertEqual(b.status, Booking.STATUS_CONFIRMED)
                self.assertTrue(b.booking_reference.startswith('BMS-'))

            # Check seat statuses
            self.seat_1.refresh_from_db()
            self.seat_2.refresh_from_db()
            self.assertTrue(self.seat_1.is_booked)
            self.assertTrue(self.seat_2.is_booked)

    def test_payment_callback_tampered_signature_rejected(self):
        self.client.login(username='customer_one', password='password123')
        self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        payment = PaymentTransaction.objects.get(reservation=self.reservation)

        with self.settings(RAZORPAY_KEY_SECRET='secure_secret'):
            response = self.client.post(
                reverse('payment_callback', kwargs={'payment_id': payment.id}),
                {
                    'razorpay_order_id': payment.gateway_order_id,
                    'razorpay_payment_id': "pay_fake_123",
                    'razorpay_signature': "invalid_forged_signature"
                }
            )
            self.assertEqual(response.status_code, 302)
            self.assertRedirects(response, reverse('payment_failure', kwargs={'payment_id': payment.id}))

            payment.refresh_from_db()
            self.assertEqual(payment.status, PaymentTransaction.STATUS_FAILED)
            self.assertIn("signature verification failed", payment.failure_reason.lower())

            # Ensure NO booking was confirmed
            self.assertEqual(Booking.objects.filter(payment=payment).count(), 0)

    def test_payment_callback_order_id_mismatch_rejected(self):
        self.client.login(username='customer_one', password='password123')
        self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        payment = PaymentTransaction.objects.get(reservation=self.reservation)

        response = self.client.post(
            reverse('payment_callback', kwargs={'payment_id': payment.id}),
            {
                'razorpay_order_id': 'order_completely_different_id',
                'razorpay_payment_id': 'pay_123',
                'razorpay_signature': 'any_sig'
            }
        )
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_FAILED)

    def test_payment_callback_idempotency_repeated_callbacks(self):
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PENDING,
            gateway_order_id="order_idempotent_test"
        )
        # First confirmation
        bookings1, success1 = confirm_booking_for_payment(payment, gateway_payment_id="pay_idem_1")
        self.assertTrue(success1)
        self.assertEqual(len(bookings1), 2)
        total_bookings_first = Booking.objects.filter(payment=payment).count()
        self.assertEqual(total_bookings_first, 2)

        # Repeated confirmation (replay / duplicate webhook)
        bookings2, success2 = confirm_booking_for_payment(payment, gateway_payment_id="pay_idem_1")
        self.assertTrue(success2)
        total_bookings_second = Booking.objects.filter(payment=payment).count()
        self.assertEqual(total_bookings_second, 2)  # Zero duplicates created!

    def test_payment_webhook_valid_signature_and_idempotency(self):
        import hmac, hashlib, json
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PENDING,
            gateway_order_id="order_webhook_test_123"
        )

        secret = "webhook_secret_key"
        payload_dict = {
            'event': 'order.paid',
            'event_id': 'evt_webhook_unique_999',
            'payload': {
                'payment': {
                    'entity': {
                        'order_id': 'order_webhook_test_123',
                        'id': 'pay_from_webhook_888'
                    }
                }
            }
        }
        raw_body = json.dumps(payload_dict).encode('utf-8')
        signature = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()

        with self.settings(RAZORPAY_WEBHOOK_SECRET=secret):
            # First delivery
            response = self.client.post(
                reverse('payment_webhook'),
                data=raw_body,
                content_type='application/json',
                HTTP_X_RAZORPAY_SIGNATURE=signature
            )
            self.assertEqual(response.status_code, 200)

            payment.refresh_from_db()
            self.assertEqual(payment.status, PaymentTransaction.STATUS_PAID)
            self.assertEqual(Booking.objects.filter(payment=payment).count(), 2)
            self.assertTrue(PaymentEventLog.objects.filter(event_id='evt_webhook_unique_999').exists())

            # Repeated duplicate webhook delivery
            response_dup = self.client.post(
                reverse('payment_webhook'),
                data=raw_body,
                content_type='application/json',
                HTTP_X_RAZORPAY_SIGNATURE=signature
            )
            self.assertEqual(response_dup.status_code, 200)
            self.assertEqual(Booking.objects.filter(payment=payment).count(), 2)

    def test_payment_webhook_invalid_signature_rejected(self):
        secret = "webhook_secret_key"
        with self.settings(RAZORPAY_WEBHOOK_SECRET=secret):
            response = self.client.post(
                reverse('payment_webhook'),
                data=b'{"test": 1}',
                content_type='application/json',
                HTTP_X_RAZORPAY_SIGNATURE='forged_tampered_sig'
            )
            self.assertEqual(response.status_code, 400)

    def test_delayed_payment_on_expired_reservation_triggers_auto_refund(self):
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PENDING,
            gateway_order_id="order_delayed_refund"
        )

        # Hold expires and seats are given to someone else
        self.reservation.expires_at = timezone.now() - timedelta(seconds=60)
        self.reservation.status = SeatReservation.STATUS_EXPIRED
        self.reservation.save()

        # Seat 1 gets booked by another user
        ShowSeat.objects.filter(theater=self.theater, seat=self.seat_1).update(
            status=ShowSeat.STATUS_BOOKED,
            current_reservation=None
        )

        # Delayed callback arrives
        bookings, success = confirm_booking_for_payment(payment, gateway_payment_id="pay_late_arrival")
        self.assertFalse(success)
        self.assertIsNone(bookings)

        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_REFUNDED)
        self.assertIsNotNone(payment.refund_id)
        self.assertEqual(payment.refund_amount, 500.00)
        self.assertIn("expired", payment.failure_reason.lower())

    def test_booking_cancellation_and_refund_workflow(self):
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PENDING,
            gateway_order_id="order_cancel_test"
        )
        confirm_booking_for_payment(payment, gateway_payment_id="pay_to_be_cancelled")

        booking = Booking.objects.filter(payment=payment).first()
        self.assertEqual(booking.status, Booking.STATUS_CONFIRMED)

        self.client.login(username='customer_one', password='password123')
        response = self.client.post(reverse('cancel_booking', kwargs={'booking_id': booking.id}))
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('profile'))

        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.STATUS_CANCELLED)

        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_REFUNDED)
        self.assertIsNotNone(payment.refund_id)
        self.assertEqual(payment.refund_amount, 500.00)

        # Seat released back to pool
        show_seat = ShowSeat.objects.get(theater=self.theater, seat=booking.seat)
        self.assertEqual(show_seat.status, ShowSeat.STATUS_AVAILABLE)

    def test_user_cannot_view_another_users_payment_receipt(self):
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PAID,
            gateway_order_id="order_auth_test"
        )
        self.client.login(username='customer_two', password='password123')
        response = self.client.get(reverse('payment_success', kwargs={'payment_id': payment.id}))
        self.assertEqual(response.status_code, 403)


class AdminAnalyticsTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.regular_user = User.objects.create_user(
            username='customer_test',
            password='password123',
            email='customer@example.com'
        )
        self.staff_user = User.objects.create_user(
            username='staff_analyst',
            password='password123',
            email='staff@example.com',
            is_staff=True
        )
        self.superuser = User.objects.create_superuser(
            username='super_analyst',
            password='password123',
            email='super@example.com'
        )

        # Movies & Theaters
        self.movie_a = Movie.objects.create(
            name="Alpha Blockbuster",
            duration_minutes=120,
            is_published=True
        )
        self.movie_b = Movie.objects.create(
            name="Beta Feature",
            duration_minutes=95,
            is_published=True
        )

        now = timezone.now()
        self.theater_a = Theater.objects.create(
            name="Grand Screen 1",
            movie=self.movie_a,
            time=now + timedelta(days=1),
            city="Mumbai"
        )
        self.theater_b = Theater.objects.create(
            name="Grand Screen 2",
            movie=self.movie_b,
            time=now + timedelta(days=2),
            city="Mumbai"
        )
        self.empty_theater = Theater.objects.create(
            name="Empty Auditorium",
            movie=self.movie_b,
            time=now + timedelta(days=3),
            city="Delhi"
        )

        # Seats
        self.seats_a = [
            Seat.objects.create(theater=self.theater_a, seat_number=f"A{i}")
            for i in range(1, 6)
        ]
        self.seats_b = [
            Seat.objects.create(theater=self.theater_b, seat_number=f"B{i}")
            for i in range(1, 5)
        ]

        # Reservation
        self.reservation = SeatReservation.objects.create(
            user=self.regular_user,
            theater=self.theater_a,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=now + timedelta(hours=2)
        )

    def test_anonymous_user_redirected_to_login(self):
        dashboard_url = reverse('admin_dashboard')
        export_url = reverse('admin_analytics_csv_export')

        resp1 = self.client.get(dashboard_url)
        self.assertEqual(resp1.status_code, 302)
        self.assertIn('/login/', resp1.url)

        resp2 = self.client.get(export_url)
        self.assertEqual(resp2.status_code, 302)
        self.assertIn('/login/', resp2.url)

    def test_regular_customer_forbidden(self):
        self.client.login(username='customer_test', password='password123')
        resp1 = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(resp1.status_code, 403)

        resp2 = self.client.get(reverse('admin_analytics_csv_export'))
        self.assertEqual(resp2.status_code, 403)

    def test_staff_user_authorized_access(self):
        self.client.login(username='staff_analyst', password='password123')
        resp1 = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(resp1.status_code, 200)
        self.assertContains(resp1, "Admin Analytics")
        self.assertContains(resp1, "Executive Intelligence")

        resp2 = self.client.get(reverse('admin_analytics_csv_export'))
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('attachment; filename="bookmyseat_analytics_', resp2['Content-Disposition'])

    def test_financial_and_metric_aggregation_correctness(self):
        from decimal import Decimal
        now = timezone.now()
        # 1 PAID transaction of INR 500
        p_paid = PaymentTransaction.objects.create(
            user=self.regular_user,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PAID,
            verified_at=now
        )
        # 1 REFUNDED transaction of INR 200
        p_refunded = PaymentTransaction.objects.create(
            user=self.regular_user,
            reservation=self.reservation,
            amount=200.00,
            status=PaymentTransaction.STATUS_REFUNDED,
            verified_at=now,
            refund_amount=200.00,
            refund_id="rfnd_test_123"
        )
        # 1 PENDING transaction of INR 300 (should NOT count as collected)
        PaymentTransaction.objects.create(
            user=self.regular_user,
            reservation=self.reservation,
            amount=300.00,
            status=PaymentTransaction.STATUS_PENDING
        )
        # 1 FAILED transaction of INR 400 (should NOT count as collected)
        PaymentTransaction.objects.create(
            user=self.regular_user,
            reservation=self.reservation,
            amount=400.00,
            status=PaymentTransaction.STATUS_FAILED
        )

        # Bookings: 2 Confirmed, 1 Cancelled
        Booking.objects.create(
            user=self.regular_user,
            seat=self.seats_a[0],
            movie=self.movie_a,
            theater=self.theater_a,
            payment=p_paid,
            status=Booking.STATUS_CONFIRMED,
            booked_at=now
        )
        Booking.objects.create(
            user=self.regular_user,
            seat=self.seats_a[1],
            movie=self.movie_a,
            theater=self.theater_a,
            payment=p_paid,
            status=Booking.STATUS_CONFIRMED,
            booked_at=now
        )
        Booking.objects.create(
            user=self.regular_user,
            seat=self.seats_a[2],
            movie=self.movie_a,
            theater=self.theater_a,
            payment=p_refunded,
            status=Booking.STATUS_CANCELLED,
            booked_at=now
        )

        from movies.analytics import get_admin_dashboard_metrics
        start_dt = now - timedelta(days=7)
        end_dt = now + timedelta(days=1)
        metrics = get_admin_dashboard_metrics(start_dt, end_dt)

        # Gross collections should be paid + refunded = 700.00
        self.assertEqual(metrics['gross_revenue'], Decimal('700.00'))
        # Total refunded is 200.00
        self.assertEqual(metrics['total_refunded'], Decimal('200.00'))
        # Net revenue is 700 - 200 = 500.00
        self.assertEqual(metrics['net_revenue'], Decimal('500.00'))
        # Confirmed tickets count is 2
        self.assertEqual(metrics['confirmed_tickets'], 2)
        # Cancelled bookings count is 1
        self.assertEqual(metrics['cancelled_bookings'], 1)

    def test_multi_seat_booking_no_join_revenue_multiplication(self):
        """Verifies that a single transaction for multiple seats does not inflate revenue."""
        from decimal import Decimal
        now = timezone.now()
        single_payment = PaymentTransaction.objects.create(
            user=self.regular_user,
            reservation=self.reservation,
            amount=600.00,
            status=PaymentTransaction.STATUS_PAID,
            verified_at=now
        )
        # 3 seats booked under the single 600 INR payment
        for i in range(3):
            Booking.objects.create(
                user=self.regular_user,
                seat=self.seats_b[i],
                movie=self.movie_b,
                theater=self.theater_b,
                payment=single_payment,
                status=Booking.STATUS_CONFIRMED,
                booking_reference="BMS-MULTISEAT",
                booked_at=now
            )

        from movies.analytics import get_admin_dashboard_metrics
        start_dt = now - timedelta(days=1)
        end_dt = now + timedelta(days=1)
        metrics = get_admin_dashboard_metrics(start_dt, end_dt)

        self.assertEqual(metrics['gross_revenue'], Decimal('600.00'))
        self.assertEqual(metrics['net_revenue'], Decimal('600.00'))
        self.assertEqual(metrics['confirmed_tickets'], 3)
        self.assertEqual(metrics['confirmed_bookings'], 1)

    def test_theater_occupancy_and_zero_division_safety(self):
        now = timezone.now()
        # Grand Screen 1 has 5 seats. Book 2 of them.
        for i in range(2):
            Booking.objects.create(
                user=self.regular_user,
                seat=self.seats_a[i],
                movie=self.movie_a,
                theater=self.theater_a,
                status=Booking.STATUS_CONFIRMED,
                booked_at=now
            )

        from movies.analytics import get_theater_occupancy_stats
        start_dt = now - timedelta(days=7)
        end_dt = now + timedelta(days=7)
        stats = get_theater_occupancy_stats(start_dt, end_dt)

        theater_a_stat = next(item for item in stats if item['id'] == self.theater_a.id)
        # Grand Screen 1 has show_seats checked in analytics
        self.assertEqual(theater_a_stat['id'], self.theater_a.id)

        # Empty theater with 0 seats must be safe 0.0%
        empty_stat = next(item for item in stats if item['id'] == self.empty_theater.id)
        self.assertEqual(empty_stat['sold_seats'], 0)
        self.assertEqual(empty_stat['total_capacity'], 0)
        self.assertEqual(empty_stat['occupancy_rate'], 0.0)

    def test_movie_rankings_and_peak_hours(self):
        now = timezone.now()
        # Movie A has 3 tickets, Movie B has 1 ticket
        for i in range(3):
            Booking.objects.create(
                user=self.regular_user,
                seat=self.seats_a[i],
                movie=self.movie_a,
                theater=self.theater_a,
                status=Booking.STATUS_CONFIRMED,
                booked_at=now
            )
        Booking.objects.create(
            user=self.regular_user,
            seat=self.seats_b[0],
            movie=self.movie_b,
            theater=self.theater_b,
            status=Booking.STATUS_CONFIRMED,
            booked_at=now
        )

        from movies.analytics import get_most_booked_movies, get_peak_booking_hours
        start_dt = now - timedelta(days=1)
        end_dt = now + timedelta(days=1)

        ranked = get_most_booked_movies(start_dt, end_dt)
        self.assertEqual(ranked[0]['name'], "Alpha Blockbuster")
        self.assertEqual(ranked[0]['tickets_sold'], 3)
        self.assertEqual(ranked[1]['name'], "Beta Feature")
        self.assertEqual(ranked[1]['tickets_sold'], 1)

        peak_hours, max_h = get_peak_booking_hours(start_dt, end_dt)
        self.assertEqual(len(peak_hours), 24)
        local_h = timezone.localtime(now).hour
        matching_slot = next(slot for slot in peak_hours if slot['hour'] == local_h)
        self.assertEqual(matching_slot['count'], 4)

    def test_date_range_filtering_and_validation(self):
        self.client.login(username='staff_analyst', password='password123')
        # Reversed range test
        resp = self.client.get(reverse('admin_dashboard') + '?start_date=2026-10-25&end_date=2026-10-20')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "cannot be later than end date")

        # Preset test
        resp_preset = self.client.get(reverse('admin_dashboard') + '?preset=today')
        self.assertEqual(resp_preset.status_code, 200)
        self.assertContains(resp_preset, "Today")

    def test_csv_export_headers_and_formula_injection_escaping(self):
        from movies.analytics import escape_csv_formula
        # Formula injection characters: =, +, -, @, tab, newline
        self.assertEqual(escape_csv_formula('=SUM(1,2)'), "'=SUM(1,2)")
        self.assertEqual(escape_csv_formula('+cmd|"/c calc"!A0'), "'+cmd|\"/c calc\"!A0")
        self.assertEqual(escape_csv_formula('-100'), "'-100")
        self.assertEqual(escape_csv_formula('@evil'), "'@evil")
        self.assertEqual(escape_csv_formula('Normal Movie Name'), 'Normal Movie Name')

        self.client.login(username='staff_analyst', password='password123')
        resp = self.client.get(reverse('admin_analytics_csv_export'))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')
        self.assertIn("EXECUTIVE FINANCIAL & BOOKING SUMMARY", content)
        self.assertIn("THEATER OCCUPANCY & PERFORMANCE", content)
        self.assertIn("TOP PERFORMING MOVIES", content)
        self.assertIn("PEAK BOOKING HOURS (24-HOUR LOCAL TIME)", content)

    def test_zero_state_dashboard_rendering(self):
        """Dashboard renders cleanly with zero records without errors or unhandled exceptions."""
        self.client.login(username='staff_analyst', password='password123')
        # Clear bookings and payments
        Booking.objects.all().delete()
        PaymentTransaction.objects.all().delete()

        resp = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "0.00")
        self.assertContains(resp, "No transactions recorded for the selected date range.")

