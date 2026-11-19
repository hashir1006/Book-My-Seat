"""
Movie Discovery, Advanced Multi-Facet Filtering, Sorting, and Personalized Recommendations
BookMySeat Django Application
"""

from datetime import timedelta
from decimal import Decimal
from django.db import models
from django.db.models import (
    Q, Count, Min, F, Case, When, Value, IntegerField, DecimalField
)
from django.utils import timezone
from .models import (
    Movie, Genre, Language, Theater, ShowSeat, Booking, UserMovieView, CarouselConfig
)


def record_movie_view(request, movie):
    """
    Privacy-conscious recent view recording.
    Maintains a maximum of 10 recent views per user or anonymous session.
    """
    if not movie or not movie.id:
        return

    now = timezone.now()

    if request.user.is_authenticated:
        # User is authenticated: update or create view record for this user and movie
        view_obj, created = UserMovieView.objects.update_or_create(
            user=request.user,
            movie=movie,
            defaults={'viewed_at': now, 'session_key': request.session.session_key}
        )
        # Trim older views beyond 10 for this user
        user_views = UserMovieView.objects.filter(user=request.user).order_by('-viewed_at')
        if user_views.count() > 10:
            excess_ids = list(user_views.values_list('id', flat=True)[10:])
            UserMovieView.objects.filter(id__in=excess_ids).delete()
    else:
        # Anonymous visitor: track via session
        if not request.session.session_key:
            try:
                request.session.save()
            except Exception:
                pass

        session_key = request.session.session_key
        if session_key:
            UserMovieView.objects.update_or_create(
                session_key=session_key,
                movie=movie,
                user=None,
                defaults={'viewed_at': now}
            )
            # Trim older session views beyond 10
            sess_views = UserMovieView.objects.filter(session_key=session_key, user=None).order_by('-viewed_at')
            if sess_views.count() > 10:
                excess_ids = list(sess_views.values_list('id', flat=True)[10:])
                UserMovieView.objects.filter(id__in=excess_ids).delete()

        # Also maintain a fast session list of recent movie IDs
        recent_ids = request.session.get('recent_movie_ids', [])
        if movie.id in recent_ids:
            recent_ids.remove(movie.id)
        recent_ids.insert(0, movie.id)
        request.session['recent_movie_ids'] = recent_ids[:10]
        request.session.modified = True


