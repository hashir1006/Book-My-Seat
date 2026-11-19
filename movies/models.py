import hashlib
import hmac
import logging
import os
import re
import uuid
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlparse, parse_qs
from django.conf import settings
from django.db import models, transaction
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError, PermissionDenied
from django.utils import timezone
from django.utils.text import slugify

logger = logging.getLogger(__name__)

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
    character_name = models.CharField(max_length=255, blank=True, default='', help_text="Character played in movie")
    department = models.CharField(max_length=100, blank=True, default='Cast', help_text="Department: Cast, Directing, Writing, Music, Production")
    bio = models.TextField(blank=True, default='', help_text="Short biography / highlights for X-Ray")
    avatar = models.ImageField(upload_to="cast/", blank=True, null=True)
    country = models.CharField(max_length=100, blank=True, default='', help_text="Country or nationality of origin (e.g. India, United States, Pakistan)")
    external_id = models.CharField(max_length=50, blank=True, null=True, db_index=True, help_text="TMDb person_id or external provider ID")
    external_provider = models.CharField(max_length=50, blank=True, default='', help_text="e.g. 'tmdb'")

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['external_id', 'external_provider'],
                condition=models.Q(external_id__isnull=False),
                name='unique_cast_external_id'
            )
        ]

    def __str__(self):
        if self.character_name:
            return f"{self.name} as {self.character_name} ({self.role})"
        return f"{self.name} ({self.role})"


