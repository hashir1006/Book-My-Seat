from datetime import timedelta
from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from .models import (
    Movie, Theater, Seat, Booking,
    Genre, Language, CastMember, MoviePoster,
    Screen, ShowSchedule, Review, ReviewReport,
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
        # Valid URLs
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

        # Invalid URLs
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

        # Add 3 reviews
        Review.objects.create(movie=self.movie, user=self.user, rating=5, content='Masterpiece!')
        Review.objects.create(movie=self.movie, user=user2, rating=4, content='Great visuals.')
        Review.objects.create(movie=self.movie, user=user3, rating=3, content='Pacing was slow.')

        self.movie.refresh_from_db()
        self.assertEqual(self.movie.rating_count, 3)
        self.assertEqual(float(self.movie.average_rating), 4.00)
        self.assertEqual(float(self.movie.rating), 4.0)

        # Deleting review recalculates correctly
        Review.objects.filter(user=user3).delete()
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.rating_count, 2)
        self.assertEqual(float(self.movie.average_rating), 4.50)

    def test_review_submission_eligibility_enforcement(self):
        # 1. Unauthenticated user redirected to login
        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'Awesome',
            'content': 'Great movie!'
        })
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

        # 2. Authenticated user without any booking is rejected
        self.client.login(username='john_doe', password='password123')
        response = self.client.post(reverse('submit_review', args=[self.movie.id]), {
            'rating': 5,
            'title': 'Awesome',
            'content': 'Great movie!'
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Review.objects.filter(movie=self.movie, user=self.user).count(), 0)

        # 3. User with future screening cannot review yet
        theater_future = Theater.objects.create(
            name='Regal 1',
            movie=self.movie,
            time=timezone.now() + timedelta(days=2),
            city='Mumbai'
        )
        seat_future = Seat.objects.create(theater=theater_future, seat_number='A1', is_booked=True)
        booking_future = Booking.objects.create(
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

        # 4. User with past completed screening succeeds and gets Verified Viewer badge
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

        # Second attempt should be rejected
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

        # Another user cannot edit john_doe's review
        intruder = User.objects.create_user(username='intruder', password='password123')
        self.client.login(username='intruder', password='password123')
        response = self.client.post(reverse('edit_review', args=[review.id]), {
            'rating': 1, 'title': 'Hacked', 'content': 'Terrible'
        })
        self.assertEqual(response.status_code, 403)

        # Owner can edit their review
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
        # Submit report
        response = self.client.post(reverse('report_review', args=[review.id]), {
            'reason': 'SPOILER',
            'details': 'Reveals major ending twist without spoiler warning tag.'
        }, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ReviewReport.objects.filter(review=review, reporter=self.user).count(), 1)

        # Duplicate report attempt
        response = self.client.post(reverse('report_review', args=[review.id]), {
            'reason': 'SPOILER',
            'details': 'Reporting again.'
        }, follow=True)
        self.assertEqual(ReviewReport.objects.filter(review=review, reporter=self.user).count(), 1)

    def test_recommendations_rules(self):
        # Create second movie with same genre
        movie2 = Movie.objects.create(
            name='Sci-Fi Odyssey 2',
            image=self.uploaded_image,
            duration_minutes=140,
            average_rating=4.80,
            is_published=True
        )
        movie2.genres.add(self.genre_sci_fi)

        # Create third movie with different genre
        genre_drama = Genre.objects.create(name='Drama', slug='drama')
        movie3 = Movie.objects.create(
            name='Life Lessons',
            image=self.uploaded_image,
            duration_minutes=110,
            average_rating=3.50,
            is_published=True
        )
        movie3.genres.add(genre_drama)

        # Check detail page of self.movie
        response = self.client.get(reverse('movie_detail', args=[self.movie.id]))
        self.assertEqual(response.status_code, 200)
        similar = response.context['similar_movies']
        self.assertIn(movie2, similar)
        self.assertNotIn(movie3, similar)

    def test_admin_crud_permissions(self):
        self.client.login(username='admin_user', password='password123')

        # Admin movie changelist
        response = self.client.get(reverse('admin:movies_movie_changelist'))
        self.assertEqual(response.status_code, 200)

        # Admin genre changelist
        response = self.client.get(reverse('admin:movies_genre_changelist'))
        self.assertEqual(response.status_code, 200)

        # Admin review changelist
        response = self.client.get(reverse('admin:movies_review_changelist'))
        self.assertEqual(response.status_code, 200)

        # Admin report changelist
        response = self.client.get(reverse('admin:movies_reviewreport_changelist'))
        self.assertEqual(response.status_code, 200)
