from django.urls import path, include
from . import views

urlpatterns = [
    path('', views.movie_list, name='movie_list'),
    path('shows/', views.shows_list_view, name='shows_list'),
    path('<int:movie_id>/', views.movie_detail, name='movie_detail'),
    path('<int:movie_id>/theaters/', views.theater_list, name='theater_list'),
    path('<int:movie_id>/showtimes-api/', views.movie_showtimes_api, name='movie_showtimes_api'),
    path('<int:movie_id>/reviews/submit/', views.submit_review, name='submit_review'),
    path('reviews/<int:review_id>/edit/', views.edit_review, name='edit_review'),
    path('reviews/<int:review_id>/delete/', views.delete_review, name='delete_review'),
    path('reviews/<int:review_id>/report/', views.report_review, name='report_review'),
    path('theater/<int:theater_id>/seats/book/', views.book_seats, name='book_seats'),
    path('theater/<int:theater_id>/seats/availability/', views.seat_availability_api, name='seat_availability_api'),
    path('theater/<int:theater_id>/seats/reserve-api/', views.reserve_seats_api, name='reserve_seats_api'),
    path('reservations/<uuid:reservation_id>/release/', views.release_reservation_view, name='release_reservation'),
    path('reservations/<uuid:reservation_id>/checkout/', views.reservation_checkout_view, name='reservation_checkout'),
    path('reservations/<uuid:reservation_id>/pay/', views.initiate_payment_view, name='initiate_payment'),
    path('payments/<uuid:payment_id>/callback/', views.payment_callback_view, name='payment_callback'),
    path('payments/webhook/', views.payment_webhook_view, name='payment_webhook'),
    path('payments/<uuid:payment_id>/success/', views.payment_success_view, name='payment_success'),
    path('payments/<uuid:payment_id>/failure/', views.payment_failure_view, name='payment_failure'),
    path('payments/<uuid:payment_id>/pay-now/', views.pay_pending_transaction_view, name='pay_pending_transaction'),
    path('bookings/<int:booking_id>/cancel/', views.cancel_booking_view, name='cancel_booking'),
    path('bookings/<int:booking_id>/delete/', views.delete_booking_view, name='delete_booking'),
    path('bookings/delete-bulk/', views.delete_bulk_bookings_view, name='delete_bulk_bookings'),

    # Backward-compatible custom admin routes (retaining every /movies/admin/... URL)
    path('admin/', include('movies.admin_urls')),

    path('tickets/verify/<str:token>/', views.verify_ticket_view, name='verify_ticket'),
    path('bookings/<int:booking_id>/ticket/', views.download_ticket_view, name='download_ticket'),
    path('bookings/ref/<str:booking_reference>/ticket/', views.download_ticket_by_ref_view, name='download_ticket_by_ref'),
]