import sys
import logging
import uuid
from decimal import Decimal
from datetime import datetime, timedelta, time as dtime
try:
    import razorpay
except ImportError:
    razorpay = None

logger = logging.getLogger(__name__)
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import JsonResponse, HttpResponseBadRequest, HttpResponse, HttpResponseForbidden, Http404
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Avg
from django.utils import timezone
from .models import (
    Movie, Theater, Seat, Booking, Venue,
    Review, ReviewReport, Genre, Language, ShowSchedule,
    ShowSeat, SeatReservation, PaymentTransaction, PaymentEventLog,
    ensure_show_seats_exist, reclaim_expired_holds, reserve_seats,
    verify_razorpay_signature, verify_razorpay_webhook_signature,
    create_razorpay_order_payload, confirm_booking_for_payment,
    check_and_reconcile_uncertain_payment,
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
import hmac
import hashlib
from django.conf import settings



def movie_list(request):
    """
    Public movie discovery catalogue with multi-facet filters (genre, language, city, theater,
    release date, rating, show timings, showtime availability), allowlisted sorting, pagination, and recommendations.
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

    # Dynamic AJAX endpoint for debounced count, filter/sorting queries, and pagination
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


def shows_list_view(request):
    """Clean redirect to movies list since only movies are featured on the website."""
    return redirect('movie_list')


def get_user_review_eligibility(user, movie):
    """
    Evaluates whether an authenticated user is eligible to submit a review for the movie.
    Returns (can_review: bool, reason: str).
    
    Verified Viewer requirements:
    1. User must be authenticated.
    2. User cannot submit duplicate reviews (one review per user per movie).
    3. User must have a confirmed, non-cancelled, non-refunded booking for this exact movie.
    4. The user has watched the movie and the ticket has expired / show concluded (theater.time <= now or is_attended=True).
    """
    if not user or not user.is_authenticated:
        return False, "Only verified viewers who booked and watched this movie can leave a review."

    if Review.objects.filter(movie=movie, user=user).exists():
        return False, "You have already reviewed this movie."

    user_bookings = Booking.objects.filter(user=user, movie=movie)
    if not user_bookings.exists():
        return False, "You have not booked tickets for this movie. Book tickets to watch and share your verified review!"

    # Check for confirmed bookings (strictly exclude cancelled)
    confirmed_bookings = user_bookings.filter(status=Booking.STATUS_CONFIRMED)
    if not confirmed_bookings.exists():
        return False, "Your booking was cancelled. Only confirmed attendees with completed screenings can submit a review."

    # Check for valid paid payment (strictly exclude refunded, pending, failed, or cancelled payments)
    payment_ok = Q(payment__isnull=True) | Q(payment__status=PaymentTransaction.STATUS_PAID)
    valid_paid_bookings = confirmed_bookings.filter(payment_ok).exclude(
        payment__status__in=[
            PaymentTransaction.STATUS_REFUNDED,
            PaymentTransaction.STATUS_REFUND_PENDING,
            PaymentTransaction.STATUS_PENDING,
            PaymentTransaction.STATUS_FAILED,
            PaymentTransaction.STATUS_CANCELLED,
        ]
    )
    if not valid_paid_bookings.exists():
        return False, "Your booking was refunded or payment is incomplete. Only confirmed attendees can submit a review."

    # Check if screening has concluded (ticket expired / show completed)
    now = timezone.now()
    completed_screenings = valid_paid_bookings.filter(theater__time__lte=now)
    if completed_screenings.exists():
        # Auto-mark attendance on database if screening has completed
        valid_paid_bookings.filter(theater__time__lte=now, is_attended=False).update(is_attended=True, checked_in_at=now)
        return True, ""

    return False, "Your screening has not yet concluded. You can rate and review once your show has completed and your ticket has expired."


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

    is_staff_viewer = request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser)
    if not is_staff_viewer and (movie.is_archived or not movie.is_published):
        raise Http404("This movie is currently unavailable.")
    is_preview_mode = bool(is_staff_viewer and (movie.is_archived or not movie.is_published))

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

    cast_members_list = list(movie.cast_members.all())
    cast_only = [c for c in cast_members_list if c.department == 'Cast']
    crew_only = [c for c in cast_members_list if c.department != 'Cast']

    # BookMyShow Interactive Booking Hub context
    movie_cities = list(Theater.objects.filter(movie=movie).values_list('city', flat=True).distinct())
    popular_cities_order = ['Mumbai', 'Delhi-NCR', 'Bengaluru', 'Hyderabad', 'Pune', 'Chennai', 'Kolkata', 'Ahmedabad']
    available_cities = [c for c in popular_cities_order if c in movie_cities]
    for c in movie_cities:
        if c not in available_cities:
            available_cities.append(c)
    if not available_cities:
        available_cities = ['Mumbai']

    initial_city = request.GET.get('city') or request.session.get('user_city') or 'Mumbai'
    if initial_city not in available_cities:
        initial_city = available_cities[0]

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
        'cast_members_list': cast_members_list,
        'cast_only': cast_only,
        'crew_only': crew_only,
        'review_form': review_form,
        'report_form': report_form,
        'youtube_embed_url': movie.get_youtube_embed_url(),
        'youtube_video_id': movie.get_youtube_video_id(),
        'available_cities': available_cities,
        'initial_city': initial_city,
        'is_preview_mode': is_preview_mode,
    }
    return render(request, 'movies/movie_detail.html', context)


AUTHENTIC_CITY_VENUES = {
    'Mumbai': [
        ('INOX Megaplex: Inorbit Mall, Malad', 'Malad'),
        ('PVR ICON: Phoenix Palladium, Lower Parel', 'Lower Parel'),
        ('Cinépolis: Viviana Mall, Thane', 'Thane'),
        ('PVR: Dynamix Mall, Juhu', 'Juhu'),
        ('Miraj Cinemas: Wadala', 'Wadala'),
    ],
    'Delhi-NCR': [
        ("PVR Director's Cut (Ambience Mall, Vasant Kunj)", 'Vasant Kunj'),
        ('INOX: Insignia (Epicuria, Nehru Place)', 'Nehru Place'),
        ('Cinépolis: DLF Avenue (Saket)', 'Saket'),
        ('PVR: Select CITYWALK (Saket)', 'Saket'),
    ],
    'Bengaluru': [
        ('PVR: Vega City Mall IMAX (Bannerghatta Road)', 'Bannerghatta Road'),
        ('INOX: Forum South Bangalore (Kanakapura Road)', 'Kanakapura Road'),
        ('Cinépolis: Nexus Shantiniketan (Whitefield)', 'Whitefield'),
        ('PVR: Orion Mall (Rajajinagar)', 'Rajajinagar'),
    ],
    'Hyderabad': [
        ('AMB Cinemas: Superplex (Gachibowli)', 'Gachibowli'),
        ('Prasads Multiplex: Large Screen (Necklace Road)', 'Necklace Road'),
        ('PVR: Inorbit Mall (Cyberabad)', 'Cyberabad'),
    ],
    'Pune': [
        ('PVR: Phoenix Marketcity (Viman Nagar)', 'Viman Nagar'),
        ('INOX: Bund Garden Road', 'Bund Garden'),
        ('Cinépolis: Seasons Mall (Magarpatta City)', 'Magarpatta City'),
    ],
    'Chennai': [
        ('Sathyam Cinemas: SPI (Royapettah)', 'Royapettah'),
        ('PVR: VR Chennai (Anna Nagar)', 'Anna Nagar'),
    ],
    'Kolkata': [
        ('INOX: South City Mall (Prince Anwar Shah Road)', 'South City'),
        ('PVR: Mani Square Mall (EM Bypass)', 'EM Bypass'),
    ],
    'Ahmedabad': [
        ('PVR: Acropolis Mall (Thaltej)', 'Thaltej'),
        ('Cinépolis: Alpha One Mall (Vastrapur)', 'Vastrapur'),
    ],
}

def ensure_movie_showtimes_for_date(movie, city, target_date):
    """
    Guarantees authentic multiplex screenings exist for the given movie, city, and date.
    Called on-demand if a user navigates to an upcoming date that doesn't have shows seeded yet.
    """
    if not city:
        city = 'Mumbai'
    # Check if shows already exist
    existing = Theater.objects.filter(movie=movie, city__iexact=city, time__date=target_date)
    if existing.exists():
        return existing

    venues = AUTHENTIC_CITY_VENUES.get(city) or AUTHENTIC_CITY_VENUES.get('Mumbai')
    tz = timezone.get_current_timezone()
    for venue_name, area in venues:
        for slot in [dtime(10, 0), dtime(13, 30), dtime(16, 45), dtime(19, 45)]:
            show_dt = timezone.make_aware(datetime.combine(target_date, slot), tz)
            theater, created = Theater.objects.get_or_create(
                movie=movie,
                name=venue_name,
                time=show_dt,
                defaults={'city': city, 'area': area}
            )
            if created:
                ensure_show_seats_exist(theater)
    return Theater.objects.filter(movie=movie, city__iexact=city, time__date=target_date).order_by('name', 'time')


def movie_showtimes_api(request, movie_id):
    """
    Returns real-time theaters, dates, and showtimes for the movie filtered by city and date.
    Adheres to BookMyShow's multi-city venue hierarchy:
    Location (City) -> Theaters in City -> Date & Day Carousel -> Show Timings & Availability.
    """
    movie = get_object_or_404(Movie, id=movie_id)
    requested_city = request.GET.get('city', '').strip()
    date_str = request.GET.get('date', '').strip()

    today = timezone.localdate()
    user_requested_date = False
    try:
        if date_str:
            selected_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            user_requested_date = True
        else:
            selected_date = today
    except ValueError:
        selected_date = today

    # Available cities for this movie
    movie_cities = list(Theater.objects.filter(movie=movie).values_list('city', flat=True).distinct())
    popular_cities_order = ['Mumbai', 'Delhi-NCR', 'Bengaluru', 'Hyderabad', 'Pune', 'Chennai', 'Kolkata', 'Ahmedabad']
    available_cities = [c for c in popular_cities_order if c in movie_cities]
    for c in movie_cities:
        if c not in available_cities:
            available_cities.append(c)

    if not available_cities:
        available_cities = ['Mumbai']

    active_city = requested_city if (requested_city and requested_city in available_cities) else available_cities[0]
    if hasattr(request, 'session'):
        request.session['user_city'] = active_city

    theaters_qs = Theater.objects.filter(
        movie=movie,
        city__iexact=active_city,
        time__date=selected_date
    ).prefetch_related('show_seats', 'seats').order_by('name', 'time')

    # If no shows found on selected date:
    # 1. On initial load (no date requested), find earliest upcoming show date if today has none
    if not user_requested_date and not theaters_qs.exists():
        fallback_date_show = Theater.objects.filter(movie=movie, city__iexact=active_city, time__date__gte=today).order_by('time').first()
        if fallback_date_show:
            selected_date = fallback_date_show.time.date()
            theaters_qs = Theater.objects.filter(
                movie=movie,
                city__iexact=active_city,
                time__date=selected_date
            ).prefetch_related('show_seats', 'seats').order_by('name', 'time')

    # 2. If still no shows for selected_date, auto-ensure showtimes on demand
    if not theaters_qs.exists():
        ensure_movie_showtimes_for_date(movie, active_city, selected_date)
        theaters_qs = Theater.objects.filter(
            movie=movie,
            city__iexact=active_city,
            time__date=selected_date
        ).prefetch_related('show_seats', 'seats').order_by('name', 'time')

    # 7-day date tabs starting today
    date_tabs = []
    for i in range(7):
        d = today + timedelta(days=i)
        if i == 0:
            day_label = "TODAY"
        elif i == 1:
            day_label = "TOM"
        else:
            day_label = d.strftime('%a').upper()

        date_tabs.append({
            'date_val': d.strftime('%Y-%m-%d'),
            'day_label': day_label,
            'date_num': d.strftime('%d %b').upper(),
            'is_active': (d == selected_date),
        })

    cinemas_dict = {}
    for t in theaters_qs:
        c_name = t.name
        if c_name not in cinemas_dict:
            t_lower = c_name.lower()
            if 'imax' in t_lower:
                fmt_badge = "IMAX 2D"
            elif '4dx' in t_lower:
                fmt_badge = "4DX 3D"
            elif 'gold' in t_lower or 'vip' in t_lower:
                fmt_badge = "GOLD CLASS"
            elif 'laser' in t_lower:
                fmt_badge = "LASER 4K"
            else:
                fmt_badge = "2D DOLBY 7.1"

            cinemas_dict[c_name] = {
                'name': c_name,
                'city': t.city,
                'area': t.area or t.city,
                'format': fmt_badge,
                'amenities': ['M-Ticket', 'Food & Beverage', 'Recliner', 'Dolby Atmos'],
                'shows': []
            }

        ensure_show_seats_exist(t)
        total_seats = t.show_seats.count()
        avail_seats = t.show_seats.filter(status=ShowSeat.STATUS_AVAILABLE).count()
        if total_seats == 0:
            status_label = "available"
        elif avail_seats == 0:
            status_label = "sold-out"
        elif avail_seats <= total_seats * 0.25:
            status_label = "filling-fast"
        else:
            status_label = "available"

        lowest_price = 180.00
        first_seat = t.show_seats.first()
        if first_seat:
            lowest_price = float(first_seat.price)

        cinemas_dict[c_name]['shows'].append({
            'theater_id': t.id,
            'time_formatted': t.time.strftime('%I:%M %p'),
            'iso_time': t.time.isoformat(),
            'date_val': t.time.strftime('%Y-%m-%d'),
            'format': cinemas_dict[c_name]['format'],
            'available_seats': avail_seats,
            'total_seats': total_seats,
            'status': status_label,
            'price_from': lowest_price
        })

    return JsonResponse({
        'success': True,
        'movie_id': movie.id,
        'movie_name': movie.name,
        'city': active_city,
        'available_cities': available_cities,
        'selected_date': selected_date.strftime('%Y-%m-%d'),
        'date_tabs': date_tabs,
        'cinemas': list(cinemas_dict.values())
    })


@login_required(login_url='/login/')
def submit_review(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id)
    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json' or request.POST.get('is_ajax') == '1'

    if request.method != 'POST':
        if is_ajax:
            return JsonResponse({'success': False, 'error': 'Invalid request method.'}, status=405)
        return redirect(f"{reverse('movie_detail', args=[movie.id])}#reviewsSection")

    can_review, eligibility_reason = get_user_review_eligibility(request.user, movie)
    if not can_review:
        if is_ajax:
            return JsonResponse({
                'success': False,
                'error': eligibility_reason or "Only viewers who have booked and watched this movie can leave a review.",
                'redirect_url': reverse('theater_list', args=[movie.id])
            }, status=403)
        messages.warning(request, eligibility_reason or "Only viewers who have booked and watched this movie can leave a review. Book tickets to watch now!")
        # If user is not an eligible viewer of this movie, redirect to the movie's booking page
        return redirect('theater_list', movie_id=movie.id)

    form = ReviewForm(request.POST)
    if form.is_valid():
        try:
            with transaction.atomic():
                review = form.save(commit=False)
                review.movie = movie
                review.user = request.user
                review.is_verified_viewer = True  # Server-side verified booking & screening
                review.save()

                # Mark attendance on user's completed booking if not already marked
                Booking.objects.filter(
                    user=request.user,
                    movie=movie,
                    status=Booking.STATUS_CONFIRMED
                ).filter(
                    Q(theater__time__lte=timezone.now()) | Q(is_attended=True)
                ).update(is_attended=True, checked_in_at=timezone.now())

            movie.refresh_from_db()
            public_reviews = movie.reviews.filter(is_hidden=False)
            total_reviews = public_reviews.count()
            rating_breakdown = {i: 0 for i in range(1, 6)}
            for r in public_reviews:
                if 1 <= r.rating <= 5:
                    rating_breakdown[r.rating] += 1

            if is_ajax:
                return JsonResponse({
                    'success': True,
                    'message': "Thank you! Your verified review has been posted.",
                    'review': {
                        'id': review.id,
                        'username': review.user.username,
                        'rating': review.rating,
                        'title': review.title,
                        'content': review.content,
                        'created_at': review.created_at.strftime("%b %d, %Y"),
                        'is_verified_viewer': review.is_verified_viewer,
                        'edit_url': reverse('edit_review', args=[review.id]),
                        'delete_url': reverse('delete_review', args=[review.id]),
                    },
                    'average_rating': f"{movie.average_rating:.2f}" if movie.average_rating > 0 else str(movie.rating),
                    'total_reviews': total_reviews,
                    'rating_breakdown': rating_breakdown,
                })

            messages.success(request, "Thank you! Your verified review has been posted.")
            return redirect(f"{reverse('movie_detail', args=[movie.id])}#reviewsSection")
        except IntegrityError:
            if is_ajax:
                return JsonResponse({
                    'success': False,
                    'error': "You have already submitted a review for this movie. You can edit your existing review."
                }, status=400)
            messages.warning(request, "You have already submitted a review for this movie. You can edit your existing review.")
            return redirect(f"{reverse('movie_detail', args=[movie.id])}#reviewsSection")
    else:
        field_errors = {field: [str(e) for e in err_list] for field, err_list in form.errors.items()}
        first_error = next(iter(form.errors.values()))[0] if form.errors else "Please check your review details and try again."
        if is_ajax:
            return JsonResponse({
                'success': False,
                'errors': field_errors,
                'message': str(first_error),
            }, status=400)
        messages.error(request, f"Review submission failed: {first_error}")
        return redirect(f"{reverse('movie_detail', args=[movie.id])}#reviewsSection")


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
            return redirect(f"{reverse('movie_detail', args=[review.movie.id])}#reviewsSection")
    else:
        form = ReviewForm(instance=review)

    return render(request, 'movies/review_edit.html', {'form': form, 'review': review})


@login_required(login_url='/login/')
def delete_review(request, review_id):
    review = get_object_or_404(Review, id=review_id)
    if review.user != request.user and not request.user.is_staff:
        raise PermissionDenied("You do not have permission to delete this review.")

    movie = review.movie
    movie_id = movie.id
    if request.method == 'POST':
        review.delete()
        movie.refresh_from_db()
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({
                'success': True,
                'message': 'Your review has been removed.',
                'average_rating': f"{movie.average_rating:.2f}" if movie.average_rating > 0 else str(movie.rating),
                'total_reviews': movie.reviews.filter(is_hidden=False).count(),
            })
        messages.success(request, "Your review has been removed.")
        return redirect(f"{reverse('movie_detail', args=[movie_id])}#reviewsSection")
    return redirect(f"{reverse('movie_detail', args=[movie_id])}#reviewsSection")


@login_required(login_url='/login/')
def report_review(request, review_id):
    review = get_object_or_404(Review, id=review_id)
    if request.method != 'POST':
        return redirect('movie_detail', movie_id=review.movie.id)

    # Disallow author from reporting their own review
    if review.user == request.user:
        messages.error(request, "You cannot report your own review.")
        return redirect('movie_detail', movie_id=review.movie.id)

    # If review is already hidden, prevent redundant reporting
    if review.is_hidden:
        messages.info(request, "This review is already under staff moderation.")
        return redirect('movie_detail', movie_id=review.movie.id)

    # Prevent duplicate report from same user
    if ReviewReport.objects.filter(review=review, reporter=request.user).exists():
        messages.warning(request, "You have already submitted a report for this review. Our staff is reviewing it.")
        return redirect('movie_detail', movie_id=review.movie.id)

    form = ReviewReportForm(request.POST)
    if form.is_valid():
        try:
            with transaction.atomic():
                report = form.save(commit=False)
                report.review = review
                report.reporter = request.user
                report.save()
            messages.success(request, "Thank you. Your report has been submitted to staff moderators.")
        except IntegrityError:
            messages.warning(request, "You have already submitted a report for this review. Our staff is reviewing it.")
    else:
        messages.error(request, "Unable to submit report. Please select a valid reason.")

    return redirect('movie_detail', movie_id=review.movie.id)


# Backward-compatible existing views preserved
def theater_list(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id)
    today = timezone.localdate()

    date_param = request.GET.get('date', '').strip()
    try:
        if date_param:
            selected_date = datetime.strptime(date_param, '%Y-%m-%d').date()
        else:
            selected_date = today
    except ValueError:
        selected_date = today

    date_tabs = []
    for i in range(7):
        d = today + timedelta(days=i)
        if i == 0:
            day_label = "TODAY"
        elif i == 1:
            day_label = "TOM"
        else:
            day_label = d.strftime('%a').upper()

        date_tabs.append({
            'date_val': d.strftime('%Y-%m-%d'),
            'day_label': day_label,
            'date_num': d.strftime('%d %b').upper(),
            'is_active': (d == selected_date),
        })

    theaters_qs = Theater.objects.filter(
        movie=movie,
        time__date=selected_date
    ).prefetch_related('show_seats', 'seats').order_by('name', 'time')

    if not theaters_qs.exists():
        ensure_movie_showtimes_for_date(movie, 'Mumbai', selected_date)
        theaters_qs = Theater.objects.filter(
            movie=movie,
            time__date=selected_date
        ).prefetch_related('show_seats', 'seats').order_by('name', 'time')

    cinemas_dict = {}
    for t in theaters_qs:
        c_name = t.name
        if c_name not in cinemas_dict:
            cinemas_dict[c_name] = {
                'name': c_name,
                'city': t.city or "Mumbai",
                'shows': []
            }
        cinemas_dict[c_name]['shows'].append(t)

    grouped_cinemas = list(cinemas_dict.values())

    context = {
        'movie': movie,
        'theaters': theaters_qs,
        'grouped_cinemas': grouped_cinemas,
        'date_tabs': date_tabs,
        'selected_date': selected_date,
    }
    return render(request, 'movies/theater_list.html', context)


@login_required(login_url='/login/')
def book_seats(request, theater_id):
    theater = get_object_or_404(Theater.objects.select_related('movie'), id=theater_id)
    ensure_show_seats_exist(theater)
    reclaim_expired_holds(theater=theater)

    # All booking and seat modification is unified under the responsive 2-section view on movie_detail
    movie = theater.movie
    redirect_url = f"{movie.get_absolute_url()}?theater={theater.id}"

    # Check for active unexpired reservation for this user & theater
    existing_reservation_id = request.GET.get('reservation_id') or request.POST.get('reservation_id')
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

    if active_reservation:
        redirect_url += f"&reservation_id={active_reservation.id}"

    context = {
        'theater': theater,
        'movie': theater.movie,
        'active_reservation': active_reservation,
    }

    if request.method == 'POST':
        selected_seat_ids = request.POST.getlist('seats')
        if not selected_seat_ids:
            return render(request, "movies/seat_selection.html", context)

        try:
            reservation = reserve_seats(
                user=request.user,
                theater=theater,
                seat_ids=selected_seat_ids,
                existing_reservation_id=active_reservation.id if active_reservation else None,
                lifetime_seconds=120
            )
            return redirect('initiate_payment', reservation_id=reservation.id)
        except Exception:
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
        'show_time_formatted': theater.time.strftime('%I:%M %p'),
        'show_date_formatted': theater.time.strftime('%a, %b %d'),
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

    # If this reservation has already been confirmed and paid, immediately route to success receipt
    paid_tx = PaymentTransaction.objects.filter(
        reservation=reservation,
        status=PaymentTransaction.STATUS_PAID
    ).first()
    if paid_tx or reservation.status == SeatReservation.STATUS_CONFIRMED:
        booking = Booking.objects.filter(reservation=reservation).first()
        booking_ref = booking.booking_reference if booking else None
        target_my_bookings = f"/my-bookings/?ticket={booking_ref}&open=1" if booking_ref else "/my-bookings/"
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('check') == '1':
            return JsonResponse({"confirmed": True, "redirect_url": target_my_bookings})
        messages.success(request, "Your booking is confirmed! Here are your tickets.")
        target_payment = paid_tx or reservation.payments.filter(status=PaymentTransaction.STATUS_PAID).first()
        if target_payment:
            return redirect('payment_success', payment_id=target_payment.id)
        return redirect(target_my_bookings)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('check') == '1':
        return JsonResponse({"confirmed": False})

    if reservation.is_expired:
        reservation.release_seats(status=SeatReservation.STATUS_EXPIRED)
        messages.error(request, "Your 120-second seat hold has expired. Please select your seats again.")
        return redirect('book_seats', theater_id=reservation.theater.id)

    if reservation.status != SeatReservation.STATUS_ACTIVE:
        messages.warning(request, f"This reservation is currently {reservation.get_status_display().lower()}. Cannot initiate payment.")
        return redirect('book_seats', theater_id=reservation.theater.id)

    # Server-side calculation from trusted pricing (never trust browser)
    amount = Decimal(str(reservation.total_price))
    if amount <= Decimal('0'):
        messages.error(request, "Invalid reservation amount calculated.")
        return redirect('book_seats', theater_id=reservation.theater.id)

    with transaction.atomic():
        # Select existing pending payments with lock
        existing_pending = list(
            PaymentTransaction.objects.select_for_update().filter(
                reservation=reservation,
                user=request.user,
                status=PaymentTransaction.STATUS_PENDING
            ).order_by('-created_at')
        )

        payment = None
        for p in existing_pending:
            p_amount = Decimal(str(p.amount))
            if p_amount == amount:
                if payment is None:
                    payment = p
                else:
                    # Cancel any redundant pending transactions for the same amount
                    p.status = PaymentTransaction.STATUS_CANCELLED
                    p.failure_reason = "Cancelled redundant pending transaction."
                    p.save(update_fields=['status', 'failure_reason'])
            else:
                # Stale transaction: reservation was modified (e.g. seats added/removed).
                # The old Razorpay order must NEVER be reused and cannot confirm the updated reservation.
                p.status = PaymentTransaction.STATUS_CANCELLED
                p.failure_reason = (
                    f"Superseded by reservation modification: transaction amount INR {p_amount} "
                    f"does not match updated reservation total INR {amount}."
                )
                p.save(update_fields=['status', 'failure_reason'])
                logger.info(
                    "Cancelled stale PaymentTransaction %s (order %s, amount INR %s) due to reservation total update to INR %s.",
                    p.id, p.gateway_order_id, p_amount, amount
                )

        # Reconcile uncertain transaction before recharging user
        if payment and payment.gateway_order_id:
            already_confirmed, _ = check_and_reconcile_uncertain_payment(payment)
            if already_confirmed:
                messages.info(request, "Your previous payment was verified and confirmed by the payment gateway!")
                return redirect('payment_success', payment_id=payment.id)

        # Create fresh PaymentTransaction if none exists for the authoritative amount
        if not payment:
            payment = PaymentTransaction.objects.create(
                user=request.user,
                reservation=reservation,
                amount=amount,
                currency='INR',
                status=PaymentTransaction.STATUS_PENDING
            )

        # Prevent duplicate order creation on repeated checkout requests:
        # Only create a new gateway order if one does not already exist for this valid transaction
        if not payment.gateway_order_id:
            gateway_order_id, razorpay_key_id = create_razorpay_order_payload(payment)
        else:
            gateway_order_id = payment.gateway_order_id
            razorpay_key_id = getattr(settings, 'RAZORPAY_KEY_ID', '') or 'rzp_test_placeholder_key_id'

    # Cryptographically pre-signed simulation credentials for sandbox/offline testing
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
    sim_payment_id = f"pay_sim_{payment.id.hex[:12]}"
    if key_secret:
        msg = f"{gateway_order_id}|{sim_payment_id}".encode('utf-8')
        sim_signature = hmac.new(key_secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()
    else:
        sim_signature = "mock_test_signature_valid"

    is_real_razorpay = bool(
        razorpay is not None
        and razorpay_key_id
        and razorpay_key_id != 'rzp_test_placeholder_key_id'
        and not gateway_order_id.startswith('order_test_')
    )

    context = {
        'payment': payment,
        'reservation': reservation,
        'theater': reservation.theater,
        'movie': reservation.theater.movie,
        'show_seats': reservation.show_seats.all(),
        'amount': payment.amount,
        'amount_in_paise': int(Decimal(str(payment.amount)) * 100),
        'currency': payment.currency,
        'razorpay_order_id': gateway_order_id,
        'razorpay_key_id': razorpay_key_id,
        'sim_payment_id': sim_payment_id,
        'sim_signature': sim_signature,
        'time_remaining_seconds': reservation.time_remaining_seconds,
        'user_name': request.user.get_full_name() or request.user.username,
        'user_email': request.user.email or f"{request.user.username}@example.com",
        'is_real_razorpay': is_real_razorpay,
        'debug_mode': getattr(settings, 'DEBUG', False),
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

    # If transaction was previously marked as failed/cancelled but the reservation hold is still active,
    # reset to pending to permit this legitimate verification attempt, UNLESS it was superseded by a modification.
    if payment.status in [PaymentTransaction.STATUS_FAILED, PaymentTransaction.STATUS_CANCELLED]:
        if (
            not payment.reservation.is_expired
            and payment.reservation.status == SeatReservation.STATUS_ACTIVE
            and Decimal(str(payment.amount)) == Decimal(str(payment.reservation.total_price))
            and not (payment.failure_reason and "Superseded" in payment.failure_reason)
        ):
            payment.status = PaymentTransaction.STATUS_PENDING
            payment.failure_reason = None
            payment.save(update_fields=['status', 'failure_reason'])
        else:
            messages.error(request, "This payment order is no longer valid or does not match the reservation amount.")
            return redirect('payment_failure', payment_id=payment.id)

    razorpay_order_id = request.POST.get('razorpay_order_id', '').strip()
    razorpay_payment_id = request.POST.get('razorpay_payment_id', '').strip()
    razorpay_signature = request.POST.get('razorpay_signature', '').strip()
    error_desc = request.POST.get('error[description]') or request.POST.get('error_description')
    cancelled = request.POST.get('cancelled') or (request.POST.get('action') == 'cancel')

    if cancelled:
        payment.status = PaymentTransaction.STATUS_CANCELLED
        payment.failure_reason = "Transaction cancelled by user before completion."
        payment.save(update_fields=['status', 'failure_reason'])
        logger.info("Payment %s cancelled by patron.", payment.id)
        messages.info(request, "Payment was cancelled. You can retry payment before your seat hold expires.")
        return redirect('initiate_payment', reservation_id=payment.reservation.id)

    if error_desc:
        if payment.gateway_order_id and razorpay:
            try:
                already_confirmed, _ = check_and_reconcile_uncertain_payment(payment)
                if already_confirmed:
                    messages.success(request, "Payment successful! Your tickets have been confirmed.")
                    return redirect('payment_success', payment_id=payment.id)
            except Exception:
                pass

        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = f"Gateway payment failed: {error_desc}"
        payment.save(update_fields=['status', 'failure_reason'])
        logger.warning("Payment %s failed at gateway: %s", payment.id, error_desc)
        messages.error(request, f"Payment failed at payment gateway: {error_desc}")
        return redirect('payment_failure', payment_id=payment.id)

    if not razorpay_payment_id or not razorpay_order_id:
        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = "Payment callback interrupted: missing payment or order identifier from gateway."
        payment.save(update_fields=['status', 'failure_reason'])
        logger.error("Payment %s missing gateway identifiers in callback.", payment.id)
        messages.error(request, "Payment callback interrupted: missing transaction details from gateway.")
        return redirect('payment_failure', payment_id=payment.id)

    # Server-side amount consistency check before cryptographic operations (for active reservations)
    if payment.reservation.status == SeatReservation.STATUS_ACTIVE and not payment.reservation.is_expired:
        res_amount = Decimal(str(payment.reservation.total_price))
        pay_amount = Decimal(str(payment.amount))
        if pay_amount != res_amount:
            payment.status = PaymentTransaction.STATUS_FAILED
            payment.failure_reason = (
                f"Payment amount mismatch: transaction amount INR {pay_amount} "
                f"does not match reservation total INR {res_amount}."
            )
            payment.save(update_fields=['status', 'failure_reason'])
            logger.error("Payment %s amount mismatch.", payment.id)
            messages.error(request, "Security verification failed: payment amount mismatch.")
            return redirect('payment_failure', payment_id=payment.id)

    # Server-side signature verification
    valid_sig = verify_razorpay_signature(razorpay_order_id, razorpay_payment_id, razorpay_signature)
    if not valid_sig:
        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = "Cryptographic signature verification failed: signature does not match expected payload."
        payment.save(update_fields=['status', 'failure_reason'])
        logger.error("Payment %s security check failed: invalid signature.", payment.id)
        messages.error(request, "Security verification failed: payment signature is invalid.")
        return redirect('payment_failure', payment_id=payment.id)

    # Order consistency check
    if payment.gateway_order_id and payment.gateway_order_id != razorpay_order_id:
        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = f"Gateway order ID mismatch: expected {payment.gateway_order_id}, received {razorpay_order_id}."
        payment.save(update_fields=['status', 'failure_reason'])
        logger.error("Payment %s order ID mismatch.", payment.id)
        messages.error(request, "Security verification failed: order identifier mismatch.")
        return redirect('payment_failure', payment_id=payment.id)

    try:
        bookings, confirmed = confirm_booking_for_payment(
            payment=payment,
            gateway_payment_id=razorpay_payment_id,
            gateway_signature=razorpay_signature
        )
    except ValidationError as ve:
        payment.status = PaymentTransaction.STATUS_FAILED
        payment.failure_reason = str(ve)
        payment.save(update_fields=['status', 'failure_reason'])
        messages.error(request, f"Confirmation failed: {str(ve)}")
        return redirect('payment_failure', payment_id=payment.id)

    if confirmed:
        messages.success(request, "Payment successful! Your tickets have been confirmed.")
        return redirect('payment_success', payment_id=payment.id)
    else:
        messages.warning(request, "Your 120-second seat hold expired before confirmation could complete. A full automatic refund has been processed.")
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
            payment = PaymentTransaction.objects.filter(
                gateway_order_id=rp_order_id,
                status=PaymentTransaction.STATUS_PENDING
            ).first()
            if payment:
                try:
                    confirm_booking_for_payment(payment, gateway_payment_id=rp_payment_id)
                except ValidationError as ve:
                    logger.warning("Webhook confirmation rejected for order %s: %s", rp_order_id, str(ve))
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
def pay_pending_transaction_view(request, payment_id):
    """
    Direct 'Pay & Book' action for pending payment transactions.
    Checks that the user owns the transaction, refreshes/renews seat hold if available,
    and seamlessly directs the user to the payment checkout page with all show details.
    """
    payment = get_object_or_404(
        PaymentTransaction.objects.select_related('reservation__theater__movie'),
        id=payment_id
    )
    if payment.user != request.user:
        raise PermissionDenied("You do not have permission to pay for this transaction.")

    # If transaction is already paid, route to success receipt
    if payment.status == PaymentTransaction.STATUS_PAID:
        messages.info(request, "This booking has already been paid and confirmed!")
        return redirect('payment_success', payment_id=payment.id)

    reservation = payment.reservation
    theater = reservation.theater
    movie = theater.movie

    # If reservation was already confirmed under another transaction
    if reservation.status == SeatReservation.STATUS_CONFIRMED:
        messages.info(request, "This booking is already confirmed.")
        return redirect('my_bookings')

    with transaction.atomic():
        # Check seats in this reservation
        show_seats = list(reservation.show_seats.select_for_update().all())

        seats_available = True
        if not show_seats:
            seats_available = False
        else:
            for ss in show_seats:
                if ss.status == ShowSeat.STATUS_BOOKED:
                    seats_available = False
                    break
                if (
                    ss.status == ShowSeat.STATUS_RESERVED
                    and ss.current_reservation_id
                    and ss.current_reservation_id != reservation.id
                ):
                    # If held by another active reservation
                    if ss.current_reservation and not ss.current_reservation.is_expired:
                        seats_available = False
                        break

        if seats_available:
            # Grant a fresh 180-second hold window to complete payment
            reservation.status = SeatReservation.STATUS_ACTIVE
            reservation.expires_at = timezone.now() + timedelta(seconds=180)
            reservation.save(update_fields=['status', 'expires_at'])

            for ss in show_seats:
                ss.status = ShowSeat.STATUS_RESERVED
                ss.current_reservation = reservation
                ss.save(update_fields=['status', 'current_reservation'])

            payment.status = PaymentTransaction.STATUS_PENDING
            payment.failure_reason = None
            payment.save(update_fields=['status', 'failure_reason'])

            messages.info(
                request,
                f"Seat hold for {movie.name} has been refreshed. Please complete payment to confirm your tickets."
            )
            return redirect('initiate_payment', reservation_id=reservation.id)
        else:
            messages.warning(
                request,
                f"Your previous seat hold for {movie.name} has expired and the seats are no longer available. "
                "Please select your preferred seats again."
            )
            return redirect(f"{movie.get_absolute_url()}?theater={theater.id}")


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

    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', '')

    if booking.status == Booking.STATUS_CANCELLED:
        msg = "This booking has already been cancelled."
        if is_ajax:
            return JsonResponse({'success': True, 'message': msg})
        messages.info(request, msg)
        return redirect('profile')

    msg = f"Booking {booking.booking_reference or booking.id} has been cancelled."
    try:
        if booking.payment and booking.payment.status == PaymentTransaction.STATUS_PAID:
            refund_payment_and_cancel_booking(booking.payment, reason="Cancelled by patron from user profile")
            msg = f"Booking {booking.booking_reference or booking.id} has been cancelled. A refund of ₹{booking.payment.amount} has been initiated."
        else:
            booking.status = Booking.STATUS_CANCELLED
            booking.save(update_fields=['status'])
            if booking.seat:
                booking.seat.is_booked = False
                booking.seat.save(update_fields=['is_booked'])
                ShowSeat.objects.filter(theater=booking.theater, seat=booking.seat).update(
                    status=ShowSeat.STATUS_AVAILABLE,
                    current_reservation=None
                )
    except Exception as e:
        # Graceful fallback: guarantee booking is marked cancelled and seat is released
        booking.status = Booking.STATUS_CANCELLED
        booking.save(update_fields=['status'])
        if booking.seat:
            booking.seat.is_booked = False
            booking.seat.save(update_fields=['is_booked'])
            ShowSeat.objects.filter(theater=booking.theater, seat=booking.seat).update(
                status=ShowSeat.STATUS_AVAILABLE,
                current_reservation=None
            )

    if is_ajax:
        return JsonResponse({'success': True, 'message': msg, 'booking_id': booking.id})
    messages.success(request, msg)
    return redirect('profile')


@login_required(login_url='/login/')
def delete_booking_view(request, booking_id):
    """
    Allows a patron to delete their own cancelled booking from their history.
    Confirmed bookings cannot be deleted directly without cancelling first.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required to delete ticket.")

    booking = get_object_or_404(Booking, id=booking_id)
    if booking.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        raise PermissionDenied("You do not have permission to delete this ticket.")

    if booking.status != Booking.STATUS_CANCELLED:
        msg = "Only cancelled tickets can be deleted from your history."
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
            return JsonResponse({'success': False, 'message': msg, 'error': msg}, status=400)
        messages.error(request, msg)
        return redirect('profile')

    ref = booking.booking_reference
    if ref:
        deleted_count, _ = Booking.objects.filter(
            user=request.user,
            booking_reference=ref,
            status=Booking.STATUS_CANCELLED
        ).delete()
    else:
        booking.delete()
        deleted_count = 1

    msg = f"Ticket ({ref or f'#{booking_id}'}) has been permanently deleted from your history."
    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
        return JsonResponse({'success': True, 'message': msg, 'booking_id': booking_id, 'deleted_count': deleted_count})
    messages.success(request, msg)
    return redirect('profile')


@login_required(login_url='/login/')
def delete_bulk_bookings_view(request):
    """
    Allows a patron to delete multiple cancelled bookings at once.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required to delete tickets.")

    booking_ids_raw = request.POST.getlist('booking_ids')
    if not booking_ids_raw:
        try:
            import json
            data = json.loads(request.body.decode('utf-8'))
            booking_ids_raw = data.get('booking_ids', [])
        except Exception:
            booking_ids_raw = []

    booking_ids = []
    for bid in booking_ids_raw:
        try:
            booking_ids.append(int(bid))
        except (ValueError, TypeError):
            continue

    if not booking_ids:
        msg = "No valid cancelled tickets were selected for deletion."
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
            return JsonResponse({'success': False, 'message': msg, 'error': msg}, status=400)
        messages.warning(request, msg)
        return redirect('profile')

    target_bookings = Booking.objects.filter(
        user=request.user,
        id__in=booking_ids,
        status=Booking.STATUS_CANCELLED
    )
    deleted_ids = list(target_bookings.values_list('id', flat=True))
    refs = list(target_bookings.exclude(booking_reference__isnull=True).exclude(booking_reference='').values_list('booking_reference', flat=True))

    q_filter = Q(user=request.user, status=Booking.STATUS_CANCELLED) & (Q(id__in=booking_ids) | Q(booking_reference__in=refs))
    deleted_count, _ = Booking.objects.filter(q_filter).delete()

    msg = f"Successfully removed {deleted_count} cancelled ticket(s) from your history."
    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
        return JsonResponse({
            'success': True,
            'message': msg,
            'deleted_count': deleted_count,
            'booking_ids': booking_ids,
            'deleted_ids': deleted_ids
        })
    messages.success(request, msg)
    return redirect('profile')


# ==============================================================================
# CINEMA MANAGEMENT & ADMIN VIEWS (IMPORTED FROM ADMIN_VIEWS)
# ==============================================================================
from .admin_views import (
    admin_dashboard_view,
    admin_movie_list_view,
    admin_movie_wizard_view,
    admin_movie_duplicate_view,
    admin_movie_archive_view,
    admin_movie_delete_view,
    admin_genres_view,
    admin_languages_view,
    admin_cast_view,
    admin_posters_view,
    admin_cinemas_view,
    admin_theatre_locations_view,
    admin_screens_view,
    admin_shows_view,
    admin_reviews_view,
    admin_toggle_review_visibility,
    admin_delete_review,
    admin_review_reports_view,
    admin_resolve_report,
    admin_banners_view,
    admin_banner_settings_view,
    admin_users_view,
    admin_profile_view,
    api_theaters_by_location,
    api_add_genre,
    api_add_language,
    api_add_cast,
    api_save_banner_settings,
    api_update_banner_priority,
    api_toggle_banner_status,
    api_purge_banner_cache,
    api_quick_add_banner,
    api_banner_telemetry,
    staff_required,
)


@staff_required(perm='movies.view_booking')
def admin_analytics_csv_export_view(request):
    """
    Staff-protected streaming CSV export of analytics with formula injection mitigation.
    """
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
