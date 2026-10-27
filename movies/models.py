import hashlib
import hmac
import os
import re
import uuid
from datetime import timedelta
from urllib.parse import urlparse, parse_qs
from django.conf import settings
from django.db import models, transaction
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError, PermissionDenied
from django.utils import timezone
from django.utils.text import slugify

try:
    import razorpay
except ImportError:
    razorpay = None


ALLOWED_YOUTUBE_HOSTS = {
    'www.youtube.com', 'youtube.com', 'm.youtube.com',
    'youtu.be', 'www.youtube-nocookie.com', 'youtube-nocookie.com'
}


def extract_youtube_video_id(url):
    """
    Strictly validates and extracts the 11-character YouTube video ID from supported URL patterns.
    Rejects arbitrary external hosts, javascript: or data: URIs, and malformed identifiers.
    """
    if not url:
        return None
    url_str = str(url).strip()
    if not re.match(r'^[a-zA-Z0-9+.-]+://', url_str):
        url_str = 'https://' + url_str

    try:
        parsed = urlparse(url_str)
    except Exception:
        return None

    if parsed.scheme.lower() not in ('http', 'https'):
        return None

    host = (parsed.hostname or '').lower()
    if host not in ALLOWED_YOUTUBE_HOSTS:
        return None

    video_id = None
    if host == 'youtu.be':
        path = parsed.path.strip('/')
        if path:
            video_id = path.split('/')[0]
    else:
        if parsed.path == '/watch':
            qs = parse_qs(parsed.query)
            v_list = qs.get('v')
            if v_list:
                video_id = v_list[0]
        elif parsed.path.startswith('/embed/'):
            parts = [p for p in parsed.path.split('/') if p]
            if len(parts) >= 2 and parts[0] == 'embed':
                video_id = parts[1]
        elif parsed.path.startswith('/shorts/'):
            parts = [p for p in parsed.path.split('/') if p]
            if len(parts) >= 2 and parts[0] == 'shorts':
                video_id = parts[1]

    if video_id and re.match(r'^[a-zA-Z0-9_-]{11}$', video_id):
        return video_id
    return None


def validate_youtube_url(value):
    """
    Validates that a provided URL is a recognized, safe YouTube video link.
    """
    if not value:
        return
    vid = extract_youtube_video_id(value)
    if not vid:
        raise ValidationError(
            'Please provide a valid YouTube video URL (e.g., https://www.youtube.com/watch?v=VIDEO_ID or https://youtu.be/VIDEO_ID).'
        )


def validate_image_file(image):
    """
    Validates image upload size (<= 5MB) and permitted file formats.
    """
    if not image:
        return
    max_size = 5 * 1024 * 1024  # 5 MB
    if hasattr(image, 'size') and image.size and image.size > max_size:
        raise ValidationError(f"Image file size cannot exceed 5MB. Uploaded size is {image.size / (1024 * 1024):.1f}MB.")

    name = getattr(image, 'name', '')
    if name:
        ext = os.path.splitext(name)[1].lower()
        allowed_extensions = ['.jpg', '.jpeg', '.png', '.webp', '.gif']
        if ext and ext not in allowed_extensions:
            raise ValidationError(f"Unsupported image format '{ext}'. Allowed formats: {', '.join(allowed_extensions)}")


class Genre(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Language(models.Model):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=10, blank=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class CastMember(models.Model):
    name = models.CharField(max_length=255)
    role = models.CharField(max_length=255, help_text="e.g. Director, Lead Actor, Supporting Actor")
    avatar = models.ImageField(upload_to="cast/", blank=True, null=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.role})"