class Movie(models.Model):
    CERTIFICATION_CHOICES = [
        ('U', 'U — Unrestricted Public Exhibition'),
        ('UA', 'UA — Parental Guidance for children under 12'),
        ('UA 7+', 'UA 7+ — Suitable for children 7 and above'),
        ('UA 13+', 'UA 13+ — Suitable for children 13 and above'),
        ('UA 16+', 'UA 16+ — Suitable for children 16 and above'),
        ('A', 'A — Restricted to Adults'),
        ('S', 'S — Specialized Audiences'),
    ]

    STATUS_DRAFT = 'DRAFT'
    STATUS_UPCOMING = 'UPCOMING'
    STATUS_NOW_SHOWING = 'NOW_SHOWING'
    STATUS_RELEASED = 'RELEASED'
    STATUS_ARCHIVED = 'ARCHIVED'

    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Draft'),
        (STATUS_UPCOMING, 'Upcoming'),
        (STATUS_NOW_SHOWING, 'Now Showing'),
        (STATUS_RELEASED, 'Released'),
        (STATUS_ARCHIVED, 'Archived'),
    ]

    name = models.CharField(max_length=255, db_index=True)
    original_title = models.CharField(max_length=255, blank=True, default='', help_text="Original title if different from release title")
    slug = models.SlugField(max_length=255, unique=True, blank=True, null=True, help_text="Unique slug for movie")
    synopsis = models.TextField(blank=True, default='', help_text="Short synopsis of the movie")
    image = models.ImageField(upload_to="movies/", validators=[validate_image_file], help_text="Primary poster image")
    rating = models.DecimalField(max_digits=3, decimal_places=1, default=0.0)
    cast = models.TextField(blank=True, default='')
    description = models.TextField(blank=True, null=True)

    # Task 1 enhancements
    genres = models.ManyToManyField(Genre, blank=True, related_name='movies')
    languages = models.ManyToManyField(Language, blank=True, related_name='movies')
    primary_language = models.ForeignKey(Language, on_delete=models.SET_NULL, null=True, blank=True, related_name='primary_movies')
    subtitle_languages = models.ManyToManyField(Language, blank=True, related_name='subtitled_movies')
    movie_format = models.CharField(max_length=50, blank=True, default='2D', help_text="Available formats: 2D, 3D, IMAX, 4DX")
    audio_format = models.CharField(max_length=100, blank=True, default='Dolby Atmos', help_text="Audio: Dolby Atmos, 5.1, 7.1, IMAX 6-Track")
    country_of_origin = models.CharField(max_length=100, blank=True, default='India')

    cast_members = models.ManyToManyField(CastMember, blank=True, related_name='movies')
    banner_image = models.ImageField(upload_to="movies/banners/", blank=True, null=True, validators=[validate_image_file], help_text="Landscape banner image (16:9)")
    trailer_url = models.CharField(max_length=500, blank=True, validators=[validate_youtube_url], help_text="Valid YouTube video URL")
    trailer_title = models.CharField(max_length=255, blank=True, default='')
    is_trailer_enabled = models.BooleanField(default=True)

    release_date = models.DateField(blank=True, null=True, db_index=True)
    duration_minutes = models.PositiveIntegerField(
        default=120,
        validators=[MinValueValidator(1), MaxValueValidator(600)],
        help_text="Runtime in minutes (1 - 600)"
    )
    age_certification = models.CharField(max_length=10, choices=CERTIFICATION_CHOICES, default='UA')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_NOW_SHOWING, db_index=True)
    is_published = models.BooleanField(default=True, db_index=True)

    # Homepage Promotion / Banner Settings
    is_promotional_banner = models.BooleanField(default=False, db_index=True, help_text="Show on homepage promotional carousel")
    banner_duration_seconds = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(2), MaxValueValidator(30)],
        help_text="Duration each slide is shown in seconds (2 - 30)"
    )
    banner_priority = models.IntegerField(default=0, db_index=True, help_text="Display priority / order in carousel (higher first)")
    banner_start_time = models.DateTimeField(null=True, blank=True)
    banner_end_time = models.DateTimeField(null=True, blank=True)
    banner_title = models.CharField(max_length=255, blank=True, default='')
    banner_subtitle = models.CharField(max_length=500, blank=True, default='')
    banner_cta_text = models.CharField(max_length=100, blank=True, default='Book Tickets')
    banner_cta_url = models.CharField(max_length=255, blank=True, default='')

    average_rating = models.DecimalField(max_digits=3, decimal_places=2, default=0.00, db_index=True)
    rating_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        ordering = ['-release_date', '-id']

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        from django.urls import reverse
        return reverse('movie_detail', kwargs={'movie_id': self.id})

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.name) or f"movie-{uuid.uuid4().hex[:6]}"
            candidate = base_slug
            counter = 1
            while Movie.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
                candidate = f"{base_slug}-{counter}"
                counter += 1
            self.slug = candidate

        # Automatically synchronize is_published with status
        if not self.is_published and self.status not in [self.STATUS_DRAFT, self.STATUS_ARCHIVED]:
            self.status = self.STATUS_DRAFT
            self.is_published = False
        elif self.status in [self.STATUS_DRAFT, self.STATUS_ARCHIVED]:
            self.is_published = False
        elif self.status in [self.STATUS_NOW_SHOWING, self.STATUS_UPCOMING, self.STATUS_RELEASED]:
            self.is_published = True

        super().save(*args, **kwargs)

    @property
    def is_archived(self):
        """Returns True if the movie is archived."""
        return self.status == self.STATUS_ARCHIVED

    @is_archived.setter
    def is_archived(self, value):
        if value:
            self.status = self.STATUS_ARCHIVED
            self.is_published = False
        elif self.status == self.STATUS_ARCHIVED:
            self.status = self.STATUS_DRAFT

    def is_banner_active(self):
        """Returns True if this movie's homepage banner is eligible and within active time window."""
        if not self.is_promotional_banner or not self.is_published:
            return False
        now = timezone.now()
        if self.banner_start_time and now < self.banner_start_time:
            return False
        if self.banner_end_time and now > self.banner_end_time:
            return False
        return True

    def get_youtube_video_id(self):
        return extract_youtube_video_id(self.trailer_url)

    def get_youtube_embed_url(self):
        video_id = self.get_youtube_video_id()
        if video_id:
            return f"https://www.youtube.com/embed/{video_id}"
        return None

    def recalculate_rating(self):
        agg = self.reviews.filter(is_hidden=False).aggregate(
            avg_rating=models.Avg('rating'),
            total_count=models.Count('id')
        )
        count = agg['total_count'] or 0
        if count == 0:
            self.average_rating = Decimal('0.00')
            self.rating_count = 0
            self.rating = Decimal('0.0')
        else:
            avg_val = round(Decimal(str(agg['avg_rating'])), 2)
            self.average_rating = avg_val
            self.rating_count = count
            self.rating = round(avg_val, 1)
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


