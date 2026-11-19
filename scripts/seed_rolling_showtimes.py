import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, time as dtime

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')

import django
django.setup()

from movies.models import Movie, Theater, Seat, ShowSeat, ensure_show_seats_exist
from django.utils import timezone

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

SHOWTIME_SLOTS = [
    dtime(10, 0),
    dtime(13, 30),
    dtime(16, 45),
    dtime(19, 45),
    dtime(22, 30),
]

def seed_rolling_showtimes(days_ahead=10):
    today = timezone.localdate()
    tz = timezone.get_current_timezone()
    movies = list(Movie.objects.filter(is_published=True))
    print(f"[*] Seeding rolling showtimes for {len(movies)} published movies over next {days_ahead} days (from {today})...")

    created_theaters = 0
    theaters_to_populate_seats = []

    for movie in movies:
        for day_offset in range(days_ahead):
            target_date = today + timedelta(days=day_offset)

            for city, venues in AUTHENTIC_CITY_VENUES.items():
                # Check if shows already exist for this movie, city, and date
                existing_count = Theater.objects.filter(
                    movie=movie,
                    city__iexact=city,
                    time__date=target_date
                ).count()

                if existing_count >= len(venues) * 2:
                    continue  # Already well-populated

                # Seed 2-3 venues per city
                for venue_name, area in venues:
                    for slot in [dtime(10, 0), dtime(13, 30), dtime(16, 45), dtime(19, 45)]:
                        show_dt = timezone.make_aware(datetime.combine(target_date, slot), tz)
                        theater, created = Theater.objects.get_or_create(
                            movie=movie,
                            name=venue_name,
                            time=show_dt,
                            defaults={
                                'city': city,
                                'area': area
                            }
                        )
                        if created:
                            created_theaters += 1
                            theaters_to_populate_seats.append(theater)
                        elif not theater.area:
                            theater.area = area
                            theater.save(update_fields=['area'])

    print(f"[+] Created {created_theaters} new Theater screening slots across upcoming dates.")
    print(f"[*] Ensuring seats and pricing for {len(theaters_to_populate_seats)} newly created auditoriums...")
    
    for i, t in enumerate(theaters_to_populate_seats, 1):
        ensure_show_seats_exist(t)
        if i % 200 == 0 or i == len(theaters_to_populate_seats):
            print(f"  Processed {i}/{len(theaters_to_populate_seats)} auditoriums...")

    print("[v] Rolling showtimes seeding completed successfully!")

if __name__ == '__main__':
    seed_rolling_showtimes(days_ahead=10)

