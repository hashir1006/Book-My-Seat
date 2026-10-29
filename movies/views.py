from datetime import timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse, HttpResponseBadRequest, HttpResponse, HttpResponseForbidden
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Avg
from django.utils import timezone
from .models import (
    Movie, Theater, Seat, Booking,
    Review, ReviewReport, Genre, Language, ShowSchedule,
    ShowSeat, SeatReservation, PaymentTransaction, PaymentEventLog,
    ensure_show_seats_exist, reclaim_expired_holds, reserve_seats,
    verify_razorpay_signature, verify_razorpay_webhook_signature,
    create_razorpay_order_payload, confirm_booking_for_payment,
    refund_payment_and_cancel_booking
)
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from .forms import ReviewForm, ReviewReportForm
from .analytics import (
    parse_date_range,
    get_admin_dashboard_metrics,
    get_revenue_and_booking_trends,
    get_theater_occupancy_stats,
    get_most_booked_movies,
    get_peak_booking_hours,
    generate_analytics_csv_response
)
from .discovery import (
    filter_and_sort_movies,
    get_discovery_filter_options,
    record_movie_view,
    get_personalized_recommendations
)
from .tickets import generate_ticket_pdf



def movie_list(request):
    """
    Public movie discovery catalogue with multi-facet filters (genre, language, city, theater,
    release date, rating, showtime availability), allowlisted sorting, pagination, and recommendations.
    """
    movies_qs, filter_meta = filter_and_sort_movies(request.GET)

    # Distinct matching results count
    total_matching_count = movies_qs.count()

    # Pagination: 12 movies per page
    paginator = Paginator(movies_qs, 12)
    page_number = request.GET.get('page', 1)
    try:
        page_obj = paginator.get_page(page_number)
    except (PageNotAnInteger, EmptyPage):
        page_obj = paginator.get_page(1)

    # Dynamic filter choices
    options = get_discovery_filter_options(selected_city=filter_meta.get('selected_city'))

    # Multi-signal personalized recommendations
    session_key = request.session.session_key
    recommendations = get_personalized_recommendations(
        user=request.user if request.user.is_authenticated else None,
        session_key=session_key,
        limit=4
    )

    # Build querystring preserving active filters without the page parameter for clean pagination links
    query_params = request.GET.copy()
    if 'page' in query_params:
        query_params.pop('page')
    querystring_without_page = query_params.urlencode()

    context = {
        'page_obj': page_obj,
        'movies': page_obj,  # Preserves template iteration over movies
        'total_matching_count': total_matching_count,
        'recommendations': recommendations,
        'genres': options['genres'],
        'languages': options['languages'],
        'cities': options['cities'],
        'theaters': options['theaters'],
        'querystring_without_page': querystring_without_page,
        **filter_meta,
    }
    return render(request, 'movies/movie_list.html', context)


def get_user_review_eligibility(user, movie):
    """
    Evaluates whether an authenticated user is eligible to submit a review for the movie.
    Returns (can_review: bool, reason: str).
    
    Trustworthy server-side verification rule:
    1. User must be authenticated.
    2. User cannot submit duplicate reviews (one review per user per movie).
    3. User must have a confirmed, non-cancelled, non-refunded booking for this exact movie.
    4. The user's physical attendance must be verified (Booking.is_attended=True).
    5. The screening (theater.time) must have concluded (time <= now).
    """
    if not user or not user.is_authenticated:
        return False, "Have you watched this screening? Log in with your booking account to leave a verified review."

    if Review.objects.filter(movie=movie, user=user).exists():
        return False, "You have already reviewed this movie."

    user_bookings = Booking.objects.filter(user=user, movie=movie)
    if not user_bookings.exists():
        return False, "Only viewers with a confirmed booking and verified attendance may leave a review."

    # Check for confirmed bookings (strictly exclude cancelled)
    confirmed_bookings = user_bookings.filter(status=Booking.STATUS_CONFIRMED)
    if not confirmed_bookings.exists():
        return False, "Your booking was cancelled. Only confirmed attendees with completed screenings can submit a review."

    # Check for valid paid payment (strictly exclude refunded, pending, or failed payments)
    payment_ok = Q(payment__isnull=True) | Q(payment__status=PaymentTransaction.STATUS_PAID)
    valid_paid_bookings = confirmed_bookings.filter(payment_ok).exclude(
        payment__status__in=[
            PaymentTransaction.STATUS_REFUNDED,
            PaymentTransaction.STATUS_PENDING,
            PaymentTransaction.STATUS_FAILED,
        ]
    )
    if not valid_paid_bookings.exists():
        return False, "Your booking was refunded or payment is incomplete. Only confirmed attendees can submit a review."

    # Require physical attendance verification (Booking.is_attended=True)
    attended_bookings = valid_paid_bookings.filter(is_attended=True)
    if not attended_bookings.exists():
        return False, "Your ticket check-in has not been verified. Only viewers who have attended the screening can leave a review."

    # Check if screening has concluded
    now = timezone.now()
    completed_screenings = attended_bookings.filter(theater__time__lte=now)
    if completed_screenings.exists():
        return True, ""

    return False, "Your screening has not yet concluded. You can submit a review once your show has completed."


