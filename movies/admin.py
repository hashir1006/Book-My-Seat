from django.contrib import admin, messages
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.urls import reverse
from django.utils import timezone
from .models import (
    Movie, Theater, Seat, Booking,
    Genre, Language, CastMember, MoviePoster,
    Screen, ShowSchedule, Review, ReviewReport,
    ShowSeat, SeatReservation, PaymentTransaction, PaymentEventLog,
    Venue, TicketDeliveryLog, CarouselConfig, UserMovieView
)


# ==============================================================================
# INLINES
# ==============================================================================

class MoviePosterInline(admin.TabularInline):
    model = MoviePoster
    extra = 1
    fields = ('image', 'poster_preview', 'caption', 'created_at')
    readonly_fields = ('poster_preview', 'created_at')

    def poster_preview(self, obj):
        if obj and obj.image:
            return format_html('<img src="{}" style="height: 60px; border-radius: 4px; box-shadow: 0 2px 4px rgba(0,0,0,0.2);" />', obj.image.url)
        return "-"
    poster_preview.short_description = "Preview"


class ReviewInline(admin.TabularInline):
    model = Review
    extra = 0
    fields = ('user', 'rating', 'title', 'is_verified_viewer', 'is_hidden', 'created_at')
    readonly_fields = ('user', 'rating', 'title', 'is_verified_viewer', 'created_at')
    can_delete = True


class ScreenInline(admin.TabularInline):
    model = Screen
    extra = 0
    fields = ('name', 'screen_type', 'seating_capacity', 'is_active')
    can_delete = True


# ==============================================================================
# TAXONOMY & METADATA ADMIN
# ==============================================================================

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
    list_display = ['avatar_preview', 'name', 'character_name', 'role', 'department']
    search_fields = ['name', 'character_name', 'role']
    list_filter = ['department', 'role']

    def avatar_preview(self, obj):
        if obj.avatar:
            return format_html('<img src="{}" style="height: 36px; width: 36px; object-fit: cover; border-radius: 50%;" />', obj.avatar.url)
        return "-"
    avatar_preview.short_description = "Avatar"


# ==============================================================================
# MOVIE & POSTER ADMIN
# ==============================================================================

