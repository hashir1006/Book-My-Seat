import csv
import functools
import json
import os
import re
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Avg, Sum
from django.http import JsonResponse, HttpResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
import logging

logger = logging.getLogger(__name__)
from django.core.cache import cache
from .models import (
    Movie, MoviePoster, Venue, Theater, Screen, ShowSchedule, Seat, ShowSeat,
    Genre, Language, CastMember, Review, ReviewReport, Booking, PaymentTransaction,
    validate_youtube_url, extract_youtube_video_id, validate_image_file,
    ensure_show_seats_exist, reclaim_expired_holds, SeatReservation, CarouselConfig,
    refund_payment_and_cancel_booking, TicketDeliveryLog
)
from .analytics import (
    get_admin_dashboard_metrics, get_revenue_and_booking_trends,
    get_theater_occupancy_stats, get_most_booked_movies, get_peak_booking_hours,
    parse_date_range, generate_analytics_csv_response
)
from .image_security import (
    download_and_attach_cast_avatar, validate_and_sanitize_image_url,
    SSRFSecurityError, ImageValidationError
)


# ==============================================================================
# PERMISSION & DECORATORS
# ==============================================================================

def staff_required(view_func=None, *, perm=None, get_perm=None, post_perm=None, any_perm=True):
    """
    Method-aware decorator ensuring user is authenticated and has staff or superuser privileges.
    Optionally enforces method-specific module permissions using Django's permission framework:
    - get_perm: required for GET and HEAD requests.
    - post_perm: required for POST requests.
    - perm: default permission required if method-specific perm is not defined.

    - Unauthenticated requests are redirected to the login page (HTTP 302).
    - Authenticated users without staff or superuser privileges receive HTTP 403.
    - Superusers (request.user.is_superuser) bypass module permission checks automatically.
    - Staff users without the required method/module permission receive HTTP 403.
    - User privileges are strictly read-only and never modified.
    """
    def decorator(fn):
        @login_required(login_url='/admin-login/')
        @functools.wraps(fn)
        def _wrapped_view(request, *args, **kwargs):
            if not (request.user.is_staff or request.user.is_superuser):
                raise PermissionDenied("Staff credentials required to access the cinema administration hub.")

            if not request.user.is_superuser:
                # Resolve method-specific permission requirement
                active_perm = None
                if request.method in ('GET', 'HEAD'):
                    active_perm = get_perm or perm
                elif request.method == 'POST':
                    active_perm = post_perm or perm
                else:
                    active_perm = perm

                if active_perm:
                    perms = [active_perm] if isinstance(active_perm, str) else list(active_perm)
                    if any_perm:
                        has_access = any(request.user.has_perm(p) for p in perms)
                    else:
                        has_access = all(request.user.has_perm(p) for p in perms)
                    if not has_access:
                        raise PermissionDenied(f"Module permission required for {request.method}: {', '.join(perms)}")

            return fn(request, *args, **kwargs)

        _wrapped_view.is_staff_required = True
        _wrapped_view.required_perm = perm
        _wrapped_view.get_perm = get_perm
        _wrapped_view.post_perm = post_perm
        _wrapped_view.any_perm = any_perm
        return _wrapped_view

    if view_func is not None:
        return decorator(view_func)
    return decorator


def superuser_required(view_func=None):
    """
    Decorator ensuring user is authenticated and has superuser privileges.
    Unauthenticated requests are redirected to the login page (HTTP 302).
    Authenticated users without superuser privileges are rejected with PermissionDenied (HTTP 403).
    Used for superuser-only operations: user privilege management, system security settings,
    and access to the Users & Permissions directory.
    """
    def decorator(fn):
        @login_required(login_url='/admin-login/')
        @functools.wraps(fn)
        def _wrapped_view(request, *args, **kwargs):
            if not request.user.is_superuser:
                raise PermissionDenied("Superuser credentials required for administrative user management.")
            return fn(request, *args, **kwargs)

        _wrapped_view.is_superuser_required = True
        return _wrapped_view

    if view_func is not None:
        return decorator(view_func)
    return decorator


def get_admin_nav_context(active_nav='dashboard'):
    """Shared navigation metrics for admin sidebar."""
    now = timezone.now()
    return {
        'active_nav': active_nav,
        'total_movies_count': Movie.objects.count(),
        'published_movies_count': Movie.objects.filter(is_published=True).count(),
        'draft_movies_count': Movie.objects.filter(status=Movie.STATUS_DRAFT).count(),
        'active_theaters_count': Theater.objects.values('name').distinct().count(),
        'total_reviews_count': Review.objects.count(),
        'pending_reports_count': ReviewReport.objects.filter(is_resolved=False).count(),
        'active_banners_count': Movie.objects.filter(is_promotional_banner=True, is_published=True).count(),
        'total_bookings_count': Booking.objects.count(),
        'total_payments_count': PaymentTransaction.objects.count(),
        'total_users_count': User.objects.count(),
    }


INDIAN_CINEMA_DIRECTORY = {
    'Maharashtra': {
        'Mumbai': [
            {'name': 'PVR ICON: Phoenix Palladium, Lower Parel', 'area': 'Lower Parel'},
            {'name': 'PVR Maison Boutique: Jio World Drive, BKC', 'area': 'BKC'},
            {'name': 'INOX Megaplex: Inorbit Mall, Malad', 'area': 'Malad'},
            {'name': 'PVR INOX: Dynamix Mall, Juhu', 'area': 'Juhu'},
            {'name': 'Cinépolis: Viviana Mall, Thane', 'area': 'Thane'},
            {'name': 'Miraj Cinemas: Wadala', 'area': 'Wadala'},
            {'name': 'MovieMax: Sion', 'area': 'Sion'},
            {'name': 'PVR: Infiniti Mall, Versova', 'area': 'Versova'},
            {'name': 'INOX: R-City Mall, Ghatkopar', 'area': 'Ghatkopar'},
            {'name': 'Carnival Cinemas: Oshiwara, Andheri West', 'area': 'Andheri West'},
            {'name': 'Sterling Cineplex: Fort, South Mumbai', 'area': 'Fort'},
        ],
        'Pune': [
            {'name': 'Cinépolis: Seasons Mall, Magarpatta City', 'area': 'Magarpatta'},
            {'name': 'INOX: Bund Garden Road', 'area': 'Bund Garden'},
            {'name': 'PVR: Phoenix Marketcity, Viman Nagar', 'area': 'Viman Nagar'},
            {'name': 'PVR: Pavillion Mall, SB Road', 'area': 'Shivaji Nagar'},
            {'name': 'E-Square Multiplex: University Road', 'area': 'University Road'},
        ],
        'Nagpur': [
            {'name': 'Cinépolis: VR Nagpur Mall, Medical Square', 'area': 'Medical Square'},
            {'name': 'PVR: Empress City Mall', 'area': 'Empress City'},
            {'name': 'INOX: Poonam Mall, Wardhaman Nagar', 'area': 'Wardhaman Nagar'},
        ],
        'Thane': [
            {'name': 'Cinépolis VIP 4DX: Viviana Mall, Thane', 'area': 'Eastern Express Hwy'},
            {'name': 'INOX: Korum Mall', 'area': 'Samata Nagar'},
            {'name': 'Cinema Star: High Street Mall', 'area': 'Kapurbawdi'},
        ],
        'Navi Mumbai': [
            {'name': 'PVR: Seawoods Grand Central Mall', 'area': 'Seawoods'},
            {'name': 'INOX: Glomax Mall, Kharghar', 'area': 'Kharghar'},
            {'name': 'Cinépolis: Nexus Seawoods', 'area': 'Nerul'},
        ],
    },
    'Delhi NCR': {
        'New Delhi': [
            {'name': "PVR Director's Cut: Ambience Mall, Vasant Kunj", 'area': 'Vasant Kunj'},
            {'name': 'Cinépolis: DLF Avenue, Saket', 'area': 'Saket'},
            {'name': 'INOX: Insignia (Epicuria, Nehru Place)', 'area': 'Nehru Place'},
            {'name': 'PVR: Select CITYWALK (Saket)', 'area': 'Saket'},
            {'name': 'PVR Plaza: Connaught Place', 'area': 'Connaught Place'},
            {'name': 'PVR Priya: Vasant Vihar', 'area': 'Vasant Vihar'},
        ],
        'Noida': [
            {'name': 'PVR Superplex: Logix City Centre (Sector 32)', 'area': 'Sector 32'},
            {'name': 'Cinépolis: The Grand Venice Mall, Greater Noida', 'area': 'Greater Noida'},
            {'name': 'Wave Cinemas: Sector 18', 'area': 'Sector 18'},
        ],
        'Gurugram': [
            {'name': 'PVR: Ambience Mall, NH-8', 'area': 'Ambience Island'},
            {'name': 'INOX: Worldmark (Sector 65)', 'area': 'Sector 65'},
            {'name': 'PVR: MGF Metropolitan Mall', 'area': 'MG Road'},
        ],
    },
    'Karnataka': {
        'Bengaluru': [
            {'name': 'Cinépolis: Nexus Shantiniketan (Whitefield)', 'area': 'Whitefield'},
            {'name': 'INOX: Forum South Bangalore (Kanakapura Road)', 'area': 'Kanakapura Road'},
            {'name': 'PVR: Orion Mall (Rajajinagar)', 'area': 'Rajajinagar'},
            {'name': 'PVR: Vega City Mall IMAX (Bannerghatta Road)', 'area': 'Bannerghatta Road'},
            {'name': 'INOX: Garuda Mall (Magrath Road)', 'area': 'CBD'},
            {'name': 'PVR: Phoenix Marketcity (Mahadevapura)', 'area': 'Mahadevapura'},
        ],
        'Mysuru': [
            {'name': 'DRC Cinemas: BM Habitat Mall, Jayalakshmipuram', 'area': 'Jayalakshmipuram'},
            {'name': 'INOX: Mall of Mysore', 'area': 'Nazarbad'},
        ],
    },
    'Telangana': {
        'Hyderabad': [
            {'name': 'AMB Cinemas: Superplex (Gachibowli)', 'area': 'Gachibowli'},
            {'name': 'Prasads Multiplex: Large Screen (Necklace Road)', 'area': 'Khairatabad'},
            {'name': 'PVR: Inorbit Mall (Cyberabad)', 'area': 'Hitec City'},
            {'name': 'Cinépolis: Manjeera Mall (Kukatpally)', 'area': 'Kukatpally'},
            {'name': 'INOX: GVK One Mall (Banjara Hills)', 'area': 'Banjara Hills'},
            {'name': 'PVR: Next Galleria Mall (Panjagutta)', 'area': 'Panjagutta'},
        ],
    },
    'Tamil Nadu': {
        'Chennai': [
            {'name': 'SPI Cinemas: Sathyam (Royapettah)', 'area': 'Royapettah'},
            {'name': 'PVR: Express Avenue Mall (Royapettah)', 'area': 'Royapettah'},
            {'name': 'INOX: Phoenix Marketcity (Velachery)', 'area': 'Velachery'},
            {'name': 'AGS Cinemas: T. Nagar', 'area': 'T. Nagar'},
            {'name': 'PVR: VR Chennai (Anna Nagar)', 'area': 'Anna Nagar'},
        ],
        'Coimbatore': [
            {'name': 'The Cinema: Brookefields Mall', 'area': 'R.S. Puram'},
            {'name': 'INOX: Prozone Mall (Saravanampatti)', 'area': 'Saravanampatti'},
        ],
    },
    'West Bengal': {
        'Kolkata': [
            {'name': 'INOX: South City Mall (Prince Anwar Shah Road)', 'area': 'Jadavpur'},
            {'name': 'PVR: Mani Square Mall (EM Bypass)', 'area': 'EM Bypass'},
            {'name': 'Cinépolis: Acropolis Mall (Rajdanga)', 'area': 'Kasba'},
            {'name': 'INOX: Quest Mall (Park Circus)', 'area': 'Park Circus'},
            {'name': 'Navina Cinema: Tollygunge', 'area': 'Tollygunge'},
        ],
    },
    'Gujarat': {
        'Ahmedabad': [
            {'name': 'Cinépolis: Alpha One Mall (Vastrapur)', 'area': 'Vastrapur'},
            {'name': 'PVR: Acropolis Mall (Thaltej)', 'area': 'Thaltej'},
            {'name': 'INOX: Himalaya Mall (Drive-In Road)', 'area': 'Drive-In Road'},
            {'name': 'Time Cinema: CG Road', 'area': 'Navrangpura'},
        ],
        'Surat': [
            {'name': 'PVR: Rahul Raj Mall (Dumas Road)', 'area': 'Dumas Road'},
            {'name': 'INOX: VR Surat (Magdalla)', 'area': 'Magdalla'},
        ],
    },
    'Rajasthan': {
        'Jaipur': [
            {'name': 'Raj Mandir Cinema: Bhagwan Das Road', 'area': 'MI Road'},
            {'name': 'INOX: Crystal Palm (Bais Godam)', 'area': 'Bais Godam'},
            {'name': 'Cinépolis: World Trade Park (Malviya Nagar)', 'area': 'Malviya Nagar'},
        ],
    },
    'Uttar Pradesh': {
        'Lucknow': [
            {'name': 'PVR: Phoenix United Mall (Alambagh)', 'area': 'Alambagh'},
            {'name': 'Cinépolis: One Awadh Center (Gomti Nagar)', 'area': 'Gomti Nagar'},
            {'name': 'Wave Cinemas: Gomti Nagar', 'area': 'Gomti Nagar'},
        ],
    },
    'Kerala': {
        'Kochi': [
            {'name': 'PVR: LuLu Mall (Edappally)', 'area': 'Edappally'},
            {'name': 'Cinépolis: Centre Square Mall (MG Road)', 'area': 'MG Road'},
            {'name': 'Shenoys Theatre: MG Road', 'area': 'Shenoys'},
        ],
    },
    'Punjab / Chandigarh': {
        'Chandigarh': [
            {'name': 'PVR: Elante Mall (Industrial Area Phase 1)', 'area': 'Phase 1'},
            {'name': 'Cinépolis: Bestech Square Mall (Mohali)', 'area': 'Mohali'},
        ],
    },
    'Andhra Pradesh': {
        'Visakhapatnam': [
            {'name': 'INOX: Varun Beach (Beach Road)', 'area': 'Beach Road'},
            {'name': 'PVR: VMRDA City Central Mall (Maddilapalem)', 'area': 'Maddilapalem'},
            {'name': 'Cinepolis: Sreekanya (Gajuwaka)', 'area': 'Gajuwaka'},
        ],
        'Vijayawada': [
            {'name': 'PVR: Ripples Mall (MG Road)', 'area': 'MG Road'},
            {'name': 'INOX: LEPL Icon Mall (Patamata)', 'area': 'Patamata'},
            {'name': 'Cinépolis: Power One Mall', 'area': 'Benz Circle'},
        ],
    },
    'Madhya Pradesh': {
        'Indore': [
            {'name': 'PVR: Treasure Island Mall (MG Road)', 'area': 'MG Road'},
            {'name': 'INOX: C21 Mall (Vijay Nagar)', 'area': 'Vijay Nagar'},
            {'name': 'Cinépolis: Phoenix Citadel Mall (MR 10)', 'area': 'MR 10'},
        ],
        'Bhopal': [
            {'name': 'Cinépolis: DB City Mall (Arera Hills)', 'area': 'Arera Hills'},
            {'name': 'PVR: Aura Mall (Gulmohar)', 'area': 'Gulmohar'},
        ],
    },
    'Bihar': {
        'Patna': [
            {'name': 'Cinépolis: P&M Mall (Patliputra)', 'area': 'Patliputra'},
            {'name': 'Mona Cinema: Gandhi Maidan', 'area': 'Gandhi Maidan'},
            {'name': 'Regent Cinema: East Gandhi Maidan', 'area': 'Gandhi Maidan'},
        ],
    },
    'Odisha': {
        'Bhubaneswar': [
            {'name': 'Cinépolis: Esplanade One Mall (Rasulgarh)', 'area': 'Rasulgarh'},
            {'name': 'INOX: Bhawani Mall (Saheed Nagar)', 'area': 'Saheed Nagar'},
            {'name': 'PVR: DN Regalia Mall (Patrapada)', 'area': 'Patrapada'},
        ],
    },
    'Assam': {
        'Guwahati': [
            {'name': 'PVR: City Centre Mall (GS Road)', 'area': 'GS Road'},
            {'name': 'Cinépolis: Central Mall (Christian Basti)', 'area': 'Christian Basti'},
            {'name': 'Gold Digital Cinema: Paltan Bazaar', 'area': 'Paltan Bazaar'},
        ],
    },
    'Goa': {
        'Panaji': [
            {'name': 'INOX: Osia Commercial Arcade (Margao)', 'area': 'Margao'},
            {'name': 'INOX: Mall De Goa (Porvorim)', 'area': 'Porvorim'},
            {'name': 'Samrat Cinema: Panjim City', 'area': 'Panjim'},
        ],
    },
    'Jharkhand': {
        'Ranchi': [
            {'name': 'PVR: Nucleus Mall (Circular Road)', 'area': 'Circular Road'},
            {'name': 'Cinépolis: Spring City Mall (Hinoo)', 'area': 'Hinoo'},
        ],
    },
    'Uttarakhand': {
        'Dehradun': [
            {'name': 'PVR: Pacific Mall (Rajpur Road)', 'area': 'Rajpur Road'},
            {'name': 'Cinépolis: Cross Road Mall (Old Survey Road)', 'area': 'Old Survey Road'},
        ],
    },
    'Jammu & Kashmir': {
        'Srinagar': [
            {'name': 'INOX Multiplex: Shivpora, Srinagar', 'area': 'Shivpora'},
        ],
        'Jammu': [
            {'name': 'Wave Cinemas: Wave Mall (Channi Himmat)', 'area': 'Channi Himmat'},
            {'name': 'MovieTime: Palm Island Mall (Canal Road)', 'area': 'Canal Road'},
        ],
    },
}


def get_theater_area(name, city=None):
    """Accurately categorizes cinema theatre name into its specific locality/area."""
    if not name:
        return 'City Center'

    # 1. First check existing database Theaters (e.g. BMX in Ambarnath)
    try:
        th_qs = Theater.objects.filter(name__iexact=name).exclude(area__isnull=True).exclude(area='')
        if city:
            th_match = th_qs.filter(city__iexact=city).first()
            if th_match and th_match.area:
                return th_match.area
        th_first = th_qs.first()
        if th_first and th_first.area:
            return th_first.area
    except Exception:
        pass

    # 2. Check existing database Venues
    try:
        v_qs = Venue.objects.filter(name__iexact=name).exclude(area__isnull=True).exclude(area='')
        if city:
            v_match = v_qs.filter(city__iexact=city).first()
            if v_match and v_match.area:
                return v_match.area
        v_first = v_qs.first()
        if v_first and v_first.area:
            return v_first.area
    except Exception:
        pass

    # 3. Check directory mapping
    for st, cities_map in INDIAN_CINEMA_DIRECTORY.items():
        for c_name, t_list in cities_map.items():
            if city and city.lower() != c_name.lower():
                continue
            for t_info in t_list:
                if t_info['name'].lower() == name.lower():
                    return t_info['area']
                if name.lower() in t_info['name'].lower() or t_info['name'].lower() in name.lower():
                    return t_info['area']

    known_areas = [
        'Ambarnath', 'Badlapur', 'Kalyan', 'Dombivli', 'Ulhasnagar', 'Thane', 'Bhiwandi',
        'Versova', 'Malad', 'BKC', 'Lower Parel', 'Juhu', 'Wadala',
        'Andheri', 'Bandra', 'Borivali', 'Goregaon', 'Kandivali', 'Dadar', 'Kurla', 'Powai', 'Vikhroli', 'Ghatkopar', 'Mulund',
        'Vasant Kunj', 'Saket', 'Nehru Place', 'Connaught Place', 'Sector 32', 'Sector 18', 'Noida', 'Gurugram',
        'Whitefield', 'Kanakapura Road', 'Rajajinagar', 'Bannerghatta Road', 'CBD', 'Koramangala', 'Indiranagar',
        'Gachibowli', 'Khairatabad', 'Cyberabad', 'Kukatpally', 'Banjara Hills', 'Hitec City',
        'Magarpatta', 'Bund Garden', 'Viman Nagar', 'Shivaji Nagar', 'Kothrud', 'Hinjewadi',
        'Royapettah', 'Velachery', 'T. Nagar', 'Anna Nagar',
        'Jadavpur', 'EM Bypass', 'Kasba', 'Park Circus', 'Salt Lake',
        'Vastrapur', 'Thaltej', 'Drive-In Road', 'MI Road', 'Alambagh', 'Edappally', 'Cantonment'
    ]
    for area in known_areas:
        if area.lower() in name.lower():
            return area
    return f"{city} Central" if city else 'Central Area'


# ==============================================================================
# 1. EXECUTIVE DASHBOARD
# ==============================================================================

@staff_required
def admin_dashboard_view(request):
    """
    Executive Cinema Command Dashboard.
    Renders analytics, KPIs, quick stats, and quick-action links.
    """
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
    theater_stats = []
    movie_stats = get_most_booked_movies(start_dt, end_dt, limit=5)
    peak_hours, max_hour_count = [], 0

    recent_movies = (
        Movie.objects
        .prefetch_related('genres', 'languages')
        .annotate(theatre_count=Count('theaters', distinct=True))
        .order_by('-created_at', '-id')[:8]
    )

    context = {
        **get_admin_nav_context(active_nav='dashboard'),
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
        'recent_movies': recent_movies,
    }
    return render(request, 'movies/admin/dashboard.html', context)


# ==============================================================================
# 2. ALL MOVIES MANAGEMENT
# ==============================================================================

@staff_required(perm='movies.view_movie')
def admin_movie_list_view(request):
    """
    Catalog of all movies with multi-facet filters, search, pagination, and quick actions.
    """
    qs = (
        Movie.objects
        .prefetch_related('genres', 'languages')
        .annotate(
            theatre_count=Count('theaters', distinct=True),
            active_reviews_count=Count('reviews', filter=Q(reviews__is_hidden=False), distinct=True)
        )
    )

    # Search
    search_q = request.GET.get('q', '').strip()
    if search_q:
        qs = qs.filter(
            Q(name__icontains=search_q) |
            Q(original_title__icontains=search_q) |
            Q(slug__icontains=search_q) |
            Q(cast__icontains=search_q) |
            Q(cast_members__name__icontains=search_q)
        ).distinct()

    # Filters
    status_filter = request.GET.get('status', '').strip().upper()
    if status_filter:
        qs = qs.filter(status=status_filter)

    cert_filter = request.GET.get('certification', '').strip()
    if cert_filter:
        qs = qs.filter(age_certification=cert_filter)

    genre_id = request.GET.get('genre', '').strip()
    if genre_id and genre_id.isdigit():
        qs = qs.filter(genres__id=int(genre_id))

    lang_id = request.GET.get('language', '').strip()
    if lang_id and lang_id.isdigit():
        qs = qs.filter(languages__id=int(lang_id))

    banner_filter = request.GET.get('banner', '').strip()
    if banner_filter == 'enabled':
        qs = qs.filter(is_promotional_banner=True)
    elif banner_filter == 'disabled':
        qs = qs.filter(is_promotional_banner=False)

    location_filter = request.GET.get('location', '').strip()
    if location_filter:
        qs = qs.filter(theaters__name__icontains=location_filter).distinct()

    # Sorting
    sort_by = request.GET.get('sort', 'newest')
    if sort_by == 'title_asc':
        qs = qs.order_by('name')
    elif sort_by == 'title_desc':
        qs = qs.order_by('-name')
    elif sort_by == 'release_asc':
        qs = qs.order_by('release_date', 'id')
    elif sort_by == 'release_desc':
        qs = qs.order_by('-release_date', '-id')
    elif sort_by == 'rating_desc':
        qs = qs.order_by('-average_rating', '-rating_count')
    elif sort_by == 'duration_desc':
        qs = qs.order_by('-duration_minutes')
    else:
        qs = qs.order_by('-created_at', '-id')

    # Pagination (10 per page)
    paginator = Paginator(qs, 12)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)

    all_genres = Genre.objects.all().order_by('name')
    all_languages = Language.objects.all().order_by('name')

    context = {
        **get_admin_nav_context(active_nav='movies_all'),
        'movies': page_obj,
        'page_obj': page_obj,
        'total_results': paginator.count,
        'all_genres': all_genres,
        'all_languages': all_languages,
        'search_q': search_q,
        'status_filter': status_filter,
        'cert_filter': cert_filter,
        'genre_id': genre_id,
        'lang_id': lang_id,
        'banner_filter': banner_filter,
        'location_filter': location_filter,
        'sort_by': sort_by,
        'certification_choices': Movie.CERTIFICATION_CHOICES,
        'status_choices': Movie.STATUS_CHOICES,
    }
    return render(request, 'movies/admin/movie_list.html', context)