def get_similar_movies(movie, limit=6):
    """
    Recommends other movies sharing genres and/or languages.
    Ranking approach:
    1. Count of shared genres
    2. Bonus score for matching language
    3. Tie-breakers: average_rating (descending), release_date (descending)
    Excludes current movie and unpublished movies.
    """
    genre_ids = list(movie.genres.values_list('id', flat=True))
    lang_ids = list(movie.languages.values_list('id', flat=True))

    qs = Movie.objects.filter(is_published=True).exclude(id=movie.id)

    if genre_ids or lang_ids:
        condition = Q()
        if genre_ids:
            condition |= Q(genres__id__in=genre_ids)
        if lang_ids:
            condition |= Q(languages__id__in=lang_ids)

        filtered_qs = qs.filter(condition).distinct()

        genre_match = Count('genres', filter=Q(genres__id__in=genre_ids), distinct=True) if genre_ids else 0
        lang_match = Count('languages', filter=Q(languages__id__in=lang_ids), distinct=True) if lang_ids else 0

        similar = filtered_qs.annotate(
            genre_score=genre_match,
            lang_score=lang_match,
        ).order_by('-genre_score', '-lang_score', '-average_rating', '-release_date')[:limit]
        return list(similar)

    return list(qs.order_by('-average_rating', '-release_date')[:limit])


def get_trending_movies(current_movie_id=None, limit=6, days_window=30):
    """
    Trending calculation based on valid, confirmed, paid ticket bookings.
    Excludes pending, failed, cancelled, or refunded bookings.
    Excludes unpublished movies and the current movie.
    Uses a documented 30-day time window with graceful fallback to all-time confirmed bookings.
    """
    cutoff = timezone.now() - timedelta(days=days_window)

    base_qs = Movie.objects.filter(is_published=True)
    if current_movie_id:
        base_qs = base_qs.exclude(id=current_movie_id)

    recent_trending = list(
        base_qs.annotate(
            booking_count=Count(
                'bookings',
                filter=Q(
                    bookings__status=Booking.STATUS_CONFIRMED,
                    bookings__payment__status=PaymentTransaction.STATUS_PAID,
                    bookings__booked_at__gte=cutoff
                ),
                distinct=True
            )
        ).filter(booking_count__gt=0).order_by('-booking_count', '-average_rating', '-release_date')[:limit]
    )

    if len(recent_trending) >= limit:
        return recent_trending

    existing_ids = {m.id for m in recent_trending}
    if current_movie_id:
        existing_ids.add(current_movie_id)

    all_time = list(
        base_qs.exclude(id__in=existing_ids).annotate(
            booking_count=Count(
                'bookings',
                filter=Q(
                    bookings__status=Booking.STATUS_CONFIRMED,
                    bookings__payment__status=PaymentTransaction.STATUS_PAID
                ),
                distinct=True
            )
        ).order_by('-booking_count', '-average_rating', '-release_date')[:(limit - len(recent_trending))]
    )
    recent_trending.extend(all_time)
    return recent_trending


def get_recently_released_movies(current_movie_id=None, limit=6, days_window=90):
    """
    Calculates recently released movies strictly from actual release dates.
    - Excludes future unreleased movies (release_date <= today).
    - Recent window: past 90 days, with fallback to latest past releases.
    - Excludes unpublished movies and current movie.
    - Ordered with newest releases first.
    """
    today = timezone.localdate()
    window_start = today - timedelta(days=days_window)

    base_qs = Movie.objects.filter(
        is_published=True,
        release_date__isnull=False,
        release_date__lte=today  # Strictly exclude future releases
    )
    if current_movie_id:
        base_qs = base_qs.exclude(id=current_movie_id)

    recent = list(base_qs.filter(release_date__gte=window_start).order_by('-release_date', '-id')[:limit])
    if len(recent) >= limit:
        return recent

    existing_ids = {m.id for m in recent}
    if current_movie_id:
        existing_ids.add(current_movie_id)

    supplement = list(base_qs.exclude(id__in=existing_ids).order_by('-release_date', '-id')[:(limit - len(recent))])
    recent.extend(supplement)
    return recent


