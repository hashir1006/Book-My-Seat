from django.db import models
from django.contrib.auth.models import User

class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='user_profile')
    avatar = models.CharField(max_length=50, default='fas fa-user-astronaut')
    phone = models.CharField(max_length=20, blank=True)
    bio = models.CharField(max_length=255, blank=True)
    notify_bookings = models.BooleanField(default=True)
    notify_reminders = models.BooleanField(default=True)
    notify_offers = models.BooleanField(default=False)
    favorite_movies = models.ManyToManyField('movies.Movie', blank=True, related_name='favorited_by_profiles')
    is_email_verified = models.BooleanField(default=False)
    email_otp = models.CharField(max_length=255, blank=True, null=True)
    email_otp_created_at = models.DateTimeField(null=True, blank=True)
    email_otp_attempts = models.PositiveSmallIntegerField(default=0)
    email_otp_cooldown_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def generate_email_otp(self):
        """
        Generates a cryptographically secure 6-digit OTP, stores its salted hash,
        resets failed attempts to 0, sets 60-second resend cooldown and 5-minute validity.
        Returns the plaintext OTP once for email dispatch only (never persisted in plain text).
        """
        import secrets
        import datetime
        from django.utils import timezone
        from django.contrib.auth.hashers import make_password

        otp = f"{secrets.randbelow(900000) + 100000}"
        now = timezone.now()

        self.email_otp = make_password(otp)
        self.email_otp_created_at = now
        self.email_otp_attempts = 0
        self.email_otp_cooldown_until = now + datetime.timedelta(seconds=60)
        self.save(update_fields=[
            'email_otp',
            'email_otp_created_at',
            'email_otp_attempts',
            'email_otp_cooldown_until',
            'updated_at'
        ])
        return otp

    def is_otp_valid(self, submitted_otp):
        """
        Validates submitted 6-digit OTP against:
        - Existence of active OTP
        - Max 5 failed attempts limit
        - 5-minute (300 seconds) expiration window
        - Cryptographic password hasher check
        Tracks attempts and locks if exceeded.
        """
        from django.utils import timezone
        from django.contrib.auth.hashers import check_password

        if not self.email_otp or not self.email_otp_created_at:
            return False, "No active verification code found. Please request a new code."

        if self.email_otp_attempts >= 5:
            self.email_otp = None
            self.save(update_fields=['email_otp', 'updated_at'])
            return False, "Too many failed attempts. This code has been invalidated for security. Please request a new code."

        elapsed = (timezone.now() - self.email_otp_created_at).total_seconds()
        if elapsed > 300:
            self.email_otp = None
            self.save(update_fields=['email_otp', 'updated_at'])
            return False, "Verification code has expired. Codes are valid for 5 minutes only."

        clean_otp = str(submitted_otp or '').strip()
        if not clean_otp.isdigit() or len(clean_otp) != 6:
            self.email_otp_attempts += 1
            self.save(update_fields=['email_otp_attempts', 'updated_at'])
            remaining = max(0, 5 - self.email_otp_attempts)
            return False, f"Invalid code format. Enter a 6-digit number. {remaining} attempt{'s' if remaining != 1 else ''} left."

        if not check_password(clean_otp, self.email_otp):
            self.email_otp_attempts += 1
            self.save(update_fields=['email_otp_attempts', 'updated_at'])
            remaining = max(0, 5 - self.email_otp_attempts)
            if remaining == 0:
                self.email_otp = None
                self.save(update_fields=['email_otp', 'updated_at'])
                return False, "Too many failed attempts. This code has been invalidated for security. Please request a new code."
            return False, f"Incorrect verification code. {remaining} attempt{'s' if remaining != 1 else ''} remaining."

        return True, "Valid"

    def mark_email_verified(self):
        """
        Marks email as verified, clears OTP data (single-use), and resets attempts.
        """
        self.is_email_verified = True
        self.email_otp = None
        self.email_otp_created_at = None
        self.email_otp_attempts = 0
        self.email_otp_cooldown_until = None
        self.save(update_fields=[
            'is_email_verified',
            'email_otp',
            'email_otp_created_at',
            'email_otp_attempts',
            'email_otp_cooldown_until',
            'updated_at'
        ])

    @property
    def resend_cooldown_remaining(self):
        from django.utils import timezone
        if not self.email_otp_cooldown_until:
            return 0
        remaining = (self.email_otp_cooldown_until - timezone.now()).total_seconds()
        return max(0, int(remaining))

    @property
    def otp_remaining_seconds(self):
        from django.utils import timezone
        if not self.email_otp_created_at:
            return 0
        elapsed = (timezone.now() - self.email_otp_created_at).total_seconds()
        remaining = max(0, int(300 - elapsed))
        return remaining

    @staticmethod
    def mask_email(email):
        if not email or '@' not in email:
            return email or ''
        name, domain = email.split('@', 1)
        if len(name) <= 2:
            masked_name = name[0] + '***'
        else:
            masked_name = name[0] + '***' + name[-1]
        return f"{masked_name}@{domain}"

    def __str__(self):
        return f"Profile of {self.user.username}"

    @property
    def completion_percentage(self):
        score = 40  # base username & active account
        if self.user.email:
            score += 20
        if self.phone or self.bio:
            score += 15
        if self.avatar and self.avatar != 'fas fa-user':
            score += 15
        if self.favorite_movies.exists():
            score += 10
        return min(100, score)


class OtpDeliveryLog(models.Model):
    """
    Durable delivery audit log tracking OTP email transmissions, gateway responses,
    and failure diagnostics. Parallels movies.TicketDeliveryLog.
    """
    STATUS_PENDING = 'PENDING'
    STATUS_SENT = 'SENT'
    STATUS_FAILED = 'FAILED'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending Dispatch'),
        (STATUS_SENT, 'Delivered to Brevo SMTP Gateway'),
        (STATUS_FAILED, 'Delivery Failed'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='otp_delivery_logs')
    recipient_email = models.EmailField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    error_message = models.TextField(blank=True, null=True)
    attempts = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['recipient_email', 'status']),
        ]

    def __str__(self):
        return f"OTP to {self.recipient_email} [{self.status}]"
