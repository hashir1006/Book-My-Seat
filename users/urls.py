from django.urls import path
from .views import (
    register, login_view, profile, reset_password, home, my_bookings_view,
    send_email_otp_view, verify_email_otp_view, email_verification_view,
    admin_login_view, check_username_view, update_verification_email_view,
    logout_view
)
from django.contrib.auth import views as auth_views

urlpatterns = [
    path('',home,name='home'),
    path('register/', register, name='register'),
    path('check-username/', check_username_view, name='check_username'),
    path('login/', login_view, name='login'),
    path('admin-login/', admin_login_view, name='admin_login'),
    path('profile/', profile, name='profile'),
    path('my-bookings/', my_bookings_view, name='my_bookings'),
    path('send-email-otp/', send_email_otp_view, name='send_email_otp'),
    path('verify-email-otp/', verify_email_otp_view, name='verify_email_otp'),
    path('update-verification-email/', update_verification_email_view, name='update_verification_email'),
    path('email-verification/', email_verification_view, name='email_verification'),
    path('reset-password/', reset_password, name='reset-password'),
    path('logout/', logout_view, name='logout'),
    path('password-reset/',
         auth_views.PasswordResetView.as_view(template_name='users/reset_password.html'),
         name='password_reset'),
    path('password-reset/done/',
         auth_views.PasswordResetDoneView.as_view(template_name='users/password_reset_done.html'),
         name='password_reset_done'),
    path('password-reset-confirm/<uidb64>/<token>/',
         auth_views.PasswordResetConfirmView.as_view(template_name='users/password_reset_confirm.html'),
         name='password_reset_confirm'),
    path('password-reset-complete/',
         auth_views.PasswordResetCompleteView.as_view(template_name='users/password_reset_complete.html'),
         name='password_reset_complete'),
]
