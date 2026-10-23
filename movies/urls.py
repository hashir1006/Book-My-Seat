from django.urls import path
from . import views

urlpatterns = [
    path('', views.movie_list, name='movie_list'),
    path('<int:movie_id>/', views.movie_detail, name='movie_detail'),
    path('<int:movie_id>/theaters/', views.theater_list, name='theater_list'),
    path('<int:movie_id>/reviews/submit/', views.submit_review, name='submit_review'),
    path('reviews/<int:review_id>/edit/', views.edit_review, name='edit_review'),
    path('reviews/<int:review_id>/report/', views.report_review, name='report_review'),
    path('theater/<int:theater_id>/seats/book/', views.book_seats, name='book_seats'),
    path('theater/<int:theater_id>/seats/availability/', views.seat_availability_api, name='seat_availability_api'),
    path('theater/<int:theater_id>/seats/reserve-api/', views.reserve_seats_api, name='reserve_seats_api'),
    path('reservations/<uuid:reservation_id>/release/', views.release_reservation_view, name='release_reservation'),
    path('reservations/<uuid:reservation_id>/checkout/', views.reservation_checkout_view, name='reservation_checkout'),
]