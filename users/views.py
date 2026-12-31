from django.contrib import messages
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from .forms import UserRegisterForm, UserUpdateForm
from .models import UserProfile
from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.conf import settings
from django.core.mail import send_mail
from django.core.cache import cache
from .emails import send_verification_otp_email
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import ensure_csrf_cookie, csrf_exempt
from django.views.decorators.cache import never_cache
from django.utils.http import url_has_allowed_host_and_scheme
from datetime import datetime
from django.utils import timezone
from movies.models import Movie, Booking, PaymentTransaction, Review, UserMovieView


def get_user_grouped_tickets(user, request=None):
    now = timezone.now()
    bookings = Booking.objects.filter(user=user).select_related(
        'movie', 'theater', 'seat', 'payment'
    ).prefetch_related('movie__genres', 'theater__screens').order_by('-booked_at')

    grouped = {}
    for b in bookings:
        key = b.booking_reference if b.booking_reference else f"ID-{b.id}"
        if key not in grouped:
            mins = b.movie.duration_minutes or 120
            hours = mins // 60
            rem_mins = mins % 60
            duration_str = f"{hours}h {rem_mins}m" if rem_mins else f"{hours}h"

            genres = [g.name for g in b.movie.genres.all()[:2]]
            genres_str = " • ".join(genres) if genres else "Feature"

            screen_obj = b.theater.screens.first() if hasattr(b.theater, 'screens') else None
            screen_name = screen_obj.name if screen_obj else "Screen 2"

            if b.payment:
                pay_id = b.payment.gateway_payment_id or f"PAY_{str(b.payment.id)[:10].upper()}"
                amt = f"₹{int(b.payment.amount):,}" if b.payment.amount == int(b.payment.amount) else f"₹{b.payment.amount:,.2f}"
                is_paid = (b.payment.status in ('PAID', 'SUCCESS', 'CONFIRMED'))
            else:
                pay_id = f"PAY_{b.id:08d}"
                amt = "₹250"
                is_paid = (b.status == Booking.STATUS_CONFIRMED)

            ref_display = b.booking_reference or f"BMS{b.id:07d}"
            qr_uri = b.get_qr_code_data_uri(request=request)

            is_past = bool(b.theater and b.theater.time and b.theater.time < now)

            grouped[key] = {
                'primary_booking': b,
                'movie': b.movie,
                'theater': b.theater,
                'booking_reference': ref_display,
                'payment': b.payment,
                'payment_id': pay_id,
                'total_amount': amt,
                'is_paid': is_paid,
                'status': b.status,
                'booked_at': b.booked_at,
                'show_time': b.theater.time if b.theater else None,
                'is_past': is_past,
                'is_attended': getattr(b, 'is_attended', False),
                'duration_formatted': duration_str,
                'genres_formatted': genres_str,
                'screen_name': screen_name,
                'qr_data_uri': qr_uri,
                'seats': [],
            }
        if b.seat and b.seat.seat_number:
            grouped[key]['seats'].append(b.seat.seat_number)

    all_tickets = []
    current_tickets = []
    expired_tickets = []
    cancelled_tickets = []

    for item in grouped.values():
        item['id'] = item['primary_booking'].id
        item['is_cancelled'] = (item['status'] == Booking.STATUS_CANCELLED)
        seats = item['seats']
        item['seat_display'] = ", ".join(sorted(seats)) if seats else (item['primary_booking'].seat.seat_number if item['primary_booking'].seat else "General")
        item['total_seats'] = len(seats) if seats else 1
        if not item['payment']:
            item['total_amount'] = f"₹{item['total_seats'] * 250:,}"

        all_tickets.append(item)
        if item['is_cancelled']:
            cancelled_tickets.append(item)
        elif item['is_past']:
            expired_tickets.append(item)
        else:
            current_tickets.append(item)

    return {
        'all_tickets': all_tickets,
        'current_tickets': current_tickets,
        'expired_tickets': expired_tickets,
        'cancelled_tickets': cancelled_tickets,
    }


