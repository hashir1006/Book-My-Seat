import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
import django
import random
from datetime import datetime, timedelta, time as dtime

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')
django.setup()

from movies.models import Movie, Theater, Seat, ShowSeat
from django.utils import timezone

def generate_auditorium_seats(theater, layout_type="standard"):
    """
    Creates seats and show_seats for a theater with realistic cinema auditorium tiers:
    - standard: 64 seats (A-B Balcony, C-E Prime, F-G Classic)
    - imax: 96 seats (A-B IMAX Recliner, C-F IMAX Prime, G-H IMAX Classic)
    - vip: 36 seats (A-B Royal Recliner, C-D Club Recliner)
    """
    if theater.seats.exists():
        seats = list(theater.seats.all())
    else:
        seats = []
        if layout_type == "vip":
            rows = [
                ('A', 8, 550.00),
                ('B', 8, 550.00),
                ('C', 10, 420.00),
                ('D', 10, 420.00),
            ]
        elif layout_type == "imax":
            rows = [
                ('A', 12, 450.00),
                ('B', 12, 450.00),
                ('C', 14, 340.00),
                ('D', 14, 340.00),
                ('E', 14, 340.00),
                ('F', 14, 340.00),
                ('G', 8, 220.00),
                ('H', 8, 220.00),
            ]
        else: # standard
            rows = [
                ('A', 8, 350.00),
                ('B', 8, 350.00),
                ('C', 10, 250.00),
                ('D', 10, 250.00),
                ('E', 10, 250.00),
                ('F', 9, 180.00),
                ('G', 9, 180.00),
            ]

        seat_objs = []
        for row_letter, seat_count, _ in rows:
            for num in range(1, seat_count + 1):
                seat_objs.append(Seat(
                    theater=theater,
                    seat_number=f"{row_letter}{num}",
                    is_booked=False
                ))
        Seat.objects.bulk_create(seat_objs)
        seats = list(theater.seats.all())

    # Map prices per row
    def get_price(seat_num):
        row = seat_num.strip()[:1].upper()
        if layout_type == "vip":
            return 550.00 if row in ['A', 'B'] else 420.00
        elif layout_type == "imax":
            if row in ['A', 'B']:
                return 450.00
            elif row in ['C', 'D', 'E', 'F']:
                return 340.00
            return 220.00
        else:
            if row in ['A', 'B']:
                return 350.00
            elif row in ['C', 'D', 'E']:
                return 250.00
            return 180.00

    existing_seat_ids = set(theater.show_seats.values_list('seat_id', flat=True))
    missing_seats = [s for s in seats if s.id not in existing_seat_ids]
    if missing_seats:
        show_seat_objs = []
        for s in missing_seats:
            show_seat_objs.append(ShowSeat(
                theater=theater,
                seat=s,
                status=ShowSeat.STATUS_AVAILABLE,
                price=get_price(s.seat_number)
            ))
        ShowSeat.objects.bulk_create(show_seat_objs)

def main():
    print("=== SEEDING MULTI-DAY SHOWTIMES & AUDITORIUM SEATS ===")
    today = timezone.localdate()
    print(f"Base Local Date: {today}")

    # Multiplex templates
    cinemas = [
        {"name": "PVR ICON: Phoenix Palladium, Lower Parel", "layout": "standard", "city": "Mumbai"},
        {"name": "INOX Megaplex: Inorbit Mall, Malad", "layout": "imax", "city": "Mumbai"},
        {"name": "Cinépolis: Viviana Mall, Thane", "layout": "vip", "city": "Mumbai"},
        {"name": "PVR: Dynamix Mall, Juhu", "layout": "standard", "city": "Mumbai"},
        {"name": "Miraj Cinemas: Wadala", "layout": "standard", "city": "Mumbai"},
    ]

    showtimes = [
        dtime(10, 0),
        dtime(13, 30),
        dtime(16, 45),
        dtime(19, 45),
        dtime(22, 30),
    ]

    movies = list(Movie.objects.all())
    print(f"Total Movies: {len(movies)}")

    # 1. First ensure all existing theaters have complete seats
    existing_theaters = Theater.objects.all()
    print(f"Fixing existing {existing_theaters.count()} theaters...")
    for t in existing_theaters:
        t_name = t.name.lower()
        if 'vip' in t_name or 'gold' in t_name:
            layout = "vip"
        elif 'imax' in t_name or 'megaplex' in t_name:
            layout = "imax"
        else:
            layout = "standard"
        generate_auditorium_seats(t, layout_type=layout)

    # 2. Seed next 7 days for top current movies
    tz = timezone.get_current_timezone()
    theaters_created = 0

    for movie in movies:
        for day_offset in range(7):
            target_date = today + timedelta(days=day_offset)
            # Pick 2-3 cinemas per movie per day
            selected_cinemas = random.sample(cinemas, 3)
            for cinema in selected_cinemas:
                # 2-3 showtimes per cinema
                chosen_times = random.sample(showtimes, 3)
                for stime in chosen_times:
                    show_dt = datetime.combine(target_date, stime)
                    show_dt_aware = timezone.make_aware(show_dt, tz)

                    # Check if theater already exists
                    theater, created = Theater.objects.get_or_create(
                        movie=movie,
                        name=cinema["name"],
                        time=show_dt_aware,
                        defaults={"city": cinema["city"]}
                    )
                    if created:
                        theaters_created += 1
                        generate_auditorium_seats(theater, layout_type=cinema["layout"])

    print(f"Created {theaters_created} new multi-day showtimes across the next 7 days!")

    # Verify 0-seat theaters
    zero_seat_count = sum(1 for t in Theater.objects.all() if t.seats.count() == 0)
    print(f"Theaters with 0 seats remaining: {zero_seat_count}")
    print(f"Total Theaters now: {Theater.objects.count()}")
    print(f"Total Seats now: {Seat.objects.count()}")
    print(f"Total ShowSeats now: {ShowSeat.objects.count()}")

if __name__ == '__main__':
    main()