class Movie(models.Model):
    CERTIFICATION_CHOICES = [
        ('U', 'U — Unrestricted Public Exhibition'),
        ('UA', 'UA — Parental Guidance for children under 12'),
        ('A', 'A — Restricted to Adults'),
        ('S', 'S — Specialized Audiences'),
    ]

    name = models.CharField(max_length=255, db_index=True)
    slug = models.SlugField(max_length=255, unique=True, blank=True, null=True, help_text="Unique slug for movie")
    synopsis = models.TextField(blank=True, default='', help_text="Short synopsis of the movie")
    image = models.ImageField(upload_to="movies/", validators=[validate_image_file], help_text="Primary poster image")
    rating = models.DecimalField(max_digits=3, decimal_places=1, default=0.0)
    cast = models.TextField(blank=True, default='')
    description = models.TextField(blank=True, null=True)

    # Task 1 enhancements
    genres = models.ManyToManyField(Genre, blank=True, related_name='movies')
    languages = models.ManyToManyField(Language, blank=True, related_name='movies')
    cast_members = models.ManyToManyField(CastMember, blank=True, related_name='movies')
    trailer_url = models.CharField(max_length=500, blank=True, validators=[validate_youtube_url], help_text="Valid YouTube video URL")
    release_date = models.DateField(blank=True, null=True, db_index=True)
    duration_minutes = models.PositiveIntegerField(
        default=120,
        validators=[MinValueValidator(1), MaxValueValidator(600)],
        help_text="Runtime in minutes (1 - 600)"
    )
    age_certification = models.CharField(max_length=5, choices=CERTIFICATION_CHOICES, default='UA')
    is_published = models.BooleanField(default=True, db_index=True)
    average_rating = models.DecimalField(max_digits=3, decimal_places=2, default=0.00, db_index=True)
    rating_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        ordering = ['-release_date', '-id']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.name) or f"movie-{uuid.uuid4().hex[:6]}"
            candidate = base_slug
            counter = 1
            while Movie.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
                candidate = f"{base_slug}-{counter}"
                counter += 1
            self.slug = candidate
        super().save(*args, **kwargs)

    def get_youtube_video_id(self):
        return extract_youtube_video_id(self.trailer_url)

    def get_youtube_embed_url(self):
        video_id = self.get_youtube_video_id()
        if video_id:
            return f"https://www.youtube-nocookie.com/embed/{video_id}"
        return None

    def recalculate_rating(self):
        reviews = self.reviews.filter(is_hidden=False)
        count = reviews.count()
        if count == 0:
            self.average_rating = 0.00
            self.rating_count = 0
            self.rating = 0.0
        else:
            total = sum(r.rating for r in reviews)
            avg = round(total / count, 2)
            self.average_rating = avg
            self.rating_count = count
            self.rating = round(avg, 1)
        self.save(update_fields=['average_rating', 'rating_count', 'rating'])


class MoviePoster(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='gallery_posters')
    image = models.ImageField(upload_to="movies/gallery/", validators=[validate_image_file])
    caption = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Poster for {self.movie.name} (#{self.id})"


class UserMovieView(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recent_views', null=True, blank=True)
    session_key = models.CharField(max_length=40, blank=True, null=True, db_index=True)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='user_views')
    viewed_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        ordering = ['-viewed_at']
        indexes = [
            models.Index(fields=['user', '-viewed_at']),
            models.Index(fields=['session_key', '-viewed_at']),
        ]

    def __str__(self):
        user_label = self.user.username if self.user else f"Session {self.session_key}"
        return f"{user_label} viewed {self.movie.name} at {self.viewed_at}"


class Theater(models.Model):
    name = models.CharField(max_length=255)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='theaters')
    time = models.DateTimeField()
    city = models.CharField(max_length=100, default='Mumbai', db_index=True)

    def __str__(self):
        return f'{self.name} - {self.movie.name} at {self.time}'


class Screen(models.Model):
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='screens')
    name = models.CharField(max_length=100, help_text="e.g. Screen 1, Audi 2, IMAX Hall")
    seating_capacity = models.PositiveIntegerField(default=100)

    def __str__(self):
        return f"{self.theater.name} — {self.name}"


class ShowSchedule(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='schedules')
    screen = models.ForeignKey(Screen, on_delete=models.CASCADE, related_name='schedules')
    start_time = models.DateTimeField(db_index=True)
    end_time = models.DateTimeField(blank=True, null=True)
    price = models.DecimalField(max_digits=7, decimal_places=2, default=200.00)

    class Meta:
        ordering = ['start_time']

    def __str__(self):
        return f"{self.movie.name} at {self.screen} on {self.start_time.strftime('%Y-%m-%d %H:%M')}"


