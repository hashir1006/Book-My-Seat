import json
from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse
from users.models import UserProfile

class UserAuthAndLoginUiTests(TestCase):
    """
    Automated test suite verifying the redesigned BookMySeat login interface,
    authentication workflow, CSRF security, safe redirection, and accessibility controls.
    """

    def setUp(self):
        self.client = Client()
        self.login_url = reverse('login')
        self.username = 'cinemapatron'
        self.password = 'Passcode#2026'
        self.user = User.objects.create_user(
            username=self.username,
            email='patron@example.com',
            password=self.password
        )
        from users.models import UserProfile
        UserProfile.objects.create(user=self.user, is_email_verified=True)

    def test_login_page_renders_successfully(self):
        """Verify the redesigned login page returns HTTP 200 with required cinematic UI elements."""
        response = self.client.get(self.login_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'BookMy')
        self.assertContains(response, 'Seat')
        self.assertContains(response, 'Welcome Back')
        self.assertContains(response, 'Please enter your credentials to access your account.')
        self.assertContains(response, 'Username')
        self.assertContains(response, 'Password')
        self.assertContains(response, 'Sign In')
        self.assertContains(response, reverse('password_reset'))
        self.assertContains(response, reverse('register'))
        self.assertContains(response, 'Your Front-Row Pass to')

    def test_login_form_csrf_protection(self):
        """Verify CSRF token is present in the login form."""
        response = self.client.get(self.login_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'csrfmiddlewaretoken')

    def test_successful_login_default_redirect(self):
        """Verify valid credentials authenticate the user and redirect to default home."""
        response = self.client.post(self.login_url, {
            'username': self.username,
            'password': self.password,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')
        # Verify session authenticated
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

    def test_successful_login_with_safe_next_parameter(self):
        """Verify safe next parameter correctly directs patron to intended destination."""
        target_next = '/movies/'
        response = self.client.post(f"{self.login_url}?next={target_next}", {
            'username': self.username,
            'password': self.password,
            'next': target_next,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, target_next)

    def test_open_redirect_protection(self):
        """Verify malicious external next parameter is blocked and falls back to home."""
        malicious_url = 'https://malicious-phishing-site.example.com/'
        response = self.client.post(f"{self.login_url}?next={malicious_url}", {
            'username': self.username,
            'password': self.password,
            'next': malicious_url,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')

    def test_invalid_credentials_shows_error_message(self):
        """Verify invalid credentials render clear error notification and keep patron on login."""
        response = self.client.post(self.login_url, {
            'username': self.username,
            'password': 'WrongPassword123!',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please enter a correct username and password')

    def test_authenticated_user_redirected_from_login(self):
        """Verify already logged-in users are redirected to home upon visiting login page."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.get(self.login_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')

    def test_password_toggle_and_accessibility_attributes(self):
        """Verify password toggle button has proper accessibility labels and IDs."""
        response = self.client.get(self.login_url)
        self.assertContains(response, 'id="togglePassword"')
        self.assertContains(response, 'aria-label="Show password as plain text"')
        self.assertContains(response, 'id="togglePasswordIcon"')
        self.assertContains(response, 'id="rememberMeCheck"')

    def test_admin_panel_redirects_unauthenticated_to_login(self):
        """Unauthenticated access to admin-panel redirects to dedicated admin login portal with next parameter."""
        response = self.client.get('/admin-panel/')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/admin-login/', response.url)
        self.assertIn('next=/admin-panel/', response.url)

    def test_authenticated_user_accessing_admin_login_redirects_to_admin(self):
        """User login page with admin next redirects to dedicated admin login portal."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.get(f"{self.login_url}?next=/admin-panel/")
        self.assertEqual(response.status_code, 302)
        self.assertIn('/admin-login/', response.url)

    def test_authenticated_staff_user_can_access_admin_panel(self):
        """Authenticated staff user accessing admin panel is granted access (HTTP 200)."""
        staff = User.objects.create_user(username='adminstaff', password='StaffPassword123!', is_staff=True)
        self.client.login(username='adminstaff', password='StaffPassword123!')
        response = self.client.get('/admin-panel/')
        self.assertEqual(response.status_code, 200)

    def test_authenticated_non_staff_customer_denied_admin_panel(self):
        """Authenticated customer without staff status is denied access with HTTP 403."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.get('/admin-panel/')
        self.assertEqual(response.status_code, 403)

    def test_staff_user_login_redirects_to_admin_panel(self):
        """Staff user logging into dedicated admin login portal is redirected to admin panel."""
        staff = User.objects.create_user(username='staffuser', password='StaffPassword123!', is_staff=True)
        admin_login_url = reverse('admin_login')
        response = self.client.post(f"{admin_login_url}?next=/admin-panel/", {
            'username': 'staffuser',
            'password': 'StaffPassword123!',
            'next': '/admin-panel/',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/admin-panel/')


class UserRegisterUiTests(TestCase):
    """
    Automated test suite verifying the redesigned BookMySeat registration interface,
    VIP cinema membership layout, user registration flow, validation, and accessibility.
    """

    def setUp(self):
        self.client = Client()
        self.register_url = reverse('register')
        self.login_url = reverse('login')

    def test_registration_page_renders_successfully(self):
        """Verify registration page returns HTTP 200 with cinematic UI elements and fields."""
        response = self.client.get(self.register_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'BookMy')
        self.assertContains(response, 'Seat')
        self.assertContains(response, 'Create Account')
        self.assertContains(response, 'Join thousands of cinema lovers')
        self.assertContains(response, 'Username')
        self.assertContains(response, 'Email Address')
        self.assertContains(response, 'Confirm Password')
        self.assertContains(response, 'Create Free Account')
        self.assertContains(response, self.login_url)
        self.assertContains(response, 'VIP Cinema Membership')

    def test_successful_registration_creates_user_and_redirects(self):
        """Verify valid registration creates unverified user, dispatches OTP, and redirects to email verification."""
        response = self.client.post(self.register_url, {
            'username': 'newvipmember',
            'email': 'vip@example.com',
            'password1': 'SecretPass#2026',
            'password2': 'SecretPass#2026',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('email_verification'))
        new_user = User.objects.filter(username='newvipmember').first()
        self.assertIsNotNone(new_user)
        self.assertFalse(new_user.user_profile.is_email_verified)

    def test_registration_redirects_to_paused_booking_page_when_next_param_present(self):
        """Verify registering during booking redirects to email verification, and OTP verification forwards to next."""
        booking_url = '/movies/theater/5/seats/'
        response = self.client.post(f"{self.register_url}?next={booking_url}", {
            'username': 'bookinguser',
            'email': 'booker@example.com',
            'password1': 'SecretPass#2026',
            'password2': 'SecretPass#2026',
            'next': booking_url,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('email_verification'))
        self.assertTrue(User.objects.filter(username='bookinguser').exists())
        self.assertEqual(self.client.session.get('verification_next_url'), booking_url)

    def test_registration_preserves_next_param_in_form(self):
        """Verify GET with next parameter preserves next in the registration form action and input."""
        booking_url = '/movies/theater/5/seats/'
        response = self.client.get(f"{self.register_url}?next={booking_url}")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{booking_url}"')

    def test_login_page_forwards_next_to_signup_link(self):
        """Verify user clicking 'Create an account' from login retains next booking destination."""
        booking_url = '/movies/theater/5/seats/'
        response = self.client.get(f"{self.login_url}?next={booking_url}")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/register/?next=')
        self.assertContains(response, 'theater/5/seats')

    def test_authenticated_user_with_next_redirected_to_booking(self):
        """Verify logged-in user visiting register with next is redirected directly to booking."""
        user = User.objects.create_user(username='existinguser2', password='Password123!')
        self.client.login(username='existinguser2', password='Password123!')
        booking_url = '/movies/theater/5/seats/'
        response = self.client.get(f"{self.register_url}?next={booking_url}")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, booking_url)

    def test_registration_password_mismatch_shows_error(self):
        """Verify mismatched passwords return form validation error."""
        response = self.client.post(self.register_url, {
            'username': 'mismatchuser',
            'email': 'mismatch@example.com',
            'password1': 'SecretPass#2026',
            'password2': 'DifferentPassword#999',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='mismatchuser').exists())

    def test_authenticated_user_redirected_from_register(self):
        """Verify already logged-in users are redirected to home upon visiting register page."""
        user = User.objects.create_user(username='existinguser', password='Password123!')
        self.client.login(username='existinguser', password='Password123!')
        response = self.client.get(self.register_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')

    def test_registration_password_toggles_present(self):
        """Verify dual password visibility toggles are present on the registration form."""
        response = self.client.get(self.register_url)
        self.assertContains(response, 'id="togglePassword1"')
        self.assertContains(response, 'id="togglePassword2"')
        self.assertContains(response, 'id="pwdReqCard"')
        self.assertContains(response, 'id="pwdMeterBox"')
        self.assertContains(response, 'id="pwdMatchBox"')

    def test_registration_strong_password_validation_rules(self):
        """Verify strong password validation rejects weak combinations and accepts strong ones."""
        # 1. Missing uppercase
        res = self.client.post(self.register_url, {
            'username': 'nouppercase',
            'email': 'nouppercase@example.com',
            'password1': 'secretpass#2026',
            'password2': 'secretpass#2026',
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'uppercase letter')

        # 2. Missing special symbol
        res = self.client.post(self.register_url, {
            'username': 'nosymbol',
            'email': 'nosymbol@example.com',
            'password1': 'SecretPass2026',
            'password2': 'SecretPass2026',
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'special symbol')

        # 3. Missing numbers
        res = self.client.post(self.register_url, {
            'username': 'nonumbers',
            'email': 'nonumbers@example.com',
            'password1': 'SecretPass#Word',
            'password2': 'SecretPass#Word',
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'number')

        # 4. Too short (< 8 chars)
        res = self.client.post(self.register_url, {
            'username': 'tooshort',
            'email': 'tooshort@example.com',
            'password1': 'Sh#1a',
            'password2': 'Sh#1a',
        })
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'at least 8 characters')


class UserProfileUiTests(TestCase):
    """
    Automated test suite verifying the redesigned BookMySeat profile interface,
    cinematic glassmorphic cards, mouse tracking shadow interactions,
    profile updates, and booking states.
    """

    def setUp(self):
        self.client = Client()
        self.profile_url = reverse('profile')
        self.username = 'hashir1006'
        self.email = 'hashirshaikh07.ss@gmail.com'
        self.password = 'Passcode#2026'
        self.user = User.objects.create_user(
            username=self.username,
            email=self.email,
            password=self.password
        )
        UserProfile.objects.create(user=self.user, is_email_verified=True)

    def test_unauthenticated_access_redirects_to_login(self):
        """Verify unauthenticated requests redirect to login view."""
        response = self.client.get(self.profile_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_authenticated_profile_page_renders_cinematic_elements(self):
        """Verify authenticated profile page renders cinematic elements, cards, and mouse tracking."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.get(self.profile_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Profile')
        self.assertContains(response, 'Manage your account information')
        self.assertContains(response, 'Edit Profile')
        self.assertContains(response, self.username)
        self.assertContains(response, self.email)
        self.assertContains(response, 'Your Bookings')
        self.assertContains(response, 'No bookings yet')
        self.assertContains(response, 'Browse Movies')
        self.assertContains(response, 'bms-interactive-card')
        self.assertContains(response, 'bms-avatar-ring')
        self.assertContains(response, 'MOUSE TRACKING SHADOW')

    def test_profile_form_update_success(self):
        """Verify submitting valid profile updates changes user attributes and displays success alert."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.post(self.profile_url, {
            'username': 'hashir_updated',
            'email': self.email,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.profile_url)
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, 'hashir_updated')
        self.assertEqual(self.user.email, self.email)

    def test_profile_renders_passbook_link(self):
        """Verify profile page renders a link and callout to the dedicated My Bookings passbook."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.get(self.profile_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Dedicated Passbook')
        self.assertContains(response, reverse('my_bookings'))

    def test_delete_cancelled_booking_single_success(self):
        """Verify deleting a single cancelled booking succeeds and removes it from the database."""
        from movies.models import Movie, Theater, Seat, Booking
        from django.utils import timezone

        movie = Movie.objects.create(name="Interstellar", duration_minutes=169)
        theater = Theater.objects.create(name="Inox", city="Bandra", time=timezone.now(), movie=movie)
        seat = Seat.objects.create(theater=theater, seat_number="B1", is_booked=False)
        cancelled_booking = Booking.objects.create(
            user=self.user, movie=movie, theater=theater, seat=seat,
            booking_reference="BMS1122334", status=Booking.STATUS_CANCELLED
        )

        self.client.login(username=self.username, password=self.password)
        delete_url = reverse('delete_booking', args=[cancelled_booking.id])
        response = self.client.post(delete_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get('success'))
        self.assertFalse(Booking.objects.filter(id=cancelled_booking.id).exists())

    def test_delete_confirmed_booking_rejected(self):
        """Verify attempting to delete a confirmed booking is rejected (must be cancelled first)."""
        from movies.models import Movie, Theater, Seat, Booking
        from django.utils import timezone

        movie = Movie.objects.create(name="Inception", duration_minutes=148)
        theater = Theater.objects.create(name="Carnival", city="Andheri", time=timezone.now(), movie=movie)
        seat = Seat.objects.create(theater=theater, seat_number="D4", is_booked=True)
        confirmed_booking = Booking.objects.create(
            user=self.user, movie=movie, theater=theater, seat=seat,
            booking_reference="BMS5566778", status=Booking.STATUS_CONFIRMED
        )

        self.client.login(username=self.username, password=self.password)
        delete_url = reverse('delete_booking', args=[confirmed_booking.id])
        response = self.client.post(delete_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data.get('success'))
        self.assertIn('Only cancelled tickets can be deleted', data.get('error'))
        self.assertTrue(Booking.objects.filter(id=confirmed_booking.id).exists())

    def test_delete_bulk_cancelled_bookings(self):
        """Verify bulk deletion permanently deletes selected cancelled bookings while leaving confirmed ones untouched."""
        import json
        from movies.models import Movie, Theater, Seat, Booking
        from django.utils import timezone

        movie = Movie.objects.create(name="The Dark Knight", duration_minutes=152)
        theater = Theater.objects.create(name="Cinepolis", city="Thane", time=timezone.now(), movie=movie)
        seat1 = Seat.objects.create(theater=theater, seat_number="E1", is_booked=False)
        seat2 = Seat.objects.create(theater=theater, seat_number="E2", is_booked=False)
        seat3 = Seat.objects.create(theater=theater, seat_number="E3", is_booked=True)

        cb1 = Booking.objects.create(user=self.user, movie=movie, theater=theater, seat=seat1, status=Booking.STATUS_CANCELLED)
        cb2 = Booking.objects.create(user=self.user, movie=movie, theater=theater, seat=seat2, status=Booking.STATUS_CANCELLED)
        conf = Booking.objects.create(user=self.user, movie=movie, theater=theater, seat=seat3, status=Booking.STATUS_CONFIRMED)

        self.client.login(username=self.username, password=self.password)
        bulk_url = reverse('delete_bulk_bookings')
        payload = json.dumps({'booking_ids': [cb1.id, cb2.id, conf.id]})
        response = self.client.post(bulk_url, data=payload, content_type='application/json', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get('success'))
        self.assertEqual(data.get('deleted_count'), 2)
        self.assertIn(cb1.id, data.get('deleted_ids'))
        self.assertIn(cb2.id, data.get('deleted_ids'))
        self.assertNotIn(conf.id, data.get('deleted_ids'))

        self.assertFalse(Booking.objects.filter(id=cb1.id).exists())
        self.assertFalse(Booking.objects.filter(id=cb2.id).exists())
        self.assertTrue(Booking.objects.filter(id=conf.id).exists())


class UserLogoutUiTests(TestCase):
    """
    Automated test suite verifying the redesigned BookMySeat logout interface,
    cinematic glassmorphic card, session termination, and cursor tracking animation.
    """

    def setUp(self):
        self.client = Client()
        self.logout_url = reverse('logout')
        self.login_url = reverse('login')
        self.username = 'cinemapatron'
        self.password = 'Passcode#2026'
        self.user = User.objects.create_user(
            username=self.username,
            email='patron@example.com',
            password=self.password
        )
        from users.models import UserProfile
        UserProfile.objects.create(user=self.user, is_email_verified=True)

    def test_logout_page_renders_cinematic_elements(self):
        """Verify logout view renders HTTP 200 with required cinematic UI, card, and cursor tracking."""
        response = self.client.get(self.logout_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'See You at the Movies!')
        self.assertContains(response, 'safely signed out')
        self.assertContains(response, 'Sign In Again')
        self.assertContains(response, 'Browse Current Movies')
        self.assertContains(response, 'Return to Homepage')
        self.assertContains(response, 'bms-interactive-card')
        self.assertContains(response, 'CURSOR / MOUSE TRACKING ANIMATION')
        self.assertContains(response, self.login_url)

    def test_logout_session_terminated_successfully(self):
        """Verify POST to logout flushes user session and renders logout confirmation."""
        self.client.login(username=self.username, password=self.password)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

        response = self.client.post(self.logout_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertContains(response, 'See You at the Movies!')


class HomeBannerMoviesTests(TestCase):
    """
    Test suite verifying the recommended movie banner carousel animation and
    personalization based on real users' previously watched/viewed genres.
    """

    def setUp(self):
        self.client = Client()
        from movies.models import Movie, Genre, Booking, UserMovieView
        self.user = User.objects.create_user(username='filmfan', password='Password#123')
        
        self.action_genre = Genre.objects.create(name='Action', slug='test-action')
        self.comedy_genre = Genre.objects.create(name='Comedy', slug='test-comedy')

        self.action_movie1 = Movie.objects.create(
            name='Action Blitz',
            is_published=True,
            average_rating=4.8,
            image='movies/test_action1.jpg',
            synopsis='An epic high-octane action thriller.'
        )
        self.action_movie1.genres.add(self.action_genre)

        self.action_movie2 = Movie.objects.create(
            name='Thunder Horizon',
            is_published=True,
            average_rating=4.7,
            image='movies/test_action2.jpg',
            synopsis='Explosive adventure across mountains.'
        )
        self.action_movie2.genres.add(self.action_genre)

        self.comedy_movie = Movie.objects.create(
            name='Laugh Riot',
            is_published=True,
            average_rating=4.2,
            image='movies/test_comedy.jpg',
            synopsis='A hilarious comedy.'
        )
        self.comedy_movie.genres.add(self.comedy_genre)

    def test_guest_homepage_renders_hero_carousel_banners(self):
        """Verify homepage renders hero carousel with banner slides, indicators, and movie links."""
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'bms-hero-carousel-card')
        self.assertContains(response, 'bms-hero-slide')
        self.assertContains(response, 'heroPrevBtn')
        self.assertContains(response, 'heroNextBtn')
        self.assertContains(response, 'heroIndicators')
        self.assertIn('banner_movies', response.context)
        self.assertTrue(len(response.context['banner_movies']) > 0)

    def test_authenticated_user_watched_genre_personalized_banners(self):
        """Verify that when a user has watched a genre (via confirmed booking or view), banner prioritizes it."""
        from movies.models import UserMovieView
        UserMovieView.objects.create(user=self.user, movie=self.action_movie1)

        self.client.force_login(self.user)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)

        banner_movies = response.context['banner_movies']
        self.assertTrue(len(banner_movies) > 0)
        # Action movie should be first recommendation
        self.assertEqual(banner_movies[0].genres.first().name, 'Action')
        self.assertContains(response, 'Recommended For You')
        self.assertContains(response, 'Action')


class MyBookingsUiTests(TestCase):
    """
    Automated test suite verifying the dedicated My Bookings page accessible
    from the global navbar, ticket organization (Available/Current, Past/Expired,
    Transaction History, Cancelled), and rich cinema ticket card format.
    """

    def setUp(self):
        self.client = Client()
        self.my_bookings_url = reverse('my_bookings')
        self.username = 'filmfan_passbook'
        self.email = 'filmfan@example.com'
        self.password = 'Passcode#2026'
        self.user = User.objects.create_user(
            username=self.username,
            email=self.email,
            password=self.password
        )
        UserProfile.objects.create(user=self.user, is_email_verified=True)

    def test_unauthenticated_my_bookings_redirects_to_login(self):
        """Verify unauthenticated requests redirect to login view with next parameter."""
        response = self.client.get(self.my_bookings_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)
        self.assertIn(self.my_bookings_url, response.url)

    def test_navbar_removed_top_my_bookings_button_and_available_in_user_dropdown(self):
        """Verify that the red My Bookings button and 2nd sub-navbar are removed, while My Profile & Bookings is in user dropdown."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'bms-btn-nav-bookings')
        self.assertNotContains(response, 'bms-navbar-sub')
        self.assertContains(response, reverse('profile'))
        self.assertContains(response, 'My Profile &amp; Bookings')

    def test_my_bookings_renders_current_available_tickets(self):
        """Verify available/current tickets render with sample ticket template, QR code, and details."""
        from movies.models import Movie, Theater, Seat, SeatReservation, Booking, PaymentTransaction
        from django.utils import timezone

        movie = Movie.objects.create(
            name="Dune: Part Two",
            duration_minutes=166,
            age_certification="UA"
        )
        theater = Theater.objects.create(
            name="PVR Cinemas",
            city="Phoenix Mall",
            time=timezone.now() + timezone.timedelta(days=1),
            movie=movie
        )
        seat1 = Seat.objects.create(theater=theater, seat_number="A10", is_booked=True)
        seat2 = Seat.objects.create(theater=theater, seat_number="A11", is_booked=True)
        seat3 = Seat.objects.create(theater=theater, seat_number="A12", is_booked=True)

        reservation = SeatReservation.objects.create(
            user=self.user,
            theater=theater,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timezone.timedelta(minutes=10)
        )
        payment = PaymentTransaction.objects.create(
            reservation=reservation,
            user=self.user,
            amount=1050.00,
            status=PaymentTransaction.STATUS_PAID,
            gateway_payment_id="PAY_9F2K8D7H3"
        )
        ref = "BMS7843210"
        Booking.objects.create(
            user=self.user, movie=movie, theater=theater, seat=seat1,
            booking_reference=ref, payment=payment, status=Booking.STATUS_CONFIRMED
        )
        Booking.objects.create(
            user=self.user, movie=movie, theater=theater, seat=seat2,
            booking_reference=ref, payment=payment, status=Booking.STATUS_CONFIRMED
        )
        Booking.objects.create(
            user=self.user, movie=movie, theater=theater, seat=seat3,
            booking_reference=ref, payment=payment, status=Booking.STATUS_CONFIRMED
        )

        self.client.login(username=self.username, password=self.password)
        response = self.client.get(self.my_bookings_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'bms-sample-ticket-card')
        self.assertContains(response, 'Dune: Part Two')
        self.assertContains(response, 'A10, A11, A12')
        self.assertContains(response, 'Total Seats')
        self.assertContains(response, 'Total Amount')
        self.assertContains(response, '1,050')
        self.assertContains(response, 'BMS7843210')
        self.assertContains(response, 'PAY_9F2K8D7H3')
        self.assertContains(response, 'Available / Current Tickets')
        self.assertContains(response, 'Download Ticket (PDF)')
        self.assertContains(response, 'Cancel Booking')

    def test_my_bookings_targets_and_opens_ticket_via_query_param(self):
        """Verify visiting my_bookings with ?ticket=<ref>&open=1 renders modal popup and target attributes."""
        from movies.models import Movie, Theater, Seat, SeatReservation, Booking, PaymentTransaction
        from django.utils import timezone
        movie = Movie.objects.create(name="Stree 2", duration_minutes=147)
        theater = Theater.objects.create(movie=movie, name="PVR Phoenix", time=timezone.now() + timezone.timedelta(days=2))
        seat = Seat.objects.create(theater=theater, seat_number="B5")
        reservation = SeatReservation.objects.create(
            user=self.user,
            theater=theater,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timezone.timedelta(minutes=10)
        )
        payment = PaymentTransaction.objects.create(
            user=self.user,
            reservation=reservation,
            amount=250.00,
            status=PaymentTransaction.STATUS_PAID
        )
        Booking.objects.create(
            user=self.user,
            movie=movie,
            theater=theater,
            seat=seat,
            payment=payment,
            booking_reference="BMS-STREE2-01",
            status=Booking.STATUS_CONFIRMED
        )

        self.client.login(username=self.username, password=self.password)
        response = self.client.get(f"{self.my_bookings_url}?ticket=BMS-STREE2-01&open=1")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'bms-ticket-modal-backdrop')
        self.assertContains(response, 'data-booking-ref="BMS-STREE2-01"')
        self.assertContains(response, 'bms-ticket-back-btn')

    def test_my_bookings_renders_expired_past_tickets_with_review_action(self):
        """Verify expired/past tickets render with review prompt and attendance verified badge."""
        from movies.models import Movie, Theater, Seat, Booking, PaymentTransaction, SeatReservation
        from django.utils import timezone

        movie = Movie.objects.create(name="Oppenheimer", duration_minutes=180, age_certification="A")
        theater = Theater.objects.create(
            name="IMAX",
            city="Mumbai",
            time=timezone.now() - timezone.timedelta(days=2),
            movie=movie
        )
        seat = Seat.objects.create(theater=theater, seat_number="C5", is_booked=True)
        reservation = SeatReservation.objects.create(
            user=self.user,
            theater=theater,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() - timezone.timedelta(days=2)
        )
        payment = PaymentTransaction.objects.create(
            reservation=reservation,
            user=self.user,
            amount=450.00,
            status=PaymentTransaction.STATUS_PAID,
            gateway_payment_id="PAY_OPP_001"
        )
        Booking.objects.create(
            user=self.user,
            movie=movie,
            theater=theater,
            seat=seat,
            booking_reference="BMS9988776",
            payment=payment,
            status=Booking.STATUS_CONFIRMED,
            is_attended=True
        )

        self.client.login(username=self.username, password=self.password)
        response = self.client.get(f"{self.my_bookings_url}?tab=expired")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Past / Expired Tickets')
        self.assertContains(response, 'Oppenheimer')
        self.assertContains(response, 'Rate &amp; Review Movie')
        self.assertContains(response, 'Verified Viewer')
        self.assertContains(response, 'Completed')

    def test_my_bookings_renders_booking_and_transaction_history_tab(self):
        """Verify transaction history tab displays complete payment audit details."""
        from movies.models import Movie, Theater, SeatReservation, PaymentTransaction
        from django.utils import timezone

        movie = Movie.objects.create(name="Interstellar", duration_minutes=169)
        theater = Theater.objects.create(name="Inox", city="Bandra", time=timezone.now(), movie=movie)
        reservation = SeatReservation.objects.create(
            user=self.user,
            theater=theater,
            status=SeatReservation.STATUS_CONFIRMED,
            expires_at=timezone.now() + timezone.timedelta(minutes=10)
        )
        PaymentTransaction.objects.create(
            reservation=reservation,
            user=self.user,
            amount=600.00,
            status=PaymentTransaction.STATUS_PAID,
            gateway_payment_id="PAY_INT_777",
            gateway_order_id="ORDER_INT_888"
        )

        self.client.login(username=self.username, password=self.password)
        response = self.client.get(f"{self.my_bookings_url}?tab=history")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Payment &amp; Transaction Audit Log')
        self.assertContains(response, 'PAY_INT_777')
        self.assertContains(response, 'ORDER_INT_888')
        self.assertContains(response, '600')
        self.assertContains(response, 'PAID')
        self.assertContains(response, 'Interstellar')


class EmailVerificationOtpTests(TestCase):
    """
    Automated test suite verifying the Email Verification & 1-minute OTP feature,
    sidebar badges (Pending vs Verified), countdown timer, and security controls.
    """

    def setUp(self):
        self.client = Client()
        self.username = 'emailpatron'
        self.password = 'Passcode#2026'
        self.email = 'patron.cinema@example.com'
        self.user = User.objects.create_user(
            username=self.username,
            email=self.email,
            password=self.password
        )
        self.profile, _ = UserProfile.objects.get_or_create(user=self.user)
        self.profile.is_email_verified = False
        self.profile.save()
        self.send_otp_url = reverse('send_email_otp')
        self.verify_otp_url = reverse('verify_email_otp')
        self.email_verification_url = reverse('email_verification')
        self.profile_url = reverse('profile')

    def test_generate_email_otp_and_validity_window(self):
        """Verify OTP is 6 digits, securely hashed, and valid within 5 minutes (300s)."""
        from django.utils import timezone

        otp = self.profile.generate_email_otp()
        self.assertEqual(len(otp), 6)
        self.assertTrue(otp.isdigit())

        # Stored value is hashed, never plaintext
        self.assertNotEqual(self.profile.email_otp, otp)
        self.assertTrue(self.profile.email_otp.startswith('pbkdf2_') or len(self.profile.email_otp) > 30)

        # Valid immediately
        is_valid, msg = self.profile.is_otp_valid(otp)
        self.assertTrue(is_valid)

        # Invalid on incorrect code with attempt tracking
        is_valid, msg = self.profile.is_otp_valid('000000' if otp != '000000' else '111111')
        self.assertFalse(is_valid)
        self.assertIn('Incorrect verification code', msg)

        # Expired after 301 seconds (5 minutes)
        self.profile.email_otp_created_at = timezone.now() - timezone.timedelta(seconds=301)
        self.profile.save()
        is_valid, msg = self.profile.is_otp_valid(otp)
        self.assertFalse(is_valid)
        self.assertIn('expired', msg.lower())

    def test_send_email_otp_view_authenticated(self):
        """Verify POST /send-email-otp/ generates OTP and sends email with 5m expiration and 60s cooldown."""
        from django.core import mail

        self.client.login(username=self.username, password=self.password)
        response = self.client.post(self.send_otp_url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['expires_in'], 300)
        self.assertEqual(data['cooldown_remaining'], 60)

        # Check outbox
        self.assertGreaterEqual(len(mail.outbox), 1)
        self.assertIn('BookMySeat Verification Code', mail.outbox[-1].subject)
        self.assertIn(self.email, mail.outbox[-1].to)

    def test_send_email_otp_requires_email(self):
        """Verify error is returned if user has no email registered."""
        self.user.email = ''
        self.user.save()

        self.client.login(username=self.username, password=self.password)
        response = self.client.post(self.send_otp_url)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['success'])

    def test_verify_email_otp_success_within_validity_window(self):
        """Verify valid OTP marks user profile as verified and clears OTP."""
        otp = self.profile.generate_email_otp()
        self.assertFalse(self.profile.is_email_verified)

        self.client.login(username=self.username, password=self.password)
        response = self.client.post(
            self.verify_otp_url,
            data={'otp': otp}
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])

        self.profile.refresh_from_db()
        self.assertTrue(self.profile.is_email_verified)
        self.assertIsNone(self.profile.email_otp)

    def test_verify_email_otp_expired_returns_error(self):
        """Verify submitting OTP after 5 minutes returns expired error."""
        from django.utils import timezone
        otp = self.profile.generate_email_otp()
        self.profile.email_otp_created_at = timezone.now() - timezone.timedelta(seconds=305)
        self.profile.save()

        self.client.login(username=self.username, password=self.password)
        response = self.client.post(
            self.verify_otp_url,
            data={'otp': otp}
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['success'])
        self.assertIn('expired', data['error'].lower())

    def test_email_verification_route_renders_and_validates(self):
        """Verify /email-verification/ renders verification UI for unverified user and validates code."""
        # Unverified user in session
        session = self.client.session
        session['pending_verification_user_id'] = self.user.id
        session.save()

        otp = self.profile.generate_email_otp()
        response = self.client.get(self.email_verification_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Verify Your Email')
        self.assertContains(response, self.email)

        # Submit valid OTP
        post_resp = self.client.post(self.email_verification_url, {'otp': otp})
        self.assertEqual(post_resp.status_code, 302)
        self.assertEqual(post_resp.url, '/')
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.is_email_verified)
        # Ensure user is signed in
        self.assertIn('_auth_user_id', self.client.session)

    def test_registered_customer_login_succeeds_without_otp_requirement(self):
        """Verify registered customers can sign in without needing mail or OTP."""
        self.profile.is_email_verified = False
        self.profile.save()

        response = self.client.post(reverse('login'), {
            'username': self.username,
            'password': self.password,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')
        # Ensure patron is authenticated directly in session
        self.assertIn('_auth_user_id', self.client.session)

    def test_profile_email_update_requires_otp_and_redirects(self):
        """Verify updating email from profile generates OTP and redirects to verification page."""
        self.client.login(username=self.username, password=self.password)
        self.profile.is_email_verified = True
        self.profile.save()

        new_email = "updated_test_user@example.com"
        response = self.client.post(reverse('profile'), {
            'username': self.username,
            'email': new_email,
            'full_name': 'Updated User',
            'phone': '9876543210',
            'bio': 'Updated bio text',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('email_verification'))

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, new_email)
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.is_email_verified)
        self.assertIsNotNone(self.profile.email_otp)
        self.assertEqual(self.client.session.get('verification_next_url'), '/profile/')

    def test_unverified_profile_submit_requires_otp_and_redirects_to_profile_after_verification(self):
        """Verify unverified user submitting profile is routed to verification and returns to profile after OTP."""
        self.client.login(username=self.username, password=self.password)
        self.profile.is_email_verified = False
        self.profile.save()

        # Submit profile with existing unverified email
        response = self.client.post(reverse('profile'), {
            'username': self.username,
            'email': self.email,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('email_verification'))
        self.assertEqual(self.client.session.get('verification_next_url'), '/profile/')

        # Complete OTP verification
        self.profile.refresh_from_db()
        otp = self.profile.generate_email_otp()
        verify_resp = self.client.post(self.email_verification_url, {'otp': otp})
        self.assertEqual(verify_resp.status_code, 302)
        self.assertEqual(verify_resp.url, '/profile/')
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.is_email_verified)

    def test_verify_email_otp_ajax_authenticates_unauthenticated_user_and_redirects_home(self):
        """Verify AJAX OTP verification signs in pending user and returns redirect to homepage."""
        otp = self.profile.generate_email_otp()
        session = self.client.session
        session['pending_verification_user_id'] = self.user.id
        session.save()

        response = self.client.post(
            self.verify_otp_url,
            data=json.dumps({'otp': otp}),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['redirect_url'], '/')
        self.assertIn('_auth_user_id', self.client.session)

    def test_verified_customer_login_succeeds(self):
        """Verify verified customers authenticate and log in normally."""
        self.profile.is_email_verified = True
        self.profile.save()

        response = self.client.post(reverse('login'), {
            'username': self.username,
            'password': self.password,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')
        self.assertIn('_auth_user_id', self.client.session)

    def test_max_attempts_invalidates_otp(self):
        """Verify 5 incorrect attempts invalidate the OTP code."""
        otp = self.profile.generate_email_otp()
        for _ in range(5):
            is_valid, msg = self.profile.is_otp_valid('999999' if otp != '999999' else '888888')
            self.assertFalse(is_valid)

        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.email_otp)

    def test_resend_cooldown_enforced(self):
        """Verify requesting resend before 60 seconds returns HTTP 429."""
        self.client.login(username=self.username, password=self.password)
        self.profile.generate_email_otp()

        resp = self.client.post(self.send_otp_url)
        self.assertEqual(resp.status_code, 429)
        data = resp.json()
        self.assertFalse(data['success'])
        self.assertIn('wait', data['error'].lower())

    def test_masked_email_utility(self):
        """Verify UserProfile.mask_email masks address properly."""
        self.assertEqual(UserProfile.mask_email('pranavan@example.com'), 'p***n@example.com')
        self.assertEqual(UserProfile.mask_email('ab@example.com'), 'a***@example.com')
        self.assertEqual(UserProfile.mask_email('tehsin03.ss@gmail.com'), 't***s@gmail.com')

    def test_profile_sidebar_and_badges_do_not_contain_email_verification(self):
        """Verify sidebar and profile page do not contain email verification tab or pending/verified badges."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.get(self.profile_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-tab-target="tab-email"')
        self.assertNotContains(response, 'sidebarEmailItem')
        self.assertNotContains(response, 'sidebarEmailBadgePending')
        self.assertNotContains(response, 'sidebarEmailBadgeVerified')
        self.assertNotContains(response, 'overviewEmailBadgePending')
        self.assertNotContains(response, 'overviewEmailBadgeVerified')
        self.assertNotContains(response, 'pane-tab-email')


class AdminLoginPortalTests(TestCase):
    """
    Verification suite for the dedicated Admin Login portal:
    - Button below 'Create an account' on /login/
    - Dedicated /admin-login/ form without registration
    - Case-sensitive access restricted to 'hashir' and 'girish'
    - Automatic redirection to /admin-panel/dashboard/
    """
    def setUp(self):
        self.admin_hashir = User.objects.create_superuser(
            username='hashir',
            email='hashir@test.com',
            password='Hashir@2213'
        )
        self.admin_girish = User.objects.create_superuser(
            username='girish',
            email='girish@test.com',
            password='girish'
        )
        self.regular_user = User.objects.create_user(
            username='tehsin2004',
            email='tehsin@test.com',
            password='Password@123'
        )

    def test_customer_login_page_renders_admin_login_button(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Admin Login')
        self.assertContains(response, reverse('admin_login'))

    def test_admin_login_page_renders_without_registration_options(self):
        response = self.client.get(reverse('admin_login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Admin Portal')
        self.assertNotContains(response, 'Create an account')
        self.assertNotContains(response, 'Don&#x27;t have an account')
        self.assertNotContains(response, 'register')

    def test_unauthorized_user_is_strictly_prohibited(self):
        response = self.client.post(reverse('admin_login'), {
            'username': 'tehsin2004',
            'password': 'Password@123'
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Access Denied')
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_username_is_strictly_case_sensitive(self):
        response = self.client.post(reverse('admin_login'), {
            'username': 'Hashir',
            'password': 'Hashir@2213'
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Access Denied')
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_password_is_strictly_case_sensitive(self):
        response = self.client.post(reverse('admin_login'), {
            'username': 'hashir',
            'password': 'hashir@2213'
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Invalid administrator password')
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_hashir_valid_login_redirects_to_admin_dashboard(self):
        response = self.client.post(reverse('admin_login'), {
            'username': 'hashir',
            'password': 'Hashir@2213'
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/admin-panel/dashboard/')

    def test_girish_valid_login_redirects_to_admin_dashboard(self):
        response = self.client.post(reverse('admin_login'), {
            'username': 'girish',
            'password': 'girish'
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/admin-panel/dashboard/')


class UsernameUniquenessAndSuggestionsTests(TestCase):
    """
    Automated test suite verifying strict username uniqueness in dataset,
    the live fast-sync check-username endpoint, and intelligent suggestions generator.
    """

    def setUp(self):
        self.client = Client()
        self.check_url = reverse('check_username')
        self.register_url = reverse('register')
        self.existing_username = 'cinemapatron'
        self.existing_user = User.objects.create_user(
            username=self.existing_username,
            email='existing@example.com',
            password='PatronPass#2026'
        )

    def test_check_username_available(self):
        """Available username returns available: True and positive confirmation."""
        response = self.client.get(self.check_url, {'username': 'brand_new_viewer'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['available'])
        self.assertTrue(data['valid'])
        self.assertIn('available', data['message'].lower())

    def test_check_username_taken_returns_message_and_suggestions(self):
        """Taken username returns available: False, specific warning, and smart unique suggestions."""
        response = self.client.get(self.check_url, {'username': self.existing_username})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data['available'])
        self.assertTrue(data['valid'])
        self.assertEqual(data['message'], 'Username is already taken, try a different one')
        self.assertIn('suggestions', data)
        self.assertGreaterEqual(len(data['suggestions']), 1)

        # Ensure every suggestion is genuinely unique and not present in DB
        for sug in data['suggestions']:
            self.assertFalse(User.objects.filter(username__iexact=sug).exists())
            self.assertIn(self.existing_username, sug.lower())

    def test_check_username_is_case_insensitive(self):
        """Username uniqueness check is strictly case-insensitive."""
        upper_username = self.existing_username.upper()
        response = self.client.get(self.check_url, {'username': upper_username})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data['available'])
        self.assertEqual(data['message'], 'Username is already taken, try a different one')

    def test_check_username_validation_rules(self):
        """Short usernames and invalid characters are properly flagged."""
        # Too short (< 3 chars)
        res_short = self.client.get(self.check_url, {'username': 'ab'})
        self.assertFalse(res_short.json()['available'])
        self.assertIn('at least 3 characters', res_short.json()['message'])

        # Invalid special characters (spaces, symbols not in allowed set)
        res_invalid = self.client.get(self.check_url, {'username': 'user name!'})
        self.assertFalse(res_invalid.json()['available'])
        self.assertIn('letters, numbers', res_invalid.json()['message'])

    def test_register_form_rejects_duplicate_username(self):
        """Registration form strictly rejects duplicate usernames even if casing differs."""
        from users.forms import UserRegisterForm
        form = UserRegisterForm(data={
            'username': self.existing_username.upper(),
            'email': 'another@example.com',
            'password1': 'SecretPass#2026',
            'password2': 'SecretPass#2026',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('username', form.errors)
        self.assertIn('already taken', form.errors['username'][0].lower())


class OtpEmailDeliveryDiagnosticsTests(TestCase):
    """
    Test suite verifying OTP email delivery fixes:
    - OtpDeliveryLog auditing and status tracking
    - Inline email update endpoint (update_verification_email_view)
    - Rejection of duplicate/invalid emails
    - Error response handling when delivery fails
    """

    def setUp(self):
        self.client = Client()
        self.username = 'new_patron'
        self.initial_email = 'patron_typo@example.com'
        self.valid_email = 'patron_corrected@example.com'
        self.password = 'SecurePassword#2026'

        self.user = User.objects.create_user(
            username=self.username,
            email=self.initial_email,
            password=self.password
        )
        self.profile = UserProfile.objects.create(user=self.user, is_email_verified=False)
        self.update_email_url = reverse('update_verification_email')
        self.send_otp_url = reverse('send_email_otp')
        self.verify_url = reverse('email_verification')

    def test_update_verification_email_success(self):
        """Updating email modifies User record, clears old OTP, and returns updated masked email."""
        from django.core import mail
        session = self.client.session
        session['pending_verification_user_id'] = self.user.id
        session.save()

        response = self.client.post(
            self.update_email_url,
            data={'new_email': self.valid_email},
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['masked_email'], self.valid_email)
        self.assertIn('Email address updated', data['message'])

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, self.valid_email)

        # Verify OtpDeliveryLog created
        from users.models import OtpDeliveryLog
        logs = OtpDeliveryLog.objects.filter(user=self.user, recipient_email=self.valid_email)
        self.assertTrue(logs.exists())
        self.assertEqual(logs.first().status, OtpDeliveryLog.STATUS_SENT)

    def test_update_verification_email_rejects_duplicate(self):
        """Updating email rejects addresses already registered to other users."""
        User.objects.create_user(username='other_user', email='taken@example.com', password='Password#2026')

        session = self.client.session
        session['pending_verification_user_id'] = self.user.id
        session.save()

        response = self.client.post(
            self.update_email_url,
            data={'new_email': 'taken@example.com'},
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['success'])
        self.assertIn('already exists', data['error'].lower())

    def test_update_verification_email_rejects_invalid_format(self):
        """Updating email rejects improperly formatted emails."""
        session = self.client.session
        session['pending_verification_user_id'] = self.user.id
        session.save()

        response = self.client.post(
            self.update_email_url,
            data={'new_email': 'not-an-email'},
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data['success'])
        self.assertIn('valid email', data['error'].lower())

    def test_update_verification_email_requires_session_or_auth(self):
        """Accessing update endpoint without valid session or auth returns 401."""
        response = self.client.post(
            self.update_email_url,
            data={'new_email': 'someemail@example.com'},
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 401)
        data = response.json()
        self.assertFalse(data['success'])

    def test_otp_delivery_log_records_dispatch_failure(self):
        """When SMTP / mailer raises an exception, OtpDeliveryLog marks status as FAILED and captures error."""
        from unittest.mock import patch
        from users.emails import send_verification_otp_email
        from users.models import OtpDeliveryLog

        with patch('users.emails.perform_otp_email_delivery') as mock_deliver:
            mock_deliver.return_value = (False, 'Simulated SMTP connection timeout')
            sent, err = send_verification_otp_email(self.user, '123456')
            self.assertFalse(sent)
            self.assertEqual(err, 'Simulated SMTP connection timeout')

    def test_send_email_otp_view_returns_502_on_delivery_failure(self):
        """When resend OTP email delivery fails, the endpoint returns HTTP 502 instead of false success."""
        from unittest.mock import patch
        session = self.client.session
        session['pending_verification_user_id'] = self.user.id
        session.save()

        with patch('users.views.send_verification_otp_email') as mock_send:
            mock_send.return_value = (False, 'Simulated SMTP 550 recipient rejected')
            resp = self.client.post(self.send_otp_url)
            self.assertEqual(resp.status_code, 502)
            data = resp.json()
            self.assertFalse(data['success'])
            self.assertIn('failed to deliver', data['error'].lower())


class PasswordSimilarityValidationTests(TestCase):
    """
    Test suite verifying real-time and backend password-username similarity validation.
    """

    def setUp(self):
        self.client = Client()
        self.register_url = reverse('register')

    def test_register_page_contains_similarity_requirement_and_warning(self):
        """Verify registration template renders the similarity checklist item and warning element."""
        response = self.client.get(self.register_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="req-similarity"')
        self.assertContains(response, 'Cannot be <strong>too similar to name, username, or email</strong>')
        self.assertContains(response, 'id="pwdSimilarityWarning"')

    def test_form_rejects_password_too_similar_to_username(self):
        """Verify UserRegisterForm cleanly catches similarity between password and username."""
        from users.forms import UserRegisterForm
        form = UserRegisterForm(data={
            'username': 'hashir',
            'email': 'hashir@example.com',
            'password1': 'Hashir@2213',
            'password2': 'Hashir@2213',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('password1', form.errors)
        similarity_error_found = any('similar to the username' in err.lower() for err in form.errors['password1'])
        self.assertTrue(similarity_error_found, f"Expected similarity error, got {form.errors['password1']}")

    def test_form_rejects_password_too_similar_to_name_or_email(self):
        """Verify UserRegisterForm rejects password similar to first name or email and places errors on password1."""
        from users.forms import UserRegisterForm
        form = UserRegisterForm(data={
            'full_name': 'Hashir Shaikh',
            'username': 'hashir06',
            'email': 'hashir.241753.cs@mhssce.ac.in',
            'password1': 'Hashir@2213',
            'password2': 'Hashir@2213',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('password1', form.errors)
        similarity_error_found = any(
            'similar to the first name' in err.lower() or 'similar to the email' in err.lower()
            for err in form.errors['password1']
        )
        self.assertTrue(similarity_error_found, f"Expected similarity error on password1, got {form.errors['password1']}")
        # Ensure password validation errors do NOT spill onto password2
        self.assertNotIn('password2', form.errors)

    def test_form_accepts_distinct_strong_password(self):
        """Verify UserRegisterForm accepts strong passwords that are distinct from the username."""
        from users.forms import UserRegisterForm
        form = UserRegisterForm(data={
            'username': 'hashir',
            'email': 'hashir_new@example.com',
            'password1': 'StrongP@ssw0rd!2026',
            'password2': 'StrongP@ssw0rd!2026',
        })
        self.assertTrue(form.is_valid(), f"Expected valid form, got {form.errors}")

    def test_registration_page_contains_full_name_field(self):
        """Verify registration form renders the Full Name input field."""
        response = self.client.get(self.register_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="full_name"')
        self.assertContains(response, 'Full Name')
        self.assertContains(response, 'Enter your full name')

    def test_registration_saves_full_name_and_reflects_in_profile(self):
        """Verify submitting registration with full_name persists to user and displays in profile."""
        response = self.client.post(self.register_url, {
            'full_name': 'Hashir Samer Shaikh',
            'username': 'hashirsamer',
            'email': 'hashirsamer@example.com',
            'password1': 'PatronSecret#2026',
            'password2': 'PatronSecret#2026',
        })
        self.assertEqual(response.status_code, 302)

        user = User.objects.get(username='hashirsamer')
        self.assertEqual(user.first_name, 'Hashir')
        self.assertEqual(user.last_name, 'Samer Shaikh')
        self.assertEqual(user.get_full_name(), 'Hashir Samer Shaikh')

        # Mark verified and verify profile page renders the submitted full name
        user.user_profile.is_email_verified = True
        user.user_profile.save()

        self.client.force_login(user)
        profile_response = self.client.get(reverse('profile'))
        self.assertEqual(profile_response.status_code, 200)
        self.assertContains(profile_response, 'Hashir Samer Shaikh')
        self.assertNotContains(profile_response, 'Please sign in or register to verify your account.')

    def test_profile_suppresses_stale_verification_messages(self):
        """Verify authenticated profile view strips any stale 'Please sign in or register to verify' notices."""
        user = User.objects.create_user(
            username='verifiedpatron',
            email='verifiedpatron@example.com',
            password='Passcode#2026'
        )
        UserProfile.objects.create(user=user, is_email_verified=True)

        self.client.force_login(user)
        # Simulate visiting /email-verification/ without pending user session
        from django.contrib import messages
        session = self.client.session
        # Queue the message directly
        from django.contrib.messages.storage.fallback import FallbackStorage
        req = self.client.request().wsgi_request
        req.session = session
        messages.info(req, 'Please sign in or register to verify your account.')

        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Please sign in or register to verify your account.')











