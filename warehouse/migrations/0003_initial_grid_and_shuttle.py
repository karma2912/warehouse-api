"""
Data migration: every fresh database gets the fixed 5x5 grid and the one shuttle.
Values are written inline (not imported from models.py) so this migration keeps
working even if the app code changes later.
"""
from django.db import migrations

COLUMNS = "ABCDE"
ROWS = range(1, 6)


def create_grid_and_shuttle(apps, schema_editor):
    Location = apps.get_model("warehouse", "Location")
    Shuttle = apps.get_model("warehouse", "Shuttle")
    for row in ROWS:
        for column in COLUMNS:
            code = f"{column}{row}"
            Location.objects.get_or_create(
                code=code,
                defaults={"column": column, "row": row, "is_transfer_point": code == "A1"},
            )
    Shuttle.objects.get_or_create(identifier="SH-01", defaults={"status": "idle", "battery_percent": 85})


def remove_grid_and_shuttle(apps, schema_editor):
    apps.get_model("warehouse", "Shuttle").objects.filter(identifier="SH-01").delete()
    apps.get_model("warehouse", "Location").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ("warehouse", "0002_warehouse_models"),
    ]

    operations = [
        migrations.RunPython(create_grid_and_shuttle, remove_grid_and_shuttle),
    ]