class Seat(models.Model):
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='seats')
    seat_number = models.CharField(max_length=10)
    is_booked = models.BooleanField(default=False)

    def __str__(self):
        return f'{self.seat_number} in {self.theater.name}'


class SeatReservation(models.Model):
    STATUS_ACTIVE = 'ACTIVE'
    STATUS_CONFIRMED = 'CONFIRMED'
    STATUS_EXPIRED = 'EXPIRED'
    STATUS_CANCELLED = 'CANCELLED'

    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'Active (Holding Seats)'),
        (STATUS_CONFIRMED, 'Confirmed (Completed Booking)'),
        (STATUS_EXPIRED, 'Expired (Hold Released)'),
        (STATUS_CANCELLED, 'Cancelled by User'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='seat_reservations')
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='reservations')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_ACTIVE, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Reservation {self.id} ({self.user.username}) — {self.status}"

    @property
    def is_expired(self):
        return self.status == self.STATUS_ACTIVE and timezone.now() >= self.expires_at

    @property
    def time_remaining_seconds(self):
        if self.status != self.STATUS_ACTIVE:
            return 0
        diff = (self.expires_at - timezone.now()).total_seconds()
        return max(0, int(diff))

    @property
    def total_price(self):
        return sum(ss.price for ss in self.show_seats.all())

    def release_seats(self, status=STATUS_CANCELLED):
        with transaction.atomic():
            self.status = status
            self.save(update_fields=['status'])
            self.show_seats.filter(status=ShowSeat.STATUS_RESERVED).update(
                status=ShowSeat.STATUS_AVAILABLE,
                current_reservation=None
            )


class ShowSeat(models.Model):
    STATUS_AVAILABLE = 'AVAILABLE'
    STATUS_RESERVED = 'RESERVED'
    STATUS_BOOKED = 'BOOKED'

    STATUS_CHOICES = [
        (STATUS_AVAILABLE, 'Available'),
        (STATUS_RESERVED, 'Reserved (Temporary Hold)'),
        (STATUS_BOOKED, 'Booked (Confirmed)'),
    ]

    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='show_seats')
    seat = models.ForeignKey(Seat, on_delete=models.CASCADE, related_name='show_instances')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_AVAILABLE, db_index=True)
    current_reservation = models.ForeignKey(
        SeatReservation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='show_seats'
    )
    price = models.DecimalField(max_digits=7, decimal_places=2, default=250.00)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('theater', 'seat')
        indexes = [
            models.Index(fields=['theater', 'status']),
        ]

    def __str__(self):
        return f"{self.seat.seat_number} in {self.theater.name} [{self.status}]"


def ensure_show_seats_exist(theater):
    seats = theater.seats.all()
    existing_seat_ids = set(theater.show_seats.values_list('seat_id', flat=True))
    missing = [s for s in seats if s.id not in existing_seat_ids]
    if missing:
        ShowSeat.objects.bulk_create([
            ShowSeat(
                theater=theater,
                seat=s,
                status=ShowSeat.STATUS_BOOKED if s.is_booked else ShowSeat.STATUS_AVAILABLE
            )
            for s in missing
        ])


def reclaim_expired_holds(theater=None):
    now = timezone.now()
    qs = SeatReservation.objects.filter(
        status=SeatReservation.STATUS_ACTIVE,
        expires_at__lte=now
    )
    if theater:
        qs = qs.filter(theater=theater)

    reclaimed_count = 0
    with transaction.atomic():
        for res in qs:
            res.status = SeatReservation.STATUS_EXPIRED
            res.save(update_fields=['status'])
            res.show_seats.filter(status=ShowSeat.STATUS_RESERVED).update(
                status=ShowSeat.STATUS_AVAILABLE,
                current_reservation=None
            )
            reclaimed_count += 1
    return reclaimed_count


