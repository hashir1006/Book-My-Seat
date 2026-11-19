import csv
from datetime import datetime, time, timedelta
from decimal import Decimal
from django.conf import settings
from django.contrib.auth.models import User
from django.db.models import Count, Sum, Avg, Q, F, Subquery, OuterRef, DecimalField
from django.db.models.functions import TruncDate, TruncWeek, TruncMonth, TruncYear, ExtractHour
from django.http import HttpResponse, StreamingHttpResponse
from django.utils import timezone
from .models import Movie, Theater, ShowSeat, Booking, PaymentTransaction


def escape_csv_formula(val):
    """
    Prevent CSV Formula Injection (CWE-1236).
    If a text cell begins with =, +, -, @, \t, or \r, prefix with a single quote.
    """
    if val is None:
        return ""
    str_val = str(val)
    if str_val and str_val[0] in ('=', '+', '-', '@', '\t', '\r'):
        return f"'{str_val}"
    return str_val


def parse_date_range(start_str, end_str):
    """
    Parses and validates start and end date strings (YYYY-MM-DD).
    Returns (start_datetime, end_datetime, start_date, end_date, error_message).
    End date is normalized to 23:59:59.999999 local time for inclusive filtering.
    """
    today = timezone.localdate()
    default_start = today - timedelta(days=30)
    default_end = today

    start_date = default_start
    end_date = default_end
    error = None

    if start_str:
        try:
            start_date = datetime.strptime(start_str.strip(), '%Y-%m-%d').date()
        except ValueError:
            error = f"Invalid start date format '{start_str}'. Expected YYYY-MM-DD."
            start_date = default_start

    if end_str:
        try:
            end_date = datetime.strptime(end_str.strip(), '%Y-%m-%d').date()
        except ValueError:
            error = f"Invalid end date format '{end_str}'. Expected YYYY-MM-DD."
            end_date = default_end

    if start_date > end_date:
        error = f"Start date ({start_date}) cannot be later than end date ({end_date}). Dates have been adjusted."
        start_date, end_date = end_date, start_date

    current_tz = timezone.get_current_timezone()
    start_datetime = timezone.make_aware(datetime.combine(start_date, time.min), current_tz)
    end_datetime = timezone.make_aware(datetime.combine(end_date, time.max), current_tz)

    return start_datetime, end_datetime, start_date, end_date, error


def get_admin_dashboard_metrics(start_datetime, end_datetime):
    """
    Computes core financial, booking, and user KPIs strictly from persisted DB records.
    """
    # 1. Financial Collections (Only PAID transactions in the interval)
    # 1. Gross Collections / Successful Payments (all verified payments: PAID or REFUNDED)
    paid_tx_qs = PaymentTransaction.objects.filter(
        status__in=[PaymentTransaction.STATUS_PAID, PaymentTransaction.STATUS_REFUNDED]
    ).filter(
        Q(verified_at__range=(start_datetime, end_datetime)) |
        Q(verified_at__isnull=True, created_at__range=(start_datetime, end_datetime))
    )
    gross_revenue = paid_tx_qs.aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

    # 2. Completed Refunds (Only verified refunds with refund_id in interval)
    refund_tx_qs = PaymentTransaction.objects.filter(
        status=PaymentTransaction.STATUS_REFUNDED,
        refund_id__isnull=False,
        updated_at__range=(start_datetime, end_datetime)
    )
    completed_refunds = refund_tx_qs.aggregate(total=Sum('refund_amount'))['total'] or Decimal('0.00')
    completed_refunds_count = refund_tx_qs.count()

    # 3. Net Revenue
    net_revenue = gross_revenue - completed_refunds

    # 4. Bookings Breakdown
    confirmed_tickets = Booking.objects.filter(
        status=Booking.STATUS_CONFIRMED,
        booked_at__range=(start_datetime, end_datetime)
    ).count()

    # Distinct booking reference orders
    confirmed_orders_count = Booking.objects.filter(
        status=Booking.STATUS_CONFIRMED,
        booked_at__range=(start_datetime, end_datetime)
    ).values('booking_reference').distinct().count()

    cancelled_bookings = Booking.objects.filter(
        status=Booking.STATUS_CANCELLED,
        booked_at__range=(start_datetime, end_datetime)
    ).count()

    # 5. User Signups
    new_users_count = User.objects.filter(
        date_joined__range=(start_datetime, end_datetime)
    ).count()

    # 6. Overall Occupancy for all shows scheduled in the date range
    shows_in_range = Theater.objects.filter(time__range=(start_datetime, end_datetime))
    total_show_seats = ShowSeat.objects.filter(theater__in=shows_in_range).count()
    booked_show_seats = ShowSeat.objects.filter(
        theater__in=shows_in_range,
        status=ShowSeat.STATUS_BOOKED
    ).count()

    overall_occupancy_pct = (
        round((booked_show_seats / total_show_seats * 100.0), 1)
        if total_show_seats > 0 else 0.0
    )

    return {
        'gross_revenue': gross_revenue,
        'successful_collections': gross_revenue,
        'completed_refunds': completed_refunds,
        'total_refunded': completed_refunds,
        'completed_refunds_count': completed_refunds_count,
        'net_revenue': net_revenue,
        'confirmed_tickets': confirmed_tickets,
        'confirmed_bookings': confirmed_orders_count,
        'confirmed_orders_count': confirmed_orders_count,
        'cancelled_bookings': cancelled_bookings,
        'new_users_count': new_users_count,
        'total_shows_count': shows_in_range.count(),
        'total_show_seats': total_show_seats,
        'booked_show_seats': booked_show_seats,
        'overall_occupancy_pct': overall_occupancy_pct,
    }


