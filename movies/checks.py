"""
movies/checks.py
System checks for validating SMTP email configuration and absolute site URL settings.
"""

from django.core.checks import Error, Warning, register, Tags
from django.conf import settings


@register(Tags.compatibility)
def check_smtp_email_configuration(app_configs, **kwargs):
    """
    Validates email backend and Brevo SMTP settings safely without exposing credentials.
    Does not crash Django startup during local development when credentials are missing.
    """
    errors = []
    backend = getattr(settings, 'EMAIL_BACKEND', '')
    is_debug = getattr(settings, 'DEBUG', True)

    # 1. Check Console Backend in Production
    if 'console.EmailBackend' in backend:
        if not is_debug:
            errors.append(
                Error(
                    "Production environment is configured with ConsoleEmailBackend. "
                    "Transactional ticket confirmation emails will not be delivered to customers.",
                    hint="Set EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend and configure Brevo SMTP credentials.",
                    id="movies.E001"
                )
            )
        return errors

    # 2. Check SMTP Backend Configuration
    if 'smtp.EmailBackend' in backend:
        host = getattr(settings, 'EMAIL_HOST', '')
        port = getattr(settings, 'EMAIL_PORT', None)
        use_tls = getattr(settings, 'EMAIL_USE_TLS', False)
        use_ssl = getattr(settings, 'EMAIL_USE_SSL', False)
        user = getattr(settings, 'EMAIL_HOST_USER', '')
        password = getattr(settings, 'EMAIL_HOST_PASSWORD', '')

        # Host check
        if not host:
            errors.append(
                Error(
                    "EMAIL_HOST is not configured.",
                    hint="Set EMAIL_HOST=smtp-relay.brevo.com in your environment or .env file.",
                    id="movies.E002"
                )
            )

        # Port validation
        if not isinstance(port, int) or port < 1 or port > 65535:
            errors.append(
                Error(
                    f"EMAIL_PORT '{port}' is invalid. Must be an integer between 1 and 65535.",
                    hint="Use port 587 (STARTTLS) or 465 (SSL) for Brevo SMTP.",
                    id="movies.E003"
                )
            )

        # TLS / SSL compatibility
        if use_tls and use_ssl:
            errors.append(
                Error(
                    "EMAIL_USE_TLS and EMAIL_USE_SSL are mutually exclusive. Both cannot be True.",
                    hint="For Brevo on port 587, set EMAIL_USE_TLS=True and EMAIL_USE_SSL=False.",
                    id="movies.E004"
                )
            )

        # Brevo port/security compatibility recommendations
        if host == 'smtp-relay.brevo.com':
            if port == 587 and not use_tls:
                errors.append(
                    Warning(
                        "Brevo SMTP on port 587 recommends STARTTLS (EMAIL_USE_TLS=True).",
                        hint="Set EMAIL_USE_TLS=True and EMAIL_USE_SSL=False.",
                        id="movies.W001"
                    )
                )
            elif port == 465 and not use_ssl:
                errors.append(
                    Warning(
                        "Brevo SMTP on port 465 recommends SSL (EMAIL_USE_SSL=True).",
                        hint="Set EMAIL_USE_SSL=True and EMAIL_USE_TLS=False.",
                        id="movies.W002"
                    )
                )

        # Authentication credentials presence (NEVER printing secrets)
        is_user_placeholder = not user or 'placeholder' in user.lower() or user == 'your_brevo_smtp_login_email@example.com'
        is_pass_placeholder = not password or 'placeholder' in password.lower()

        if is_user_placeholder or is_pass_placeholder:
            msg = "Brevo SMTP credentials (EMAIL_HOST_USER and/or EMAIL_HOST_PASSWORD) are not configured."
            hint = "Populate EMAIL_HOST_USER and EMAIL_HOST_PASSWORD with your Brevo SMTP credentials in .env."
            if not is_debug:
                errors.append(Error(msg, hint=hint, id="movies.E005"))
            else:
                errors.append(Warning(msg, hint=hint, id="movies.W003"))

    # 3. Check SITE_URL Configuration for Absolute URLs
    site_url = getattr(settings, 'SITE_URL', '').strip()
    if not site_url:
        if not is_debug:
            errors.append(
                Warning(
                    "SITE_URL is not set in production. "
                    "QR codes and transactional email links generated headless will default to relative paths.",
                    hint="Set SITE_URL=https://yourdomain.com in environment variables.",
                    id="movies.W004"
                )
            )
    elif not (site_url.startswith('http://') or site_url.startswith('https://')):
        errors.append(
            Warning(
                f"SITE_URL '{site_url}' does not start with 'http://' or 'https://'.",
                hint="Ensure SITE_URL includes scheme, e.g., 'http://127.0.0.1:8000' or 'https://bookmyseat.example.com'.",
                id="movies.W005"
            )
        )

    return errors
