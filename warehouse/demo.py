"""
Demo accounts and reproducible sample history, used by `seed_demo` and `reset_demo`.

* Demo stock is recognised by the pallet-number prefix PLT-DEMO-. The load API
  refuses that prefix for real pallets, so reset can delete demo data and nothing else.
* Sample events go through the same load/unload service functions as the API, so
  every rule and DB constraint still applies. Two rules keep back-dated events
  consistent with everything else in the database:
    1. they are only appended after the latest existing *demo* movement, and
    2. they never use a cell that a real pallet occupies now or used during the
       period being generated (so demo and real pallets never overlap in a cell).
* Randomness comes from random.Random seeded with RANDOM_SEED + the calendar date,
  so a fresh database seeded on a given day always gets the same history.
* A day that already has demo movements is skipped, which makes re-running safe.
  Re-running on a later day tops up the days that have none (see README).
"""
import random
from collections import Counter
from datetime import datetime, time, timedelta

from django.utils import timezone
from rest_framework.exceptions import APIException

from . import services
from .models import GRID_COLUMNS, GRID_ROWS, TRANSFER_POINT_CODE, Location, Movement, Pallet, Role, Shuttle, User
from .serializers import DEMO_PALLET_PREFIX

RANDOM_SEED = 20261201
HISTORY_DAYS = 7
WORK_START, WORK_END = time(6, 0), time(22, 0)  # sample activity happens in working hours
IN_STOCK = Pallet.Status.IN_STOCK

# (role, username env var, password env var, default username)
DEMO_ACCOUNTS = [
    (Role.ADMIN, "EVAL_ADMIN_USERNAME", "EVAL_ADMIN_PASSWORD", "demo_admin"),
    (Role.AUDITOR, "EVAL_AUDITOR_USERNAME", "EVAL_AUDITOR_PASSWORD", "demo_auditor"),
    (Role.TECHNICIAN, "EVAL_TECHNICIAN_USERNAME", "EVAL_TECHNICIAN_PASSWORD", "demo_technician"),
]

PRODUCTS = [
    "Bottled water 500 ml",
    "Basmati rice 25 kg",
    "Sunflower oil 1 L",
    "Paper towels",
    "LED bulbs 9 W",
    "Detergent powder 2 kg",
    "Assam tea 1 kg",
    "A5 notebooks",
    "Ceramic floor tiles",
    "Cotton T-shirts",
    "Garden hose 15 m",
    "Corrugated boxes",
    "Hand sanitiser 250 ml",
    "Bicycle tyres",
    "Ballpoint pens",
]


def demo_pallets():
    return Pallet.objects.filter(pallet_number__startswith=DEMO_PALLET_PREFIX)


def demo_movements():
    return Movement.objects.filter(pallet__pallet_number__startswith=DEMO_PALLET_PREFIX)


# --- Accounts and fixed data ------------------------------------------------------------------


def _demo_username(environ, username_var, default):
    return environ.get(username_var, "").strip() or default


def ensure_demo_users(environ):
    """
    Create or update the three demo accounts from EVAL_* variables.
    Returns (results, warnings); results are (username, role, action). Passwords are never logged.
    """
    results, warnings = [], []
    for role, username_var, password_var, default in DEMO_ACCOUNTS:
        username = _demo_username(environ, username_var, default)
        password = environ.get(password_var, "")
        if not password:
            warnings.append(f"{password_var} is not set: skipped the {role} account '{username}'.")
            continue

        user = User.objects.filter(username__iexact=username).first()
        if user is None:
            User.objects.create_user(username=username, password=password, role=role)
            results.append((username, role, "created"))
            continue

        changed = user.role != role or not user.is_active
        user.role, user.is_active = role, True
        if not user.check_password(password):
            user.set_password(password)
            user.auth_tokens.all().delete()  # new password => old sessions end (same rule as the API)
            changed = True
        user.save()
        results.append((user.username, role, "updated" if changed else "unchanged"))
    return results, warnings


def demo_operators(environ):
    """Users who perform the sample loads/unloads: the demo technician, then the demo admin."""
    operators = []
    for role, username_var, _, default in DEMO_ACCOUNTS:
        if role in (Role.TECHNICIAN, Role.ADMIN):
            user = User.objects.filter(
                username__iexact=_demo_username(environ, username_var, default), role=role, is_active=True
            ).first()
            if user:
                operators.append(user)
    return sorted(operators, key=lambda u: u.role != Role.TECHNICIAN)  # technician first


def ensure_grid_and_shuttle():
    """The data migration already creates these; this repairs a database where they were removed."""
    created = 0
    for row in GRID_ROWS:
        for column in GRID_COLUMNS:
            code = f"{column}{row}"
            _, was_created = Location.objects.get_or_create(
                code=code,
                defaults={"column": column, "row": row, "is_transfer_point": code == TRANSFER_POINT_CODE},
            )
            created += was_created
    _, shuttle_created = Shuttle.objects.get_or_create(
        identifier="SH-01", defaults={"status": Shuttle.Status.IDLE, "battery_percent": 85}
    )
    return {"locations_created": created, "shuttle_created": shuttle_created}