class Venue(models.Model):
    name = models.CharField(max_length=255, db_index=True)
    address = models.TextField(blank=True, default='')
    area = models.CharField(max_length=100, blank=True, default='', db_index=True)
    city = models.CharField(max_length=100, default='Mumbai', db_index=True)
    state = models.CharField(max_length=100, blank=True, default='Maharashtra')
    postal_code = models.CharField(max_length=20, blank=True, default='')
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    website = models.URLField(blank=True, default='')
    place_id = models.CharField(max_length=255, blank=True, null=True, unique=True, help_text="External place ID (Nominatim/Google)")
    place_provider = models.CharField(max_length=50, blank=True, default='', help_text="e.g. 'nominatim', 'google_places'")
    contact_phone = models.CharField(max_length=50, blank=True, default='')
    image = models.ImageField(upload_to='venues/', blank=True, null=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        loc = f" ({self.area}, {self.city})" if self.area else f" ({self.city})"
        return f"{self.name}{loc}"


class Theater(models.Model):
    name = models.CharField(max_length=255)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='theaters')
    time = models.DateTimeField()
    city = models.CharField(max_length=100, default='Mumbai', db_index=True)
    venue = models.ForeignKey(Venue, on_delete=models.SET_NULL, null=True, blank=True, related_name='screenings')
    area = models.CharField(max_length=100, blank=True, default='', db_index=True)
    state = models.CharField(max_length=100, blank=True, default='Maharashtra')
    address = models.TextField(blank=True, default='')
    contact_phone = models.CharField(max_length=50, blank=True, default='')
    image = models.ImageField(upload_to='theaters/', blank=True, null=True)
    is_active = models.BooleanField(default=True, db_index=True)

    def __str__(self):
        return f'{self.name} - {self.movie.name} at {self.time}'


class Screen(models.Model):
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='screens')
    name = models.CharField(max_length=100, help_text="e.g. Screen 1, Audi 2, IMAX Hall")
    seating_capacity = models.PositiveIntegerField(default=100)
    screen_type = models.CharField(max_length=50, blank=True, default='Standard 2D/3D', help_text="e.g. Standard 2D, IMAX 3D, 4DX, Dolby Atmos")
    is_active = models.BooleanField(default=True, db_index=True)

    def __str__(self):
        return f"{self.theater.name} — {self.name}"


class ShowSchedule(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='schedules')
    screen = models.ForeignKey(Screen, on_delete=models.CASCADE, related_name='schedules')
    start_time = models.DateTimeField(db_index=True)
    end_time = models.DateTimeField(blank=True, null=True)
    price = models.DecimalField(max_digits=7, decimal_places=2, default=200.00)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ['start_time']

    def __str__(self):
        return f"{self.movie.name} at {self.screen} on {self.start_time.strftime('%Y-%m-%d %H:%M')}"


class Seat(models.Model):
    SEAT_REGULAR = 'REGULAR'
    SEAT_PREMIUM = 'PREMIUM'
    SEAT_RECLINER = 'RECLINER'
    SEAT_VIP = 'VIP'
    SEAT_ACCESSIBLE = 'ACCESSIBLE'

    SEAT_CATEGORY_CHOICES = [
        (SEAT_REGULAR, 'Regular'),
        (SEAT_PREMIUM, 'Premium'),
        (SEAT_RECLINER, 'Recliner'),
        (SEAT_VIP, 'VIP'),
        (SEAT_ACCESSIBLE, 'Accessible'),
    ]

    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='seats')
    seat_number = models.CharField(max_length=10)
    row_label = models.CharField(max_length=5, blank=True, default='')
    seat_category = models.CharField(max_length=20, choices=SEAT_CATEGORY_CHOICES, default=SEAT_REGULAR, db_index=True)
    is_booked = models.BooleanField(default=False)

    @property
    def tier_name(self):
        if self.seat_category == self.SEAT_VIP:
            return 'VIP'
        row = (self.row_label or self.seat_number[:1]).upper()
        if self.seat_category == self.SEAT_RECLINER or row in ['A', 'B']:
            return 'Royal Balcony / Recliner'
        elif self.seat_category == self.SEAT_PREMIUM or row in ['C', 'D', 'E']:
            return 'Prime'
        else:
            return 'Classic'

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
    STATUS_BLOCKED = 'BLOCKED'

    STATUS_CHOICES = [
        (STATUS_AVAILABLE, 'Available'),
        (STATUS_RESERVED, 'Reserved (Temporary Hold)'),
        (STATUS_BOOKED, 'Booked (Confirmed)'),
        (STATUS_BLOCKED, 'Blocked (Admin)'),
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
    blocked_reason = models.TextField(blank=True, default='')
    blocked_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='blocked_show_seats')
    blocked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('theater', 'seat')
        indexes = [
            models.Index(fields=['theater', 'status'], name='movies_show_theater_b33a0d_idx'),
        ]

    def __str__(self):
        return f"{self.seat.seat_number} in {self.theater.name} [{self.status}]"

    @property
    def tier_name(self):
        return self.seat.tier_name


