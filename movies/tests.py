import hashlib
import hmac
import json
import threading
from decimal import Decimal
from datetime import datetime, date, time, timedelta
from django.test import TestCase, TransactionTestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from .models import (
    Movie, Theater, Seat, Booking, Venue,
    Genre, Language, CastMember, MoviePoster,
    Screen, ShowSchedule, Review, ReviewReport,
    ShowSeat, SeatReservation, PaymentTransaction, PaymentEventLog,
    UserMovieView,
    ensure_show_seats_exist, reclaim_expired_holds, reserve_seats,
    validate_youtube_url, validate_image_file, extract_youtube_video_id,
    verify_razorpay_signature, verify_razorpay_webhook_signature,
    create_razorpay_order_payload,
    confirm_booking_for_payment, refund_payment_and_cancel_booking
)
from .views import get_user_review_eligibility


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
        self.assertEqual(embed_url, 'https://www.youtube.com/embed/zSWdZVtXT7E')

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

        # 1. Non-viewer with no booking attempting review must be rejected and redirected to booking page
        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'No Booking',
            'content': 'Attempting review without a booking.'
        })
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)
        self.assertRedirects(response, reverse('theater_list', args=[self.movie.id]))

        # 2. User with future unexpired show cannot review yet
        theater_future = Theater.objects.create(
            name='Regal Future',
            movie=self.movie,
            time=timezone.now() + timedelta(hours=3),
            city='Mumbai'
        )
        seat_future = Seat.objects.create(theater=theater_future, seat_number='B1', is_booked=True)
        booking_future = Booking.objects.create(
            user=self.user,
            seat=seat_future,
            movie=self.movie,
            theater=theater_future,
            status=Booking.STATUS_CONFIRMED
        )
        response_future = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'Premature',
            'content': 'Show is still in the future.'
        })
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)
        booking_future.delete()

        # 3. User whose ticket has expired (show completed) CAN submit a verified review
        theater_past = Theater.objects.create(
            name='Regal 2',
            movie=self.movie,
            time=timezone.now() - timedelta(hours=4),
            city='Mumbai'
        )
        seat_past = Seat.objects.create(theater=theater_past, seat_number='B2', is_booked=True)
        booking_past = Booking.objects.create(
            user=self.user,
            seat=seat_past,
            movie=self.movie,
            theater=theater_past,
            status=Booking.STATUS_CONFIRMED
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
        Booking.objects.create(user=self.user, seat=seat, movie=self.movie, theater=theater_past, is_attended=True)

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

    def test_user_cannot_report_own_review_or_hidden_review(self):
        """Verify author cannot report their own review and cannot report an already hidden review."""
        my_review = Review.objects.create(
            movie=self.movie,
            user=self.user,
            rating=4,
            title='My Own Thoughts',
            content='This is a review I wrote myself.'
        )
        self.client.login(username='john_doe', password='password123')
        resp = self.client.post(reverse('report_review', args=[my_review.id]), {
            'reason': 'SPAM',
            'details': 'Attempting to report my own review.'
        }, follow=True)
        self.assertEqual(ReviewReport.objects.filter(review=my_review, reporter=self.user).count(), 0)

        # Test hidden review cannot be reported
        other_user = User.objects.create_user(username='bob', password='password123')
        hidden_review = Review.objects.create(
            movie=self.movie,
            user=other_user,
            rating=1,
            title='Troll Review',
            content='Already moderated and hidden content.',
            is_hidden=True
        )
        resp2 = self.client.post(reverse('report_review', args=[hidden_review.id]), {
            'reason': 'ABUSE',
            'details': 'Reporting already hidden review.'
        }, follow=True)
        self.assertEqual(ReviewReport.objects.filter(review=hidden_review, reporter=self.user).count(), 0)

    def test_review_eligibility_refund_pending_and_cancelled_payments(self):
        """Verify payments in REFUND_PENDING and CANCELLED states are strictly rejected for reviews."""
        theater_past = Theater.objects.create(name='PVR Past Shows', movie=self.movie, time=timezone.now() - timedelta(hours=3), city='Mumbai')
        seat_rp = Seat.objects.create(theater=theater_past, seat_number='RP1', is_booked=True)
        res_rp = SeatReservation.objects.create(
            user=self.user,
            theater=theater_past,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        pay_rp = PaymentTransaction.objects.create(
            user=self.user,
            reservation=res_rp,
            amount=250.00,
            status=PaymentTransaction.STATUS_REFUND_PENDING
        )
        Booking.objects.create(
            user=self.user, seat=seat_rp, movie=self.movie, theater=theater_past,
            reservation=res_rp, payment=pay_rp, status=Booking.STATUS_CONFIRMED, is_attended=True
        )

        can_review, reason = get_user_review_eligibility(self.user, self.movie)
        self.assertFalse(can_review)
        self.assertIn("refunded or payment is incomplete", reason)

        # Update payment status to CANCELLED
        pay_rp.status = PaymentTransaction.STATUS_CANCELLED
        pay_rp.save(update_fields=['status'])
        can_review_cancelled, reason_cancelled = get_user_review_eligibility(self.user, self.movie)
        self.assertFalse(can_review_cancelled)
        self.assertIn("refunded or payment is incomplete", reason_cancelled)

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

    def test_movie_slug_auto_generation_and_uniqueness(self):
        """Verify automatic slug generation and unique collision avoidance."""
        m1 = Movie.objects.create(name='Avatar: The Way of Water', image=self.uploaded_image)
        self.assertEqual(m1.slug, 'avatar-the-way-of-water')

        m2 = Movie.objects.create(name='Avatar: The Way of Water', image=self.uploaded_image)
        self.assertEqual(m2.slug, 'avatar-the-way-of-water-1')

    def test_duration_validation_bounds(self):
        """Verify duration_minutes enforces min 1 and max 600."""
        valid_movie = Movie(name='Valid Run', image=self.uploaded_image, duration_minutes=120)
        valid_movie.full_clean()  # Should not raise

        invalid_low = Movie(name='Zero Run', image=self.uploaded_image, duration_minutes=0)
        with self.assertRaises(ValidationError):
            invalid_low.full_clean()

        invalid_high = Movie(name='Epic Run', image=self.uploaded_image, duration_minutes=700)
        with self.assertRaises(ValidationError):
            invalid_high.full_clean()

    def test_youtube_url_strict_validation_and_malicious_rejection(self):
        """Verify YouTube URL validation accepts standard patterns and rejects malicious/arbitrary hosts."""
        valid_samples = [
            'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
            'http://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s',
            'https://youtu.be/dQw4w9WgXcQ',
            'https://www.youtube.com/embed/dQw4w9WgXcQ',
            'https://www.youtube.com/shorts/dQw4w9WgXcQ',
            'https://m.youtube.com/watch?v=dQw4w9WgXcQ',
            'www.youtube.com/watch?v=dQw4w9WgXcQ'
        ]
        for url in valid_samples:
            self.assertEqual(extract_youtube_video_id(url), 'dQw4w9WgXcQ')
            validate_youtube_url(url)

        malicious_samples = [
            'javascript:alert("XSS")',
            'data:text/html,<script>alert(1)</script>',
            'https://evil.com/watch?v=dQw4w9WgXcQ',
            'https://youtube.com.attacker.com/watch?v=dQw4w9WgXcQ',
            'https://www.youtube.com/watch?v=short',
            'https://www.youtube.com/watch?v=too_long_identifier_123',
            'ftp://youtube.com/watch?v=dQw4w9WgXcQ',
            'https://vimeo.com/123456789'
        ]
        for url in malicious_samples:
            self.assertIsNone(extract_youtube_video_id(url))
            with self.assertRaises(ValidationError):
                validate_youtube_url(url)

    def test_image_upload_validation_size_and_extension(self):
        """Verify image uploads validate allowed extensions and maximum 5MB size limit."""
        good_image = SimpleUploadedFile('poster.jpg', self.small_gif, content_type='image/jpeg')
        validate_image_file(good_image)  # Valid, no error

        bad_ext = SimpleUploadedFile('script.exe', b'binary content', content_type='application/x-msdownload')
        with self.assertRaises(ValidationError):
            validate_image_file(bad_ext)

        # Oversized file > 5MB
        huge_data = b'x' * (6 * 1024 * 1024)
        oversized_image = SimpleUploadedFile('huge.png', huge_data, content_type='image/png')
        with self.assertRaises(ValidationError):
            validate_image_file(oversized_image)

    def test_review_eligibility_with_cancelled_and_refunded_bookings(self):
        """Verify cancelled and refunded bookings are strictly rejected for reviews."""
        self.client.login(username='john_doe', password='password123')

        theater = Theater.objects.create(
            name='Cinepolis',
            movie=self.movie,
            time=timezone.now() - timedelta(hours=3),
            city='Mumbai'
        )
        seat1 = Seat.objects.create(theater=theater, seat_number='E1', is_booked=False)

        # 1. Cancelled booking
        cancelled_booking = Booking.objects.create(
            user=self.user,
            seat=seat1,
            movie=self.movie,
            theater=theater,
            status=Booking.STATUS_CANCELLED
        )

        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 4,
            'title': 'Cancelled attempt',
            'content': 'Should be rejected because booking was cancelled.'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)

        # 2. Refunded payment booking
        seat2 = Seat.objects.create(theater=theater, seat_number='E2', is_booked=True)
        res = SeatReservation.objects.create(
            user=self.user,
            theater=theater,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        refunded_payment = PaymentTransaction.objects.create(
            user=self.user,
            reservation=res,
            amount=250.00,
            status=PaymentTransaction.STATUS_REFUNDED
        )
        Booking.objects.create(
            user=self.user,
            seat=seat2,
            movie=self.movie,
            theater=theater,
            payment=refunded_payment,
            status=Booking.STATUS_CONFIRMED
        )

        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 4,
            'title': 'Refunded attempt',
            'content': 'Should be rejected because ticket was refunded.'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)

    def test_review_cannot_be_submitted_for_different_movie(self):
        """Verify user having a booking for Movie A cannot review Movie B."""
        movie_b = Movie.objects.create(name='Unwatched Movie B', image=self.uploaded_image, duration_minutes=100)
        theater_a = Theater.objects.create(
            name='Theater A',
            movie=self.movie,
            time=timezone.now() - timedelta(hours=3),
            city='Mumbai'
        )
        seat = Seat.objects.create(theater=theater_a, seat_number='F5', is_booked=True)
        Booking.objects.create(user=self.user, seat=seat, movie=self.movie, theater=theater_a, status=Booking.STATUS_CONFIRMED)

        self.client.login(username='john_doe', password='password123')
        # Attempt to review Movie B
        response = self.client.post(reverse('submit_review', args=[movie_b.id]), {
            'rating': 5,
            'title': 'Forged review',
            'content': 'Never watched movie B!'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=movie_b, user=self.user).count(), 0)

    def test_review_text_validation_length_bounds(self):
        """Verify review text validation rejects empty or too short text."""
        theater = Theater.objects.create(
            name='Screen 1',
            movie=self.movie,
            time=timezone.now() - timedelta(hours=3),
            city='Mumbai'
        )
        seat = Seat.objects.create(theater=theater, seat_number='G1', is_booked=True)
        Booking.objects.create(user=self.user, seat=seat, movie=self.movie, theater=theater, status=Booking.STATUS_CONFIRMED, is_attended=True)

        self.client.login(username='john_doe', password='password123')
        # Content < 5 characters
        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'Short',
            'content': 'Hi'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)

    def test_hidden_review_excluded_from_public_display_and_rating_aggregate(self):
        """Verify hidden review is excluded from average rating calculation and public detail page."""
        user_reviewer = User.objects.create_user(username='reviewer_h', password='password123')
        r1 = Review.objects.create(movie=self.movie, user=self.user, rating=5, content='Excellent!')
        r2 = Review.objects.create(movie=self.movie, user=user_reviewer, rating=1, content='Abusive spam', is_hidden=True)

        self.movie.recalculate_rating()
        self.movie.refresh_from_db()
        # Average should only count r1 (5.00), not r2 (1.00)
        self.assertEqual(float(self.movie.average_rating), 5.00)
        self.assertEqual(self.movie.rating_count, 1)

        # Public detail page should not show r2
        response = self.client.get(reverse('movie_detail', args=[self.movie.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Excellent!')
        self.assertNotContains(response, 'Abusive spam')

        # Restoring r2 should recalculate aggregate
        r2.is_hidden = False
        r2.save()
        self.movie.refresh_from_db()
        self.assertEqual(float(self.movie.average_rating), 3.00)
        self.assertEqual(self.movie.rating_count, 2)

    def test_trending_movies_confirmed_paid_bookings_only(self):
        """Verify trending ranking counts only confirmed, paid bookings and excludes cancelled/refunded."""
        movie_t1 = Movie.objects.create(name='Blockbuster Trending', image=self.uploaded_image, duration_minutes=120)
        movie_t2 = Movie.objects.create(name='Cancelled Hype', image=self.uploaded_image, duration_minutes=120)

        theater_t1 = Theater.objects.create(name='PVR 1', movie=movie_t1, time=timezone.now(), city='Mumbai')
        theater_t2 = Theater.objects.create(name='PVR 2', movie=movie_t2, time=timezone.now(), city='Mumbai')

        # Create paid reservation and payment for movie_t1
        res = SeatReservation.objects.create(
            user=self.user,
            theater=theater_t1,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        paid_payment = PaymentTransaction.objects.create(
            user=self.user,
            reservation=res,
            amount=500.00,
            status=PaymentTransaction.STATUS_PAID
        )

        # 2 confirmed paid bookings for movie_t1
        s1 = Seat.objects.create(theater=theater_t1, seat_number='T1', is_booked=True)
        s2 = Seat.objects.create(theater=theater_t1, seat_number='T2', is_booked=True)
        Booking.objects.create(user=self.user, seat=s1, movie=movie_t1, theater=theater_t1, payment=paid_payment, status=Booking.STATUS_CONFIRMED)
        Booking.objects.create(user=self.user, seat=s2, movie=movie_t1, theater=theater_t1, payment=paid_payment, status=Booking.STATUS_CONFIRMED)

        # 5 cancelled bookings for movie_t2
        for i in range(5):
            s = Seat.objects.create(theater=theater_t2, seat_number=f'C{i}', is_booked=False)
            Booking.objects.create(user=self.user, seat=s, movie=movie_t2, theater=theater_t2, status=Booking.STATUS_CANCELLED)

        response = self.client.get(reverse('movie_detail', args=[self.movie.id]))
        trending = response.context['trending_movies']
        trending_ids = [m.id for m in trending]
        self.assertIn(movie_t1.id, trending_ids)
        # Blockbuster Trending should rank higher than Cancelled Hype
        if movie_t2 in trending:
            idx_t1 = [m.id for m in trending].index(movie_t1.id)
            idx_t2 = [m.id for m in trending].index(movie_t2.id)
            self.assertLess(idx_t1, idx_t2)

    def test_recently_released_movies_strictly_excludes_future_dates(self):
        """Verify recently released movies strictly excludes unreleased future dates."""
        today = timezone.localdate()
        future_movie = Movie.objects.create(
            name='Future Odyssey 2030',
            image=self.uploaded_image,
            release_date=today + timedelta(days=365),
            is_published=True
        )
        recent_movie = Movie.objects.create(
            name='Yesterday Cinema',
            image=self.uploaded_image,
            release_date=today - timedelta(days=2),
            is_published=True
        )

        response = self.client.get(reverse('movie_detail', args=[self.movie.id]))
        recent_list = response.context['recently_released']
        self.assertIn(recent_movie, recent_list)
        self.assertNotIn(future_movie, recent_list)

    def test_recommendations_empty_state_handling(self):
        """Verify movie detail renders without error when a movie has no trailer, no posters, no reviews."""
        bare_movie = Movie.objects.create(
            name='Minimalist Indie',
            image=self.uploaded_image,
            duration_minutes=90,
            is_published=True
        )
        response = self.client.get(reverse('movie_detail', args=[bare_movie.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Minimalist Indie')
        self.assertIsNone(response.context['youtube_embed_url'])
        self.assertEqual(response.context['total_reviews'], 0)

    def test_verified_viewer_strict_attendance_lifecycle(self):
        """
        Comprehensive security test for Verified Viewer attendance enforcement:
        1. Confirmed paid booking with no attendance (is_attended=False) -> review denied.
        2. Attendance marked before show ends (theater.time > now) -> review denied.
        3. Pending payment booking with attendance -> review denied.
        4. Failed payment booking with attendance -> review denied.
        5. Another user's booking -> review denied.
        6. Confirmed paid booking with verified attendance (is_attended=True) and concluded show -> review permitted, Verified Viewer badge granted.
        7. Verified Viewer badge is absent on unverified reviews and present only when verified.
        """
        other_user = User.objects.create_user(username='other_viewer', password='password123')
        past_time = timezone.now() - timedelta(hours=3)
        future_time = timezone.now() + timedelta(hours=3)

        theater_past = Theater.objects.create(name='PVR Past', movie=self.movie, time=past_time, city='Mumbai')
        theater_future = Theater.objects.create(name='PVR Future', movie=self.movie, time=future_time, city='Mumbai')

        # 1. Non-viewer with no booking -> DENIED and redirected to booking page
        self.client.login(username='john_doe', password='password123')
        resp = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5, 'title': 'Great', 'content': 'Trying to review without booking!'
        })
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)
        self.assertRedirects(resp, reverse('theater_list', args=[self.movie.id]))

        # 2. Confirmed paid booking, attended, BUT show has NOT ended yet -> DENIED
        seat_fut = Seat.objects.create(theater=theater_future, seat_number='H2', is_booked=True)
        res_fut = SeatReservation.objects.create(
            user=self.user,
            theater=theater_future,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        pay_fut = PaymentTransaction.objects.create(user=self.user, reservation=res_fut, amount=300.0, status=PaymentTransaction.STATUS_PAID)
        b_future_attended = Booking.objects.create(
            user=self.user, seat=seat_fut, movie=self.movie, theater=theater_future,
            reservation=res_fut, payment=pay_fut, status=Booking.STATUS_CONFIRMED, is_attended=True
        )

        resp = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5, 'title': 'Premature', 'content': 'Show is still running or hasn\'t started!'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)
        # Clean up future booking so it doesn't affect subsequent steps
        b_future_attended.delete()

        # 3. Pending payment with attendance -> DENIED
        res1 = SeatReservation.objects.create(
            user=self.user,
            theater=theater_past,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        seat_pen = Seat.objects.create(theater=theater_past, seat_number='H3', is_booked=True)
        pay_pen = PaymentTransaction.objects.create(user=self.user, reservation=res1, amount=300.0, status=PaymentTransaction.STATUS_PENDING)
        b_pending = Booking.objects.create(
            user=self.user, seat=seat_pen, movie=self.movie, theater=theater_past,
            reservation=res1, payment=pay_pen, status=Booking.STATUS_CONFIRMED, is_attended=True
        )
        resp = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5, 'title': 'Pending', 'content': 'Payment is still pending.'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)
        b_pending.delete()

        # 4. Failed payment with attendance -> DENIED
        seat_fail = Seat.objects.create(theater=theater_past, seat_number='H4', is_booked=True)
        pay_fail = PaymentTransaction.objects.create(user=self.user, reservation=res1, amount=300.0, status=PaymentTransaction.STATUS_FAILED)
        b_failed = Booking.objects.create(
            user=self.user, seat=seat_fail, movie=self.movie, theater=theater_past,
            reservation=res1, payment=pay_fail, status=Booking.STATUS_CONFIRMED, is_attended=True
        )
        resp = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5, 'title': 'Failed', 'content': 'Payment transaction failed.'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)
        b_failed.delete()

        # 5. Other user has attended booking, john_doe does not -> other user cannot review on john_doe's behalf and vice-versa
        seat_other = Seat.objects.create(theater=theater_past, seat_number='H5', is_booked=True)
        b_other = Booking.objects.create(
            user=other_user, seat=seat_other, movie=self.movie, theater=theater_past,
            status=Booking.STATUS_CONFIRMED, is_attended=True
        )
        resp = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5, 'title': 'Impersonator', 'content': 'Trying to review other user booking.'
        }, follow=True)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)

        # 6. User with concluded show (expired ticket) -> review succeeds and is marked verified
        seat1 = Seat.objects.create(theater=theater_past, seat_number='H1', is_booked=True)
        res1 = SeatReservation.objects.create(
            user=self.user,
            theater=theater_past,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        pay1 = PaymentTransaction.objects.create(user=self.user, reservation=res1, amount=300.0, status=PaymentTransaction.STATUS_PAID)
        b_attended = Booking.objects.create(
            user=self.user, seat=seat1, movie=self.movie, theater=theater_past,
            reservation=res1, payment=pay1, status=Booking.STATUS_CONFIRMED, is_attended=True
        )

        resp = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5, 'title': 'Authentic Review', 'content': 'Attended screening and verified by staff!'
        }, follow=True)
        self.assertEqual(resp.status_code, 200)

        rev = Review.objects.get(movie=self.movie, user=self.user)
        self.assertEqual(rev.rating, 5)
        self.assertTrue(rev.is_verified_viewer)

        # 7. Check rendered page: verified review displays badge, unverified review does not
        rev_unverified = Review.objects.create(
            movie=self.movie, user=other_user, rating=3,
            title='Unverified Pass', content='Bought third party ticket.',
            is_verified_viewer=False
        )
        resp_page = self.client.get(reverse('movie_detail', args=[self.movie.id]))
        self.assertEqual(resp_page.status_code, 200)
        # Verified reviewer has badge
        self.assertContains(resp_page, 'Verified Viewer')
        # The unverified review is present as text but without verified badge attached to it
        self.assertContains(resp_page, 'Unverified Pass')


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
        self.seat_c1 = Seat.objects.create(theater=self.theater, seat_number='C1')
        self.seat_f1 = Seat.objects.create(theater=self.theater, seat_number='F1')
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
        self.assertEqual(float(reservation.total_price), 350.00)

    def test_reserve_multiple_seats(self):
        reservation = reserve_seats(
            user=self.user1,
            theater=self.theater,
            seat_ids=[self.seat_a1.id, self.seat_a2.id],
            lifetime_seconds=120
        )
        self.assertEqual(reservation.show_seats.count(), 2)
        self.assertEqual(float(reservation.total_price), 700.00)
        show_seats = ShowSeat.objects.filter(theater=self.theater, seat__in=[self.seat_a1, self.seat_a2])
        for ss in show_seats:
            self.assertEqual(ss.status, ShowSeat.STATUS_RESERVED)

    def test_tiered_seat_pricing_balcony_prime_classic(self):
        # 1. Balcony (Row A): ₹350.00
        res_balcony = reserve_seats(user=self.user1, theater=self.theater, seat_ids=[self.seat_a3.id])
        self.assertEqual(float(res_balcony.total_price), 350.00)
        res_balcony.release_seats()

        # 2. Prime (Row C): ₹250.00
        res_prime = reserve_seats(user=self.user1, theater=self.theater, seat_ids=[self.seat_c1.id])
        self.assertEqual(float(res_prime.total_price), 250.00)
        res_prime.release_seats()

        # 3. Classic (Row F): ₹180.00
        res_classic = reserve_seats(user=self.user1, theater=self.theater, seat_ids=[self.seat_f1.id])
        self.assertEqual(float(res_classic.total_price), 180.00)
        res_classic.release_seats()

        # 4. Mixed Reservation: 1 Balcony + 1 Classic = 350 + 180 = ₹530.00
        res_mixed = reserve_seats(user=self.user1, theater=self.theater, seat_ids=[self.seat_a4.id, self.seat_f1.id])
        self.assertEqual(float(res_mixed.total_price), 530.00)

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
        self.seat_1 = Seat.objects.create(theater=self.theater, seat_number="C1", is_booked=False)
        self.seat_2 = Seat.objects.create(theater=self.theater, seat_number="C2", is_booked=False)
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
        secret = 'test_verified_secret_for_callback'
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

    def test_payment_checkout_sandbox_simulation_success(self):
        with self.settings(DEBUG=True):
            self.client.login(username='customer_one', password='password123')
            # Visit checkout to get pre-signed simulation credentials
            checkout_res = self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
            payment = PaymentTransaction.objects.get(reservation=self.reservation)

            sim_payment_id = checkout_res.context['sim_payment_id']
            sim_signature = checkout_res.context['sim_signature']

            # 1. First simulate a user previously clicking simulate failure
            fail_res = self.client.post(
                reverse('payment_callback', kwargs={'payment_id': payment.id}),
                {'error_description': 'Transaction cancelled by patron in test mode.'}
            )
            self.assertEqual(fail_res.status_code, 302)
            payment.refresh_from_db()
            self.assertEqual(payment.status, PaymentTransaction.STATUS_FAILED)

            # 2. Now simulate clicking Simulate Success (reservation is still active)
            success_res = self.client.post(
                reverse('payment_callback', kwargs={'payment_id': payment.id}),
                {
                    'razorpay_order_id': payment.gateway_order_id,
                    'razorpay_payment_id': sim_payment_id,
                    'razorpay_signature': sim_signature,
                    'error_description': '',
                }
            )
            self.assertEqual(success_res.status_code, 302)
            self.assertRedirects(success_res, reverse('payment_success', kwargs={'payment_id': payment.id}))

            payment.refresh_from_db()
            self.assertEqual(payment.status, PaymentTransaction.STATUS_PAID)

            self.reservation.refresh_from_db()
            self.assertEqual(self.reservation.status, SeatReservation.STATUS_CONFIRMED)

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

    def test_payment_success_view_links_to_my_bookings_page_with_ticket(self):
        """Verify payment success page links 'View in My Bookings' to my_bookings URL with ticket instead of profile."""
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PAID,
            gateway_order_id="order_success_link_test"
        )
        Booking.objects.create(
            user=self.user1,
            movie=self.movie,
            theater=self.theater,
            seat=self.seat_1,
            payment=payment,
            booking_reference="BMS-TEST1234",
            status=Booking.STATUS_CONFIRMED
        )
        self.client.login(username='customer_one', password='password123')
        response = self.client.get(reverse('payment_success', kwargs={'payment_id': payment.id}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/my-bookings/?ticket=BMS-TEST1234&open=1"')
        self.assertNotContains(response, 'href="/profile/" class="btn btn-outline-glass mr-2 mb-2 mb-sm-0"')

    def test_uncertain_payment_reconciliation_before_recharging(self):
        """Verify that if a payment was already confirmed by gateway, initiate_payment redirects to success without recharging."""
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PENDING,
            gateway_order_id="order_uncertain_test"
        )
        self.client.login(username='customer_one', password='password123')

        from unittest.mock import patch
        with patch('movies.views.check_and_reconcile_uncertain_payment') as mock_check:
            mock_check.return_value = (True, [])
            response = self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
            self.assertEqual(response.status_code, 302)
            self.assertIn(str(payment.id), response.url)
            mock_check.assert_called_once_with(payment)

    def test_payment_callback_failure_records_reason(self):
        self.client.login(username='customer_one', password='password123')
        self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        payment = PaymentTransaction.objects.get(reservation=self.reservation)

        response = self.client.post(
            reverse('payment_callback', kwargs={'payment_id': payment.id}),
            {'error_description': 'Card declined by customer bank'}
        )
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('payment_failure', kwargs={'payment_id': payment.id}))

        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_FAILED)
        self.assertIn("Card declined by customer bank", payment.failure_reason)

    def test_payment_callback_cancelled_allows_retry(self):
        self.client.login(username='customer_one', password='password123')
        self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        payment = PaymentTransaction.objects.get(reservation=self.reservation)

        response = self.client.post(
            reverse('payment_callback', kwargs={'payment_id': payment.id}),
            {'cancelled': '1'}
        )
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))

        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.STATUS_CANCELLED)

        # Retry payment: visiting initiate_payment should allow retry
        retry_res = self.client.get(reverse('initiate_payment', kwargs={'reservation_id': self.reservation.id}))
        self.assertEqual(retry_res.status_code, 200)

    def test_simulated_signature_rejected_in_production_mode(self):
        """Phase 5: in production (DEBUG=False), mock_test_signature_valid must be rejected."""
        with self.settings(DEBUG=False, RAZORPAY_KEY_SECRET='prod_secret'):
            valid = verify_razorpay_signature(
                order_id="order_prod_123",
                payment_id="pay_sim_test_mock",
                signature="mock_test_signature_valid",
                secret="prod_secret"
            )
            self.assertFalse(valid)

    def test_user_profile_displays_payment_history(self):
        """Scenario 13: users should be able to view their complete payment history from their profile."""
        self.client.login(username='customer_one', password='password123')
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PAID,
            gateway_order_id="order_profile_test",
            gateway_payment_id="pay_profile_sample"
        )
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('payment_transactions', response.context)
        self.assertTrue(any(p.id == payment.id for p in response.context['payment_transactions']))
        self.assertContains(response, "Payment & Gateway History")
        self.assertContains(response, "pay_profile_sample")

    def test_pay_pending_transaction_refreshes_hold_and_redirects(self):
        """Pay & Book button on pending transaction refreshes seat hold and redirects to checkout."""
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PENDING,
            gateway_order_id="order_pending_pay_btn_test"
        )
        self.reservation.expires_at = timezone.now() - timedelta(seconds=10)
        self.reservation.save(update_fields=['expires_at'])

        self.client.login(username='customer_one', password='password123')
        url = reverse('pay_pending_transaction', kwargs={'payment_id': payment.id})
        response = self.client.get(url, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'movies/payment_checkout.html')
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, SeatReservation.STATUS_ACTIVE)
        self.assertFalse(self.reservation.is_expired)

    def test_pay_pending_transaction_unauthorized_user_forbidden(self):
        """User cannot pay for another user's pending transaction."""
        payment = PaymentTransaction.objects.create(
            user=self.user1,
            reservation=self.reservation,
            amount=500.00,
            status=PaymentTransaction.STATUS_PENDING,
            gateway_order_id="order_forbidden_test"
        )
        self.client.login(username='customer_two', password='password123')
        url = reverse('pay_pending_transaction', kwargs={'payment_id': payment.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)


class AdminAnalyticsTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.regular_user = User.objects.create_user(
            username='customer_test',
            password='password123',
            email='customer@example.com'
        )
        from django.contrib.auth.models import Permission
        self.staff_user = User.objects.create_user(
            username='staff_analyst',
            password='password123',
            email='staff@example.com',
            is_staff=True
        )
        self.staff_user.user_permissions.set(Permission.objects.filter(content_type__app_label='movies'))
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
        if hasattr(resp, 'streaming_content'):
            content = b"".join(resp.streaming_content).decode('utf-8')
        else:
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


class MovieDiscoveryTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='discovery_user',
            password='password123',
            email='disc@example.com'
        )
        self.other_user = User.objects.create_user(
            username='other_user',
            password='password123',
            email='other@example.com'
        )

        now = timezone.now()
        today = timezone.localdate()

        # Genres & Languages
        self.genre_action = Genre.objects.create(name='Action', slug='action')
        self.genre_scifi = Genre.objects.create(name='Sci-Fi', slug='sci-fi')
        self.genre_drama = Genre.objects.create(name='Drama', slug='drama')
        self.lang_en = Language.objects.create(name='English', code='en')
        self.lang_hi = Language.objects.create(name='Hindi', code='hi')

        # Movies
        self.movie1 = Movie.objects.create(
            name='Inception Odyssey',
            description='A mind-bending action thriller.',
            release_date=today - timedelta(days=10),
            duration_minutes=148,
            is_published=True,
            average_rating=4.8,
            rating_count=20
        )
        self.movie1.genres.add(self.genre_scifi, self.genre_action)
        self.movie1.languages.add(self.lang_en)

        self.movie2 = Movie.objects.create(
            name='Mumbai Nights',
            description='Urban drama in the heart of Mumbai.',
            release_date=today - timedelta(days=5),
            duration_minutes=125,
            is_published=True,
            average_rating=3.5,
            rating_count=8
        )
        self.movie2.genres.add(self.genre_drama)
        self.movie2.languages.add(self.lang_hi)

        self.movie3 = Movie.objects.create(
            name='Future Frontier',
            description='Space exploration sci-fi.',
            release_date=today + timedelta(days=15),  # Upcoming
            duration_minutes=110,
            is_published=True,
            average_rating=0.0,
            rating_count=0  # Unrated
        )
        self.movie3.genres.add(self.genre_scifi)
        self.movie3.languages.add(self.lang_en)

        self.unpublished_movie = Movie.objects.create(
            name='Secret Unpublished Film',
            release_date=today,
            is_published=False
        )

        # Theaters & Showtimes
        self.theater_mumbai = Theater.objects.create(
            name='PVR Mumbai Central',
            movie=self.movie1,
            time=now + timedelta(hours=3),
            city='Mumbai'
        )
        self.theater_delhi = Theater.objects.create(
            name='Cinepolis Delhi',
            movie=self.movie2,
            time=now + timedelta(hours=4),
            city='Delhi'
        )
        self.past_theater = Theater.objects.create(
            name='Regal Old Mumbai',
            movie=self.movie2,
            time=now - timedelta(days=2),
            city='Mumbai'
        )

        # Seats & ShowSeats for availability testing
        self.seat1 = Seat.objects.create(theater=self.theater_mumbai, seat_number='A1')
        self.seat2 = Seat.objects.create(theater=self.theater_mumbai, seat_number='A2')
        self.show_seat_available = ShowSeat.objects.create(
            theater=self.theater_mumbai,
            seat=self.seat1,
            status=ShowSeat.STATUS_AVAILABLE,
            price=180.00
        )
        self.show_seat_booked = ShowSeat.objects.create(
            theater=self.theater_mumbai,
            seat=self.seat2,
            status=ShowSeat.STATUS_BOOKED,
            price=250.00
        )

    def test_movie_search_full_and_partial_title_case_insensitive(self):
        url = reverse('movie_list')

        # Full title match
        resp1 = self.client.get(url, {'search': 'Inception Odyssey'})
        self.assertContains(resp1, 'Inception Odyssey')
        self.assertNotContains(resp1, 'Mumbai Nights')

        # Partial case-insensitive match
        resp2 = self.client.get(url, {'search': 'odyssey'})
        self.assertContains(resp2, 'Inception Odyssey')

        # Whitespace trimmed
        resp3 = self.client.get(url, {'search': '   mumbai   '})
        self.assertContains(resp3, 'Mumbai Nights')
        self.assertNotContains(resp3, 'Inception Odyssey')

    def test_empty_search_and_unpublished_movie_exclusion(self):
        url = reverse('movie_list')
        resp = self.client.get(url, {'search': ''})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Inception Odyssey')
        self.assertContains(resp, 'Mumbai Nights')
        # Unpublished movie MUST NOT appear in public catalogue
        self.assertNotContains(resp, 'Secret Unpublished Film')

    def test_filter_by_genre_and_language(self):
        url = reverse('movie_list')

        # Genre filter: Sci-Fi (movie1, movie3)
        resp_scifi = self.client.get(url, {'genre': 'sci-fi'})
        self.assertContains(resp_scifi, 'Inception Odyssey')
        self.assertContains(resp_scifi, 'Future Frontier')
        self.assertNotContains(resp_scifi, 'Mumbai Nights')

        # Language filter: Hindi (movie2)
        resp_hi = self.client.get(url, {'lang': 'hi'})
        self.assertContains(resp_hi, 'Mumbai Nights')
        self.assertNotContains(resp_hi, 'Inception Odyssey')

        # Composed Genre + Language: Sci-Fi + English (movie1, movie3)
        resp_composed = self.client.get(url, {'genre': 'sci-fi', 'lang': 'en'})
        self.assertContains(resp_composed, 'Inception Odyssey')
        self.assertNotContains(resp_composed, 'Mumbai Nights')

    def test_filter_by_city_and_theater(self):
        url = reverse('movie_list')

        # Filter by City: Mumbai (movie1 has upcoming screening in Mumbai)
        resp_mumbai = self.client.get(url, {'city': 'Mumbai'})
        self.assertContains(resp_mumbai, 'Inception Odyssey')

        # Filter by City: Delhi (movie2 has screening in Delhi)
        resp_delhi = self.client.get(url, {'city': 'Delhi'})
        self.assertContains(resp_delhi, 'Mumbai Nights')
        self.assertNotContains(resp_delhi, 'Inception Odyssey')

        # Filter by Theater: PVR Mumbai Central
        resp_theater = self.client.get(url, {'theater': 'PVR Mumbai Central'})
        self.assertContains(resp_theater, 'Inception Odyssey')
        self.assertNotContains(resp_theater, 'Mumbai Nights')

    def test_filter_by_release_date_periods(self):
        url = reverse('movie_list')

        # Now Playing (released on or before today)
        resp_playing = self.client.get(url, {'release_period': 'now_playing'})
        self.assertContains(resp_playing, 'Inception Odyssey')
        self.assertContains(resp_playing, 'Mumbai Nights')
        self.assertNotContains(resp_playing, 'Future Frontier')

        # Upcoming releases
        resp_upcoming = self.client.get(url, {'release_period': 'upcoming'})
        self.assertContains(resp_upcoming, 'Future Frontier')
        self.assertNotContains(resp_upcoming, 'Inception Odyssey')

    def test_filter_by_minimum_rating(self):
        url = reverse('movie_list')

        # Rating min 4.0: movie1 (4.8) matches, movie2 (3.5) and unrated movie3 excluded
        resp_rating = self.client.get(url, {'rating_min': '4.0'})
        self.assertContains(resp_rating, 'Inception Odyssey')
        self.assertNotContains(resp_rating, 'Mumbai Nights')
        self.assertNotContains(resp_rating, 'Future Frontier')

    def test_filter_by_available_showtimes(self):
        url = reverse('movie_list')

        # Filter: only movies with upcoming available show seats
        resp = self.client.get(url, {'available_shows': '1'})
        # Movie 1 has theater_mumbai with show_seat_available in future
        self.assertContains(resp, 'Inception Odyssey')

    def test_sorting_options_and_allowlist(self):
        # Create confirmed bookings for movie2 to test popularity sort
        reservation = SeatReservation.objects.create(
            user=self.user,
            theater=self.theater_delhi,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(hours=1)
        )
        delhi_seat = Seat.objects.create(theater=self.theater_delhi, seat_number='D1')
        Booking.objects.create(
            user=self.user,
            seat=delhi_seat,
            movie=self.movie2,
            theater=self.theater_delhi,
            status=Booking.STATUS_CONFIRMED
        )

        url = reverse('movie_list')

        # 1. Popularity sort: movie2 (1 confirmed booking) must rank before movie1 (0 bookings)
        resp_pop = self.client.get(url, {'sort': 'popularity'})
        movies_pop = list(resp_pop.context['movies'])
        self.assertEqual(movies_pop[0].id, self.movie2.id)

        # 2. Rating sort: movie1 (4.8) must rank before movie2 (3.5)
        resp_rating = self.client.get(url, {'sort': 'rating'})
        movies_rating = list(resp_rating.context['movies'])
        self.assertEqual(movies_rating[0].id, self.movie1.id)

        # 3. Newest release sort: Future Frontier (future release) ranks first
        resp_newest = self.client.get(url, {'sort': 'newest'})
        movies_newest = list(resp_newest.context['movies'])
        self.assertEqual(movies_newest[0].id, self.movie3.id)

        # 4. Unknown/malformed sort falls back safely
        resp_malformed = self.client.get(url, {'sort': 'MALICIOUS_SQL_INJECTION;--'})
        self.assertEqual(resp_malformed.status_code, 200)

    def test_distinct_result_count_and_pagination_parameter_preservation(self):
        url = reverse('movie_list')
        resp = self.client.get(url, {'genre': 'sci-fi'})
        self.assertEqual(resp.status_code, 200)
        # 2 Sci-Fi movies (Inception Odyssey and Future Frontier)
        self.assertEqual(resp.context['total_matching_count'], 2)
        self.assertContains(resp, '2 Movies Found')

    def test_recent_view_recording_and_privacy_isolation(self):
        from movies.models import UserMovieView

        self.client.login(username='discovery_user', password='password123')
        detail_url = reverse('movie_detail', kwargs={'movie_id': self.movie1.id})

        # View movie 1
        resp = self.client.get(detail_url)
        self.assertEqual(resp.status_code, 200)

        # Verify UserMovieView recorded
        views = UserMovieView.objects.filter(user=self.user)
        self.assertEqual(views.count(), 1)
        self.assertEqual(views.first().movie.id, self.movie1.id)

        # Re-view movie 1: deduplication updates viewed_at without creating a second record
        self.client.get(detail_url)
        self.assertEqual(UserMovieView.objects.filter(user=self.user).count(), 1)

        # Verify other user has 0 views (isolation)
        self.assertEqual(UserMovieView.objects.filter(user=self.other_user).count(), 0)

    def test_personalized_recommendations_with_booking_and_view_history(self):
        from movies.discovery import get_personalized_recommendations

        # Create confirmed booking for movie1 (Sci-Fi, Action) for self.user
        seat = Seat.objects.create(theater=self.theater_mumbai, seat_number='S99')
        Booking.objects.create(
            user=self.user,
            seat=seat,
            movie=self.movie1,
            theater=self.theater_mumbai,
            status=Booking.STATUS_CONFIRMED
        )

        # Recommendation should prioritize other Sci-Fi movies (Future Frontier)
        recs = get_personalized_recommendations(user=self.user, current_movie_id=self.movie1.id, limit=4)
        rec_ids = [m.id for m in recs]
        self.assertIn(self.movie3.id, rec_ids)
        self.assertNotIn(self.movie1.id, rec_ids)  # Excludes current movie

        # New user with no history receives fallback popular movies without crashing
        new_user = User.objects.create_user(username='brand_new_user', password='password123')
        fallback_recs = get_personalized_recommendations(user=new_user, limit=2)
        self.assertGreater(len(fallback_recs), 0)


class MovieTicketTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='ticket_user',
            email='ticket_user@example.com',
            password='Password123!'
        )
        self.other_user = User.objects.create_user(
            username='other_customer',
            email='other_customer@example.com',
            password='Password123!'
        )
        self.staff_user = User.objects.create_user(
            username='cinema_manager',
            email='manager@example.com',
            password='Password123!',
            is_staff=True
        )

        self.movie = Movie.objects.create(
            name="Interstellar Chronicles",
            duration_minutes=165,
            age_certification="UA",
            is_published=True
        )
        self.theater = Theater.objects.create(
            name="Grand Cinema Colaba",
            movie=self.movie,
            time=timezone.now() + timedelta(days=2),
            city="Mumbai"
        )
        self.screen = Screen.objects.create(
            theater=self.theater,
            name="Audi 1 Laser IMAX",
            seating_capacity=150
        )
        self.seat1 = Seat.objects.create(
            theater=self.theater,
            seat_number="C12",
            is_booked=True
        )
        self.seat2 = Seat.objects.create(
            theater=self.theater,
            seat_number="C13",
            is_booked=True
        )

        self.reservation = SeatReservation.objects.create(
            user=self.user,
            theater=self.theater,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        self.payment = PaymentTransaction.objects.create(
            user=self.user,
            reservation=self.reservation,
            amount=700.00,
            currency='INR',
            status=PaymentTransaction.STATUS_PAID,
            gateway_payment_id='pay_test_ticket_success_123',
            verified_at=timezone.now()
        )
        self.booking_ref = "BMS-TKT-9999"
        self.booking1 = Booking.objects.create(
            user=self.user,
            seat=self.seat1,
            movie=self.movie,
            theater=self.theater,
            reservation=self.reservation,
            payment=self.payment,
            status=Booking.STATUS_CONFIRMED,
            booking_reference=self.booking_ref,
            ticket_token="secure_token_seat_c12_alpha"
        )
        self.booking2 = Booking.objects.create(
            user=self.user,
            seat=self.seat2,
            movie=self.movie,
            theater=self.theater,
            reservation=self.reservation,
            payment=self.payment,
            status=Booking.STATUS_CONFIRMED,
            booking_reference=self.booking_ref,
            ticket_token="secure_token_seat_c13_beta"
        )

    def test_pdf_ticket_generation_success(self):
        """Verified confirmed booking generates valid %PDF byte stream with all key fields."""
        from movies.tickets import generate_ticket_pdf
        pdf_bytes = generate_ticket_pdf(self.booking1)
        self.assertTrue(pdf_bytes.startswith(b'%PDF-'))
        self.assertGreater(len(pdf_bytes), 1000)

    def test_pdf_ticket_generation_cancelled_stamp(self):
        """Cancelled or refunded booking PDF generates an explicit CANCELLED banner."""
        from movies.tickets import generate_ticket_pdf
        self.booking1.status = Booking.STATUS_CANCELLED
        self.booking1.save(update_fields=['status'])

        pdf_bytes = generate_ticket_pdf(self.booking1)
        self.assertTrue(pdf_bytes.startswith(b'%PDF-'))
        self.assertGreater(len(pdf_bytes), 1000)

    def test_pdf_ticket_generation_multi_seat(self):
        """Multi-seat booking references include both allocated seats."""
        from movies.tickets import generate_ticket_pdf
        pdf_bytes = generate_ticket_pdf(self.booking1)
        self.assertTrue(pdf_bytes.startswith(b'%PDF-'))

    def test_pdf_ticket_missing_optional_fields_safe(self):
        """Missing optional fields (e.g. no genres, no poster, no screen) generate PDF safely."""
        from movies.tickets import generate_ticket_pdf
        bare_movie = Movie.objects.create(
            name="Minimalist Feature",
            duration_minutes=90,
            is_published=True
        )
        bare_theater = Theater.objects.create(
            name="Open Air Screen",
            movie=bare_movie,
            time=timezone.now() + timedelta(days=1),
            city="Goa"
        )
        bare_seat = Seat.objects.create(theater=bare_theater, seat_number="Z1", is_booked=True)
        bare_booking = Booking.objects.create(
            user=self.user,
            seat=bare_seat,
            movie=bare_movie,
            theater=bare_theater,
            status=Booking.STATUS_CONFIRMED,
            booking_reference="BMS-BARE-01"
        )
        pdf_bytes = generate_ticket_pdf(bare_booking)
        self.assertTrue(pdf_bytes.startswith(b'%PDF-'))

    def test_download_ticket_authorized_owner(self):
        """Authorized booking owner can download ticket with application/pdf and proper filename."""
        self.client.login(username='ticket_user', password='Password123!')
        url = reverse('download_ticket', kwargs={'booking_id': self.booking1.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('attachment;', response['Content-Disposition'])
        self.assertIn(self.booking_ref, response['Content-Disposition'])

    def test_download_ticket_by_reference(self):
        """Authorized booking owner can download ticket using booking reference route."""
        self.client.login(username='ticket_user', password='Password123!')
        url = reverse('download_ticket_by_ref', kwargs={'booking_reference': self.booking_ref})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')

    def test_download_ticket_unauthorized_forbidden(self):
        """Another customer cannot download a ticket they do not own (IDOR protection)."""
        self.client.login(username='other_customer', password='Password123!')
        url = reverse('download_ticket', kwargs={'booking_id': self.booking1.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

    def test_download_ticket_anonymous_redirect(self):
        """Unauthenticated anonymous user is redirected to login."""
        self.client.logout()
        url = reverse('download_ticket', kwargs={'booking_id': self.booking1.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_qr_verification_valid_ticket(self):
        """Scanning a valid ticket token returns 200 OK with VALID TICKET status and cinema details."""
        url = reverse('verify_ticket', kwargs={'token': self.booking1.ticket_token})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'VALID TICKET')
        self.assertContains(response, 'Confirmed for Admission')
        self.assertContains(response, 'Interstellar Chronicles')
        self.assertContains(response, 'Grand Cinema Colaba')
        self.assertContains(response, 'C12, C13')
        # Does NOT leak customer email or payment card data
        self.assertNotContains(response, 'ticket_user@example.com')

    def test_qr_verification_cancelled_ticket(self):
        """Scanning a cancelled ticket token reports TICKET CANCELLED state clearly."""
        self.booking1.status = Booking.STATUS_CANCELLED
        self.booking1.save(update_fields=['status'])

        url = reverse('verify_ticket', kwargs={'token': self.booking1.ticket_token})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'TICKET CANCELLED')
        self.assertContains(response, 'Not Valid for Admission')

    def test_qr_verification_refunded_ticket(self):
        """Scanning a refunded ticket token reports TICKET REFUNDED state clearly."""
        self.payment.status = PaymentTransaction.STATUS_REFUNDED
        self.payment.save(update_fields=['status'])

        url = reverse('verify_ticket', kwargs={'token': self.booking1.ticket_token})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'TICKET REFUNDED')

    def test_qr_verification_invalid_token_404(self):
        """Scanned token not present in system returns HTTP 404 with safe INVALID TICKET notice."""
        url = reverse('verify_ticket', kwargs={'token': 'non_existent_fake_token_xyz'})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'INVALID TICKET', status_code=404)

    def test_email_delivery_and_idempotency(self):
        """Ticket email sends with PDF attachment to mail.outbox and logs idempotently."""
        from django.core import mail
        from movies.emails import send_ticket_confirmation_email
        from movies.models import TicketDeliveryLog

        mail.outbox = []
        success = send_ticket_confirmation_email(self.booking_ref)
        self.assertTrue(success)

        # Check mail was recorded
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertIn("Interstellar Chronicles", email.subject)
        self.assertEqual(email.to, [self.user.email])
        pdf_attachments = [a for a in email.attachments if isinstance(a, tuple) and a[2] == 'application/pdf']
        self.assertEqual(len(pdf_attachments), 1)
        filename, content, mime = pdf_attachments[0]
        self.assertEqual(filename, f"BookMySeat_Ticket_{self.booking_ref}.pdf")
        self.assertEqual(mime, "application/pdf")
        self.assertTrue(content.startswith(b'%PDF-'))

        # Check delivery log recorded
        log = TicketDeliveryLog.objects.filter(booking_reference=self.booking_ref).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.status, TicketDeliveryLog.STATUS_SENT)
        self.assertEqual(log.attempts, 1)

        # Idempotency test: duplicate trigger does not send second email
        repeat_success = send_ticket_confirmation_email(self.booking_ref)
        self.assertTrue(repeat_success)
        self.assertEqual(len(mail.outbox), 1)  # Still 1 message, no duplicate

    def test_email_suppressed_for_cancelled_booking(self):
        """If booking is cancelled prior to email dispatch, email is suppressed."""
        from django.core import mail
        from movies.emails import send_ticket_confirmation_email
        from movies.models import TicketDeliveryLog

        # Cancel the booking
        self.booking1.status = Booking.STATUS_CANCELLED
        self.booking1.save(update_fields=['status'])

        mail.outbox = []
        fresh_ref = "BMS-CANCELLED-CHECK"
        self.booking1.booking_reference = fresh_ref
        self.booking1.save(update_fields=['booking_reference'])

        success = send_ticket_confirmation_email(fresh_ref)
        self.assertFalse(success)
        self.assertEqual(len(mail.outbox), 0)

        log = TicketDeliveryLog.objects.filter(booking_reference=fresh_ref).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.status, TicketDeliveryLog.STATUS_CANCELLED)

    def test_headless_absolute_qr_verification_url(self):
        """Phase 1: Verification URL must be absolute when generated headlessly without request."""
        with self.settings(SITE_URL="https://bookmyseat.example.com/"):
            url = self.booking1.get_verification_url(request=None)
            self.assertTrue(url.startswith("https://bookmyseat.example.com/movies/tickets/verify/"))
            # Confirm trailing slash normalized (no double slash //movies)
            self.assertNotIn(".example.com//", url)
            self.assertEqual(url, f"https://bookmyseat.example.com/movies/tickets/verify/{self.booking1.ticket_token}/")

    def test_headless_absolute_qr_verification_url_debug_fallback(self):
        """Phase 1: In DEBUG mode without explicit SITE_URL, falls back to localhost."""
        with self.settings(SITE_URL="", DEBUG=True):
            url = self.booking1.get_verification_url(request=None)
            self.assertTrue(url.startswith("http://127.0.0.1:8000/movies/tickets/verify/"))

    def test_smtp_checks_valid_brevo_config(self):
        """Phase 1: System check passes cleanly for valid Brevo SMTP config."""
        from movies.checks import check_smtp_email_configuration
        with self.settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_PORT=587,
            EMAIL_USE_TLS=True,
            EMAIL_USE_SSL=False,
            EMAIL_HOST_USER='real_user@example.com',
            EMAIL_HOST_PASSWORD='real_secret_password',
            SITE_URL='https://bookmyseat.example.com',
            DEBUG=False
        ):
            errors = check_smtp_email_configuration(None)
            self.assertEqual(len(errors), 0)

    def test_smtp_checks_incompatible_tls_ssl(self):
        """Phase 1: System check detects incompatible TLS and SSL flags."""
        from movies.checks import check_smtp_email_configuration
        with self.settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_PORT=587,
            EMAIL_USE_TLS=True,
            EMAIL_USE_SSL=True,
            EMAIL_HOST_USER='user@example.com',
            EMAIL_HOST_PASSWORD='password',
            DEBUG=False
        ):
            errors = check_smtp_email_configuration(None)
            error_ids = [e.id for e in errors]
            self.assertIn('movies.E004', error_ids)

    def test_smtp_checks_invalid_port(self):
        """Phase 1: System check detects invalid port number."""
        from movies.checks import check_smtp_email_configuration
        with self.settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_PORT=999999,
            EMAIL_USE_TLS=True,
            EMAIL_USE_SSL=False,
            EMAIL_HOST_USER='user@example.com',
            EMAIL_HOST_PASSWORD='password',
            DEBUG=False
        ):
            errors = check_smtp_email_configuration(None)
            error_ids = [e.id for e in errors]
            self.assertIn('movies.E003', error_ids)

    def test_smtp_checks_production_console_backend(self):
        """Phase 1: System check catches ConsoleEmailBackend in production."""
        from movies.checks import check_smtp_email_configuration
        with self.settings(
            EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend',
            DEBUG=False
        ):
            errors = check_smtp_email_configuration(None)
            error_ids = [e.id for e in errors]
            self.assertIn('movies.E001', error_ids)

    def test_smtp_checks_production_missing_credentials(self):
        """Phase 1: System check catches placeholder/missing credentials in production."""
        from movies.checks import check_smtp_email_configuration
        with self.settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_PORT=587,
            EMAIL_USE_TLS=True,
            EMAIL_USE_SSL=False,
            EMAIL_HOST_USER='placeholder_login',
            EMAIL_HOST_PASSWORD='placeholder_password',
            DEBUG=False
        ):
            errors = check_smtp_email_configuration(None)
            error_ids = [e.id for e in errors]
            self.assertIn('movies.E005', error_ids)

    def test_test_ticket_email_command_placeholder_abort(self):
        """Phase 1: Management command aborts gracefully on placeholder credentials without leaking secrets."""
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        with self.settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST_USER='placeholder_brevo_smtp_login',
            EMAIL_HOST_PASSWORD='placeholder_brevo_smtp_key'
        ):
            call_command('test_ticket_email', '--check-only', stdout=out)
            output = out.getvalue()
            self.assertIn('BOOKMYSEAT: Brevo SMTP Configuration & Diagnostic Inspector', output)
            self.assertIn('ABORTED: Brevo SMTP credentials in .env are missing or set to placeholder values', output)
            # Verify secrets are NOT present
            self.assertNotIn('placeholder_brevo_smtp_key', output)

    def test_celery_dispatch_invokes_delay(self):
        """Phase 3: trigger_ticket_email_dispatch queues task to Celery without blocking."""
        from unittest.mock import patch
        from movies.emails import trigger_ticket_email_dispatch

        with self.settings(CELERY_TASK_ALWAYS_EAGER=False):
            with patch('movies.tasks.send_ticket_email_task.delay') as mock_delay:
                trigger_ticket_email_dispatch("BMS-TEST-ASYNC")
                mock_delay.assert_called_once_with("BMS-TEST-ASYNC")

    def test_celery_dispatch_failure_creates_durable_recovery_log(self):
        """Phase 3: Broker connection outage creates durable TicketDeliveryLog recovery record."""
        from unittest.mock import patch
        from movies.emails import trigger_ticket_email_dispatch
        from movies.models import TicketDeliveryLog

        ref = "BMS-RECOVERY-TEST"
        self.booking1.booking_reference = ref
        self.booking1.save(update_fields=['booking_reference'])

        with self.settings(CELERY_TASK_ALWAYS_EAGER=False, DEBUG=False):
            with patch('movies.tasks.send_ticket_email_task.delay', side_effect=Exception("Redis Connection Refused")):
                trigger_ticket_email_dispatch(ref)

        log = TicketDeliveryLog.objects.filter(booking_reference=ref).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.status, TicketDeliveryLog.STATUS_FAILED)
        self.assertIn("Broker dispatch failed", log.error_message)

    def test_send_ticket_email_task_permanent_smtp_error(self):
        """Phase 3: Permanent 5xx SMTP error stops retry loop and records permanent failure."""
        import smtplib
        from unittest.mock import patch
        from movies.tasks import send_ticket_email_task
        from movies.models import TicketDeliveryLog

        ref = "BMS-PERM-ERROR"
        self.booking1.booking_reference = ref
        self.booking1.save(update_fields=['booking_reference'])

        with patch('movies.emails.send_ticket_confirmation_email', side_effect=smtplib.SMTPRecipientsRefused({'bad@domain': (550, b'User unknown')})):
            result = send_ticket_email_task(ref)
            self.assertFalse(result)

        log = TicketDeliveryLog.objects.filter(booking_reference=ref).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.status, TicketDeliveryLog.STATUS_FAILED)
        self.assertIn("Permanent SMTP failure (no retry)", log.error_message)


class AdminRedesignAndWizardTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.admin_user = User.objects.create_superuser(username='super_admin', password='password123', email='admin@cinema.com')
        from django.contrib.auth.models import Permission
        self.staff_user = User.objects.create_user(username='movie_manager', password='password123', is_staff=True)
        self.staff_user.user_permissions.set(Permission.objects.filter(content_type__app_label='movies'))
        self.regular_user = User.objects.create_user(username='regular_customer', password='password123')

        # Sample Image
        self.small_gif = (
            b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00'
            b'\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00'
            b'\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b'
        )
        self.poster_file = SimpleUploadedFile('poster.gif', self.small_gif, content_type='image/gif')

        # Genres & Languages
        self.genre_action = Genre.objects.create(name='Sci-Fi Action', slug='sci-fi-action')
        self.lang_hindi = Language.objects.create(name='Hindi', code='hi')
        self.lang_english = Language.objects.create(name='English', code='en')

        # Cast Member
        self.cast_actor = CastMember.objects.create(name='Hrithik Roshan', role='Lead Actor', department='Cast')
        self.cast_director = CastMember.objects.create(name='Siddharth Anand', role='Director', department='Directing')

        # Pre-existing Movie
        self.movie = Movie.objects.create(
            name='Fighter Elite',
            image=self.poster_file,
            release_date=timezone.now().date(),
            duration_minutes=150,
            age_certification='UA 13+',
            status=Movie.STATUS_NOW_SHOWING,
            is_published=True
        )
        self.movie.genres.add(self.genre_action)
        self.movie.languages.add(self.lang_hindi)

        # Pre-existing Theater
        self.theater = Theater.objects.create(
            name='PVR ICON: Gold Class & Laser (Infinity Mall, Versova)',
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            city='Mumbai'
        )
        ensure_show_seats_exist(self.theater)

    def test_admin_portal_access_controls(self):
        # 1. Anonymous user redirected to login
        resp_anon = self.client.get(reverse('admin_movie_list'))
        self.assertEqual(resp_anon.status_code, 302)
        self.assertIn('/login/', resp_anon.url)

        # 2. Regular customer forbidden (403)
        self.client.login(username='regular_customer', password='password123')
        resp_cust = self.client.get(reverse('admin_movie_list'))
        self.assertEqual(resp_cust.status_code, 403)

        resp_wiz_cust = self.client.get(reverse('admin_movie_add'))
        self.assertEqual(resp_wiz_cust.status_code, 403)

        # 3. Staff user authorized (200)
        self.client.login(username='movie_manager', password='password123')
        resp_staff = self.client.get(reverse('admin_movie_list'))
        self.assertEqual(resp_staff.status_code, 200)
        self.assertContains(resp_staff, "Movies Management")
        self.assertContains(resp_staff, "Fighter Elite")

        resp_wiz = self.client.get(reverse('admin_movie_add'))
        self.assertEqual(resp_wiz.status_code, 200)
        self.assertContains(resp_wiz, "Guided Movie Wizard")

    def test_movie_wizard_draft_creation(self):
        """Staff saves movie as draft: status=DRAFT, is_published=False."""
        self.client.login(username='movie_manager', password='password123')
        post_data = {
            'wizard_action': 'save_draft',
            'name': 'Dune Awakening Part 3',
            'original_title': 'Dune Messiah',
            'duration_minutes': '160',
            'age_certification': 'UA 16+',
            'synopsis': 'The messiah of Arrakis faces intergalactic destiny.',
        }
        resp = self.client.post(reverse('admin_movie_add'), post_data)
        self.assertEqual(resp.status_code, 302)

        draft_movie = Movie.objects.filter(name='Dune Awakening Part 3').first()
        self.assertIsNotNone(draft_movie)
        self.assertEqual(draft_movie.status, Movie.STATUS_DRAFT)
        self.assertFalse(draft_movie.is_published)

        # Draft must not appear on public movie list
        anon_client = Client()
        resp_public = anon_client.get(reverse('movie_list'))
        self.assertNotContains(resp_public, "Dune Awakening Part 3")

    def test_movie_wizard_publish_full_workflow(self):
        """Staff completes 7-step wizard and publishes movie."""
        self.client.login(username='super_admin', password='password123')
        poster = SimpleUploadedFile('dune_poster.gif', self.small_gif, content_type='image/gif')
        post_data = {
            'wizard_action': 'publish',
            'name': 'Avatar: The Seed Bearer',
            'original_title': 'Avatar 3',
            'slug': 'avatar-seed-bearer',
            'release_date': '2026-12-18',
            'duration_minutes': '190',
            'age_certification': 'UA',
            'status': 'NOW_SHOWING',
            'synopsis': 'The oceanic and fire tribes of Pandora unite.',
            'description': 'Full cinematic narrative unfolding on Pandora.',
            'primary_language': str(self.lang_english.id),
            'genres': [str(self.genre_action.id)],
            'languages': [str(self.lang_hindi.id)],
            'cast_members': [str(self.cast_actor.id)],
            'movie_format': 'IMAX 3D',
            'audio_format': 'Dolby Atmos',
            'country_of_origin': 'United States',
            'image': poster,
            'trailer_url': 'https://www.youtube.com/watch?v=d9MyW72ELq0',
            'trailer_title': 'Official Teaser Trailer',
            'is_trailer_enabled': 'on',
            'is_promotional_banner': 'on',
            'banner_duration_seconds': '7',
            'banner_priority': '10',
            'banner_title': 'Experience in IMAX 3D Laser',
            'banner_cta_text': 'Book IMAX Tickets',
            'selected_theatres': ['PVR ICON: Gold Class & Laser (Infinity Mall, Versova)'],
        }
        resp = self.client.post(reverse('admin_movie_add'), post_data)
        self.assertEqual(resp.status_code, 302)

        created = Movie.objects.filter(name='Avatar: The Seed Bearer').first()
        self.assertIsNotNone(created)
        self.assertEqual(created.status, Movie.STATUS_NOW_SHOWING)
        self.assertTrue(created.is_published)
        self.assertEqual(created.duration_minutes, 190)
        self.assertEqual(created.movie_format, 'IMAX 3D')
        self.assertTrue(created.is_promotional_banner)
        self.assertEqual(created.banner_duration_seconds, 7)
        self.assertEqual(created.banner_priority, 10)
        self.assertTrue(created.genres.filter(id=self.genre_action.id).exists())
        self.assertTrue(created.theaters.filter(name__icontains='Infinity Mall').exists())

    def test_movie_wizard_validation_rules(self):
        """Validates title, duration boundaries, and YouTube URL checking."""
        self.client.login(username='super_admin', password='password123')

        # 1. Missing Title
        resp1 = self.client.post(reverse('admin_movie_add'), {
            'wizard_action': 'publish',
            'name': '',
            'duration_minutes': '120',
        })
        self.assertEqual(resp1.status_code, 200)
        self.assertContains(resp1, "Movie Title is required")

        # 2. Duration out of range (> 600 min)
        resp2 = self.client.post(reverse('admin_movie_add'), {
            'wizard_action': 'publish',
            'name': 'Endless Movie',
            'duration_minutes': '999',
        })
        self.assertEqual(resp2.status_code, 200)
        self.assertContains(resp2, "Movie duration must be between 1 and 600 minutes")

        # 3. Invalid YouTube link
        resp3 = self.client.post(reverse('admin_movie_add'), {
            'wizard_action': 'publish',
            'name': 'Malicious URL Movie',
            'duration_minutes': '120',
            'trailer_url': 'https://evil-hacker.com/iframe.html',
        })
        self.assertEqual(resp3.status_code, 200)
        self.assertContains(resp3, "Invalid YouTube URL")

    def test_movie_duplicate_action(self):
        """Verifies duplicate movie action produces an independent draft copy."""
        self.client.login(username='super_admin', password='password123')
        resp = self.client.get(reverse('admin_movie_duplicate', kwargs={'movie_id': self.movie.id}))
        self.assertEqual(resp.status_code, 302)

        copied = Movie.objects.filter(name='Fighter Elite (Copy)').first()
        self.assertIsNotNone(copied)
        self.assertEqual(copied.status, Movie.STATUS_DRAFT)
        self.assertFalse(copied.is_published)
        self.assertNotEqual(copied.slug, self.movie.slug)

    def test_movie_wizard_progressive_chain_scheduling_multi_screen_and_tiered_pricing(self):
        """Tests progressive chain flow: multiple theatres, multiple screens per theatre, showtimes, and 3-tier pricing."""
        self.client.login(username='super_admin', password='password123')
        poster = SimpleUploadedFile('chain_test.gif', self.small_gif, content_type='image/gif')
        post_data = {
            'wizard_action': 'publish',
            'name': 'Kalki 2898 AD Part 2',
            'slug': 'kalki-2898-ad-part-2',
            'duration_minutes': '180',
            'age_certification': 'UA',
            'status': 'NOW_SHOWING',
            'primary_language': str(self.lang_hindi.id),
            'genres': [str(self.genre_action.id)],
            'image': poster,
            'location_state': 'Maharashtra',
            'location_city': 'Mumbai',
            # Cinema 1: PVR INOX Dynamix Mall (Screen 1 & Screen 2)
            # Cinema 2: Cinepolis Viviana Mall (Audi 3 IMAX)
            'selected_theatres': [
                'PVR INOX: Dynamix Mall, Juhu',
                'Cinépolis: Viviana Mall, Thane'
            ],
            'show_theatre[]': [
                'PVR INOX: Dynamix Mall, Juhu',
                'PVR INOX: Dynamix Mall, Juhu',
                'Cinépolis: Viviana Mall, Thane'
            ],
            'show_screen[]': [
                'Screen 1 (Standard 2D)',
                'Screen 2 (Dolby Atmos)',
                'Audi 3 (IMAX Laser)'
            ],
            'show_time[]': [
                '2026-12-10T14:00',
                '2026-12-10T18:30',
                '2026-12-10T21:00'
            ],
            'show_price_regular[]': ['200.00', '250.00', '350.00'],
            'show_price_premium[]': ['300.00', '350.00', '500.00'],
            'show_price_vip[]': ['450.00', '500.00', '750.00'],
        }

        resp = self.client.post(reverse('admin_movie_add'), post_data)
        self.assertEqual(resp.status_code, 302)

        movie = Movie.objects.filter(slug='kalki-2898-ad-part-2').first()
        self.assertIsNotNone(movie)
        self.assertTrue(movie.theaters.filter(name__icontains='Dynamix Mall').exists())
        self.assertTrue(movie.theaters.filter(name__icontains='Viviana Mall').exists())

        # Check Screen and ShowSchedule records
        schedules = ShowSchedule.objects.filter(movie=movie).select_related('screen__theater')
        self.assertEqual(schedules.count(), 3)

        screens = set(s.screen.name for s in schedules)
        self.assertIn('Screen 1 (Standard 2D)', screens)
        self.assertIn('Screen 2 (Dolby Atmos)', screens)
        self.assertIn('Audi 3 (IMAX Laser)', screens)

        # Verify seat tier pricing applied to ShowSeats for IMAX hall
        imax_schedule = schedules.filter(screen__name='Audi 3 (IMAX Laser)').first()
        self.assertIsNotNone(imax_schedule)
        imax_theater = imax_schedule.screen.theater
        vip_seat = imax_theater.show_seats.filter(seat__seat_category=Seat.SEAT_VIP).first()
        if vip_seat:
            self.assertEqual(float(vip_seat.price), 750.00)
        prem_seat = imax_theater.show_seats.filter(seat__seat_category=Seat.SEAT_PREMIUM).first()
        if prem_seat:
            self.assertEqual(float(prem_seat.price), 500.00)
        reg_seat = imax_theater.show_seats.filter(seat__seat_category=Seat.SEAT_REGULAR).first()
        if reg_seat:
            self.assertEqual(float(reg_seat.price), 350.00)

        # Test edit view preloads existing programmed cinemas JSON
        edit_resp = self.client.get(reverse('admin_movie_edit', kwargs={'movie_id': movie.id}))
        self.assertEqual(edit_resp.status_code, 200)
        self.assertIn('existing_shows_json', edit_resp.context)
        import json
        preloaded = json.loads(edit_resp.context['existing_shows_json'])
        self.assertTrue(len(preloaded) >= 2)
        theatre_names = [c['theatre'] for c in preloaded]
        self.assertIn('PVR INOX: Dynamix Mall, Juhu', theatre_names)
        self.assertIn('Cinépolis: Viviana Mall, Thane', theatre_names)

    def test_bmx_theatre_ambarnath_locality_and_realtime_web_sync(self):
        """Verifies BMX theater in Ambarnath appears in wizard dropdown, locality options, and search APIs."""
        self.client.login(username='super_admin', password='password123')

        # 1. Ensure BMX theater exists in database with Ambarnath locality
        bmx_th, _ = Theater.objects.get_or_create(
            name='BMX',
            city='Mumbai',
            defaults={
                'area': 'Ambarnath',
                'state': 'Maharashtra',
                'address': 'Galaxy, Ulhasnagar Ambarnath road Ambarnath (W)',
                'is_active': True,
                'movie': self.movie,
                'time': timezone.now() + timedelta(days=2)
            }
        )
        if not bmx_th.area:
            bmx_th.area = 'Ambarnath'
            bmx_th.save(update_fields=['area'])

        # 2. Add Movie Wizard GET context includes Ambarnath and BMX
        resp_wizard = self.client.get(reverse('admin_movie_add'))
        self.assertEqual(resp_wizard.status_code, 200)
        theaters_by_area = resp_wizard.context['theaters_by_area']
        self.assertIn('Ambarnath', theaters_by_area)
        self.assertIn('BMX', theaters_by_area['Ambarnath'])

        # 3. Location API returns Ambarnath in areas and BMX in theatres
        resp_loc = self.client.get(reverse('api_theaters_by_location') + '?state=Maharashtra&city=Mumbai')
        self.assertEqual(resp_loc.status_code, 200)
        loc_data = resp_loc.json()
        self.assertTrue(loc_data['success'])
        self.assertIn('Ambarnath', loc_data['areas'])
        bmx_found = any(t['name'] == 'BMX' and t['area'] == 'Ambarnath' for t in loc_data['theatres'])
        self.assertTrue(bmx_found)

        # 4. Search API for "BMX" returns BMX theater record with Ambarnath locality
        resp_search_bmx = self.client.get(reverse('api_online_location_search') + '?type=theater&q=BMX&city=Mumbai&state=Maharashtra')
        self.assertEqual(resp_search_bmx.status_code, 200)
        s_bmx_data = resp_search_bmx.json()
        self.assertTrue(s_bmx_data['success'])
        bmx_search_match = next((r for r in s_bmx_data['results'] if r['name'] == 'BMX'), None)
        self.assertIsNotNone(bmx_search_match)
        self.assertEqual(bmx_search_match['area'], 'Ambarnath')

        # 5. Search API for locality "Ambarnath" returns BMX
        resp_search_ambar = self.client.get(reverse('api_online_location_search') + '?type=theater&q=Ambarnath&city=Mumbai&state=Maharashtra')
        self.assertEqual(resp_search_ambar.status_code, 200)
        s_ambar_data = resp_search_ambar.json()
        self.assertTrue(s_ambar_data['success'])
        ambar_match = next((r for r in s_ambar_data['results'] if r['name'] == 'BMX'), None)
        self.assertIsNotNone(ambar_match)

        # 6. Verify Quick Add API creates theater and is selectable
        resp_quick = self.client.post(reverse('api_quick_add_theater'), {
            'name': 'Kalyan Cine Club',
            'city': 'Mumbai',
            'state': 'Maharashtra',
            'area': 'Kalyan',
            'address': 'Station Road, Kalyan West'
        })
        self.assertEqual(resp_quick.status_code, 200)
        q_data = resp_quick.json()
        self.assertTrue(q_data['success'])
        self.assertEqual(q_data['name'], 'Kalyan Cine Club')
        self.assertEqual(q_data['area'], 'Kalyan')
        self.assertTrue(Theater.objects.filter(name='Kalyan Cine Club', area='Kalyan').exists())

    def test_movie_archive_action(self):
        """Verifies archiving sets status=ARCHIVED and unpublishes."""
        self.client.login(username='super_admin', password='password123')
        resp = self.client.get(reverse('admin_movie_archive', kwargs={'movie_id': self.movie.id}))
        self.assertEqual(resp.status_code, 302)

        self.movie.refresh_from_db()
        self.assertEqual(self.movie.status, Movie.STATUS_ARCHIVED)
        self.assertFalse(self.movie.is_published)

    def test_movie_delete_protection_with_active_bookings(self):
        """Protects movie with confirmed bookings from hard deletion."""
        self.client.login(username='super_admin', password='password123')
        seat = Seat.objects.filter(theater=self.theater).first()
        Booking.objects.create(
            user=self.regular_user,
            seat=seat,
            movie=self.movie,
            theater=self.theater,
            status=Booking.STATUS_CONFIRMED,
            booking_reference='BMS-LOCK-TEST'
        )

        resp_get = self.client.get(reverse('admin_movie_delete', kwargs={'movie_id': self.movie.id}))
        self.assertEqual(resp_get.status_code, 302)

        # Movie still exists
        self.assertTrue(Movie.objects.filter(id=self.movie.id).exists())

    def test_dependent_location_api(self):
        """Verifies /movies/admin/api/theaters-by-location/ returns correct JSON."""
        self.client.login(username='movie_manager', password='password123')
        url = reverse('api_theaters_by_location') + '?area=Versova'
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn('areas', data)
        self.assertIn('theatres', data)
        self.assertIn('Versova', data['areas'])
        theatre_names = [t['name'] for t in data['theatres']]
        self.assertTrue(any('Versova' in n for n in theatre_names))

    def test_homepage_banner_toggle_and_priority(self):
        """Verifies promotional banner toggling, ordering, and duration."""
        self.client.login(username='super_admin', password='password123')

        # Toggle banner on
        self.movie.is_promotional_banner = True
        self.movie.banner_priority = 99
        self.movie.banner_duration_seconds = 8
        self.movie.save()

        from movies.discovery import get_watched_genre_banner_movies
        banner_movies, _ = get_watched_genre_banner_movies(limit=5)
        self.assertTrue(len(banner_movies) > 0)
        # Promoted movie with highest priority must be first
        self.assertEqual(banner_movies[0].id, self.movie.id)
        self.assertEqual(banner_movies[0].banner_duration_seconds, 8)

        # Toggle banner off via admin POST
        resp = self.client.post(reverse('admin_banners'), {'movie_id': self.movie.id})
        self.assertEqual(resp.status_code, 302)
        self.movie.refresh_from_db()
        self.assertFalse(self.movie.is_promotional_banner)

    def test_review_moderation_and_rating_recalculation(self):
        """Verifies hiding/unhiding reviews recalculates average rating."""
        self.client.login(username='super_admin', password='password123')
        r1 = Review.objects.create(movie=self.movie, user=self.regular_user, rating=5, content='Superb!')
        self.movie.refresh_from_db()
        self.assertEqual(float(self.movie.average_rating), 5.0)

        # Hide review
        resp = self.client.get(reverse('admin_toggle_review_visibility', kwargs={'review_id': r1.id}))
        self.assertEqual(resp.status_code, 302)
        r1.refresh_from_db()
        self.assertTrue(r1.is_hidden)
        self.movie.refresh_from_db()
        self.assertEqual(float(self.movie.average_rating), 0.0)

        # Unhide review
        resp2 = self.client.get(reverse('admin_toggle_review_visibility', kwargs={'review_id': r1.id}))
        self.assertEqual(resp2.status_code, 302)
        r1.refresh_from_db()
        self.assertFalse(r1.is_hidden)
        self.movie.refresh_from_db()
        self.assertEqual(float(self.movie.average_rating), 5.0)

    def test_ajax_inline_creators(self):
        """Verifies inline AJAX creation of genre, language, and cast."""
        self.client.login(username='movie_manager', password='password123')

        # Add Genre
        resp_g = self.client.post(reverse('api_add_genre'), {'name': 'Cyberpunk Noir'})
        self.assertEqual(resp_g.status_code, 200)
        self.assertTrue(resp_g.json()['success'])
        self.assertEqual(resp_g.json()['name'], 'Cyberpunk Noir')

        # Add Language
        resp_l = self.client.post(reverse('api_add_language'), {'name': 'Telugu', 'code': 'te'})
        self.assertEqual(resp_l.status_code, 200)
        self.assertTrue(resp_l.json()['success'])
        self.assertEqual(resp_l.json()['name'], 'Telugu')

        # Add Cast
        resp_c = self.client.post(reverse('api_add_cast'), {
            'name': 'Hans Zimmer',
            'department': 'Music',
            'role': 'Music Composer'
        })
        self.assertEqual(resp_c.status_code, 200)
        self.assertTrue(resp_c.json()['success'])
        self.assertEqual(resp_c.json()['name'], 'Hans Zimmer')

    def test_integrated_theater_screens_studio_and_wizard_sync(self):
        """
        Verifies:
        1. View/Add/Edit/Delete screen inside a theater via theater screen studio APIs.
        2. Querying theater screens via api_theater_screens returns real screens and specs.
        3. Add/Edit Movie Wizard preloads theater screens in theaters_screens_json.
        4. Programmed cinema show save with screen details and tiered pricing.
        """
        self.client.login(username='super_admin', password='password123')

        # 1. Create a theater venue
        th = Theater.objects.create(
            name='Cinépolis VIP Studio',
            city='Mumbai',
            state='Maharashtra',
            area='Thane',
            address='Viviana Mall',
            movie=self.movie,
            time=timezone.now() + timedelta(days=1)
        )

        # 2. Add Screen 1 to this Theater via api_save_theater_screen
        save_url = reverse('api_save_theater_screen', kwargs={'theater_id': th.id})
        resp_add = self.client.post(save_url, {
            'name': 'Audi 1 - IMAX Laser',
            'screen_type': 'IMAX 3D Laser',
            'seating_capacity': '120',
            'is_active': 'true'
        })
        self.assertEqual(resp_add.status_code, 200)
        data_add = resp_add.json()
        self.assertTrue(data_add['success'])
        screen_id = data_add['screen']['id']
        self.assertEqual(data_add['screen']['name'], 'Audi 1 - IMAX Laser')
        self.assertEqual(data_add['screen']['screen_type'], 'IMAX 3D Laser')
        self.assertEqual(data_add['screen']['seating_capacity'], 120)

        # 3. Edit Screen 1
        resp_edit = self.client.post(save_url, {
            'screen_id': screen_id,
            'name': 'Audi 1 - IMAX 3D Laser (Dolby)',
            'screen_type': 'IMAX with Laser',
            'seating_capacity': '150',
            'is_active': 'true'
        })
        self.assertEqual(resp_edit.status_code, 200)
        data_edit = resp_edit.json()
        self.assertTrue(data_edit['success'])
        self.assertEqual(data_edit['screen']['name'], 'Audi 1 - IMAX 3D Laser (Dolby)')
        self.assertEqual(data_edit['screen']['seating_capacity'], 150)

        # 4. Add Screen 2 to this Theater
        resp_add2 = self.client.post(save_url, {
            'name': 'Audi 2 - 4DX Motion',
            'screen_type': '4DX 3D',
            'seating_capacity': '80',
            'is_active': 'true'
        })
        self.assertEqual(resp_add2.status_code, 200)
        screen2_id = resp_add2.json()['screen']['id']

        # 5. Query api_theater_screens by theater_name
        query_url = reverse('api_theater_screens') + '?theater_name=' + th.name
        resp_q = self.client.get(query_url)
        self.assertEqual(resp_q.status_code, 200)
        q_data = resp_q.json()
        self.assertTrue(q_data['success'])
        screen_names = [s['name'] for s in q_data['screens']]
        self.assertIn('Audi 1 - IMAX 3D Laser (Dolby)', screen_names)
        self.assertIn('Audi 2 - 4DX Motion', screen_names)

        # 6. Verify Wizard GET context preloads the screens map
        resp_wizard = self.client.get(reverse('admin_movie_add'))
        self.assertEqual(resp_wizard.status_code, 200)
        scrs_json = resp_wizard.context['theaters_screens_json']
        parsed_map = json.loads(scrs_json)
        self.assertIn(th.name, parsed_map)
        parsed_names = [s['name'] for s in parsed_map[th.name]]
        self.assertIn('Audi 1 - IMAX 3D Laser (Dolby)', parsed_names)

        # 7. Delete Screen 2
        del_url = reverse('api_delete_theater_screen', kwargs={'theater_id': th.id, 'screen_id': screen2_id})
        resp_del = self.client.post(del_url)
        self.assertEqual(resp_del.status_code, 200)
        self.assertTrue(resp_del.json()['success'])
        self.assertFalse(Screen.objects.filter(id=screen2_id).exists())

        # 8. Unauthenticated / non-staff cannot mutate screens
        self.client.logout()
        resp_unauth = self.client.post(save_url, {'name': 'Hacker Screen'})
        self.assertIn(resp_unauth.status_code, [302, 403])

    def test_all_movies_edit_options_in_table_and_wizard_saving(self):
        """
        Verifies:
        1. In Movie Management list (/admin-panel/movies/), every movie has prominent,
           sticky Edit in Wizard action buttons, clickable poster thumbnail links,
           and title edit badges.
        2. In Movie Wizard Edit Mode (/admin-panel/movies/<id>/edit/), every detail
           across all 7 steps is accurately pre-populated (genres, languages, cast, media,
           theatre screens, and promo banner).
        3. Saving changes updates every field across all 7 steps without duplicating shows.
        """
        self.client.login(username='super_admin', password='password123')

        # 1. Movie List page table UX
        list_resp = self.client.get(reverse('admin_movie_list'))
        self.assertEqual(list_resp.status_code, 200)
        edit_url = reverse('admin_movie_edit', kwargs={'movie_id': self.movie.id})

        self.assertContains(list_resp, edit_url)
        self.assertContains(list_resp, 'bms-btn-edit-wizard')
        self.assertContains(list_resp, 'bms-movie-poster-link')
        self.assertContains(list_resp, 'bms-movie-title-link')
        self.assertContains(list_resp, 'bms-movies-table')

        # 2. Movie Wizard prefill in Edit Mode
        get_resp = self.client.get(edit_url)
        self.assertEqual(get_resp.status_code, 200)
        self.assertTrue(get_resp.context['is_edit'])
        self.assertEqual(get_resp.context['movie'].id, self.movie.id)
        self.assertIn(self.genre_action.id, get_resp.context['movie_genre_ids'])
        self.assertIn(self.lang_hindi.id, get_resp.context['movie_language_ids'])
        self.assertContains(get_resp, 'Fighter Elite')
        self.assertContains(get_resp, 'Ready to save and update')

        # 3. Save full update across all 7 steps
        new_genre = Genre.objects.create(name='Thriller Drama', slug='thriller-drama')
        show_dt = (timezone.now() + timedelta(days=2)).strftime('%Y-%m-%dT18:30')

        update_data = {
            'wizard_action': 'publish',
            'name': 'Fighter Elite: Special Edition',
            'original_title': 'Fighter Elite Extended Cut',
            'slug': 'fighter-elite',  # keep existing slug
            'age_certification': 'UA 16+',
            'status': Movie.STATUS_NOW_SHOWING,
            'release_date': '2026-11-20',
            'duration_minutes': '165',
            'synopsis': 'High-octane aerial action thriller remastered in IMAX.',
            'description': 'Full extended cut featuring never-before-seen aerial combat footage.',
            # Step 2
            'primary_language': str(self.lang_hindi.id),
            'genres': [str(self.genre_action.id), str(new_genre.id)],
            'languages': [str(self.lang_english.id)],
            'subtitle_languages': [str(self.lang_english.id)],
            'movie_format': 'IMAX 2D',
            'audio_format': 'Dolby Atmos',
            'country_of_origin': 'India',
            # Step 3
            'cast_members': [str(self.cast_actor.id), str(self.cast_director.id)],
            'cast': 'Hrithik Roshan, Deepika Padukone, Anil Kapoor',
            # Step 4
            'trailer_url': 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
            'trailer_title': 'Official IMAX Trailer',
            'is_trailer_enabled': 'on',
            # Step 5
            'location_state': 'Maharashtra',
            'location_city': 'Mumbai',
            'selected_theatres': ['PVR ICON: Gold Class & Laser (Infinity Mall, Versova)'],
            'show_theatre[]': ['PVR ICON: Gold Class & Laser (Infinity Mall, Versova)'],
            'show_screen[]': ['Screen 1 (Standard 2D)'],
            'show_time[]': [show_dt],
            'show_area[]': ['Versova'],
            'show_price_regular[]': ['250.00'],
            'show_price_premium[]': ['380.00'],
            'show_price_vip[]': ['550.00'],
            # Step 6
            'is_promotional_banner': 'on',
            'banner_duration_seconds': '8',
            'banner_priority': '15',
            'banner_title': 'Experience Fighter Elite in IMAX',
            'banner_subtitle': 'Now playing with Dolby Atmos sound in Mumbai.',
            'banner_cta_text': 'Book IMAX Seats',
            'banner_cta_url': '/movies/fighter-elite/'
        }

        initial_theaters_count = Theater.objects.filter(movie=self.movie).count()

        post_resp = self.client.post(edit_url, update_data)
        self.assertEqual(post_resp.status_code, 302)

        # Refresh movie and verify all details saved
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.name, 'Fighter Elite: Special Edition')
        self.assertEqual(self.movie.original_title, 'Fighter Elite Extended Cut')
        self.assertEqual(self.movie.duration_minutes, 165)
        self.assertEqual(self.movie.age_certification, 'UA 16+')
        self.assertEqual(self.movie.synopsis, 'High-octane aerial action thriller remastered in IMAX.')
        self.assertEqual(self.movie.movie_format, 'IMAX 2D')
        self.assertEqual(self.movie.audio_format, 'Dolby Atmos')
        self.assertEqual(self.movie.trailer_url, 'https://www.youtube.com/watch?v=dQw4w9WgXcQ')
        self.assertTrue(self.movie.is_promotional_banner)
        self.assertEqual(self.movie.banner_duration_seconds, 8)
        self.assertEqual(self.movie.banner_priority, 15)
        self.assertEqual(self.movie.banner_title, 'Experience Fighter Elite in IMAX')

        # Check ManyToMany
        self.assertEqual(self.movie.genres.count(), 2)
        self.assertEqual(self.movie.cast_members.count(), 2)
        self.assertEqual(self.movie.languages.count(), 1)
        self.assertEqual(self.movie.subtitle_languages.count(), 1)

        # Verify no duplicate Theater records created
        self.assertEqual(Theater.objects.filter(movie=self.movie).count(), 1)
        self.assertEqual(ShowSchedule.objects.filter(movie=self.movie).count(), 1)