def movie_detail(request, movie_id):
    movie = get_object_or_404(
        Movie.objects.prefetch_related(
            'genres', 'languages', 'cast_members', 'gallery_posters',
            'reviews__user'
        ),
        id=movie_id
    )

    theaters = Theater.objects.filter(movie=movie).prefetch_related('seats')
    schedules = ShowSchedule.objects.filter(
        movie=movie,
        start_time__gte=timezone.now()
    ).select_related('screen__theater').order_by('start_time')

    # Exclude hidden reviews from public display
    public_reviews = movie.reviews.filter(is_hidden=False).select_related('user')
    user_review = None
    can_review, eligibility_reason = get_user_review_eligibility(request.user, movie)

    if request.user.is_authenticated:
        user_review = movie.reviews.filter(user=request.user).first()

    # Rating distribution breakdown based on active public reviews
    total_reviews = public_reviews.count()
    rating_breakdown = {i: 0 for i in range(1, 6)}
    for r in public_reviews:
        if 1 <= r.rating <= 5:
            rating_breakdown[r.rating] += 1

    # Recommendations
    similar_movies = get_similar_movies(movie, limit=6)
    trending_movies = get_trending_movies(current_movie_id=movie.id, limit=6)
    recently_released = get_recently_released_movies(current_movie_id=movie.id, limit=6)

    # Record recent view
    record_movie_view(request, movie)

    # Multi-signal personalized recommendations (excluding current movie)
    session_key = request.session.session_key
    personalized_recommendations = get_personalized_recommendations(
        user=request.user if request.user.is_authenticated else None,
        session_key=session_key,
        current_movie_id=movie.id,
        limit=6
    )

    review_form = ReviewForm()
    report_form = ReviewReportForm()

    context = {
        'movie': movie,
        'theaters': theaters,
        'schedules': schedules,
        'reviews': public_reviews,
        'user_review': user_review,
        'can_review': can_review,
        'eligibility_reason': eligibility_reason,
        'total_reviews': total_reviews,
        'rating_breakdown': rating_breakdown,
        'similar_movies': similar_movies,
        'trending_movies': trending_movies,
        'recently_released': recently_released,
        'personalized_recommendations': personalized_recommendations,
        'review_form': review_form,
        'report_form': report_form,
        'youtube_embed_url': movie.get_youtube_embed_url(),
        'youtube_video_id': movie.get_youtube_video_id(),
    }
    return render(request, 'movies/movie_detail.html', context)


@login_required(login_url='/login/')
def submit_review(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id)
    if request.method != 'POST':
        return redirect('movie_detail', movie_id=movie.id)

    can_review, eligibility_reason = get_user_review_eligibility(request.user, movie)
    if not can_review:
        messages.error(request, eligibility_reason)
        return redirect('movie_detail', movie_id=movie.id)

    form = ReviewForm(request.POST)
    if form.is_valid():
        try:
            with transaction.atomic():
                review = form.save(commit=False)
                review.movie = movie
                review.user = request.user
                review.is_verified_viewer = True  # Server-side verified booking & screening
                review.save()
            messages.success(request, "Thank you! Your verified review has been posted.")
        except IntegrityError:
            messages.warning(request, "You have already submitted a review for this movie. You can edit your existing review.")
    else:
        messages.error(request, "Please correct the errors below to submit your review.")

    return redirect('movie_detail', movie_id=movie.id)


@login_required(login_url='/login/')
def edit_review(request, review_id):
    review = get_object_or_404(Review, id=review_id)
    if review.user != request.user:
        raise PermissionDenied("You do not have permission to edit this review.")

    if request.method == 'POST':
        form = ReviewForm(request.POST, instance=review)
        if form.is_valid():
            form.save()
            review.movie.recalculate_rating()
            messages.success(request, "Your review has been updated successfully.")
            return redirect('movie_detail', movie_id=review.movie.id)
    else:
        form = ReviewForm(instance=review)

    return render(request, 'movies/review_edit.html', {'form': form, 'review': review})


@login_required(login_url='/login/')
def report_review(request, review_id):
    review = get_object_or_404(Review, id=review_id)
    if request.method != 'POST':
        return redirect('movie_detail', movie_id=review.movie.id)

    # Prevent duplicate report from same user
    if ReviewReport.objects.filter(review=review, reporter=request.user).exists():
        messages.warning(request, "You have already submitted a report for this review. Our staff is reviewing it.")
        return redirect('movie_detail', movie_id=review.movie.id)

    form = ReviewReportForm(request.POST)
    if form.is_valid():
        report = form.save(commit=False)
        report.review = review
        report.reporter = request.user
        report.save()
        messages.success(request, "Thank you. Your report has been submitted to staff moderators.")
    else:
        messages.error(request, "Unable to submit report. Please select a valid reason.")

    return redirect('movie_detail', movie_id=review.movie.id)


# Backward-compatible existing views preserved
def theater_list(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id)
    theater = Theater.objects.filter(movie=movie)
    return render(request, 'movies/theater_list.html', {'movie': movie, 'theaters': theater})