# --- Sample history ------------------------------------------------------------------------------


def _at(day, clock):
    return datetime.combine(day, clock, tzinfo=timezone.get_default_timezone())


def _next_demo_number():
    suffixes = [n[len(DEMO_PALLET_PREFIX):] for n in demo_pallets().values_list("pallet_number", flat=True)]
    return 1 + max((int(s) for s in suffixes if s.isdigit()), default=0)


def _plan_day(rng, is_today):
    """Decide how many unloads/loads happen today, steering occupancy towards a target."""
    occupied = Pallet.objects.filter(status=IN_STOCK).count()
    demo_in_stock = demo_pallets().filter(status=IN_STOCK).count()
    target = rng.randint(10, 14) if is_today else rng.randint(7, 16)
    unloads = min(demo_in_stock, max(rng.randint(1, 3), occupied - target))
    loads = max(0, target - (occupied - unloads))
    plan = ["unload"] * unloads + ["load"] * loads
    rng.shuffle(plan)
    return plan


def _blocked_cells(since):
    """Cells a real (non-demo) pallet occupies now, or moved in/out of at or after `since`."""
    real_pallets = Pallet.objects.exclude(pallet_number__startswith=DEMO_PALLET_PREFIX)
    occupied = real_pallets.filter(status=IN_STOCK).values_list("location_id", flat=True)
    touched = Movement.objects.filter(pallet__in=real_pallets, created_at__gte=since).values_list(
        "location_id", flat=True
    )
    return set(occupied) | set(touched)


def _run_event(rng, action, user, at, number, blocked):
    """Perform one sample operation through the normal service functions."""
    if action == "unload":
        candidates = list(demo_pallets().filter(status=IN_STOCK).select_related("location").order_by("id"))
        if not candidates:
            return False
        pallet = rng.choice(candidates)
        services.unload_pallet(user=user, location_code=pallet.location.code, expected_pallet_id=pallet.id, at=at)
        return True

    free_codes = list(
        Location.objects.filter(is_transfer_point=False)
        .exclude(pallets__status=IN_STOCK)
        .exclude(id__in=blocked)
        .order_by("row", "column")
        .values_list("code", flat=True)
    )
    if not free_codes:
        return False
    services.load_pallet(
        user=user,
        location_code=rng.choice(free_codes),
        pallet_number=f"{DEMO_PALLET_PREFIX}{number:04d}",
        barcode=f"DEMO{number:08d}",
        product_name=rng.choice(PRODUCTS),
        quantity=rng.randint(2, 60) * 10,
        at=at,
    )
    return True


def seed_history(operators, now=None, days=HISTORY_DAYS):
    """Add sample loads/unloads for each of the last `days` days that has none yet."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    stats = Counter()
    number = _next_demo_number()

    for days_ago in range(days - 1, -1, -1):
        day = today - timedelta(days=days_ago)
        is_today = days_ago == 0

        day_start, next_day_start = _at(day, time.min), _at(day + timedelta(days=1), time.min)
        if demo_movements().filter(created_at__gte=day_start, created_at__lt=next_day_start).exists():
            stats["days_already_seeded"] += 1
            continue

        start = _at(day, WORK_START)
        end = min(now, _at(day, WORK_END)) if is_today else _at(day, WORK_END)
        if is_today and end - start < timedelta(minutes=1):
            start = day_start  # seeding before 06:00: use the early hours instead
        latest_demo = demo_movements().order_by("-created_at").values_list("created_at", flat=True).first()
        if latest_demo and latest_demo >= start:
            start = latest_demo + timedelta(seconds=1)  # demo history is only appended
        if end - start < timedelta(minutes=1):
            stats["days_without_room"] += 1
            continue
        blocked = _blocked_cells(since=start)

        rng = random.Random(f"{RANDOM_SEED}:{day.isoformat()}")
        plan = _plan_day(rng, is_today)
        span = (end - start).total_seconds()
        times = sorted(start + timedelta(seconds=rng.uniform(0, span)) for _ in plan)
        for action, at in zip(plan, times):
            user = operators[0] if len(operators) == 1 or rng.random() < 0.8 else operators[1]
            try:
                done = _run_event(rng, action, user, at, number, blocked)
            except APIException:  # e.g. a real in-stock pallet already uses that barcode
                done = False
            if action == "load":
                number += 1  # keep numbers unique even when a load is skipped
            stats[f"{action}s" if done else "events_skipped"] += 1
        stats["days_seeded"] += 1
    return stats


def delete_demo_stock():
    """Remove demo pallets and their movements only. Returns (pallets, movements) deleted."""
    movements, _ = demo_movements().delete()  # first: movements protect their pallets
    pallets, _ = demo_pallets().delete()
    return pallets, movements