# ==============================================================================
# 3. MOVIE CREATION & EDITING WIZARD (7 STEPS)
# ==============================================================================

@staff_required(perm=['movies.view_movie', 'movies.add_movie', 'movies.change_movie'])
def admin_movie_wizard_view(request, movie_id=None):
    """
    7-step Guided Wizard for creating or editing a Movie.
    Step 1: Basic Information
    Step 2: Genre, Language & Classification
    Step 3: Cast & Crew
    Step 4: Media & Trailer
    Step 5: Theatre Location & Availability
    Step 6: Homepage Promotion Settings
    Step 7: Final Preview & Publish
    """
    movie = None
    is_edit = False
    if movie_id:
        movie = get_object_or_404(Movie, id=movie_id)
        is_edit = True

    errors = {}

    if request.method == 'POST':
        if not request.user.is_superuser:
            required_perm = 'movies.change_movie' if is_edit else 'movies.add_movie'
            if not request.user.has_perm(required_perm):
                raise PermissionDenied(f"Permission '{required_perm}' required to perform movie mutation.")

        action = request.POST.get('wizard_action', 'publish')  # 'save_draft', 'publish', 'publish_configure'

        # --- STEP 1: Basic Information ---
        name = request.POST.get('name', '').strip()
        original_title = request.POST.get('original_title', '').strip()
        slug_input = request.POST.get('slug', '').strip()
        synopsis = request.POST.get('synopsis', '').strip()
        description = request.POST.get('description', '').strip()
        release_date_str = request.POST.get('release_date', '').strip()
        duration_minutes_str = request.POST.get('duration_minutes', '120').strip()
        age_certification = request.POST.get('age_certification', 'UA').strip()
        movie_status = request.POST.get('status', Movie.STATUS_NOW_SHOWING if action == 'publish' else Movie.STATUS_DRAFT).strip()

        # Validation: Title
        if not name:
            errors['name'] = "Movie Title is required."

        # Validation: Duration
        try:
            duration_minutes = int(duration_minutes_str)
            if duration_minutes < 1 or duration_minutes > 600:
                errors['duration_minutes'] = "Movie duration must be between 1 and 600 minutes."
        except ValueError:
            errors['duration_minutes'] = "Invalid duration. Please enter a valid number of minutes."
            duration_minutes = 120

        # Validation: Release Date
        release_date = None
        if release_date_str:
            try:
                release_date = datetime.strptime(release_date_str, '%Y-%m-%d').date()
            except ValueError:
                errors['release_date'] = "Invalid release date format (YYYY-MM-DD required)."

        # Validation & Generation: Slug
        slug = slug_input
        if not slug:
            slug = slugify(name) or f"movie-{uuid.uuid4().hex[:6]}"
        else:
            slug = slugify(slug)

        slug_qs = Movie.objects.filter(slug=slug)
        if movie:
            slug_qs = slug_qs.exclude(pk=movie.pk)
        if slug_qs.exists():
            # If slug collision, generate a unique variant
            counter = 1
            cand = f"{slug}-{counter}"
            while Movie.objects.filter(slug=cand).exclude(pk=movie.pk if movie else None).exists():
                counter += 1
                cand = f"{slug}-{counter}"
            slug = cand

        # --- STEP 2: Classification ---
        primary_lang_id = request.POST.get('primary_language', '').strip()
        primary_language = None
        if primary_lang_id and primary_lang_id.isdigit():
            primary_language = Language.objects.filter(id=int(primary_lang_id)).first()

        selected_genre_ids = request.POST.getlist('genres')
        selected_language_ids = request.POST.getlist('languages')
        selected_subtitle_ids = request.POST.getlist('subtitle_languages')
        movie_format = request.POST.get('movie_format', '2D').strip()
        audio_format = request.POST.get('audio_format', 'Dolby Atmos').strip()
        country_of_origin = request.POST.get('country_of_origin', 'India').strip()

        # --- STEP 3: Cast & Crew ---
        selected_cast_ids = request.POST.getlist('cast_members')
        cast_summary = request.POST.get('cast', '').strip()

        # --- STEP 4: Media & Trailer ---
        poster_file = request.FILES.get('image')
        banner_file = request.FILES.get('banner_image')
        gallery_files = request.FILES.getlist('gallery_images')
        trailer_url = request.POST.get('trailer_url', '').strip()
        trailer_title = request.POST.get('trailer_title', '').strip()
        is_trailer_enabled = bool(request.POST.get('is_trailer_enabled'))

        if trailer_url:
            vid = extract_youtube_video_id(trailer_url)
            if not vid:
                errors['trailer_url'] = "Invalid YouTube URL. Please provide a valid watch link or youtu.be link."

        # Validate Poster File
        if poster_file:
            try:
                validate_image_file(poster_file)
            except ValidationError as ve:
                errors['image'] = str(ve.message if hasattr(ve, 'message') else ve)
        elif not movie or not movie.image:
            if action != 'save_draft':
                errors['image'] = "Primary movie poster image is required for publishing."

        if banner_file:
            try:
                validate_image_file(banner_file)
            except ValidationError as ve:
                errors['banner_image'] = str(ve.message if hasattr(ve, 'message') else ve)

        # --- STEP 6: Homepage Promotion ---
        is_promotional_banner = bool(request.POST.get('is_promotional_banner'))
        banner_duration_str = request.POST.get('banner_duration_seconds', '5').strip()
        banner_priority_str = request.POST.get('banner_priority', '0').strip()
        banner_start_str = request.POST.get('banner_start_time', '').strip()
        banner_end_str = request.POST.get('banner_end_time', '').strip()
        banner_title = request.POST.get('banner_title', '').strip()
        banner_subtitle = request.POST.get('banner_subtitle', '').strip()
        banner_cta_text = request.POST.get('banner_cta_text', 'Book Tickets').strip()
        banner_cta_url = request.POST.get('banner_cta_url', '').strip()

        banner_duration_seconds = 5
        try:
            banner_duration_seconds = int(banner_duration_str)
            if banner_duration_seconds < 2 or banner_duration_seconds > 30:
                errors['banner_duration_seconds'] = "Banner duration must be between 2 and 30 seconds."
        except ValueError:
            errors['banner_duration_seconds'] = "Invalid banner duration."

        banner_priority = 0
        try:
            banner_priority = int(banner_priority_str)
        except ValueError:
            pass

        banner_start_time = None
        if banner_start_str:
            try:
                banner_start_time = timezone.make_aware(datetime.strptime(banner_start_str, '%Y-%m-%dT%H:%M'))
            except Exception:
                pass

        banner_end_time = None
        if banner_end_str:
            try:
                banner_end_time = timezone.make_aware(datetime.strptime(banner_end_str, '%Y-%m-%dT%H:%M'))
            except Exception:
                pass

        # If there are errors, reload wizard with errors
        if errors and action != 'save_draft':
            messages.error(request, "Please correct the highlighted errors before publishing.")
        else:
            with transaction.atomic():
                # Publish vs Draft state
                if action == 'save_draft':
                    status_to_save = Movie.STATUS_DRAFT
                    is_published_val = False
                elif movie_status:
                    status_to_save = movie_status
                    is_published_val = (status_to_save in [Movie.STATUS_NOW_SHOWING, Movie.STATUS_UPCOMING, Movie.STATUS_RELEASED])
                else:
                    status_to_save = Movie.STATUS_NOW_SHOWING
                    is_published_val = True

                if not movie:
                    movie = Movie()

                movie.name = name
                movie.original_title = original_title
                movie.slug = slug
                movie.synopsis = synopsis
                movie.description = description
                movie.release_date = release_date
                movie.duration_minutes = duration_minutes
                movie.age_certification = age_certification
                movie.status = status_to_save
                movie.is_published = is_published_val

                movie.primary_language = primary_language
                movie.movie_format = movie_format
                movie.audio_format = audio_format
                movie.country_of_origin = country_of_origin
                movie.cast = cast_summary

                if poster_file:
                    movie.image = poster_file
                if banner_file:
                    movie.banner_image = banner_file

                movie.trailer_url = trailer_url
                movie.trailer_title = trailer_title
                movie.is_trailer_enabled = is_trailer_enabled

                # Promotion fields
                movie.is_promotional_banner = is_promotional_banner
                movie.banner_duration_seconds = banner_duration_seconds
                movie.banner_priority = banner_priority
                movie.banner_start_time = banner_start_time
                movie.banner_end_time = banner_end_time
                movie.banner_title = banner_title
                movie.banner_subtitle = banner_subtitle
                movie.banner_cta_text = banner_cta_text
                movie.banner_cta_url = banner_cta_url

                movie.save()

                # ManyToMany Associations (clean sync on add and edit)
                movie.genres.set(Genre.objects.filter(id__in=selected_genre_ids))
                movie.languages.set(Language.objects.filter(id__in=selected_language_ids))
                movie.subtitle_languages.set(Language.objects.filter(id__in=selected_subtitle_ids))
                movie.cast_members.set(CastMember.objects.filter(id__in=selected_cast_ids))

                # Step 4: Gallery Posters upload
                for g_file in gallery_files:
                    try:
                        validate_image_file(g_file)
                        MoviePoster.objects.create(movie=movie, image=g_file)
                    except ValidationError:
                        pass

                # Gallery removals
                remove_poster_ids = request.POST.getlist('remove_posters')
                if remove_poster_ids:
                    MoviePoster.objects.filter(movie=movie, id__in=remove_poster_ids).delete()

                # Step 5: Theatres Association & Multi-Show Scheduling
                loc_state = request.POST.get('location_state', 'Maharashtra').strip()
                loc_city = request.POST.get('location_city', 'Mumbai').strip()
                selected_theatre_names = request.POST.getlist('selected_theatres')
                if selected_theatre_names:
                    for t_name in selected_theatre_names:
                        clean_t_name = t_name.strip()
                        if clean_t_name and not Theater.objects.filter(movie=movie, name=clean_t_name).exists():
                            t_area = get_theater_area(clean_t_name, loc_city)
                            new_theater = Theater.objects.create(
                                name=clean_t_name,
                                movie=movie,
                                time=timezone.now() + timedelta(hours=3),
                                city=loc_city,
                                state=loc_state,
                                area=t_area
                            )
                            ensure_show_seats_exist(new_theater)

                # Multi-Show Schedules with 3 Distinct Tiered Prices (Regular, Premium, VIP)
                show_theatres = request.POST.getlist('show_theatre[]') or request.POST.getlist('show_theatre')
                show_times = request.POST.getlist('show_time[]') or request.POST.getlist('show_time')
                show_screens = request.POST.getlist('show_screen[]') or request.POST.getlist('show_screen')
                show_areas = request.POST.getlist('show_area[]') or request.POST.getlist('show_area')
                show_regs = request.POST.getlist('show_price_regular[]') or request.POST.getlist('show_price_regular')
                show_prems = request.POST.getlist('show_price_premium[]') or request.POST.getlist('show_price_premium')
                show_vips = request.POST.getlist('show_price_vip[]') or request.POST.getlist('show_price_vip')

                # Legacy single-show compatibility fallback
                if not show_theatres and request.POST.get('new_show_theatre'):
                    show_theatres = [request.POST.get('new_show_theatre')]
                    show_times = [request.POST.get('new_show_time')]
                    show_screens = ['Screen 1 (Standard 2D)']
                    base_p = request.POST.get('new_show_price', '200.00')
                    show_regs = [base_p]
                    show_prems = [str(Decimal(base_p) + Decimal('100.00'))]
                    show_vips = [str(Decimal(base_p) + Decimal('200.00'))]

                retained_theater_ids = set()
                retained_schedule_ids = set()

                for i in range(len(show_theatres)):
                    t_name = show_theatres[i].strip() if i < len(show_theatres) else ''
                    t_time_str = show_times[i].strip() if i < len(show_times) else ''
                    s_name = show_screens[i].strip() if i < len(show_screens) else 'Screen 1 (Standard 2D)'
                    t_specified_area = show_areas[i].strip() if i < len(show_areas) else ''
                    p_reg = Decimal(show_regs[i].strip() or '200.00') if i < len(show_regs) else Decimal('200.00')
                    p_prem = Decimal(show_prems[i].strip() or '300.00') if i < len(show_prems) else Decimal('300.00')
                    p_vip = Decimal(show_vips[i].strip() or '450.00') if i < len(show_vips) else Decimal('450.00')

                    if t_name and t_time_str:
                        try:
                            show_dt = timezone.make_aware(datetime.strptime(t_time_str, '%Y-%m-%dT%H:%M'))
                            t_area = t_specified_area or get_theater_area(t_name, loc_city)

                            # Reuse existing Theater if already scheduled for this movie & time, otherwise create
                            theater_obj = Theater.objects.filter(movie=movie, name=t_name, time=show_dt).first()
                            if not theater_obj:
                                theater_obj = Theater.objects.create(
                                    name=t_name,
                                    movie=movie,
                                    time=show_dt,
                                    city=loc_city,
                                    state=loc_state,
                                    area=t_area
                                )
                            else:
                                theater_obj.city = loc_city
                                theater_obj.state = loc_state
                                theater_obj.area = t_area
                                theater_obj.save(update_fields=['city', 'state', 'area'])

                            retained_theater_ids.add(theater_obj.id)

                            # Create or link Screen
                            screen_obj, _ = Screen.objects.get_or_create(
                                theater=theater_obj,
                                name=s_name,
                                defaults={'seating_capacity': 100, 'screen_type': 'Standard 2D/3D'}
                            )

                            # Create or update ShowSchedule
                            show_sched = ShowSchedule.objects.filter(movie=movie, screen=screen_obj, start_time=show_dt).first()
                            if not show_sched:
                                show_sched = ShowSchedule.objects.create(
                                    movie=movie,
                                    screen=screen_obj,
                                    start_time=show_dt,
                                    price=p_reg
                                )
                            else:
                                show_sched.price = p_reg
                                show_sched.save(update_fields=['price'])

                            retained_schedule_ids.add(show_sched.id)

                            # Ensure seats exist
                            ensure_show_seats_exist(theater_obj)
                            # Apply the 3 distinct tiered prices to ShowSeats in real time
                            for ss in theater_obj.show_seats.select_related('seat'):
                                row = (ss.seat.row_label or ss.seat.seat_number[:1]).upper()
                                cat = ss.seat.seat_category
                                if cat in [Seat.SEAT_RECLINER, Seat.SEAT_VIP] or row in ['A', 'B']:
                                    ss.price = p_vip
                                elif cat == Seat.SEAT_PREMIUM or row in ['C', 'D', 'E']:
                                    ss.price = p_prem
                                else:
                                    ss.price = p_reg
                                ss.save(update_fields=['price'])
                        except Exception as e:
                            logger.warning(f"Error scheduling show for {t_name}: {e}")

                # If shows were provided in form, clean up any unbooked removed shows for this movie
                if show_theatres and is_edit:
                    unbooked_theaters_to_remove = Theater.objects.filter(
                        movie=movie, bookings__isnull=True
                    ).exclude(id__in=retained_theater_ids)
                    unbooked_theaters_to_remove.delete()
                    ShowSchedule.objects.filter(
                        movie=movie
                    ).exclude(id__in=retained_schedule_ids).filter(
                        screen__theater__bookings__isnull=True
                    ).delete()

            if action == 'save_draft':
                messages.success(request, f"Movie '{movie.name}' saved as Draft successfully.")
                return redirect('admin_movie_edit', movie_id=movie.id)
            elif action == 'publish_configure':
                messages.success(request, f"Movie '{movie.name}' published! Now configure show schedules.")
                return redirect(f"{reverse('admin_movie_edit', kwargs={'movie_id': movie.id})}#step-5")
            else:
                messages.success(request, f"Movie '{movie.name}' has been successfully published!")
                return redirect('admin_movie_list')

    # Prefill / Form data
    all_genres = Genre.objects.all().order_by('name')
    all_languages = Language.objects.all().order_by('name')
    all_cast = CastMember.objects.all().order_by('name')

    # Existing gallery posters if edit
    existing_posters = movie.gallery_posters.all() if movie else []

    # Dynamic Indian states & cities hierarchy
    indian_states = list(INDIAN_CINEMA_DIRECTORY.keys())
    initial_cities = list(INDIAN_CINEMA_DIRECTORY.get('Maharashtra', {}).keys())

    # Build initial Mumbai theatres by area, merging static directory and database Theaters & Venues
    theaters_by_area = {}
    for t_item in INDIAN_CINEMA_DIRECTORY.get('Maharashtra', {}).get('Mumbai', []):
        area = t_item['area']
        if area not in theaters_by_area:
            theaters_by_area[area] = []
        if t_item['name'] not in theaters_by_area[area]:
            theaters_by_area[area].append(t_item['name'])

    # Include existing active database Theaters in Mumbai (e.g., BMX in Ambarnath)
    mumbai_theaters = Theater.objects.filter(is_active=True).filter(
        Q(city__iexact='Mumbai') | Q(area__iexact='Ambarnath') | Q(state__iexact='Maharashtra', city__iexact='Mumbai')
    )
    for th in mumbai_theaters:
        th_area = th.area or get_theater_area(th.name, 'Mumbai') or 'Mumbai'
        if th_area not in theaters_by_area:
            theaters_by_area[th_area] = []
        if th.name not in theaters_by_area[th_area]:
            theaters_by_area[th_area].append(th.name)

    # Include existing active database Venues in Mumbai
    mumbai_venues = Venue.objects.filter(is_active=True, city__iexact='Mumbai')
    for v in mumbai_venues:
        v_area = v.area or 'City Center'
        if v_area not in theaters_by_area:
            theaters_by_area[v_area] = []
        if v.name not in theaters_by_area[v_area]:
            theaters_by_area[v_area].append(v.name)

    theaters_by_area = dict(sorted(theaters_by_area.items()))

    # Current movie's assigned theatres
    movie_theatre_names = set(movie.theaters.values_list('name', flat=True)) if movie else set()

    # Preload existing show schedules for progressive cinema chain studio
    existing_shows_data = []
    if movie:
        schedules = ShowSchedule.objects.filter(movie=movie).select_related('screen__theater')
        cinema_map = {}
        for s in schedules:
            if not s.screen or not s.screen.theater:
                continue
            th = s.screen.theater
            t_name = th.name
            t_area = th.area or ''
            s_name = s.screen.name
            dt_str = s.start_time.strftime('%Y-%m-%dT%H:%M') if s.start_time else ''
            p_reg = float(s.price or 200.0)
            p_prem = float(s.price or 200.0) + 100.0
            p_vip = float(s.price or 200.0) + 250.0

            reg_s = th.show_seats.filter(seat__seat_category=Seat.SEAT_REGULAR).first()
            if reg_s: p_reg = float(reg_s.price)
            prem_s = th.show_seats.filter(seat__seat_category=Seat.SEAT_PREMIUM).first()
            if prem_s: p_prem = float(prem_s.price)
            vip_s = th.show_seats.filter(seat__seat_category=Seat.SEAT_VIP).first()
            if vip_s: p_vip = float(vip_s.price)

            if t_name not in cinema_map:
                cinema_map[t_name] = {
                    'theatre': t_name,
                    'area': t_area,
                    'screens': []
                }
            scr_entry = next((sc for sc in cinema_map[t_name]['screens'] if sc['screen_name'] == s_name), None)
            if not scr_entry:
                scr_entry = {
                    'screen_name': s_name,
                    'times': [],
                    'price_regular': p_reg,
                    'price_premium': p_prem,
                    'price_vip': p_vip
                }
                cinema_map[t_name]['screens'].append(scr_entry)
            if dt_str and dt_str not in scr_entry['times']:
                scr_entry['times'].append(dt_str)
        existing_shows_data = list(cinema_map.values())

    # Map of all active screens by theater name for instantaneous wizard screen selection
    theaters_screens_map = {}
    for s in Screen.objects.filter(is_active=True).select_related('theater').order_by('theater__name', 'name'):
        th_name = s.theater.name
        existing_list = theaters_screens_map.setdefault(th_name, [])
        if not any(item['name'] == s.name for item in existing_list):
            existing_list.append({
                'id': s.id,
                'name': s.name,
                'screen_type': s.screen_type,
                'seating_capacity': s.seating_capacity,
                'label': f"{s.name} ({s.screen_type} • {s.seating_capacity} seats)" if s.screen_type else s.name
            })

    movie_genre_ids = set(movie.genres.values_list('id', flat=True)) if movie else set()
    movie_language_ids = set(movie.languages.values_list('id', flat=True)) if movie else set()
    movie_subtitle_ids = set(movie.subtitle_languages.values_list('id', flat=True)) if movie else set()
    movie_cast_ids = set(movie.cast_members.values_list('id', flat=True)) if movie else set()

    context = {
        **get_admin_nav_context(active_nav='movies_add' if not is_edit else 'movies_all'),
        'movie': movie,
        'is_edit': is_edit,
        'errors': errors,
        'all_genres': all_genres,
        'all_languages': all_languages,
        'all_cast': all_cast,
        'movie_genre_ids': movie_genre_ids,
        'movie_language_ids': movie_language_ids,
        'movie_subtitle_ids': movie_subtitle_ids,
        'movie_cast_ids': movie_cast_ids,
        'existing_posters': existing_posters,
        'indian_states': indian_states,
        'initial_cities': initial_cities,
        'theaters_by_area': theaters_by_area,
        'movie_theatre_names': movie_theatre_names,
        'existing_shows_json': json.dumps(existing_shows_data),
        'theaters_screens_json': json.dumps(theaters_screens_map),
        'certification_choices': Movie.CERTIFICATION_CHOICES,
        'status_choices': Movie.STATUS_CHOICES,
    }
    return render(request, 'movies/admin/movie_wizard.html', context)


# ==============================================================================
# 4. MOVIE ACTIONS: DUPLICATE, ARCHIVE, DELETE
# ==============================================================================

@staff_required(perm='movies.add_movie')
def admin_movie_duplicate_view(request, movie_id):
    """
    Safely creates a draft duplicate of a movie with an independent slug.
    """
    orig = get_object_or_404(Movie, id=movie_id)
    with transaction.atomic():
        new_name = f"{orig.name} (Copy)"
        new_slug = slugify(new_name) or f"copy-{uuid.uuid4().hex[:6]}"
        counter = 1
        cand = new_slug
        while Movie.objects.filter(slug=cand).exists():
            cand = f"{new_slug}-{counter}"
            counter += 1

        copy_movie = Movie.objects.create(
            name=new_name,
            original_title=orig.original_title,
            slug=cand,
            synopsis=orig.synopsis,
            description=orig.description,
            image=orig.image,
            banner_image=orig.banner_image,
            trailer_url=orig.trailer_url,
            trailer_title=orig.trailer_title,
            is_trailer_enabled=orig.is_trailer_enabled,
            release_date=orig.release_date,
            duration_minutes=orig.duration_minutes,
            age_certification=orig.age_certification,
            movie_format=orig.movie_format,
            audio_format=orig.audio_format,
            country_of_origin=orig.country_of_origin,
            status=Movie.STATUS_DRAFT,
            is_published=False,
            primary_language=orig.primary_language,
            cast=orig.cast,
            banner_duration_seconds=orig.banner_duration_seconds,
            banner_priority=orig.banner_priority,
            banner_title=orig.banner_title,
            banner_subtitle=orig.banner_subtitle,
            banner_cta_text=orig.banner_cta_text,
            banner_cta_url=orig.banner_cta_url,
        )

        copy_movie.genres.set(orig.genres.all())
        copy_movie.languages.set(orig.languages.all())
        copy_movie.subtitle_languages.set(orig.subtitle_languages.all())
        copy_movie.cast_members.set(orig.cast_members.all())

    messages.success(request, f"Successfully created draft duplicate: '{copy_movie.name}'.")
    return redirect('admin_movie_edit', movie_id=copy_movie.id)


@staff_required(perm='movies.change_movie')
def admin_movie_restore_view(request, movie_id):
    """Restores an archived movie to Draft/Unpublished state."""
    movie = get_object_or_404(Movie, id=movie_id)
    movie.status = Movie.STATUS_DRAFT
    movie.is_archived = False
    movie.is_published = False
    movie.save(update_fields=['status', 'is_published'])
    messages.success(request, f"Movie '{movie.name}' has been restored to Drafts. You can now edit and republish it.")
    return redirect('admin_movie_list')