@login_required(login_url='/login/')
def book_seats(request, theater_id):
    theater = get_object_or_404(Theater.objects.select_related('movie'), id=theater_id)
    ensure_show_seats_exist(theater)
    reclaim_expired_holds(theater=theater)

    # Check for active unexpired reservation for this user & theater
    existing_reservation_id = request.GET.get('reservation_id')
    active_reservation = None
    if existing_reservation_id:
        try:
            active_reservation = SeatReservation.objects.get(
                id=existing_reservation_id,
                user=request.user,
                theater=theater,
                status=SeatReservation.STATUS_ACTIVE
            )
            if active_reservation.is_expired:
                active_reservation.release_seats(status=SeatReservation.STATUS_EXPIRED)
                active_reservation = None
        except (SeatReservation.DoesNotExist, ValueError):
            active_reservation = None

    if not active_reservation:
        active_reservation = SeatReservation.objects.filter(
            user=request.user,
            theater=theater,
            status=SeatReservation.STATUS_ACTIVE,
            expires_at__gt=timezone.now()
        ).first()

    raw_show_seats = list(theater.show_seats.select_related('seat'))
    def seat_sort_key(ss):
        s = ss.seat.seat_number.strip()
        if s and s[0].isalpha() and s[1:].isdigit():
            return (s[0].upper(), int(s[1:]))
        return ('Z', s)
    show_seats = sorted(raw_show_seats, key=seat_sort_key)

    # Partition by sections (Balcony: A, B | Prime: C, D, E | Classic: F, G)
    balcony_seats = [ss for ss in show_seats if ss.seat.seat_number.strip() and ss.seat.seat_number.strip()[0].upper() in ['A', 'B']]
    prime_seats = [ss for ss in show_seats if ss.seat.seat_number.strip() and ss.seat.seat_number.strip()[0].upper() in ['C', 'D', 'E']]
    classic_seats = [ss for ss in show_seats if ss.seat.seat_number.strip() and ss.seat.seat_number.strip()[0].upper() in ['F', 'G']]
    has_tiers = bool(balcony_seats or prime_seats or classic_seats)

    # Cinema Interior Theming
    t_name = theater.name.lower()
    if 'gold class' in t_name or 'icon' in t_name:
        interior_name = "PVR Gold Class & Laser Suite"
        interior_badge = "👑 LUXURY GOLD CLASS AUDITORIUM"
        interior_theme = "gold-class"
        sound_spec = "DOLBY ATMOS 7.1 • RECLINER BALCONY"
    elif 'imax' in t_name or 'megaplex' in t_name:
        interior_name = "INOX Megaplex IMAX Laser Screen"
        interior_badge = "💎 IMAX WITH LASER — SCREEN 1"
        interior_theme = "imax-laser"
        sound_spec = "12-CHANNEL IMMERSIVE AUDIO • LASER 4K"
    elif 'vip' in t_name or 'cinépolis' in t_name or 'cinepolis' in t_name:
        interior_name = "Cinépolis VIP 4DX Lounge"
        interior_badge = "✨ CINÉPOLIS VIP 4DX CLUB"
        interior_theme = "vip-lounge"
        sound_spec = "4DX MOTION & BALCONY VIP LOUNGE"
    elif 'maison' in t_name or 'boutique' in t_name:
        interior_name = "PVR Maison Boutique Auditorium"
        interior_badge = "🏛️ MAISON BOUTIQUE CINEMA"
        interior_theme = "maison-boutique"
        sound_spec = "4K BARCO LASER • ROYAL BALCONY"
    else:
        interior_name = "Dolby Atmos Multiplex Cinema"
        interior_badge = "🎬 DOLBY ATMOS DIGITAL AUDI"
        interior_theme = "default-audi"
        sound_spec = "DOLBY 7.1 SURROUND SOUND"

    context = {
        'theater': theater,
        'theaters': theater,
        'show_seats': show_seats,
        'balcony_seats': balcony_seats,
        'prime_seats': prime_seats,
        'classic_seats': classic_seats,
        'has_tiers': has_tiers,
        'interior_name': interior_name,
        'interior_badge': interior_badge,
        'interior_theme': interior_theme,
        'sound_spec': sound_spec,
        'active_reservation': active_reservation,
    }

    if request.method == 'POST':
        selected_seat_ids = request.POST.getlist('seats')
        if not selected_seat_ids:
            context['error'] = "Please select at least one seat to reserve."
            return render(request, "movies/seat_selection.html", context)

        try:
            reservation = reserve_seats(
                user=request.user,
                theater=theater,
                seat_ids=selected_seat_ids,
                existing_reservation_id=active_reservation.id if active_reservation else None,
                lifetime_seconds=120
            )
            return redirect('reservation_checkout', reservation_id=reservation.id)
        except ValidationError as e:
            msg = e.message if hasattr(e, 'message') else str(e)
            context['error'] = msg
            return render(request, "movies/seat_selection.html", context)
        except PermissionDenied as e:
            context['error'] = str(e)
            return render(request, "movies/seat_selection.html", context)

    return render(request, "movies/seat_selection.html", context)