def get_personalized_recommendations(user=None, session_key=None, current_movie_id=None, limit=6):
    """
    Multi-signal recommendation engine:
    1. Highest weight: User's confirmed bookings (purchased genres/languages).
    2. Medium weight: User's recent browsing history (viewed genres/languages).
    3. Cold-start fallback: Top-performing published movies based on confirmed tickets & ratings.
    """
    now = timezone.now()
    base_qs = Movie.objects.filter(is_published=True)
    if current_movie_id:
        base_qs = base_qs.exclude(id=current_movie_id)

    preferred_genre_ids = set()
    preferred_lang_ids = set()
    viewed_genre_ids = set()

    # 1. Purchase Signals (Confirmed Bookings)
    if user and user.is_authenticated:
        confirmed_bookings = Booking.objects.filter(
            user=user,
            status=Booking.STATUS_CONFIRMED
        ).select_related('movie')

        for b in confirmed_bookings:
            if b.movie:
                preferred_genre_ids.update(b.movie.genres.values_list('id', flat=True))
                preferred_lang_ids.update(b.movie.languages.values_list('id', flat=True))

    # 2. Browsing Signals (Recent Views)
    recent_views_qs = UserMovieView.objects.none()
    if user and user.is_authenticated:
        recent_views_qs = UserMovieView.objects.filter(user=user).select_related('movie')[:5]
    elif session_key:
        recent_views_qs = UserMovieView.objects.filter(session_key=session_key, user=None).select_related('movie')[:5]

    for rv in recent_views_qs:
        if rv.movie:
            viewed_genre_ids.update(rv.movie.genres.values_list('id', flat=True))

    # 3. Score candidates if user has preference signals
    has_signals = bool(preferred_genre_ids or preferred_lang_ids or viewed_genre_ids)

    if has_signals:
        candidate_qs = base_qs.filter(
            Q(genres__id__in=preferred_genre_ids | viewed_genre_ids) |
            Q(languages__id__in=preferred_lang_ids)
        ).distinct()

        # Score candidates
        candidate_qs = candidate_qs.annotate(
            popular_tickets=Count('bookings', filter=Q(bookings__status=Booking.STATUS_CONFIRMED), distinct=True)
        )

        scored_candidates = []
        for m in candidate_qs.prefetch_related('genres', 'languages')[:25]:
            m_genre_ids = set(m.genres.values_list('id', flat=True))
            m_lang_ids = set(m.languages.values_list('id', flat=True))

            score = 0
            reason = "Trending Favorite"
            booked_match = m_genre_ids & preferred_genre_ids
            viewed_match = m_genre_ids & viewed_genre_ids
            lang_match = m_lang_ids & preferred_lang_ids

            if booked_match:
                score += len(booked_match) * 3
                matching_genre = m.genres.filter(id__in=booked_match).first()
                genre_name = matching_genre.name if matching_genre else "Favorite"
                reason = f"Based on your {genre_name} bookings"
            elif viewed_match:
                score += len(viewed_match) * 2
                matching_genre = m.genres.filter(id__in=viewed_match).first()
                genre_name = matching_genre.name if matching_genre else "Recent"
                reason = f"Recently viewed in {genre_name}"
            elif lang_match:
                score += len(lang_match) * 1
                reason = "Matches your preferred language"

            # Quality bonus (average rating)
            score += float(m.average_rating or m.rating or 0) * 0.2
            # Popularity bonus
            score += min(m.popular_tickets, 20) * 0.1

            m.recommendation_reason = reason
            scored_candidates.append((score, m))

        scored_candidates.sort(key=lambda x: (x[0], x[1].average_rating, x[1].id), reverse=True)
        recommended = [item[1] for item in scored_candidates[:limit]]

        if len(recommended) >= limit:
            return recommended

        # Supplement with fallback popular movies if under limit
        existing_ids = {m.id for m in recommended}
        fallback_limit = limit - len(recommended)
        fallbacks = list(
            base_qs.exclude(id__in=existing_ids)
            .annotate(popular_tickets=Count('bookings', filter=Q(bookings__status=Booking.STATUS_CONFIRMED), distinct=True))
            .order_by('-popular_tickets', '-average_rating', '-id')[:fallback_limit]
        )
        for fb in fallbacks:
            fb.recommendation_reason = "Top Rated & Trending"
        return recommended + fallbacks

    # 4. Cold-Start Fallback (New user or no history):
    fallback_qs = list(
        base_qs.annotate(
            popular_tickets=Count('bookings', filter=Q(bookings__status=Booking.STATUS_CONFIRMED), distinct=True)
        )
        .order_by('-popular_tickets', '-average_rating', '-release_date', '-id')[:limit]
    )
    for fb in fallback_qs:
        fb.recommendation_reason = "Top Rated & Trending"
    return fallback_qs