@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = [
        'poster_thumbnail', 'name', 'status', 'age_certification', 'average_rating', 'rating_count',
        'duration_minutes', 'release_date', 'is_promotional_banner', 'trailer_link', 'is_published'
    ]
    list_filter = ['status', 'is_published', 'is_promotional_banner', 'age_certification', 'genres', 'languages', 'release_date']
    search_fields = ['name', 'original_title', 'slug', 'cast', 'synopsis', 'description']
    filter_horizontal = ['genres', 'languages', 'subtitle_languages', 'cast_members']
    prepopulated_fields = {'slug': ('name',)}
    readonly_fields = ['poster_thumbnail', 'banner_preview', 'trailer_link', 'average_rating', 'rating_count']
    inlines = [MoviePosterInline, ReviewInline]
    actions = ['recalculate_ratings', 'publish_movies', 'unpublish_movies', 'enable_banner', 'disable_banner']

    fieldsets = (
        ("Basic Information", {
            'fields': ('name', 'original_title', 'slug', 'synopsis', 'description')
        }),
        ("Media & Trailer", {
            'fields': (
                ('image', 'poster_thumbnail'),
                ('banner_image', 'banner_preview'),
                ('trailer_url', 'trailer_title', 'is_trailer_enabled'),
                'trailer_link'
            )
        }),
        ("Classifications & Specifications", {
            'fields': (
                ('primary_language', 'genres'),
                ('languages', 'subtitle_languages'),
                ('movie_format', 'audio_format', 'country_of_origin'),
                ('age_certification', 'duration_minutes', 'release_date'),
                ('status', 'is_published')
            )
        }),
        ("Cast & Crew", {
            'fields': ('cast_members', 'cast')
        }),
        ("Homepage Promotion / Carousel", {
            'fields': (
                'is_promotional_banner',
                ('banner_duration_seconds', 'banner_priority'),
                ('banner_start_time', 'banner_end_time'),
                ('banner_title', 'banner_subtitle'),
                ('banner_cta_text', 'banner_cta_url')
            ),
            'classes': ('collapse',)
        }),
        ("Ratings & Metrics", {
            'fields': (('rating', 'average_rating', 'rating_count'),),
            'classes': ('collapse',)
        }),
    )

    def poster_thumbnail(self, obj):
        if obj and obj.image:
            return format_html('<img src="{}" style="height: 50px; width: 36px; object-fit: cover; border-radius: 4px; box-shadow: 0 2px 4px rgba(0,0,0,0.2);" />', obj.image.url)
        return "-"
    poster_thumbnail.short_description = "Poster"

    def banner_preview(self, obj):
        if obj and obj.banner_image:
            return format_html('<img src="{}" style="height: 50px; width: 100px; object-fit: cover; border-radius: 4px;" />', obj.banner_image.url)
        return "-"
    banner_preview.short_description = "Banner Preview"

    def trailer_link(self, obj):
        if obj and obj.trailer_url:
            return format_html(
                '<a href="{}" target="_blank" style="color: #EF4444; font-weight: 700; text-decoration: none;">'
                'Watch Trailer ↗</a>',
                obj.trailer_url
            )
        return "-"
    trailer_link.short_description = "Trailer"

    @admin.action(description="Recalculate average ratings for selected movies")
    def recalculate_ratings(self, request, queryset):
        for movie in queryset:
            movie.recalculate_rating()
        self.message_user(request, f"Successfully recalculated ratings for {queryset.count()} movie(s).")

    @admin.action(description="Publish selected movies")
    def publish_movies(self, request, queryset):
        queryset.update(is_published=True, status=Movie.STATUS_NOW_SHOWING)
        self.message_user(request, f"Published {queryset.count()} movie(s).")

    @admin.action(description="Unpublish selected movies")
    def unpublish_movies(self, request, queryset):
        queryset.update(is_published=False, status=Movie.STATUS_DRAFT)
        self.message_user(request, f"Unpublished {queryset.count()} movie(s).")

    @admin.action(description="Enable homepage banner for selected movies")
    def enable_banner(self, request, queryset):
        queryset.update(is_promotional_banner=True)
        self.message_user(request, f"Enabled promotional banner for {queryset.count()} movie(s).")

    @admin.action(description="Disable homepage banner for selected movies")
    def disable_banner(self, request, queryset):
        queryset.update(is_promotional_banner=False)
        self.message_user(request, f"Disabled promotional banner for {queryset.count()} movie(s).")


@admin.register(MoviePoster)
class MoviePosterAdmin(admin.ModelAdmin):
    list_display = ['movie', 'caption', 'created_at']
    list_filter = ['movie', 'created_at']


# ==============================================================================
# VENUES, THEATERS & SCREENS
# ==============================================================================

@admin.register(Venue)
class VenueAdmin(admin.ModelAdmin):
    list_display = ['name', 'area', 'city', 'state', 'postal_code', 'is_active_badge', 'created_at']
    list_filter = ['city', 'state', 'is_active']
    search_fields = ['name', 'area', 'city', 'address', 'place_id']
    actions = ['activate_venues', 'deactivate_venues']

    def is_active_badge(self, obj):
        if obj.is_active:
            return mark_safe('<span class="bms-badge bms-badge-success">Active</span>')
        return mark_safe('<span class="bms-badge bms-badge-danger">Inactive</span>')
    is_active_badge.short_description = "Status"

    @admin.action(description="Activate selected venues")
    def activate_venues(self, request, queryset):
        queryset.update(is_active=True)
        self.message_user(request, f"Activated {queryset.count()} venue(s).")

    @admin.action(description="Deactivate selected venues")
    def deactivate_venues(self, request, queryset):
        queryset.update(is_active=False)
        self.message_user(request, f"Deactivated {queryset.count()} venue(s).")


