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
    ShowSeat, SeatReservation,
    ensure_show_seats_exist, reclaim_expired_holds, reserve_seats,
    validate_youtube_url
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
        results = {'success': 0, 'failure': 0}

        def attempt_reservation(user):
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

        t1 = threading.Thread(target=attempt_reservation, args=(self.user1,))
        t2 = threading.Thread(target=attempt_reservation, args=(self.user2,))

        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(results['success'], 1)
        self.assertEqual(results['failure'], 1)
        show_seat = ShowSeat.objects.get(theater=self.theater, seat=self.seat_a4)
        self.assertEqual(show_seat.status, ShowSeat.STATUS_RESERVED)
