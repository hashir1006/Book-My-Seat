import re
import uuid
from datetime import timedelta
from django.db import models, transaction
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError, PermissionDenied
from django.utils import timezone


def validate_youtube_url(value):
    if not value:
        return
    pattern = r'^(https?://)?(www\.)?(youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/)([a-zA-Z0-9_-]{11})'
    if not re.search(pattern, value):
        raise ValidationError('Please provide a valid YouTube video URL (e.g., https://www.youtube.com/watch?v=VIDEO_ID or https://youtu.be/VIDEO_ID).')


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
    image = models.ImageField(upload_to="movies/", help_text="Primary poster image")
    rating = models.DecimalField(max_digits=3, decimal_places=1, default=0.0)
    cast = models.TextField(blank=True, default='')
    description = models.TextField(blank=True, null=True)

    # Task 1 enhancements
    genres = models.ManyToManyField(Genre, blank=True, related_name='movies')
    languages = models.ManyToManyField(Language, blank=True, related_name='movies')
    cast_members = models.ManyToManyField(CastMember, blank=True, related_name='movies')
    trailer_url = models.CharField(max_length=500, blank=True, validators=[validate_youtube_url], help_text="Valid YouTube video URL")
    release_date = models.DateField(blank=True, null=True, db_index=True)
    duration_minutes = models.PositiveIntegerField(default=120, help_text="Runtime in minutes")
    age_certification = models.CharField(max_length=5, choices=CERTIFICATION_CHOICES, default='UA')
    is_published = models.BooleanField(default=True, db_index=True)
    average_rating = models.DecimalField(max_digits=3, decimal_places=2, default=0.00, db_index=True)
    rating_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        ordering = ['-release_date', '-id']

    def __str__(self):
        return self.name

    def get_youtube_embed_url(self):
        if not self.trailer_url:
            return None
        pattern = r'(?:v=|youtu\.be/|embed/)([a-zA-Z0-9_-]{11})'
        match = re.search(pattern, self.trailer_url)
        if match:
            video_id = match.group(1)
            return f"https://www.youtube-nocookie.com/embed/{video_id}"
        return None

    def recalculate_rating(self):
        reviews = self.reviews.all()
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
    image = models.ImageField(upload_to="movies/gallery/")
    caption = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Poster for {self.movie.name} (#{self.id})"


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


class Booking(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='bookings')
    seat = models.OneToOneField(Seat, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='bookings')
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='bookings')
    reservation = models.ForeignKey(SeatReservation, on_delete=models.SET_NULL, null=True, blank=True, related_name='bookings')
    booked_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Booking by {self.user.username} for {self.seat.seat_number} at {self.theater.name}'


class Review(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reviews')
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    title = models.CharField(max_length=200, blank=True)
    content = models.TextField()
    is_verified_viewer = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('movie', 'user')
        ordering = ['-created_at']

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