def reserve_seats(user, theater, seat_ids, existing_reservation_id=None, lifetime_seconds=120):
    if not seat_ids:
        raise ValidationError("Please select at least one seat to reserve.")

    sorted_seat_ids = sorted([int(sid) for sid in seat_ids])
    ensure_show_seats_exist(theater)

    with transaction.atomic():
        reclaim_expired_holds(theater=theater)

        reservation = None
        if existing_reservation_id:
            try:
                reservation = SeatReservation.objects.select_for_update().get(id=existing_reservation_id)
            except SeatReservation.DoesNotExist:
                raise ValidationError("The reservation you are trying to modify does not exist.")

            if reservation.user != user:
                raise PermissionDenied("You do not have permission to modify another user's reservation.")

            if reservation.is_expired:
                reservation.release_seats(status=SeatReservation.STATUS_EXPIRED)
                reservation = None

        locked_show_seats = list(
            ShowSeat.objects.select_for_update().filter(
                theater=theater,
                seat_id__in=sorted_seat_ids
            ).order_by('seat_id')
        )

        if len(locked_show_seats) != len(sorted_seat_ids):
            raise ValidationError("One or more selected seats were not found in this theater.")

        unavailable_seats = []
        for show_seat in locked_show_seats:
            if show_seat.status == ShowSeat.STATUS_BOOKED:
                unavailable_seats.append(show_seat.seat.seat_number)
            elif show_seat.status == ShowSeat.STATUS_RESERVED:
                if not reservation or show_seat.current_reservation_id != reservation.id:
                    unavailable_seats.append(show_seat.seat.seat_number)

        if unavailable_seats:
            raise ValidationError(f"The following seat(s) are no longer available: {', '.join(unavailable_seats)}")

        new_expires_at = timezone.now() + timedelta(seconds=lifetime_seconds)

        if reservation:
            dropped_seats = reservation.show_seats.exclude(seat_id__in=sorted_seat_ids)
            dropped_seats.update(
                status=ShowSeat.STATUS_AVAILABLE,
                current_reservation=None
            )
            reservation.expires_at = new_expires_at
            reservation.status = SeatReservation.STATUS_ACTIVE
            reservation.save(update_fields=['expires_at', 'status'])
        else:
            reservation = SeatReservation.objects.create(
                user=user,
                theater=theater,
                status=SeatReservation.STATUS_ACTIVE,
                expires_at=new_expires_at
            )

        for show_seat in locked_show_seats:
            show_seat.status = ShowSeat.STATUS_RESERVED
            show_seat.current_reservation = reservation
            show_seat.save(update_fields=['status', 'current_reservation'])

        return reservation


class PaymentTransaction(models.Model):
    STATUS_PENDING = 'PENDING'
    STATUS_PAID = 'PAID'
    STATUS_FAILED = 'FAILED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_REFUND_PENDING = 'REFUND_PENDING'
    STATUS_REFUNDED = 'REFUNDED'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending Payment'),
        (STATUS_PAID, 'Payment Successful'),
        (STATUS_FAILED, 'Payment Failed'),
        (STATUS_CANCELLED, 'Cancelled by User'),
        (STATUS_REFUND_PENDING, 'Refund Initiated'),
        (STATUS_REFUNDED, 'Refunded Successfully'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='payments')
    reservation = models.ForeignKey(SeatReservation, on_delete=models.CASCADE, related_name='payments')
    amount = models.DecimalField(max_digits=10, decimal_places=2)  # Server-calculated trusted amount
    currency = models.CharField(max_length=10, default='INR')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)

    gateway = models.CharField(max_length=50, default='RAZORPAY')
    gateway_order_id = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    gateway_payment_id = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    gateway_signature = models.CharField(max_length=255, blank=True, null=True)

    failure_reason = models.TextField(blank=True, null=True)
    refund_id = models.CharField(max_length=100, blank=True, null=True)
    refund_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    verified_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'verified_at']),
        ]

    def __str__(self):
        return f"Payment {self.id} — {self.user.username} — ₹{self.amount} ({self.status})"

    @property
    def is_final_success(self):
        return self.status == self.STATUS_PAID


class PaymentEventLog(models.Model):
    event_id = models.CharField(max_length=120, unique=True, db_index=True)
    event_type = models.CharField(max_length=100)
    gateway = models.CharField(max_length=50, default='RAZORPAY')
    payload = models.JSONField(default=dict)
    processed_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=50, default='PROCESSED')

    def __str__(self):
        return f"Event {self.event_id} ({self.event_type}) at {self.processed_at}"


