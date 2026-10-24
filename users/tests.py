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