def seat_availability_api(request, theater_id):
    theater = get_object_or_404(Theater.objects.select_related('movie'), id=theater_id)
    ensure_show_seats_exist(theater)
    reclaim_expired_holds(theater=theater)

    active_res = None
    if request.user.is_authenticated:
        active_res = SeatReservation.objects.filter(
            user=request.user,
            theater=theater,
            status=SeatReservation.STATUS_ACTIVE,
            expires_at__gt=timezone.now()
        ).first()

    show_seats = theater.show_seats.select_related('seat').order_by('seat__seat_number')
    seats_data = []
    for ss in show_seats:
        is_mine = False
        if active_res and ss.current_reservation_id == active_res.id:
            is_mine = True
        seats_data.append({
            'id': ss.seat.id,
            'show_seat_id': ss.id,
            'seat_number': ss.seat.seat_number,
            'status': ss.status,
            'is_mine': is_mine,
            'price': float(ss.price)
        })

    res_data = None
    if active_res:
        res_data = {
            'id': str(active_res.id),
            'expires_at': active_res.expires_at.isoformat(),
            'time_remaining_seconds': active_res.time_remaining_seconds,
            'selected_seat_ids': list(active_res.show_seats.values_list('seat_id', flat=True)),
            'total_price': float(active_res.total_price)
        }

    return JsonResponse({
        'success': True,
        'theater_id': theater.id,
        'theater_name': theater.name,
        'movie_title': theater.movie.name,
        'show_time': theater.time.isoformat(),
        'server_time': timezone.now().isoformat(),
        'seats': seats_data,
        'active_reservation': res_data,
    })


@login_required(login_url='/login/')
def reserve_seats_api(request, theater_id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    theater = get_object_or_404(Theater, id=theater_id)
    import json
    try:
        if request.content_type == 'application/json':
            data = json.loads(request.body)
            seat_ids = data.get('seats', [])
            reservation_id = data.get('reservation_id')
        else:
            seat_ids = request.POST.getlist('seats')
            reservation_id = request.POST.get('reservation_id')

        reservation = reserve_seats(
            user=request.user,
            theater=theater,
            seat_ids=seat_ids,
            existing_reservation_id=reservation_id,
            lifetime_seconds=120
        )
        return JsonResponse({
            'success': True,
            'reservation_id': str(reservation.id),
            'time_remaining_seconds': reservation.time_remaining_seconds,
            'expires_at': reservation.expires_at.isoformat(),
            'total_price': float(reservation.total_price),
            'redirect_url': reverse('reservation_checkout', args=[reservation.id])
        })
    except ValidationError as e:
        msg = e.message if hasattr(e, 'message') else str(e)
        return JsonResponse({'success': False, 'error': msg}, status=400)
    except PermissionDenied as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=403)
    except Exception as e:
        return JsonResponse({'success': False, 'error': 'An unexpected error occurred during reservation.'}, status=500)


@login_required(login_url='/login/')
def release_reservation_view(request, reservation_id):
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    reservation = get_object_or_404(SeatReservation, id=reservation_id)
    if reservation.user != request.user:
        raise PermissionDenied("You do not have permission to cancel another user's reservation.")

    theater_id = reservation.theater.id
    reservation.release_seats(status=SeatReservation.STATUS_CANCELLED)
    messages.info(request, "Your seat hold has been released.")

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
        return JsonResponse({'success': True, 'message': 'Reservation cancelled and seats released.'})

    return redirect('book_seats', theater_id=theater_id)


@login_required(login_url='/login/')
def reservation_checkout_view(request, reservation_id):
    reservation = get_object_or_404(
        SeatReservation.objects.select_related('theater__movie').prefetch_related('show_seats__seat'),
        id=reservation_id
    )
    if reservation.user != request.user:
        raise PermissionDenied("You do not have permission to view this reservation.")

    if reservation.is_expired:
        reservation.release_seats(status=SeatReservation.STATUS_EXPIRED)
        messages.error(request, "Your 120-second seat hold has expired. Please select your seats again.")
        return redirect('book_seats', theater_id=reservation.theater.id)

    if reservation.status != SeatReservation.STATUS_ACTIVE:
        messages.warning(request, f"This reservation is currently {reservation.get_status_display().lower()}.")
        return redirect('book_seats', theater_id=reservation.theater.id)

    context = {
        'reservation': reservation,
        'theater': reservation.theater,
        'movie': reservation.theater.movie,
        'show_seats': reservation.show_seats.all(),
        'time_remaining_seconds': reservation.time_remaining_seconds,
    }
    return render(request, 'movies/reservation_checkout.html', context)