def get_watched_genre_banner_movies(user=None, session_key=None, limit=None):
    """
    Fetches real users' previously watched/viewed genre movie banners for the hero carousel.
    1. For authenticated user: examines confirmed/attended bookings and user views.
    2. For anonymous user with active session: examines session views.
    3. Platform real-user fallback: discovers the most-watched genres across all users in the system.
    4. Retrieves top published movies matching those watched genres (with valid images/posters).
    5. Falls back to top-rated published movies with images if needed.
    Respects real-time CarouselConfig policies (max_slots, fallback_strategy, emergency_kill_switch).
    """
    try:
        config = CarouselConfig.get_solo()
    except Exception:
        config = None

    if limit is None:
        limit = config.max_slots if config else 5

    kill_switch = config.emergency_kill_switch if config else False
    fallback_strategy = config.fallback_strategy if config else 'personalized'

    base_qs = Movie.objects.filter(is_published=True).exclude(image='').exclude(image__isnull=True)
    if not base_qs.exists():
        base_qs = Movie.objects.filter(is_published=True)

    # 1. Fetch promotional movies unless emergency kill switch is activated
    now = timezone.now()
    if kill_switch:
        promotional_movies = []
    else:
        promo_qs = (
            base_qs.filter(is_promotional_banner=True)
            .filter(Q(banner_start_time__isnull=True) | Q(banner_start_time__lte=now))
            .filter(Q(banner_end_time__isnull=True) | Q(banner_end_time__gte=now))
            .prefetch_related('genres', 'languages')
            .order_by('-banner_priority', '-release_date', '-id')
        )
        promotional_movies = list(promo_qs[:limit])

    promo_ids = {m.id for m in promotional_movies}

    # If strict promo only or all slots already filled, return immediately
    if fallback_strategy == 'strict' or len(promotional_movies) >= limit:
        return promotional_movies, []

    # If highest rated strategy: fill remaining slots directly with highest rated movies
    if fallback_strategy == 'highest_rated':
        remaining_slots = max(0, limit - len(promotional_movies))
        fallbacks = (
            base_qs.exclude(id__in=promo_ids)
            .prefetch_related('genres', 'languages')
            .order_by('-average_rating', '-release_date')[:remaining_slots]
        )
        return promotional_movies + list(fallbacks), []

    # Default 'personalized' strategy: discover watched genres
    watched_genre_ids = set()

    # User-specific history (Bookings & Views)
    if user and user.is_authenticated:
        booking_movie_ids = Booking.objects.filter(
            user=user,
            status=Booking.STATUS_CONFIRMED
        ).values_list('movie_id', flat=True)
        if booking_movie_ids:
            watched_genre_ids.update(
                Genre.objects.filter(movies__id__in=booking_movie_ids).values_list('id', flat=True)
            )

        view_movie_ids = UserMovieView.objects.filter(user=user).values_list('movie_id', flat=True)
        if view_movie_ids:
            watched_genre_ids.update(
                Genre.objects.filter(movies__id__in=view_movie_ids).values_list('id', flat=True)
            )
    elif session_key:
        session_view_ids = UserMovieView.objects.filter(session_key=session_key).values_list('movie_id', flat=True)
        if session_view_ids:
            watched_genre_ids.update(
                Genre.objects.filter(movies__id__in=session_view_ids).values_list('id', flat=True)
            )

    # Platform real-user fallback
    if not watched_genre_ids:
        all_watched_movie_ids = set(Booking.objects.filter(status=Booking.STATUS_CONFIRMED).values_list('movie_id', flat=True))
        all_watched_movie_ids.update(UserMovieView.objects.values_list('movie_id', flat=True))
        popular_genres = (
            Genre.objects.filter(movies__id__in=all_watched_movie_ids)
            .annotate(genre_count=Count('movies'))
            .order_by('-genre_count')
        )
        watched_genre_ids.update(popular_genres.values_list('id', flat=True)[:5])

    watched_genres_qs = Genre.objects.filter(id__in=watched_genre_ids)
    watched_genre_names = list(watched_genres_qs.values_list('name', flat=True))

    # Fetch candidate movies in watched genres
    candidate_movies = (
        base_qs.exclude(id__in=promo_ids)
        .filter(genres__id__in=watched_genre_ids)
        .prefetch_related('genres', 'languages')
        .distinct()
        .annotate(matched_genre_count=Count('genres', filter=Q(genres__id__in=watched_genre_ids)))
        .order_by('-matched_genre_count', '-average_rating', '-release_date')
    )

    remaining_slots = max(0, limit - len(promotional_movies))
    banner_movies = promotional_movies + list(candidate_movies[:remaining_slots])

    # Supplement with top published movies if still under limit
    if len(banner_movies) < limit:
        existing_ids = {m.id for m in banner_movies}
        fallbacks = (
            base_qs.exclude(id__in=existing_ids)
            .prefetch_related('genres', 'languages')
            .order_by('-average_rating', '-release_date')[:limit - len(banner_movies)]
        )
        banner_movies.extend(fallbacks)

    return banner_movies, watched_genre_names



