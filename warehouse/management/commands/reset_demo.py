"""
python manage.py reset_demo --yes-really-reset [--allow-hosted-database]

DESTRUCTIVE, and deliberately separate from seed_demo: deletes the demo pallets
(PLT-DEMO-*) and their movements, then runs seed_demo again. Users, real pallets and
real movements are kept. Refuses to touch a hosted database (DATABASE_URL set)
unless --allow-hosted-database is also given.
"""
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from warehouse import demo


class Command(BaseCommand):
    help = "DESTRUCTIVE: delete demo pallets/movements and re-seed. Requires --yes-really-reset."

    def add_arguments(self, parser):
        parser.add_argument("--yes-really-reset", action="store_true", help="Confirm the deletion.")
        parser.add_argument(
            "--allow-hosted-database", action="store_true", help="Also allow it when DATABASE_URL is set."
        )

    def handle(self, *args, **options):
        if not options["yes_really_reset"]:
            raise CommandError("Refusing to reset without --yes-really-reset.")
        if settings.DATABASE_URL and not options["allow_hosted_database"]:
            raise CommandError(
                "DATABASE_URL is set (hosted database). Refusing without --allow-hosted-database."
            )

        # Show which database is affected (path/name only, never credentials).
        self.stdout.write(f"Resetting demo data in {connection.vendor} database: {settings.DATABASES['default']['NAME']}")
        with transaction.atomic():
            pallets, movements = demo.delete_demo_stock()
        self.stdout.write(f"Deleted {pallets} demo pallet(s) and {movements} demo movement(s).")
        call_command("seed_demo", stdout=self.stdout, stderr=self.stderr)