@admin.register(Theater)
class TheaterAdmin(admin.ModelAdmin):
    list_display = ['name', 'city', 'area', 'venue', 'movie', 'time', 'is_active_badge']
    list_filter = ['city', 'is_active', 'time']
    search_fields = ['name', 'city', 'area', 'movie__name', 'venue__name']
    raw_id_fields = ['movie', 'venue']
    list_select_related = ['movie', 'venue']
    actions = ['activate_theaters', 'deactivate_theaters']

    def is_active_badge(self, obj):
        if obj.is_active:
            return mark_safe('<span class="bms-badge bms-badge-success">Active</span>')
        return mark_safe('<span class="bms-badge bms-badge-danger">Inactive</span>')
    is_active_badge.short_description = "Status"

    @admin.action(description="Activate selected theaters")
    def activate_theaters(self, request, queryset):
        queryset.update(is_active=True)
        self.message_user(request, f"Activated {queryset.count()} theater(s).")

    @admin.action(description="Deactivate selected theaters")
    def deactivate_theaters(self, request, queryset):
        queryset.update(is_active=False)
        self.message_user(request, f"Deactivated {queryset.count()} theater(s).")


@admin.register(Screen)
class ScreenAdmin(admin.ModelAdmin):
    list_display = ['name', 'theater', 'screen_type', 'seating_capacity', 'is_active_badge']
    list_filter = ['theater__city', 'screen_type', 'is_active']
    search_fields = ['name', 'theater__name']
    raw_id_fields = ['theater']
    list_select_related = ['theater']
    actions = ['activate_screens', 'deactivate_screens']

    def is_active_badge(self, obj):
        if obj.is_active:
            return mark_safe('<span class="bms-badge bms-badge-success">Active</span>')
        return mark_safe('<span class="bms-badge bms-badge-danger">Inactive</span>')
    is_active_badge.short_description = "Status"

    @admin.action(description="Activate selected screens")
    def activate_screens(self, request, queryset):
        queryset.update(is_active=True)
        self.message_user(request, f"Activated {queryset.count()} screen(s).")

    @admin.action(description="Deactivate selected screens")
    def deactivate_screens(self, request, queryset):
        queryset.update(is_active=False)
        self.message_user(request, f"Deactivated {queryset.count()} screen(s).")


# ==============================================================================
# SHOWS, SEATS & RESERVATIONS
# ==============================================================================

@admin.register(ShowSchedule)
class ShowScheduleAdmin(admin.ModelAdmin):
    list_display = ['movie', 'screen', 'start_time', 'price']
    list_filter = ['start_time', 'screen__theater__city']
    search_fields = ['movie__name', 'screen__name', 'screen__theater__name']
    raw_id_fields = ['movie', 'screen']
    list_select_related = ['movie', 'screen', 'screen__theater']


@admin.register(Seat)
class SeatAdmin(admin.ModelAdmin):
    list_display = ['theater', 'seat_number', 'is_booked']
    list_filter = ['is_booked']
    search_fields = ['seat_number', 'theater__name']
    raw_id_fields = ['theater']
    list_select_related = ['theater']


@admin.register(ShowSeat)
class ShowSeatAdmin(admin.ModelAdmin):
    list_display = ['seat', 'theater', 'status', 'current_reservation', 'price', 'updated_at']
    list_filter = ['status', 'theater__city']
    search_fields = ['seat__seat_number', 'theater__name']
    raw_id_fields = ['seat', 'theater', 'current_reservation']
    list_select_related = ['seat', 'theater']


@admin.register(SeatReservation)
class SeatReservationAdmin(admin.ModelAdmin):
    list_display = ['id', 'user', 'theater', 'status', 'created_at', 'expires_at']
    list_filter = ['status']
    search_fields = ['id', 'user__username', 'theater__name']
    raw_id_fields = ['user', 'theater']
    list_select_related = ['user', 'theater']
    actions = ['release_selected_reservations']

    @admin.action(description="Release held seats for selected reservations")
    def release_selected_reservations(self, request, queryset):
        count = 0
        for res in queryset:
            res.release_seats(status=SeatReservation.STATUS_CANCELLED)
            count += 1
        self.message_user(request, f"Released seats for {count} reservation(s).")


# ==============================================================================
# BOOKINGS & TRANSACTIONS
# ==============================================================================

