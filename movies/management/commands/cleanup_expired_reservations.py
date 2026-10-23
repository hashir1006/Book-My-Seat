from django.core.management.base import BaseCommand
from movies.models import reclaim_expired_holds


class Command(BaseCommand):
    help = 'Reclaims seats held by expired SeatReservation records (> 120s TTL) and resets their status to AVAILABLE.'

    def handle(self, *args, **options):
        reclaimed = reclaim_expired_holds()
        self.stdout.write(
            self.style.SUCCESS(f'Successfully reclaimed {reclaimed} expired seat reservation(s).')
        )
