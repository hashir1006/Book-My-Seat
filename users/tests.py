from django.test import TestCase, Client
from django.contrib.auth.models import User
from django.urls import reverse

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
        """Verify valid registration creates user and redirects to profile."""
        response = self.client.post(self.register_url, {
            'username': 'newvipmember',
            'email': 'vip@example.com',
            'password1': 'SecretPass#2026',
            'password2': 'SecretPass#2026',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('profile'))
        self.assertTrue(User.objects.filter(username='newvipmember').exists())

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
            'email': 'updated@example.com',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.profile_url)
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, 'hashir_updated')
        self.assertEqual(self.user.email, 'updated@example.com')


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