def get_revenue_and_booking_trends(start_datetime, end_datetime):
    """
    Returns time-series revenue and ticket counts grouped dynamically by Day, Week, or Month.
    """
    delta_days = (end_datetime.date() - start_datetime.date()).days
    if delta_days <= 31:
        trunc_fn = TruncDate
        date_format = "%b %d"
        interval_label = "Daily"
    elif delta_days <= 120:
        trunc_fn = TruncWeek
        date_format = "Wk %W (%b %d)"
        interval_label = "Weekly"
    elif delta_days <= 730:
        trunc_fn = TruncMonth
        date_format = "%b %Y"
        interval_label = "Monthly"
    else:
        trunc_fn = TruncYear
        date_format = "%Y"
        interval_label = "Yearly"

    # Revenue by period
    revenue_by_period = (
        PaymentTransaction.objects.filter(
            status=PaymentTransaction.STATUS_PAID
        ).filter(
            Q(verified_at__range=(start_datetime, end_datetime)) |
            Q(verified_at__isnull=True, created_at__range=(start_datetime, end_datetime))
        )
        .annotate(period=trunc_fn('verified_at'))
        .values('period')
        .annotate(total_revenue=Sum('amount'), tx_count=Count('id'))
        .order_by('period')
    )

    # Bookings by period
    bookings_by_period = (
        Booking.objects.filter(
            status=Booking.STATUS_CONFIRMED,
            booked_at__range=(start_datetime, end_datetime)
        )
        .annotate(period=trunc_fn('booked_at'))
        .values('period')
        .annotate(ticket_count=Count('id'))
        .order_by('period')
    )

    # Merge periods
    trends_map = {}
    for r in revenue_by_period:
        if r['period']:
            p_dt = r['period']
            if isinstance(p_dt, datetime):
                p_key = p_dt.date()
                label = p_dt.strftime(date_format)
            else:
                p_key = p_dt
                label = p_dt.strftime(date_format)
            trends_map[p_key] = {
                'label': label,
                'period': p_key,
                'revenue': float(r['total_revenue'] or 0),
                'tx_count': r['tx_count'],
                'tickets': 0
            }

    for b in bookings_by_period:
        if b['period']:
            p_dt = b['period']
            if isinstance(p_dt, datetime):
                p_key = p_dt.date()
                label = p_dt.strftime(date_format)
            else:
                p_key = p_dt
                label = p_dt.strftime(date_format)
            if p_key not in trends_map:
                trends_map[p_key] = {
                    'label': label,
                    'period': p_key,
                    'revenue': 0.0,
                    'tx_count': 0,
                    'tickets': b['ticket_count']
                }
            else:
                trends_map[p_key]['tickets'] = b['ticket_count']

    sorted_trends = sorted(trends_map.values(), key=lambda x: x['period'])
    return sorted_trends, interval_label