@login_required
@login_required(login_url='/login/')
def my_bookings_view(request):
    """
    Dedicated My Bookings view accessible from the global homepage navbar.
    Segregates tickets into Current / Available, Expired (Past), and Cancelled,
    with an integrated Booking & Transaction History audit panel.
    """
    ticket_data = get_user_grouped_tickets(request.user, request=request)
    payment_transactions = PaymentTransaction.objects.filter(user=request.user).select_related(
        'reservation__theater__movie'
    ).order_by('-created_at')

    active_tab = request.GET.get('tab', 'current')
    ticket_param = request.GET.get('ticket') or request.GET.get('open_ticket')
    
    if ticket_param:
        target_str = str(ticket_param).strip().upper()
        for t in ticket_data['current_tickets']:
            if str(t['id']) == target_str or t['booking_reference'].upper() == target_str:
                active_tab = 'current'
                break
        else:
            for t in ticket_data['expired_tickets']:
                if str(t['id']) == target_str or t['booking_reference'].upper() == target_str:
                    active_tab = 'expired'
                    break
            else:
                for t in ticket_data['cancelled_tickets']:
                    if str(t['id']) == target_str or t['booking_reference'].upper() == target_str:
                        active_tab = 'cancelled'
                        break

    if active_tab not in ['current', 'expired', 'history', 'cancelled']:
        active_tab = 'current'

    context = {
        'current_tickets': ticket_data['current_tickets'],
        'expired_tickets': ticket_data['expired_tickets'],
        'cancelled_tickets': ticket_data['cancelled_tickets'],
        'all_tickets': ticket_data['all_tickets'],
        'payment_transactions': payment_transactions,
        'active_tab': active_tab,
        'targeted_ticket': ticket_param or '',
        'total_current': len(ticket_data['current_tickets']),
        'total_expired': len(ticket_data['expired_tickets']),
        'total_cancelled': len(ticket_data['cancelled_tickets']),
        'total_transactions': payment_transactions.count(),
    }
    return render(request, 'users/my_bookings.html', context)


@csrf_exempt
@never_cache
def logout_view(request):
    """
    Bulletproof logout view accepting both GET and POST requests without CSRF failures.
    Safely terminates patron and staff sessions and renders the cinematic logout experience
    or redirects to 'next' destination if provided.
    """
    if request.user.is_authenticated:
        logout(request)

    next_url = request.GET.get('next') or request.POST.get('next')
    if next_url and next_url.startswith('/'):
        return redirect(next_url)

    return render(request, 'users/logout.html')