@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = [
        'booking_reference', 'user', 'seat', 'movie', 'theater',
        'status_badge', 'is_attended_badge', 'booked_at', 'ticket_actions'
    ]
    list_filter = ['status', 'is_attended', 'booked_at']
    search_fields = ['booking_reference', 'user__username', 'movie__name', 'seat__seat_number', 'ticket_token']
    raw_id_fields = ['user', 'seat', 'movie', 'theater', 'reservation', 'payment']
    list_select_related = ['user', 'seat', 'movie', 'theater']
    actions = ['mark_as_attended', 'cancel_selected_bookings']

    def status_badge(self, obj):
        if obj.status == Booking.STATUS_CONFIRMED:
            return mark_safe('<span class="bms-badge bms-badge-success">Confirmed</span>')
        return mark_safe('<span class="bms-badge bms-badge-danger">Cancelled</span>')
    status_badge.short_description = "Status"

    def is_attended_badge(self, obj):
        if obj.is_attended:
            return mark_safe('<span class="bms-badge bms-badge-info">Checked In</span>')
        return mark_safe('<span style="color: #94A3B8; font-size: 11px;">Pending</span>')
    is_attended_badge.short_description = "Attendance"

    def ticket_actions(self, obj):
        url = obj.get_verification_url()
        return format_html(
            '<a href="{}" target="_blank" style="color: #38BDF8; font-weight: 700; text-decoration: none;">'
            'E-Ticket ↗</a>',
            url
        )
    ticket_actions.short_description = "Ticket"

    @admin.action(description="Mark selected bookings as attended (verified check-in)")
    def mark_as_attended(self, request, queryset):
        count = 0
        for booking in queryset:
            booking.mark_attended()
            count += 1
        self.message_user(request, f"Marked {count} booking(s) as attended.")

    @admin.action(description="Cancel selected bookings and release seats")
    def cancel_selected_bookings(self, request, queryset):
        count = 0
        for b in queryset.filter(status=Booking.STATUS_CONFIRMED):
            b.status = Booking.STATUS_CANCELLED
            b.save(update_fields=['status'])
            if hasattr(b, 'seat') and b.seat:
                b.seat.is_booked = False
                b.seat.save(update_fields=['is_booked'])
            count += 1
        self.message_user(request, f"Cancelled {count} booking(s) and released seats.")


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'user', 'amount_formatted', 'currency', 'status_badge',
        'gateway_order_id', 'gateway_payment_id', 'created_at', 'verified_at'
    ]
    list_filter = ['status', 'currency', 'created_at']
    search_fields = ['id', 'user__username', 'gateway_order_id', 'gateway_payment_id', 'refund_id']
    raw_id_fields = ['user']
    list_select_related = ['user']
    readonly_fields = ['created_at', 'updated_at', 'verified_at']
    actions = ['mark_as_paid', 'mark_as_failed']

    def amount_formatted(self, obj):
        return f"₹{obj.amount:.2f}"
    amount_formatted.short_description = "Amount"

    def status_badge(self, obj):
        if obj.status == PaymentTransaction.STATUS_PAID:
            return mark_safe('<span class="bms-badge bms-badge-success">Paid</span>')
        elif obj.status == PaymentTransaction.STATUS_PENDING:
            return mark_safe('<span class="bms-badge bms-badge-warning">Pending</span>')
        elif obj.status == PaymentTransaction.STATUS_REFUNDED:
            return mark_safe('<span class="bms-badge bms-badge-info">Refunded</span>')
        elif obj.status == PaymentTransaction.STATUS_REFUND_PENDING:
            return mark_safe('<span class="bms-badge bms-badge-warning">Refund Pending</span>')
        return mark_safe('<span class="bms-badge bms-badge-danger">Failed</span>')
    status_badge.short_description = "Status"

    @admin.action(description="Mark selected transactions as PAID")
    def mark_as_paid(self, request, queryset):
        queryset.update(status=PaymentTransaction.STATUS_PAID, verified_at=timezone.now())
        self.message_user(request, f"Marked {queryset.count()} transaction(s) as PAID.")

    @admin.action(description="Mark selected transactions as FAILED")
    def mark_as_failed(self, request, queryset):
        queryset.update(status=PaymentTransaction.STATUS_FAILED)
        self.message_user(request, f"Marked {queryset.count()} transaction(s) as FAILED.")


@admin.register(PaymentEventLog)
class PaymentEventLogAdmin(admin.ModelAdmin):
    list_display = ['event_id', 'event_type', 'gateway', 'status', 'processed_at']
    list_filter = ['event_type', 'gateway', 'status', 'processed_at']
    search_fields = ['event_id', 'event_type']
    readonly_fields = ['processed_at']


# ==============================================================================
# REVIEWS & CONTENT MODERATION
# ==============================================================================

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
        self.message_user(request, f"Marked {queryset.count()} review(s) as Verified Viewer.")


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