def filter_and_sort_movies(params):
    """
    Applies multi-facet filters, searches, and sorting to published movies.
    Ensures zero duplicate movies and optimized annotations.
    Supported filters:
      - Title search (search, q, title)
      - Genre (slug or display name)
      - Language (ISO code or full name)
      - City (theater location)
      - Theater (cinema name)
      - Release Date (periods: now_playing, upcoming, last_30_days, range: release_from/release_to, or release_date)
      - Rating (threshold on average_rating / rating)
      - Show Timings (morning: 6am-12pm, afternoon: 12pm-4pm, evening: 4pm-8pm, night: 8pm onwards)
      - Available Showtimes (only upcoming shows with available seats)
    Supported sorts:
      - Popularity (confirmed bookings count, rating)
      - Newest (release date)
      - Rating (highest average rating)
      - Ticket Price (lowest upcoming seat price asc/desc)
    """
    now = timezone.now()
    today = timezone.localdate()

    # Base Query: Published movies with prefetched relationships
    qs = (
        Movie.objects.filter(is_published=True)
        .prefetch_related('genres', 'languages')
    )

    # 1. Search Query (Case-insensitive title search)
    search_query = (params.get('search') or params.get('q') or params.get('title') or '').strip()
    if search_query:
        qs = qs.filter(name__icontains=search_query)

    # 2. Genre Filter (supports slug or display name)
    genre_val = (params.get('genre') or '').strip()
    if genre_val:
        qs = qs.filter(Q(genres__slug__iexact=genre_val) | Q(genres__name__iexact=genre_val))

    # 3. Language Filter (supports code or full name)
    lang_val = (params.get('lang') or params.get('language') or '').strip()
    if lang_val:
        qs = qs.filter(Q(languages__code__iexact=lang_val) | Q(languages__name__iexact=lang_val))

    # 4. Release Date / Period Filter
    release_period = params.get('release_period', '').strip().lower()
    release_from = params.get('release_from', '').strip()
    release_to = params.get('release_to', '').strip()
    exact_release_date = params.get('release_date', '').strip()

    if release_period == 'upcoming':
        qs = qs.filter(release_date__gt=today)
    elif release_period == 'now_playing':
        qs = qs.filter(release_date__lte=today)
    elif release_period == 'last_30_days':
        qs = qs.filter(release_date__range=(today - timedelta(days=30), today))
    elif exact_release_date:
        try:
            exact_dt = timezone.datetime.strptime(exact_release_date, '%Y-%m-%d').date()
            qs = qs.filter(release_date=exact_dt)
        except ValueError:
            pass
    elif release_from or release_to:
        if release_from:
            try:
                from_dt = timezone.datetime.strptime(release_from, '%Y-%m-%d').date()
                qs = qs.filter(release_date__gte=from_dt)
            except ValueError:
                pass
        if release_to:
            try:
                to_dt = timezone.datetime.strptime(release_to, '%Y-%m-%d').date()
                qs = qs.filter(release_date__lte=to_dt)
            except ValueError:
                pass

    # 5. Minimum Rating Filter
    rating_min_str = (params.get('rating_min') or params.get('min_rating') or params.get('rating') or '').strip()
    rating_min_val = None
    if rating_min_str:
        try:
            rating_min_val = float(rating_min_str)
            if rating_min_val > 0:
                qs = qs.filter(
                    Q(average_rating__gte=rating_min_val) |
                    Q(rating__gte=rating_min_val, average_rating=0)
                )
        except ValueError:
            rating_min_val = None

    # 6. Combined Theater Screening Conditions (City, Theater, Show Timings, Available Seats)
    city_name = params.get('city', '').strip()
    theater_name = params.get('theater', '').strip()
    show_timing = (params.get('show_timing') or params.get('timing') or params.get('slot') or '').strip().lower()
    available_shows = params.get('available_shows', '').strip().lower() in ('1', 'true', 'yes', 'on')

    theater_conditions = Q()
    if city_name:
        theater_conditions &= Q(theaters__city__iexact=city_name)
    if theater_name:
        theater_conditions &= Q(theaters__name__iexact=theater_name)

    if show_timing == 'morning':
        # 6 AM to 12 PM
        theater_conditions &= Q(theaters__time__hour__gte=6, theaters__time__hour__lt=12)
    elif show_timing == 'afternoon':
        # 12 PM to 4 PM
        theater_conditions &= Q(theaters__time__hour__gte=12, theaters__time__hour__lt=16)
    elif show_timing == 'evening':
        # 4 PM to 8 PM
        theater_conditions &= Q(theaters__time__hour__gte=16, theaters__time__hour__lt=20)
    elif show_timing == 'night':
        # 8 PM onwards or late night before 6 AM
        theater_conditions &= (Q(theaters__time__hour__gte=20) | Q(theaters__time__hour__lt=6))

    if available_shows:
        theater_conditions &= Q(
            theaters__time__gte=now,
            theaters__show_seats__status=ShowSeat.STATUS_AVAILABLE
        )

    if theater_conditions:
        qs = qs.filter(theater_conditions)

    # 7. Annotate Popularity and Lowest Upcoming Price for Sorting
    qs = qs.annotate(
        popular_tickets=Count(
            'bookings',
            filter=Q(bookings__status=Booking.STATUS_CONFIRMED),
            distinct=True
        ),
        lowest_price=Min(
            'theaters__show_seats__price',
            filter=Q(theaters__time__gte=now, theaters__show_seats__status=ShowSeat.STATUS_AVAILABLE)
        )
    )

    # 8. Sorting with Allowlist and Aliases
    sort_raw = params.get('sort', '').strip().lower()
    sort_aliases = {
        'popular': 'popularity',
        'most_popular': 'popularity',
        'popularity': 'popularity',
        'newest': 'newest',
        'newest_release': 'newest',
        'newest_releases': 'newest',
        'latest': 'newest',
        'release_date': 'newest',
        'rating': 'rating',
        'highest_rating': 'rating',
        'top_rated': 'rating',
        'price': 'price_asc',
        'ticket_price': 'price_asc',
        'price_asc': 'price_asc',
        'lowest_price': 'price_asc',
        'price_desc': 'price_desc',
        'highest_price': 'price_desc',
    }
    sort_key = sort_aliases.get(sort_raw, '')

    allowed_sorts = {
        'popularity': ('-popular_tickets', '-average_rating', '-release_date', '-id'),
        'newest': (F('release_date').desc(nulls_last=True), '-id'),
        'rating': ('-average_rating', '-rating_count', '-id'),
        'price_asc': (F('lowest_price').asc(nulls_last=True), '-id'),
        'price_desc': (F('lowest_price').desc(nulls_last=True), '-id'),
    }

    if sort_key in allowed_sorts:
        order_tuple = allowed_sorts[sort_key]
    elif search_query or genre_val or city_name or theater_name or show_timing:
        sort_key = 'popularity'
        order_tuple = allowed_sorts['popularity']
    else:
        sort_key = 'newest'
        order_tuple = allowed_sorts['newest']

    qs = qs.distinct().order_by(*order_tuple)

    has_active_filters = bool(
        search_query or genre_val or lang_val or city_name or theater_name or
        release_period or release_from or release_to or exact_release_date or
        (rating_min_val is not None) or show_timing or available_shows
    )

    metadata = {
        'search_query': search_query,
        'selected_genre': genre_val,
        'selected_lang': lang_val,
        'selected_city': city_name,
        'selected_theater': theater_name,
        'selected_period': release_period,
        'release_from': release_from,
        'release_to': release_to,
        'release_date': exact_release_date,
        'selected_rating_min': rating_min_str if rating_min_val is not None else '',
        'selected_show_timing': show_timing,
        'available_shows': available_shows,
        'selected_sort': sort_key,
        'has_active_filters': has_active_filters,
    }

    return qs, metadata


def get_discovery_filter_options(selected_city=None):
    """
    Retrieves dynamic filter choices for sidebar/bar controls.
    """
    genres = Genre.objects.all().order_by('name')
    languages = Language.objects.all().order_by('name')

    cities = (
        Theater.objects.exclude(city__isnull=True)
        .exclude(city='')
        .values_list('city', flat=True)
        .distinct()
        .order_by('city')
    )

    theater_qs = Theater.objects.all()
    if selected_city:
        theater_qs = theater_qs.filter(city__iexact=selected_city)

    theaters = (
        theater_qs.values_list('name', flat=True)
        .distinct()
        .order_by('name')
    )

    return {
        'genres': genres,
        'languages': languages,
        'cities': cities,
        'theaters': theaters,
    }