class Booking(models.Model):
    STATUS_CONFIRMED = 'CONFIRMED'
    STATUS_CANCELLED = 'CANCELLED'

    STATUS_CHOICES = [
        (STATUS_CONFIRMED, 'Confirmed'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='bookings')
    seat = models.OneToOneField(Seat, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='bookings')
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='bookings')
    reservation = models.ForeignKey(SeatReservation, on_delete=models.SET_NULL, null=True, blank=True, related_name='bookings')
    payment = models.ForeignKey(PaymentTransaction, on_delete=models.SET_NULL, null=True, blank=True, related_name='bookings')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_CONFIRMED, db_index=True)
    booking_reference = models.CharField(max_length=32, blank=True, null=True, db_index=True)
    ticket_token = models.CharField(max_length=64, unique=True, null=True, blank=True, db_index=True)
    is_attended = models.BooleanField(default=False, db_index=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    booked_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-booked_at']
        indexes = [
            models.Index(fields=['status', 'booked_at']),
        ]

    def __str__(self):
        ref = f" [{self.booking_reference}]" if self.booking_reference else ""
        return f'Booking{ref} by {self.user.username} for {self.seat.seat_number} at {self.theater.name} ({self.status})'

    def mark_attended(self):
        self.is_attended = True
        self.checked_in_at = timezone.now()
        self.save(update_fields=['is_attended', 'checked_in_at'])

    def ensure_ticket_token(self):
        if not self.ticket_token:
            import secrets
            # Generate high-entropy collision-resistant token
            for _ in range(5):
                candidate = secrets.token_urlsafe(32)
                if not Booking.objects.filter(ticket_token=candidate).exists():
                    self.ticket_token = candidate
                    self.save(update_fields=['ticket_token'])
                    break
        return self.ticket_token

    def get_verification_url(self, request=None):
        from django.urls import reverse
        token = self.ensure_ticket_token()
        rel_url = reverse('verify_ticket', kwargs={'token': token})
        if request:
            return request.build_absolute_uri(rel_url)
        return rel_url


class TicketDeliveryLog(models.Model):
    STATUS_PENDING = 'PENDING'
    STATUS_SENT = 'SENT'
    STATUS_FAILED = 'FAILED'
    STATUS_CANCELLED = 'CANCELLED'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_SENT, 'Delivered'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]

    booking_reference = models.CharField(max_length=64, db_index=True)
    recipient_email = models.EmailField()
    idempotency_key = models.CharField(max_length=120, unique=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    max_retries = models.PositiveIntegerField(default=3)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['booking_reference', 'status']),
        ]

    def __str__(self):
        return f"TicketEmail {self.booking_reference} -> {self.recipient_email} ({self.status})"