# ==============================================================================
# AUDIT LOGS, CAROUSEL & USER TELEMETRY
# ==============================================================================

@admin.register(TicketDeliveryLog)
class TicketDeliveryLogAdmin(admin.ModelAdmin):
    list_display = [
        'booking_reference', 'recipient_email', 'status_badge',
        'attempts', 'max_retries', 'last_attempt_at', 'sent_at', 'created_at'
    ]
    list_filter = ['status', 'created_at']
    search_fields = ['booking_reference', 'recipient_email', 'idempotency_key', 'error_message']
    readonly_fields = [
        'booking_reference', 'recipient_email', 'idempotency_key', 'status',
        'attempts', 'max_retries', 'last_attempt_at', 'sent_at', 'error_message', 'created_at'
    ]
    actions = ['retry_delivery_action']

    def status_badge(self, obj):
        if obj.status == TicketDeliveryLog.STATUS_SENT:
            return mark_safe('<span class="bms-badge bms-badge-success">Delivered</span>')
        elif obj.status == TicketDeliveryLog.STATUS_PENDING:
            return mark_safe('<span class="bms-badge bms-badge-warning">Pending</span>')
        elif obj.status == TicketDeliveryLog.STATUS_CANCELLED:
            return mark_safe('<span class="bms-badge bms-badge-info">Cancelled</span>')
        return mark_safe('<span class="bms-badge bms-badge-danger">Failed</span>')
    status_badge.short_description = "Status"

    @admin.action(description="Re-queue selected ticket emails for retry")
    def retry_delivery_action(self, request, queryset):
        queryset.update(status=TicketDeliveryLog.STATUS_PENDING, attempts=0, error_message=None)
        self.message_user(request, f"Re-queued {queryset.count()} ticket delivery log(s) for dispatch.")


@admin.register(CarouselConfig)
class CarouselConfigAdmin(admin.ModelAdmin):
    list_display = [
        '__str__', 'max_slots', 'default_slide_duration', 'autoplay_badge',
        'transition_style', 'fallback_strategy', 'kill_switch_badge', 'updated_at'
    ]
    actions = ['enable_kill_switch', 'disable_kill_switch', 'toggle_autoplay']

    def autoplay_badge(self, obj):
        if obj.autoplay_enabled:
            return mark_safe('<span class="bms-badge bms-badge-success">Autoplay On</span>')
        return mark_safe('<span class="bms-badge bms-badge-warning">Paused</span>')
    autoplay_badge.short_description = "Autoplay"

    def kill_switch_badge(self, obj):
        if obj.emergency_kill_switch:
            return mark_safe('<span class="bms-badge bms-badge-danger">HALTED (Kill Switch ON)</span>')
        return mark_safe('<span class="bms-badge bms-badge-success">Normal</span>')
    kill_switch_badge.short_description = "Hero Status"

    @admin.action(description="Activate Emergency Kill Switch (Halt All Hero Banners)")
    def enable_kill_switch(self, request, queryset):
        queryset.update(emergency_kill_switch=True)
        self.message_user(request, "Emergency kill switch ACTIVATED: all homepage promo banners halted.", level=messages.WARNING)

    @admin.action(description="Deactivate Emergency Kill Switch (Resume Normal Banners)")
    def disable_kill_switch(self, request, queryset):
        queryset.update(emergency_kill_switch=False)
        self.message_user(request, "Emergency kill switch DEACTIVATED: homepage promo banners resumed.", level=messages.SUCCESS)

    @admin.action(description="Toggle Autoplay for Homepage Carousel")
    def toggle_autoplay(self, request, queryset):
        for cfg in queryset:
            cfg.autoplay_enabled = not cfg.autoplay_enabled
            cfg.save(update_fields=['autoplay_enabled'])
        self.message_user(request, "Updated carousel autoplay status.")


@admin.register(UserMovieView)
class UserMovieViewAdmin(admin.ModelAdmin):
    list_display = ['movie', 'user', 'session_key', 'viewed_at']
    list_filter = ['viewed_at', 'movie']
    search_fields = ['user__username', 'movie__name', 'session_key']
    readonly_fields = ['user', 'session_key', 'movie', 'viewed_at']
