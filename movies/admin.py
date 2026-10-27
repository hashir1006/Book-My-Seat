from django.contrib import admin
from django.utils.html import format_html
from .models import (
    Movie, Theater, Seat, Booking,
    Genre, Language, CastMember, MoviePoster,
    Screen, ShowSchedule, Review, ReviewReport,
    ShowSeat, SeatReservation, PaymentTransaction, PaymentEventLog
)


class MoviePosterInline(admin.TabularInline):
    model = MoviePoster
    extra = 1
    fields = ('image', 'caption', 'created_at')
    readonly_fields = ('created_at',)


class ReviewInline(admin.TabularInline):
    model = Review
    extra = 0
    fields = ('user', 'rating', 'title', 'is_verified_viewer', 'created_at')
    readonly_fields = ('user', 'rating', 'title', 'is_verified_viewer', 'created_at')
    can_delete = True


@admin.register(Genre)
class GenreAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug']
    prepopulated_fields = {'slug': ('name',)}
    search_fields = ['name']


@admin.register(Language)
class LanguageAdmin(admin.ModelAdmin):
    list_display = ['name', 'code']
    search_fields = ['name', 'code']


@admin.register(CastMember)
class CastMemberAdmin(admin.ModelAdmin):
    list_display = ['name', 'role']
    search_fields = ['name', 'role']
    list_filter = ['role']


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'slug', 'age_certification', 'average_rating', 'rating_count',
        'duration_minutes', 'release_date', 'is_published'
    ]
    list_filter = ['is_published', 'age_certification', 'genres', 'languages', 'release_date']
    search_fields = ['name', 'slug', 'cast', 'synopsis', 'description']
    filter_horizontal = ['genres', 'languages', 'cast_members']
    prepopulated_fields = {'slug': ('name',)}
    inlines = [MoviePosterInline, ReviewInline]
    actions = ['recalculate_ratings', 'publish_movies', 'unpublish_movies']

    @admin.action(description="Recalculate average ratings for selected movies")
    def recalculate_ratings(self, request, queryset):
        for movie in queryset:
            movie.recalculate_rating()
        self.message_user(request, f"Successfully recalculated ratings for {queryset.count()} movie(s).")

    @admin.action(description="Publish selected movies")
    def publish_movies(self, request, queryset):
        queryset.update(is_published=True)

    @admin.action(description="Unpublish selected movies")
    def unpublish_movies(self, request, queryset):
        queryset.update(is_published=False)


@admin.register(MoviePoster)
class MoviePosterAdmin(admin.ModelAdmin):
    list_display = ['movie', 'caption', 'created_at']
    list_filter = ['movie', 'created_at']


@admin.register(Theater)
class TheaterAdmin(admin.ModelAdmin):
    list_display = ['name', 'city', 'movie', 'time']
    list_filter = ['city', 'time']
    search_fields = ['name', 'city', 'movie__name']


@admin.register(Screen)
class ScreenAdmin(admin.ModelAdmin):
    list_display = ['name', 'theater', 'seating_capacity']
    list_filter = ['theater__city', 'theater']
    search_fields = ['name', 'theater__name']


@admin.register(ShowSchedule)
class ShowScheduleAdmin(admin.ModelAdmin):
    list_display = ['movie', 'screen', 'start_time', 'price']
    list_filter = ['start_time', 'screen__theater']
    search_fields = ['movie__name', 'screen__name', 'screen__theater__name']


@admin.register(Seat)
class SeatAdmin(admin.ModelAdmin):
    list_display = ['theater', 'seat_number', 'is_booked']
    list_filter = ['theater', 'is_booked']
    search_fields = ['seat_number', 'theater__name']


@admin.register(ShowSeat)
class ShowSeatAdmin(admin.ModelAdmin):
    list_display = ['seat', 'theater', 'status', 'current_reservation', 'price', 'updated_at']
    list_filter = ['status', 'theater__city', 'theater']
    search_fields = ['seat__seat_number', 'theater__name']


