import os
import sys
from decimal import Decimal

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')

import django
django.setup()

from movies.models import Seat, ShowSeat

def update_tiered_pricing():
    print("Starting Tiered Seat Category & Pricing Alignment...")

    # 1. Update Seats categories
    print("Updating Seat categories (Balcony / Recliner, Prime, Classic)...")
    Seat.objects.filter(seat_number__iregex=r'^[AB]').update(
        seat_category=Seat.SEAT_RECLINER
    )
    Seat.objects.filter(seat_number__iregex=r'^[CDE]').update(
        seat_category=Seat.SEAT_PREMIUM
    )
    Seat.objects.exclude(seat_number__iregex=r'^[ABCDE]').update(
        seat_category=Seat.SEAT_REGULAR
    )

    # 2. Update ShowSeat prices across all cinema screens
    print("Updating ShowSeat prices for Balcony (Rows A, B) -> ₹350.00...")
    c_balcony = ShowSeat.objects.filter(seat__seat_number__iregex=r'^[AB]').update(
        price=Decimal('350.00')
    )
    print(f"  [v] Updated {c_balcony} Balcony seats to ₹350.00")

    print("Updating ShowSeat prices for Prime (Rows C, D, E) -> ₹250.00...")
    c_prime = ShowSeat.objects.filter(seat__seat_number__iregex=r'^[CDE]').update(
        price=Decimal('250.00')
    )
    print(f"  [v] Updated {c_prime} Prime seats to ₹250.00")

    print("Updating ShowSeat prices for Classic (Rows F, G, H...) -> ₹180.00...")
    c_classic = ShowSeat.objects.exclude(seat__seat_number__iregex=r'^[ABCDE]').update(
        price=Decimal('180.00')
    )
    print(f"  [v] Updated {c_classic} Classic seats to ₹180.00")

    print("Finished updating tiered seat pricing across all theaters!")

if __name__ == '__main__':
    update_tiered_pricing()