def get_theater_occupancy_stats(start_datetime, end_datetime):
    """
    Calculates per-theater occupancy and confirmed tickets sold.
    Optimized single-query implementation eliminating N+1 queries.
    """
    revenue_subquery = Subquery(
        PaymentTransaction.objects.filter(
            status=PaymentTransaction.STATUS_PAID,
            reservation__theater=OuterRef('pk')
        )
        .values('reservation__theater')
        .annotate(total=Sum('amount'))
        .values('total')[:1],
        output_field=DecimalField(max_digits=10, decimal_places=2)
    )

    theaters = (
        Theater.objects.filter(time__range=(start_datetime, end_datetime))
        .select_related('movie')
        .annotate(
            total_seats=Count('show_seats', distinct=True),
            booked_seats=Count(
                'show_seats',
                filter=Q(show_seats__status=ShowSeat.STATUS_BOOKED),
                distinct=True
            ),
            annotated_revenue=revenue_subquery
        )
        .order_by('-time')
    )

    theater_stats = []
    for th in theaters:
        total_seats = th.total_seats or 0
        booked_seats = th.booked_seats or 0
        occupancy_pct = (
            round((booked_seats / total_seats * 100.0), 1)
            if total_seats > 0 else 0.0
        )
        show_revenue = th.annotated_revenue or Decimal('0.00')

        theater_stats.append({
            'id': th.id,
            'theater_id': th.id,
            'name': th.name,
            'movie_title': th.movie.name if th.movie else 'General Screening',
            'city': th.city,
            'show_time': th.time,
            'total_seats': total_seats,
            'total_capacity': total_seats,
            'booked_seats': booked_seats,
            'sold_seats': booked_seats,
            'occupancy_pct': occupancy_pct,
            'occupancy_rate': occupancy_pct,
            'revenue': show_revenue,
        })

    return theater_stats