@login_required(login_url='/login/')
def initiate_payment_view(request, reservation_id):
    reservation = get_object_or_404(
        SeatReservation.objects.select_related('theater__movie').prefetch_related('show_seats__seat'),
        id=reservation_id
    )
    if reservation.user != request.user:
        raise PermissionDenied("You do not have permission to pay for another user's reservation.")

    if reservation.is_expired:
        reservation.release_seats(status=SeatReservation.STATUS_EXPIRED)
        messages.error(request, "Your 120-second seat hold has expired. Please select your seats again.")
        return redirect('book_seats', theater_id=reservation.theater.id)

    if reservation.status != SeatReservation.STATUS_ACTIVE:
        messages.warning(request, f"This reservation is currently {reservation.get_status_display().lower()}. Cannot initiate payment.")
        return redirect('book_seats', theater_id=reservation.theater.id)

    # Server-side calculation from trusted pricing (never trust browser)
    amount = reservation.total_price
    if amount <= 0:
        messages.error(request, "Invalid reservation amount calculated.")
        return redirect('book_seats', theater_id=reservation.theater.id)

    # Re-use existing pending transaction or create a new attempt
    payment = PaymentTransaction.objects.filter(
        reservation=reservation,
        user=request.user,
        status=PaymentTransaction.STATUS_PENDING
    ).first()

    if not payment:
        payment = PaymentTransaction.objects.create(
            user=request.user,
            reservation=reservation,
            amount=amount,
            currency='INR',
            status=PaymentTransaction.STATUS_PENDING
        )

    gateway_order_id, razorpay_key_id = create_razorpay_order_payload(payment)

    context = {
        'payment': payment,
        'reservation': reservation,
        'theater': reservation.theater,
        'movie': reservation.theater.movie,
        'show_seats': reservation.show_seats.all(),
        'amount': payment.amount,
        'amount_in_paise': int(payment.amount * 100),
        'currency': payment.currency,
        'razorpay_order_id': gateway_order_id,
        'razorpay_key_id': razorpay_key_id,
        'time_remaining_seconds': reservation.time_remaining_seconds,
        'user_name': request.user.get_full_name() or request.user.username,
        'user_email': request.user.email or f"{request.user.username}@example.com",
    }
    return render(request, 'movies/payment_checkout.html', context)


@login_required(login_url='/login/')
def payment_callback_view(request, payment_id):
    payment = get_object_or_404(
        PaymentTransaction.objects.select_related('reservation__theater__movie'),
        id=payment_id
    )
    if payment.user != request.user:
        raise PermissionDenied("You do not have permission to verify this payment.")

    if request.method != 'POST':
        return HttpResponseBadRequest("POST request required for payment verification.")

    razorpay_order_id = request.POST.get('razorpay_order_id', '').strip()
    razorpay_payment_id = request.POST.get('razorpay_payment_id', '').strip()
    razorpay_signature = request.POST.get('razorpay_signature', '').strip()
    error_desc = request.POST.get('error[description]') or request.POST.get('error_description')

    if error_desc:
        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = error_desc
        payment.save(update_fields=['status', 'failure_reason'])
        messages.error(request, f"Payment failed: {error_desc}")
        return redirect('payment_failure', payment_id=payment.id)

    if not razorpay_payment_id or not razorpay_order_id:
        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = "Missing payment gateway identifiers in callback."
        payment.save(update_fields=['status', 'failure_reason'])
        messages.error(request, "Invalid payment callback payload.")
        return redirect('payment_failure', payment_id=payment.id)

    # Server-side signature verification
    valid_sig = verify_razorpay_signature(razorpay_order_id, razorpay_payment_id, razorpay_signature)
    if not valid_sig:
        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = "Cryptographic signature verification failed (tampered payload)."
        payment.save(update_fields=['status', 'failure_reason'])
        messages.error(request, "Security verification failed: invalid signature detected.")
        return redirect('payment_failure', payment_id=payment.id)

    # Order consistency check
    if payment.gateway_order_id and payment.gateway_order_id != razorpay_order_id:
        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = f"Gateway order ID mismatch: expected {payment.gateway_order_id}, received {razorpay_order_id}"
        payment.save(update_fields=['status', 'failure_reason'])
        messages.error(request, "Security verification failed: order identifier mismatch.")
        return redirect('payment_failure', payment_id=payment.id)

    bookings, confirmed = confirm_booking_for_payment(
        payment=payment,
        gateway_payment_id=razorpay_payment_id,
        gateway_signature=razorpay_signature
    )

    if confirmed:
        messages.success(request, "Payment successful! Your tickets have been confirmed.")
        return redirect('payment_success', payment_id=payment.id)
    else:
        messages.warning(request, "Your seat hold expired before confirmation could complete. A full refund has been automatically initiated.")
        return redirect('payment_failure', payment_id=payment.id)