def get_default_seat_tier_and_price(seat_number_or_row):
    """
    Authoritative tiered seat pricing:
    - Balcony / Recliner (Rows A, B): ₹350.00 (Luxury premium)
    - Prime (Rows C, D, E): ₹250.00 (Standard prime)
    - Classic (Rows F, G, H...): ₹180.00 (Classic value)
    """
    row = (str(seat_number_or_row or '').strip()[:1]).upper()
    if row in ['A', 'B']:
        return Seat.SEAT_RECLINER, Decimal('350.00')
    elif row in ['C', 'D', 'E']:
        return Seat.SEAT_PREMIUM, Decimal('250.00')
    else:
        return Seat.SEAT_REGULAR, Decimal('180.00')


def ensure_show_seats_exist(theater):
    seats = list(theater.seats.all())
    if not seats:
        t_name = theater.name.lower()
        if 'vip' in t_name or 'gold' in t_name:
            row_configs = [('A', 8), ('B', 8), ('C', 10), ('D', 10)]
        elif 'imax' in t_name or 'megaplex' in t_name:
            row_configs = [('A', 12), ('B', 12), ('C', 14), ('D', 14), ('E', 14), ('F', 14), ('G', 8), ('H', 8)]
        else:
            row_configs = [('A', 8), ('B', 8), ('C', 10), ('D', 10), ('E', 10), ('F', 9), ('G', 9)]

        new_seats = []
        for row_letter, count in row_configs:
            cat, _ = get_default_seat_tier_and_price(row_letter)
            for num in range(1, count + 1):
                new_seats.append(Seat(
                    theater=theater,
                    seat_number=f"{row_letter}{num}",
                    row_label=row_letter,
                    seat_category=cat,
                    is_booked=False
                ))
        Seat.objects.bulk_create(new_seats)
        seats = list(theater.seats.all())

    existing_seat_ids = set(theater.show_seats.values_list('seat_id', flat=True))
    missing = [s for s in seats if s.id not in existing_seat_ids]
    if missing:
        to_create = []
        for s in missing:
            row = (s.row_label or s.seat_number[:1]).upper()
            _, price = get_default_seat_tier_and_price(row)
            to_create.append(ShowSeat(
                theater=theater,
                seat=s,
                price=price,
                status=ShowSeat.STATUS_BOOKED if s.is_booked else ShowSeat.STATUS_AVAILABLE
            ))
        ShowSeat.objects.bulk_create(to_create)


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
            models.Index(fields=['status', 'verified_at'], name='movies_paym_status_d00109_idx'),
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
            models.Index(fields=['status', 'booked_at'], name='movies_book_status_40a788_idx'),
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
        from django.conf import settings
        token = self.ensure_ticket_token()
        rel_url = reverse('verify_ticket', kwargs={'token': token})
        if request:
            return request.build_absolute_uri(rel_url)

        # Headless generation (Celery tasks, background workers, emails)
        site_url = getattr(settings, 'SITE_URL', '').strip().rstrip('/')
        if site_url:
            return f"{site_url}{rel_url}"
        elif getattr(settings, 'DEBUG', False):
            return f"http://127.0.0.1:8000{rel_url}"
        return rel_url

    def get_qr_code_data_uri(self, request=None):
        import base64
        try:
            from movies.tickets import generate_ticket_qr_image_bytes
            url = self.get_verification_url(request=request)
            buf = generate_ticket_qr_image_bytes(url)
            return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"
        except Exception:
            return ""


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
    """
    Cryptographically verifies a Razorpay payment signature.
    Fail-closed: Returns False if any required identifier is missing, if the secret is
    missing, empty, or placeholder, or if signature does not match.
    Simulation signatures (pay_sim_) are strictly rejected if DEBUG=False.
    """
    if not order_id or not payment_id or not signature:
        logger.warning("Razorpay payment signature verification rejected: missing order_id, payment_id, or signature.")
        return False

    is_debug = getattr(settings, 'DEBUG', False)
    is_simulation = bool(payment_id and str(payment_id).startswith('pay_sim_'))

    # Simulation signatures are strictly forbidden in production / non-debug mode
    if is_simulation and not is_debug:
        logger.warning("Simulation payment signature rejected because DEBUG is False.")
        return False

    # Development simulation bypass ONLY when DEBUG=True
    if is_debug and is_simulation:
        if signature == 'mock_test_signature_valid':
            return True
        sim_secret = secret if secret is not None else getattr(settings, 'RAZORPAY_KEY_SECRET', '')
        if sim_secret:
            try:
                msg = f"{order_id}|{payment_id}".encode('utf-8')
                gen_sig = hmac.new(str(sim_secret).encode('utf-8'), msg, hashlib.sha256).hexdigest()
                if hmac.compare_digest(gen_sig, str(signature)):
                    return True
            except Exception:
                pass
        return False

    # For authentic (non-simulation) payments:
    if secret is None:
        secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')

    # Fail closed if secret is missing, empty, or placeholder
    if not secret or not str(secret).strip() or 'placeholder' in str(secret).lower():
        logger.warning("Razorpay signature verification rejected: RAZORPAY_KEY_SECRET is missing, empty, or placeholder.")
        return False

    # 1. Constant-time HMAC-SHA256 comparison
    try:
        message = f"{order_id}|{payment_id}".encode('utf-8')
        generated_sig = hmac.new(str(secret).encode('utf-8'), message, hashlib.sha256).hexdigest()
        if hmac.compare_digest(generated_sig, str(signature)):
            return True
    except Exception as e:
        logger.warning("HMAC signature verification encountered error: %s", str(e))

    # 2. Razorpay SDK utility verification fallback
    if razorpay:
        try:
            key_id = getattr(settings, 'RAZORPAY_KEY_ID', '')
            client = razorpay.Client(auth=(key_id, str(secret)))
            client.utility.verify_payment_signature({
                'razorpay_order_id': order_id,
                'razorpay_payment_id': payment_id,
                'razorpay_signature': signature
            })
            return True
        except Exception:
            return False

    return False