@staff_required(perm='movies.change_movie')
def admin_movie_publish_toggle_view(request, movie_id):
    """Toggles movie between Published and Draft/Unpublished state."""
    movie = get_object_or_404(Movie, id=movie_id)
    if movie.is_archived:
        messages.error(request, f"Cannot publish '{movie.name}' because it is archived. Restore it to Drafts first.")
        return redirect('admin_movie_list')

    if movie.is_published:
        movie.is_published = False
        movie.status = Movie.STATUS_DRAFT
        movie.save(update_fields=['is_published', 'status'])
        messages.info(request, f"Movie '{movie.name}' has been unpublished and moved to Draft.")
    else:
        # Validate required publishing information
        validation_errors = []
        if not movie.name or not movie.name.strip():
            validation_errors.append("Movie Title is required.")
        if not movie.description and not movie.synopsis:
            validation_errors.append("Synopsis or description is required.")
        if not movie.duration_minutes or movie.duration_minutes < 1:
            validation_errors.append("Valid duration is required.")
        if not movie.image:
            validation_errors.append("Primary poster image is required.")

        if validation_errors:
            messages.error(request, f"Cannot publish '{movie.name}': " + " ".join(validation_errors))
            return redirect('admin_movie_edit', movie_id=movie.id)

        movie.is_published = True
        movie.status = Movie.STATUS_NOW_SHOWING
        movie.save(update_fields=['is_published', 'status'])
        messages.success(request, f"Movie '{movie.name}' is now Published and live on BookMySeat.")

    return redirect('admin_movie_list')


@staff_required(perm='movies.change_movie')
def admin_movie_archive_view(request, movie_id):
    """Archives a movie and withdraws it from public publication, checking for upcoming shows."""
    movie = get_object_or_404(Movie, id=movie_id)
    now = timezone.now()

    future_shows_count = ShowSchedule.objects.filter(movie=movie, start_time__gte=now).count()
    legacy_theaters_count = Theater.objects.filter(movie=movie, time__gte=now).count()
    total_future = max(future_shows_count, legacy_theaters_count)

    movie.status = Movie.STATUS_ARCHIVED
    movie.is_published = False
    movie.save(update_fields=['status', 'is_published'])

    if total_future > 0:
        messages.warning(
            request,
            f"Movie '{movie.name}' was archived, but has {total_future} upcoming scheduled show(s). "
            f"Please cancel or reschedule these shows to prevent patron booking discrepancies."
        )
    else:
        messages.info(request, f"Movie '{movie.name}' has been archived and hidden from public discovery.")

    return redirect('admin_movie_list')


@staff_required(perm='movies.delete_movie')
def admin_movie_delete_view(request, movie_id):
    """
    Safely deletes a movie if no confirmed bookings, scheduled shows, or reviews exist.
    If historical dependencies exist, prevents hard deletion to safeguard financial audit trails.
    """
    movie = get_object_or_404(Movie, id=movie_id)

    # Check for active/confirmed paid bookings immediately
    bookings_count = Booking.objects.filter(movie=movie).count()
    if bookings_count > 0:
        messages.error(
            request,
            f"Cannot delete '{movie.name}' because it has {bookings_count} confirmed booking(s). "
            f"To preserve financial records and customer tickets, archive this movie instead."
        )
        return redirect('admin_movie_list')

    shows_count = ShowSchedule.objects.filter(movie=movie).count() + Theater.objects.filter(movie=movie).count()
    reviews_count = Review.objects.filter(movie=movie).count()
    has_dependencies = (shows_count > 0 or reviews_count > 0)

    if request.method == 'POST':
        if has_dependencies:
            messages.error(
                request,
                f"Cannot delete '{movie.name}' because {shows_count} show schedule(s) "
                f"and {reviews_count} review(s) depend on it. Hard deletion is blocked to protect historical audit trails. "
                f"Please Archive this movie instead."
            )
            return redirect('admin_movie_list')

        movie_name = movie.name
        movie.delete()
        messages.success(request, f"Movie '{movie_name}' has been permanently deleted.")
        return redirect('admin_movie_list')

    context = {
        **get_admin_nav_context(active_nav='movies_all'),
        'movie': movie,
        'bookings_count': bookings_count,
        'shows_count': shows_count,
        'reviews_count': reviews_count,
        'has_dependencies': has_dependencies,
    }
    return render(request, 'movies/admin/movie_delete_confirm.html', context)


# ==============================================================================
# 5. GENRES & LANGUAGES MANAGEMENT
# ==============================================================================

@staff_required(get_perm='movies.view_genre')
def admin_genres_view(request):
    """Lists, adds, and edits genres."""
    if request.method == 'POST':
        action = request.POST.get('action', 'add')
        if not request.user.is_superuser:
            required_perm = 'movies.change_genre' if action == 'edit' else 'movies.add_genre'
            if not request.user.has_perm(required_perm):
                raise PermissionDenied(f"Permission '{required_perm}' required to modify genres.")

        if action == 'edit':
            genre_id = request.POST.get('genre_id')
            genre = get_object_or_404(Genre, id=genre_id)
            new_name = request.POST.get('name', '').strip()
            if new_name:
                genre.name = new_name
                genre.slug = slugify(new_name) or genre.slug
                genre.save(update_fields=['name', 'slug'])
                messages.success(request, f"Genre updated to '{new_name}'.")
        else:
            name = request.POST.get('name', '').strip()
            if name:
                slug = slugify(name)
                if not Genre.objects.filter(slug=slug).exists():
                    Genre.objects.create(name=name, slug=slug)
                    messages.success(request, f"Genre '{name}' created successfully.")
                else:
                    messages.warning(request, f"Genre with slug '{slug}' already exists.")
        return redirect('admin_genres')

    genres = Genre.objects.annotate(movie_count=Count('movies')).order_by('name')
    context = {
        **get_admin_nav_context(active_nav='movies_genres'),
        'genres': genres,
    }
    return render(request, 'movies/admin/genres_list.html', context)


@staff_required(perm='movies.delete_genre')
def admin_genre_delete_view(request, genre_id):
    """Safely deletes a genre if no movies are assigned to it."""
    genre = get_object_or_404(Genre, id=genre_id)
    movie_count = genre.movies.count()
    if movie_count > 0:
        messages.error(
            request,
            f"Cannot delete genre '{genre.name}' because {movie_count} movie(s) are assigned to it. "
            f"Remove this genre from those titles first."
        )
    else:
        name = genre.name
        genre.delete()
        messages.success(request, f"Genre '{name}' deleted successfully.")
    return redirect('admin_genres')


@staff_required(get_perm='movies.view_language')
def admin_languages_view(request):
    """Lists, adds, and edits languages."""
    if request.method == 'POST':
        action = request.POST.get('action', 'add')
        if not request.user.is_superuser:
            required_perm = 'movies.change_language' if action == 'edit' else 'movies.add_language'
            if not request.user.has_perm(required_perm):
                raise PermissionDenied(f"Permission '{required_perm}' required to modify languages.")

        if action == 'edit':
            lang_id = request.POST.get('lang_id')
            lang = get_object_or_404(Language, id=lang_id)
            new_name = request.POST.get('name', '').strip()
            new_code = request.POST.get('code', '').strip().lower()
            if new_name:
                lang.name = new_name
                if new_code:
                    lang.code = new_code
                lang.save(update_fields=['name', 'code'])
                messages.success(request, f"Language updated to '{new_name}'.")
        else:
            name = request.POST.get('name', '').strip()
            code = request.POST.get('code', '').strip().lower()
            if name:
                if not Language.objects.filter(name__iexact=name).exists():
                    Language.objects.create(name=name, code=code)
                    messages.success(request, f"Language '{name}' created successfully.")
                else:
                    messages.warning(request, f"Language '{name}' already exists.")
        return redirect('admin_languages')

    languages = Language.objects.annotate(movie_count=Count('movies')).order_by('name')
    context = {
        **get_admin_nav_context(active_nav='movies_languages'),
        'languages': languages,
    }
    return render(request, 'movies/admin/languages_list.html', context)


@staff_required(perm='movies.delete_language')
def admin_language_delete_view(request, language_id):
    """Safely deletes a language if no movies are assigned to it."""
    lang = get_object_or_404(Language, id=language_id)
    assigned_count = lang.movies.count() + Movie.objects.filter(primary_language=lang).count()
    if assigned_count > 0:
        messages.error(
            request,
            f"Cannot delete language '{lang.name}' because {assigned_count} movie(s) depend on it. "
            f"Reassign those titles before deletion."
        )
    else:
        name = lang.name
        lang.delete()
        messages.success(request, f"Language '{name}' deleted successfully.")
    return redirect('admin_languages')


# ==============================================================================
# 6. CAST & CREW DIRECTORY & TALENT LOOKUPS
# ==============================================================================

DEMONYM_MAP = {
    'pakistani': ('Pakistan', '🇵🇰'),
    'indian': ('India', '🇮🇳'),
    'american': ('United States', '🇺🇸'),
    'british': ('United Kingdom', '🇬🇧'),
    'english': ('United Kingdom', '🇬🇧'),
    'irish': ('Ireland', '🇮🇪'),
    'canadian': ('Canada', '🇨🇦'),
    'australian': ('Australia', '🇦🇺'),
    'south korean': ('South Korea', '🇰🇷'),
    'korean': ('South Korea', '🇰🇷'),
    'japanese': ('Japan', '🇯🇵'),
    'chinese': ('China', '🇨🇳'),
    'french': ('France', '🇫🇷'),
    'german': ('Germany', '🇩🇪'),
    'spanish': ('Spain', '🇪🇸'),
    'italian': ('Italy', '🇮🇹'),
    'mexican': ('Mexico', '🇲🇽'),
    'brazilian': ('Brazil', '🇧🇷'),
    'russian': ('Russia', '🇷🇺'),
    'turkish': ('Turkey', '🇹🇷'),
    'iranian': ('Iran', '🇮🇷'),
    'egyptian': ('Egypt', '🇪🇬'),
    'nigerian': ('Nigeria', '🇳🇬'),
    'south african': ('South Africa', '🇿🇦'),
    'new zealand': ('New Zealand', '🇳🇿'),
    'kiwi': ('New Zealand', '🇳🇿'),
    'lebanese': ('Lebanon', '🇱🇧'),
    'bahraini': ('Bahrain', '🇧🇭'),
    'malian': ('Mali', '🇲🇱'),
    'tuareg': ('Mali', '🇲🇱'),
    'saudi': ('Saudi Arabia', '🇸🇦'),
    'emirati': ('United Arab Emirates', '🇦🇪'),
    'kuwaiti': ('Kuwait', '🇰🇼'),
    'qatari': ('Qatar', '🇶🇦'),
    'jordanian': ('Jordan', '🇯🇴'),
    'syrian': ('Syria', '🇸🇾'),
    'iraqi': ('Iraq', '🇮🇶'),
    'moroccan': ('Morocco', '🇲🇦'),
    'algerian': ('Algeria', '🇩🇿'),
    'tunisian': ('Tunisia', '🇹🇳'),
    'scottish': ('United Kingdom', '🇬🇧'),
    'welsh': ('United Kingdom', '🇬🇧'),
    'swedish': ('Sweden', '🇸🇪'),
    'norwegian': ('Norway', '🇳🇴'),
    'danish': ('Denmark', '🇩🇰'),
    'dutch': ('Netherlands', '🇳🇱'),
    'belgian': ('Belgium', '🇧🇪'),
    'swiss': ('Switzerland', '🇨🇭'),
    'austrian': ('Austria', '🇦🇹'),
    'polish': ('Poland', '🇵🇱'),
    'ukrainian': ('Ukraine', '🇺🇦'),
    'greek': ('Greece', '🇬🇷'),
    'portuguese': ('Portugal', '🇵🇹'),
    'argentinian': ('Argentina', '🇦🇷'),
    'argentine': ('Argentina', '🇦🇷'),
    'colombian': ('Colombia', '🇨🇴'),
    'chilean': ('Chile', '🇨🇱'),
    'indonesian': ('Indonesia', '🇮🇩'),
    'malaysian': ('Malaysia', '🇲🇾'),
    'filipino': ('Philippines', '🇵🇭'),
    'thai': ('Thailand', '🇹🇭'),
    'vietnamese': ('Vietnam', '🇻🇳'),
    'bangladeshi': ('Bangladesh', '🇧🇩'),
    'sri lankan': ('Sri Lanka', '🇱🇰'),
    'nepali': ('Nepal', '🇳🇵'),
}

COUNTRY_DIRECT_MAP = {
    'india': ('India', '🇮🇳'),
    'united states': ('United States', '🇺🇸'),
    'usa': ('United States', '🇺🇸'),
    'united kingdom': ('United Kingdom', '🇬🇧'),
    'uk': ('United Kingdom', '🇬🇧'),
    'pakistan': ('Pakistan', '🇵🇰'),
    'south korea': ('South Korea', '🇰🇷'),
    'korea': ('South Korea', '🇰🇷'),
    'canada': ('Canada', '🇨🇦'),
    'australia': ('Australia', '🇦🇺'),
    'ireland': ('Ireland', '🇮🇪'),
    'japan': ('Japan', '🇯🇵'),
    'china': ('China', '🇨🇳'),
    'france': ('France', '🇫🇷'),
    'germany': ('Germany', '🇩🇪'),
    'spain': ('Spain', '🇪🇸'),
    'italy': ('Italy', '🇮🇹'),
    'russia': ('Russia', '🇷🇺'),
    'turkey': ('Turkey', '🇹🇷'),
    'brazil': ('Brazil', '🇧🇷'),
    'mexico': ('Mexico', '🇲🇽'),
    'new zealand': ('New Zealand', '🇳🇿'),
    'lebanon': ('Lebanon', '🇱🇧'),
    'bahrain': ('Bahrain', '🇧🇭'),
    'mali': ('Mali', '🇲🇱'),
    'saudi arabia': ('Saudi Arabia', '🇸🇦'),
    'uae': ('United Arab Emirates', '🇦🇪'),
    'united arab emirates': ('United Arab Emirates', '🇦🇪'),
    'qatar': ('Qatar', '🇶🇦'),
    'kuwait': ('Kuwait', '🇰🇼'),
    'morocco': ('Morocco', '🇲🇦'),
    'algeria': ('Algeria', '🇩🇿'),
    'tunisia': ('Tunisia', '🇹🇳'),
}


def extract_country(text):
    """Extracts country name and flag from description or bio string."""
    if not text:
        return ('Global', '🌐')
    t = text.lower()
    for d in sorted(DEMONYM_MAP.keys(), key=len, reverse=True):
        if re.search(r'\b' + re.escape(d) + r'\b', t):
            return DEMONYM_MAP[d]
    for c in sorted(COUNTRY_DIRECT_MAP.keys(), key=len, reverse=True):
        if re.search(r'\b' + re.escape(c) + r'\b', t):
            return COUNTRY_DIRECT_MAP[c]
    return ('Global', '🌐')


def fetch_celebrity_image(name, page_title=None):
    """
    Multi-tier celebrity image fetcher:
    1. Checks Wikipedia page props for official Wikidata P18 image claim.
    2. Inspects Wikipedia pageimages and embedded photos.
    3. Fallbacks to Wikimedia Commons bitmap search.
    """
    if not name:
        return ''
    clean_name = re.sub(r'\s*\([^)]*\)', '', name).strip()
    cache_key = f"celeb_img_v4_{slugify(clean_name)}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    import urllib.request
    import urllib.parse
    user_agent = {'User-Agent': 'BookMySeatAdmin/1.0 (contact: admin@bookmyseat.local)'}

    # Tier 1: Wikipedia PageProps -> Wikidata P18 (Official portrait claim)
    try:
        title = page_title or clean_name
        url = (
            f"https://en.wikipedia.org/w/api.php?action=query&titles={urllib.parse.quote(title)}"
            f"&prop=pageprops|pageimages|images&ppprop=wikibase_item&pithumbsize=320&pilicense=any&format=json"
        )
        req = urllib.request.Request(url, headers=user_agent)
        with urllib.request.urlopen(req, timeout=3.5) as r:
            data = json.loads(r.read().decode('utf-8'))
            pages = data.get('query', {}).get('pages', {})
            for pid, p in pages.items():
                if pid == '-1':
                    continue
                if p.get('thumbnail', {}).get('source'):
                    thumb = p['thumbnail']['source']
                    cache.set(cache_key, thumb, 86400 * 7)
                    return thumb

                # Check Wikidata P18 claim
                wb_item = p.get('pageprops', {}).get('wikibase_item')
                if wb_item:
                    try:
                        w_url = f"https://www.wikidata.org/w/api.php?action=wbgetclaims&entity={wb_item}&property=P18&format=json"
                        w_req = urllib.request.Request(w_url, headers=user_agent)
                        with urllib.request.urlopen(w_req, timeout=2.5) as wr:
                            wd = json.loads(wr.read().decode('utf-8'))
                            claims = wd.get('claims', {}).get('P18', [])
                            if claims:
                                p18_file = claims[0].get('mainsnak', {}).get('datavalue', {}).get('value')
                                if p18_file:
                                    c_url = (
                                        f"https://commons.wikimedia.org/w/api.php?action=query&titles=File:{urllib.parse.quote(p18_file)}"
                                        f"&prop=imageinfo&iiprop=url&iiurlwidth=320&format=json"
                                    )
                                    c_req = urllib.request.Request(c_url, headers=user_agent)
                                    with urllib.request.urlopen(c_req, timeout=2.5) as cr:
                                        cd = json.loads(cr.read().decode('utf-8'))
                                        for c_p in cd.get('query', {}).get('pages', {}).values():
                                            ii = c_p.get('imageinfo', [])
                                            if ii:
                                                thumb = ii[0].get('thumburl') or ii[0].get('url')
                                                if thumb:
                                                    cache.set(cache_key, thumb, 86400 * 7)
                                                    return thumb
                    except Exception as we:
                        logger.debug(f"Wikidata lookup failed for {wb_item}: {we}")

                # Check embedded photos on Wikipedia page
                imgs = p.get('images', [])
                for img_obj in imgs:
                    img_title = img_obj.get('title', '')
                    t_lower = img_title.lower()
                    if any(t_lower.endswith(ext) for ext in ['.jpg', '.jpeg', '.png', '.webp']):
                        if not any(bad in t_lower for bad in ['logo', 'icon', 'flag', 'blank', 'map', 'signature', 'symbol', 'television']):
                            try:
                                c_url = (
                                    f"https://commons.wikimedia.org/w/api.php?action=query&titles={urllib.parse.quote(img_title)}"
                                    f"&prop=imageinfo&iiprop=url&iiurlwidth=320&format=json"
                                )
                                c_req = urllib.request.Request(c_url, headers=user_agent)
                                with urllib.request.urlopen(c_req, timeout=2.5) as cr:
                                    cd = json.loads(cr.read().decode('utf-8'))
                                    for c_p in cd.get('query', {}).get('pages', {}).values():
                                        ii = c_p.get('imageinfo', [])
                                        if ii:
                                            thumb = ii[0].get('thumburl') or ii[0].get('url')
                                            if thumb:
                                                cache.set(cache_key, thumb, 86400 * 7)
                                                return thumb
                            except Exception:
                                pass
    except Exception as e:
        logger.debug(f"Wikipedia lookup failed for {name}: {e}")

    # Tier 2: Wikimedia Commons filetype:bitmap search
    try:
        search_q = clean_name + ' filetype:bitmap'
        url = (
            "https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=search"
            "&gsrsearch=" + urllib.parse.quote(search_q) + "&gsrnamespace=6&prop=imageinfo&iiprop=url&iiurlwidth=320"
        )
        req = urllib.request.Request(url, headers=user_agent)
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            pages = data.get('query', {}).get('pages', {})
            for pid, page in sorted(pages.items(), key=lambda x: x[1].get('index', 99)):
                title = page.get('title', '').lower()
                if any(bad in title for bad in ['.svg', '.pdf', 'logo', 'icon', 'signature', 'flag', 'map', 'blank', 'symbol']):
                    continue
                ii = page.get('imageinfo', [])
                if ii:
                    thumb = ii[0].get('thumburl') or ii[0].get('url') or ''
                    if thumb:
                        cache.set(cache_key, thumb, 86400 * 7)
                        return thumb
    except Exception as e:
        logger.debug(f"Commons lookup failed for {name}: {e}")

    cache.set(cache_key, '', 600)
    return ''


def fetch_commons_image(name, page_title=None):
    """Backward-compatible wrapper pointing to fetch_celebrity_image."""
    return fetch_celebrity_image(name, page_title)


@staff_required(get_perm='movies.view_castmember')
def admin_cast_view(request):
    """Cast directory with search, filtering, country sorting, and addition."""
    search_q = request.GET.get('q', '').strip()
    dept_filter = request.GET.get('dept', '').strip()
    country_filter = request.GET.get('country', '').strip()
    sort_by = request.GET.get('sort', 'name_asc').strip()

    qs = CastMember.objects.annotate(movie_count=Count('movies'))
    if search_q:
        qs = qs.filter(Q(name__icontains=search_q) | Q(character_name__icontains=search_q) | Q(role__icontains=search_q))
    if dept_filter:
        qs = qs.filter(department=dept_filter)
    if country_filter:
        qs = qs.filter(country__iexact=country_filter)

    if sort_by == 'name_desc':
        qs = qs.order_by('-name')
    elif sort_by == 'country':
        qs = qs.order_by('country', 'name')
    elif sort_by == 'movies':
        qs = qs.order_by('-movie_count', 'name')
    else:
        qs = qs.order_by('name')

    paginator = Paginator(qs, 16)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    if request.method == 'POST':
        action = request.POST.get('action', 'add')
        if not request.user.is_superuser:
            required_perm = 'movies.change_castmember' if action == 'edit' else 'movies.add_castmember'
            if not request.user.has_perm(required_perm):
                raise PermissionDenied(f"Permission '{required_perm}' required to modify cast members.")

        if action == 'edit':
            cast_id = request.POST.get('cast_id')
            cast_member = get_object_or_404(CastMember, id=cast_id)
            name = request.POST.get('name', '').strip()
            if name:
                cast_member.name = name
                cast_member.role = request.POST.get('role', cast_member.role).strip()
                cast_member.character_name = request.POST.get('character_name', '').strip()
                cast_member.department = request.POST.get('department', cast_member.department).strip()
                cast_member.country = request.POST.get('country', cast_member.country).strip()
                cast_member.bio = request.POST.get('bio', '').strip()
                if request.FILES.get('avatar'):
                    cast_member.avatar = request.FILES.get('avatar')
                cast_member.save()
                messages.success(request, f"Updated profile for {name}.")
        else:
            name = request.POST.get('name', '').strip()
            role = request.POST.get('role', 'Actor').strip()
            character_name = request.POST.get('character_name', '').strip()
            department = request.POST.get('department', 'Cast').strip()
            country = request.POST.get('country', '').strip()
            bio = request.POST.get('bio', '').strip()
            avatar = request.FILES.get('avatar')
            image_url = request.POST.get('image_url', '').strip()

            if not country and bio:
                country = extract_country(bio)[0]

            if name:
                new_cast = CastMember.objects.create(
                    name=name,
                    role=role,
                    character_name=character_name,
                    department=department,
                    country=country or 'Global',
                    bio=bio,
                    avatar=avatar
                )
                if not new_cast.avatar and image_url:
                    try:
                        download_and_attach_cast_avatar(new_cast, image_url)
                    except (SSRFSecurityError, ImageValidationError) as se:
                        logger.warning(f"Image download blocked by security policy for {name}: {se}")
                        messages.warning(request, "Image URL was rejected by security policy (SSRF/format check).")
                    except Exception as e:
                        logger.warning(f"Failed to fetch avatar from {image_url}: {e}")
                messages.success(request, f"Added {name} ({role}) from {new_cast.country} to Cast directory.")
        return redirect('admin_cast')

    # Get distinct available countries for dropdown
    db_countries = list(CastMember.objects.exclude(country='').values_list('country', flat=True).distinct().order_by('country'))
    standard_countries = ['India', 'United States', 'United Kingdom', 'Pakistan', 'South Korea', 'Canada', 'Australia', 'Ireland', 'Japan', 'France']
    all_countries = sorted(list(set(db_countries + standard_countries)))

    context = {
        **get_admin_nav_context(active_nav='movies_cast'),
        'cast_members': page_obj,
        'page_obj': page_obj,
        'search_q': search_q,
        'dept_filter': dept_filter,
        'country_filter': country_filter,
        'sort_by': sort_by,
        'available_countries': all_countries,
    }
    return render(request, 'movies/admin/cast_list.html', context)


@staff_required(perm='movies.delete_castmember')
def admin_cast_delete_view(request, cast_id):
    """Safely deletes a cast/crew member if not attached to any movie."""
    cast_member = get_object_or_404(CastMember, id=cast_id)
    movie_count = cast_member.movies.count()
    if movie_count > 0:
        messages.error(
            request,
            f"Cannot delete '{cast_member.name}' because they are credited in {movie_count} movie(s). "
            f"Remove this member from movie credits first."
        )
    else:
        name = cast_member.name
        cast_member.delete()
        messages.success(request, f"Cast member '{name}' has been deleted.")
    return redirect('admin_cast')