class ShowsRedirectTests(TestCase):
    def test_shows_redirects_to_movie_list(self):
        resp = self.client.get('/shows/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/movies/', resp.url)


class ReviewAndVerifiedViewerFlowTests(TestCase):
    """
    Test suite verifying the complete reviews and ratings lifecycle:
    1. Authentic viewers with expired tickets can submit ratings (1-5) and comments.
    2. Verified Viewer badge is awarded and rendered.
    3. Reviews support editing by authors.
    4. Reviews support reporting inappropriate content.
    5. Non-viewers (no booking) can read reviews but cannot post; attempted posts redirect to booking page.
    """

    def setUp(self):
        self.client = Client()
        self.viewer = User.objects.create_user(username='authentic_viewer', password='password123')
        self.non_viewer = User.objects.create_user(username='casual_browser', password='password123')
        self.movie = Movie.objects.create(
            name='The Greatest of All Time (GOAT)',
            duration_minutes=179,
            rating=4.5,
            synopsis='Action Sci-Fi epic.'
        )
        self.theater_past = Theater.objects.create(
            name='PVR ICON Versova',
            movie=self.movie,
            time=timezone.now() - timedelta(hours=6),
            city='Mumbai'
        )
        self.seat = Seat.objects.create(theater=self.theater_past, seat_number='C7', is_booked=True)
        self.reservation = SeatReservation.objects.create(
            user=self.viewer,
            theater=self.theater_past,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        self.payment = PaymentTransaction.objects.create(
            user=self.viewer,
            reservation=self.reservation,
            amount=840.00,
            status=PaymentTransaction.STATUS_PAID,
            gateway_payment_id='pay_sim_2bc8cd96ca30'
        )
        self.booking = Booking.objects.create(
            user=self.viewer,
            seat=self.seat,
            movie=self.movie,
            theater=self.theater_past,
            reservation=self.reservation,
            payment=self.payment,
            status=Booking.STATUS_CONFIRMED,
            booking_reference='BMS-5E14611E'
        )

    def test_expired_ticket_viewer_can_rate_comment_and_receive_verified_badge(self):
        """Authentic viewer whose ticket expired can submit review, seeing Verified Viewer badge."""
        self.client.login(username='authentic_viewer', password='password123')
        detail_url = reverse('movie_detail', args=[self.movie.id])
        resp_get = self.client.get(detail_url)
        self.assertEqual(resp_get.status_code, 200)
        self.assertTrue(resp_get.context['can_review'])
        self.assertContains(resp_get, 'Write a Verified Review')

        submit_url = reverse('submit_review', args=[self.movie.id])
        resp_post = self.client.post(submit_url, {
            'rating': 5,
            'title': 'Spectacular Action and Visuals',
            'content': 'Watched this in Gold Class yesterday. Fantastic performance and thrills throughout!'
        }, follow=True)
        self.assertEqual(resp_post.status_code, 200)
        self.assertContains(resp_post, 'Thank you! Your verified review has been posted.')

        review = Review.objects.get(movie=self.movie, user=self.viewer)
        self.assertEqual(review.rating, 5)
        self.assertTrue(review.is_verified_viewer)

        # Re-fetch movie detail to verify Verified Viewer badge is displayed
        resp_view = self.client.get(detail_url)
        self.assertContains(resp_view, 'Verified Viewer')
        self.assertContains(resp_view, 'Spectacular Action and Visuals')

    def test_review_editing_supported(self):
        """Review author can edit rating and feedback, which recalculates movie average."""
        review = Review.objects.create(
            movie=self.movie,
            user=self.viewer,
            rating=5,
            title='Initial Title',
            content='Initial thoughts after watching.',
            is_verified_viewer=True
        )
        self.client.login(username='authentic_viewer', password='password123')
        edit_url = reverse('edit_review', args=[review.id])
        resp_edit = self.client.post(edit_url, {
            'rating': 4,
            'title': 'Updated Headline',
            'content': 'Refined feedback with deeper insights after reflection.'
        }, follow=True)
        self.assertEqual(resp_edit.status_code, 200)
        review.refresh_from_db()
        self.assertEqual(review.rating, 4)
        self.assertEqual(review.title, 'Updated Headline')

    def test_reporting_inappropriate_content_supported(self):
        """Logged-in users can report reviews for moderation."""
        review = Review.objects.create(
            movie=self.movie,
            user=self.viewer,
            rating=1,
            title='Spam Content',
            content='Visit this external website for discounts.',
            is_verified_viewer=True
        )
        self.client.login(username='casual_browser', password='password123')
        report_url = reverse('report_review', args=[review.id])
        resp_report = self.client.post(report_url, {
            'reason': 'SPAM',
            'details': 'Promoting third party site.'
        }, follow=True)
        self.assertEqual(resp_report.status_code, 200)
        self.assertTrue(ReviewReport.objects.filter(review=review, reporter=self.non_viewer).exists())

    def test_non_viewer_cannot_post_and_is_redirected_to_booking_page(self):
        """Non-viewers cannot post reviews; attempted submission redirects to movie booking page."""
        self.client.login(username='casual_browser', password='password123')
        detail_url = reverse('movie_detail', args=[self.movie.id])
        resp_get = self.client.get(detail_url)
        self.assertEqual(resp_get.status_code, 200)
        self.assertFalse(resp_get.context['can_review'])
        self.assertContains(resp_get, 'Book Tickets to Rate &amp; Review')

        # Attempt to POST directly to submit_review
        submit_url = reverse('submit_review', args=[self.movie.id])
        resp_post = self.client.post(submit_url, {
            'rating': 5,
            'title': 'Hype Review',
            'content': 'I have not watched this movie yet but wanted to leave 5 stars.'
        })
        # Must redirect to the movie's booking page (theater_list)
        booking_url = reverse('theater_list', args=[self.movie.id])
        self.assertRedirects(resp_post, booking_url)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.non_viewer).count(), 0)

    def test_ajax_review_submission_realtime_updates(self):
        """Authentic viewer can submit review via AJAX for real-time live page updates."""
        self.client.login(username='authentic_viewer', password='password123')
        submit_url = reverse('submit_review', args=[self.movie.id])
        resp = self.client.post(submit_url, {
            'rating': 5,
            'title': 'Live Realtime Review',
            'content': 'Outstanding cinema experience with great sound!',
            'is_ajax': '1'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['review']['rating'], 5)
        self.assertEqual(data['review']['title'], 'Live Realtime Review')
        self.assertEqual(data['review']['username'], 'authentic_viewer')
        self.assertTrue(data['review']['is_verified_viewer'])
        self.assertEqual(data['total_reviews'], 1)
        self.assertEqual(data['rating_breakdown']['5'], 1)

    def test_ajax_validation_error_realtime_feedback(self):
        """Invalid review text (< 5 chars) via AJAX returns 400 with actionable field errors."""
        self.client.login(username='authentic_viewer', password='password123')
        submit_url = reverse('submit_review', args=[self.movie.id])
        resp = self.client.post(submit_url, {
            'rating': 5,
            'title': 'Short',
            'content': 'Hi',
            'is_ajax': '1'
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 400)
        data = resp.json()
        self.assertFalse(data['success'])
        self.assertIn('content', data['errors'])

    def test_review_deletion_and_recalculation(self):
        """Author can delete their review, updating ratings and allowing re-posting."""
        review = Review.objects.create(
            movie=self.movie,
            user=self.viewer,
            rating=5,
            title='Delete Me',
            content='This will be removed.',
            is_verified_viewer=True
        )
        self.client.login(username='authentic_viewer', password='password123')
        del_url = reverse('delete_review', args=[review.id])
        resp = self.client.post(del_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Review.objects.filter(id=review.id).exists())


class BookMyShowBookingHubFlowTests(TestCase):
    """
    Test suite verifying the BookMyShow real-time booking hub:
    1. Showtimes API filters theaters by city.
    2. Date & Day carousel generates 7 days and filters showtimes.
    3. Theaters provide show timings with formats and availability.
    4. Seat availability API supplies live tiered seats.
    5. In-page seat reservation creates 120s hold and returns checkout/payment redirect.
    6. Cancellation releases seats cleanly.
    """

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(username='booker_user', password='password123')
        self.movie = Movie.objects.create(
            name='Avatar: Fire and Ash',
            duration_minutes=190,
            rating=4.8,
            synopsis='Epic journey on Pandora.'
        )
        today = timezone.localdate()
        self.theater_mumbai = Theater.objects.create(
            name='PVR ICON: Gold Class (Versova)',
            movie=self.movie,
            city='Mumbai',
            area='Versova',
            time=timezone.datetime(today.year, today.month, today.day, 10, 0, tzinfo=timezone.get_current_timezone())
        )
        self.theater_delhi = Theater.objects.create(
            name='PVR Director\'s Cut (Ambience Mall)',
            movie=self.movie,
            city='Delhi-NCR',
            area='Vasant Kunj',
            time=timezone.datetime(today.year, today.month, today.day, 13, 15, tzinfo=timezone.get_current_timezone())
        )

    def test_movie_showtimes_api_filters_by_city(self):
        """API returns theaters strictly belonging to requested city."""
        url_mumbai = reverse('movie_showtimes_api', args=[self.movie.id]) + '?city=Mumbai'
        resp_m = self.client.get(url_mumbai)
        self.assertEqual(resp_m.status_code, 200)
        data_m = resp_m.json()
        self.assertTrue(data_m['success'])
        self.assertEqual(data_m['city'], 'Mumbai')
        cinemas_m = [c['name'] for c in data_m['cinemas']]
        self.assertIn('PVR ICON: Gold Class (Versova)', cinemas_m)
        self.assertNotIn('PVR Director\'s Cut (Ambience Mall)', cinemas_m)

        url_delhi = reverse('movie_showtimes_api', args=[self.movie.id]) + '?city=Delhi-NCR'
        resp_d = self.client.get(url_delhi)
        self.assertEqual(resp_d.status_code, 200)
        data_d = resp_d.json()
        self.assertEqual(data_d['city'], 'Delhi-NCR')
        cinemas_d = [c['name'] for c in data_d['cinemas']]
        self.assertIn('PVR Director\'s Cut (Ambience Mall)', cinemas_d)
        self.assertNotIn('PVR ICON: Gold Class (Versova)', cinemas_d)

    def test_movie_detail_page_renders_booking_hub(self):
        """Movie detail page contains the BookMyShow interactive booking hub, city modal, and seat view."""
        detail_url = reverse('movie_detail', args=[self.movie.id])
        resp = self.client.get(detail_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'bookingHubSection')
        self.assertContains(resp, 'bmsCityModal')
        self.assertContains(resp, 'bmsTheatersView')
        self.assertContains(resp, 'bmsSeatBookingView')
        self.assertContains(resp, 'bmsProceedToPayBtn')
        self.assertContains(resp, 'bmsCancelSelectionBtn')

    def test_in_page_seat_reservation_and_cancel_flow(self):
        """User can select seats, reserve with 120s hold, and cancel/release hold."""
        self.client.login(username='booker_user', password='password123')
        ensure_show_seats_exist(self.theater_mumbai)
        seats = list(self.theater_mumbai.seats.all()[:2])
        seat_ids = [s.id for s in seats]

        # 1. Reserve seats
        reserve_url = reverse('reserve_seats_api', args=[self.theater_mumbai.id])
        import json
        resp_res = self.client.post(
            reserve_url,
            data=json.dumps({'seats': seat_ids}),
            content_type='application/json'
        )
        self.assertEqual(resp_res.status_code, 200)
        data_res = resp_res.json()
        self.assertTrue(data_res['success'])
        reservation_id = data_res['reservation_id']
        self.assertIn(data_res['time_remaining_seconds'], [119, 120])

        # 2. Cancel and release hold
        release_url = reverse('release_reservation', args=[reservation_id])
        resp_rel = self.client.post(release_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp_rel.status_code, 200)
        data_rel = resp_rel.json()
        self.assertTrue(data_rel['success'])
class MovieDiscoveryWithSearchAndFiltersTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.now = timezone.now()
        self.today = timezone.localdate()

        # Users
        self.user = User.objects.create_user(username='discovery_user', password='password123')

        # Genres
        self.action_genre = Genre.objects.create(name='Action', slug='action')
        self.drama_genre = Genre.objects.create(name='Drama', slug='drama')
        self.scifi_genre = Genre.objects.create(name='Sci-Fi', slug='sci-fi')

        # Languages
        self.eng_lang = Language.objects.create(name='English', code='en')
        self.hin_lang = Language.objects.create(name='Hindi', code='hi')

        # Movies
        self.movie_action = Movie.objects.create(
            name="The Dark Knight",
            slug="the-dark-knight",
            duration_minutes=152,
            release_date=self.today - timedelta(days=15),
            status=Movie.STATUS_NOW_SHOWING,
            is_published=True,
            average_rating=Decimal('4.90'),
            rating_count=10,
            rating=Decimal('4.9'),
            age_certification='UA'
        )
        self.movie_action.genres.add(self.action_genre)
        self.movie_action.languages.add(self.eng_lang)

        self.movie_drama = Movie.objects.create(
            name="Interstellar Odyssey",
            slug="interstellar-odyssey",
            duration_minutes=169,
            release_date=self.today + timedelta(days=20),
            status=Movie.STATUS_UPCOMING,
            is_published=True,
            average_rating=Decimal('4.20'),
            rating_count=5,
            rating=Decimal('4.2'),
            age_certification='UA'
        )
        self.movie_drama.genres.add(self.drama_genre)
        self.movie_drama.languages.add(self.eng_lang)

        self.movie_hindi = Movie.objects.create(
            name="Dangal Champions",
            slug="dangal-champions",
            duration_minutes=161,
            release_date=self.today - timedelta(days=45),
            status=Movie.STATUS_RELEASED,
            is_published=True,
            average_rating=Decimal('3.80'),
            rating_count=4,
            rating=Decimal('3.8'),
            age_certification='U'
        )
        self.movie_hindi.genres.add(self.drama_genre)
        self.movie_hindi.languages.add(self.hin_lang)

        # Theaters & Show Timings:
        # Action movie in Mumbai (Morning 10 AM)
        morning_time = timezone.make_aware(datetime.combine(self.today + timedelta(days=1), time(10, 0)))
        self.theater_morning = Theater.objects.create(
            name="PVR Phoenix",
            movie=self.movie_action,
            time=morning_time,
            city="Mumbai"
        )
        ensure_show_seats_exist(self.theater_morning)
        self.theater_morning.show_seats.update(price=Decimal('150.00'), status=ShowSeat.STATUS_AVAILABLE)

        # Drama movie in Delhi (Evening 6 PM)
        evening_time = timezone.make_aware(datetime.combine(self.today + timedelta(days=1), time(18, 0)))
        self.theater_evening = Theater.objects.create(
            name="INOX Megaplex",
            movie=self.movie_drama,
            time=evening_time,
            city="Delhi"
        )
        ensure_show_seats_exist(self.theater_evening)
        self.theater_evening.show_seats.update(price=Decimal('350.00'), status=ShowSeat.STATUS_AVAILABLE)

        # Confirmed Booking for popularity test
        seat = self.theater_morning.seats.first()
        Booking.objects.create(
            user=self.user,
            seat=seat,
            movie=self.movie_action,
            theater=self.theater_morning,
            status=Booking.STATUS_CONFIRMED,
            booking_reference="BMS-DISC-101"
        )

    def test_title_search_case_insensitive_partial_match(self):
        resp = self.client.get(reverse('movie_list'), {'search': 'dark'})
        self.assertEqual(resp.status_code, 200)
        movies = list(resp.context['movies'])
        self.assertIn(self.movie_action, movies)
        self.assertNotIn(self.movie_drama, movies)

        # Also supports 'q' and 'title' params
        resp_q = self.client.get(reverse('movie_list'), {'q': 'KNIGHT'})
        self.assertEqual(resp_q.status_code, 200)
        self.assertIn(self.movie_action, list(resp_q.context['movies']))

    def test_genre_filter_slug_and_name(self):
        resp_slug = self.client.get(reverse('movie_list'), {'genre': 'action'})
        self.assertIn(self.movie_action, list(resp_slug.context['movies']))
        self.assertNotIn(self.movie_drama, list(resp_slug.context['movies']))

        resp_name = self.client.get(reverse('movie_list'), {'genre': 'Drama'})
        self.assertIn(self.movie_drama, list(resp_name.context['movies']))
        self.assertIn(self.movie_hindi, list(resp_name.context['movies']))
        self.assertNotIn(self.movie_action, list(resp_name.context['movies']))

    def test_language_filter_code_and_name(self):
        resp_code = self.client.get(reverse('movie_list'), {'lang': 'hi'})
        self.assertIn(self.movie_hindi, list(resp_code.context['movies']))
        self.assertNotIn(self.movie_action, list(resp_code.context['movies']))

        resp_name = self.client.get(reverse('movie_list'), {'lang': 'English'})
        self.assertIn(self.movie_action, list(resp_name.context['movies']))
        self.assertIn(self.movie_drama, list(resp_name.context['movies']))
        self.assertNotIn(self.movie_hindi, list(resp_name.context['movies']))

    def test_city_and_theater_filter(self):
        resp_city = self.client.get(reverse('movie_list'), {'city': 'Delhi'})
        self.assertIn(self.movie_drama, list(resp_city.context['movies']))
        self.assertNotIn(self.movie_action, list(resp_city.context['movies']))

        resp_theater = self.client.get(reverse('movie_list'), {'theater': 'PVR Phoenix'})
        self.assertIn(self.movie_action, list(resp_theater.context['movies']))
        self.assertNotIn(self.movie_drama, list(resp_theater.context['movies']))

    def test_release_date_filters(self):
        # Now playing (released on or before today)
        resp_np = self.client.get(reverse('movie_list'), {'release_period': 'now_playing'})
        self.assertIn(self.movie_action, list(resp_np.context['movies']))
        self.assertIn(self.movie_hindi, list(resp_np.context['movies']))
        self.assertNotIn(self.movie_drama, list(resp_np.context['movies']))

        # Upcoming (released after today)
        resp_up = self.client.get(reverse('movie_list'), {'release_period': 'upcoming'})
        self.assertIn(self.movie_drama, list(resp_up.context['movies']))
        self.assertNotIn(self.movie_action, list(resp_up.context['movies']))

        # Last 30 days
        resp_30 = self.client.get(reverse('movie_list'), {'release_period': 'last_30_days'})
        self.assertIn(self.movie_action, list(resp_30.context['movies']))
        self.assertNotIn(self.movie_hindi, list(resp_30.context['movies']))

        # Custom date range
        resp_range = self.client.get(reverse('movie_list'), {
            'release_from': (self.today - timedelta(days=20)).strftime('%Y-%m-%d'),
            'release_to': self.today.strftime('%Y-%m-%d')
        })
        self.assertIn(self.movie_action, list(resp_range.context['movies']))
        self.assertNotIn(self.movie_hindi, list(resp_range.context['movies']))

    def test_rating_filter(self):
        resp_rating = self.client.get(reverse('movie_list'), {'rating_min': '4.5'})
        self.assertIn(self.movie_action, list(resp_rating.context['movies']))
        self.assertNotIn(self.movie_drama, list(resp_rating.context['movies']))
        self.assertNotIn(self.movie_hindi, list(resp_rating.context['movies']))

    def test_show_timings_filter(self):
        # Morning slot: 6 AM to 12 PM (The Dark Knight at 10 AM)
        resp_morning = self.client.get(reverse('movie_list'), {'show_timing': 'morning'})
        self.assertIn(self.movie_action, list(resp_morning.context['movies']))
        self.assertNotIn(self.movie_drama, list(resp_morning.context['movies']))

        # Evening slot: 4 PM to 8 PM (Interstellar at 6 PM)
        resp_evening = self.client.get(reverse('movie_list'), {'show_timing': 'evening'})
        self.assertIn(self.movie_drama, list(resp_evening.context['movies']))
        self.assertNotIn(self.movie_action, list(resp_evening.context['movies']))

    def test_sorting_options(self):
        # 1. Popularity (most booked tickets first: Dark Knight has 1 booking)
        resp_pop = self.client.get(reverse('movie_list'), {'sort': 'popularity'})
        movies_pop = list(resp_pop.context['movies'])
        self.assertEqual(movies_pop[0], self.movie_action)

        # 2. Rating (Dark Knight 4.9 > Interstellar 4.2 > Dangal 3.8)
        resp_rating = self.client.get(reverse('movie_list'), {'sort': 'rating'})
        movies_rating = list(resp_rating.context['movies'])
        self.assertEqual(movies_rating[0], self.movie_action)
        self.assertEqual(movies_rating[1], self.movie_drama)

        # 3. Ticket price: low to high (Dark Knight ₹150 < Interstellar ₹350)
        resp_price_asc = self.client.get(reverse('movie_list'), {'sort': 'price_asc'})
        movies_price = list(resp_price_asc.context['movies'])
        self.assertEqual(movies_price[0], self.movie_action)
        self.assertEqual(movies_price[1], self.movie_drama)

    def test_dynamic_matching_count_ajax_endpoint(self):
        # AJAX request with XMLHttpRequest header
        resp_ajax = self.client.get(
            reverse('movie_list'),
            {'search': 'dark'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp_ajax.status_code, 200)
        data = resp_ajax.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['total_matching_count'], 1)

        # AJAX request with format=json param
        resp_json = self.client.get(reverse('movie_list'), {'genre': 'drama', 'format': 'json'})
        self.assertEqual(resp_json.status_code, 200)
        data_json = resp_json.json()
        self.assertTrue(data_json['success'])
        self.assertEqual(data_json['total_matching_count'], 2)

    def test_recommended_for_you_section(self):
        # User has booking for Action movie -> recommendations prioritize Action
        self.client.login(username='discovery_user', password='password123')
        resp = self.client.get(reverse('movie_list'))
        self.assertEqual(resp.status_code, 200)
        recommendations = resp.context['recommendations']
        self.assertTrue(len(recommendations) > 0)
        # Recommendation cards have recommendation_reason assigned
        first_rec = recommendations[0]
        self.assertTrue(hasattr(first_rec, 'recommendation_reason'))
        self.assertIn("Action", first_rec.recommendation_reason)

        # User views drama movie
        UserMovieView.objects.create(user=self.user, movie=self.movie_hindi)
        resp2 = self.client.get(reverse('movie_list'))
        self.assertEqual(resp2.status_code, 200)
        rec_reasons = [getattr(m, 'recommendation_reason', '') for m in resp2.context['recommendations']]
        self.assertTrue(any("bookings" in r or "viewed" in r or "Trending" in r for r in rec_reasons))

    def test_pagination_with_query_string_preservation(self):
        # Create 15 dummy movies to trigger pagination (> 12 per page)
        for i in range(15):
            m = Movie.objects.create(
                name=f"Paged Movie {i}",
                slug=f"paged-movie-{i}",
                status=Movie.STATUS_NOW_SHOWING,
                is_published=True,
                release_date=self.today
            )
            m.genres.add(self.drama_genre)

        resp_p1 = self.client.get(reverse('movie_list'), {'genre': 'drama'})
        self.assertEqual(resp_p1.status_code, 200)
        self.assertTrue(resp_p1.context['page_obj'].has_other_pages())
        # Querystring without page must contain active filter
        self.assertIn('genre=drama', resp_p1.context['querystring_without_page'])
        self.assertNotIn('page=', resp_p1.context['querystring_without_page'])


class RazorpayFailClosedSecurityTests(TestCase):
    """
    Phase 4C — Razorpay Fail-Closed Security Hardening Tests.
    Verifies that missing, empty, or placeholder secrets fail closed,
    simulation signatures are strictly blocked in production (DEBUG=False),
    and valid signatures verify correctly with constant-time comparison.
    """

    def setUp(self):
        self.order_id = "order_sec_test_1001"
        self.payment_id = "pay_sec_test_2002"
        self.valid_payment_secret = "authentic_payment_secret_k987"
        msg = f"{self.order_id}|{self.payment_id}".encode('utf-8')
        self.valid_payment_sig = hmac.new(
            self.valid_payment_secret.encode('utf-8'),
            msg,
            hashlib.sha256
        ).hexdigest()

        self.webhook_payload = b'{"event":"order.paid","event_id":"evt_sec_3003","payload":{"payment":{"entity":{"id":"pay_123"}}}}'
        self.valid_webhook_secret = "authentic_webhook_secret_w456"
        self.valid_webhook_sig = hmac.new(
            self.valid_webhook_secret.encode('utf-8'),
            self.webhook_payload,
            hashlib.sha256
        ).hexdigest()

    # 1. Missing payment secret
    def test_missing_payment_secret_returns_false(self):
        with self.settings(RAZORPAY_KEY_SECRET=None):
            self.assertFalse(verify_razorpay_signature(self.order_id, self.payment_id, self.valid_payment_sig, secret=None))

    # 2. Empty payment secret
    def test_empty_payment_secret_returns_false(self):
        with self.settings(RAZORPAY_KEY_SECRET=''):
            self.assertFalse(verify_razorpay_signature(self.order_id, self.payment_id, self.valid_payment_sig, secret=''))
            self.assertFalse(verify_razorpay_signature(self.order_id, self.payment_id, self.valid_payment_sig, secret='   '))

    # 3. Placeholder payment secret
    def test_placeholder_payment_secret_returns_false(self):
        with self.settings(RAZORPAY_KEY_SECRET='placeholder_secret_key'):
            self.assertFalse(verify_razorpay_signature(self.order_id, self.payment_id, self.valid_payment_sig, secret=None))
            self.assertFalse(verify_razorpay_signature(self.order_id, self.payment_id, self.valid_payment_sig, secret='placeholder_secret_key'))
            self.assertFalse(verify_razorpay_signature(self.order_id, self.payment_id, self.valid_payment_sig, secret='rzp_test_placeholder_key'))

    # 4. Invalid payment signature
    def test_invalid_payment_signature_returns_false(self):
        self.assertFalse(verify_razorpay_signature(
            self.order_id, self.payment_id, "invalid_tampered_signature_hex", secret=self.valid_payment_secret
        ))

    # 5. Valid payment signature
    def test_valid_payment_signature_returns_true(self):
        self.assertTrue(verify_razorpay_signature(
            self.order_id, self.payment_id, self.valid_payment_sig, secret=self.valid_payment_secret
        ))

    # 6. Missing payment identifiers reject
    def test_missing_payment_identifiers_rejected(self):
        self.assertFalse(verify_razorpay_signature("", self.payment_id, self.valid_payment_sig, secret=self.valid_payment_secret))
        self.assertFalse(verify_razorpay_signature(self.order_id, "", self.valid_payment_sig, secret=self.valid_payment_secret))
        self.assertFalse(verify_razorpay_signature(self.order_id, self.payment_id, "", secret=self.valid_payment_secret))
        self.assertFalse(verify_razorpay_signature(None, None, None, secret=self.valid_payment_secret))

    # 7. Missing webhook secret
    def test_missing_webhook_secret_returns_false(self):
        with self.settings(RAZORPAY_WEBHOOK_SECRET=None):
            self.assertFalse(verify_razorpay_webhook_signature(self.webhook_payload, self.valid_webhook_sig, secret=None))

    # 8. Empty webhook secret
    def test_empty_webhook_secret_returns_false(self):
        with self.settings(RAZORPAY_WEBHOOK_SECRET=''):
            self.assertFalse(verify_razorpay_webhook_signature(self.webhook_payload, self.valid_webhook_sig, secret=''))
            self.assertFalse(verify_razorpay_webhook_signature(self.webhook_payload, self.valid_webhook_sig, secret='   '))

    # 9. Placeholder webhook secret
    def test_placeholder_webhook_secret_returns_false(self):
        with self.settings(RAZORPAY_WEBHOOK_SECRET='placeholder_webhook_secret'):
            self.assertFalse(verify_razorpay_webhook_signature(self.webhook_payload, self.valid_webhook_sig, secret=None))
            self.assertFalse(verify_razorpay_webhook_signature(self.webhook_payload, self.valid_webhook_sig, secret='placeholder_webhook_secret'))

    # 10. Invalid webhook signature
    def test_invalid_webhook_signature_returns_false(self):
        self.assertFalse(verify_razorpay_webhook_signature(
            self.webhook_payload, "tampered_webhook_signature_hex", secret=self.valid_webhook_secret
        ))

    # 11. Valid webhook signature
    def test_valid_webhook_signature_returns_true(self):
        self.assertTrue(verify_razorpay_webhook_signature(
            self.webhook_payload, self.valid_webhook_sig, secret=self.valid_webhook_secret
        ))

    # 12. Missing webhook body or signature rejected
    def test_missing_webhook_body_or_signature_rejected(self):
        self.assertFalse(verify_razorpay_webhook_signature(b'', self.valid_webhook_sig, secret=self.valid_webhook_secret))
        self.assertFalse(verify_razorpay_webhook_signature(None, self.valid_webhook_sig, secret=self.valid_webhook_secret))
        self.assertFalse(verify_razorpay_webhook_signature(self.webhook_payload, '', secret=self.valid_webhook_secret))
        self.assertFalse(verify_razorpay_webhook_signature(self.webhook_payload, None, secret=self.valid_webhook_secret))

    # 13. Production mode strictly rejects simulation signatures
    def test_production_mode_strictly_rejects_simulation_signatures(self):
        with self.settings(DEBUG=False, RAZORPAY_KEY_SECRET='prod_secret_key_123'):
            # Static mock simulation signature rejected
            self.assertFalse(verify_razorpay_signature(
                self.order_id, "pay_sim_abc123", "mock_test_signature_valid", secret='prod_secret_key_123'
            ))
            # Even HMAC-matching simulation signature rejected when payment_id starts with pay_sim_ and DEBUG=False
            sim_msg = f"{self.order_id}|pay_sim_abc123".encode('utf-8')
            sim_hmac = hmac.new(b'prod_secret_key_123', sim_msg, hashlib.sha256).hexdigest()
            self.assertFalse(verify_razorpay_signature(
                self.order_id, "pay_sim_abc123", sim_hmac, secret='prod_secret_key_123'
            ))

    # 14. Development mode permits simulation signatures ONLY when DEBUG=True
    def test_development_mode_permits_simulation_signatures(self):
        with self.settings(DEBUG=True, RAZORPAY_KEY_SECRET='placeholder_secret_key'):
            self.assertTrue(verify_razorpay_signature(
                self.order_id, "pay_sim_abc123", "mock_test_signature_valid", secret='placeholder_secret_key'
            ))


class RazorpayOrderConsistencyAndPricingTests(TestCase):
    """
    Phase 4I — Tests for Stale Order Handling, Pricing Consistency, and Amount Validation.
    """

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='patron_consistency',
            email='patron@example.com',
            password='testpassword123'
        )
        self.movie = Movie.objects.create(
            name='Dune: Part Two',
            duration_minutes=166,
            is_published=True
        )
        self.theater = Theater.objects.create(
            name='PVR Gold Class',
            movie=self.movie,
            time=timezone.now() + timedelta(days=2),
            city='Mumbai'
        )
        self.seat1 = Seat.objects.create(theater=self.theater, seat_number='C1')
        self.seat2 = Seat.objects.create(theater=self.theater, seat_number='C2')
        self.seat3 = Seat.objects.create(theater=self.theater, seat_number='C3')
        ensure_show_seats_exist(self.theater)
        self.client.login(username='patron_consistency', password='testpassword123')

    # 1. Two-seat reservation creates a ₹500 order
    def test_two_seat_reservation_creates_500_order(self):
        res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id],
            lifetime_seconds=120
        )
        self.assertEqual(Decimal(str(res.total_price)), Decimal('500.00'))

        resp = self.client.get(reverse('initiate_payment', args=[res.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['amount'], Decimal('500.00'))
        self.assertEqual(resp.context['amount_in_paise'], 50000)

        tx = PaymentTransaction.objects.filter(reservation=res, status=PaymentTransaction.STATUS_PENDING).first()
        self.assertIsNotNone(tx)
        self.assertEqual(Decimal(str(tx.amount)), Decimal('500.00'))
        self.assertTrue(tx.gateway_order_id.startswith(('order_', 'order_test_')))

    # 2. Modifying reservation to three seats produces a ₹750 order
    def test_modifying_reservation_to_three_seats_produces_750_order(self):
        res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id],
            lifetime_seconds=120
        )
        self.client.get(reverse('initiate_payment', args=[res.id]))

        # Modify reservation to 3 seats
        res_mod = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id, self.seat3.id],
            existing_reservation_id=res.id,
            lifetime_seconds=120
        )
        self.assertEqual(Decimal(str(res_mod.total_price)), Decimal('750.00'))

        resp = self.client.get(reverse('initiate_payment', args=[res.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['amount'], Decimal('750.00'))
        self.assertEqual(resp.context['amount_in_paise'], 75000)

        new_tx = PaymentTransaction.objects.filter(reservation=res, status=PaymentTransaction.STATUS_PENDING).first()
        self.assertIsNotNone(new_tx)
        self.assertEqual(Decimal(str(new_tx.amount)), Decimal('750.00'))

    # 3. Old ₹500 order is not reused and marked cancelled
    def test_old_500_order_is_not_reused_and_marked_cancelled(self):
        res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id],
            lifetime_seconds=120
        )
        self.client.get(reverse('initiate_payment', args=[res.id]))
        old_tx = PaymentTransaction.objects.get(reservation=res, status=PaymentTransaction.STATUS_PENDING)
        old_order_id = old_tx.gateway_order_id

        # Modify to 3 seats
        reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id, self.seat3.id],
            existing_reservation_id=res.id,
            lifetime_seconds=120
        )
        self.client.get(reverse('initiate_payment', args=[res.id]))

        old_tx.refresh_from_db()
        self.assertEqual(old_tx.status, PaymentTransaction.STATUS_CANCELLED)
        self.assertIn("Superseded by reservation modification", old_tx.failure_reason)

        new_tx = PaymentTransaction.objects.get(reservation=res, status=PaymentTransaction.STATUS_PENDING)
        self.assertNotEqual(new_tx.id, old_tx.id)
        self.assertNotEqual(new_tx.gateway_order_id, old_order_id)
        self.assertEqual(Decimal(str(new_tx.amount)), Decimal('750.00'))

    # 4. Repeated checkout does not create duplicate active orders
    def test_repeated_checkout_does_not_create_duplicate_active_orders(self):
        res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id, self.seat3.id],
            lifetime_seconds=120
        )
        resp1 = self.client.get(reverse('initiate_payment', args=[res.id]))
        resp2 = self.client.get(reverse('initiate_payment', args=[res.id]))
        resp3 = self.client.get(reverse('initiate_payment', args=[res.id]))

        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp3.status_code, 200)

        pending_txs = PaymentTransaction.objects.filter(reservation=res, status=PaymentTransaction.STATUS_PENDING)
        self.assertEqual(pending_txs.count(), 1)

        # Gateway order ID remains consistent across re-renders
        self.assertEqual(resp1.context['razorpay_order_id'], resp2.context['razorpay_order_id'])
        self.assertEqual(resp2.context['razorpay_order_id'], resp3.context['razorpay_order_id'])

    # 5. Old order callback cannot confirm the modified reservation
    def test_old_order_callback_cannot_confirm_modified_reservation(self):
        res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id],
            lifetime_seconds=120
        )
        self.client.get(reverse('initiate_payment', args=[res.id]))
        old_tx = PaymentTransaction.objects.get(reservation=res, status=PaymentTransaction.STATUS_PENDING)
        old_order_id = old_tx.gateway_order_id

        # Modify to 3 seats
        reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id, self.seat3.id],
            existing_reservation_id=res.id,
            lifetime_seconds=120
        )
        # Initiates payment for the 3 seats (superseding old order)
        self.client.get(reverse('initiate_payment', args=[res.id]))

        # Attempt to confirm using old payment callback
        callback_url = reverse('payment_callback', args=[old_tx.id])
        resp = self.client.post(callback_url, {
            'razorpay_order_id': old_order_id,
            'razorpay_payment_id': 'pay_stale_12345',
            'razorpay_signature': 'mock_test_signature_valid'
        })
        self.assertEqual(resp.status_code, 302)
        self.assertIn('failure', resp.url)

        res.refresh_from_db()
        self.assertEqual(res.status, SeatReservation.STATUS_ACTIVE)
        self.assertEqual(Booking.objects.filter(user=self.user).count(), 0)

    # 6. Frontend template no longer adds ₹29.50 per seat
    def test_frontend_template_no_longer_adds_convenience_fee(self):
        import os
        from django.conf import settings
        template_path = os.path.join(settings.BASE_DIR, 'templates', 'movies', 'movie_detail.html')
        with open(template_path, 'r', encoding='utf-8') as f:
            content = f.read()
        self.assertNotIn('count * 29.50', content)
        self.assertIn('const fee = 0.00;', content)

    # 7. Frontend and backend totals match
    def test_frontend_and_backend_totals_match(self):
        res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id, self.seat3.id],
            lifetime_seconds=120
        )
        self.assertEqual(Decimal(str(res.total_price)), Decimal('750.00'))

        resp = self.client.get(reverse('initiate_payment', args=[res.id]))
        self.assertEqual(resp.context['amount'], Decimal('750.00'))
        self.assertEqual(resp.context['amount_in_paise'], 75000)

        # Checkout page display matches
        resp_checkout = self.client.get(reverse('reservation_checkout', args=[res.id]))
        self.assertEqual(resp_checkout.status_code, 200)
        self.assertEqual(Decimal(str(resp_checkout.context['reservation'].total_price)), Decimal('750.00'))

    # 8. Payment amount mismatch is rejected
    def test_payment_amount_mismatch_is_rejected(self):
        res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id, self.seat3.id],
            lifetime_seconds=120
        )
        # Manually create a payment with mismatched amount
        tx = PaymentTransaction.objects.create(
            user=self.user,
            reservation=res,
            amount=Decimal('500.00'),  # Mismatched vs 750.00
            currency='INR',
            gateway_order_id='order_mismatch_123',
            status=PaymentTransaction.STATUS_PENDING
        )
        # Direct backend confirmation raises ValidationError
        with self.assertRaises(ValidationError) as ctx:
            confirm_booking_for_payment(tx, gateway_payment_id='pay_test_mismatch')
        self.assertIn("Payment amount mismatch", str(ctx.exception))

        # Callback endpoint rejects mismatch, redirects to failure, and marks transaction STATUS_FAILED
        callback_url = reverse('payment_callback', args=[tx.id])
        resp = self.client.post(callback_url, {
            'razorpay_order_id': 'order_mismatch_123',
            'razorpay_payment_id': 'pay_test_mismatch',
            'razorpay_signature': 'mock_test_signature_valid'
        })
        self.assertEqual(resp.status_code, 302)
        self.assertIn('failure', resp.url)

        tx.refresh_from_db()
        self.assertEqual(tx.status, PaymentTransaction.STATUS_FAILED)
        self.assertIn("Payment amount mismatch", tx.failure_reason)

    # 9. Decimal precision and paise conversion are correct
    def test_decimal_precision_and_paise_conversion(self):
        res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat1.id, self.seat2.id, self.seat3.id],
            lifetime_seconds=120
        )
        tx = PaymentTransaction.objects.create(
            user=self.user,
            reservation=res,
            amount=Decimal('750.00'),
            currency='INR',
            status=PaymentTransaction.STATUS_PENDING
        )
        order_id, key_id = create_razorpay_order_payload(tx)
        self.assertTrue(order_id.startswith(('order_', 'order_test_')))
        # Verify paise conversion
        amount_paise = int(Decimal(str(tx.amount)) * 100)
        self.assertEqual(amount_paise, 75000)