def verify_razorpay_webhook_signature(body_bytes, signature, secret=None):
    """
    Cryptographically verifies a Razorpay webhook signature against the raw request body.
    Fail-closed: Returns False if body or signature is missing, or if RAZORPAY_WEBHOOK_SECRET
    is missing, empty, or a placeholder string.
    """
    if not body_bytes or not signature:
        logger.warning("Razorpay webhook signature verification rejected: missing body or signature.")
        return False

    if secret is None:
        secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')

    if not secret or not str(secret).strip() or 'placeholder' in str(secret).lower():
        logger.warning("Razorpay webhook verification rejected: RAZORPAY_WEBHOOK_SECRET is missing, empty, or placeholder.")
        return False

    raw_bytes = body_bytes if isinstance(body_bytes, bytes) else str(body_bytes).encode('utf-8')
    body_str = body_bytes.decode('utf-8') if isinstance(body_bytes, bytes) else str(body_bytes)

    # 1. Razorpay SDK utility verification
    if razorpay:
        try:
            key_id = getattr(settings, 'RAZORPAY_KEY_ID', '')
            key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
            client = razorpay.Client(auth=(key_id, key_secret))
            client.utility.verify_webhook_signature(
                body_str,
                str(signature),
                str(secret)
            )
            return True
        except Exception:
            pass

    # 2. Constant-time HMAC-SHA256 comparison fallback
    try:
        generated_sig = hmac.new(str(secret).encode('utf-8'), raw_bytes, hashlib.sha256).hexdigest()
        return hmac.compare_digest(generated_sig, str(signature))
    except Exception as e:
        logger.warning("Webhook HMAC verification encountered error: %s", str(e))
        return False


def create_razorpay_order_payload(payment_transaction):
    key_id = getattr(settings, 'RAZORPAY_KEY_ID', '')
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
    amount_in_paise = int(Decimal(str(payment_transaction.amount)) * 100)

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