@csrf_exempt
def payment_webhook_view(request):
    if request.method != 'POST':
        return HttpResponse("Method not allowed", status=405)

    raw_body = request.body
    signature = request.headers.get('X-Razorpay-Signature') or request.META.get('HTTP_X_RAZORPAY_SIGNATURE', '')

    if not verify_razorpay_webhook_signature(raw_body, signature):
        return HttpResponse("Invalid webhook signature", status=400)

    import json
    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except Exception:
        return HttpResponse("Malformed JSON payload", status=400)

    event_id = payload.get('event_id') or payload.get('id') or f"evt_{uuid.uuid4().hex[:14]}"
    event_type = payload.get('event', 'unknown')

    # Idempotent event processing
    if PaymentEventLog.objects.filter(event_id=event_id).exists():
        return HttpResponse("Event already processed", status=200)

    PaymentEventLog.objects.create(
        event_id=event_id,
        event_type=event_type,
        gateway='RAZORPAY',
        payload=payload,
        status='PROCESSED'
    )

    # Event handling
    if event_type in ['order.paid', 'payment.captured', 'payment.authorized']:
        payment_entity = payload.get('payload', {}).get('payment', {}).get('entity', {})
        rp_order_id = payment_entity.get('order_id')
        rp_payment_id = payment_entity.get('id')
        if rp_order_id:
            payment = PaymentTransaction.objects.filter(gateway_order_id=rp_order_id).first()
            if payment and payment.status != PaymentTransaction.STATUS_PAID:
                confirm_booking_for_payment(payment, gateway_payment_id=rp_payment_id)
    elif event_type == 'payment.failed':
        payment_entity = payload.get('payload', {}).get('payment', {}).get('entity', {})
        rp_order_id = payment_entity.get('order_id')
        if rp_order_id:
            payment = PaymentTransaction.objects.filter(
                gateway_order_id=rp_order_id,
                status=PaymentTransaction.STATUS_PENDING
            ).first()
            if payment:
                payment.status = PaymentTransaction.STATUS_FAILED
                payment.failure_reason = payment_entity.get('error_description', 'Gateway payment failed')
                payment.save(update_fields=['status', 'failure_reason'])

    return HttpResponse("Webhook processed successfully", status=200)


@login_required(login_url='/login/')
def payment_success_view(request, payment_id):
    payment = get_object_or_404(
        PaymentTransaction.objects.select_related('reservation__theater__movie'),
        id=payment_id
    )
    if payment.user != request.user:
        raise PermissionDenied("You do not have permission to view this receipt.")

    bookings = payment.bookings.select_related('seat', 'theater__movie').all()
    booking_ref = bookings.first().booking_reference if bookings.exists() else None

    context = {
        'payment': payment,
        'bookings': bookings,
        'booking_reference': booking_ref,
        'theater': payment.reservation.theater,
        'movie': payment.reservation.theater.movie,
    }
    return render(request, 'movies/payment_success.html', context)


@login_required(login_url='/login/')
def payment_failure_view(request, payment_id):
    payment = get_object_or_404(
        PaymentTransaction.objects.select_related('reservation__theater__movie'),
        id=payment_id
    )
    if payment.user != request.user:
        raise PermissionDenied("You do not have permission to view this transaction.")

    context = {
        'payment': payment,
        'reservation': payment.reservation,
        'theater': payment.reservation.theater,
        'movie': payment.reservation.theater.movie,
    }
    return render(request, 'movies/payment_failure.html', context)


@login_required(login_url='/login/')
def cancel_booking_view(request, booking_id):
    booking = get_object_or_404(
        Booking.objects.select_related('payment', 'theater', 'seat'),
        id=booking_id
    )
    if booking.user != request.user:
        raise PermissionDenied("You do not have permission to cancel this booking.")

    if request.method != 'POST':
        return HttpResponseBadRequest("POST required to cancel booking.")

    if booking.status == Booking.STATUS_CANCELLED:
        messages.info(request, "This booking has already been cancelled.")
        return redirect('profile')

    if booking.payment and booking.payment.status == PaymentTransaction.STATUS_PAID:
        refund_payment_and_cancel_booking(booking.payment, reason="Cancelled by patron from user profile")
        messages.success(request, f"Booking {booking.booking_reference or booking.id} has been cancelled. A refund of ₹{booking.payment.amount} has been initiated.")
    else:
        booking.status = Booking.STATUS_CANCELLED
        booking.save(update_fields=['status'])
        booking.seat.is_booked = False
        booking.seat.save(update_fields=['is_booked'])
        ShowSeat.objects.filter(theater=booking.theater, seat=booking.seat).update(
            status=ShowSeat.STATUS_AVAILABLE,
            current_reservation=None
        )
        messages.success(request, f"Booking {booking.booking_reference or booking.id} has been cancelled.")

    return redirect('profile')


