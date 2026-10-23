import re
from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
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


class Booking(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='bookings')
    seat = models.OneToOneField(Seat, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='bookings')
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='bookings')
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