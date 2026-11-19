from django.core.management.base import BaseCommand
from movies.tasks import retry_undelivered_ticket_emails_task


class Command(BaseCommand):
    help = 'Sweeps and retries any failed or unconfirmed ticket email dispatches asynchronously via Celery'

    def handle(self, *args, **options):
        self.stdout.write("Scanning TicketDeliveryLog for pending or failed email dispatches...")
        retried_count = retry_undelivered_ticket_emails_task()
        self.stdout.write(self.style.SUCCESS(f"Successfully scheduled retry for {retried_count} ticket email(s)."))