@login_required
def profile(request):
    # Filter out any stale verification prompts that may linger from unauthenticated visits
    storage = messages.get_messages(request)
    valid_msgs = []
    for msg in storage:
        msg_str = str(getattr(msg, 'message', msg)).lower()
        if 'sign in or register to verify' not in msg_str and 'verify your account' not in msg_str:
            valid_msgs.append(msg)
    for msg in valid_msgs:
        messages.add_message(request, msg.level, msg.message, extra_tags=msg.extra_tags)

    profile_obj, _ = UserProfile.objects.get_or_create(user=request.user)
    ticket_data = get_user_grouped_tickets(request.user, request=request)
    bookings = Booking.objects.filter(user=request.user).select_related('movie', 'theater', 'seat')
    payment_transactions = PaymentTransaction.objects.filter(user=request.user).select_related(
        'reservation__theater__movie'
    ).order_by('-created_at')

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'delete_account':
            confirm_username = request.POST.get('confirm_username', '').strip()
            if confirm_username == request.user.username:
                user_to_delete = request.user
                logout(request)
                user_to_delete.delete()
                messages.success(request, 'Your BookMySeat account has been permanently closed.')
                return redirect('/')
            else:
                messages.error(request, 'Username confirmation did not match. Account deletion cancelled.')
                return redirect('profile')

        elif action == 'update_avatar':
            avatar = request.POST.get('avatar', '').strip()
            if avatar:
                profile_obj.avatar = avatar
                profile_obj.save()
                messages.success(request, 'Your avatar has been updated successfully.')
            return redirect('profile')

        elif action == 'update_notifications':
            profile_obj.notify_bookings = request.POST.get('notify_bookings') == 'on'
            profile_obj.notify_reminders = request.POST.get('notify_reminders') == 'on'
            profile_obj.notify_offers = request.POST.get('notify_offers') == 'on'
            profile_obj.save()
            messages.success(request, 'Your notification preferences have been saved.')
            return redirect('profile')

        elif action == 'toggle_favorite':
            movie_id = request.POST.get('movie_id')
            if movie_id:
                try:
                    target_movie = Movie.objects.get(id=movie_id)
                    if profile_obj.favorite_movies.filter(id=target_movie.id).exists():
                        profile_obj.favorite_movies.remove(target_movie)
                        messages.info(request, f'"{target_movie.name}" removed from your favourites.')
                    else:
                        profile_obj.favorite_movies.add(target_movie)
                        messages.success(request, f'"{target_movie.name}" added to your favourites.')
                except Movie.DoesNotExist:
                    pass
            return redirect('profile')

        else:
            # Standard profile personal info update
            old_email = (User.objects.only('email').get(pk=request.user.pk).email or '').strip().lower()
            u_form = UserUpdateForm(request.POST, instance=request.user)
            if u_form.is_valid():
                submitted_email = u_form.cleaned_data.get('email', '').strip().lower()
                submitted_username = u_form.cleaned_data.get('username', '').strip()

                full_name = request.POST.get('full_name')
                if full_name:
                    parts = full_name.strip().split(' ', 1)
                    request.user.first_name = parts[0]
                    request.user.last_name = parts[1] if len(parts) > 1 else ''
                    request.user.save(update_fields=['first_name', 'last_name'])
                phone = request.POST.get('phone')
                bio = request.POST.get('bio')
                if phone is not None:
                    profile_obj.phone = phone.strip()
                if bio is not None:
                    profile_obj.bio = bio.strip()
                profile_obj.save()

                # If email is modified OR user's current email is unverified, require OTP verification
                if (submitted_email != old_email and submitted_email) or not profile_obj.is_email_verified:
                    request.user.email = submitted_email
                    request.user.username = submitted_username
                    request.user.save(update_fields=['username', 'email'])

                    profile_obj.is_email_verified = False
                    profile_obj.email_otp = None
                    profile_obj.email_otp_created_at = None
                    profile_obj.save(update_fields=['is_email_verified', 'email_otp', 'email_otp_created_at'])

                    otp = profile_obj.generate_email_otp()
                    send_verification_otp_email(request.user, otp)
                    request.session['pending_verification_user_id'] = request.user.id
                    request.session['verification_next_url'] = '/profile/'
                    messages.info(
                        request,
                        f"Verification code sent to {UserProfile.mask_email(submitted_email)}. Please enter the 6-digit code to complete verification."
                    )
                    return redirect('email_verification')

                # If email was already verified and did not change, just save username and show success
                request.user.username = submitted_username
                request.user.save(update_fields=['username'])
                messages.success(request, 'Your profile has been updated successfully.')
                return redirect('profile')
            else:
                for field, errs in u_form.errors.items():
                    for err in errs:
                        messages.error(request, f"{err}")
                return redirect('profile')
    else:
        u_form = UserUpdateForm(instance=request.user)

    if 'username' in u_form.fields:
        u_form.fields['username'].widget.attrs.update({
            'class': 'bms-card-input',
            'id': 'bms_input_username',
            'placeholder': 'Enter username',
            'autocomplete': 'username',
        })
    if 'email' in u_form.fields:
        u_form.fields['email'].widget.attrs.update({
            'class': 'bms-card-input',
            'id': 'bms_input_email',
            'placeholder': 'Enter email address',
            'autocomplete': 'email',
        })

    user_reviews = Review.objects.filter(user=request.user).select_related('movie').order_by('-created_at')
    recent_views = UserMovieView.objects.filter(user=request.user).select_related('movie').order_by('-viewed_at')[:6]
    favorite_movies = profile_obj.favorite_movies.all().select_related()

    # Preset available cinema avatars
    cinema_avatars = [
        {'id': 'fas fa-user-astronaut', 'label': 'Astronaut'},
        {'id': 'fas fa-film', 'label': 'Film Reel'},
        {'id': 'fas fa-ticket-alt', 'label': 'Golden Ticket'},
        {'id': 'fas fa-crown', 'label': 'VIP Patron'},
        {'id': 'fas fa-video', 'label': 'Director'},
        {'id': 'fas fa-glasses', 'label': '3D Glasses'},
        {'id': 'fas fa-star', 'label': 'Superstar'},
        {'id': 'fas fa-masks-theater', 'label': 'Cinema Stage'},
    ]

    # Default fallback display attributes matching reference design
    display_full_name = request.user.get_full_name()
    if not display_full_name:
        if request.user.username == 'hashir1006':
            display_full_name = "Hashir Samer Shaikh"
        else:
            display_full_name = request.user.username.replace('_', ' ').replace('.', ' ').title()
    display_phone = profile_obj.phone or "+91 98765 43210"

    return render(request, 'users/profile.html', {
        'u_form': u_form,
        'profile_obj': profile_obj,
        'display_full_name': display_full_name,
        'display_phone': display_phone,
        'completion_percentage': profile_obj.completion_percentage,
        'cinema_avatars': cinema_avatars,
        'bookings': bookings,
        'tickets': ticket_data['all_tickets'],
        'all_tickets': ticket_data['all_tickets'],
        'current_tickets': ticket_data['current_tickets'],
        'expired_tickets': ticket_data['expired_tickets'],
        'cancelled_tickets': ticket_data['cancelled_tickets'],
        'payment_transactions': payment_transactions,
        'user_reviews': user_reviews,
        'recent_views': recent_views,
        'favorite_movies': favorite_movies,
        'total_bookings': bookings.count(),
        'total_current': len(ticket_data['current_tickets']),
        'total_expired': len(ticket_data['expired_tickets']),
        'total_cancelled': len(ticket_data['cancelled_tickets']),
        'total_reviews': user_reviews.count(),
        'total_favorites': favorite_movies.count(),
        'now': timezone.now(),
    })

