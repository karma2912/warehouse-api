"""
python manage.py seed_demo

Safe to run any number of times: it creates or updates the demo accounts from the
EVAL_* environment variables and adds sample history only for days that have none.
It never deletes anything and never changes non-demo pallets.
"""
import os

from django.core.management.base import BaseCommand
from django.db import transaction

from warehouse import demo, services
from warehouse.models import Pallet


class Command(BaseCommand):
    help = "Create/update demo accounts (EVAL_* env vars) and add reproducible 7-day sample history."

    def handle(self, *args, **options):
        with transaction.atomic():  # all or nothing
            accounts, warnings = demo.ensure_demo_users(os.environ)
            grid = demo.ensure_grid_and_shuttle()
            operators = demo.demo_operators(os.environ)
            if operators:
                stats = demo.seed_history(operators)
            else:
                stats = {}
                warnings.append("No active demo technician or admin: sample history was not added.")

        for warning in warnings:
            self.stderr.write(self.style.WARNING(f"Warning: {warning}"))

        self.stdout.write("Demo accounts:")
        for username, role, action in accounts:
            self.stdout.write(f"  {username} ({role}): {action}")
        self.stdout.write(
            f"Grid: {grid['locations_created']} location(s) created; "
            f"shuttle SH-01 {'created' if grid['shuttle_created'] else 'present'}"
        )
        self.stdout.write(
            "Sample history: "
            f"{stats.get('days_seeded', 0)} day(s) seeded, "
            f"{stats.get('days_already_seeded', 0)} already seeded, "
            f"{stats.get('days_without_room', 0)} skipped (before existing demo activity); "
            f"{stats.get('loads', 0)} pallet(s) loaded, {stats.get('unloads', 0)} unloaded, "
            f"{stats.get('events_skipped', 0)} event(s) skipped"
        )
        capacity = services.storage_capacity()
        occupied = Pallet.objects.filter(status=Pallet.Status.IN_STOCK).count()
        self.stdout.write(f"Occupied now: {occupied}/{capacity} storage locations")
        history = ", ".join(f"{h['date'][5:]} {h['occupied']}" for h in services.occupancy_history())
        self.stdout.write(f"Occupied per day (last 7 days): {history}")
        self.stdout.write(self.style.SUCCESS("seed_demo finished."))