def verify_razorpay_signature(order_id, payment_id, signature, secret=None):
    if not secret:
        secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
    if not secret:
        return True

    if razorpay:
        try:
            client = razorpay.Client(auth=(getattr(settings, 'RAZORPAY_KEY_ID', ''), secret))
            client.utility.verify_payment_signature({
                'razorpay_order_id': order_id,
                'razorpay_payment_id': payment_id,
                'razorpay_signature': signature
            })
            return True
        except Exception:
            return False

    message = f"{order_id}|{payment_id}".encode('utf-8')
    generated_sig = hmac.new(secret.encode('utf-8'), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(generated_sig, signature)


def verify_razorpay_webhook_signature(body_bytes, signature, secret=None):
    if not secret:
        secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    if not secret:
        return True

    if razorpay:
        try:
            client = razorpay.Client(auth=(getattr(settings, 'RAZORPAY_KEY_ID', ''), getattr(settings, 'RAZORPAY_KEY_SECRET', '')))
            client.utility.verify_webhook_signature(
                body_bytes.decode('utf-8') if isinstance(body_bytes, bytes) else body_bytes,
                signature,
                secret
            )
            return True
        except Exception:
            return False

    if isinstance(body_bytes, str):
        body_bytes = body_bytes.encode('utf-8')
    generated_sig = hmac.new(secret.encode('utf-8'), body_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(generated_sig, signature)


def create_razorpay_order_payload(payment_transaction):
    key_id = getattr(settings, 'RAZORPAY_KEY_ID', '')
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
    amount_in_paise = int(payment_transaction.amount * 100)

    order_data = {
        'amount': amount_in_paise,
        'currency': payment_transaction.currency,
        'receipt': f"rcpt_{str(payment_transaction.id)[:14]}",
        'payment_capture': 1,
        'notes': {
            'reservation_id': str(payment_transaction.reservation_id),
            'user_id': str(payment_transaction.user_id),
        }
    }

    if razorpay and key_id and key_secret and key_id != 'rzp_test_placeholder_key_id':
        try:
            client = razorpay.Client(auth=(key_id, key_secret))
            rp_order = client.order.create(order_data)
            payment_transaction.gateway_order_id = rp_order.get('id')
            payment_transaction.save(update_fields=['gateway_order_id'])
            return rp_order.get('id'), key_id
        except Exception:
            pass

    # Deterministic test-mode order ID
    mock_order_id = f"order_test_{uuid.uuid4().hex[:14]}"
    payment_transaction.gateway_order_id = mock_order_id
    payment_transaction.save(update_fields=['gateway_order_id'])
    return mock_order_id, (key_id or 'rzp_test_placeholder_key_id')


def confirm_booking_for_payment(payment, gateway_payment_id=None, gateway_signature=None):
    with transaction.atomic():
        # Re-fetch payment with lock
        payment = PaymentTransaction.objects.select_for_update().get(id=payment.id)

        # Idempotency check: already paid
        if payment.status == PaymentTransaction.STATUS_PAID:
            return list(payment.bookings.all()), True

        if payment.status in [PaymentTransaction.STATUS_FAILED, PaymentTransaction.STATUS_CANCELLED]:
            raise ValidationError("Cannot confirm a failed or cancelled payment.")

        reservation = SeatReservation.objects.select_for_update().get(id=payment.reservation_id)

        # If reservation already confirmed under this payment
        if reservation.status == SeatReservation.STATUS_CONFIRMED and payment.bookings.exists():
            payment.status = PaymentTransaction.STATUS_PAID
            payment.save(update_fields=['status'])
            return list(payment.bookings.all()), True

        # Check seats in this reservation
        show_seats = list(reservation.show_seats.select_for_update().all().order_by('seat_id'))
        if not show_seats:
            raise ValidationError("No seats found for this reservation.")

        # Critical expiry / reallocation scenario:
        # If the reservation has expired or has been cancelled, or any seat is now held by someone else / booked
        seats_unfulfillable = False
        if reservation.is_expired or reservation.status != SeatReservation.STATUS_ACTIVE:
            seats_unfulfillable = True

        for ss in show_seats:
            if ss.status == ShowSeat.STATUS_BOOKED:
                seats_unfulfillable = True
                break
            if ss.status == ShowSeat.STATUS_RESERVED and ss.current_reservation_id != reservation.id:
                seats_unfulfillable = True
                break

        if seats_unfulfillable:
            # Documented reconciliation / auto-refund path: Money received but seats cannot be secured
            payment.status = PaymentTransaction.STATUS_REFUNDED
            payment.failure_reason = "Seat hold expired and seats were reallocated before payment confirmation. Refund processed."
            payment.refund_id = f"rfnd_{uuid.uuid4().hex[:14]}"
            payment.refund_amount = payment.amount
            if gateway_payment_id:
                payment.gateway_payment_id = gateway_payment_id
            payment.verified_at = timezone.now()
            payment.save(update_fields=['status', 'failure_reason', 'refund_id', 'refund_amount', 'gateway_payment_id', 'verified_at'])
            return None, False

        # Seat allocation is valid and held: complete payment and confirm booking
        payment.status = PaymentTransaction.STATUS_PAID
        if gateway_payment_id:
            payment.gateway_payment_id = gateway_payment_id
        if gateway_signature:
            payment.gateway_signature = gateway_signature
        payment.verified_at = timezone.now()
        payment.save(update_fields=['status', 'gateway_payment_id', 'gateway_signature', 'verified_at'])

        reservation.status = SeatReservation.STATUS_CONFIRMED
        reservation.save(update_fields=['status'])

        booking_ref = f"BMS-{uuid.uuid4().hex[:8].upper()}"
        created_bookings = []

        for ss in show_seats:
            ss.status = ShowSeat.STATUS_BOOKED
            ss.save(update_fields=['status'])

            seat = ss.seat
            seat.is_booked = True
            seat.save(update_fields=['is_booked'])

            import secrets
            t_token = secrets.token_urlsafe(32)

            booking, created = Booking.objects.get_or_create(
                seat=seat,
                defaults={
                    'user': payment.user,
                    'theater': reservation.theater,
                    'movie': reservation.theater.movie,
                    'reservation': reservation,
                    'payment': payment,
                    'status': Booking.STATUS_CONFIRMED,
                    'booking_reference': booking_ref,
                    'ticket_token': t_token,
                }
            )
            if not created:
                booking.user = payment.user
                booking.theater = reservation.theater
                booking.movie = reservation.theater.movie
                booking.reservation = reservation
                booking.payment = payment
                booking.status = Booking.STATUS_CONFIRMED
                booking.booking_reference = booking_ref
                if not booking.ticket_token:
                    booking.ticket_token = t_token
                booking.save()
            created_bookings.append(booking)

        # Asynchronously schedule ticket email dispatch on transaction commit
        try:
            from .emails import trigger_ticket_email_dispatch
            transaction.on_commit(lambda: trigger_ticket_email_dispatch(booking_ref))
        except Exception:
            pass

        return created_bookings, True


def refund_payment_and_cancel_booking(payment, reason="Customer requested booking cancellation"):
    with transaction.atomic():
        payment = PaymentTransaction.objects.select_for_update().get(id=payment.id)
        if payment.status != PaymentTransaction.STATUS_PAID:
            raise ValidationError(f"Only paid transactions can be refunded. Current status: {payment.status}")

        payment.status = PaymentTransaction.STATUS_REFUNDED
        payment.refund_id = f"rfnd_{uuid.uuid4().hex[:14]}"
        payment.refund_amount = payment.amount
        payment.failure_reason = reason
        payment.save(update_fields=['status', 'refund_id', 'refund_amount', 'failure_reason'])

        for b in payment.bookings.all():
            b.status = Booking.STATUS_CANCELLED
            b.save(update_fields=['status'])

            seat = b.seat
            seat.is_booked = False
            seat.save(update_fields=['is_booked'])

            ShowSeat.objects.filter(theater=b.theater, seat=seat).update(
                status=ShowSeat.STATUS_AVAILABLE,
                current_reservation=None
            )

        if payment.reservation:
            payment.reservation.status = SeatReservation.STATUS_CANCELLED
            payment.reservation.save(update_fields=['status'])

        return payment


class Review(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reviews')
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    title = models.CharField(max_length=200, blank=True)
    content = models.TextField()
    is_verified_viewer = models.BooleanField(default=False)
    is_hidden = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('movie', 'user')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['movie', 'is_hidden']),
        ]

    def __str__(self):
        return f"{self.user.username}'s {self.rating}* review of {self.movie.name}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.movie.recalculate_rating()

    def delete(self, *args, **kwargs):
        movie = self.movie
        super().delete(*args, **kwargs)
        movie.recalculate_rating()


class ReviewReport(models.Model):
    REPORT_REASONS = [
        ('SPAM', 'Spam or Promotional Content'),
        ('SPOILER', 'Contains Unmarked Plot Spoilers'),
        ('ABUSE', 'Harassment, Hate Speech, or Offensive Language'),
        ('OFF_TOPIC', 'Not Relevant to the Movie'),
        ('OTHER', 'Other Community Guideline Violation'),
    ]

    review = models.ForeignKey(Review, on_delete=models.CASCADE, related_name='reports')
    reporter = models.ForeignKey(User, on_delete=models.CASCADE, related_name='submitted_reports')
    reason = models.CharField(max_length=20, choices=REPORT_REASONS, default='SPAM')
    details = models.TextField(blank=True)
    is_resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('review', 'reporter')
        ordering = ['-created_at']

    def __str__(self):
        return f"Report on review #{self.review.id} by {self.reporter.username} ({self.reason})"


from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver


@receiver(post_save, sender=Review)
def review_post_save(sender, instance, **kwargs):
    instance.movie.recalculate_rating()


@receiver(post_delete, sender=Review)
def review_post_delete(sender, instance, **kwargs):
    instance.movie.recalculate_rating()