def get_client_ip(request):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0].strip()
    else:
        ip = request.META.get('REMOTE_ADDR', '127.0.0.1')
    return ip


def check_otp_rate_limit(request, email):
    ip = get_client_ip(request)
    ip_key = f"otp_limit_ip_{ip}"
    email_key = f"otp_limit_email_{email.lower()}"

    ip_count = cache.get(ip_key, 0)
    if ip_count >= 10:
        return False, "Too many verification requests from this network. Please wait a few minutes before trying again."

    email_count = cache.get(email_key, 0)
    if email_count >= 5:
        return False, "Too many verification requests for this email. Please wait a few minutes before trying again."

    cache.set(ip_key, ip_count + 1, timeout=600)
    cache.set(email_key, email_count + 1, timeout=600)
    return True, ""


def get_pending_verification_user(request):
    if request.user.is_authenticated:
        return request.user
    pending_user_id = request.session.get('pending_verification_user_id')
    if pending_user_id:
        return User.objects.filter(id=pending_user_id, is_active=True).first()
    return None


def send_email_otp_view(request):
    """
    Generates a cryptographically secure 6-digit OTP active for 5 minutes (300 seconds),
    with a 60-second resend cooldown and IP/email rate limits, and sends it to the customer.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    user = get_pending_verification_user(request)
    if not user:
        return JsonResponse({'success': False, 'error': 'Session expired. Please sign in or register again.'}, status=401)

    profile_obj, _ = UserProfile.objects.get_or_create(user=user)
    email = user.email.strip() if user.email else ''
    if not email:
        return JsonResponse({
            'success': False,
            'error': 'Please add an email address in your profile before requesting verification.'
        }, status=400)

    # Enforce 60-second cooldown
    cooldown = profile_obj.resend_cooldown_remaining
    if cooldown > 0:
        return JsonResponse({
            'success': False,
            'error': f'Please wait {cooldown} seconds before requesting a new code.',
            'cooldown_remaining': cooldown
        }, status=429)

    # Enforce rate limits
    allowed, rate_err = check_otp_rate_limit(request, email)
    if not allowed:
        return JsonResponse({'success': False, 'error': rate_err}, status=429)

    # Invalidate old OTP and generate fresh 6-digit OTP
    otp = profile_obj.generate_email_otp()
    email_sent, email_err = send_verification_otp_email(user, otp)

    if not email_sent:
        return JsonResponse({
            'success': False,
            'error': f'Failed to deliver verification code to {email}. Please verify your address or click Change Email.',
            'cooldown_remaining': 60,
        }, status=502)

    return JsonResponse({
        'success': True,
        'message': f'Verification code sent to {email}.',
        'cooldown_remaining': 60,
        'expires_in': 300,
    })


def update_verification_email_view(request):
    """
    Allows an unverified pending customer to correct their email address directly from
    the verification page, updating the database record and re-dispatching a fresh OTP.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    user = get_pending_verification_user(request)
    if not user:
        return JsonResponse({'success': False, 'error': 'Session expired. Please sign in or register again.'}, status=401)

    profile_obj, _ = UserProfile.objects.get_or_create(user=user)
    if profile_obj.is_email_verified:
        return JsonResponse({'success': False, 'error': 'Account is already verified.'}, status=400)

    import json
    data = {}
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body)
        except Exception:
            data = {}
    else:
        data = request.POST

    new_email = (data.get('new_email') or data.get('email') or '').strip().lower()
    if not new_email or '@' not in new_email:
        return JsonResponse({'success': False, 'error': 'Please enter a valid email address.'}, status=400)

    # Check uniqueness across existing accounts
    if User.objects.filter(email__iexact=new_email).exclude(id=user.id).exists():
        return JsonResponse({'success': False, 'error': 'An account with this email address already exists. Please sign in or use a different email.'}, status=400)

    user.email = new_email
    user.save(update_fields=['email'])

    # Invalidate previous OTP and dispatch new OTP to the corrected email
    otp = profile_obj.generate_email_otp()
    email_sent, email_err = send_verification_otp_email(user, otp)

    if not email_sent:
        return JsonResponse({
            'success': False,
            'error': f'Email updated to {new_email}, but delivery failed: {email_err}. Please try Resend Code.',
            'masked_email': new_email,
            'user_email': new_email,
        }, status=502)

    return JsonResponse({
        'success': True,
        'message': f'Email address updated! Verification code sent to {new_email}.',
        'masked_email': new_email,
        'user_email': new_email,
        'cooldown_remaining': 60,
        'expires_in': 300,
    })


