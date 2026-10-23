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
    Movie, Genre, Language, Theater, ShowSeat, Booking, UserMovieView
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
            # Booked genre match (+3 per match)
            score += len(m_genre_ids & preferred_genre_ids) * 3
            # Viewed genre match (+2 per match)
            score += len(m_genre_ids & viewed_genre_ids) * 2
            # Booked language match (+1 per match)
            score += len(m_lang_ids & preferred_lang_ids) * 1
            # Quality bonus (average rating)
            score += float(m.average_rating) * 0.2
            # Popularity bonus
            score += min(m.popular_tickets, 20) * 0.1

            scored_candidates.append((score, m))

        scored_candidates.sort(key=lambda x: (x[0], x[1].average_rating, x[1].id), reverse=True)
        recommended = [item[1] for item in scored_candidates[:limit]]

        if len(recommended) >= limit:
            return recommended

        # Supplement with fallback popular movies if under limit
        existing_ids = {m.id for m in recommended}
        fallback_limit = limit - len(recommended)
        fallbacks = (
            base_qs.exclude(id__in=existing_ids)
            .annotate(popular_tickets=Count('bookings', filter=Q(bookings__status=Booking.STATUS_CONFIRMED), distinct=True))
            .order_by('-popular_tickets', '-average_rating', '-id')[:fallback_limit]
        )
        return recommended + list(fallbacks)

    # 4. Cold-Start Fallback (New user or no history):
    fallback_qs = (
        base_qs.annotate(
            popular_tickets=Count('bookings', filter=Q(bookings__status=Booking.STATUS_CONFIRMED), distinct=True)
        )
        .order_by('-popular_tickets', '-average_rating', '-release_date', '-id')[:limit]
    )
    return list(fallback_qs)


def filter_and_sort_movies(params):
    """
    Applies multi-facet filters, searches, and sorting to published movies.
    Ensures zero duplicate movies and optimized annotations.
    """
    now = timezone.now()
    today = timezone.localdate()

    # Base Query: Published movies with prefetched relationships
    qs = (
        Movie.objects.filter(is_published=True)
        .prefetch_related('genres', 'languages')
    )

    # 1. Search Query (Case-insensitive title search)
    search_query = params.get('search', '').strip()
    if search_query:
        qs = qs.filter(name__icontains=search_query)

    # 2. Genre Filter
    genre_slug = params.get('genre', '').strip()
    if genre_slug:
        qs = qs.filter(genres__slug=genre_slug)

    # 3. Language Filter
    lang_code = params.get('lang', '').strip()
    if lang_code:
        qs = qs.filter(languages__code__iexact=lang_code)

    # 4. City Filter
    city_name = params.get('city', '').strip()
    if city_name:
        qs = qs.filter(theaters__city__iexact=city_name)

    # 5. Theater Filter
    theater_name = params.get('theater', '').strip()
    if theater_name:
        theater_filter = Q(theaters__name__iexact=theater_name)
        if city_name:
            theater_filter &= Q(theaters__city__iexact=city_name)
        qs = qs.filter(theater_filter)

    # 6. Release Date / Period Filter
    release_period = params.get('release_period', '').strip().lower()
    release_from = params.get('release_from', '').strip()
    release_to = params.get('release_to', '').strip()

    if release_period == 'upcoming':
        qs = qs.filter(release_date__gt=today)
    elif release_period == 'now_playing':
        qs = qs.filter(release_date__lte=today)
    elif release_period == 'last_30_days':
        qs = qs.filter(release_date__range=(today - timedelta(days=30), today))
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

    # 7. Minimum Rating Filter
    rating_min_str = params.get('rating_min', '').strip()
    rating_min_val = None
    if rating_min_str:
        try:
            rating_min_val = float(rating_min_str)
            if rating_min_val > 0:
                # Require calculated average_rating >= threshold and at least 1 verified rating
                qs = qs.filter(average_rating__gte=rating_min_val, rating_count__gt=0)
        except ValueError:
            rating_min_val = None

    # 8. Available Showtimes Filter
    available_shows = params.get('available_shows', '').strip().lower() in ('1', 'true', 'yes', 'on')
    if available_shows:
        # Movie must have upcoming show schedules with available seats
        qs = qs.filter(
            theaters__time__gte=now,
            theaters__show_seats__status=ShowSeat.STATUS_AVAILABLE
        )

    # 9. Annotate Popularity and Lowest Upcoming Price for Sorting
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

    # 10. Sorting with Allowlist
    sort_key = params.get('sort', '').strip().lower()
    allowed_sorts = {
        'popularity': ('-popular_tickets', '-average_rating', '-release_date', '-id'),
        'newest': (F('release_date').desc(nulls_last=True), '-id'),
        'rating': ('-average_rating', '-rating_count', '-id'),
        'price_asc': (F('lowest_price').asc(nulls_last=True), '-id'),
        'price_desc': (F('lowest_price').desc(nulls_last=True), '-id'),
    }

    if sort_key in allowed_sorts:
        order_tuple = allowed_sorts[sort_key]
    elif search_query or genre_slug or city_name or theater_name:
        sort_key = 'popularity'
        order_tuple = allowed_sorts['popularity']
    else:
        sort_key = 'newest'
        order_tuple = allowed_sorts['newest']

    qs = qs.distinct().order_by(*order_tuple)

    has_active_filters = bool(
        search_query or genre_slug or lang_code or city_name or theater_name or
        release_period or release_from or release_to or (rating_min_val is not None) or
        available_shows
    )

    metadata = {
        'search_query': search_query,
        'selected_genre': genre_slug,
        'selected_lang': lang_code,
        'selected_city': city_name,
        'selected_theater': theater_name,
        'selected_period': release_period,
        'release_from': release_from,
        'release_to': release_to,
        'selected_rating_min': rating_min_str if rating_min_val is not None else '',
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