@login_required(login_url='/login/')
def admin_dashboard_view(request):
    """
    Staff-protected executive analytics dashboard displaying revenue, booking trends,
    theater occupancy, movie performance, peak booking hours, and user growth.
    """
    if not (request.user.is_staff or request.user.is_superuser):
        raise PermissionDenied("Access to admin analytics is restricted to authorized staff.")

    preset = request.GET.get('preset', '').strip().lower()
    today = timezone.localdate()

    start_param = request.GET.get('start_date', '').strip()
    end_param = request.GET.get('end_date', '').strip()

    if preset == 'today':
        start_param = today.strftime('%Y-%m-%d')
        end_param = today.strftime('%Y-%m-%d')
    elif preset == 'this_week':
        start_param = (today - timedelta(days=7)).strftime('%Y-%m-%d')
        end_param = today.strftime('%Y-%m-%d')
    elif preset == 'this_month':
        start_param = (today - timedelta(days=30)).strftime('%Y-%m-%d')
        end_param = today.strftime('%Y-%m-%d')
    elif preset == 'this_year':
        start_param = (today - timedelta(days=365)).strftime('%Y-%m-%d')
        end_param = today.strftime('%Y-%m-%d')
    elif preset == 'all_time':
        start_param = '2020-01-01'
        end_param = (today + timedelta(days=365)).strftime('%Y-%m-%d')

    start_dt, end_dt, start_date, end_date, validation_error = parse_date_range(start_param, end_param)
    if validation_error:
        messages.warning(request, validation_error)

    metrics = get_admin_dashboard_metrics(start_dt, end_dt)
    trends, interval_label = get_revenue_and_booking_trends(start_dt, end_dt)
    theater_stats = get_theater_occupancy_stats(start_dt, end_dt)
    movie_stats = get_most_booked_movies(start_dt, end_dt, limit=5)
    peak_hours, max_hour_count = get_peak_booking_hours(start_dt, end_dt)
    recent_transactions = (
        PaymentTransaction.objects
        .select_related('user', 'reservation__theater__movie')
        .order_by('-created_at')[:10]
    )

    context = {
        'start_date': start_date.strftime('%Y-%m-%d'),
        'end_date': end_date.strftime('%Y-%m-%d'),
        'preset': preset,
        'metrics': metrics,
        'trends': trends,
        'interval_label': interval_label,
        'theater_stats': theater_stats,
        'movie_stats': movie_stats,
        'peak_hours': peak_hours,
        'max_hour_count': max_hour_count,
        'recent_transactions': recent_transactions,
    }
    return render(request, 'movies/admin_dashboard.html', context)


@login_required(login_url='/login/')
def admin_analytics_csv_export_view(request):
    """
    Staff-protected streaming CSV export of analytics with formula injection mitigation.
    """
    if not (request.user.is_staff or request.user.is_superuser):
        raise PermissionDenied("Access to analytics export is restricted to authorized staff.")

    start_param = request.GET.get('start_date', '').strip()
    end_param = request.GET.get('end_date', '').strip()
    start_dt, end_dt, start_date, end_date, _ = parse_date_range(start_param, end_param)

    return generate_analytics_csv_response(start_dt, end_dt, start_date, end_date)


@login_required(login_url='/login/')
def download_ticket_view(request, booking_id):
    """
    Secure server-side ticket download for authorized owners or staff.
    """
    booking = get_object_or_404(
        Booking.objects.select_related('user', 'movie', 'theater', 'seat', 'payment'),
        id=booking_id
    )

    if booking.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        raise PermissionDenied("You do not have authorization to download another customer's ticket.")

    pdf_bytes = generate_ticket_pdf(booking, request=request)
    ref = booking.booking_reference or f"BMS-{booking.id}"
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="BookMySeat_Ticket_{ref}.pdf"'
    return response


@login_required(login_url='/login/')
def download_ticket_by_ref_view(request, booking_reference):
    """
    Download ticket by booking reference for authorized owners or staff.
    """
    booking = get_object_or_404(
        Booking.objects.filter(booking_reference=booking_reference).select_related('user', 'movie', 'theater', 'seat', 'payment')[:1]
    )

    if booking.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        raise PermissionDenied("You do not have authorization to download another customer's ticket.")

    pdf_bytes = generate_ticket_pdf(booking, request=request)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="BookMySeat_Ticket_{booking_reference}.pdf"'
    return response


def verify_ticket_view(request, token):
    """
    Publicly accessible, strictly read-only ticket authenticity verification endpoint.
    Distinguishes valid, cancelled, refunded, and invalid tickets without modifying database state.
    """
    token_str = (token or '').strip()
    booking = Booking.objects.filter(
        ticket_token=token_str
    ).select_related('movie', 'theater', 'seat', 'payment').first()

    if not booking:
        context = {
            'is_found': False,
            'is_valid': False,
            'is_cancelled': False,
            'is_refunded': False,
            'verification_time': timezone.now(),
        }
        return render(request, 'movies/ticket_verify.html', context, status=404)

    is_cancelled = (booking.status == Booking.STATUS_CANCELLED)
    is_refunded = bool(booking.payment and booking.payment.status == PaymentTransaction.STATUS_REFUNDED)
    is_valid = bool(booking.status == Booking.STATUS_CONFIRMED and not is_cancelled and not is_refunded)

    if booking.booking_reference:
        seat_list = list(
            Booking.objects.filter(booking_reference=booking.booking_reference)
            .order_by('seat__seat_number')
            .values_list('seat__seat_number', flat=True)
        )
        seat_display = ", ".join(seat_list) if seat_list else booking.seat.seat_number
    else:
        seat_display = booking.seat.seat_number

    context = {
        'is_found': True,
        'booking': booking,
        'is_valid': is_valid,
        'is_cancelled': is_cancelled,
        'is_refunded': is_refunded,
        'seat_display': seat_display,
        'booking_reference': booking.booking_reference,
        'verification_time': timezone.now(),
    }
    return render(request, 'movies/ticket_verify.html', context)