def get_most_booked_movies(start_datetime, end_datetime, limit=5):
    """
    Ranks movies by confirmed tickets sold in the specified date range.
    """
    movies = (
        Movie.objects.filter(
            bookings__status=Booking.STATUS_CONFIRMED,
            bookings__booked_at__range=(start_datetime, end_datetime)
        )
        .annotate(tickets_sold=Count('bookings', distinct=True))
        .order_by('-tickets_sold')[:limit]
    )

    results = []
    for m in movies:
        # Calculate revenue cleanly from PaymentTransaction to avoid join inflation
        revenue = (
            PaymentTransaction.objects.filter(
                status=PaymentTransaction.STATUS_PAID,
                reservation__theater__movie=m
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        )
        results.append({
            'movie_id': m.id,
            'name': m.name,
            'rating': m.rating or m.average_rating,
            'tickets_sold': m.tickets_sold,
            'revenue': revenue,
        })

    return results


def get_peak_booking_hours(start_datetime, end_datetime):
    """
    Computes distribution of confirmed bookings across the 24 hours of the day (0-23).
    Ensures zero-counts are present for inactive hours.
    """
    hour_counts = {h: 0 for h in range(24)}

    qs = (
        Booking.objects.filter(
            status=Booking.STATUS_CONFIRMED,
            booked_at__range=(start_datetime, end_datetime)
        )
        .annotate(hour=ExtractHour('booked_at'))
        .values('hour')
        .annotate(count=Count('id'))
        .order_by('hour')
    )

    for item in qs:
        h = item['hour']
        if h is not None and 0 <= h <= 23:
            hour_counts[h] = item['count']

    formatted_hours = [
        {
            'hour': h,
            'label': f"{h:02d}:00 - {h:02d}:59",
            'count': hour_counts[h]
        }
        for h in range(24)
    ]

    max_count = max(hour_counts.values()) if hour_counts else 0

    return formatted_hours, max_count


class Echo:
    """An object that implements just the write method of the file-like interface for CSV streaming."""
    def write(self, value):
        return value


def generate_analytics_csv_response(start_datetime, end_datetime, start_date, end_date):
    """
    Streams a clean, formula-injection-safe CSV export of analytics
    using StreamingHttpResponse and an Echo generator to maintain O(1) memory usage.
    """
    def csv_rows_generator():
        pseudo_buffer = Echo()
        writer = csv.writer(pseudo_buffer)

        # 1. Title & Filter metadata
        yield writer.writerow([escape_csv_formula("BOOKMYSEAT ADMIN ANALYTICS REPORT")])
        yield writer.writerow([escape_csv_formula(f"Date Range: {start_date} to {end_date}")])
        yield writer.writerow([escape_csv_formula(f"Generated At: {timezone.now().strftime('%Y-%m-%d %H:%M:%S %Z')}")])
        yield writer.writerow([])

        # 2. Executive KPI Summary
        metrics = get_admin_dashboard_metrics(start_datetime, end_datetime)
        yield writer.writerow([escape_csv_formula("EXECUTIVE FINANCIAL & BOOKING SUMMARY")])
        yield writer.writerow([escape_csv_formula("Metric"), escape_csv_formula("Value (INR / Count)")])
        yield writer.writerow([escape_csv_formula("Gross Booking Value"), escape_csv_formula(f"INR {metrics['gross_revenue']}")])
        yield writer.writerow([escape_csv_formula("Successful Collections"), escape_csv_formula(f"INR {metrics['successful_collections']}")])
        yield writer.writerow([escape_csv_formula("Completed Refunds"), escape_csv_formula(f"INR {metrics['completed_refunds']}")])
        yield writer.writerow([escape_csv_formula("Net Collected Revenue"), escape_csv_formula(f"INR {metrics['net_revenue']}")])
        yield writer.writerow([escape_csv_formula("Confirmed Tickets Sold"), escape_csv_formula(metrics['confirmed_tickets'])])
        yield writer.writerow([escape_csv_formula("Confirmed Booking Orders"), escape_csv_formula(metrics['confirmed_orders_count'])])
        yield writer.writerow([escape_csv_formula("Cancelled Bookings"), escape_csv_formula(metrics['cancelled_bookings'])])
        yield writer.writerow([escape_csv_formula("New User Signups"), escape_csv_formula(metrics['new_users_count'])])
        yield writer.writerow([escape_csv_formula("Total Shows Scheduled"), escape_csv_formula(metrics['total_shows_count'])])
        yield writer.writerow([escape_csv_formula("Overall Occupancy Rate"), escape_csv_formula(f"{metrics['overall_occupancy_pct']}%")])
        yield writer.writerow([])

        # 3. Theater Occupancy Table (Streamed lazily row by row)
        yield writer.writerow([escape_csv_formula("THEATER OCCUPANCY & PERFORMANCE")])
        yield writer.writerow([
            escape_csv_formula("Theater ID"),
            escape_csv_formula("Theater Name"),
            escape_csv_formula("Movie"),
            escape_csv_formula("City"),
            escape_csv_formula("Show Time"),
            escape_csv_formula("Capacity"),
            escape_csv_formula("Tickets Sold"),
            escape_csv_formula("Occupancy %"),
            escape_csv_formula("Revenue (INR)"),
        ])
        for th in get_theater_occupancy_stats(start_datetime, end_datetime):
            yield writer.writerow([
                escape_csv_formula(th['theater_id']),
                escape_csv_formula(th['name']),
                escape_csv_formula(th['movie_title']),
                escape_csv_formula(th['city']),
                escape_csv_formula(th['show_time'].strftime('%Y-%m-%d %H:%M')),
                escape_csv_formula(th['total_seats']),
                escape_csv_formula(th['booked_seats']),
                escape_csv_formula(f"{th['occupancy_pct']}%"),
                escape_csv_formula(f"{th['revenue']}"),
            ])
        yield writer.writerow([])

        # 4. Top Movies Ranking
        yield writer.writerow([escape_csv_formula("TOP PERFORMING MOVIES")])
        yield writer.writerow([
            escape_csv_formula("Movie ID"),
            escape_csv_formula("Movie Title"),
            escape_csv_formula("Rating"),
            escape_csv_formula("Tickets Sold"),
            escape_csv_formula("Revenue (INR)")
        ])
        for m in get_most_booked_movies(start_datetime, end_datetime, limit=20):
            yield writer.writerow([
                escape_csv_formula(m['movie_id']),
                escape_csv_formula(m['name']),
                escape_csv_formula(m['rating']),
                escape_csv_formula(m['tickets_sold']),
                escape_csv_formula(f"{m['revenue']}"),
            ])
        yield writer.writerow([])

        # 5. Peak Hours Distribution
        peak_hours, _ = get_peak_booking_hours(start_datetime, end_datetime)
        yield writer.writerow([escape_csv_formula("PEAK BOOKING HOURS (24-HOUR LOCAL TIME)")])
        yield writer.writerow([escape_csv_formula("Hour Window"), escape_csv_formula("Tickets Booked")])
        for h in peak_hours:
            yield writer.writerow([escape_csv_formula(h['label']), escape_csv_formula(h['count'])])

    filename = f"bookmyseat_analytics_{start_date.strftime('%Y%m%d')}_{end_date.strftime('%Y%m%d')}.csv"
    response = StreamingHttpResponse(csv_rows_generator(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