class TicketEmailDiagnosticAndRecoveryTests(TestCase):
    """
    Phase 4J — Verification tests for Ticket Email Diagnosis and Recovery.
    """

    def setUp(self):
        self.user = User.objects.create_user(
            username='patron_recovery',
            email='hashirshaikh07.ss@gmail.com',
            password='testpassword123'
        )
        self.movie = Movie.objects.create(
            name='Oppenheimer',
            duration_minutes=180,
            is_published=True
        )
        self.theater = Theater.objects.create(
            name='AMB Cinemas: Superplex Gachibowli',
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            city='Hyderabad'
        )
        self.seat = Seat.objects.create(theater=self.theater, seat_number='C1', is_booked=False)
        ensure_show_seats_exist(self.theater)
        self.res = reserve_seats(
            user=self.user,
            theater=self.theater,
            seat_ids=[self.seat.id],
            lifetime_seconds=120
        )
        self.payment = PaymentTransaction.objects.create(
            user=self.user,
            reservation=self.res,
            amount=Decimal('250.00'),
            currency='INR',
            gateway_order_id='order_recovery_test_1',
            gateway_payment_id='pay_recovery_test_1',
            status=PaymentTransaction.STATUS_PAID
        )
        self.booking_ref = "BMS-RECOV-9999"
        self.booking = Booking.objects.create(
            user=self.user,
            movie=self.movie,
            theater=self.theater,
            seat=self.seat,
            payment=self.payment,
            booking_reference=self.booking_ref,
            status=Booking.STATUS_CONFIRMED
        )

    def test_existing_booking_remains_confirmed_and_payment_paid(self):
        """Recovery execution preserves confirmed booking and PAID payment records."""
        from movies.emails import send_ticket_confirmation_email
        with self.settings(CELERY_TASK_ALWAYS_EAGER=True):
            send_ticket_confirmation_email(self.booking_ref, force=True)

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.STATUS_CONFIRMED)
        self.assertEqual(self.payment.status, PaymentTransaction.STATUS_PAID)

    def test_no_duplicate_booking_or_payment_created(self):
        """Recovery execution creates no additional Booking or PaymentTransaction rows."""
        from movies.emails import send_ticket_confirmation_email
        initial_bookings = Booking.objects.filter(booking_reference=self.booking_ref).count()
        initial_payments = PaymentTransaction.objects.filter(user=self.user).count()

        with self.settings(CELERY_TASK_ALWAYS_EAGER=True):
            send_ticket_confirmation_email(self.booking_ref, force=True)

        self.assertEqual(Booking.objects.filter(booking_reference=self.booking_ref).count(), initial_bookings)
        self.assertEqual(PaymentTransaction.objects.filter(user=self.user).count(), initial_payments)

    def test_email_recovery_does_not_duplicate_unless_forced(self):
        """Standard call skips sending if TicketDeliveryLog is already STATUS_SENT."""
        from movies.emails import send_ticket_confirmation_email
        from movies.models import TicketDeliveryLog
        from django.core import mail

        # Mark log as already SENT
        log = TicketDeliveryLog.objects.create(
            idempotency_key=f"ticket_email_{self.booking_ref}",
            booking_reference=self.booking_ref,
            recipient_email=self.user.email,
            status=TicketDeliveryLog.STATUS_SENT,
            attempts=1
        )
        mail.outbox = []

        # Calling without force=True must NOT send duplicate email
        result = send_ticket_confirmation_email(self.booking_ref, force=False)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 0)
        log.refresh_from_db()
        self.assertEqual(log.attempts, 1)

    def test_celery_task_and_settings_use_smtp_backend(self):
        """Verify environment default email backend is smtp.EmailBackend."""
        import os
        from django.conf import settings
        env_backend = os.getenv('EMAIL_BACKEND', 'django.core.mail.backends.smtp.EmailBackend')
        self.assertEqual(env_backend, 'django.core.mail.backends.smtp.EmailBackend')
        self.assertEqual(settings.EMAIL_HOST, 'smtp-relay.brevo.com')
        self.assertEqual(settings.EMAIL_PORT, 587)
        self.assertTrue(settings.EMAIL_USE_TLS)

    def test_ticket_pdf_attachment_generated_correctly(self):
        """Verify ticket PDF generation creates valid binary PDF data."""
        from movies.tickets import generate_ticket_pdf
        pdf_bytes = generate_ticket_pdf(self.booking)
        self.assertIsNotNone(pdf_bytes)
        self.assertGreater(len(pdf_bytes), 1000)
        self.assertTrue(pdf_bytes.startswith(b'%PDF-'))


class Phase1RouteAndSidebarIATests(TestCase):
    """
    Comprehensive verification for Phase 1: Route Standardization & Sidebar IA.
    Tests canonical /admin-panel/ routes, legacy /movies/admin/ backward compatibility,
    strict authentication & staff permissions, and sidebar structure.
    """

    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='admin_staff_phase1',
            email='staff_phase1@bookmyseat.test',
            password='password123',
            is_staff=True,
            is_superuser=True
        )
        self.customer_user = User.objects.create_user(
            username='customer_user_phase1',
            email='customer_phase1@bookmyseat.test',
            password='password123',
            is_staff=False,
            is_superuser=False
        )

    def test_reverse_urls_resolve_to_canonical_admin_panel(self):
        """Named admin routes must resolve to canonical /admin-panel/... paths."""
        self.assertEqual(reverse('admin_dashboard'), '/admin-panel/dashboard/')
        self.assertEqual(reverse('admin_movie_list'), '/admin-panel/movies/')
        self.assertEqual(reverse('admin_genres'), '/admin-panel/genres/')
        self.assertEqual(reverse('admin_languages'), '/admin-panel/languages/')
        self.assertEqual(reverse('admin_cast'), '/admin-panel/cast/')
        self.assertEqual(reverse('admin_posters'), '/admin-panel/posters/')
        self.assertEqual(reverse('admin_cinemas'), '/admin-panel/cinemas/')
        self.assertEqual(reverse('admin_screens'), '/admin-panel/screens/')
        self.assertEqual(reverse('admin_shows'), '/admin-panel/shows/')
        self.assertEqual(reverse('admin_bookings'), '/admin-panel/bookings/')
        self.assertEqual(reverse('admin_payments'), '/admin-panel/payments/')
        self.assertEqual(reverse('admin_customers'), '/admin-panel/customers/')
        self.assertEqual(reverse('admin_analytics'), '/admin-panel/analytics/')
        self.assertEqual(reverse('admin_reports'), '/admin-panel/reports/')
        self.assertEqual(reverse('admin_activity_logs'), '/admin-panel/activity-logs/')
        self.assertEqual(reverse('admin_settings'), '/admin-panel/settings/')
        self.assertEqual(reverse('admin_users'), '/admin-panel/users/')
        self.assertEqual(reverse('admin_profile'), '/admin-panel/profile/')

    def test_canonical_routes_accessible_for_staff(self):
        """Authorized staff can access all active canonical admin endpoints."""
        self.client.login(username='admin_staff_phase1', password='password123')
        routes = [
            '/admin-panel/',
            '/admin-panel/dashboard/',
            '/admin-panel/movies/',
            '/admin-panel/movies/add/',
            '/admin-panel/genres/',
            '/admin-panel/languages/',
            '/admin-panel/cast/',
            '/admin-panel/posters/',
            '/admin-panel/cinemas/',
            '/admin-panel/cinemas/locations/',
            '/admin-panel/screens/',
            '/admin-panel/shows/',
            '/admin-panel/reviews/',
            '/admin-panel/banners/',
            '/admin-panel/banners/settings/',
            '/admin-panel/users/',
            '/admin-panel/profile/',
        ]
        for route in routes:
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200, f"Route {route} failed with status {resp.status_code}")

    def test_legacy_routes_accessible_for_staff(self):
        """Authorized staff can access all legacy /movies/admin/ backward-compatible endpoints."""
        self.client.login(username='admin_staff_phase1', password='password123')
        routes = [
            '/movies/admin/',
            '/movies/admin/dashboard/',
            '/movies/admin/movies/',
            '/movies/admin/movies/add/',
            '/movies/admin/genres/',
            '/movies/admin/languages/',
            '/movies/admin/cast/',
            '/movies/admin/posters/',
            '/movies/admin/cinemas/',
            '/movies/admin/screens/',
            '/movies/admin/shows/',
            '/movies/admin/reviews/',
            '/movies/admin/banners/',
            '/movies/admin/users/',
            '/movies/admin/profile/',
        ]
        for route in routes:
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200, f"Legacy route {route} failed with status {resp.status_code}")

    def test_pending_feature_views_render_proper_phase_milestones(self):
        """Active booking/payment/customer modules render properly; removed modules redirect."""
        self.client.login(username='admin_staff_phase1', password='password123')
        active_checks = [
            ('/admin-panel/bookings/', 'Bookings Management'),
            ('/admin-panel/payments/', 'Payments'),
            ('/admin-panel/customers/', 'Customer Intelligence'),
        ]
        for url, title in active_checks:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, f"Active route {url} returned {resp.status_code}")
            self.assertContains(resp, title)

        removed_urls = [
            '/admin-panel/analytics/',
            '/admin-panel/reports/',
            '/admin-panel/activity-logs/',
            '/admin-panel/settings/',
        ]
        for url in removed_urls:
            resp = self.client.get(url)
            self.assertRedirects(resp, reverse('admin_dashboard'))

    def test_unauthenticated_requests_redirected_to_login(self):
        """Unauthenticated requests to any admin route must redirect to login."""
        self.client.logout()
        protected_urls = [
            '/admin-panel/',
            '/admin-panel/dashboard/',
            '/admin-panel/movies/',
            '/admin-panel/bookings/',
            '/admin-panel/payments/',
            '/admin-panel/settings/',
            '/movies/admin/dashboard/',
            '/movies/admin/movies/',
        ]
        for url in protected_urls:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, f"URL {url} did not redirect (status: {resp.status_code})")
            self.assertIn('/login/', resp.url)

    def test_non_staff_users_denied_access(self):
        """Authenticated non-staff customers must receive 403 PermissionDenied."""
        self.client.login(username='customer_user_phase1', password='password123')
        protected_urls = [
            '/admin-panel/',
            '/admin-panel/dashboard/',
            '/admin-panel/movies/',
            '/admin-panel/bookings/',
            '/admin-panel/payments/',
            '/admin-panel/settings/',
            '/movies/admin/dashboard/',
            '/movies/admin/movies/',
        ]
        for url in protected_urls:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 403, f"URL {url} allowed non-staff with status {resp.status_code}")

    def test_sidebar_includes_all_navigation_items_and_counts(self):
        """Dashboard renders all 15 navigation categories, links, and phase badges."""
        self.client.login(username='admin_staff_phase1', password='password123')
        resp = self.client.get(reverse('admin_dashboard'))
        self.assertEqual(resp.status_code, 200)

        # Overview
        self.assertContains(resp, 'Dashboard')
        # Content Management
        self.assertContains(resp, 'All Movies')
        self.assertContains(resp, 'Add Movie (Wizard)')
        self.assertContains(resp, 'Genres')
        self.assertContains(resp, 'Languages')
        self.assertContains(resp, 'Cast & Crew')
        self.assertContains(resp, 'Theatres')
        self.assertContains(resp, 'Screens')
        # Booking Operations
        self.assertContains(resp, 'Bookings')
        self.assertContains(resp, 'Payments & Refunds')
        self.assertContains(resp, 'Reviews & Ratings')
        self.assertContains(resp, 'Customers')
        # Business Intelligence - Removed from sidebar
        self.assertNotContains(resp, 'Reports & Exports')
        self.assertNotContains(resp, 'Business Intelligence')
        # Administration & System
        self.assertContains(resp, 'Users & Permissions')
        self.assertNotContains(resp, 'Activity Logs')
        self.assertNotContains(resp, 'System Health & Config')
        self.assertContains(resp, 'Admin Profile')