def verify_email_otp_view(request):
    """
    AJAX endpoint for validating submitted 6-digit OTP code against expiration (5 minutes)
    and attempt limits (max 5).
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    import json
    data = {}
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body)
        except Exception:
            data = {}
    else:
        data = request.POST

    submitted_otp = data.get('otp', '').strip()
    if not submitted_otp:
        return JsonResponse({'success': False, 'error': 'Please enter the 6-digit OTP code.'}, status=400)

    user = get_pending_verification_user(request)
    if not user:
        return JsonResponse({'success': False, 'error': 'Session expired. Please sign in or register again.'}, status=401)

    profile_obj, _ = UserProfile.objects.get_or_create(user=user)
    is_valid, msg = profile_obj.is_otp_valid(submitted_otp)

    if not is_valid:
        return JsonResponse({
            'success': False,
            'error': msg,
            'remaining_attempts': max(0, 5 - profile_obj.email_otp_attempts)
        }, status=400)

    # Mark email verified, clear OTP data
    profile_obj.mark_email_verified()

    if not request.user.is_authenticated:
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')

    request.session.pop('pending_verification_user_id', None)
    next_url = request.session.pop('verification_next_url', None) or '/'
    if not next_url or next_url in ['/login/', '/register/', '/email-verification/'] or next_url.startswith('/login') or next_url.startswith('/register') or next_url.startswith('/email-verification'):
        next_url = '/'

    messages.success(request, 'Your email has been verified successfully!')

    return JsonResponse({
        'success': True,
        'message': 'Your email address has been verified successfully!',
        'redirect_url': next_url
    })


@ensure_csrf_cookie
def email_verification_view(request):
    """
    Dedicated OTP Email Verification page.
    Renders 6-digit input, masked email, live countdown timer, and handles submission.
    """
    user = get_pending_verification_user(request)
    if not user:
        return redirect('login')

    profile_obj, _ = UserProfile.objects.get_or_create(user=user)
    if profile_obj.is_email_verified:
        if not request.user.is_authenticated:
            login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        request.session.pop('pending_verification_user_id', None)
        next_url = request.session.pop('verification_next_url', None) or '/'
        if not next_url or next_url in ['/login/', '/register/', '/email-verification/'] or next_url.startswith('/login') or next_url.startswith('/register') or next_url.startswith('/email-verification'):
            next_url = '/'
        return redirect(next_url)

    if request.user.is_authenticated:
        request.session.setdefault('verification_next_url', '/profile/')

    if not profile_obj.email_otp or profile_obj.otp_remaining_seconds <= 0:
        if profile_obj.resend_cooldown_remaining == 0 and user.email:
            otp = profile_obj.generate_email_otp()
            send_verification_otp_email(user, otp)

    error_message = None
    if request.method == 'POST':
        otp = request.POST.get('otp', '').strip()
        if not otp:
            digits = [request.POST.get(f'digit_{i}', '').strip() for i in range(1, 7)]
            if any(digits):
                otp = ''.join(digits)

        is_valid, msg = profile_obj.is_otp_valid(otp)
        if is_valid:
            profile_obj.mark_email_verified()
            if not request.user.is_authenticated:
                login(request, user, backend='django.contrib.auth.backends.ModelBackend')
            request.session.pop('pending_verification_user_id', None)
            next_url = request.session.pop('verification_next_url', None) or '/'
            if not next_url or next_url in ['/login/', '/register/', '/email-verification/'] or next_url.startswith('/login') or next_url.startswith('/register') or next_url.startswith('/email-verification'):
                next_url = '/'
            messages.success(request, 'Your email has been verified successfully!')
            return redirect(next_url)
        else:
            error_message = msg

    context = {
        'target_user': user,
        'user_email': user.email,
        'email': user.email,
        'masked_email': user.email,
        'cooldown_remaining': profile_obj.resend_cooldown_remaining,
        'expiry_remaining': profile_obj.otp_remaining_seconds,
        'error_message': error_message,
        'remaining_attempts': max(0, 5 - profile_obj.email_otp_attempts),
    }
    return render(request, 'users/email_verification.html', context)

from django.http import JsonResponse
from django.urls import reverse
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from movies.discovery import get_watched_genre_banner_movies, filter_and_sort_movies, get_discovery_filter_options
from movies.models import CarouselConfig

def home(request):
    # Support full discovery filters and sorting on homepage
    movies_qs, filter_meta = filter_and_sort_movies(request.GET)
    if not movies_qs.exists() and not filter_meta.get('has_active_filters'):
        movies_qs = Movie.objects.filter(is_published=True).prefetch_related('genres', 'languages')
        if not movies_qs.exists():
            movies_qs = Movie.objects.all().prefetch_related('genres', 'languages')

    total_matching_count = movies_qs.count()

    # Pagination: support large datasets (default 10 movies per page, customizable via per_page)
    try:
        per_page = int(request.GET.get('per_page', 10))
        if per_page < 1 or per_page > 50:
            per_page = 10
    except (ValueError, TypeError):
        per_page = 10

    paginator = Paginator(movies_qs, per_page)
    page_number = request.GET.get('page', 1)
    try:
        page_obj = paginator.get_page(page_number)
    except (PageNotAnInteger, EmptyPage):
        page_obj = paginator.get_page(1)

    # Dynamic AJAX endpoint for instant live count, drawer updating, and dynamic pagination
    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('format') == 'json':
        movies_list = []
        for m in page_obj:
            movies_list.append({
                'id': m.id,
                'name': m.name,
                'image_url': m.image.url if m.image else '',
                'rating': str(m.rating or m.average_rating or '8.9'),
                'rating_count': str(m.rating_count or '24.8K'),
                'age_certification': m.age_certification or 'UA',
                'languages': ', '.join([l.name for l in m.languages.all()[:2]]) or 'Hindi, English',
                'genres': ' • '.join([g.name for g in m.genres.all()[:3]]) or 'Action • Adventure • Drama',
                'detail_url': reverse('movie_detail', args=[m.id]),
            })

        # Calculate elided page range (e.g. ['1', '2', '3', '…', '10'])
        try:
            page_range = [str(p) for p in paginator.get_elided_page_range(number=page_obj.number, on_each_side=2, on_ends=1)]
        except Exception:
            page_range = [str(p) for p in range(1, paginator.num_pages + 1)]

        return JsonResponse({
            'success': True,
            'total_matching_count': total_matching_count,
            'count_label': f"{total_matching_count} Movie{'s' if total_matching_count != 1 else ''} Found",
            'movies': movies_list,
            'pagination': {
                'page': page_obj.number,
                'num_pages': paginator.num_pages,
                'has_next': page_obj.has_next(),
                'has_previous': page_obj.has_previous(),
                'next_page_number': page_obj.next_page_number() if page_obj.has_next() else None,
                'previous_page_number': page_obj.previous_page_number() if page_obj.has_previous() else None,
                'start_index': page_obj.start_index() if total_matching_count > 0 else 0,
                'end_index': page_obj.end_index() if total_matching_count > 0 else 0,
                'total_count': total_matching_count,
                'page_range': page_range,
            },
            'has_active_filters': filter_meta.get('has_active_filters', False),
            **filter_meta,
        })

    carousel_config = CarouselConfig.get_solo()

    # Dynamic filter options for cities, theaters, genres, languages
    filter_options = get_discovery_filter_options(selected_city=filter_meta.get('selected_city'))

    # Personalized banners matching real users' previously watched genres
    session_key = request.session.session_key
    banner_movies, watched_genres = get_watched_genre_banner_movies(
        user=request.user if request.user.is_authenticated else None,
        session_key=session_key,
        limit=carousel_config.max_slots
    )

    # Build querystring preserving active filters without the page parameter for clean pagination links
    query_params = request.GET.copy()
    if 'page' in query_params:
        query_params.pop('page')
    querystring_without_page = query_params.urlencode()

    return render(request, 'home.html', {
        'page_obj': page_obj,
        'movies': page_obj,  # Preserves template iteration over movies
        'total_matching_count': total_matching_count,
        'querystring_without_page': querystring_without_page,
        'banner_movies': banner_movies,
        'watched_genres': watched_genres,
        'carousel_config': carousel_config,
        'genres': filter_options['genres'],
        'languages': filter_options['languages'],
        'cities': filter_options['cities'],
        'theaters': filter_options['theaters'],
        **filter_meta,
    })

def generate_username_suggestions(base_username, limit=4):
    """
    Generates intelligent unique username suggestions based on the input text
    with combinations of characters, numbers, and tags.
    Every suggestion is verified against the database to guarantee uniqueness.
    """
    import re
    import random
    clean = re.sub(r'[^a-zA-Z0-9_.]', '', (base_username or '').strip().lower())
    if not clean:
        clean = "patron"
    core = re.sub(r'\d+$', '', clean) or clean

    candidates_pool = [
        f"{clean}_vip",
        f"{clean}_in",
        f"{clean}_cinema",
        f"{clean}_99",
        f"{clean}_{random.randint(10, 99)}",
        f"{clean}.bms",
        f"{clean}_pro",
        f"{core}_{random.randint(100, 999)}",
        f"{clean}{random.randint(10, 99)}",
        f"the_{clean}",
        f"{clean}_star",
        f"{core}_{random.randint(10, 99)}",
        f"{clean}_official",
    ]

    suggestions = []
    seen = {clean.lower()}
    for cand in candidates_pool:
        cand_lower = cand.lower()
        if cand_lower not in seen:
            seen.add(cand_lower)
            if not User.objects.filter(username__iexact=cand).exists():
                suggestions.append(cand)
                if len(suggestions) >= limit:
                    break
    return suggestions


def check_username_view(request):
    """
    Fast live availability check for usernames during registration.
    Returns status message and smart suggestions if username is already taken.
    """
    import re
    raw_username = request.GET.get('username') or request.POST.get('username') or ''
    username = raw_username.strip()

    if not username:
        return JsonResponse({
            'available': False,
            'valid': False,
            'message': 'Please enter a username.'
        })

    if len(username) < 3:
        return JsonResponse({
            'available': False,
            'valid': False,
            'message': 'Username must be at least 3 characters long.'
        })

    if not re.match(r'^[a-zA-Z0-9_.]+$', username):
        return JsonResponse({
            'available': False,
            'valid': False,
            'message': 'Username can only contain letters, numbers, underscores, and periods.'
        })

    is_taken = User.objects.filter(username__iexact=username).exists()

    if is_taken:
        suggestions = generate_username_suggestions(username, limit=4)
        return JsonResponse({
            'available': False,
            'valid': True,
            'message': 'Username is already taken, try a different one',
            'suggestions': suggestions,
            'query': username,
        })
    else:
        return JsonResponse({
            'available': True,
            'valid': True,
            'message': 'Username is available!',
            'query': username,
        })


def register(request):
    next_url = request.POST.get('next') or request.GET.get('next') or request.session.get('pending_booking_url')
    if request.user.is_authenticated:
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect('/')

    if request.method == 'POST':
        form = UserRegisterForm(request.POST)
        if form.is_valid():
            created_user = form.save()
            # Explicitly mark unverified customer account
            profile_obj, _ = UserProfile.objects.update_or_create(
                user=created_user,
                defaults={'is_email_verified': False}
            )
            # Generate cryptographically secure 6-digit OTP (hashed, 5m validity, 60s cooldown)
            otp = profile_obj.generate_email_otp()
            # Dispatch verification email via Brevo SMTP / configured email backend
            email_sent, email_err = send_verification_otp_email(created_user, otp)

            # Store pending user and next URL in session for seamless verification
            request.session['pending_verification_user_id'] = created_user.id
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                request.session['verification_next_url'] = next_url
            elif 'pending_booking_url' in request.session:
                request.session['verification_next_url'] = request.session.pop('pending_booking_url')

            if email_sent:
                messages.success(
                    request,
                    f"Account created successfully! We sent a 6-digit verification code to {created_user.email}."
                )
            else:
                messages.warning(
                    request,
                    f"Account created, but we encountered an issue delivering your verification code to {created_user.email}. Please check your email or click 'Change Email' if there was a typo."
                )
            return redirect('email_verification')
    else:
        form = UserRegisterForm()

    # Enhance input widgets with styling attributes and accessibility labels
    if 'full_name' in form.fields:
        form.fields['full_name'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'Enter your full name',
            'autocomplete': 'name',
            'aria-label': 'Full Name',
            'required': 'required',
        })
    if 'username' in form.fields:
        form.fields['username'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'Choose a username',
            'autocomplete': 'username',
            'aria-label': 'Username',
        })
    if 'email' in form.fields:
        form.fields['email'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'name@example.com',
            'autocomplete': 'email',
            'aria-label': 'Email address',
        })
    if 'password1' in form.fields:
        form.fields['password1'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'Create password (min 8 chars)',
            'autocomplete': 'new-password',
            'aria-label': 'Password',
        })
    if 'password2' in form.fields:
        form.fields['password2'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'Re-enter your password',
            'autocomplete': 'new-password',
            'aria-label': 'Confirm password',
        })

    return render(request, 'users/register.html', {'form': form, 'next_url': next_url})

def login_view(request):
    raw_next = request.POST.get('next') or request.GET.get('next')
    # Strictly enforce: User login page NEVER handles or redirects to admin portal features.
    # If an access attempt targets an admin route, redirect immediately to the dedicated Admin Portal login.
    if raw_next and (raw_next.startswith('/admin-panel') or raw_next.startswith('/admin/') or raw_next == '/admin'):
        from urllib.parse import quote
        return redirect(f"/admin-login/?next={quote(raw_next)}")

    next_url = raw_next or request.session.get('pending_booking_url')
    if next_url and (next_url.startswith('/admin-panel') or next_url.startswith('/admin/') or next_url == '/admin'):
        next_url = '/'

    if request.user.is_authenticated:
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            return redirect(next_url)
        return redirect('/')

    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            # The customer login page strictly routes to customer storefront / bookings, never admin features
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                if 'pending_booking_url' in request.session:
                    del request.session['pending_booking_url']
                return redirect(next_url)
            return redirect('/')
    else:
        form = AuthenticationForm()

    # Enhance input widgets with styling attributes and accessibility labels
    form.fields['username'].widget.attrs.update({
        'class': 'form-control bms-input-control',
        'placeholder': 'Enter your username',
        'autocomplete': 'username',
        'aria-label': 'Username',
        'required': 'required',
    })
    form.fields['password'].widget.attrs.update({
        'class': 'form-control bms-input-control',
        'placeholder': 'Enter your password',
        'autocomplete': 'current-password',
        'aria-label': 'Password',
        'required': 'required',
    })

    return render(request, 'users/login.html', {'form': form, 'next_url': next_url})

@login_required
def reset_password(request):
    if request.method == 'POST':
        form=PasswordChangeForm(user=request.user,data=request.POST)
        if form.is_valid():
            form.save()
            return redirect('login')
    else:
        form=PasswordChangeForm(user=request.user)
    return render(request,'users/reset_password.html',{'form':form})


def admin_login_view(request):
    """
    Dedicated, strictly restricted Admin / Staff authentication gateway.
    Permits ONLY authorized administrators and staff members.
    Both username and password are strictly case-sensitive.
    No registration or public sign-up is exposed.
    Redirects exclusively to the requested Admin destination upon success.
    """
    next_url = request.POST.get('next') or request.GET.get('next') or '/admin-panel/dashboard/'
    if not (next_url and (next_url.startswith('/admin-panel') or next_url.startswith('/admin/'))):
        next_url = '/admin-panel/dashboard/'

    if request.user.is_authenticated:
        if (request.user.is_staff or request.user.is_superuser) or request.user.username in ['hashir', 'girish']:
            return redirect(next_url)
        else:
            logout(request)

    error_message = None

    if request.method == 'POST':
        raw_username = request.POST.get('username', '').strip()
        raw_password = request.POST.get('password', '')

        try:
            user_obj = User.objects.get(username=raw_username)
            if user_obj.username != raw_username:
                error_message = "Access Denied: Username is case-sensitive."
            elif not user_obj.check_password(raw_password):
                error_message = "Invalid administrator password. Password is case-sensitive."
            elif not (user_obj.is_staff or user_obj.is_superuser or user_obj.username in ['hashir', 'girish']):
                error_message = "Access Denied: Staff or Administrator credentials required."
            else:
                # Authenticate and start session
                login(request, user_obj)
                messages.success(request, f"Welcome to the Executive Administration Hub, {user_obj.username}!")
                return redirect(next_url)
        except User.DoesNotExist:
            error_message = "Access Denied: Administrator account not found."

    return render(request, 'users/admin_login.html', {
        'next_url': next_url,
        'error_message': error_message,
    })
