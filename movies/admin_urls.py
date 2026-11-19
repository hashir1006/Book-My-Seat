from django.urls import path
from . import admin_views
from . import views as movie_views
from users.views import admin_login_view

urlpatterns = [
    # Staff / Admin Authentication
    path('login/', admin_login_view, name='admin_panel_login'),

    # A. Dashboard
    path('', admin_views.admin_dashboard_view, name='admin_index'),
    path('dashboard/', admin_views.admin_dashboard_view, name='admin_dashboard'),
    path('dashboard/export/', movie_views.admin_analytics_csv_export_view, name='admin_analytics_csv_export'),

    # B. Content Management
    # 1. Movies
    path('movies/', admin_views.admin_movie_list_view, name='admin_movie_list'),
    path('movies/add/', admin_views.admin_movie_wizard_view, name='admin_movie_add'),
    path('movies/<int:movie_id>/edit/', admin_views.admin_movie_wizard_view, name='admin_movie_edit'),
    path('movies/<int:movie_id>/duplicate/', admin_views.admin_movie_duplicate_view, name='admin_movie_duplicate'),
    path('movies/<int:movie_id>/archive/', admin_views.admin_movie_archive_view, name='admin_movie_archive'),
    path('movies/<int:movie_id>/restore/', admin_views.admin_movie_restore_view, name='admin_movie_restore'),
    path('movies/<int:movie_id>/toggle-publish/', admin_views.admin_movie_publish_toggle_view, name='admin_movie_publish_toggle'),
    path('movies/<int:movie_id>/delete/', admin_views.admin_movie_delete_view, name='admin_movie_delete'),

    # 2. Genres
    path('genres/', admin_views.admin_genres_view, name='admin_genres'),
    path('genres/<int:genre_id>/delete/', admin_views.admin_genre_delete_view, name='admin_genre_delete'),

    # 3. Languages
    path('languages/', admin_views.admin_languages_view, name='admin_languages'),
    path('languages/<int:language_id>/delete/', admin_views.admin_language_delete_view, name='admin_language_delete'),

    # 4. Cast & Crew
    path('cast/', admin_views.admin_cast_view, name='admin_cast'),
    path('cast/<int:cast_id>/delete/', admin_views.admin_cast_delete_view, name='admin_cast_delete'),
    path('posters/', admin_views.admin_posters_view, name='admin_posters'),
    path('posters/<int:poster_id>/delete/', admin_views.admin_poster_delete_view, name='admin_poster_delete'),

    # 5. Theaters & Screens
    path('cinemas/', admin_views.admin_cinemas_view, name='admin_cinemas'),
    path('theaters/', admin_views.admin_cinemas_view, name='admin_theaters'),
    path('theaters/add/', admin_views.admin_theater_create_view, name='admin_theater_add'),
    path('theaters/<int:theater_id>/edit/', admin_views.admin_theater_edit_view, name='admin_theater_edit'),
    path('theaters/<int:theater_id>/screens/save/', admin_views.api_save_theater_screen, name='api_save_theater_screen'),
    path('theaters/<int:theater_id>/screens/<int:screen_id>/delete/', admin_views.api_delete_theater_screen, name='api_delete_theater_screen'),
    path('theaters/<int:theater_id>/toggle-status/', admin_views.admin_theater_toggle_status_view, name='admin_theater_toggle_status'),
    path('theaters/<int:theater_id>/delete/', admin_views.admin_theater_delete_view, name='admin_theater_delete'),
    path('theaters/<int:theater_id>/seat-studio/', admin_views.admin_seat_studio_view, name='admin_seat_studio'),
    path('theaters/<int:theater_id>/seat-studio/save/', admin_views.admin_seat_studio_save_api, name='admin_seat_studio_save'),
    path('theaters/<int:theater_id>/seat-studio/toggle-block/', admin_views.admin_seat_studio_toggle_block_api, name='admin_seat_studio_toggle_block'),
    path('cinemas/locations/', admin_views.admin_theatre_locations_view, name='admin_theatre_locations'),
    path('screens/', admin_views.admin_screens_view, name='admin_screens'),
    path('screens/add/', admin_views.admin_screen_create_view, name='admin_screen_add'),
    path('screens/<int:screen_id>/edit/', admin_views.admin_screen_edit_view, name='admin_screen_edit'),
    path('screens/<int:screen_id>/toggle-status/', admin_views.admin_screen_toggle_status_view, name='admin_screen_toggle_status'),
    path('screens/<int:screen_id>/delete/', admin_views.admin_screen_delete_view, name='admin_screen_delete'),

    # 6. Shows & Schedules
    path('shows/', admin_views.admin_shows_view, name='admin_shows'),
    path('shows/add/', admin_views.admin_show_create_view, name='admin_show_add'),
    path('shows/<int:show_id>/edit/', admin_views.admin_show_edit_view, name='admin_show_edit'),
    path('shows/<int:show_id>/delete/', admin_views.admin_show_delete_view, name='admin_show_delete'),
    path('shows/<int:show_id>/occupancy/', admin_views.admin_show_occupancy_view, name='admin_show_occupancy'),

    # C. Booking Operations
    # 7. Bookings Management & Operations
    path('bookings/', admin_views.admin_bookings_view, name='admin_bookings'),

    # 8. Payments & Refunds
    path('payments/', admin_views.admin_payments_view, name='admin_payments'),
    path('payments/<uuid:payment_id>/refund/', admin_views.admin_process_refund, name='admin_process_refund'),
    path('payments/export-csv/', admin_views.admin_payments_export_csv, name='admin_payments_export_csv'),

    # 9. Reviews & Ratings
    path('reviews/', admin_views.admin_reviews_view, name='admin_reviews'),
    path('reviews/<int:review_id>/toggle-visibility/', admin_views.admin_toggle_review_visibility, name='admin_toggle_review_visibility'),
    path('reviews/<int:review_id>/toggle-verify/', admin_views.admin_toggle_review_verification, name='admin_toggle_review_verification'),
    path('reviews/<int:review_id>/edit/', admin_views.admin_edit_review, name='admin_edit_review'),
    path('reviews/<int:review_id>/delete/', admin_views.admin_delete_review, name='admin_delete_review'),
    path('reviews/user/<int:user_id>/toggle-status/', admin_views.admin_toggle_user_status, name='admin_toggle_user_status'),
    path('reviews/user/<int:user_id>/delete/', admin_views.admin_delete_user_account, name='admin_delete_user_account'),
    path('reviews/reports/', admin_views.admin_review_reports_view, name='admin_review_reports'),
    path('reviews/reports/<int:report_id>/resolve/', admin_views.admin_resolve_report, name='admin_resolve_report'),

    # 10. Customers
    path('customers/', admin_views.admin_customers_view, name='admin_customers'),
    path('customers/<int:user_id>/', admin_views.admin_customer_detail_view, name='admin_customer_detail'),

    # D. Business Intelligence
    # 11. Analytics (Scheduled for Phase 6)
    path('analytics/', admin_views.admin_analytics_pending_view, name='admin_analytics'),
    path('analytics/export/', movie_views.admin_analytics_csv_export_view, name='admin_analytics_export_alias'),

    # 12. Reports & Exports (Scheduled for Phase 6)
    path('reports/', admin_views.admin_reports_pending_view, name='admin_reports'),

    # E. Marketing & Homepage (Existing working features)
    path('banners/', admin_views.admin_banners_view, name='admin_banners'),
    path('banners/settings/', admin_views.admin_banner_settings_view, name='admin_banner_settings'),
    path('api/banners/settings/save/', admin_views.api_save_banner_settings, name='api_save_banner_settings'),
    path('api/banners/priority/update/', admin_views.api_update_banner_priority, name='api_update_banner_priority'),
    path('api/banners/toggle/', admin_views.api_toggle_banner_status, name='api_toggle_banner_status'),
    path('api/banners/purge-cache/', admin_views.api_purge_banner_cache, name='api_purge_banner_cache'),
    path('api/banners/quick-add/', admin_views.api_quick_add_banner, name='api_quick_add_banner'),
    path('api/banners/telemetry/', admin_views.api_banner_telemetry, name='api_banner_telemetry'),

    # F. Administration & System
    path('users/', admin_views.admin_users_view, name='admin_users'),
    path('profile/', admin_views.admin_profile_view, name='admin_profile'),
    # 14. Activity Logs (Scheduled for Phase 7)
    path('activity-logs/', admin_views.admin_activity_logs_pending_view, name='admin_activity_logs'),
    # 15. System Settings & Health (Scheduled for Phase 7)
    path('settings/', admin_views.admin_settings_pending_view, name='admin_settings'),

    # G. AJAX Wizard APIs
    path('api/theaters-by-location/', admin_views.api_theaters_by_location, name='api_theaters_by_location'),
    path('api/theater-screens/', admin_views.api_theater_screens, name='api_theater_screens'),
    path('api/quick-add-theater/', admin_views.api_quick_add_theater, name='api_quick_add_theater'),
    path('api/online-location-search/', admin_views.api_online_location_search, name='api_online_location_search'),
    path('api/add-genre/', admin_views.api_add_genre, name='api_add_genre'),
    path('api/add-language/', admin_views.api_add_language, name='api_add_language'),
    path('api/add-cast/', admin_views.api_add_cast, name='api_add_cast'),
    path('api/search-celebrities/', admin_views.api_search_celebrities, name='api_search_celebrities'),
]