@admin.register(SeatReservation)
class SeatReservationAdmin(admin.ModelAdmin):
    list_display = ['id', 'user', 'theater', 'status', 'created_at', 'expires_at']
    list_filter = ['status', 'theater']
    search_fields = ['id', 'user__username', 'theater__name']
    actions = ['release_selected_reservations']

    @admin.action(description="Release held seats for selected reservations")
    def release_selected_reservations(self, request, queryset):
        count = 0
        for res in queryset:
            res.release_seats(status=SeatReservation.STATUS_CANCELLED)
            count += 1
        self.message_user(request, f"Released seats for {count} reservation(s).")


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ['id', 'user', 'amount', 'currency', 'status', 'gateway_order_id', 'gateway_payment_id', 'created_at', 'verified_at']
    list_filter = ['status', 'currency', 'created_at']
    search_fields = ['id', 'user__username', 'gateway_order_id', 'gateway_payment_id', 'refund_id']
    readonly_fields = ['created_at', 'updated_at', 'verified_at']


@admin.register(PaymentEventLog)
class PaymentEventLogAdmin(admin.ModelAdmin):
    list_display = ['event_id', 'event_type', 'gateway', 'status', 'processed_at']
    list_filter = ['event_type', 'gateway', 'status', 'processed_at']
    search_fields = ['event_id', 'event_type']
    readonly_fields = ['processed_at']


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ['booking_reference', 'user', 'seat', 'movie', 'theater', 'status', 'is_attended', 'booked_at']
    list_filter = ['status', 'is_attended', 'booked_at', 'theater']
    search_fields = ['booking_reference', 'user__username', 'movie__name', 'seat__seat_number']
    actions = ['mark_as_attended']

    @admin.action(description="Mark selected bookings as attended (verified check-in)")
    def mark_as_attended(self, request, queryset):
        count = 0
        for booking in queryset:
            booking.mark_attended()
            count += 1
        self.message_user(request, f"Marked {count} booking(s) as attended.")


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ['movie', 'user', 'rating', 'is_verified_viewer', 'is_hidden', 'created_at']
    list_filter = ['is_hidden', 'rating', 'is_verified_viewer', 'created_at']
    search_fields = ['movie__name', 'user__username', 'title', 'content']
    actions = ['hide_reviews', 'restore_reviews', 'mark_as_verified_viewer']

    @admin.action(description="Hide selected reviews from public display")
    def hide_reviews(self, request, queryset):
        count = 0
        movies_to_update = set()
        for review in queryset:
            review.is_hidden = True
            review.save(update_fields=['is_hidden'])
            movies_to_update.add(review.movie)
            count += 1
        for m in movies_to_update:
            m.recalculate_rating()
        self.message_user(request, f"Hid {count} review(s) and recalculated ratings.")

    @admin.action(description="Restore selected reviews to public display")
    def restore_reviews(self, request, queryset):
        count = 0
        movies_to_update = set()
        for review in queryset:
            review.is_hidden = False
            review.save(update_fields=['is_hidden'])
            movies_to_update.add(review.movie)
            count += 1
        for m in movies_to_update:
            m.recalculate_rating()
        self.message_user(request, f"Restored {count} review(s) and recalculated ratings.")

    @admin.action(description="Mark selected reviews with Verified Viewer badge")
    def mark_as_verified_viewer(self, request, queryset):
        queryset.update(is_verified_viewer=True)


@admin.register(ReviewReport)
class ReviewReportAdmin(admin.ModelAdmin):
    list_display = ['review', 'reporter', 'reason', 'is_resolved', 'created_at']
    list_filter = ['is_resolved', 'reason', 'created_at']
    search_fields = ['review__movie__name', 'reporter__username', 'details']
    actions = ['resolve_reports', 'hide_reported_review', 'delete_reported_review']

    @admin.action(description="Mark selected reports as resolved")
    def resolve_reports(self, request, queryset):
        queryset.update(is_resolved=True)
        self.message_user(request, f"Resolved {queryset.count()} report(s).")

    @admin.action(description="Hide reported review and resolve report")
    def hide_reported_review(self, request, queryset):
        count = 0
        for report in queryset:
            if report.review:
                report.review.is_hidden = True
                report.review.save(update_fields=['is_hidden'])
                report.review.movie.recalculate_rating()
                count += 1
            report.is_resolved = True
            report.save(update_fields=['is_resolved'])
        self.message_user(request, f"Hid {count} reported review(s) and resolved reports.")

    @admin.action(description="Delete reported review and resolve report")
    def delete_reported_review(self, request, queryset):
        count = 0
        for report in queryset:
            review = report.review
            if review:
                review.delete()
                count += 1
            report.is_resolved = True
            report.save(update_fields=['is_resolved'])
        self.message_user(request, f"Deleted {count} review(s) and resolved reports.")