# ==============================================================================
# 7. POSTER GALLERY EXPLORER
# ==============================================================================

@staff_required(perm='movies.view_movieposter')
def admin_posters_view(request):
    """Visual gallery of primary posters and gallery items."""
    posters = MoviePoster.objects.select_related('movie').order_by('-created_at')
    paginator = Paginator(posters, 24)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        **get_admin_nav_context(active_nav='movies_posters'),
        'posters': page_obj,
        'page_obj': page_obj,
    }
    return render(request, 'movies/admin/posters_gallery.html', context)


@staff_required(perm='movies.delete_movieposter')
def admin_poster_delete_view(request, poster_id):
    """Deletes a gallery poster item."""
    poster = get_object_or_404(MoviePoster, id=poster_id)
    movie_id = poster.movie_id
    poster.delete()
    messages.success(request, "Gallery poster deleted.")
    return redirect('admin_posters')


# ==============================================================================
# 8. CINEMA & THEATRE MANAGEMENT
# ==============================================================================

def validate_show_schedule(movie, screen, start_time, end_time, exclude_schedule_id=None, buffer_minutes=15):
    """
    Validates scheduling business rules and server-side conflict detection.
    Enforces:
    1. Movie must be published and not archived.
    2. Theater and screen must be active.
    3. End time must be after start time.
    4. Overlap conflict detection on the SAME screen with buffer.
    """
    if getattr(movie, 'is_archived', False):
        raise ValidationError(f'Cannot schedule "{movie.name}" because it is currently archived.')
    if not getattr(movie, 'is_published', True):
        raise ValidationError(f'Cannot schedule "{movie.name}" because it is an unpublished draft.')

    if not screen.is_active:
        raise ValidationError(f'Cannot schedule shows on screen "{screen.name}" because it is currently inactive.')
    if not screen.theater.is_active:
        raise ValidationError(f'Cannot schedule shows at "{screen.theater.name}" because the theater is inactive.')

    if end_time <= start_time:
        raise ValidationError('Show end time must be strictly after start time.')

    buffered_start = start_time - timedelta(minutes=buffer_minutes)
    buffered_end = end_time + timedelta(minutes=buffer_minutes)

    conflicts = ShowSchedule.objects.filter(
        screen=screen,
        start_time__lt=buffered_end,
        end_time__gt=buffered_start
    )
    if exclude_schedule_id:
        conflicts = conflicts.exclude(id=exclude_schedule_id)

    conflict = conflicts.select_related('movie').first()
    if conflict:
        raise ValidationError(
            f'Schedule conflict on {screen.name}: "{conflict.movie.name}" is already scheduled '
            f'from {timezone.localtime(conflict.start_time).strftime("%H:%M")} to '
            f'{timezone.localtime(conflict.end_time).strftime("%H:%M")} (with a {buffer_minutes}-min turnover buffer).'
        )


@staff_required(perm='movies.view_theater')
def admin_cinemas_view(request):
    """Theatres list with search, city/status filtering, screen counts, and action controls."""
    search_q = request.GET.get('q', '').strip()
    city_filter = request.GET.get('city', '').strip()
    status_filter = request.GET.get('status', '').strip()

    theaters_qs = (
        Theater.objects
        .values('name', 'city')
        .annotate(
            show_count=Count('id'),
            movie_count=Count('movie', distinct=True)
        )
        .order_by('name')
    )
    if search_q:
        theaters_qs = theaters_qs.filter(name__icontains=search_q)
    if city_filter:
        theaters_qs = theaters_qs.filter(city__iexact=city_filter)

    distinct_cities = Theater.objects.values_list('city', flat=True).distinct().order_by('city')

    cinema_list = []
    for item in theaters_qs:
        th = Theater.objects.filter(name=item['name']).first()
        if not th:
            continue
        if status_filter == 'active' and not th.is_active:
            continue
        if status_filter == 'inactive' and th.is_active:
            continue

        screen_count = th.screens.count()
        seat_count = th.seats.count()

        cinema_list.append({
            'id': th.id,
            'name': item['name'],
            'city': item['city'] or 'Mumbai',
            'area': th.area or get_theater_area(item['name']),
            'address': th.address or '',
            'contact_phone': th.contact_phone or '',
            'show_count': item['show_count'],
            'movie_count': item['movie_count'],
            'screen_count': screen_count,
            'seat_count': seat_count,
            'is_active': th.is_active,
        })

    paginator = Paginator(cinema_list, 15)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        **get_admin_nav_context(active_nav='cinemas_theaters'),
        'cinemas': page_obj,
        'page_obj': page_obj,
        'search_q': search_q,
        'city_filter': city_filter,
        'status_filter': status_filter,
        'cities': [c for c in distinct_cities if c],
    }
    return render(request, 'movies/admin/cinemas_list.html', context)


@staff_required(get_perm=['movies.view_theater', 'movies.add_theater'], post_perm='movies.add_theater')
def admin_theater_create_view(request):
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        city = request.POST.get('city', 'Mumbai').strip()
        area = request.POST.get('area', '').strip()
        state = request.POST.get('state', 'Maharashtra').strip()
        address = request.POST.get('address', '').strip()
        contact_phone = request.POST.get('contact_phone', '').strip()
        is_active = request.POST.get('is_active') == 'on'
        image = request.FILES.get('image')

        if not name:
            messages.error(request, "Theater name is required.")
            return render(request, 'movies/admin/theater_form.html', {
                **get_admin_nav_context(active_nav='cinemas_theaters'),
                'title': 'Add New Theater Venue'
            })

        default_movie = Movie.objects.filter(is_published=True).first() or Movie.objects.first()
        if not default_movie:
            messages.error(request, "Please create at least one movie before adding a theater.")
            return redirect('admin_cinemas')

        with transaction.atomic():
            th = Theater.objects.create(
                name=name,
                city=city,
                area=area,
                state=state,
                address=address,
                contact_phone=contact_phone,
                is_active=is_active,
                movie=default_movie,
                time=timezone.now() + timedelta(days=1),
                image=image
            )
            # Initialize default Screen 1 and seats
            Screen.objects.create(
                theater=th,
                name="Audi 1",
                seating_capacity=80,
                screen_type="Standard 2D/3D",
                is_active=is_active
            )
            ensure_show_seats_exist(th)

        messages.success(request, f'Theater venue "{name}" and Audi 1 created successfully.')
        return redirect('admin_cinemas')

    context = {
        **get_admin_nav_context(active_nav='cinemas_theaters'),
        'title': 'Add New Theater Venue'
    }
    return render(request, 'movies/admin/theater_form.html', context)


@staff_required(get_perm=['movies.view_theater', 'movies.change_theater'], post_perm='movies.change_theater')
def admin_theater_edit_view(request, theater_id):
    theater = get_object_or_404(Theater, id=theater_id)
    if request.method == 'POST':
        theater.name = request.POST.get('name', theater.name).strip()
        theater.city = request.POST.get('city', theater.city).strip()
        theater.area = request.POST.get('area', theater.area).strip()
        theater.state = request.POST.get('state', theater.state).strip()
        theater.address = request.POST.get('address', theater.address).strip()
        theater.contact_phone = request.POST.get('contact_phone', theater.contact_phone).strip()
        theater.is_active = request.POST.get('is_active') == 'on'

        if request.FILES.get('image'):
            theater.image = request.FILES.get('image')

        theater.save()
        theater.screens.update(is_active=theater.is_active)

        messages.success(request, f'Theater "{theater.name}" updated successfully.')
        return redirect('admin_cinemas')

    screens = theater.screens.all().order_by('name')
    seat_count = theater.seats.count()

    context = {
        **get_admin_nav_context(active_nav='cinemas_theaters'),
        'title': f'Edit Theater — {theater.name}',
        'theater': theater,
        'screens': screens,
        'seat_count': seat_count,
    }
    return render(request, 'movies/admin/theater_form.html', context)


@staff_required(perm='movies.change_theater')
def api_save_theater_screen(request, theater_id):
    """
    AJAX & Form endpoint to add or edit an auditorium screen inside a specific theatre venue.
    Synchronizes seating capacity and initializes seat records.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    theater = get_object_or_404(Theater, id=theater_id)
    screen_id = request.POST.get('screen_id')
    name = request.POST.get('name', '').strip()
    screen_type = request.POST.get('screen_type', 'Standard 2D/3D').strip() or 'Standard 2D/3D'
    try:
        seating_capacity = max(10, min(1000, int(request.POST.get('seating_capacity', 80))))
    except (ValueError, TypeError):
        seating_capacity = 80
    is_active = request.POST.get('is_active') in ['true', 'on', '1', True]

    if not name:
        return JsonResponse({'success': False, 'error': 'Screen / Auditorium name is required.'}, status=400)

    # If screen_id is provided, update existing screen
    if screen_id and str(screen_id).isdigit():
        screen = get_object_or_404(Screen, id=int(screen_id), theater=theater)
        if Screen.objects.filter(theater=theater, name__iexact=name).exclude(id=screen.id).exists():
            return JsonResponse({'success': False, 'error': f'A screen named "{name}" already exists in {theater.name}.'}, status=400)
        screen.name = name
        screen.screen_type = screen_type
        screen.seating_capacity = seating_capacity
        screen.is_active = is_active
        screen.save()
        created = False
    else:
        if Screen.objects.filter(theater=theater, name__iexact=name).exists():
            return JsonResponse({'success': False, 'error': f'A screen named "{name}" already exists in {theater.name}.'}, status=400)
        screen = Screen.objects.create(
            theater=theater,
            name=name,
            screen_type=screen_type,
            seating_capacity=seating_capacity,
            is_active=is_active
        )
        created = True

    ensure_show_seats_exist(theater)

    return JsonResponse({
        'success': True,
        'created': created,
        'message': f'Screen "{screen.name}" {"added" if created else "updated"} successfully.',
        'screen': {
            'id': screen.id,
            'name': screen.name,
            'screen_type': screen.screen_type,
            'seating_capacity': screen.seating_capacity,
            'is_active': screen.is_active,
            'seats_count': theater.seats.count(),
            'label': f"{screen.name} ({screen.screen_type} • {screen.seating_capacity} seats)"
        }
    })


@staff_required(perm='movies.change_theater')
def api_delete_theater_screen(request, theater_id, screen_id):
    """
    Safely deletes an auditorium screen from a theatre venue if no active shows exist.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    theater = get_object_or_404(Theater, id=theater_id)
    screen = get_object_or_404(Screen, id=screen_id, theater=theater)

    booked_shows = ShowSchedule.objects.filter(screen=screen).filter(start_time__gte=timezone.now()).count()
    if booked_shows > 0:
        return JsonResponse({
            'success': False,
            'error': f'Cannot delete "{screen.name}" because it has {booked_shows} upcoming scheduled show(s).'
        }, status=400)

    screen_name = screen.name
    screen.delete()
    return JsonResponse({
        'success': True,
        'message': f'Screen "{screen_name}" deleted successfully.'
    })


@staff_required(perm='movies.view_theater')
def api_theater_screens(request):
    """
    Returns active auditorium screens for a selected cinema theatre venue.
    Used by the Add/Edit Movie Wizard to dynamically populate screen options and specs.
    """
    theater_name = request.GET.get('theater_name', '').strip()
    theater_id = request.GET.get('theater_id', '').strip()

    screens_list = []
    
    if theater_id and theater_id.isdigit():
        screen_qs = Screen.objects.filter(theater_id=int(theater_id), is_active=True).select_related('theater').order_by('name')
    elif theater_name:
        screen_qs = Screen.objects.filter(theater__name__iexact=theater_name, is_active=True).select_related('theater').order_by('name')
        if not screen_qs.exists():
            screen_qs = Screen.objects.filter(theater__name__icontains=theater_name, is_active=True).select_related('theater').order_by('name')
    else:
        screen_qs = Screen.objects.none()

    for s in screen_qs:
        if not any(item['name'] == s.name for item in screens_list):
            screens_list.append({
                'id': s.id,
                'name': s.name,
                'screen_type': s.screen_type or 'Standard 2D/3D',
                'seating_capacity': s.seating_capacity or 80,
                'label': f"{s.name} ({s.screen_type or 'Standard 2D/3D'} • {s.seating_capacity or 80} seats)"
            })

    # If no screens found in DB (e.g., newly searched web theatre), provide standard defaults
    if not screens_list:
        default_screens = [
            ('Screen 1 (Standard 2D)', 'Standard 2D', 100),
            ('Screen 2 (Dolby Atmos)', 'Dolby Atmos 2D', 120),
            ('Audi 3 (IMAX Laser)', 'IMAX with Laser', 250),
            ('Audi 4 (VIP Gold Class)', 'Gold Class VIP', 60),
            ('Screen 5 (4DX Motion)', '4DX 3D', 80),
        ]
        for name, spec, cap in default_screens:
            screens_list.append({
                'id': None,
                'name': name,
                'screen_type': spec,
                'seating_capacity': cap,
                'seat_count': cap,
                'label': f"{name} ({spec} • {cap} seats)"
            })

    return JsonResponse({
        'success': True,
        'theater_name': theater_name,
        'screens': screens_list
    })


@staff_required(perm='movies.change_theater')
def admin_theater_toggle_status_view(request, theater_id):
    if request.method != 'POST':
        return redirect('admin_cinemas')
    theater = get_object_or_404(Theater, id=theater_id)
    theater.is_active = not theater.is_active
    theater.save(update_fields=['is_active'])
    theater.screens.update(is_active=theater.is_active)
    messages.success(request, f'Theater "{theater.name}" is now {"Active" if theater.is_active else "Inactive"}.')
    return redirect('admin_cinemas')


@staff_required(perm='movies.delete_theater')
def admin_theater_delete_view(request, theater_id):
    theater = get_object_or_404(Theater, id=theater_id)
    bookings_count = Booking.objects.filter(theater=theater).count()
    booked_seats_count = ShowSeat.objects.filter(theater=theater, status=ShowSeat.STATUS_BOOKED).count()

    if bookings_count > 0 or booked_seats_count > 0:
        messages.error(
            request,
            f'Cannot delete theater "{theater.name}" because it has {bookings_count or booked_seats_count} '
            f'associated customer bookings. Please deactivate the theater instead to preserve historical records.'
        )
        return redirect('admin_cinemas')

    shows_count = ShowSchedule.objects.filter(screen__theater=theater).count()

    if request.method == 'POST':
        with transaction.atomic():
            theater_name = theater.name
            theater.screens.all().delete()
            theater.delete()
        messages.success(request, f'Theater venue "{theater_name}" deleted safely.')
        return redirect('admin_cinemas')

    context = {
        **get_admin_nav_context(active_nav='cinemas_theaters'),
        'theater': theater,
        'shows_count': shows_count,
        'bookings_count': bookings_count
    }
    return render(request, 'movies/admin/theater_delete_confirm.html', context)


@staff_required(perm='movies.view_theater')
def admin_theatre_locations_view(request):
    """Hierarchical Location Explorer: India -> Maharashtra -> Mumbai -> Localities."""
    theaters_qs = Theater.objects.values('name', 'city').distinct()
    localities = {}
    for item in theaters_qs:
        c_name = item['name']
        area = get_theater_area(c_name)
        if area not in localities:
            localities[area] = []
        localities[area].append(c_name)

    context = {
        **get_admin_nav_context(active_nav='cinemas_locations'),
        'localities': localities,
    }
    return render(request, 'movies/admin/theatre_locations.html', context)


@staff_required(perm='movies.view_screen')
def admin_screens_view(request):
    """Screen configurations, formats, and seating capacities."""
    search_q = request.GET.get('q', '').strip()
    theater_id = request.GET.get('theater_id', '').strip()

    screens_qs = Screen.objects.select_related('theater').order_by('theater__name', 'name')
    if search_q:
        screens_qs = screens_qs.filter(Q(name__icontains=search_q) | Q(theater__name__icontains=search_q))
    if theater_id and theater_id.isdigit():
        screens_qs = screens_qs.filter(theater_id=int(theater_id))

    screen_data = []
    for s in screens_qs:
        upcoming_shows = ShowSchedule.objects.filter(screen=s, start_time__gte=timezone.now()).count()
        screen_data.append({
            'screen': s,
            'upcoming_shows': upcoming_shows,
            'seats_count': s.theater.seats.count() or s.seating_capacity,
        })

    paginator = Paginator(screen_data, 15)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    theaters = Theater.objects.values('id', 'name').distinct().order_by('name')

    context = {
        **get_admin_nav_context(active_nav='cinemas_screens'),
        'screens': page_obj,
        'page_obj': page_obj,
        'search_q': search_q,
        'theater_id': theater_id,
        'theaters': theaters,
    }
    return render(request, 'movies/admin/screens_list.html', context)


def get_canonical_active_theaters():
    """Returns deduplicated active theaters preferred by existing screen attachments."""
    theaters_qs = Theater.objects.filter(is_active=True).annotate(screen_count=Count('screens')).order_by('-screen_count', 'id')
    canonical_theaters = {}
    for t in theaters_qs:
        key = (t.name.strip().lower(), t.city.strip().lower())
        if key not in canonical_theaters:
            canonical_theaters[key] = t
    return sorted(canonical_theaters.values(), key=lambda x: (x.city, x.name))


def get_theaters_by_city_grouped():
    """Returns canonical active theaters grouped by city for clean optgroups."""
    canonical = get_canonical_active_theaters()
    by_city = {}
    for t in canonical:
        city = t.city.strip() if t.city else 'Other'
        if city not in by_city:
            by_city[city] = []
        by_city[city].append(t)
    return by_city


@staff_required(get_perm=['movies.view_screen', 'movies.add_screen'], post_perm='movies.add_screen')
def admin_screen_create_view(request):
    theaters = get_canonical_active_theaters()
    theaters_by_city = get_theaters_by_city_grouped()

    if request.method == 'POST':
        theater_id = request.POST.get('theater_id')
        name = request.POST.get('name', '').strip()
        seating_capacity = int(request.POST.get('seating_capacity', 100))
        screen_type = request.POST.get('screen_type', 'Standard 2D/3D').strip()
        is_active = request.POST.get('is_active') == 'on'

        theater = get_object_or_404(Theater, id=theater_id)

        if Screen.objects.filter(theater=theater, name__iexact=name).exists():
            messages.error(request, f'A screen named "{name}" already exists in {theater.name}.')
            return render(request, 'movies/admin/screen_form.html', {
                **get_admin_nav_context(active_nav='cinemas_screens'),
                'theaters': theaters,
                'theaters_by_city': theaters_by_city,
                'title': 'Add Auditorium Screen'
            })

        Screen.objects.create(
            theater=theater,
            name=name,
            seating_capacity=seating_capacity,
            screen_type=screen_type,
            is_active=is_active
        )
        messages.success(request, f'Screen "{name}" added to {theater.name} successfully.')
        return redirect('admin_screens')

    context = {
        **get_admin_nav_context(active_nav='cinemas_screens'),
        'theaters': theaters,
        'theaters_by_city': theaters_by_city,
        'title': 'Add Auditorium Screen'
    }
    return render(request, 'movies/admin/screen_form.html', context)


@staff_required(get_perm=['movies.view_screen', 'movies.change_screen'], post_perm='movies.change_screen')
def admin_screen_edit_view(request, screen_id):
    screen = get_object_or_404(Screen, id=screen_id)
    theaters = get_canonical_active_theaters()
    theaters_by_city = get_theaters_by_city_grouped()

    if request.method == 'POST':
        name = request.POST.get('name', screen.name).strip()
        seating_capacity = int(request.POST.get('seating_capacity', screen.seating_capacity))
        screen_type = request.POST.get('screen_type', screen.screen_type).strip()
        is_active = request.POST.get('is_active') == 'on'

        if Screen.objects.filter(theater=screen.theater, name__iexact=name).exclude(id=screen.id).exists():
            messages.error(request, f'Another screen named "{name}" already exists in {screen.theater.name}.')
        else:
            screen.name = name
            screen.seating_capacity = seating_capacity
            screen.screen_type = screen_type
            screen.is_active = is_active
            screen.save()
            messages.success(request, f'Screen "{screen.name}" updated successfully.')
            return redirect('admin_screens')

    context = {
        **get_admin_nav_context(active_nav='cinemas_screens'),
        'screen': screen,
        'theaters': theaters,
        'theaters_by_city': theaters_by_city,
        'title': f'Edit Screen — {screen.name}'
    }
    return render(request, 'movies/admin/screen_form.html', context)


@staff_required(perm='movies.change_screen')
def admin_screen_toggle_status_view(request, screen_id):
    if request.method != 'POST':
        return redirect('admin_screens')
    screen = get_object_or_404(Screen, id=screen_id)
    screen.is_active = not screen.is_active
    screen.save(update_fields=['is_active'])
    messages.success(request, f'Screen "{screen.name}" is now {"Active" if screen.is_active else "Inactive"}.')
    return redirect('admin_screens')


@staff_required(perm='movies.delete_screen')
def admin_screen_delete_view(request, screen_id):
    screen = get_object_or_404(Screen, id=screen_id)
    shows_count = ShowSchedule.objects.filter(screen=screen).count()
    if shows_count > 0:
        messages.error(request, f'Cannot delete screen "{screen.name}" because it has {shows_count} scheduled shows.')
        return redirect('admin_screens')

    if request.method == 'POST':
        screen_name = screen.name
        screen.delete()
        messages.success(request, f'Screen "{screen_name}" deleted safely.')
    return redirect('admin_screens')


@staff_required(get_perm=['movies.view_theater', 'movies.change_theater'], post_perm='movies.change_theater')
def admin_seat_studio_view(request, theater_id):
    """Interactive visual seat studio: create/remove rows, category pricing, blocking, and live preview."""
    theater = get_object_or_404(Theater, id=theater_id)
    reclaim_expired_holds(theater=theater)
    ensure_show_seats_exist(theater)

    seats = list(theater.seats.all().order_by('row_label', 'seat_number'))
    show_seats_map = {ss.seat_id: ss for ss in theater.show_seats.all()}
    active_res_ids = set(SeatReservation.objects.filter(
        theater=theater,
        status=SeatReservation.STATUS_ACTIVE,
        expires_at__gt=timezone.now()
    ).values_list('id', flat=True))

    rows_dict = {}
    total_capacity = len(seats)
    booked_count = 0
    reserved_count = 0
    blocked_count = 0
    available_count = 0

    for s in seats:
        ss = show_seats_map.get(s.id)
        row = s.row_label or (s.seat_number[:1] if s.seat_number else 'A')
        if row not in rows_dict:
            rows_dict[row] = []

        st = ss.status if ss else ('BOOKED' if s.is_booked else 'AVAILABLE')
        is_booked = s.is_booked or (st == ShowSeat.STATUS_BOOKED)
        is_reserved = (st == ShowSeat.STATUS_RESERVED) and ss and (ss.current_reservation_id in active_res_ids)
        is_blocked = (st == ShowSeat.STATUS_BLOCKED)

        if is_booked:
            booked_count += 1
        elif is_reserved:
            reserved_count += 1
        elif is_blocked:
            blocked_count += 1
        else:
            available_count += 1

        rows_dict[row].append({
            'id': s.id,
            'show_seat_id': ss.id if ss else None,
            'seat_number': s.seat_number,
            'row_label': row,
            'seat_category': s.seat_category,
            'price': float(ss.price) if ss else 250.0,
            'status': 'BOOKED' if is_booked else ('RESERVED' if is_reserved else ('BLOCKED' if is_blocked else 'AVAILABLE')),
            'is_booked': is_booked,
            'is_reserved': is_reserved,
            'is_blocked': is_blocked,
            'blocked_reason': ss.blocked_reason if ss else '',
            'can_modify': not (is_booked or is_reserved),
        })

    occupancy_pct = round(((booked_count + reserved_count) / total_capacity * 100), 1) if total_capacity > 0 else 0
    sorted_rows = sorted(rows_dict.items(), key=lambda x: x[0])

    context = {
        **get_admin_nav_context(active_nav='cinemas_screens'),
        'theater': theater,
        'rows': sorted_rows,
        'total_capacity': total_capacity,
        'booked_count': booked_count,
        'reserved_count': reserved_count,
        'blocked_count': blocked_count,
        'available_count': available_count,
        'occupancy_pct': occupancy_pct,
        'categories': Seat.SEAT_CATEGORY_CHOICES,
    }
    return render(request, 'movies/admin/seat_studio.html', context)