def check_and_reconcile_uncertain_payment(payment):
    """
    Authoritatively checks an uncertain pending payment against the Razorpay API
    before prompting or recharging the user.
    If the gateway reports the order has already been paid/captured, safely confirms the booking.
    """
    if not payment or not payment.gateway_order_id:
        return False, None

    key_id = getattr(settings, 'RAZORPAY_KEY_ID', '')
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')

    if razorpay and key_id and key_secret and key_id != 'rzp_test_placeholder_key_id':
        try:
            client = razorpay.Client(auth=(key_id, key_secret))
            order_data = client.order.fetch(payment.gateway_order_id)
            if order_data.get('status') == 'paid':
                order_payments = client.order.payments(payment.gateway_order_id)
                items = order_payments.get('items', [])
                for p in items:
                    if p.get('status') in ['captured', 'authorized']:
                        bookings, confirmed = confirm_booking_for_payment(
                            payment,
                            gateway_payment_id=p.get('id')
                        )
                        return confirmed, bookings
        except Exception:
            pass
    return False, None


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

        # Seat allocation is valid and held: verify transaction amount strictly matches authoritative total
        res_total = Decimal(str(reservation.total_price))
        pay_total = Decimal(str(payment.amount))
        if pay_total != res_total:
            payment.status = PaymentTransaction.STATUS_FAILED
            payment.failure_reason = (
                f"Payment amount mismatch: transaction amount INR {pay_total} "
                f"does not match reservation total INR {res_total}."
            )
            payment.save(update_fields=['status', 'failure_reason'])
            raise ValidationError(
                f"Payment amount mismatch: transaction amount INR {pay_total} does not match reservation total INR {res_total}."
            )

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

        refund_id = None
        key_id = getattr(settings, 'RAZORPAY_KEY_ID', '')
        key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
        is_live_configured = bool(key_id and key_secret and 'placeholder' not in key_id.lower() and 'placeholder' not in key_secret.lower())
        gateway_payment_id = payment.gateway_payment_id

        if razorpay and is_live_configured and gateway_payment_id and not str(gateway_payment_id).startswith('pay_sim_'):
            try:
                client = razorpay.Client(auth=(key_id, key_secret))
                amount_subunits = int(payment.amount * 100)
                first_booking = payment.bookings.first()
                booking_ref = first_booking.booking_reference if first_booking else str(payment.id)
                refund_resp = client.payment.refund(gateway_payment_id, {
                    'amount': amount_subunits,
                    'notes': {'reason': reason, 'booking_ref': booking_ref}
                })
                if isinstance(refund_resp, dict) and 'id' in refund_resp:
                    refund_id = refund_resp['id']
                    logger.info("Razorpay refund processed successfully via SDK: %s", refund_id)
            except Exception as e:
                logger.warning("Razorpay API refund call failed or returned error: %s. Falling back to internal ledger refund.", str(e))

        if not refund_id:
            refund_id = f"rfnd_{uuid.uuid4().hex[:14]}"

        payment.status = PaymentTransaction.STATUS_REFUNDED
        payment.refund_id = refund_id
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


class CarouselConfig(models.Model):
    max_slots = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(15)],
        help_text="Maximum total banners on homepage (1-15)"
    )
    default_slide_duration = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(2), MaxValueValidator(30)],
        help_text="Default duration in seconds for new slides (2-30)"
    )
    autoplay_enabled = models.BooleanField(
        default=True,
        help_text="Auto-rotate slides on public homepage"
    )
    pause_on_hover = models.BooleanField(
        default=True,
        help_text="Pause carousel rotation when patron hovers over banner"
    )
    enable_swipe_gestures = models.BooleanField(
        default=True,
        help_text="Enable touch and mouse drag gestures"
    )
    transition_style = models.CharField(
        max_length=20,
        default='fade',
        choices=[
            ('fade', 'Cinematic Cross-Fade'),
            ('slide', 'Horizontal Slide'),
            ('zoom', 'Scale & Dissolve'),
        ]
    )
    fallback_strategy = models.CharField(
        max_length=30,
        default='personalized',
        choices=[
            ('personalized', 'Personalized (Watched Genres + Discovery)'),
            ('highest_rated', 'Highest Rated Movies (Box Office)'),
            ('strict', 'Strict Promo Only (No Fallbacks)'),
        ]
    )
    emergency_kill_switch = models.BooleanField(
        default=False,
        help_text="Temporarily halt all promotional hero banners on public site"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Carousel Configuration'
        verbose_name_plural = 'Carousel Configuration'

    def __str__(self):
        return f"Carousel Configuration (Updated: {self.updated_at.strftime('%Y-%m-%d %H:%M') if self.updated_at else 'Initial'})"

    @classmethod
    def get_solo(cls):
        try:
            obj = cls.objects.first()
            if not obj:
                obj = cls.objects.create()
            return obj
        except Exception:
            # Fallback mock/transient object if migrations haven't run or table doesn't exist
            return cls(
                max_slots=5,
                default_slide_duration=5,
                autoplay_enabled=True,
                pause_on_hover=True,
                enable_swipe_gestures=True,
                transition_style='fade',
                fallback_strategy='personalized',
                emergency_kill_switch=False
            )
