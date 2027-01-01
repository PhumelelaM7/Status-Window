"""Delete Sensei chat logs older than 90 days."""

from django.core.management.base import BaseCommand

from sensei.models import RETENTION_DAYS, SenseiMessage


class Command(BaseCommand):
    help = "Delete Mitoshi Sensei chat logs older than 90 days."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=RETENTION_DAYS,
            help="Retention window in days. Default is 90.",
        )

    def handle(self, *args, **options):
        days = options["days"]
        deleted = SenseiMessage.purge_expired(days=days)
        self.stdout.write(
            self.style.SUCCESS(f"Deleted {deleted} Sensei chat log(s) older than {days} days.")
        )