@staff_required(perm='movies.change_theater')
def admin_seat_studio_save_api(request, theater_id):
    """API handler for seat layout mutations with non-negotiable booking integrity protection."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    theater = get_object_or_404(Theater, id=theater_id)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        payload = request.POST

    action = payload.get('action')

    with transaction.atomic():
        if action == 'update_seat':
            seat_id = payload.get('seat_id')
            seat = get_object_or_404(Seat, id=seat_id, theater=theater)
            ss = ShowSeat.objects.filter(seat=seat, theater=theater).first()
            if seat.is_booked or (ss and ss.status in [ShowSeat.STATUS_BOOKED, ShowSeat.STATUS_RESERVED]) or Booking.objects.filter(seat=seat, theater=theater).exists():
                return JsonResponse({
                    'success': False,
                    'error': f'Cannot modify seat {seat.seat_number}: protected by confirmed customer bookings or active holds.'
                }, status=400)

            new_cat = payload.get('seat_category')
            if new_cat:
                seat.seat_category = new_cat
                seat.save(update_fields=['seat_category'])
            new_price = payload.get('price')
            if new_price and ss:
                ss.price = Decimal(str(new_price))
                ss.save(update_fields=['price'])

            return JsonResponse({'success': True, 'message': f'Seat {seat.seat_number} updated.'})

        elif action == 'bulk_update_row':
            row_label = payload.get('row_label')
            new_cat = payload.get('seat_category')
            new_price = payload.get('price')

            row_seats = Seat.objects.filter(theater=theater, row_label=row_label)
            updated_count = 0
            for s in row_seats:
                ss = ShowSeat.objects.filter(seat=s, theater=theater).first()
                if s.is_booked or (ss and ss.status in [ShowSeat.STATUS_BOOKED, ShowSeat.STATUS_RESERVED]) or Booking.objects.filter(seat=s, theater=theater).exists():
                    continue
                if new_cat:
                    s.seat_category = new_cat
                    s.save(update_fields=['seat_category'])
                if new_price and ss:
                    ss.price = Decimal(str(new_price))
                    ss.save(update_fields=['price'])
                updated_count += 1

            return JsonResponse({'success': True, 'message': f'Updated {updated_count} seats in Row {row_label}.'})

        elif action == 'add_row':
            row_label = payload.get('row_label', '').strip().upper()
            seat_count = int(payload.get('seat_count', 10))
            category = payload.get('seat_category', Seat.SEAT_REGULAR)
            price = Decimal(str(payload.get('price', 250.0)))

            if not row_label:
                return JsonResponse({'success': False, 'error': 'Row label is required.'}, status=400)
            if Seat.objects.filter(theater=theater, row_label=row_label).exists():
                return JsonResponse({'success': False, 'error': f'Row {row_label} already exists.'}, status=400)

            for i in range(1, seat_count + 1):
                s = Seat.objects.create(
                    theater=theater,
                    seat_number=f"{row_label}{i}",
                    row_label=row_label,
                    seat_category=category,
                    is_booked=False
                )
                ShowSeat.objects.create(
                    theater=theater,
                    seat=s,
                    price=price,
                    status=ShowSeat.STATUS_AVAILABLE
                )

            Screen.objects.filter(theater=theater).update(seating_capacity=theater.seats.count())
            return JsonResponse({'success': True, 'message': f'Row {row_label} created successfully.'})

        elif action == 'remove_row':
            row_label = payload.get('row_label', '').strip().upper()
            row_seats = Seat.objects.filter(theater=theater, row_label=row_label)
            for s in row_seats:
                ss = ShowSeat.objects.filter(seat=s, theater=theater).first()
                if s.is_booked or (ss and ss.status in [ShowSeat.STATUS_BOOKED, ShowSeat.STATUS_RESERVED]) or Booking.objects.filter(seat=s, theater=theater).exists():
                    return JsonResponse({
                        'success': False,
                        'error': f'Cannot delete Row {row_label}: seat {s.seat_number} has active bookings or reservations.'
                    }, status=400)

            ShowSeat.objects.filter(theater=theater, seat__in=row_seats).delete()
            row_seats.delete()
            Screen.objects.filter(theater=theater).update(seating_capacity=theater.seats.count())
            return JsonResponse({'success': True, 'message': f'Row {row_label} removed safely.'})

        elif action == 'add_seat':
            row_label = payload.get('row_label', '').strip().upper()
            existing_in_row = Seat.objects.filter(theater=theater, row_label=row_label).count()
            next_num = existing_in_row + 1
            category = payload.get('seat_category', Seat.SEAT_REGULAR)
            price = Decimal(str(payload.get('price', 250.0)))

            s = Seat.objects.create(
                theater=theater,
                seat_number=f"{row_label}{next_num}",
                row_label=row_label,
                seat_category=category,
                is_booked=False
            )
            ShowSeat.objects.create(
                theater=theater,
                seat=s,
                price=price,
                status=ShowSeat.STATUS_AVAILABLE
            )
            Screen.objects.filter(theater=theater).update(seating_capacity=theater.seats.count())
            return JsonResponse({'success': True, 'message': f'Seat {s.seat_number} added.'})

        elif action == 'remove_seat':
            seat_id = payload.get('seat_id')
            seat = get_object_or_404(Seat, id=seat_id, theater=theater)
            ss = ShowSeat.objects.filter(seat=seat, theater=theater).first()
            if seat.is_booked or (ss and ss.status in [ShowSeat.STATUS_BOOKED, ShowSeat.STATUS_RESERVED]) or Booking.objects.filter(seat=seat, theater=theater).exists():
                return JsonResponse({
                    'success': False,
                    'error': f'Cannot delete seat {seat.seat_number}: protected by active bookings or reservations.'
                }, status=400)

            if ss:
                ss.delete()
            seat.delete()
            Screen.objects.filter(theater=theater).update(seating_capacity=theater.seats.count())
            return JsonResponse({'success': True, 'message': f'Seat {seat.seat_number} deleted.'})

    return JsonResponse({'success': False, 'error': 'Unknown action'}, status=400)


@staff_required(perm='movies.change_theater')
def admin_seat_studio_toggle_block_api(request, theater_id):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    theater = get_object_or_404(Theater, id=theater_id)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        payload = request.POST

    seat_id = payload.get('seat_id')
    action = payload.get('action')
    reason = payload.get('reason', '').strip()

    seat = get_object_or_404(Seat, id=seat_id, theater=theater)
    ss = ShowSeat.objects.filter(seat=seat, theater=theater).first()
    if not ss:
        ensure_show_seats_exist(theater)
        ss = ShowSeat.objects.filter(seat=seat, theater=theater).first()

    if seat.is_booked or ss.status in [ShowSeat.STATUS_BOOKED, ShowSeat.STATUS_RESERVED] or Booking.objects.filter(seat=seat, theater=theater).exists():
        return JsonResponse({
            'success': False,
            'error': f'Cannot block seat {seat.seat_number}: it has confirmed bookings or active reservations.'
        }, status=400)

    if action == 'block':
        ss.status = ShowSeat.STATUS_BLOCKED
        ss.blocked_reason = reason or 'Admin Blocked (Maintenance / VIP Hold)'
        ss.blocked_by = request.user
        ss.blocked_at = timezone.now()
        ss.save()
        return JsonResponse({'success': True, 'status': 'BLOCKED', 'reason': ss.blocked_reason})
    else:
        ss.status = ShowSeat.STATUS_AVAILABLE
        ss.blocked_reason = ''
        ss.blocked_by = None
        ss.blocked_at = None
        ss.save()
        return JsonResponse({'success': True, 'status': 'AVAILABLE'})


@staff_required(perm='movies.view_showschedule')
def admin_shows_view(request):
    """Show Schedule timetable with occupancy metrics and filtering."""
    status_tab = request.GET.get('tab', 'upcoming')
    movie_id = request.GET.get('movie_id')
    theater_id = request.GET.get('theater_id')

    now = timezone.now()
    schedules_qs = ShowSchedule.objects.select_related('movie', 'screen__theater').order_by('-start_time')

    if status_tab == 'upcoming':
        schedules_qs = schedules_qs.filter(start_time__gte=now)
    elif status_tab == 'past':
        schedules_qs = schedules_qs.filter(start_time__lt=now)

    if movie_id and movie_id.isdigit():
        schedules_qs = schedules_qs.filter(movie_id=int(movie_id))
    if theater_id and theater_id.isdigit():
        schedules_qs = schedules_qs.filter(screen__theater_id=int(theater_id))

    show_list = []
    for sch in schedules_qs:
        th = sch.screen.theater
        reclaim_expired_holds(th)
        total_seats = sch.screen.seating_capacity or th.seats.count() or 80
        booked_count = ShowSeat.objects.filter(theater=th, status=ShowSeat.STATUS_BOOKED).count()
        occupancy_pct = round((booked_count / total_seats * 100), 1) if total_seats > 0 else 0

        is_live = sch.start_time <= now <= (sch.end_time or sch.start_time)
        is_completed = (sch.end_time or sch.start_time) < now

        show_list.append({
            'schedule': sch,
            'movie': sch.movie,
            'theater': th,
            'screen': sch.screen,
            'total_seats': total_seats,
            'booked_count': booked_count,
            'occupancy_pct': occupancy_pct,
            'is_live': is_live,
            'is_completed': is_completed,
        })

    paginator = Paginator(show_list, 15)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    context = {
        **get_admin_nav_context(active_nav='cinemas_shows'),
        'shows': page_obj,
        'page_obj': page_obj,
        'status_tab': status_tab,
        'movies': Movie.objects.all().order_by('name'),
        'theaters': Theater.objects.values('id', 'name').distinct().order_by('name'),
    }
    return render(request, 'movies/admin/shows_list.html', context)


@staff_required(get_perm=['movies.view_showschedule', 'movies.add_showschedule'], post_perm='movies.add_showschedule')
def admin_show_create_view(request):
    if request.method == 'POST':
        movie_id = request.POST.get('movie_id')
        screen_id = request.POST.get('screen_id')
        start_time_str = request.POST.get('start_time')
        price_val = request.POST.get('price', 250.0)

        try:
            movie = Movie.objects.get(id=movie_id)
            screen = Screen.objects.select_related('theater').get(id=screen_id)
            start_time = timezone.make_aware(datetime.strptime(start_time_str, '%Y-%m-%dT%H:%M'))
            duration = movie.duration_minutes or 120
            end_time = start_time + timedelta(minutes=duration)
            price = Decimal(str(price_val))

            with transaction.atomic():
                Screen.objects.select_for_update().get(id=screen.id)
                validate_show_schedule(movie, screen, start_time, end_time)

                schedule = ShowSchedule.objects.create(
                    movie=movie,
                    screen=screen,
                    start_time=start_time,
                    end_time=end_time,
                    price=price,
                    is_active=True
                )

                th, _ = Theater.objects.get_or_create(
                    name=screen.theater.name,
                    movie=movie,
                    time=start_time,
                    defaults={
                        'city': screen.theater.city,
                        'area': screen.theater.area,
                        'state': screen.theater.state,
                        'is_active': True
                    }
                )
                ensure_show_seats_exist(th)

            messages.success(request, f'Show for "{movie.name}" on {screen.name} scheduled successfully.')
            return redirect('admin_shows')

        except ValidationError as ve:
            messages.error(request, ve.message)
        except Exception as e:
            messages.error(request, f'Scheduling failed: {str(e)}')

    movies = Movie.objects.filter(is_published=True).exclude(status=Movie.STATUS_ARCHIVED).order_by('name')
    screens = Screen.objects.filter(is_active=True, theater__is_active=True).select_related('theater').order_by('theater__name', 'name')

    context = {
        **get_admin_nav_context(active_nav='cinemas_shows'),
        'movies': movies,
        'screens': screens,
        'title': 'Schedule New Show'
    }
    return render(request, 'movies/admin/show_form.html', context)


@staff_required(get_perm=['movies.view_showschedule', 'movies.change_showschedule'], post_perm='movies.change_showschedule')
def admin_show_edit_view(request, show_id):
    schedule = get_object_or_404(ShowSchedule.objects.select_related('movie', 'screen__theater'), id=show_id)
    if request.method == 'POST':
        screen_id = request.POST.get('screen_id')
        start_time_str = request.POST.get('start_time')
        price_val = request.POST.get('price', schedule.price)

        try:
            screen = Screen.objects.select_related('theater').get(id=screen_id)
            start_time = timezone.make_aware(datetime.strptime(start_time_str, '%Y-%m-%dT%H:%M'))
            duration = schedule.movie.duration_minutes or 120
            end_time = start_time + timedelta(minutes=duration)
            price = Decimal(str(price_val))

            with transaction.atomic():
                Screen.objects.select_for_update().get(id=screen.id)
                validate_show_schedule(schedule.movie, screen, start_time, end_time, exclude_schedule_id=schedule.id)

                schedule.screen = screen
                schedule.start_time = start_time
                schedule.end_time = end_time
                schedule.price = price
                schedule.save()

            messages.success(request, 'Show schedule updated successfully.')
            return redirect('admin_shows')
        except ValidationError as ve:
            messages.error(request, ve.message)
        except Exception as e:
            messages.error(request, f'Update failed: {str(e)}')

    screens = Screen.objects.filter(is_active=True, theater__is_active=True).select_related('theater').order_by('theater__name', 'name')

    context = {
        **get_admin_nav_context(active_nav='cinemas_shows'),
        'schedule': schedule,
        'screens': screens,
        'title': f'Edit Show Schedule — {schedule.movie.name}'
    }
    return render(request, 'movies/admin/show_form.html', context)


@staff_required(perm='movies.delete_showschedule')
def admin_show_delete_view(request, show_id):
    schedule = get_object_or_404(ShowSchedule, id=show_id)
    th = schedule.screen.theater
    bookings_count = Booking.objects.filter(movie=schedule.movie, theater=th).count()
    if bookings_count > 0:
        messages.error(request, f'Cannot cancel show for "{schedule.movie.name}" because it has {bookings_count} customer bookings.')
        return redirect('admin_shows')

    if request.method == 'POST':
        schedule.delete()
        messages.success(request, 'Show schedule removed safely.')
    return redirect('admin_shows')


@staff_required(perm='movies.view_showschedule')
def admin_show_occupancy_view(request, show_id):
    """Detailed auditorium occupancy and live seat status breakdown."""
    schedule = get_object_or_404(ShowSchedule.objects.select_related('movie', 'screen__theater'), id=show_id)
    theater = schedule.screen.theater
    reclaim_expired_holds(theater=theater)
    ensure_show_seats_exist(theater)

    seats = list(theater.seats.all().order_by('row_label', 'seat_number'))
    show_seats_map = {ss.seat_id: ss for ss in theater.show_seats.all()}
    active_res_ids = set(SeatReservation.objects.filter(
        theater=theater,
        status=SeatReservation.STATUS_ACTIVE,
        expires_at__gt=timezone.now()
    ).values_list('id', flat=True))

    total_capacity = len(seats)
    booked_count = 0
    reserved_count = 0
    blocked_count = 0
    available_count = 0
    total_revenue = Decimal('0.00')

    rows_dict = {}
    for s in seats:
        ss = show_seats_map.get(s.id)
        row = s.row_label or (s.seat_number[:1] if s.seat_number else 'A')
        if row not in rows_dict:
            rows_dict[row] = []

        st = ss.status if ss else ('BOOKED' if s.is_booked else 'AVAILABLE')
        is_booked = s.is_booked or (st == ShowSeat.STATUS_BOOKED)
        is_reserved = (st == ShowSeat.STATUS_RESERVED) and ss and (ss.current_reservation_id in active_res_ids)
        is_blocked = (st == ShowSeat.STATUS_BLOCKED)

        if is_booked:
            booked_count += 1
            if ss:
                total_revenue += ss.price
        elif is_reserved:
            reserved_count += 1
        elif is_blocked:
            blocked_count += 1
        else:
            available_count += 1

        rows_dict[row].append({
            'seat_number': s.seat_number,
            'category': s.seat_category,
            'price': float(ss.price) if ss else float(schedule.price),
            'status': 'BOOKED' if is_booked else ('RESERVED' if is_reserved else ('BLOCKED' if is_blocked else 'AVAILABLE')),
        })

    occupancy_pct = round(((booked_count + reserved_count) / total_capacity * 100), 1) if total_capacity > 0 else 0
    sorted_rows = sorted(rows_dict.items(), key=lambda x: x[0])

    context = {
        **get_admin_nav_context(active_nav='cinemas_shows'),
        'schedule': schedule,
        'theater': theater,
        'rows': sorted_rows,
        'total_capacity': total_capacity,
        'booked_count': booked_count,
        'reserved_count': reserved_count,
        'blocked_count': blocked_count,
        'available_count': available_count,
        'occupancy_pct': occupancy_pct,
        'total_revenue': total_revenue,
    }
    return render(request, 'movies/admin/show_occupancy.html', context)


# ==============================================================================
# 9. REVIEWS & COMMUNITY MODERATION
# ==============================================================================

@staff_required(perm='movies.view_review')
def admin_reviews_view(request):
    """
    Moderation portal for viewer reviews.
    Allows viewing real-time reviews, searching, filtering by movie/rating/verified status/visibility,
    and managing reviews and users.
    """
    qs = Review.objects.select_related('movie', 'user').prefetch_related('user__bookings').order_by('-created_at')

    # Search keyword
    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(user__username__icontains=q) |
            Q(user__email__icontains=q) |
            Q(movie__name__icontains=q) |
            Q(title__icontains=q) |
            Q(content__icontains=q)
        )

    movie_id = request.GET.get('movie', '').strip()
    if movie_id and movie_id.isdigit():
        qs = qs.filter(movie_id=int(movie_id))

    rating_val = request.GET.get('rating', '').strip()
    if rating_val and rating_val.isdigit():
        qs = qs.filter(rating=int(rating_val))

    verified = request.GET.get('verified', '').strip()
    if verified == 'true':
        qs = qs.filter(is_verified_viewer=True)
    elif verified == 'false':
        qs = qs.filter(is_verified_viewer=False)

    visibility = request.GET.get('visibility', '').strip()
    if visibility == 'hidden':
        qs = qs.filter(is_hidden=True)
    elif visibility == 'visible':
        qs = qs.filter(is_hidden=False)

    # Real-time metrics
    all_reviews_qs = Review.objects.all()
    total_reviews_count = all_reviews_qs.count()
    verified_reviews_count = all_reviews_qs.filter(is_verified_viewer=True).count()
    hidden_reviews_count = all_reviews_qs.filter(is_hidden=True).count()
    avg_rating_val = all_reviews_qs.aggregate(avg=Avg('rating'))['avg']
    avg_rating = round(avg_rating_val, 1) if avg_rating_val else 0.0

    paginator = Paginator(qs, 15)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    all_movies = Movie.objects.values('id', 'name').order_by('name')

    context = {
        **get_admin_nav_context(active_nav='community_reviews'),
        'reviews': page_obj,
        'page_obj': page_obj,
        'all_movies': all_movies,
        'selected_movie': movie_id,
        'selected_rating': rating_val,
        'selected_verified': verified,
        'selected_visibility': visibility,
        'search_query': q,
        'metrics': {
            'total_reviews': total_reviews_count,
            'verified_viewers': verified_reviews_count,
            'hidden_reviews': hidden_reviews_count,
            'avg_rating': avg_rating,
        }
    }
    return render(request, 'movies/admin/reviews_list.html', context)


@staff_required(perm='movies.change_review')
def admin_toggle_review_visibility(request, review_id):
    """Toggles review is_hidden state and recalculates movie rating."""
    review = get_object_or_404(Review, id=review_id)
    review.is_hidden = not review.is_hidden
    review.save(update_fields=['is_hidden'])
    review.movie.recalculate_rating()
    status_str = "hidden from public view" if review.is_hidden else "restored to public view"
    messages.success(request, f"Review #{review.id} has been {status_str}.")
    return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')


@staff_required(perm='movies.change_review')
def admin_toggle_review_verification(request, review_id):
    """Toggles review is_verified_viewer state and updates badge."""
    review = get_object_or_404(Review, id=review_id)
    review.is_verified_viewer = not review.is_verified_viewer
    review.save(update_fields=['is_verified_viewer'])
    status_str = "authenticated as a Verified Viewer" if review.is_verified_viewer else "marked as Community Viewer"
    messages.success(request, f"Review #{review.id} by @{review.user.username} is now {status_str}.")
    return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')


@staff_required(perm='movies.change_review')
def admin_edit_review(request, review_id):
    """Allows staff to edit review star rating, title, and feedback message content."""
    review = get_object_or_404(Review, id=review_id)
    if request.method == 'POST':
        rating = request.POST.get('rating')
        title = request.POST.get('title', '').strip()
        content = request.POST.get('content', '').strip()

        if not content:
            messages.error(request, "Feedback message/review content cannot be empty.")
            return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')

        try:
            rating_int = int(rating)
            if rating_int < 1 or rating_int > 5:
                raise ValueError()
        except (TypeError, ValueError):
            messages.error(request, "Rating must be an integer between 1 and 5.")
            return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')

        review.rating = rating_int
        review.title = title
        review.content = content
        review.save(update_fields=['rating', 'title', 'content'])
        review.movie.recalculate_rating()
        messages.success(request, f"Review #{review.id} has been successfully modified and updated.")
    return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')


@staff_required(perm='movies.delete_review')
def admin_delete_review(request, review_id):
    """Deletes a review and recalculates movie rating."""
    review = get_object_or_404(Review, id=review_id)
    movie = review.movie
    review.delete()
    movie.recalculate_rating()
    messages.success(request, f"Review #{review_id} has been permanently deleted.")
    return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')


@staff_required
def admin_toggle_user_status(request, user_id):
    """Blocks or unblocks a customer user account from accessing the website."""
    target_user = get_object_or_404(User, id=user_id)
    if target_user == request.user:
        messages.error(request, "Security violation: You cannot block your own active session.")
        return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')
    if target_user.is_superuser:
        messages.error(request, "Permission denied: Superuser accounts cannot be modified from review moderation.")
        return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')

    target_user.is_active = not target_user.is_active
    target_user.save(update_fields=['is_active'])
    action_label = "blocked from accessing the website" if not target_user.is_active else "unblocked and reactivated"
    messages.success(request, f"User @{target_user.username} has been {action_label}.")
    return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')


@staff_required
def admin_delete_user_account(request, user_id):
    """Permanently deletes a customer user account from the website."""
    target_user = get_object_or_404(User, id=user_id)
    if target_user == request.user:
        messages.error(request, "Security violation: You cannot delete your own active admin account.")
        return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')
    if target_user.is_superuser or target_user.is_staff:
        messages.error(request, "Permission denied: Staff and superuser accounts cannot be deleted here.")
        return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')

    uname = target_user.username
    target_user.delete()
    messages.success(request, f"Customer account @{uname} and all associated data have been permanently deleted from the website.")
    return redirect(request.META.get('HTTP_REFERER') or 'admin_reviews')


@staff_required(perm='movies.view_reviewreport')
def admin_review_reports_view(request):
    """Review reports queue for community moderation."""
    reports = ReviewReport.objects.select_related('review__movie', 'review__user', 'reporter').order_by('-created_at')
    context = {
        **get_admin_nav_context(active_nav='community_reports'),
        'reports': reports,
    }
    return render(request, 'movies/admin/review_reports.html', context)


@staff_required(perm='movies.change_reviewreport')
def admin_resolve_report(request, report_id):
    """Marks a review report as resolved."""
    report = get_object_or_404(ReviewReport, id=report_id)
    report.is_resolved = True
    report.save(update_fields=['is_resolved'])
    messages.success(request, f"Report #{report.id} marked as resolved.")
    return redirect('admin_review_reports')


# ==============================================================================
# 10. HOMEPAGE BANNER & PROMOTION SETTINGS
# ==============================================================================

@staff_required(get_perm='movies.view_carouselconfig', post_perm='movies.change_carouselconfig')
def admin_banners_view(request):
    """
    Homepage Promotional Carousel Manager.
    Displays all movies with promotional banners, quick toggle ON/OFF, and priority ordering.
    """
    if request.method == 'POST':
        # Batch update or toggle
        movie_id = request.POST.get('movie_id')
        if movie_id:
            movie = get_object_or_404(Movie, id=movie_id)
            movie.is_promotional_banner = not movie.is_promotional_banner
            movie.save(update_fields=['is_promotional_banner'])
            status_text = "enabled" if movie.is_promotional_banner else "disabled"
            messages.success(request, f"Promotional banner for '{movie.name}' {status_text}.")
        return redirect('admin_banners')

    promotional_movies = (
        Movie.objects
        .filter(is_promotional_banner=True)
        .prefetch_related('genres')
        .order_by('-banner_priority', '-release_date')
    )

    other_eligible_movies = (
        Movie.objects
        .filter(is_promotional_banner=False, is_published=True)
        .order_by('name')[:30]
    )

    context = {
        **get_admin_nav_context(active_nav='homepage_banners'),
        'promotional_movies': promotional_movies,
        'other_eligible_movies': other_eligible_movies,
    }
    return render(request, 'movies/admin/banners_list.html', context)


def get_banner_telemetry_payload():
    """Builds comprehensive real-time metrics and preview slides for banner settings."""
    now = timezone.now()
    config = CarouselConfig.get_solo()
    promo_qs = (
        Movie.objects.filter(is_promotional_banner=True)
        .prefetch_related('genres')
        .order_by('-banner_priority', '-release_date')
    )

    live_banners = []
    scheduled_banners = []
    expired_banners = []

    for m in promo_qs:
        if not m.is_published:
            expired_banners.append(m)
        elif m.banner_start_time and now < m.banner_start_time:
            scheduled_banners.append(m)
        elif m.banner_end_time and now > m.banner_end_time:
            expired_banners.append(m)
        else:
            live_banners.append(m)

    total_active_live = len(live_banners)
    max_slots = config.max_slots or 5
    capacity_pct = round(min(100, (total_active_live / max_slots) * 100)) if max_slots else 0
    fallback_slots_needed = max(0, max_slots - total_active_live)

    # Average duration
    durations = [m.banner_duration_seconds or 5 for m in live_banners]
    avg_duration = round(sum(durations) / len(durations), 1) if durations else config.default_slide_duration

    # Simulated slides for live preview:
    simulated_slides = []
    if not config.emergency_kill_switch:
        for idx, m in enumerate(live_banners[:max_slots]):
            backdrop_url = m.banner_image.url if m.banner_image else (m.image.url if m.image else '')
            poster_url = m.image.url if m.image else ''
            simulated_slides.append({
                'id': m.id,
                'name': m.name,
                'title': m.banner_title or m.name,
                'subtitle': m.banner_subtitle or (m.synopsis[:110] if m.synopsis else 'Cinematic Experience'),
                'backdrop_url': backdrop_url,
                'poster_url': poster_url,
                'duration': m.banner_duration_seconds or config.default_slide_duration,
                'priority': m.banner_priority,
                'is_promotional': True,
                'cta_text': m.banner_cta_text or 'Book Tickets Now',
                'cta_url': m.banner_cta_url or reverse('movie_detail', args=[m.id]),
                'genres': [g.name for g in m.genres.all()[:3]],
                'rating': str(m.average_rating or '4.5'),
                'age_cert': m.age_certification or 'UA',
                'badge_label': 'Featured Premiere',
                'badge_color': 'amber',
                'status': 'LIVE'
            })

    # If slots remaining and not strict fallback, fill with simulated fallback slides
    if fallback_slots_needed > 0 and config.fallback_strategy != 'strict' and not config.emergency_kill_switch:
        used_ids = {s['id'] for s in simulated_slides}
        fallback_qs = (
            Movie.objects.filter(is_published=True)
            .exclude(id__in=used_ids)
            .prefetch_related('genres')
            .order_by('-average_rating', '-release_date')[:fallback_slots_needed]
        )
        for m in fallback_qs:
            backdrop_url = m.banner_image.url if m.banner_image else (m.image.url if m.image else '')
            poster_url = m.image.url if m.image else ''
            simulated_slides.append({
                'id': m.id,
                'name': m.name,
                'title': m.banner_title or m.name,
                'subtitle': m.banner_subtitle or (m.synopsis[:110] if m.synopsis else 'Critically Acclaimed Hit'),
                'backdrop_url': backdrop_url,
                'poster_url': poster_url,
                'duration': config.default_slide_duration,
                'priority': 0,
                'is_promotional': False,
                'cta_text': 'Book Tickets Now',
                'cta_url': reverse('movie_detail', args=[m.id]),
                'genres': [g.name for g in m.genres.all()[:3]],
                'rating': str(m.average_rating or '4.5'),
                'age_cert': m.age_certification or 'UA',
                'badge_label': 'Audience Fallback Match',
                'badge_color': 'neutral',
                'status': 'FALLBACK'
            })

    return {
        'config': {
            'max_slots': config.max_slots,
            'default_slide_duration': config.default_slide_duration,
            'autoplay_enabled': config.autoplay_enabled,
            'pause_on_hover': config.pause_on_hover,
            'enable_swipe_gestures': config.enable_swipe_gestures,
            'transition_style': config.transition_style,
            'fallback_strategy': config.fallback_strategy,
            'emergency_kill_switch': config.emergency_kill_switch,
            'updated_at': config.updated_at.strftime('%d %b %Y, %H:%M:%S') if config.updated_at else 'Active',
        },
        'telemetry': {
            'live_count': total_active_live,
            'scheduled_count': len(scheduled_banners),
            'expired_count': len(expired_banners),
            'max_slots': max_slots,
            'capacity_pct': capacity_pct,
            'fallback_slots_needed': fallback_slots_needed,
            'avg_duration': avg_duration,
            'server_time': now.strftime('%d %b %Y, %H:%M:%S'),
            'kill_switch_active': config.emergency_kill_switch,
        },
        'simulated_slides': simulated_slides,
    }


@staff_required(get_perm='movies.view_carouselconfig', post_perm='movies.change_carouselconfig')
def admin_banner_settings_view(request):
    """
    Real-Time Carousel & Promotion Configuration Command Hub.
    Provides live interactive simulator, real-time priority reordering,
    global playback settings, telemetry gauges, and instant operational actions.
    """
    config = CarouselConfig.get_solo()
    now = timezone.now()

    if request.method == 'POST':
        # Direct form fallback save
        try:
            config.max_slots = int(request.POST.get('max_slots', config.max_slots))
            config.default_slide_duration = int(request.POST.get('default_slide_duration', config.default_slide_duration))
            config.autoplay_enabled = request.POST.get('autoplay_enabled') == 'on' or request.POST.get('autoplay_enabled') == 'true'
            config.pause_on_hover = request.POST.get('pause_on_hover') == 'on' or request.POST.get('pause_on_hover') == 'true'
            config.enable_swipe_gestures = request.POST.get('enable_swipe_gestures') == 'on' or request.POST.get('enable_swipe_gestures') == 'true'
            config.transition_style = request.POST.get('transition_style', config.transition_style)
            config.fallback_strategy = request.POST.get('fallback_strategy', config.fallback_strategy)
            config.emergency_kill_switch = request.POST.get('emergency_kill_switch') == 'on' or request.POST.get('emergency_kill_switch') == 'true'
            config.save()

            logger.info("Updated Carousel Settings (Max Slots: %s, Duration: %ss)", config.max_slots, config.default_slide_duration)
            cache.delete_many(['home_banners', 'discovery_watched_genres'])
            messages.success(request, "Carousel configuration updated successfully.")
        except Exception as e:
            messages.error(request, f"Failed to save settings: {str(e)}")
        return redirect('admin_banner_settings')

    # Query promotional movies with annotated real-time schedule statuses
    promotional_movies_raw = (
        Movie.objects.filter(is_promotional_banner=True)
        .prefetch_related('genres')
        .order_by('-banner_priority', '-release_date')
    )

    promotional_movies = []
    for m in promotional_movies_raw:
        status_label = 'LIVE'
        status_color = 'success'
        if not m.is_published:
            status_label = 'UNPUBLISHED'
            status_color = 'danger'
        elif m.banner_start_time and now < m.banner_start_time:
            status_label = 'SCHEDULED'
            status_color = 'info'
        elif m.banner_end_time and now > m.banner_end_time:
            status_label = 'EXPIRED'
            status_color = 'danger'

        promotional_movies.append({
            'movie': m,
            'status_label': status_label,
            'status_color': status_color,
            'is_live': status_label == 'LIVE',
            'duration': m.banner_duration_seconds or config.default_slide_duration,
            'priority': m.banner_priority,
        })

    # Query other published movies eligible to be quickly added
    eligible_other_movies = (
        Movie.objects.filter(is_promotional_banner=False, is_published=True)
        .order_by('name')[:35]
    )

    payload = get_banner_telemetry_payload()

    context = {
        **get_admin_nav_context(active_nav='homepage_settings'),
        'config': config,
        'promotional_movies': promotional_movies,
        'eligible_other_movies': eligible_other_movies,
        'telemetry': payload['telemetry'],
        'simulated_slides_json': json.dumps(payload['simulated_slides']),
    }
    return render(request, 'movies/admin/banner_settings.html', context)


@staff_required(perm='movies.change_carouselconfig')
def api_save_banner_settings(request):
    """AJAX real-time endpoint to save global carousel configuration."""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)

    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else request.POST
        config = CarouselConfig.get_solo()

        if 'max_slots' in data:
            config.max_slots = max(1, min(15, int(data['max_slots'])))
        if 'default_slide_duration' in data:
            config.default_slide_duration = max(2, min(30, int(data['default_slide_duration'])))
        if 'autoplay_enabled' in data:
            config.autoplay_enabled = bool(data['autoplay_enabled'])
        if 'pause_on_hover' in data:
            config.pause_on_hover = bool(data['pause_on_hover'])
        if 'enable_swipe_gestures' in data:
            config.enable_swipe_gestures = bool(data['enable_swipe_gestures'])
        if 'transition_style' in data and data['transition_style'] in ['fade', 'slide', 'zoom']:
            config.transition_style = data['transition_style']
        if 'fallback_strategy' in data and data['fallback_strategy'] in ['personalized', 'highest_rated', 'strict']:
            config.fallback_strategy = data['fallback_strategy']
        if 'emergency_kill_switch' in data:
            config.emergency_kill_switch = bool(data['emergency_kill_switch'])

        config.save()

        logger.info("Real-time update to carousel configuration parameters via AJAX.")
        cache.delete_many(['home_banners', 'discovery_watched_genres'])

        payload = get_banner_telemetry_payload()
        return JsonResponse({
            'status': 'success',
            'message': 'Real-time carousel configuration saved successfully.',
            'payload': payload
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


@staff_required(perm='movies.change_carouselconfig')
def api_update_banner_priority(request):
    """AJAX real-time endpoint to adjust a movie's priority rank or duration in the carousel."""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)

    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else request.POST
        movie_id = data.get('movie_id')
        movie = get_object_or_404(Movie, id=movie_id)

        action = data.get('action')
        if action == 'up':
            movie.banner_priority += 10
        elif action == 'down':
            movie.banner_priority = max(0, movie.banner_priority - 10)
        elif 'priority' in data:
            movie.banner_priority = int(data['priority'])

        if 'duration' in data:
            dur = int(data['duration'])
            if 2 <= dur <= 30:
                movie.banner_duration_seconds = dur

        movie.save(update_fields=['banner_priority', 'banner_duration_seconds'])
        cache.delete_many(['home_banners', 'discovery_watched_genres'])

        payload = get_banner_telemetry_payload()
        return JsonResponse({
            'status': 'success',
            'message': f"Updated banner for '{movie.name}' (Priority: {movie.banner_priority}, Duration: {movie.banner_duration_seconds}s)",
            'movie_id': movie.id,
            'new_priority': movie.banner_priority,
            'new_duration': movie.banner_duration_seconds,
            'payload': payload
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


@staff_required(perm='movies.change_carouselconfig')
def api_toggle_banner_status(request):
    """AJAX real-time endpoint to toggle a movie in or out of the carousel."""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)

    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else request.POST
        movie_id = data.get('movie_id')
        movie = get_object_or_404(Movie, id=movie_id)

        movie.is_promotional_banner = not movie.is_promotional_banner
        movie.save(update_fields=['is_promotional_banner'])
        cache.delete_many(['home_banners', 'discovery_watched_genres'])

        status_text = "enabled" if movie.is_promotional_banner else "disabled"
        logger.info("Toggled promotional banner for '%s': %s.", movie.name, status_text)

        payload = get_banner_telemetry_payload()
        return JsonResponse({
            'status': 'success',
            'message': f"Promotional banner for '{movie.name}' {status_text}.",
            'is_promotional_banner': movie.is_promotional_banner,
            'movie_id': movie.id,
            'payload': payload
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


@staff_required(perm='movies.change_carouselconfig')
def api_purge_banner_cache(request):
    """AJAX real-time endpoint to flush all homepage carousel and discovery cache keys."""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)

    try:
        import time
        start = time.perf_counter()
        cache.delete_many([
            'home_banners',
            'discovery_watched_genres',
            'discovery_platform_genres',
            'homepage_movie_carousel'
        ])
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)

        logger.info("Purged banner cache keys in %sms.", elapsed_ms)

        return JsonResponse({
            'status': 'success',
            'message': f"Carousel memory cache flushed in {elapsed_ms}ms.",
            'elapsed_ms': elapsed_ms,
            'timestamp': timezone.now().strftime('%H:%M:%S')
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


@staff_required(perm='movies.change_carouselconfig')
def api_quick_add_banner(request):
    """AJAX real-time endpoint to quickly add an existing published movie to the carousel."""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Method not allowed.'}, status=405)

    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else request.POST
        movie_id = data.get('movie_id')
        movie = get_object_or_404(Movie, id=movie_id)

        config = CarouselConfig.get_solo()
        # Find maximum existing priority to put new banner at the top
        max_p = Movie.objects.filter(is_promotional_banner=True).order_by('-banner_priority').first()
        new_priority = (max_p.banner_priority + 10) if max_p else 100

        movie.is_promotional_banner = True
        movie.banner_priority = new_priority
        if not movie.banner_duration_seconds:
            movie.banner_duration_seconds = config.default_slide_duration
        movie.save(update_fields=['is_promotional_banner', 'banner_priority', 'banner_duration_seconds'])

        cache.delete_many(['home_banners', 'discovery_watched_genres'])
        logger.info("Quick-added '%s' to Homepage Carousel (Priority %s).", movie.name, new_priority)

        payload = get_banner_telemetry_payload()
        return JsonResponse({
            'status': 'success',
            'message': f"Added '{movie.name}' to homepage promotional carousel.",
            'movie_id': movie.id,
            'payload': payload
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)


@staff_required(perm='movies.view_carouselconfig')
def api_banner_telemetry(request):
    """AJAX endpoint for real-time telemetry polling and simulator synchronization."""
    payload = get_banner_telemetry_payload()
    return JsonResponse({
        'status': 'success',
        'payload': payload
    })


# ==============================================================================
# 11. ADMINISTRATION: USERS & PROFILE
# ==============================================================================

@superuser_required
def admin_users_view(request):
    """User accounts and staff roles overview."""
    users = (
        User.objects
        .annotate(
            booking_count=Count('bookings', distinct=True),
            review_count=Count('reviews', distinct=True)
        )
        .order_by('-date_joined')[:50]
    )
    context = {
        **get_admin_nav_context(active_nav='admin_users'),
        'users_list': users,
    }
    return render(request, 'movies/admin/users_list.html', context)


@staff_required
def admin_profile_view(request):
    """Current admin user profile & security status."""
    context = {
        **get_admin_nav_context(active_nav='admin_profile'),
        'admin_user': request.user,
    }
    return render(request, 'movies/admin/admin_profile.html', context)


# ==============================================================================
# 12. AJAX / API ENDPOINTS FOR GUIDED WIZARD
# ==============================================================================

def search_live_cinemas_from_web(query, city_ctx='', state_ctx='', limit=12):
    """
    Real-time OpenStreetMap / Nominatim / Photon web lookup for cinema theatres across Indian regions.
    Returns clean cinema names with real locality / suburb / district information.
    Cached for fast repeated queries.
    """
    q_clean = (query or '').strip()
    if not q_clean or len(q_clean) < 2:
        return []

    cache_key = f"live_cinemas_web_{slugify(q_clean)}_{slugify(city_ctx)}_{slugify(state_ctx)}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    results = []
    seen = set()

    import urllib.request
    import urllib.parse

    # 1. Primary Strategy: Nominatim search for cinemas in locality / city
    try:
        search_terms = ['cinemas', 'in', q_clean]
        if city_ctx and city_ctx.lower() not in q_clean.lower():
            search_terms.append(city_ctx)
        nom_q = ' '.join(search_terms)
        enc_q = urllib.parse.quote(nom_q)
        url = f"https://nominatim.openstreetmap.org/search?q={enc_q}&format=json&countrycodes=in&addressdetails=1&limit={limit}"
        req = urllib.request.Request(url, headers={'User-Agent': 'BookMySeat/2.0 (cinema-locator)'})
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            for item in data:
                raw_name = (item.get('name') or item.get('display_name', '').split(',')[0]).strip()
                if not raw_name:
                    continue
                type_ = (item.get('type') or '').lower()
                cat_ = (item.get('category') or '').lower()
                name_l = raw_name.lower()

                # Verify it is a cinema / theater
                is_cinema = (
                    type_ in ['cinema', 'theatre', 'theater', 'multiplex', 'arts_centre'] or
                    cat_ in ['amenity', 'leisure'] or
                    any(w in name_l for w in ['cinema', 'theatre', 'theater', 'talkies', 'multiplex', 'pvr', 'inox', 'cinepolis', 'imax', 'movie', 'picture', 'hall'])
                )
                if not is_cinema:
                    continue

                # Strip street suffixes if it was just a road named after a cinema
                clean_name = raw_name
                for noise in [' Road', ' Marg', ' Street', ' Lane', ' Path', ' Highway']:
                    if clean_name.endswith(noise) and not any(w in clean_name.lower() for w in ['cinema', 'theatre', 'talkies']):
                        clean_name = ''
                        break
                if not clean_name:
                    continue

                addr = item.get('address', {})
                locality = (
                    addr.get('suburb') or addr.get('neighbourhood') or addr.get('city_district') or
                    addr.get('town') or addr.get('county') or q_clean
                )
                city = addr.get('city') or addr.get('town') or addr.get('municipality') or city_ctx or 'City'
                state = addr.get('state') or state_ctx or 'India'

                if clean_name.lower() not in seen:
                    seen.add(clean_name.lower())
                    display_name = f"{clean_name} ({locality})" if locality and locality.lower() not in clean_name.lower() and ':' not in clean_name else clean_name
                    results.append({
                        'name': display_name,
                        'clean_name': clean_name,
                        'area': locality,
                        'city': city,
                        'state': state
                    })
    except Exception as e:
        logger.debug(f"Live cinema Nominatim search notice: {e}")

    # 2. Secondary Strategy: Photon fallback if fewer than 3 results
    if len(results) < 3:
        try:
            terms = [q_clean]
            if city_ctx and city_ctx.lower() not in q_clean.lower():
                terms.append(city_ctx)
            terms.append('cinema')
            api_q = urllib.parse.quote(' '.join(terms))
            url = f"https://photon.komoot.io/api/?q={api_q}&countrycode=IN&limit=10"
            req = urllib.request.Request(url, headers={'User-Agent': 'BookMySeat/2.0 (cinema-locator)'})
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                for f in data.get('features', []):
                    p = f.get('properties', {})
                    name = p.get('name')
                    if not name:
                        continue
                    osm_val = (p.get('osm_value') or '').lower()
                    osm_key = (p.get('osm_key') or '').lower()
                    name_l = name.lower()

                    if osm_key in ['highway', 'healthcare', 'shop', 'office', 'emergency', 'railway']:
                        continue
                    is_cinema = (
                        osm_val in ['cinema', 'theatre', 'theater', 'multiplex'] or
                        any(w in name_l for w in ['cinema', 'theatre', 'theater', 'talkies', 'multiplex', 'pvr', 'inox', 'cinepolis', 'imax', 'movie'])
                    )
                    if not is_cinema:
                        continue

                    locality = p.get('locality') or p.get('district') or p.get('street') or q_clean
                    city = p.get('city') or p.get('county') or city_ctx or 'City'
                    state = p.get('state') or state_ctx or 'India'

                    if name.lower() not in seen:
                        seen.add(name.lower())
                        display_name = f"{name} ({locality})" if locality and locality.lower() not in name.lower() and ':' not in name else name
                        results.append({
                            'name': display_name,
                            'clean_name': name,
                            'area': locality,
                            'city': city,
                            'state': state
                        })
        except Exception as e:
            logger.debug(f"Live cinema Photon search notice: {e}")

    cache.set(cache_key, results, 3600)
    return results


@staff_required(perm='movies.view_theater')
def api_theaters_by_location(request):
    """
    Dynamic Real-Time Location API: State -> City -> Locality -> Theatres.
    Returns real Indian cinema directories, merged with database Theaters (like BMX in Ambarnath),
    database Venues, and live web search when appropriate.
    """
    state = request.GET.get('state', 'Maharashtra').strip()
    city = request.GET.get('city', 'Mumbai').strip()
    area = request.GET.get('area', '').strip()

    states = list(INDIAN_CINEMA_DIRECTORY.keys())
    if state not in INDIAN_CINEMA_DIRECTORY:
        # Check case-insensitive match
        matched_state = next((s for s in states if s.lower() == state.lower()), None)
        if matched_state:
            state = matched_state
        else:
            # Dynamically register custom queried state
            INDIAN_CINEMA_DIRECTORY[state] = {city: []}
            states = list(INDIAN_CINEMA_DIRECTORY.keys())

    cities = list(INDIAN_CINEMA_DIRECTORY.get(state, {}).keys())
    if city and city not in INDIAN_CINEMA_DIRECTORY.get(state, {}):
        matched_city = next((c for c in cities if c.lower() == city.lower()), None)
        if matched_city:
            city = matched_city
        else:
            # Dynamically add custom city to state
            INDIAN_CINEMA_DIRECTORY[state][city] = []
            cities = list(INDIAN_CINEMA_DIRECTORY[state].keys())

    if not city:
        city = cities[0] if cities else 'Mumbai'

    theatre_items = list(INDIAN_CINEMA_DIRECTORY.get(state, {}).get(city, []))
    existing_names = {t['name'] for t in theatre_items}

    # Also include any active database Theaters created in this city or area (e.g., BMX in Ambarnath)
    db_theaters = Theater.objects.filter(is_active=True).filter(
        Q(city__iexact=city) | Q(area__iexact=city) | Q(state__iexact=state, city__iexact=city)
    )
    for th in db_theaters:
        if th.name not in existing_names:
            t_area = th.area or get_theater_area(th.name, city) or 'City Center'
            theatre_items.append({
                'name': th.name,
                'area': t_area
            })
            existing_names.add(th.name)

    # Also include any custom active Venues created in this city from database
    db_venues = Venue.objects.filter(city__iexact=city, is_active=True)
    for v in db_venues:
        if v.name not in existing_names:
            theatre_items.append({
                'name': v.name,
                'area': v.area or 'City Center'
            })
            existing_names.add(v.name)

    # If directory has fewer than 5 theatres for this city/region, perform real-time web search
    if len(theatre_items) < 5 and city:
        live_cinemas = search_live_cinemas_from_web(city, city_ctx=city, state_ctx=state, limit=10)
        for lc in live_cinemas:
            clean_n = lc.get('clean_name') or lc.get('name')
            if clean_n not in existing_names and lc['name'] not in existing_names:
                theatre_items.append({
                    'name': lc['name'],
                    'area': lc['area'] or city
                })
                existing_names.add(clean_n)
                existing_names.add(lc['name'])

    # Distinct areas in this city
    areas = sorted(list({t['area'] for t in theatre_items if t.get('area')}))

    # Filter theatres by area if specified
    if area and area != '__ALL__':
        filtered_theatres = [t for t in theatre_items if t.get('area') == area]
    else:
        filtered_theatres = theatre_items

    return JsonResponse({
        'success': True,
        'state': state,
        'city': city,
        'states': states,
        'cities': cities,
        'areas': areas,
        'theatres': filtered_theatres,
        'theaters': filtered_theatres,
    })


@staff_required(perm='movies.view_theater')
def api_online_location_search(request):
    """
    Real-time Internet search endpoint for States, Cities, and Cinema Theatres.
    Queries live geolocation & cinema directories (Photon OpenStreetMap) with caching.
    Type parameter supports: 'state', 'city', 'theater', or 'all'.
    """
    query = request.GET.get('q', '').strip()
    search_type = request.GET.get('type', 'theater').strip().lower()
    state_ctx = request.GET.get('state', '').strip()
    city_ctx = request.GET.get('city', '').strip()

    if not query or len(query) < 2:
        return JsonResponse({'success': True, 'query': query, 'results': []})

    cache_key = f"loc_search_v2_{search_type}_{slugify(query)}_{slugify(state_ctx)}_{slugify(city_ctx)}"
    cached_results = cache.get(cache_key)
    if cached_results is not None:
        return JsonResponse({'success': True, 'query': query, 'source': 'cache', 'results': cached_results})

    results = []
    seen = set()
    q_lower = query.lower()

    # 1. First search internal comprehensive INDIAN_CINEMA_DIRECTORY & database
    if search_type in ['state', 'all']:
        for st in INDIAN_CINEMA_DIRECTORY.keys():
            if q_lower in st.lower() and st not in seen:
                results.append({
                    'type': 'state',
                    'name': st,
                    'title': st,
                    'subtitle': f"State in India ({len(INDIAN_CINEMA_DIRECTORY[st])} registered cities)",
                    'state': st,
                    'city': list(INDIAN_CINEMA_DIRECTORY[st].keys())[0] if INDIAN_CINEMA_DIRECTORY[st] else '',
                    'area': 'State',
                })
                seen.add(st)

    if search_type in ['city', 'all']:
        # If state context is supplied, prioritize its cities
        states_to_check = [state_ctx] if state_ctx and state_ctx in INDIAN_CINEMA_DIRECTORY else list(INDIAN_CINEMA_DIRECTORY.keys())
        for st in states_to_check:
            for c_name, t_list in INDIAN_CINEMA_DIRECTORY.get(st, {}).items():
                if q_lower in c_name.lower() and c_name not in seen:
                    results.append({
                        'type': 'city',
                        'name': c_name,
                        'title': c_name,
                        'subtitle': f"City in {st} ({len(t_list)} cinemas)",
                        'state': st,
                        'city': c_name,
                        'area': 'City',
                    })
                    seen.add(c_name)

    if search_type in ['theater', 'theatre', 'all']:
        # Match within directory
        for st, c_map in INDIAN_CINEMA_DIRECTORY.items():
            if state_ctx and st.lower() != state_ctx.lower():
                continue
            for c_name, t_list in c_map.items():
                if city_ctx and c_name.lower() != city_ctx.lower():
                    continue
                for t in t_list:
                    t_name = t['name']
                    t_area = t['area']
                    if (q_lower in t_name.lower() or q_lower in t_area.lower()) and t_name.lower() not in seen:
                        results.append({
                            'type': 'theater',
                            'name': t_name,
                            'title': t_name,
                            'subtitle': f"{t_area}, {c_name}, {st}",
                            'state': st,
                            'city': c_name,
                            'area': t_area,
                        })
                        seen.add(t_name.lower())

        # Match in database Theaters (Crucial for user-created theaters like BMX in Ambarnath)
        th_qs = Theater.objects.filter(is_active=True).filter(
            Q(name__icontains=query) | Q(area__icontains=query) | Q(address__icontains=query) | Q(city__icontains=query)
        )
        if city_ctx:
            th_qs = th_qs.filter(Q(city__iexact=city_ctx) | Q(area__icontains=city_ctx))
        for th in th_qs[:15]:
            t_name = th.name
            if t_name.lower() not in seen:
                t_area = th.area or get_theater_area(t_name, th.city) or 'City Center'
                results.append({
                    'type': 'theater',
                    'name': t_name,
                    'title': t_name,
                    'subtitle': f"{t_area}, {th.city}, {th.state}",
                    'state': th.state or state_ctx or 'Maharashtra',
                    'city': th.city or city_ctx or 'Mumbai',
                    'area': t_area,
                })
                seen.add(t_name.lower())

        # Match in database Venues
        venue_qs = Venue.objects.filter(is_active=True).filter(
            Q(name__icontains=query) | Q(area__icontains=query) | Q(address__icontains=query)
        )
        if city_ctx:
            venue_qs = venue_qs.filter(city__iexact=city_ctx)
        for v in venue_qs[:10]:
            if v.name.lower() not in seen:
                results.append({
                    'type': 'theater',
                    'name': v.name,
                    'title': v.name,
                    'subtitle': f"{v.area or 'Venue'}, {v.city}, {v.state}",
                    'state': v.state,
                    'city': v.city,
                    'area': v.area or 'City Center',
                })
                seen.add(v.name.lower())

        # Match via real-time web search (Nominatim + Photon fallback)
        live_theatres = search_live_cinemas_from_web(query, city_ctx=city_ctx, state_ctx=state_ctx, limit=12)
        for lt in live_theatres:
            lt_name = lt['name']
            clean_n = lt.get('clean_name') or lt_name
            if lt_name.lower() not in seen and clean_n.lower() not in seen:
                results.append({
                    'type': 'theater',
                    'name': lt_name,
                    'title': lt_name,
                    'subtitle': f"{lt['area']}, {lt['city']}, {lt['state']}",
                    'state': lt['state'],
                    'city': lt['city'],
                    'area': lt['area'],
                })
                seen.add(lt_name.lower())
                seen.add(clean_n.lower())

    # 2. Real-time Internet API fetch for State and City queries via Photon
    if search_type in ['state', 'city']:
        try:
            import urllib.request
            import urllib.parse
            headers = {'User-Agent': 'BookMySeatAdmin/1.0 (cinema-ticketing-platform)'}

            if search_type == 'state':
                api_q = urllib.parse.quote(f"{query}")
                url = f"https://photon.komoot.io/api/?q={api_q}&countrycode=IN&osm_tag=place:state&limit=8"
            else:
                api_q = urllib.parse.quote(f"{query}")
                url = f"https://photon.komoot.io/api/?q={api_q}&countrycode=IN&osm_tag=place:city&limit=8"

            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                features = data.get('features', [])

                for feat in features:
                    props = feat.get('properties', {})
                    name = props.get('name')
                    if not name:
                        continue

                    p_state = props.get('state') or state_ctx or 'India'

                    if search_type == 'state':
                        if name.lower() not in seen:
                            results.append({
                                'type': 'state',
                                'name': name,
                                'title': name,
                                'subtitle': f"State in {props.get('country', 'India')}",
                                'state': name,
                                'city': '',
                                'area': '',
                            })
                            seen.add(name.lower())
                    elif search_type == 'city':
                        if name.lower() not in seen:
                            results.append({
                                'type': 'city',
                                'name': name,
                                'title': name,
                                'subtitle': f"City in {p_state}",
                                'state': p_state,
                                'city': name,
                                'area': '',
                            })
                            seen.add(name.lower())

        except Exception as e:
            logger.debug(f"Internet location search error: {e}")

    # Cache results for 1 hour
    cache.set(cache_key, results, 3600)
    return JsonResponse({
        'success': True,
        'query': query,
        'type': search_type,
        'results': results[:20]
    })


@staff_required(perm='movies.add_theater')
def api_quick_add_theater(request):
    """
    Adds a custom cinema theatre in real-time to a specific state and city.
    Creates both Venue and Theater so it is immediately selectable, permanent, and program-ready.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    name = request.POST.get('name', '').strip()
    state = request.POST.get('state', 'Maharashtra').strip()
    city = request.POST.get('city', 'Mumbai').strip()
    area = request.POST.get('area', '').strip() or 'City Center'
    address = request.POST.get('address', '').strip()

    if not name:
        return JsonResponse({'success': False, 'error': 'Theatre name cannot be empty'}, status=400)

    venue, _ = Venue.objects.get_or_create(
        name=name,
        city=city,
        defaults={
            'state': state,
            'area': area,
            'address': address or f"{name}, {area}, {city}",
            'is_active': True
        }
    )

    # Also ensure an active Theater entry exists with a default screen and seats
    th = Theater.objects.filter(name=name, city=city).first()
    if not th:
        default_movie = Movie.objects.filter(is_published=True).first() or Movie.objects.first()
        if default_movie:
            th = Theater.objects.create(
                name=name,
                city=city,
                state=state,
                area=area,
                address=address or f"{name}, {area}, {city}",
                is_active=True,
                movie=default_movie,
                time=timezone.now() + timedelta(days=1),
                venue=venue
            )
            Screen.objects.create(
                theater=th,
                name="Screen 1 (Standard 2D)",
                seating_capacity=100,
                screen_type="Standard 2D/3D"
            )
            ensure_show_seats_exist(th)

    return JsonResponse({
        'success': True,
        'name': venue.name,
        'state': venue.state,
        'city': venue.city,
        'area': venue.area,
    })


@staff_required(perm='movies.add_genre')
def api_add_genre(request):
    """Inline AJAX creation of a new genre."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    name = request.POST.get('name', '').strip()
    if not name:
        return JsonResponse({'success': False, 'error': 'Genre name cannot be empty'}, status=400)

    slug = slugify(name)
    genre, created = Genre.objects.get_or_create(slug=slug, defaults={'name': name})
    return JsonResponse({
        'success': True,
        'id': genre.id,
        'name': genre.name,
        'slug': genre.slug,
        'created': created
    })


@staff_required(perm='movies.add_language')
def api_add_language(request):
    """Inline AJAX creation of a new language."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    name = request.POST.get('name', '').strip()
    code = request.POST.get('code', '').strip().lower()
    if not name:
        return JsonResponse({'success': False, 'error': 'Language name cannot be empty'}, status=400)

    lang, created = Language.objects.get_or_create(name__iexact=name, defaults={'name': name, 'code': code})
    return JsonResponse({
        'success': True,
        'id': lang.id,
        'name': lang.name,
        'code': lang.code,
        'created': created
    })


@staff_required(perm='movies.view_castmember')
def api_search_celebrities(request):
    """
    Searches online for celebrities, actors, actresses, and side/character artists worldwide
    using the Wikipedia/Wikimedia public API, with curated presets for instant exploration.
    Returns clean names, professions, thumbnails, suggested departments, and in-database status.
    """
    query = request.GET.get('q', '').strip()
    if not query:
        return JsonResponse({'success': True, 'results': []})

    PRESET_TALENT_MAP = {
        'trending': [
            'Tom Cruise', 'Zendaya', 'Cillian Murphy', 'Keanu Reeves',
            'Pedro Pascal', 'Margot Robbie', 'Florence Pugh', 'Robert Downey Jr',
            'Shah Rukh Khan', 'Leonardo DiCaprio'
        ],
        'side-artists': [
            'Rajpal Yadav', 'Sanjay Mishra', 'Paresh Rawal', 'Johnny Lever',
            'Boman Irani', 'Vijay Raaz', 'Pankaj Tripathi', 'Brahmanandam',
            'J. K. Simmons', 'Willem Dafoe'
        ],
        'actors': [
            'Leonardo DiCaprio', 'Christian Bale', 'Ranbir Kapoor', 'Allu Arjun',
            'Brad Pitt', 'Keanu Reeves', 'Shah Rukh Khan', 'Denzel Washington'
        ],
        'actresses': [
            'Deepika Padukone', 'Scarlett Johansson', 'Alia Bhatt', 'Emma Stone',
            'Samantha Ruth Prabhu', 'Margot Robbie', 'Zendaya', 'Florence Pugh'
        ],
        'directors': [
            'Christopher Nolan', 'Quentin Tarantino', 'Hans Zimmer', 'A. R. Rahman',
            'Denis Villeneuve', 'S. S. Rajamouli', 'Martin Scorsese'
        ]
    }

    try:
        import urllib.request
        import urllib.parse
        from django.core.cache import cache

        query_key = slugify(query) or 'empty'
        country_filter = request.GET.get('country', '').strip().lower()
        sort_param = request.GET.get('sort', '').strip().lower()
        cache_key = f"celeb_search_v8_{query_key}_{slugify(country_filter)}_{slugify(sort_param)}"
        cached = cache.get(cache_key)
        if cached:
            return JsonResponse({'success': True, 'results': cached})

        # Check for preset queries
        q_lower = query.lower()
        search_terms = PRESET_TALENT_MAP.get(q_lower)

        results = []
        user_agent_header = {'User-Agent': 'BookMySeatAdmin/1.0 (contact: admin@bookmyseat.local)'}

        if search_terms:
            # Multi-person curated lookup
            for term in search_terms:
                term_key = f"celeb_single_v8_{slugify(term)}"
                cached_person = cache.get(term_key)
                if cached_person:
                    results.append(cached_person)
                    continue

                try:
                    api_url = (
                        f"https://en.wikipedia.org/w/api.php?action=query&format=json&prop=pageimages|extracts|description"
                        f"&generator=prefixsearch&gpssearch={urllib.parse.quote(term)}&gpslimit=2&pithumbsize=250"
                        f"&exintro=1&explaintext=1&exsentences=1"
                    )
                    req = urllib.request.Request(api_url, headers=user_agent_header)
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        data = json.loads(resp.read().decode('utf-8'))
                    pages = data.get('query', {}).get('pages', {})
                    for pid, page in sorted(pages.items(), key=lambda x: x[1].get('index', 99)):
                        title = page.get('title', '')
                        desc = page.get('description', '') or ''
                        thumb = page.get('thumbnail', {}).get('source', '')
                        clean_name = re.sub(r'\s*\([^)]*\)', '', title).strip()

                        if not thumb:
                            thumb = fetch_celebrity_image(clean_name, page_title=title)

                        country_name, country_flag = extract_country(desc)

                        desc_lower = desc.lower()
                        dept = 'Cast'
                        role = 'Lead Actor'
                        if any(k in desc_lower for k in ['actress', 'heroine']):
                            role = 'Lead Actress'
                        elif any(k in desc_lower for k in ['comedian', 'comedy', 'comic']):
                            role = 'Comedian / Performer'
                        elif any(k in desc_lower for k in ['supporting', 'character actor', 'side']):
                            role = 'Supporting / Character Actor'
                        elif any(k in desc_lower for k in ['director', 'filmmaker']):
                            dept = 'Directing'
                            role = 'Director'
                        elif any(k in desc_lower for k in ['composer', 'music', 'soundtrack', 'singer']):
                            dept = 'Music'
                            role = 'Music Composer'

                        existing = CastMember.objects.filter(name__iexact=clean_name).first()
                        item = {
                            'name': clean_name,
                            'raw_title': title,
                            'description': desc or f"{role} ({dept})",
                            'avatar_url': thumb or (existing.avatar.url if existing and existing.avatar else ''),
                            'suggested_department': dept,
                            'suggested_role': role,
                            'country': existing.country if existing and existing.country else country_name,
                            'country_flag': country_flag,
                            'is_in_database': existing is not None,
                            'cast_id': existing.id if existing else None,
                        }
                        cache.set(term_key, item, 86400)
                        results.append(item)
                        break
                except Exception as inner_e:
                    logger.debug(f"Preset single fetch error for {term}: {inner_e}")
        else:
            if len(query) < 2:
                return JsonResponse({'success': True, 'results': []})

            api_url = (
                f"https://en.wikipedia.org/w/api.php?action=query&format=json&prop=pageimages|extracts|description"
                f"&generator=prefixsearch&gpssearch={urllib.parse.quote(query)}&gpslimit=16&pithumbsize=250"
                f"&exintro=1&explaintext=1&exsentences=1"
            )

            req = urllib.request.Request(api_url, headers=user_agent_header)
            with urllib.request.urlopen(req, timeout=6) as response:
                raw = response.read().decode('utf-8')
                data = json.loads(raw)

            pages = data.get('query', {}).get('pages', {})

            for pid, page in sorted(pages.items(), key=lambda x: x[1].get('index', 99)):
                title = page.get('title', '')
                desc = page.get('description', '') or ''
                extract = page.get('extract', '') or ''
                thumb = page.get('thumbnail', {}).get('source', '')

                desc_lower = (desc + " " + extract).lower()
                title_lower = title.lower()

                # Filter out disambiguations, non-person pages, campaigns, elections
                if any(bad in desc_lower for bad in ['referred to by the same term', 'disambiguation', 'may refer to', 'studio album', 'filmography', 'discography', 'single by', 'book by', 'song by']):
                    continue
                if any(bad in title_lower for bad in ['campaign', 'election', 'filmography', 'discography', 'productions', "'s interpretation of the odyssey", 'list of', 'awards', 'controversy', 'presidential', 'cabinet of', 'administration', 'scandal']):
                    continue

                clean_name = re.sub(r'\s*\([^)]*\)', '', title).strip()
                if not clean_name:
                    continue

                # Fallback to multi-tier celebrity image (Wikidata P18, Wikipedia photos, Commons)
                if not thumb:
                    thumb = fetch_celebrity_image(clean_name, page_title=title)

                country_name, country_flag = extract_country(desc + " " + extract)

                department = 'Cast'
                role = 'Actor'

                if any(k in desc_lower for k in ['actress', 'heroine']):
                    department = 'Cast'
                    role = 'Lead Actress'
                elif any(k in desc_lower for k in ['comedian', 'comedy', 'comic', 'stand-up']):
                    department = 'Cast'
                    role = 'Comedian / Performer'
                elif any(k in desc_lower for k in ['supporting actor', 'character actor', 'side artist', 'side actor', 'villain', 'antagonist']):
                    department = 'Cast'
                    role = 'Supporting / Character Actor'
                elif any(k in desc_lower for k in ['actor', 'starring']):
                    department = 'Cast'
                    role = 'Lead Actor' if any(k in desc_lower for k in ['lead', 'star', 'starring']) else 'Actor'
                elif any(k in desc_lower for k in ['director', 'filmmaker', 'directed', 'directing']):
                    department = 'Directing'
                    role = 'Director'
                elif any(k in desc_lower for k in ['composer', 'music', 'singer', 'soundtrack', 'playback']):
                    department = 'Music'
                    role = 'Music Composer'
                elif any(k in desc_lower for k in ['writer', 'screenplay', 'screenwriter', 'author']):
                    department = 'Writing'
                    role = 'Screenplay Writer'
                elif any(k in desc_lower for k in ['producer', 'produced']):
                    department = 'Production'
                    role = 'Producer'

                existing = CastMember.objects.filter(name__iexact=clean_name).first()

                results.append({
                    'name': clean_name,
                    'raw_title': title,
                    'description': desc or (extract[:90] + '...' if extract else f"{role} ({department})"),
                    'avatar_url': thumb or (existing.avatar.url if existing and existing.avatar else ''),
                    'suggested_department': department,
                    'suggested_role': role,
                    'country': existing.country if existing and existing.country else country_name,
                    'country_flag': country_flag,
                    'is_in_database': existing is not None,
                    'cast_id': existing.id if existing else None,
                })

        # Optional country filter: prioritize or filter by requested country
        if country_filter:
            matched = [r for r in results if (r.get('country') or '').lower() == country_filter]
            unmatched = [r for r in results if (r.get('country') or '').lower() != country_filter]
            results = matched + unmatched

        # Sorting: by country, name, etc.
        if sort_param == 'country':
            results.sort(key=lambda x: ((x.get('country') or 'ZZZ').lower(), x.get('name', '').lower()))
        elif sort_param == 'name_desc':
            results.sort(key=lambda x: x.get('name', '').lower(), reverse=True)
        elif sort_param in ['name', 'name_asc']:
            results.sort(key=lambda x: x.get('name', '').lower())

        cache.set(cache_key, results, 7200)
        return JsonResponse({'success': True, 'results': results})

    except Exception as e:
        logger.warning(f"Celebrity search failed: {e}")
        return JsonResponse({'success': False, 'error': str(e), 'results': []})


@staff_required(perm='movies.add_castmember')
def api_add_cast(request):
    """Inline AJAX creation or update of a cast/crew member with role synchronization."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'POST required'}, status=405)

    cast_id = request.POST.get('cast_id')
    name = request.POST.get('name', '').strip()
    role = request.POST.get('role', 'Lead Actor').strip()
    department = request.POST.get('department', 'Cast').strip()
    character_name = request.POST.get('character_name', '').strip()
    country = request.POST.get('country', '').strip()
    bio = request.POST.get('bio', '').strip()
    avatar = request.FILES.get('avatar')
    image_url = request.POST.get('image_url', '').strip()

    if not name and not cast_id:
        return JsonResponse({'success': False, 'error': 'Cast name cannot be empty'}, status=400)

    if not country and bio:
        inferred, _ = extract_country(bio)
        if inferred and inferred != 'Global':
            country = inferred

    # Check for existing cast member by ID or exact name
    cast = None
    if cast_id:
        cast = CastMember.objects.filter(id=cast_id).first()
    if not cast and name:
        cast = CastMember.objects.filter(name__iexact=name).first()

    if cast:
        # Update existing record
        if name:
            cast.name = name
        cast.department = department
        cast.role = role
        if character_name is not None:
            cast.character_name = character_name
        if country:
            cast.country = country
        if bio:
            cast.bio = bio
        if avatar:
            cast.avatar = avatar
        cast.save()
    else:
        cast = CastMember.objects.create(
            name=name,
            role=role,
            department=department,
            character_name=character_name,
            country=country or 'Global',
            bio=bio,
            avatar=avatar
        )

    # Download from web image URL if avatar is not yet set
    if not cast.avatar and image_url:
        try:
            download_and_attach_cast_avatar(cast, image_url, raise_exception=True)
        except (SSRFSecurityError, ImageValidationError) as se:
            msg = se.messages[0] if hasattr(se, 'messages') and se.messages else str(se)
            logger.warning(f"Image download rejected by security policy for {cast.name}: {msg}")
            return JsonResponse({'success': False, 'error': f"Security violation: {msg}"}, status=400)
        except Exception as e:
            logger.warning(f"Failed to fetch image from {image_url}: {e}")

    return JsonResponse({
        'success': True,
        'id': cast.id,
        'name': cast.name,
        'role': cast.role,
        'department': cast.department,
        'character_name': cast.character_name,
        'country': cast.country,
        'avatar_url': cast.avatar.url if cast.avatar else None,
        'bio': cast.bio,
        'movie_count': cast.movies.count(),
    })


# ==============================================================================
# PHASE 1: STANDARDIZED NAVIGATION & PENDING FEATURE STATUS VIEWS
# ==============================================================================

PENDING_ADMIN_MODULES = {
    'bookings': {
        'title': 'Bookings Management & Operations',
        'category': 'Booking Operations',
        'phase': 'Phase 4',
        'badge': 'Phase 4 Milestone',
        'icon': 'fa-ticket',
        'description': 'Centralized booking management hub with search by booking reference, customer email, movie, and theater.',
        'deliverables': [
            'Search & filtering by reference, customer, show date, and status',
            'Full booking detail drawer: seat allocations, payment linkage, and cancellation notes',
            'Live QR code verification and HMAC token authentication',
            'On-demand PDF ticket rendering & delivery status audit'
        ]
    },
    'payments': {
        'title': 'Payments & Gateway Reconciliation',
        'category': 'Booking Operations',
        'phase': 'Phase 4',
        'badge': 'Phase 4 Milestone',
        'icon': 'fa-credit-card',
        'description': 'Razorpay payment transaction ledger, webhook audit telemetry, and provider-confirmed refund processing.',
        'deliverables': [
            'Complete Razorpay payment and order ID ledger with currency and status',
            'Webhook event inspection and duplicate event idempotency log',
            'Provider-confirmed refund tracking with strict API verification',
            'Financial reconciliation and discrepancy detection'
        ]
    },
    'customers': {
        'title': 'Customer Intelligence & Profiles',
        'category': 'Booking Operations',
        'phase': 'Phase 5',
        'badge': 'Phase 5 Milestone',
        'icon': 'fa-user-group',
        'description': 'Registered cinema customers hub, lifetime value metrics, booking history, and account moderation.',
        'deliverables': [
            'Customer directory searchable by username, name, email, and phone',
            'Unified profile view with lifetime spend and booking history',
            'Review history and verified viewer status verification',
            'Account activation/deactivation controls with role permissions'
        ]
    },
    'analytics': {
        'title': 'Business Intelligence & Analytics',
        'category': 'Business Intelligence',
        'phase': 'Phase 6',
        'badge': 'Phase 6 Milestone',
        'icon': 'fa-chart-pie',
        'description': 'Executive business analytics with revenue velocity, occupancy trends, peak hours, and movie performance.',
        'deliverables': [
            'Multi-interval revenue and booking trend curves',
            'Theater and screen seat occupancy percentage metrics',
            'Peak booking hour heatmaps and demand distribution',
            'User acquisition velocity and conversion funnels'
        ]
    },
    'reports': {
        'title': 'Reports & Data Exports Hub',
        'category': 'Business Intelligence',
        'phase': 'Phase 6',
        'badge': 'Phase 6 Milestone',
        'icon': 'fa-file-arrow-down',
        'description': 'Data extraction suite with streaming CSV downloads for finance, operations, and compliance.',
        'deliverables': [
            'Revenue and transaction ledger CSV exports',
            'Booking fulfillment and seat utilization reports',
            'Movie performance and screen efficiency audits',
            'Formula-injection mitigated CSV generation'
        ]
    },
    'activity_logs': {
        'title': 'Admin Activity & Security Audit Log',
        'category': 'Administration & System',
        'phase': 'Phase 7',
        'badge': 'Phase 7 Milestone',
        'icon': 'fa-clock-rotate-left',
        'description': 'Immutable administrative audit trail recording all staff actions across movies, schedules, and pricing.',
        'deliverables': [
            'Event recording for movie creation, updates, archival, and deletions',
            'Staff user identification, client IP logging, and timestamping',
            'Change diff snapshots for theater and schedule modifications',
            'Filterable audit viewer with search and pagination'
        ]
    },
    'settings': {
        'title': 'System Settings & Operational Health',
        'category': 'Administration & System',
        'phase': 'Phase 7',
        'badge': 'Phase 7 Milestone',
        'icon': 'fa-sliders',
        'description': 'Runtime infrastructure telemetry, daemon monitoring, and system configuration without secret leakage.',
        'deliverables': [
            'Live Celery worker status and task queue inspection',
            'Redis cache & message broker latency telemetry',
            'Brevo SMTP connectivity testing with credential masking',
            'Global booking hold timeout and seat reservation TTL configuration'
        ]
    },
}


def render_pending_feature(request, module_key):
    feature = PENDING_ADMIN_MODULES.get(module_key)
    if not feature:
        raise Http404("Admin feature not found.")
    context = {
        'feature': feature,
        **get_admin_nav_context(active_nav=module_key),
    }
    return render(request, 'movies/admin/pending_feature.html', context)


@staff_required(perm='movies.view_booking')
def admin_bookings_view(request):
    """
    Centralized Cinema Bookings & Operations Management.
    Displays exhaustive table of every booking:
    - User details: Username, Email ID
    - Theatrical screening: Movie name, Theater location & city, Show date and timing
    - Seats: Seat count, individual seat labels (e.g. B2, B3, B4)
    - Financial: Payment amount, Gateway/Method selected, Transaction ID
    - Status: Booked / Confirmed, Cancelled, Refunded
    - Search, status filtering, and PDF ticket actions.
    """
    status_filter = request.GET.get('status', 'all').strip().lower()
    search_query = request.GET.get('q', '').strip()

    bookings_qs = Booking.objects.select_related(
        'user', 'movie', 'theater', 'seat', 'payment', 'reservation'
    ).order_by('-booked_at')

    if search_query:
        bookings_qs = bookings_qs.filter(
            Q(booking_reference__icontains=search_query) |
            Q(user__username__icontains=search_query) |
            Q(user__email__icontains=search_query) |
            Q(movie__name__icontains=search_query) |
            Q(theater__name__icontains=search_query) |
            Q(theater__city__icontains=search_query) |
            Q(payment__gateway_payment_id__icontains=search_query)
        )

    grouped_bookings = {}
    for b in bookings_qs:
        ref = b.booking_reference or f"ID-{b.id}"
        if ref not in grouped_bookings:
            payment = b.payment
            is_cancelled = (b.status == Booking.STATUS_CANCELLED)
            is_refunded = bool(payment and (
                payment.status in [PaymentTransaction.STATUS_REFUNDED, PaymentTransaction.STATUS_REFUND_PENDING]
                or payment.refund_id
            ))

            if is_refunded:
                display_status = 'REFUNDED'
                status_label = 'Refunded'
                badge_class = 'bms-badge-amber'
            elif is_cancelled:
                display_status = 'CANCELLED'
                status_label = 'Cancelled'
                badge_class = 'bms-badge-crimson'
            else:
                display_status = 'BOOKED'
                status_label = 'Booked'
                badge_class = 'bms-badge-green'

            gateway_display = 'Razorpay (Card/UPI/NetBanking)'
            if payment and payment.gateway:
                gateway_display = f"{payment.gateway} Gateway"

            tx_id = 'N/A'
            if payment:
                tx_id = payment.gateway_payment_id or str(payment.id)

            theater_loc = f"{b.theater.name}, {b.theater.city}" if b.theater else 'N/A'
            if b.theater and b.theater.area:
                theater_loc = f"{b.theater.name} ({b.theater.area}), {b.theater.city}"

            grouped_bookings[ref] = {
                'id': b.id,
                'booking_reference': ref,
                'user': b.user,
                'username': b.user.username if b.user else 'Guest',
                'email': b.user.email if b.user else 'N/A',
                'movie': b.movie,
                'movie_name': b.movie.name if b.movie else 'Unknown Movie',
                'movie_image': b.movie.image.url if (b.movie and b.movie.image) else '',
                'theater': b.theater,
                'theater_name': b.theater.name if b.theater else 'N/A',
                'theater_location': theater_loc,
                'theater_city': b.theater.city if b.theater else '',
                'show_time': b.theater.time if b.theater else None,
                'seats': [],
                'seat_count': 0,
                'amount': payment.amount if payment else Decimal('0.00'),
                'payment': payment,
                'payment_option': gateway_display,
                'transaction_id': tx_id,
                'status': display_status,
                'status_label': status_label,
                'badge_class': badge_class,
                'booked_at': b.booked_at,
            }

        seat_name = b.seat.seat_number if b.seat else f"Seat {b.id}"
        if seat_name not in grouped_bookings[ref]['seats']:
            grouped_bookings[ref]['seats'].append(seat_name)

    booking_list = []
    total_booked_count = 0
    total_cancelled_count = 0
    total_refunded_count = 0
    total_revenue_paid = Decimal('0.00')

    for order in grouped_bookings.values():
        order['seat_count'] = len(order['seats'])
        order['seats_display'] = ", ".join(sorted(order['seats']))

        if order['status'] == 'BOOKED':
            total_booked_count += 1
            total_revenue_paid += Decimal(str(order['amount']))
        elif order['status'] == 'CANCELLED':
            total_cancelled_count += 1
        elif order['status'] == 'REFUNDED':
            total_refunded_count += 1

        if status_filter == 'booked' and order['status'] != 'BOOKED':
            continue
        elif status_filter == 'cancelled' and order['status'] != 'CANCELLED':
            continue
        elif status_filter == 'refunded' and order['status'] != 'REFUNDED':
            continue

        booking_list.append(order)

    context = {
        'bookings': booking_list,
        'total_orders': len(grouped_bookings),
        'displayed_count': len(booking_list),
        'total_booked_count': total_booked_count,
        'total_cancelled_count': total_cancelled_count,
        'total_refunded_count': total_refunded_count,
        'total_revenue_paid': total_revenue_paid,
        'status_filter': status_filter,
        'search_query': search_query,
        **get_admin_nav_context(active_nav='bookings'),
    }
    return render(request, 'movies/admin/bookings_list.html', context)


# Backward-compatible alias for existing imports / urlconfs
admin_bookings_pending_view = admin_bookings_view


@staff_required(perm='movies.view_paymenttransaction')
@staff_required(perm='movies.view_booking')
def admin_payments_view(request):
    """
    Real-Time Payments & Gateway Reconciliation Portal.
    Provides live financial ledger, refund processing, failed transaction diagnostics, and CSV export.
    """
    tab = request.GET.get('tab', 'all').lower()
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip().upper()
    gateway_filter = request.GET.get('gateway', '').strip().upper()

    qs = (
        PaymentTransaction.objects
        .select_related('user', 'reservation__theater__movie', 'reservation__theater')
        .prefetch_related('bookings__seat')
        .order_by('-created_at')
    )

    # Tab separation
    if tab == 'refunds':
        qs = qs.filter(
            Q(status__in=[PaymentTransaction.STATUS_REFUNDED, PaymentTransaction.STATUS_REFUND_PENDING]) |
            Q(refund_id__isnull=False) |
            Q(refund_amount__gt=0)
        )
    elif tab == 'failed':
        qs = qs.filter(
            status__in=[PaymentTransaction.STATUS_FAILED, PaymentTransaction.STATUS_CANCELLED]
        )

    # Status filter
    if status_filter:
        qs = qs.filter(status=status_filter)

    # Gateway filter
    if gateway_filter:
        qs = qs.filter(gateway=gateway_filter)

    # Search keyword
    if q:
        uuid_val = None
        try:
            uuid_val = uuid.UUID(q)
        except ValueError:
            pass

        filter_q = (
            Q(user__username__icontains=q) |
            Q(user__email__icontains=q) |
            Q(gateway_payment_id__icontains=q) |
            Q(gateway_order_id__icontains=q) |
            Q(refund_id__icontains=q) |
            Q(reservation__theater__movie__name__icontains=q) |
            Q(reservation__theater__name__icontains=q) |
            Q(bookings__booking_reference__icontains=q)
        )
        if uuid_val:
            filter_q |= Q(id=uuid_val)

        qs = qs.filter(filter_q).distinct()

    # Calculate real-time financial metrics across all ledger records
    all_txns = PaymentTransaction.objects.all()
    gross_collections = all_txns.filter(status=PaymentTransaction.STATUS_PAID).aggregate(s=Sum('amount'))['s'] or Decimal('0.00')
    total_refunds = all_txns.filter(
        Q(status=PaymentTransaction.STATUS_REFUNDED) | Q(refund_amount__gt=0)
    ).aggregate(s=Sum('refund_amount'))['s'] or Decimal('0.00')
    if not total_refunds:
        total_refunds = all_txns.filter(status=PaymentTransaction.STATUS_REFUNDED).aggregate(s=Sum('amount'))['s'] or Decimal('0.00')
    net_revenue = gross_collections - total_refunds

    paid_count = all_txns.filter(status=PaymentTransaction.STATUS_PAID).count()
    failed_count = all_txns.filter(status__in=[PaymentTransaction.STATUS_FAILED, PaymentTransaction.STATUS_CANCELLED]).count()
    refund_count = all_txns.filter(
        Q(status__in=[PaymentTransaction.STATUS_REFUNDED, PaymentTransaction.STATUS_REFUND_PENDING]) | Q(refund_id__isnull=False)
    ).count()
    pending_count = all_txns.filter(status=PaymentTransaction.STATUS_PENDING).count()
    pending_amount = all_txns.filter(status=PaymentTransaction.STATUS_PENDING).aggregate(s=Sum('amount'))['s'] or Decimal('0.00')

    total_attempts = paid_count + failed_count
    gateway_success_rate = round((paid_count / total_attempts * 100), 1) if total_attempts > 0 else 100.0

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    # Decorate page objects with helper properties
    transactions = []
    for p in page_obj:
        first_b = p.bookings.first()
        seats_list = [b.seat.seat_number for b in p.bookings.all() if b.seat]
        movie_name = None
        theater_name = None
        theater_city = None
        show_time = None

        if p.reservation and p.reservation.theater:
            th = p.reservation.theater
            theater_name = th.name
            theater_city = th.city
            show_time = th.time
            if th.movie:
                movie_name = th.movie.name

        if not movie_name and first_b and first_b.movie:
            movie_name = first_b.movie.name
        if not theater_name and first_b and first_b.theater:
            theater_name = first_b.theater.name
            theater_city = first_b.theater.city
            show_time = first_b.theater.time

        transactions.append({
            'raw': p,
            'id': str(p.id),
            'user': p.user,
            'amount': p.amount,
            'currency': p.currency,
            'status': p.status,
            'gateway': p.gateway,
            'gateway_payment_id': p.gateway_payment_id or '—',
            'gateway_order_id': p.gateway_order_id or '—',
            'failure_reason': p.failure_reason or '',
            'refund_id': p.refund_id or '—',
            'refund_amount': p.refund_amount,
            'created_at': p.created_at,
            'verified_at': p.verified_at,
            'movie_name': movie_name or 'General Screening',
            'theater_name': theater_name or 'Multiplex',
            'theater_city': theater_city or 'Mumbai',
            'show_time': show_time,
            'booking_reference': first_b.booking_reference if first_b else 'N/A',
            'seat_count': len(seats_list),
            'seats_display': ', '.join(seats_list) if seats_list else 'Unassigned',
            'can_refund': p.status == PaymentTransaction.STATUS_PAID,
        })

    context = {
        **get_admin_nav_context(active_nav='booking_payments'),
        'transactions': transactions,
        'page_obj': page_obj,
        'active_tab': tab,
        'search_query': q,
        'selected_status': status_filter,
        'selected_gateway': gateway_filter,
        'metrics': {
            'gross_collections': gross_collections,
            'net_revenue': net_revenue,
            'total_refunds': total_refunds,
            'paid_count': paid_count,
            'refund_count': refund_count,
            'failed_count': failed_count,
            'pending_count': pending_count,
            'pending_amount': pending_amount,
            'gateway_success_rate': gateway_success_rate,
        }
    }
    return render(request, 'movies/admin/payments_list.html', context)


# Backward compatibility alias
admin_payments_pending_view = admin_payments_view


@staff_required(perm='movies.change_booking')
def admin_process_refund(request, payment_id):
    """
    Staff-initiated refund action for paid transactions.
    Reverses the transaction, calls Razorpay refund API, and cancels linked bookings and seat holds.
    """
    payment = get_object_or_404(PaymentTransaction, id=payment_id)
    if payment.status != PaymentTransaction.STATUS_PAID:
        messages.error(request, f"Only PAID transactions can be refunded. Transaction status is currently: {payment.status}.")
        return redirect(request.META.get('HTTP_REFERER') or reverse('admin_payments'))

    reason = request.POST.get('reason', '').strip() if request.method == 'POST' else ''
    if not reason:
        reason = f"Refund issued by admin @{request.user.username} via Payments Console"

    try:
        refund_payment_and_cancel_booking(payment, reason=reason)
        messages.success(request, f"Refund of ₹{payment.amount} for payment {payment.id} has been processed successfully. Associated seats released.")
    except Exception as e:
        logger.error(f"Error processing refund for payment {payment_id}: {e}", exc_info=True)
        messages.error(request, f"Failed to process refund: {str(e)}")

    return redirect(f"{reverse('admin_payments')}?tab=refunds")


@staff_required(perm='movies.view_booking')
def admin_payments_export_csv(request):
    """Generates downloadable CSV ledger of all payment transactions for finance & accounting."""
    response = HttpResponse(content_type='text/csv')
    filename = f"bookmyseat_payments_ledger_{timezone.now().strftime('%Y%m%d_%H%M%S')}.csv"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    writer = csv.writer(response)
    writer.writerow([
        'Transaction ID', 'Gateway Payment ID', 'Gateway Order ID',
        'Customer Username', 'Customer Email', 'Movie Name', 'Theater',
        'Booking Reference', 'Seats', 'Gross Amount (INR)', 'Status',
        'Gateway', 'Refund ID', 'Refund Amount (INR)',
        'Created Timestamp', 'Verified Timestamp', 'Failure Reason'
    ])

    qs = (
        PaymentTransaction.objects
        .select_related('user', 'reservation__theater__movie', 'reservation__theater')
        .prefetch_related('bookings__seat')
        .order_by('-created_at')
    )

    for p in qs:
        first_b = p.bookings.first()
        seats_list = [b.seat.seat_number for b in p.bookings.all() if b.seat]
        movie_name = ''
        theater_name = ''
        if p.reservation and p.reservation.theater:
            th = p.reservation.theater
            theater_name = f"{th.name} ({th.city})"
            if th.movie:
                movie_name = th.movie.name
        if not movie_name and first_b and first_b.movie:
            movie_name = first_b.movie.name

        writer.writerow([
            str(p.id),
            p.gateway_payment_id or '',
            p.gateway_order_id or '',
            p.user.username,
            p.user.email,
            movie_name,
            theater_name,
            first_b.booking_reference if first_b else '',
            ', '.join(seats_list),
            f"{p.amount:.2f}",
            p.status,
            p.gateway,
            p.refund_id or '',
            f"{p.refund_amount:.2f}" if p.refund_amount else '0.00',
            p.created_at.strftime('%Y-%m-%d %H:%M:%S') if p.created_at else '',
            p.verified_at.strftime('%Y-%m-%d %H:%M:%S') if p.verified_at else '',
            p.failure_reason or ''
        ])

    return response


@staff_required(perm='auth.view_user')
def admin_customers_view(request):
    """
    Real-Time Customer Intelligence & Profiles Hub.
    Lists registered users, booking counts, registration dates, last active status, and ticket email delivery status.
    """
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()

    users_qs = User.objects.annotate(
        total_tickets=Count('bookings', distinct=True),
        total_orders=Count('bookings__booking_reference', distinct=True)
    ).order_by('-date_joined')

    if q:
        users_qs = users_qs.filter(
            Q(username__icontains=q) |
            Q(first_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(email__icontains=q)
        )

    if status_filter == 'active':
        users_qs = users_qs.filter(is_active=True)
    elif status_filter == 'blocked':
        users_qs = users_qs.filter(is_active=False)
    elif status_filter == 'has_bookings':
        users_qs = users_qs.filter(total_tickets__gt=0)
    elif status_filter == 'no_bookings':
        users_qs = users_qs.filter(total_tickets=0)

    # Real-time summary metrics
    total_customers_count = User.objects.count()
    active_patrons_count = User.objects.filter(bookings__isnull=False).distinct().count()
    total_tickets_booked = Booking.objects.count()
    total_emails_sent = TicketDeliveryLog.objects.filter(status=TicketDeliveryLog.STATUS_SENT).count()

    paginator = Paginator(users_qs, 20)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    # Decorate users on current page with ticket mailed status and details
    customer_rows = []
    for u in page_obj:
        refs = list(u.bookings.values_list('booking_reference', flat=True).distinct())
        if not refs:
            mail_status = 'NO_TICKETS'
            mail_label = 'No Tickets'
            mail_badge = 'bms-badge-neutral'
        else:
            delivery_logs = TicketDeliveryLog.objects.filter(booking_reference__in=refs)
            if delivery_logs.filter(status=TicketDeliveryLog.STATUS_FAILED).exists():
                mail_status = 'FAILED'
                mail_label = 'Delivery Failed'
                mail_badge = 'bms-badge-crimson'
            elif delivery_logs.filter(status=TicketDeliveryLog.STATUS_PENDING).exists():
                mail_status = 'PENDING'
                mail_label = 'Pending Delivery'
                mail_badge = 'bg-warning text-dark'
            elif delivery_logs.filter(status=TicketDeliveryLog.STATUS_SENT).exists():
                mail_status = 'MAILED'
                mail_label = 'Mailed'
                mail_badge = 'bms-badge-green'
            else:
                mail_status = 'MAILED'
                mail_label = 'Mailed'
                mail_badge = 'bms-badge-green'

        full_name = u.get_full_name().strip()
        if not full_name:
            full_name = f"{u.first_name} {u.last_name}".strip() or "—"

        customer_rows.append({
            'user': u,
            'id': u.id,
            'username': u.username,
            'full_name': full_name,
            'email': u.email or '—',
            'ticket_count': u.total_tickets,
            'order_count': u.total_orders,
            'date_joined': u.date_joined,
            'last_login': u.last_login,
            'is_active': u.is_active,
            'is_staff': u.is_staff,
            'mail_status': mail_status,
            'mail_label': mail_label,
            'mail_badge': mail_badge,
        })

    context = {
        **get_admin_nav_context(active_nav='customer_intelligence'),
        'customers': customer_rows,
        'page_obj': page_obj,
        'search_query': q,
        'selected_status': status_filter,
        'metrics': {
            'total_customers': total_customers_count,
            'active_patrons': active_patrons_count,
            'total_tickets_booked': total_tickets_booked,
            'total_emails_sent': total_emails_sent,
        }
    }
    return render(request, 'movies/admin/customers_list.html', context)


# Backward compatibility alias
admin_customers_pending_view = admin_customers_view


@staff_required(perm='auth.view_user')
def admin_customer_detail_view(request, user_id):
    """
    Dedicated Customer Profile & Bookings Page.
    Renders user profile summary, mini ticket cards with pop hover animation,
    active/expired status badges, and expandable proper-format detailed cinema passes.
    """
    customer = get_object_or_404(User, id=user_id)
    now = timezone.now()

    # Fetch all bookings for this user
    bookings_qs = (
        customer.bookings
        .select_related('movie', 'theater', 'theater__movie', 'seat', 'payment', 'reservation')
        .order_by('-booked_at')
    )

    # Group bookings by booking_reference (or booking ID if ref is missing)
    orders_map = defaultdict(list)
    for b in bookings_qs:
        ref = b.booking_reference or str(b.id)
        orders_map[ref].append(b)

    orders_list = []
    total_spend = Decimal('0.00')
    seen_payments = set()

    for ref, b_list in orders_map.items():
        first = b_list[0]
        seats = [b.seat.seat_number for b in b_list if b.seat]
        show_time = first.theater.time if first.theater else None

        # Compute status
        is_cancelled = all(b.status == Booking.STATUS_CANCELLED for b in b_list)
        is_partially_cancelled = any(b.status == Booking.STATUS_CANCELLED for b in b_list) and not is_cancelled

        if is_cancelled:
            mini_status = 'CANCELLED'
            mini_status_badge = 'bms-badge-crimson'
            detailed_status_title = 'CANCELLED PASS'
            detailed_status_badge = 'bms-badge-crimson'
            is_active = False
            is_expired = False
        elif show_time and show_time < now:
            is_expired = True
            is_active = False
            mini_status = 'EXPIRED'
            mini_status_badge = 'bg-secondary text-light'
            detailed_status_title = 'EXPIRED PASS'
            detailed_status_badge = 'bg-secondary text-light'
        else:
            is_active = True
            is_expired = False
            mini_status = 'ACTIVE'
            mini_status_badge = 'bms-badge-green'
            detailed_status_title = 'ACTIVE PASS'
            detailed_status_badge = 'bms-badge-green'

        # Payment & Amount calculation
        payment = first.payment
        order_amount = payment.amount if payment else Decimal('0.00')
        if payment and payment.id not in seen_payments:
            seen_payments.add(payment.id)
            if payment.status == PaymentTransaction.STATUS_PAID:
                total_spend += payment.amount

        # Email delivery log check
        delivery_log = TicketDeliveryLog.objects.filter(booking_reference=ref).order_by('-created_at').first()
        if delivery_log:
            if delivery_log.status == TicketDeliveryLog.STATUS_SENT:
                delivery_status = f"Mailed to {delivery_log.recipient_email}"
                delivery_badge = "bms-badge-green"
            elif delivery_log.status == TicketDeliveryLog.STATUS_FAILED:
                delivery_status = "Delivery Failed"
                delivery_badge = "bms-badge-crimson"
            else:
                delivery_status = "Delivery Pending"
                delivery_badge = "bg-warning text-dark"
        else:
            delivery_status = f"Emailed to {customer.email}" if customer.email else "Mailed"
            delivery_badge = "bms-badge-green"

        # Poster image URL
        poster_url = None
        if first.movie:
            if getattr(first.movie, 'image', None):
                try:
                    poster_url = first.movie.image.url
                except Exception:
                    poster_url = None
            elif getattr(first.movie, 'banner_image', None):
                try:
                    poster_url = first.movie.banner_image.url
                except Exception:
                    poster_url = None

        orders_list.append({
            'booking_reference': ref,
            'first_booking_id': first.id,
            'movie': first.movie,
            'movie_name': first.movie.name if first.movie else 'General Screening',
            'poster_url': poster_url,
            'theater': first.theater,
            'theater_name': first.theater.name if first.theater else 'Multiplex',
            'theater_city': first.theater.city if first.theater else 'Mumbai',
            'show_time': show_time,
            'seats': seats,
            'seat_count': len(seats),
            'seats_display': ', '.join(seats) if seats else 'General',
            'booked_at': first.booked_at,
            'amount': order_amount,
            'payment': payment,
            'payment_id': payment.gateway_payment_id if payment and payment.gateway_payment_id else (str(payment.id)[:18] if payment else 'N/A'),
            'mini_status': mini_status,
            'mini_status_badge': mini_status_badge,
            'detailed_status_title': detailed_status_title,
            'detailed_status_badge': detailed_status_badge,
            'is_active': is_active,
            'is_expired': is_expired,
            'is_cancelled': is_cancelled,
            'delivery_status': delivery_status,
            'delivery_badge': delivery_badge,
            'ticket_token': first.ticket_token or f"BMS-SEC-{first.id}",
        })

    full_name = customer.get_full_name().strip()
    if not full_name:
        full_name = f"{customer.first_name} {customer.last_name}".strip() or "—"

    context = {
        **get_admin_nav_context(active_nav='customer_intelligence'),
        'customer': customer,
        'full_name': full_name,
        'orders': orders_list,
        'total_orders_count': len(orders_list),
        'total_tickets_count': bookings_qs.count(),
        'total_spend': total_spend,
    }
    return render(request, 'movies/admin/customer_detail.html', context)


@staff_required
def admin_analytics_pending_view(request):
    """Analytics page removed; redirects to admin dashboard."""
    return redirect('admin_dashboard')


@staff_required
def admin_reports_pending_view(request):
    """Reports page removed; redirects to admin dashboard."""
    return redirect('admin_dashboard')


@staff_required
def admin_activity_logs_pending_view(request):
    """Activity logs page removed; redirects to admin dashboard."""
    return redirect('admin_dashboard')


@staff_required
def admin_settings_pending_view(request):
    """System health & config page removed; redirects to admin dashboard."""
    return redirect('admin_dashboard')