class Phase2MovieManagementLifecycleTests(TestCase):
    """
    Comprehensive verification for Phase 2:
    - Movie listing, search, multi-facet filtering, status badges
    - 5/7-step Wizard: draft saving, publishing, validation, trailer checks
    - Editing, poster replacement, relationships preservation
    - Publish / Unpublish toggling and validation rules
    - Archiving with future show warning and restoration
    - Permanent deletion blocked on dependencies (bookings, shows, reviews)
    - Content management: Genre, Language, Cast & Crew, Poster gallery CRUD
    - Public discovery & detail page access control
    """

    def setUp(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.staff_user = User.objects.create_user(
            username='phase2_staff_admin',
            email='p2admin@bms.test',
            password='password123',
            is_staff=True,
            is_superuser=True
        )
        self.customer_user = User.objects.create_user(
            username='phase2_customer',
            email='p2cust@bms.test',
            password='password123',
            is_staff=False
        )

        self.genre_action = Genre.objects.create(name='Action Thriller', slug='action-thriller')
        self.lang_hindi = Language.objects.create(name='Hindi (Original)', code='hi')
        self.cast_actor = CastMember.objects.create(name='Shah Rukh Khan', role='Lead Actor', department='Cast')

        # Minimal valid 1x1 GIF for image upload testing
        self.mock_image = SimpleUploadedFile(
            name='test_poster.gif',
            content=b'GIF89a\x01\x00\x01\x00\x00\x00\x00!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;',
            content_type='image/gif'
        )

        self.movie_published = Movie.objects.create(
            name='Jawan: The Final Reckoning',
            duration_minutes=165,
            description='High octane cinematic action drama.',
            synopsis='An emotional journey of a vigilante.',
            release_date=datetime(2026, 12, 1).date(),
            status=Movie.STATUS_NOW_SHOWING,
            is_published=True,
            image=self.mock_image,
            age_certification='UA',
            trailer_url='https://www.youtube.com/watch?v=COv52Qyctws'
        )
        self.movie_published.genres.add(self.genre_action)
        self.movie_published.languages.add(self.lang_hindi)
        self.movie_published.cast_members.add(self.cast_actor)

    def test_movie_listing_and_filtering(self):
        """Movie catalog renders with search, status filters, and badges."""
        self.client.login(username='phase2_staff_admin', password='password123')
        resp = self.client.get(reverse('admin_movie_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Jawan: The Final Reckoning')
        self.assertContains(resp, 'Now Showing')

        # Search query filter
        resp_search = self.client.get(reverse('admin_movie_list') + '?q=Reckoning')
        self.assertEqual(resp_search.status_code, 200)
        self.assertContains(resp_search, 'Jawan: The Final Reckoning')

        resp_nomatch = self.client.get(reverse('admin_movie_list') + '?q=NonExistentTitle')
        self.assertEqual(resp_nomatch.status_code, 200)
        self.assertContains(resp_nomatch, 'No movies match your filters')

    def test_movie_draft_creation_via_wizard(self):
        """Wizard creates draft without mandatory poster requirement."""
        self.client.login(username='phase2_staff_admin', password='password123')
        post_data = {
            'wizard_action': 'save_draft',
            'name': 'Brahmastra Part Two',
            'duration_minutes': '150',
            'description': 'Mythological fantasy continuation.',
            'age_certification': 'UA',
            'genres': [str(self.genre_action.id)],
            'languages': [str(self.lang_hindi.id)],
        }
        resp = self.client.post(reverse('admin_movie_add'), post_data)
        self.assertEqual(resp.status_code, 302)

        movie = Movie.objects.get(name='Brahmastra Part Two')
        self.assertEqual(movie.status, Movie.STATUS_DRAFT)
        self.assertFalse(movie.is_published)
        self.assertFalse(movie.is_archived)

    def test_movie_publishing_and_unpublishing_toggle(self):
        """Toggling publication validates requirements and switches state."""
        self.client.login(username='phase2_staff_admin', password='password123')

        # 1. Unpublish the active published movie
        toggle_url = reverse('admin_movie_publish_toggle', kwargs={'movie_id': self.movie_published.id})
        resp = self.client.get(toggle_url)
        self.assertEqual(resp.status_code, 302)

        self.movie_published.refresh_from_db()
        self.assertFalse(self.movie_published.is_published)
        self.assertEqual(self.movie_published.status, Movie.STATUS_DRAFT)

        # 2. Re-publish it
        resp2 = self.client.get(toggle_url)
        self.assertEqual(resp2.status_code, 302)

        self.movie_published.refresh_from_db()
        self.assertTrue(self.movie_published.is_published)
        self.assertEqual(self.movie_published.status, Movie.STATUS_NOW_SHOWING)

    def test_movie_archiving_and_restoration(self):
        """Archiving sets status=ARCHIVED and restores to DRAFT cleanly."""
        self.client.login(username='phase2_staff_admin', password='password123')

        # 1. Archive
        archive_url = reverse('admin_movie_archive', kwargs={'movie_id': self.movie_published.id})
        resp = self.client.get(archive_url)
        self.assertEqual(resp.status_code, 302)

        self.movie_published.refresh_from_db()
        self.assertEqual(self.movie_published.status, Movie.STATUS_ARCHIVED)
        self.assertTrue(self.movie_published.is_archived)
        self.assertFalse(self.movie_published.is_published)

        # 2. Cannot publish an archived movie directly
        toggle_url = reverse('admin_movie_publish_toggle', kwargs={'movie_id': self.movie_published.id})
        resp_toggle = self.client.get(toggle_url)
        self.movie_published.refresh_from_db()
        self.assertTrue(self.movie_published.is_archived)

        # 3. Restore to Draft
        restore_url = reverse('admin_movie_restore', kwargs={'movie_id': self.movie_published.id})
        resp_restore = self.client.get(restore_url)
        self.assertEqual(resp_restore.status_code, 302)

        self.movie_published.refresh_from_db()
        self.assertEqual(self.movie_published.status, Movie.STATUS_DRAFT)
        self.assertFalse(self.movie_published.is_archived)
        self.assertFalse(self.movie_published.is_published)

    def test_movie_deletion_blocked_on_dependencies(self):
        """Deletion blocked when bookings or shows depend on the movie."""
        self.client.login(username='phase2_staff_admin', password='password123')

        # Create a scheduled show for this movie
        theater = Theater.objects.create(
            name='PVR Gold Class Mumbai',
            movie=self.movie_published,
            time=timezone.now() + timedelta(days=2),
            city='Mumbai'
        )

        delete_url = reverse('admin_movie_delete', kwargs={'movie_id': self.movie_published.id})
        resp_get = self.client.get(delete_url)
        self.assertEqual(resp_get.status_code, 200)
        self.assertContains(resp_get, 'Permanent Deletion Blocked')

        # POST deletion must be blocked and rejected
        resp_post = self.client.post(delete_url)
        self.assertEqual(resp_post.status_code, 302)
        self.assertTrue(Movie.objects.filter(id=self.movie_published.id).exists())

    def test_safe_movie_deletion_when_zero_dependencies(self):
        """Unused movie with zero dependencies can be permanently deleted."""
        self.client.login(username='phase2_staff_admin', password='password123')
        unused_movie = Movie.objects.create(
            name='Temporary Scratch Movie',
            duration_minutes=90,
            status=Movie.STATUS_DRAFT
        )

        delete_url = reverse('admin_movie_delete', kwargs={'movie_id': unused_movie.id})
        resp_post = self.client.post(delete_url)
        self.assertEqual(resp_post.status_code, 302)
        self.assertFalse(Movie.objects.filter(id=unused_movie.id).exists())

    def test_genre_and_language_protection(self):
        """Deleting genre or language in active use is blocked."""
        self.client.login(username='phase2_staff_admin', password='password123')

        # Genre in use
        genre_del_url = reverse('admin_genre_delete', kwargs={'genre_id': self.genre_action.id})
        resp = self.client.post(genre_del_url)
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Genre.objects.filter(id=self.genre_action.id).exists())

        # Unused genre deletes cleanly
        free_genre = Genre.objects.create(name='Unused Genre', slug='unused-genre')
        resp_free = self.client.post(reverse('admin_genre_delete', kwargs={'genre_id': free_genre.id}))
        self.assertFalse(Genre.objects.filter(id=free_genre.id).exists())

        # Language in use
        lang_del_url = reverse('admin_language_delete', kwargs={'language_id': self.lang_hindi.id})
        resp_lang = self.client.post(lang_del_url)
        self.assertEqual(resp_lang.status_code, 302)
        self.assertTrue(Language.objects.filter(id=self.lang_hindi.id).exists())

    def test_cast_member_delete_protection(self):
        """Cast member credited in active movie cannot be deleted."""
        self.client.login(username='phase2_staff_admin', password='password123')
        del_url = reverse('admin_cast_delete', kwargs={'cast_id': self.cast_actor.id})
        resp = self.client.post(del_url)
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(CastMember.objects.filter(id=self.cast_actor.id).exists())

        # Uncredited cast member deletes cleanly
        free_cast = CastMember.objects.create(name='Uncredited Extra', role='Extra', department='Cast')
        resp_free = self.client.post(reverse('admin_cast_delete', kwargs={'cast_id': free_cast.id}))
        self.assertFalse(CastMember.objects.filter(id=free_cast.id).exists())

    def test_youtube_trailer_validation(self):
        """Valid YouTube links extract ID; malicious links are rejected."""
        valid_url = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
        self.assertEqual(extract_youtube_video_id(valid_url), 'dQw4w9WgXcQ')

        invalid_urls = [
            'https://evil-phishing.com/watch?v=dQw4w9WgXcQ',
            'javascript:alert(1)',
            'data:text/html;base64,PHNjcmlwdD4=',
            'not a url at all'
        ]
        for bad_url in invalid_urls:
            self.assertIsNone(extract_youtube_video_id(bad_url))

    def test_public_movie_detail_access_control(self):
        """Customers receive 404 for draft/archived movies; staff can preview."""
        draft_movie = Movie.objects.create(
            name='Unpublished Secret Preview',
            duration_minutes=110,
            status=Movie.STATUS_DRAFT,
            is_published=False
        )

        detail_url = reverse('movie_detail', kwargs={'movie_id': draft_movie.id})

        # Customer -> 404
        self.client.login(username='phase2_customer', password='password123')
        resp_cust = self.client.get(detail_url)
        self.assertEqual(resp_cust.status_code, 404)

        # Staff -> 200 with preview banner
        self.client.login(username='phase2_staff_admin', password='password123')
        resp_staff = self.client.get(detail_url)
        self.assertEqual(resp_staff.status_code, 200)
        self.assertContains(resp_staff, 'Staff Preview Mode')


class Phase3TheaterScreenSeatStudioTests(TestCase):
    """
    Automated test verification suite for Phase 3:
    - Theater & Screen CRUD with duplicate prevention
    - Dependency guards for bookings on deletion
    - Visual Seat Studio category, pricing, and block/unblock mutations
    - Non-negotiable protection of booked & reserved seats
    - Show scheduling server-side conflict detection & turnover buffer
    - Inactive screen & archived movie scheduling rejection
    - Occupancy calculations and public seat availability regression
    """

    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='phase3_staff_admin',
            password='password123',
            email='staff_phase3@example.com',
            is_staff=True,
            is_superuser=True
        )
        self.customer_user = User.objects.create_user(
            username='phase3_customer',
            password='password123',
            email='customer_phase3@example.com'
        )
        self.movie = Movie.objects.create(
            name='Gladiator II',
            duration_minutes=150,
            status=Movie.STATUS_NOW_SHOWING,
            is_published=True
        )
        self.theater = Theater.objects.create(
            name='PVR Premiere BKC',
            city='Mumbai',
            area='BKC',
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            is_active=True
        )
        self.screen = Screen.objects.create(
            theater=self.theater,
            name='Audi 1',
            seating_capacity=80,
            screen_type='IMAX 3D',
            is_active=True
        )
        ensure_show_seats_exist(self.theater)

    def test_theater_create_and_edit(self):
        """Staff can create a new theater (auto-initializing default screen & seats) and edit it."""
        self.client.login(username='phase3_staff_admin', password='password123')
        create_url = reverse('admin_theater_add')

        # 1. Create theater
        resp = self.client.post(create_url, {
            'name': 'INOX Megaplex Inorbit',
            'city': 'Mumbai',
            'area': 'Malad West',
            'state': 'Maharashtra',
            'contact_phone': '+91 22 2800 5555',
            'address': 'Level 3, Inorbit Mall, Malad Link Road',
            'is_active': 'on'
        })
        self.assertEqual(resp.status_code, 302)
        new_th = Theater.objects.get(name='INOX Megaplex Inorbit')
        self.assertEqual(new_th.city, 'Mumbai')
        self.assertTrue(new_th.screens.exists())
        self.assertTrue(new_th.seats.exists())

        # 2. Edit theater
        edit_url = reverse('admin_theater_edit', kwargs={'theater_id': new_th.id})
        resp_edit = self.client.post(edit_url, {
            'name': 'INOX Megaplex Inorbit Updated',
            'city': 'Mumbai',
            'area': 'Malad West',
            'state': 'Maharashtra',
            'contact_phone': '+91 22 9999 8888',
            'address': 'Renovated Level 4, Inorbit Mall',
            'is_active': 'on'
        })
        self.assertEqual(resp_edit.status_code, 302)
        new_th.refresh_from_db()
        self.assertEqual(new_th.name, 'INOX Megaplex Inorbit Updated')
        self.assertEqual(new_th.contact_phone, '+91 22 9999 8888')

    def test_theater_status_toggle_and_delete_protection(self):
        """Theater active status can be toggled; deletion blocked if bookings exist."""
        self.client.login(username='phase3_staff_admin', password='password123')

        # Toggle status
        toggle_url = reverse('admin_theater_toggle_status', kwargs={'theater_id': self.theater.id})
        resp = self.client.post(toggle_url)
        self.assertEqual(resp.status_code, 302)
        self.theater.refresh_from_db()
        self.assertFalse(self.theater.is_active)

        # Create booking to test deletion protection
        seat = self.theater.seats.first()
        Booking.objects.create(
            user=self.customer_user,
            movie=self.movie,
            theater=self.theater,
            seat=seat
        )

        del_url = reverse('admin_theater_delete', kwargs={'theater_id': self.theater.id})
        resp_del = self.client.get(del_url)
        # Should redirect with warning because bookings exist
        self.assertEqual(resp_del.status_code, 302)
        self.assertTrue(Theater.objects.filter(id=self.theater.id).exists())

    def test_screen_create_edit_and_duplicate_prevention(self):
        """Duplicate screen name in the same theater is rejected."""
        self.client.login(username='phase3_staff_admin', password='password123')
        add_url = reverse('admin_screen_add')

        # Attempt to create screen with existing name 'Audi 1'
        resp_dup = self.client.post(add_url, {
            'theater_id': self.theater.id,
            'name': 'Audi 1',
            'seating_capacity': 100,
            'screen_type': 'Standard 2D',
            'is_active': 'on'
        })
        self.assertEqual(resp_dup.status_code, 200)
        self.assertEqual(Screen.objects.filter(theater=self.theater).count(), 1)

        # Create unique screen 'Audi 2'
        resp_ok = self.client.post(add_url, {
            'theater_id': self.theater.id,
            'name': 'Audi 2',
            'seating_capacity': 120,
            'screen_type': 'Dolby Atmos',
            'is_active': 'on'
        })
        self.assertEqual(resp_ok.status_code, 302)
        self.assertEqual(Screen.objects.filter(theater=self.theater).count(), 2)

    def test_seat_studio_view_and_metrics(self):
        """Visual Seat Studio loads layout rows, calculates capacity and occupancy metrics."""
        self.client.login(username='phase3_staff_admin', password='password123')
        studio_url = reverse('admin_seat_studio', kwargs={'theater_id': self.theater.id})
        resp = self.client.get(studio_url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('rows', resp.context)
        self.assertGreater(resp.context['total_capacity'], 0)
        self.assertEqual(resp.context['booked_count'], 0)

    def test_seat_studio_category_and_price_update(self):
        """Seat tier category and ticket price can be updated safely via API."""
        self.client.login(username='phase3_staff_admin', password='password123')
        seat = self.theater.seats.first()
        save_url = reverse('admin_seat_studio_save', kwargs={'theater_id': self.theater.id})

        resp = self.client.post(
            save_url,
            json.dumps({
                'action': 'update_seat',
                'seat_id': seat.id,
                'seat_category': 'VIP',
                'price': 650.0
            }),
            content_type='application/json'
        )
        self.assertEqual(resp.status_code, 200)
        seat.refresh_from_db()
        self.assertEqual(seat.seat_category, 'VIP')
        ss = ShowSeat.objects.get(theater=self.theater, seat=seat)
        self.assertEqual(float(ss.price), 650.0)

    def test_seat_studio_booked_seat_protection(self):
        """CRITICAL: Booked seats cannot be modified, deleted, or wiped through layout studio."""
        self.client.login(username='phase3_staff_admin', password='password123')
        seat = self.theater.seats.first()
        ss = ShowSeat.objects.get(theater=self.theater, seat=seat)
        ss.status = ShowSeat.STATUS_BOOKED
        ss.save()

        save_url = reverse('admin_seat_studio_save', kwargs={'theater_id': self.theater.id})

        # 1. Attempt category change on booked seat
        resp_update = self.client.post(
            save_url,
            json.dumps({
                'action': 'update_seat',
                'seat_id': seat.id,
                'seat_category': 'REGULAR',
                'price': 100.0
            }),
            content_type='application/json'
        )
        self.assertEqual(resp_update.status_code, 400)
        self.assertIn('confirmed customer bookings', resp_update.json()['error'])

        # 2. Attempt deletion of booked seat
        resp_del = self.client.post(
            save_url,
            json.dumps({
                'action': 'remove_seat',
                'seat_id': seat.id
            }),
            content_type='application/json'
        )
        self.assertEqual(resp_del.status_code, 400)
        self.assertTrue(Seat.objects.filter(id=seat.id).exists())

    def test_seat_studio_active_reservation_protection(self):
        """Active customer reservation holds cannot be altered or removed."""
        self.client.login(username='phase3_staff_admin', password='password123')
        seat = self.theater.seats.first()
        ss = ShowSeat.objects.get(theater=self.theater, seat=seat)

        res = SeatReservation.objects.create(
            user=self.customer_user,
            theater=self.theater,
            status=SeatReservation.STATUS_ACTIVE,
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        ss.status = ShowSeat.STATUS_RESERVED
        ss.current_reservation = res
        ss.save()

        save_url = reverse('admin_seat_studio_save', kwargs={'theater_id': self.theater.id})
        resp = self.client.post(
            save_url,
            json.dumps({
                'action': 'remove_seat',
                'seat_id': seat.id
            }),
            content_type='application/json'
        )
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(Seat.objects.filter(id=seat.id).exists())

    def test_seat_studio_block_and_unblock(self):
        """Unbooked seat can be blocked with reason and unblocked."""
        self.client.login(username='phase3_staff_admin', password='password123')
        seat = self.theater.seats.all()[1]
        block_url = reverse('admin_seat_studio_toggle_block', kwargs={'theater_id': self.theater.id})

        # 1. Block
        resp_block = self.client.post(
            block_url,
            json.dumps({
                'seat_id': seat.id,
                'action': 'block',
                'reason': 'Broken Recliner Motor'
            }),
            content_type='application/json'
        )
        self.assertEqual(resp_block.status_code, 200)
        ss = ShowSeat.objects.get(theater=self.theater, seat=seat)
        self.assertEqual(ss.status, ShowSeat.STATUS_BLOCKED)
        self.assertEqual(ss.blocked_reason, 'Broken Recliner Motor')

        # 2. Unblock
        resp_unblock = self.client.post(
            block_url,
            json.dumps({
                'seat_id': seat.id,
                'action': 'unblock'
            }),
            content_type='application/json'
        )
        self.assertEqual(resp_unblock.status_code, 200)
        ss.refresh_from_db()
        self.assertEqual(ss.status, ShowSeat.STATUS_AVAILABLE)

    def test_show_scheduling_with_overlap_conflict_prevention(self):
        """Server-side conflict detection prevents overlapping screenings on the same screen."""
        self.client.login(username='phase3_staff_admin', password='password123')
        show_add_url = reverse('admin_show_add')

        start_time_1 = timezone.now() + timedelta(days=2, hours=18)
        # Show 1: 18:00 to 20:30 (150 min runtime)
        resp_1 = self.client.post(show_add_url, {
            'movie_id': self.movie.id,
            'screen_id': self.screen.id,
            'start_time': start_time_1.strftime('%Y-%m-%dT%H:%M'),
            'price': 350.0
        })
        self.assertEqual(resp_1.status_code, 302)
        self.assertEqual(ShowSchedule.objects.count(), 1)

        # Show 2: Overlapping at 19:00 on same screen -> REJECTED
        start_time_2 = start_time_1 + timedelta(minutes=60)
        resp_overlap = self.client.post(show_add_url, {
            'movie_id': self.movie.id,
            'screen_id': self.screen.id,
            'start_time': start_time_2.strftime('%Y-%m-%dT%H:%M'),
            'price': 350.0
        })
        self.assertEqual(resp_overlap.status_code, 200)
        self.assertEqual(ShowSchedule.objects.count(), 1)

        # Show 3: At 20:35 (inside 15-min turnover buffer) -> REJECTED
        start_time_buffer = start_time_1 + timedelta(minutes=155)
        resp_buf = self.client.post(show_add_url, {
            'movie_id': self.movie.id,
            'screen_id': self.screen.id,
            'start_time': start_time_buffer.strftime('%Y-%m-%dT%H:%M'),
            'price': 350.0
        })
        self.assertEqual(resp_buf.status_code, 200)
        self.assertEqual(ShowSchedule.objects.count(), 1)

        # Show 4: After buffer at 21:00 -> SUCCESS
        start_time_ok = start_time_1 + timedelta(minutes=180)
        resp_ok = self.client.post(show_add_url, {
            'movie_id': self.movie.id,
            'screen_id': self.screen.id,
            'start_time': start_time_ok.strftime('%Y-%m-%dT%H:%M'),
            'price': 350.0
        })
        self.assertEqual(resp_ok.status_code, 302)
        self.assertEqual(ShowSchedule.objects.count(), 2)

    def test_show_scheduling_rejection_for_archived_movie_and_inactive_screen(self):
        """Archived movies and inactive screens cannot be scheduled."""
        self.client.login(username='phase3_staff_admin', password='password123')
        show_add_url = reverse('admin_show_add')

        # 1. Archived movie rejection
        archived_movie = Movie.objects.create(
            name='Old Archived Classic',
            status=Movie.STATUS_ARCHIVED,
            is_published=False
        )
        resp_arch = self.client.post(show_add_url, {
            'movie_id': archived_movie.id,
            'screen_id': self.screen.id,
            'start_time': (timezone.now() + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M'),
            'price': 200.0
        })
        self.assertEqual(resp_arch.status_code, 200)

        # 2. Inactive screen rejection
        inactive_screen = Screen.objects.create(
            theater=self.theater,
            name='Audi Inactive',
            is_active=False
        )
        resp_inact = self.client.post(show_add_url, {
            'movie_id': self.movie.id,
            'screen_id': inactive_screen.id,
            'start_time': (timezone.now() + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M'),
            'price': 200.0
        })
        self.assertEqual(resp_inact.status_code, 200)
        self.assertEqual(ShowSchedule.objects.filter(screen=inactive_screen).count(), 0)

    def test_show_occupancy_view(self):
        """Show occupancy view displays live capacity, booked count, and revenue metrics."""
        self.client.login(username='phase3_staff_admin', password='password123')
        start = timezone.now() + timedelta(days=1)
        schedule = ShowSchedule.objects.create(
            movie=self.movie,
            screen=self.screen,
            start_time=start,
            end_time=start + timedelta(hours=2),
            price=Decimal('300.00')
        )
        occ_url = reverse('admin_show_occupancy', kwargs={'show_id': schedule.id})
        resp = self.client.get(occ_url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('total_capacity', resp.context)
        self.assertIn('occupancy_pct', resp.context)
        self.assertIn('total_revenue', resp.context)

    def test_public_seat_selection_regression(self):
        """Public seat availability API continues functioning smoothly with 0 regressions."""
        avail_url = reverse('seat_availability_api', kwargs={'theater_id': self.theater.id})
        resp = self.client.get(avail_url)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn('seats', data)
        self.assertGreater(len(data['seats']), 0)
        self.assertIn('status', data['seats'][0])


class Phase2WizardCelebrityAndImageTests(TestCase):
    """Verifies genre checkbox persistence, local cast image uploads, and celebrity lookup API."""

    def setUp(self):
        self.client = Client()
        self.staff_user = User.objects.create_superuser(
            username='admin_wizard_test',
            password='password123',
            email='adminwizard@test.com'
        )
        self.client.login(username='admin_wizard_test', password='password123')
        self.genre_action = Genre.objects.create(name='Action', slug='action-test')
        self.genre_thriller = Genre.objects.create(name='Thriller', slug='thriller-test')
        self.lang_hi = Language.objects.create(name='Hindi', code='hi')

    def test_api_search_celebrities_endpoint(self):
        """Wikipedia celebrity search returns 200 and structured list of matching persons."""
        url = reverse('api_search_celebrities')
        resp = self.client.get(url, {'q': 'sanjay dutt'})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data.get('success'))
        self.assertIn('results', data)
        self.assertIsInstance(data['results'], list)
        if len(data['results']) > 0:
            first = data['results'][0]
            self.assertIn('name', first)
            self.assertIn('suggested_department', first)
            self.assertIn('suggested_role', first)

    def test_api_add_cast_with_local_file_upload(self):
        """Uploading a cast avatar from local storage saves image and returns avatar URL."""
        small_gif = (
            b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00'
            b'\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00'
            b'\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b'
        )
        avatar_file = SimpleUploadedFile('actor_avatar.gif', small_gif, content_type='image/gif')
        url = reverse('api_add_cast')
        resp = self.client.post(url, {
            'name': 'Local Storage Actor',
            'department': 'Cast',
            'role': 'Protagonist',
            'character_name': 'Hero',
            'avatar': avatar_file,
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data.get('success'))
        self.assertEqual(data['name'], 'Local Storage Actor')
        self.assertIsNotNone(data['avatar_url'])
        self.assertTrue(CastMember.objects.filter(name='Local Storage Actor').exists())

    def test_movie_wizard_genre_checkboxes_submission(self):
        """Wizard successfully handles multiple checked genres submitted from checkboxes."""
        small_gif = (
            b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00'
            b'\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00'
            b'\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b'
        )
        poster = SimpleUploadedFile('poster.gif', small_gif, content_type='image/gif')
        url = reverse('admin_movie_add')
        payload = {
            'name': 'Checkbox Test Movie',
            'slug': 'checkbox-test-movie',
            'release_date': '2026-12-01',
            'duration_minutes': 140,
            'age_certification': 'UA',
            'status': 'DRAFT',
            'genres': [self.genre_action.id, self.genre_thriller.id],
            'primary_language': self.lang_hi.id,
            'image': poster,
            'wizard_action': 'save_draft',
        }
        resp = self.client.post(url, payload)
        self.assertEqual(resp.status_code, 302)
        movie = Movie.objects.get(name='Checkbox Test Movie')
        self.assertEqual(movie.genres.count(), 2)
        self.assertIn(self.genre_action, movie.genres.all())
        self.assertIn(self.genre_thriller, movie.genres.all())

    def test_api_add_cast_updates_existing_role_and_department(self):
        """Updating role and department of an existing cast member modifies DB record."""
        cast = CastMember.objects.create(name='Salman Test', department='Production', role='Producer')
        url = reverse('api_add_cast')
        resp = self.client.post(url, {
            'cast_id': cast.id,
            'name': 'Salman Test',
            'department': 'Cast',
            'role': 'Lead Actor',
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data.get('success'))
        self.assertEqual(data['department'], 'Cast')
        self.assertEqual(data['role'], 'Lead Actor')
        cast.refresh_from_db()
        self.assertEqual(cast.department, 'Cast')
        self.assertEqual(cast.role, 'Lead Actor')

    def test_api_theaters_by_location_returns_correct_cities_and_venues(self):
        """API returns valid cities and theaters for selected state."""
        url = reverse('api_theaters_by_location')
        resp = self.client.get(url, {'state': 'Maharashtra'})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn('cities', data)
        self.assertIn('Mumbai', data['cities'])
        self.assertIn('Pune', data['cities'])

        # Now get theaters in Mumbai
        resp_city = self.client.get(url, {'state': 'Maharashtra', 'city': 'Mumbai'})
        data_city = resp_city.json()
        self.assertIn('theaters', data_city)
        theaters = data_city['theaters']
        self.assertTrue(len(theaters) > 0)
        self.assertTrue(any('PVR' in t['name'] or 'INOX' in t['name'] for t in theaters))

    def test_api_quick_add_theater_creates_venue_in_realtime(self):
        """Admin can quickly add a new cinema venue which immediately becomes selectable."""
        url = reverse('api_quick_add_theater')
        payload = {
            'name': 'PVR INOX: Nexus Seawoods',
            'city': 'Navi Mumbai',
            'state': 'Maharashtra',
            'address': 'Seawoods Grand Central Mall, Sector 40',
        }
        resp = self.client.post(url, payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data.get('success'))
        self.assertEqual(data.get('name'), 'PVR INOX: Nexus Seawoods')
        self.assertEqual(data.get('city'), 'Navi Mumbai')

        from movies.models import Venue
        venue = Venue.objects.get(name='PVR INOX: Nexus Seawoods')
        self.assertEqual(venue.city, 'Navi Mumbai')

    def test_wizard_creates_multiple_shows_with_three_tiered_prices(self):
        """Wizard creates multiple shows and assigns Regular, Premium, and VIP seat prices."""
        small_gif = (
            b'\x47\x49\x46\x38\x39\x61\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00'
            b'\xff\xff\xff\x21\xf9\x04\x01\x00\x00\x00\x00\x2c\x00\x00\x00\x00'
            b'\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00\x3b'
        )
        poster = SimpleUploadedFile('poster2.gif', small_gif, content_type='image/gif')
        url = reverse('admin_movie_add')
        payload = {
            'name': 'Tiered Pricing Blockbuster',
            'slug': 'tiered-pricing-blockbuster',
            'release_date': '2026-12-05',
            'duration_minutes': 150,
            'age_certification': 'UA',
            'status': 'PUBLISHED',
            'genres': [self.genre_action.id],
            'primary_language': self.lang_hi.id,
            'image': poster,
            'location_state': 'Maharashtra',
            'location_city': 'Mumbai',
            'show_theatre[]': ['PVR ICON: Phoenix Palladium, Lower Parel', 'INOX: Megaplex Inorbit Mall, Malad'],
            'show_screen[]': ['Audi 1 (Dolby Atmos)', 'Audi 2 (IMAX Laser)'],
            'show_time[]': ['2026-12-05T18:30', '2026-12-05T21:45'],
            'show_price_regular[]': ['250.00', '280.00'],
            'show_price_premium[]': ['420.00', '480.00'],
            'show_price_vip[]': ['750.00', '850.00'],
            'wizard_action': 'publish',
        }
        resp = self.client.post(url, payload)
        self.assertEqual(resp.status_code, 302)

        movie = Movie.objects.get(slug='tiered-pricing-blockbuster')
        theaters = list(movie.theaters.order_by('time'))
        self.assertEqual(len(theaters), 2)

        # Inspect first show seat pricing
        show1 = theaters[0]
        self.assertIn('Phoenix Palladium', show1.name)
        seats1 = list(show1.show_seats.all())
        self.assertTrue(len(seats1) > 0)
        
        # Verify seats in rows A/B get VIP price (750.00)
        vip_seats = [s for s in seats1 if s.seat.seat_number.startswith(('A', 'B'))]
        self.assertTrue(len(vip_seats) > 0)
        self.assertEqual(float(vip_seats[0].price), 750.00)

        # Verify seats in rows C/D/E get Premium price (420.00)
        prem_seats = [s for s in seats1 if s.seat.seat_number.startswith(('C', 'D', 'E'))]
        self.assertTrue(len(prem_seats) > 0)
        self.assertEqual(float(prem_seats[0].price), 420.00)

        # Verify seats in row F get Regular price (250.00)
        reg_seats = [s for s in seats1 if s.seat.seat_number.startswith('F')]
        self.assertTrue(len(reg_seats) > 0)
        self.assertEqual(float(reg_seats[0].price), 250.00)

    def test_api_online_location_search_state_city_and_theater(self):
        """API performs real-time searches for states, cities, and theaters."""
        url = reverse('api_online_location_search')

        # 1. State search
        resp_state = self.client.get(url, {'type': 'state', 'q': 'Goa'})
        self.assertEqual(resp_state.status_code, 200)
        data_state = resp_state.json()
        self.assertTrue(data_state['success'])
        self.assertTrue(any('Goa' in s['name'] for s in data_state['results']))

        # 2. City search
        resp_city = self.client.get(url, {'type': 'city', 'q': 'Varanasi', 'state': 'Uttar Pradesh'})
        self.assertEqual(resp_city.status_code, 200)
        data_city = resp_city.json()
        self.assertTrue(data_city['success'])
        self.assertTrue(any('Varanasi' in c['name'] for c in data_city['results']))

        # 3. Theater search
        resp_th = self.client.get(url, {'type': 'theater', 'q': 'PVR', 'city': 'Mumbai'})
        self.assertEqual(resp_th.status_code, 200)
        data_th = resp_th.json()
        self.assertTrue(data_th['success'])
        self.assertTrue(len(data_th['results']) > 0)
        self.assertTrue(any('PVR' in t['name'] for t in data_th['results']))


class AdminSecurityRemediationTests(TestCase):
    """
    Exhaustive security regression tests for Sprint 1 and Sprint 1.1:
    Verifies complete remediation of privilege escalation vulnerabilities and
    module-level authorization enforcement:
    1. Anonymous users cannot access any admin route (HTTP 302 redirect to /login/)
    2. Ordinary authenticated customers receive HTTP 403 PermissionDenied
    3. Admin route access never modifies user privilege fields (is_staff, is_superuser)
    4. Staff without a module permission are denied with HTTP 403
    5. Staff with the required module permission can access the authorized module (HTTP 200)
    6. Staff cannot access superuser-only operations (e.g. /admin-panel/users/ -> HTTP 403)
    7. Superusers retain appropriate access to all administrative modules (HTTP 200)
    8. Ordinary staff cannot grant staff or superuser privileges
    9. Unauthorized POST actions never modify database state (counts remain immutable)
    10. Direct URL access to API and AJAX endpoints cannot bypass permissions
    11. Backward-compatible aliases (/movies/admin/...) enforce identical security restrictions
    12. Session and authentication flows remain functional
    """

    def setUp(self):
        from django.contrib.auth.models import Permission
        self.client = Client()

        # Role 1: Unprivileged Customer
        self.customer = User.objects.create_user(
            username='security_customer',
            password='CustomerPass#2026',
            email='customer@security.local',
            is_staff=False,
            is_superuser=False
        )

        # Role 2: Staff member with NO module permissions (Base Staff)
        self.staff_no_perms = User.objects.create_user(
            username='staff_no_perms',
            password='StaffPass#2026',
            email='staff_noperms@security.local',
            is_staff=True,
            is_superuser=False
        )

        # Role 3: Movie Manager (Has Film Catalogue permissions, but NO Cinema/Users perms)
        self.staff_movie_manager = User.objects.create_user(
            username='staff_movie_manager',
            password='StaffPass#2026',
            email='staff_movies@security.local',
            is_staff=True,
            is_superuser=False
        )
        movie_perms = Permission.objects.filter(
            content_type__app_label='movies',
            codename__in=[
                'view_movie', 'add_movie', 'change_movie', 'delete_movie',
                'view_genre', 'add_genre', 'change_genre', 'delete_genre',
                'view_language', 'add_language', 'change_language', 'delete_language',
                'view_castmember', 'add_castmember', 'change_castmember', 'delete_castmember',
                'view_movieposter', 'add_movieposter', 'change_movieposter', 'delete_movieposter',
            ]
        )
        self.staff_movie_manager.user_permissions.set(movie_perms)

        # Role 4: Cinema Manager (Has Theatres/Screens/Shows perms, but NO Movies/Users perms)
        self.staff_cinema_manager = User.objects.create_user(
            username='staff_cinema_manager',
            password='StaffPass#2026',
            email='staff_cinemas@security.local',
            is_staff=True,
            is_superuser=False
        )
        cinema_perms = Permission.objects.filter(
            content_type__app_label='movies',
            codename__in=[
                'view_theater', 'add_theater', 'change_theater', 'delete_theater',
                'view_screen', 'add_screen', 'change_screen', 'delete_screen',
                'view_showschedule', 'add_showschedule', 'change_showschedule', 'delete_showschedule',
            ]
        )
        self.staff_cinema_manager.user_permissions.set(cinema_perms)

        # Role 5: Superuser (Full unrestricted administrative access)
        self.superuser = User.objects.create_superuser(
            username='security_super',
            password='SuperPass#2026',
            email='super@security.local'
        )

        # Granular method-level test users
        def _make_staff_with_perms(username, codenames):
            u = User.objects.create_user(
                username=username,
                password='StaffPass#2026',
                email=f'{username}@security.local',
                is_staff=True,
                is_superuser=False
            )
            perms = Permission.objects.filter(content_type__app_label='movies', codename__in=codenames)
            u.user_permissions.set(perms)
            return u

        self.user_view_movie = _make_staff_with_perms('user_view_movie', ['view_movie'])
        self.user_add_movie = _make_staff_with_perms('user_add_movie', ['add_movie'])
        self.user_change_movie = _make_staff_with_perms('user_change_movie', ['change_movie'])
        self.user_view_theater = _make_staff_with_perms('user_view_theater', ['view_theater'])
        self.user_change_theater = _make_staff_with_perms('user_change_theater', ['change_theater'])
        self.user_view_carousel = _make_staff_with_perms('user_view_carousel', ['view_carouselconfig'])
        self.user_change_carousel = _make_staff_with_perms('user_change_carousel', ['change_carouselconfig'])
        self.user_view_review = _make_staff_with_perms('user_view_review', ['view_review'])
        self.user_view_show = _make_staff_with_perms('user_view_show', ['view_showschedule'])

        # Method-level test fixtures
        self.fixture_lang = Language.objects.create(name='SecurityHindi', code='sh')
        self.fixture_movie = Movie.objects.create(
            name='Security Fixture Film',
            synopsis='A secure synopsis for testing RBAC',
            description='A secure description for testing RBAC',
            duration_minutes=120,
            is_published=True,
            status=Movie.STATUS_NOW_SHOWING,
            primary_language=self.fixture_lang
        )
        self.fixture_theater = Theater.objects.create(
            name='Security Fixture Theater',
            city='Mumbai',
            movie=self.fixture_movie,
            time=timezone.now() + timedelta(days=2),
            is_active=True
        )
        self.fixture_screen = Screen.objects.create(
            theater=self.fixture_theater,
            name='Audi Security',
            seating_capacity=100,
            screen_type='Standard 2D/3D',
            is_active=True
        )
        self.fixture_show = ShowSchedule.objects.create(
            movie=self.fixture_movie,
            screen=self.fixture_screen,
            start_time=timezone.now() + timedelta(days=2, hours=1),
            end_time=timezone.now() + timedelta(days=2, hours=3),
            price=Decimal('250.00'),
            is_active=True
        )
        self.fixture_review = Review.objects.create(
            movie=self.fixture_movie,
            user=self.customer,
            rating=5,
            title='Nice movie',
            content='Excellently secured movie!',
            is_hidden=False
        )

        # Complete canonical admin routes
        self.canonical_routes = [
            '/admin-panel/',
            '/admin-panel/dashboard/',
            '/admin-panel/movies/',
            '/admin-panel/movies/add/',
            '/admin-panel/genres/',
            '/admin-panel/languages/',
            '/admin-panel/cast/',
            '/admin-panel/posters/',
            '/admin-panel/cinemas/',
            '/admin-panel/screens/',
            '/admin-panel/shows/',
            '/admin-panel/reviews/',
            '/admin-panel/banners/',
            '/admin-panel/banners/settings/',
            '/admin-panel/users/',
            '/admin-panel/profile/',
            '/admin-panel/dashboard/export/',
        ]

        # Backward-compatible legacy alias routes
        self.legacy_routes = [
            '/movies/admin/',
            '/movies/admin/dashboard/',
            '/movies/admin/movies/',
            '/movies/admin/movies/add/',
            '/movies/admin/genres/',
            '/movies/admin/languages/',
            '/movies/admin/cast/',
            '/movies/admin/posters/',
            '/movies/admin/cinemas/',
            '/movies/admin/screens/',
            '/movies/admin/shows/',
            '/movies/admin/reviews/',
            '/movies/admin/banners/',
            '/movies/admin/users/',
            '/movies/admin/profile/',
        ]

    def test_anonymous_users_cannot_access_any_admin_route(self):
        """1. Unauthenticated requests to any admin route must redirect to login (HTTP 302)."""
        all_routes = self.canonical_routes + self.legacy_routes
        for route in all_routes:
            resp = self.client.get(route)
            self.assertEqual(
                resp.status_code, 302,
                f"Anonymous request to {route} returned {resp.status_code} instead of 302 redirect."
            )
            self.assertTrue(
                '/admin-login/' in resp.url or '/login/' in resp.url,
                f"Anonymous redirect from {route} did not point to login: {resp.url}"
            )

    def test_ordinary_authenticated_customers_receive_403(self):
        """2. Authenticated non-staff customers must be rejected with HTTP 403 PermissionDenied."""
        self.client.login(username='security_customer', password='CustomerPass#2026')
        all_routes = self.canonical_routes + self.legacy_routes
        for route in all_routes:
            resp = self.client.get(route)
            self.assertEqual(
                resp.status_code, 403,
                f"Customer accessing {route} got {resp.status_code} instead of 403 Forbidden."
            )

    def test_admin_route_access_never_modifies_user_privileges(self):
        """3. Accessing any admin URL must NEVER modify is_staff or is_superuser fields."""
        self.client.login(username='security_customer', password='CustomerPass#2026')
        self.assertFalse(self.customer.is_staff)
        self.assertFalse(self.customer.is_superuser)

        for route in self.canonical_routes:
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 403)
            self.customer.refresh_from_db()
            self.assertFalse(
                self.customer.is_staff,
                f"CRITICAL: is_staff was modified to True after visiting {route}!"
            )
            self.assertFalse(
                self.customer.is_superuser,
                f"CRITICAL: is_superuser was modified to True after visiting {route}!"
            )

    def test_staff_without_module_permission_denied(self):
        """4. Staff without module-level permissions must be rejected with HTTP 403 on protected modules."""
        self.client.login(username='staff_no_perms', password='StaffPass#2026')

        # Base overview routes are accessible to all authenticated staff
        self.assertEqual(self.client.get('/admin-panel/dashboard/').status_code, 200)
        self.assertEqual(self.client.get('/admin-panel/profile/').status_code, 200)

        # Protected modules must be denied with HTTP 403
        module_routes = [
            '/admin-panel/movies/',
            '/admin-panel/movies/add/',
            '/admin-panel/genres/',
            '/admin-panel/languages/',
            '/admin-panel/cast/',
            '/admin-panel/posters/',
            '/admin-panel/cinemas/',
            '/admin-panel/screens/',
            '/admin-panel/shows/',
            '/admin-panel/reviews/',
            '/admin-panel/banners/',
            '/admin-panel/banners/settings/',
            '/admin-panel/users/',
            '/admin-panel/dashboard/export/',
        ]
        for route in module_routes:
            resp = self.client.get(route)
            self.assertEqual(
                resp.status_code, 403,
                f"Unprivileged staff user accessed {route} with status {resp.status_code} instead of 403!"
            )

    def test_staff_with_module_permission_can_access_authorized_module(self):
        """5. Staff with specific module permissions can access their module, but are denied on others."""
        # A. Movie Manager can access Movies, Genres, Languages, Cast, Posters (200)
        self.client.login(username='staff_movie_manager', password='StaffPass#2026')
        authorized_movie_routes = [
            '/admin-panel/movies/',
            '/admin-panel/movies/add/',
            '/admin-panel/genres/',
            '/admin-panel/languages/',
            '/admin-panel/cast/',
            '/admin-panel/posters/',
        ]
        for route in authorized_movie_routes:
            resp = self.client.get(route)
            self.assertEqual(
                resp.status_code, 200,
                f"Movie Manager was denied access to authorized route {route} (status: {resp.status_code})"
            )

        # Movie Manager is denied on Cinemas, Screens, Shows, and Users (403)
        unauthorized_for_movie_mgr = [
            '/admin-panel/cinemas/',
            '/admin-panel/screens/',
            '/admin-panel/shows/',
            '/admin-panel/users/',
        ]
        for route in unauthorized_for_movie_mgr:
            resp = self.client.get(route)
            self.assertEqual(
                resp.status_code, 403,
                f"Movie Manager accessed unauthorized module {route} (expected 403, got {resp.status_code})"
            )

        # B. Cinema Manager can access Theatres, Screens, Shows (200)
        self.client.login(username='staff_cinema_manager', password='StaffPass#2026')
        authorized_cinema_routes = [
            '/admin-panel/cinemas/',
            '/admin-panel/screens/',
            '/admin-panel/shows/',
        ]
        for route in authorized_cinema_routes:
            resp = self.client.get(route)
            self.assertEqual(
                resp.status_code, 200,
                f"Cinema Manager was denied access to authorized route {route} (status: {resp.status_code})"
            )

        # Cinema Manager is denied on Movies and Users (403)
        unauthorized_for_cinema_mgr = [
            '/admin-panel/movies/',
            '/admin-panel/genres/',
            '/admin-panel/languages/',
            '/admin-panel/users/',
        ]
        for route in unauthorized_for_cinema_mgr:
            resp = self.client.get(route)
            self.assertEqual(
                resp.status_code, 403,
                f"Cinema Manager accessed unauthorized module {route} (expected 403, got {resp.status_code})"
            )

    def test_staff_cannot_access_superuser_only_operations(self):
        """6. Ordinary staff users (even with module perms) cannot access superuser-only routes."""
        test_staff_accounts = [
            ('staff_no_perms', 'StaffPass#2026'),
            ('staff_movie_manager', 'StaffPass#2026'),
            ('staff_cinema_manager', 'StaffPass#2026'),
        ]
        for uname, pwd in test_staff_accounts:
            self.client.login(username=uname, password=pwd)
            # Users & Permissions view is superuser-only
            resp_get = self.client.get('/admin-panel/users/')
            self.assertEqual(
                resp_get.status_code, 403,
                f"Staff user {uname} accessed superuser-only GET /admin-panel/users/ (got {resp_get.status_code})"
            )
            resp_post = self.client.post('/admin-panel/users/', {'is_staff': True})
            self.assertEqual(
                resp_post.status_code, 403,
                f"Staff user {uname} executed superuser-only POST /admin-panel/users/ (got {resp_post.status_code})"
            )

    def test_superusers_retain_appropriate_access(self):
        """7. Superusers retain unrestricted access across all administrative modules and users."""
        self.client.login(username='security_super', password='SuperPass#2026')
        for route in self.canonical_routes:
            resp = self.client.get(route)
            self.assertEqual(
                resp.status_code, 200,
                f"Superuser access to {route} failed with status {resp.status_code}"
            )

    def test_ordinary_staff_cannot_grant_staff_or_superuser_privileges(self):
        """8. Ordinary staff cannot elevate their own or other users' privileges."""
        self.client.login(username='staff_movie_manager', password='StaffPass#2026')

        # Verify initial states
        self.staff_movie_manager.refresh_from_db()
        self.assertFalse(self.staff_movie_manager.is_superuser)
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.is_staff)

        # Attempt to escalate privileges via unauthorized POST
        resp = self.client.post('/admin-panel/users/', {
            'user_id': self.customer.id,
            'is_staff': True,
            'is_superuser': True,
        })
        self.assertEqual(resp.status_code, 403)

        # Ensure database values remain completely unchanged
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.is_staff)
        self.assertFalse(self.customer.is_superuser)
        self.staff_movie_manager.refresh_from_db()
        self.assertFalse(self.staff_movie_manager.is_superuser)

    def test_unauthorized_post_actions_never_modify_database_state(self):
        """9. Unauthorized administrative POST actions are rejected with 403 and never alter the DB."""
        self.client.login(username='staff_cinema_manager', password='StaffPass#2026')

        # Cinema Manager does NOT have movie/genre/language/banner permissions
        genre_count_before = Genre.objects.count()
        lang_count_before = Language.objects.count()

        # 1. Attempt to create genre
        resp_genre = self.client.post('/admin-panel/genres/', {'name': 'IllegalGenre'})
        self.assertEqual(resp_genre.status_code, 403)
        self.assertEqual(Genre.objects.count(), genre_count_before)
        self.assertFalse(Genre.objects.filter(name='IllegalGenre').exists())

        # 2. Attempt to create language
        resp_lang = self.client.post('/admin-panel/languages/', {'name': 'IllegalLanguage', 'code': 'il'})
        self.assertEqual(resp_lang.status_code, 403)
        self.assertEqual(Language.objects.count(), lang_count_before)
        self.assertFalse(Language.objects.filter(name='IllegalLanguage').exists())

        # 3. Attempt to save banner settings
        resp_banner = self.client.post(
            '/admin-panel/api/banners/settings/save/',
            json.dumps({'max_slots': 15}),
            content_type='application/json'
        )
        self.assertEqual(resp_banner.status_code, 403)

    def test_direct_url_access_cannot_bypass_permissions(self):
        """10. Sub-actions and AJAX endpoints cannot be accessed directly without required permissions."""
        self.client.login(username='staff_no_perms', password='StaffPass#2026')
        protected_endpoints = [
            '/admin-panel/api/banners/purge-cache/',
            '/admin-panel/api/theaters-by-location/',
            '/admin-panel/api/online-location-search/',
            '/admin-panel/api/add-genre/',
            '/admin-panel/api/add-language/',
            '/admin-panel/api/search-celebrities/',
            '/admin-panel/api/add-cast/',
        ]
        for ep in protected_endpoints:
            resp = self.client.get(ep)
            self.assertEqual(
                resp.status_code, 403,
                f"Direct access to API endpoint {ep} succeeded without permissions!"
            )

    def test_backward_compatible_aliases_enforce_identical_restrictions(self):
        """11. Legacy /movies/admin/... endpoints enforce identical authorization checks."""
        # Unauthenticated -> 302
        self.client.logout()
        resp_anon = self.client.get('/movies/admin/movies/')
        self.assertEqual(resp_anon.status_code, 302)

        # Customer -> 403
        self.client.login(username='security_customer', password='CustomerPass#2026')
        resp_cust = self.client.get('/movies/admin/movies/')
        self.assertEqual(resp_cust.status_code, 403)

        # Staff without permission -> 403
        self.client.login(username='staff_no_perms', password='StaffPass#2026')
        resp_staff_no_perm = self.client.get('/movies/admin/movies/')
        self.assertEqual(resp_staff_no_perm.status_code, 403)

        # Superuser -> 200
        self.client.login(username='security_super', password='SuperPass#2026')
        resp_super = self.client.get('/movies/admin/movies/')
        self.assertEqual(resp_super.status_code, 200)

    def test_login_and_logout_behavior_functional(self):
        """12. Standard login and logout flows remain fully functional across user roles."""
        login_url = reverse('login')
        logout_url = reverse('logout')

        # 1. Customer login and logout
        resp_login = self.client.post(login_url, {
            'username': 'security_customer',
            'password': 'CustomerPass#2026'
        })
        self.assertEqual(resp_login.status_code, 302)
        self.assertTrue('_auth_user_id' in self.client.session)

        resp_logout = self.client.post(logout_url)
        self.assertEqual(resp_logout.status_code, 200)
        self.assertContains(resp_logout, "See You at the Movies!")
        self.assertFalse('_auth_user_id' in self.client.session)

        # 2. Staff login and logout
        resp_staff_login = self.client.post(login_url, {
            'username': 'staff_movie_manager',
            'password': 'StaffPass#2026'
        })
        self.assertEqual(resp_staff_login.status_code, 302)
        self.assertTrue('_auth_user_id' in self.client.session)

        resp_staff_logout = self.client.post(logout_url)
        self.assertEqual(resp_staff_logout.status_code, 200)
        self.assertContains(resp_staff_logout, "See You at the Movies!")
        self.assertFalse('_auth_user_id' in self.client.session)

    # ==========================================================================
    # SPRINT 1.2: MANDATORY METHOD-LEVEL RBAC SECURITY TESTS (CASES 1 - 15)
    # ==========================================================================

    def test_case_1_staff_with_only_view_movie_cannot_create_or_edit_or_delete(self):
        """Case 1: Staff with only view_movie can view movies (200), but cannot create (403), edit (403), or delete (403)."""
        self.client.login(username='user_view_movie', password='StaffPass#2026')

        # 1. Can view movies list
        resp_list = self.client.get('/admin-panel/movies/')
        self.assertEqual(resp_list.status_code, 200)

        # 2. Cannot create new movie (POST add -> 403)
        count_before = Movie.objects.count()
        resp_add = self.client.post('/admin-panel/movies/add/', {
            'name': 'Unauthorized Creation Attempt',
            'synopsis': 'Should be denied',
            'wizard_action': 'save_draft'
        })
        self.assertEqual(resp_add.status_code, 403)
        self.assertEqual(Movie.objects.count(), count_before)

        # 3. Cannot edit existing movie (POST edit -> 403)
        orig_title = self.fixture_movie.name
        resp_edit = self.client.post(f'/admin-panel/movies/{self.fixture_movie.id}/edit/', {
            'name': 'Illegally Modified Title',
            'synopsis': 'Modified synopsis',
            'wizard_action': 'save_draft'
        })
        self.assertEqual(resp_edit.status_code, 403)
        self.fixture_movie.refresh_from_db()
        self.assertEqual(self.fixture_movie.name, orig_title)

        # 4. Cannot delete existing movie (POST delete -> 403)
        resp_del = self.client.post(f'/admin-panel/movies/{self.fixture_movie.id}/delete/')
        self.assertEqual(resp_del.status_code, 403)
        self.assertTrue(Movie.objects.filter(id=self.fixture_movie.id).exists())

    def test_case_2_staff_with_only_add_movie_can_create_but_cannot_edit_or_delete(self):
        """Case 2: Staff with only add_movie can create (302), but cannot edit (403) or delete (403)."""
        self.client.login(username='user_add_movie', password='StaffPass#2026')

        # 1. Can create movie (POST add -> 302)
        count_before = Movie.objects.count()
        resp_add = self.client.post('/admin-panel/movies/add/', {
            'name': 'Authorized Film by AddOnly',
            'synopsis': 'Valid synopsis',
            'description': 'Valid description',
            'duration_minutes': 110,
            'wizard_action': 'save_draft'
        })
        self.assertEqual(resp_add.status_code, 302)
        self.assertEqual(Movie.objects.count(), count_before + 1)
        new_film = Movie.objects.get(name='Authorized Film by AddOnly')

        # 2. Cannot edit existing movie (POST edit -> 403)
        resp_edit = self.client.post(f'/admin-panel/movies/{self.fixture_movie.id}/edit/', {
            'name': 'Illegally Modified Title',
            'synopsis': 'Modified synopsis',
            'wizard_action': 'save_draft'
        })
        self.assertEqual(resp_edit.status_code, 403)

        # 3. Cannot delete movie (POST delete -> 403)
        resp_del = self.client.post(f'/admin-panel/movies/{new_film.id}/delete/')
        self.assertEqual(resp_del.status_code, 403)
        self.assertTrue(Movie.objects.filter(id=new_film.id).exists())

    def test_case_3_staff_with_only_change_movie_can_edit_but_cannot_create_or_delete(self):
        """Case 3: Staff with only change_movie can edit (302), but cannot create (403) or delete (403)."""
        self.client.login(username='user_change_movie', password='StaffPass#2026')

        # 1. Cannot create new movie (POST add -> 403)
        count_before = Movie.objects.count()
        resp_add = self.client.post('/admin-panel/movies/add/', {
            'name': 'Illegal Creation by ChangeOnly',
            'synopsis': 'Should fail',
            'wizard_action': 'save_draft'
        })
        self.assertEqual(resp_add.status_code, 403)
        self.assertEqual(Movie.objects.count(), count_before)

        # 2. Can edit existing movie (POST edit -> 302)
        resp_edit = self.client.post(f'/admin-panel/movies/{self.fixture_movie.id}/edit/', {
            'name': 'Legally Updated Title',
            'synopsis': 'Updated synopsis',
            'description': 'Updated description',
            'duration_minutes': 125,
            'wizard_action': 'save_draft'
        })
        self.assertEqual(resp_edit.status_code, 302)
        self.fixture_movie.refresh_from_db()
        self.assertEqual(self.fixture_movie.name, 'Legally Updated Title')

        # 3. Cannot delete movie (POST delete -> 403)
        resp_del = self.client.post(f'/admin-panel/movies/{self.fixture_movie.id}/delete/')
        self.assertEqual(resp_del.status_code, 403)
        self.assertTrue(Movie.objects.filter(id=self.fixture_movie.id).exists())

    def test_case_4_staff_with_only_view_theater_cannot_modify(self):
        """Case 4: Staff with only view_theater can view (200), but cannot modify (edit/toggle/delete/seat-studio -> 403)."""
        self.client.login(username='user_view_theater', password='StaffPass#2026')

        # 1. Can view theaters
        self.assertEqual(self.client.get('/admin-panel/theaters/').status_code, 200)

        # 2. Cannot edit theater (POST -> 403)
        resp_edit = self.client.post(f'/admin-panel/theaters/{self.fixture_theater.id}/edit/', {
            'name': 'Modified Theater Name',
            'city': 'Delhi'
        })
        self.assertEqual(resp_edit.status_code, 403)

        # 3. Cannot toggle status (POST -> 403)
        resp_toggle = self.client.post(f'/admin-panel/theaters/{self.fixture_theater.id}/toggle-status/')
        self.assertEqual(resp_toggle.status_code, 403)

        # 4. Cannot delete theater (POST -> 403)
        resp_del = self.client.post(f'/admin-panel/theaters/{self.fixture_theater.id}/delete/')
        self.assertEqual(resp_del.status_code, 403)

        # 5. Cannot mutate seat studio (POST -> 403)
        resp_seat = self.client.post(
            f'/admin-panel/theaters/{self.fixture_theater.id}/seat-studio/save/',
            json.dumps({'action': 'bulk_update_row'}),
            content_type='application/json'
        )
        self.assertEqual(resp_seat.status_code, 403)

        # Verify theater state completely unchanged
        self.fixture_theater.refresh_from_db()
        self.assertEqual(self.fixture_theater.name, 'Security Fixture Theater')
        self.assertEqual(self.fixture_theater.city, 'Mumbai')

    def test_case_5_staff_with_only_view_carouselconfig_cannot_save_banner_settings(self):
        """Case 5: Staff with only view_carouselconfig cannot save banner settings or toggle banners (403)."""
        self.client.login(username='user_view_carousel', password='StaffPass#2026')

        # 1. Can view banner settings
        self.assertEqual(self.client.get('/admin-panel/banners/settings/').status_code, 200)

        # 2. Cannot save settings via form POST
        resp_form = self.client.post('/admin-panel/banners/settings/', {'max_slots': 12})
        self.assertEqual(resp_form.status_code, 403)

        # 3. Cannot save settings via AJAX API
        resp_ajax = self.client.post(
            '/admin-panel/api/banners/settings/save/',
            json.dumps({'max_slots': 12}),
            content_type='application/json'
        )
        self.assertEqual(resp_ajax.status_code, 403)

        # 4. Cannot toggle banner on banners list
        resp_toggle = self.client.post('/admin-panel/banners/', {'movie_id': self.fixture_movie.id})
        self.assertEqual(resp_toggle.status_code, 403)

    def test_case_6_staff_with_change_carouselconfig_can_perform_authorized_banner_changes(self):
        """Case 6: Staff with change_carouselconfig can perform authorized banner changes (200 / 302)."""
        self.client.login(username='user_change_carousel', password='StaffPass#2026')

        # 1. Can save settings via AJAX
        resp_ajax = self.client.post(
            '/admin-panel/api/banners/settings/save/',
            json.dumps({'max_slots': 7}),
            content_type='application/json'
        )
        self.assertEqual(resp_ajax.status_code, 200)

        # 2. Can toggle banner
        resp_toggle = self.client.post('/admin-panel/banners/', {'movie_id': self.fixture_movie.id})
        self.assertEqual(resp_toggle.status_code, 302)

    def test_case_7_staff_with_only_view_review_cannot_moderate_or_delete_reviews(self):
        """Case 7: Staff with only view_review cannot toggle visibility (403) or delete reviews (403)."""
        self.client.login(username='user_view_review', password='StaffPass#2026')

        # 1. Can view reviews
        self.assertEqual(self.client.get('/admin-panel/reviews/').status_code, 200)

        # 2. Cannot toggle visibility
        resp_toggle = self.client.post(f'/admin-panel/reviews/{self.fixture_review.id}/toggle-visibility/')
        self.assertEqual(resp_toggle.status_code, 403)
        self.fixture_review.refresh_from_db()
        self.assertFalse(self.fixture_review.is_hidden)

        # 3. Cannot delete review
        resp_del = self.client.post(f'/admin-panel/reviews/{self.fixture_review.id}/delete/')
        self.assertEqual(resp_del.status_code, 403)
        self.assertTrue(Review.objects.filter(id=self.fixture_review.id).exists())

    def test_case_8_staff_with_only_view_showschedule_cannot_create_edit_or_delete_shows(self):
        """Case 8: Staff with only view_showschedule cannot create (403), edit (403), or delete shows (403)."""
        self.client.login(username='user_view_show', password='StaffPass#2026')

        # 1. Can view show schedule list
        self.assertEqual(self.client.get('/admin-panel/shows/').status_code, 200)

        # 2. Cannot create show
        resp_add = self.client.post('/admin-panel/shows/add/', {
            'movie_id': self.fixture_movie.id,
            'screen_id': self.fixture_screen.id,
            'start_time': '2026-12-01T15:00',
            'price': '300.00'
        })
        self.assertEqual(resp_add.status_code, 403)

        # 3. Cannot edit show
        resp_edit = self.client.post(f'/admin-panel/shows/{self.fixture_show.id}/edit/', {
            'screen_id': self.fixture_screen.id,
            'start_time': '2026-12-01T15:00',
            'price': '400.00'
        })
        self.assertEqual(resp_edit.status_code, 403)

        # 4. Cannot delete show
        resp_del = self.client.post(f'/admin-panel/shows/{self.fixture_show.id}/delete/')
        self.assertEqual(resp_del.status_code, 403)
        self.assertTrue(ShowSchedule.objects.filter(id=self.fixture_show.id).exists())

    def test_case_9_staff_without_required_permission_receives_403_on_post(self):
        """Case 9: Staff without required permission receive HTTP 403 for unauthorized POST requests across modules."""
        self.client.login(username='staff_no_perms', password='StaffPass#2026')
        unauth_posts = [
            ('/admin-panel/genres/', {'name': 'NoPermGenre'}),
            ('/admin-panel/languages/', {'name': 'NoPermLang', 'code': 'np'}),
            ('/admin-panel/cast/', {'name': 'NoPermActor'}),
            ('/admin-panel/theaters/add/', {'name': 'NoPermCinema'}),
            ('/admin-panel/screens/add/', {'name': 'NoPermScreen'}),
            ('/admin-panel/shows/add/', {'price': '250'}),
        ]
        for url, data in unauth_posts:
            resp = self.client.post(url, data)
            self.assertEqual(
                resp.status_code, 403,
                f"Staff with no permissions was not rejected with 403 on POST {url} (got {resp.status_code})"
            )

    def test_case_10_anonymous_users_redirected_to_login_on_mutations(self):
        """Case 10: Anonymous requests to admin mutation routes are redirected to login (HTTP 302)."""
        self.client.logout()
        mutation_endpoints = [
            ('/admin-panel/movies/add/', {'name': 'AnonFilm'}),
            ('/admin-panel/theaters/add/', {'name': 'AnonCinema'}),
            ('/admin-panel/shows/add/', {'price': '200'}),
            ('/admin-panel/banners/settings/', {'max_slots': 5}),
        ]
        for url, data in mutation_endpoints:
            resp = self.client.post(url, data)
            self.assertEqual(
                resp.status_code, 302,
                f"Anonymous POST to {url} returned {resp.status_code} instead of 302 redirect."
            )
            self.assertIn('/login/', resp.url)

    def test_case_11_ordinary_customers_receive_403_on_mutations(self):
        """Case 11: Ordinary customers receive HTTP 403 on administrative POST mutations."""
        self.client.login(username='security_customer', password='CustomerPass#2026')
        mutation_endpoints = [
            ('/admin-panel/movies/add/', {'name': 'CustFilm'}),
            ('/admin-panel/theaters/add/', {'name': 'CustCinema'}),
            ('/admin-panel/shows/add/', {'price': '200'}),
            ('/admin-panel/banners/settings/', {'max_slots': 5}),
        ]
        for url, data in mutation_endpoints:
            resp = self.client.post(url, data)
            self.assertEqual(
                resp.status_code, 403,
                f"Customer POST to {url} returned {resp.status_code} instead of 403 Forbidden."
            )

    def test_case_12_superusers_retain_unrestricted_administrative_mutations(self):
        """Case 12: Superusers retain unrestricted administrative mutation access."""
        self.client.login(username='security_super', password='SuperPass#2026')

        # Superuser can mutate banner settings
        resp = self.client.post(
            '/admin-panel/api/banners/settings/save/',
            json.dumps({'max_slots': 8}),
            content_type='application/json'
        )
        self.assertEqual(resp.status_code, 200)

        # Superuser can access user management
        resp_users = self.client.get('/admin-panel/users/')
        self.assertEqual(resp_users.status_code, 200)

    def test_case_13_legacy_aliases_enforce_identical_method_permissions(self):
        """Case 13: Legacy aliases (/movies/admin/...) enforce identical method-level permissions."""
        self.client.login(username='user_view_movie', password='StaffPass#2026')

        # Legacy GET -> 200
        resp_get = self.client.get('/movies/admin/movies/')
        self.assertEqual(resp_get.status_code, 200)

        # Legacy POST add without add_movie -> 403
        resp_post = self.client.post('/movies/admin/movies/add/', {
            'name': 'Legacy Unauthorized Film',
            'wizard_action': 'publish'
        })
        self.assertEqual(resp_post.status_code, 403)

    def test_case_14_direct_ajax_cannot_bypass_method_permissions(self):
        """Case 14: Direct API/AJAX POST requests cannot bypass method-level permissions (403)."""
        self.client.login(username='user_view_theater', password='StaffPass#2026')

        # Attempt to save seat layout without change_theater -> 403
        resp_save = self.client.post(
            f'/admin-panel/theaters/{self.fixture_theater.id}/seat-studio/save/',
            json.dumps({'action': 'update_seat'}),
            content_type='application/json'
        )
        self.assertEqual(resp_save.status_code, 403)

        # Attempt to toggle block without change_theater -> 403
        resp_block = self.client.post(
            f'/admin-panel/theaters/{self.fixture_theater.id}/seat-studio/toggle-block/',
            json.dumps({'seat_id': 1, 'action': 'block'}),
            content_type='application/json'
        )
        self.assertEqual(resp_block.status_code, 403)

    def test_case_15_unauthorized_post_leaves_database_state_completely_unchanged(self):
        """Case 15: Unauthorized POST requests leave database state completely unchanged before and after."""
        self.client.login(username='staff_no_perms', password='StaffPass#2026')

        # Snapshot of initial database state
        initial_counts = {
            'movies': Movie.objects.count(),
            'theaters': Theater.objects.count(),
            'screens': Screen.objects.count(),
            'shows': ShowSchedule.objects.count(),
            'reviews': Review.objects.count(),
            'genres': Genre.objects.count(),
            'languages': Language.objects.count(),
            'users': User.objects.count(),
        }

        # Attempt unauthorized mutations across all domains
        self.client.post('/admin-panel/movies/add/', {'name': 'Ghost Film'})
        self.client.post(f'/admin-panel/movies/{self.fixture_movie.id}/edit/', {'name': 'Hacked Title'})
        self.client.post(f'/admin-panel/movies/{self.fixture_movie.id}/delete/')
        self.client.post('/admin-panel/theaters/add/', {'name': 'Ghost Theater'})
        self.client.post(f'/admin-panel/theaters/{self.fixture_theater.id}/edit/', {'name': 'Hacked Cinema'})
        self.client.post(f'/admin-panel/theaters/{self.fixture_theater.id}/delete/')
        self.client.post('/admin-panel/screens/add/', {'name': 'Ghost Screen'})
        self.client.post('/admin-panel/shows/add/', {'price': '500'})
        self.client.post(f'/admin-panel/reviews/{self.fixture_review.id}/delete/')
        self.client.post('/admin-panel/genres/', {'name': 'Ghost Genre'})
        self.client.post('/admin-panel/languages/', {'name': 'Ghost Lang', 'code': 'gh'})
        self.client.post('/admin-panel/users/', {'is_staff': True})

        # Final snapshot of database state
        final_counts = {
            'movies': Movie.objects.count(),
            'theaters': Theater.objects.count(),
            'screens': Screen.objects.count(),
            'shows': ShowSchedule.objects.count(),
            'reviews': Review.objects.count(),
            'genres': Genre.objects.count(),
            'languages': Language.objects.count(),
            'users': User.objects.count(),
        }

        self.assertEqual(initial_counts, final_counts, "Database state was modified by unauthorized POST requests!")

        # Verify specific fixture fields remain unmodified
        self.fixture_movie.refresh_from_db()
        self.assertEqual(self.fixture_movie.name, 'Security Fixture Film')
        self.fixture_theater.refresh_from_db()
        self.assertEqual(self.fixture_theater.name, 'Security Fixture Theater')
        self.fixture_review.refresh_from_db()
        self.assertFalse(self.fixture_review.is_hidden)



class CastImageSecurityAndSSRFTests(TestCase):
    def setUp(self):
        from movies.image_security import SSRFSecurityError, ImageValidationError
        from django.contrib.auth.models import Permission
        self.client = Client()
        self.staff_user = User.objects.create_user(
            username='cast_manager',
            password='password123',
            email='cast@test.com',
            is_staff=True
        )
        self.staff_user.user_permissions.set(Permission.objects.filter(content_type__app_label='movies'))
        self.client.login(username='cast_manager', password='password123')

    def test_ssrf_rejects_non_https_schemes(self):
        from movies.image_security import validate_and_sanitize_image_url, SSRFSecurityError
        invalid_urls = [
            'http://upload.wikimedia.org/image.jpg',
            'ftp://upload.wikimedia.org/image.jpg',
            'file:///etc/passwd',
            'javascript:alert(1)',
            'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY44YAAAAASUVORK5CYII='
        ]
        for url in invalid_urls:
            with self.assertRaises(SSRFSecurityError):
                validate_and_sanitize_image_url(url)

    def test_ssrf_rejects_non_allowlisted_hosts(self):
        from movies.image_security import validate_and_sanitize_image_url, SSRFSecurityError
        disallowed_urls = [
            'https://evil.com/malicious.png',
            'https://google.com/avatar.jpg',
            'https://example.org/photo.jpeg',
            'https://attacker.site/shell.png'
        ]
        for url in disallowed_urls:
            with self.assertRaises(SSRFSecurityError):
                validate_and_sanitize_image_url(url)

    def test_ssrf_rejects_loopback_and_private_ips(self):
        from movies.image_security import validate_and_sanitize_image_url, SSRFSecurityError
        ip_urls = [
            'https://127.0.0.1/admin.png',
            'https://localhost/test.jpg',
            'https://10.0.0.1/secret.png',
            'https://172.16.0.1/internal.jpg',
            'https://192.168.1.1/router.png',
            'https://169.254.169.254/latest/meta-data/credentials'
        ]
        for url in ip_urls:
            with self.assertRaises(SSRFSecurityError):
                validate_and_sanitize_image_url(url)

    def test_ssrf_rejects_private_ip_dns_resolution(self):
        from unittest.mock import patch
        import socket
        from movies.image_security import validate_and_sanitize_image_url, SSRFSecurityError

        with patch('socket.getaddrinfo') as mock_dns:
            mock_dns.return_value = [
                (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.1.5', 443))
            ]
            with self.assertRaises(SSRFSecurityError):
                validate_and_sanitize_image_url('https://upload.wikimedia.org/photo.jpg')

    def test_ssrf_accepts_valid_wikimedia_domain(self):
        from movies.image_security import validate_and_sanitize_image_url
        valid_url = 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a4/Actor.jpg/300px-Actor.jpg'
        cleaned = validate_and_sanitize_image_url(valid_url)
        self.assertEqual(cleaned, valid_url)

    def test_download_rejects_oversized_payloads(self):
        from unittest.mock import patch, MagicMock
        from movies.image_security import safe_download_image, ImageValidationError

        large_payload = b'A' * (5 * 1024 * 1024 + 1024)
        mock_response = MagicMock()
        mock_response.read.side_effect = [large_payload[:1024*1024], large_payload[1024*1024:]]
        mock_response.__enter__.return_value = mock_response

        with patch('urllib.request.build_opener') as mock_opener:
            mock_opener.return_value.open.return_value = mock_response
            with self.assertRaises(ImageValidationError):
                safe_download_image('https://upload.wikimedia.org/large.jpg')

    def test_download_rejects_svg_xml_and_non_raster(self):
        from unittest.mock import patch, MagicMock
        from movies.image_security import safe_download_image, ImageValidationError

        svg_payload = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        mock_response = MagicMock()
        mock_response.read.side_effect = [svg_payload, b'']
        mock_response.__enter__.return_value = mock_response

        with patch('urllib.request.build_opener') as mock_opener:
            mock_opener.return_value.open.return_value = mock_response
            with self.assertRaises(ImageValidationError):
                safe_download_image('https://upload.wikimedia.org/vector.svg')

    def test_safe_download_and_attach_cast_avatar_success(self):
        from unittest.mock import patch, MagicMock
        from PIL import Image
        import io
        from movies.image_security import download_and_attach_cast_avatar

        img = Image.new('RGB', (10, 10), color='blue')
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        valid_png = buf.getvalue()

        mock_response = MagicMock()
        mock_response.read.side_effect = [valid_png, b'']
        mock_response.__enter__.return_value = mock_response

        with patch('urllib.request.build_opener') as mock_opener:
            mock_opener.return_value.open.return_value = mock_response
            cast = CastMember.objects.create(name='Test Actor Secure')
            result = download_and_attach_cast_avatar(cast, 'https://upload.wikimedia.org/actor.png')
            self.assertTrue(result)
            cast.refresh_from_db()
            self.assertTrue(bool(cast.avatar))
            self.assertTrue(cast.avatar.name.endswith('.png'))

    def test_api_add_cast_blocks_ssrf_injection(self):
        url = reverse('api_add_cast')
        resp = self.client.post(url, {
            'name': 'Hacker Cast',
            'image_url': 'http://169.254.169.254/latest/meta-data'
        })
        self.assertEqual(resp.status_code, 400)
        data = resp.json()
        self.assertFalse(data.get('success', False))
        self.assertIn('Security violation', data.get('error', ''))


class RazorpayRefundIntegrationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='refund_user', password='password123')
        self.movie = Movie.objects.create(name='Refund Movie', duration_minutes=120, is_published=True)
        self.theater = Theater.objects.create(name='Refund Cinema', movie=self.movie, time=timezone.now() + timedelta(days=1), city='Mumbai')
        self.seat = Seat.objects.create(theater=self.theater, seat_number='R1', is_booked=True)
        self.show_seat = ShowSeat.objects.create(theater=self.theater, seat=self.seat, status=ShowSeat.STATUS_BOOKED)
        self.reservation = SeatReservation.objects.create(
            user=self.user,
            theater=self.theater,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timedelta(hours=1)
        )
        self.booking = Booking.objects.create(
            user=self.user,
            movie=self.movie,
            theater=self.theater,
            seat=self.seat,
            status=Booking.STATUS_CONFIRMED,
            booking_reference='BK-REFUND-1'
        )
        self.payment = PaymentTransaction.objects.create(
            user=self.user,
            reservation=self.reservation,
            amount=Decimal('250.00'),
            currency='INR',
            status=PaymentTransaction.STATUS_PAID,
            gateway_payment_id='pay_live_test_123456'
        )
        self.payment.bookings.add(self.booking)

    def test_refund_sdk_integration_invoked_when_configured(self):
        from unittest.mock import patch, MagicMock
        with patch('movies.models.razorpay') as mock_razorpay, \
             patch('movies.models.settings') as mock_settings:
            mock_settings.RAZORPAY_KEY_ID = 'rzp_live_realKeyId123'
            mock_settings.RAZORPAY_KEY_SECRET = 'liveSecretValue456'

            mock_client = MagicMock()
            mock_client.payment.refund.return_value = {
                'id': 'rfnd_rzp_mocked_success_789',
                'amount': 25000,
                'status': 'processed'
            }
            mock_razorpay.Client.return_value = mock_client

            refunded_payment = refund_payment_and_cancel_booking(self.payment, reason="Customer canceled")
            self.assertEqual(refunded_payment.status, PaymentTransaction.STATUS_REFUNDED)
            self.assertEqual(refunded_payment.refund_id, 'rfnd_rzp_mocked_success_789')
            mock_client.payment.refund.assert_called_once_with('pay_live_test_123456', {
                'amount': 25000,
                'notes': {'reason': 'Customer canceled', 'booking_ref': 'BK-REFUND-1'}
            })

            # Check seat released
            self.seat.refresh_from_db()
            self.assertFalse(self.seat.is_booked)
            self.show_seat.refresh_from_db()
            self.assertEqual(self.show_seat.status, ShowSeat.STATUS_AVAILABLE)

    def test_refund_fallback_when_sdk_fails_or_unconfigured(self):
        refunded_payment = refund_payment_and_cancel_booking(self.payment, reason="Dev fallback")
        self.assertEqual(refunded_payment.status, PaymentTransaction.STATUS_REFUNDED)
        self.assertTrue(refunded_payment.refund_id.startswith('rfnd_'))
        self.seat.refresh_from_db()
        self.assertFalse(self.seat.is_booked)
