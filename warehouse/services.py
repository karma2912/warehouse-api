"""
Business rules for stock operations, occupancy history and user access.
Views stay thin: they validate the request shape, call a function here, and
serialize the result. Rule violations are raised as API exceptions (400/409).
"""
from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .exceptions import Conflict
from .models import Location, Movement, Pallet, Role, User

IN_STOCK = Pallet.Status.IN_STOCK


# --- Load / unload ----------------------------------------------------------------------


def _get_storage_location(code):
    """Fetch and lock a storage location (never A1). Must be called inside a transaction."""
    # select_for_update locks the row on Postgres; SQLite ignores it, but there the
    # IMMEDIATE transaction mode (settings.py) already serialises writers.
    location = Location.objects.select_for_update().filter(code=code).first()
    if location is None:
        raise ValidationError({"location": [f"Unknown location '{code}'."]})
    if location.is_transfer_point:
        raise Conflict(
            f"{code} is the transfer point and cannot store a pallet.",
            code="transfer_point_not_allowed",
            field="location",
        )
    return location


def _load_conflict(location, pallet_number, barcode):
    """Return the Conflict that blocks this load, or None if the load is allowed."""
    in_stock = Pallet.objects.filter(status=IN_STOCK)
    if in_stock.filter(location=location).exists():
        return Conflict(
            f"Location {location.code} is already occupied.", code="location_occupied", field="location"
        )
    if in_stock.filter(pallet_number=pallet_number).exists():
        return Conflict(
            f"Pallet number '{pallet_number}' is already in stock.",
            code="duplicate_pallet_number",
            field="pallet_number",
        )
    if in_stock.filter(barcode=barcode).exists():
        return Conflict(f"Barcode '{barcode}' is already in stock.", code="duplicate_barcode", field="barcode")
    return None


def load_pallet(*, user, location_code, pallet_number, barcode, product_name, quantity, at=None):
    """
    Palletise at A1 and move the pallet to `location_code` (immediate). Returns (pallet, location).
    `at` is only for seed data that replays past activity; the API always uses "now".
    """
    try:
        with transaction.atomic():
            location = _get_storage_location(location_code)
            conflict = _load_conflict(location, pallet_number, barcode)
            if conflict:
                raise conflict
            now = at or timezone.now()
            pallet = Pallet.objects.create(
                pallet_number=pallet_number,
                barcode=barcode,
                product_name=product_name,
                quantity=quantity,
                location=location,
                loaded_at=now,
                loaded_by=user,
            )
            Movement.objects.create(
                type=Movement.Type.LOAD, pallet=pallet, location=location, user=user, created_at=now
            )
    except IntegrityError:
        # Another request committed a clashing pallet between our check and our insert,
        # and a database constraint stopped us. Our transaction has been rolled back;
        # look again to tell the user which rule was hit.
        raise _load_conflict(location, pallet_number, barcode) or Conflict(
            "The warehouse changed while saving. Please try again."
        )
    return pallet, location


def unload_pallet(*, user, location_code, expected_pallet_id=None, at=None):
    """
    Return the pallet at `location_code` to A1; it leaves stock immediately.
    `expected_pallet_id` (optional) guards against acting on a stale screen: if the
    cell now holds a different pallet, nothing is unloaded. Returns (pallet, location).
    `at`: see load_pallet.
    """
    with transaction.atomic():
        location = _get_storage_location(location_code)
        pallet = Pallet.objects.select_for_update().filter(location=location, status=IN_STOCK).first()
        if pallet is None:
            raise Conflict(f"Location {location.code} is empty.", code="location_empty", field="location")
        if expected_pallet_id is not None and pallet.id != expected_pallet_id:
            raise Conflict(
                f"Location {location.code} now holds a different pallet ({pallet.pallet_number}). "
                "Refresh and try again.",
                code="pallet_mismatch",
                field="location",
            )
        now = at or timezone.now()
        pallet.status = Pallet.Status.UNLOADED
        pallet.location = None
        pallet.unloaded_at = now
        pallet.unloaded_by = user
        pallet.save(update_fields=["status", "location", "unloaded_at", "unloaded_by"])
        Movement.objects.create(
            type=Movement.Type.UNLOAD, pallet=pallet, location=location, user=user, created_at=now
        )
    return pallet, location


# --- Occupancy history ------------------------------------------------------------------

HISTORY_DEFINITION = (
    "Each day's value is a snapshot at the end of that day (23:59:59, {tz}). A storage "
    "location counts as occupied if its pallet was loaded at or before that moment and not "
    "yet unloaded. Today's value uses the current time, so it always equals the live count. "
    "Free = {capacity} storage locations - occupied. A1 (transfer point) is not counted."
)


def storage_capacity():
    return Location.objects.filter(is_transfer_point=False).count()


def occupied_at(moment):
    """Number of pallets that were in the warehouse at `moment`."""
    return (
        Pallet.objects.filter(loaded_at__lte=moment)
        .filter(Q(unloaded_at__isnull=True) | Q(unloaded_at__gt=moment))
        .count()
    )


def occupancy_history(days=7, now=None):
    """
    Daily occupied/free counts for the last `days` days including today, oldest first.
    Days are calendar days in settings.TIME_ZONE. Past days use end of day; today uses `now`.
    """
    now = now or timezone.now()
    tz = timezone.get_default_timezone()
    today = timezone.localdate(now, tz)
    capacity = storage_capacity()

    history = []
    for days_ago in range(days - 1, -1, -1):
        day = today - timedelta(days=days_ago)
        moment = now if days_ago == 0 else datetime.combine(day, time.max, tzinfo=tz)
        occupied = occupied_at(moment)
        history.append({"date": day.isoformat(), "occupied": occupied, "free": capacity - occupied})
    return history


# --- User administration ------------------------------------------------------------------


def update_user_access(*, actor, target, role=None, is_active=None):
    """
    Change a user's role and/or active flag, keeping at least one active admin.
    Deactivating a user deletes all their tokens, which logs them out everywhere at once.
    """
    with transaction.atomic():
        # Lock all active admin rows first, always in id order, so two admins changing
        # each other at the same moment are serialised (and can't deadlock on Postgres).
        active_admin_ids = list(
            User.objects.select_for_update()
            .filter(role=Role.ADMIN, is_active=True)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        # Re-check inside the transaction: the actor may have lost admin rights meanwhile.
        if actor.pk not in active_admin_ids:
            raise PermissionDenied()
        target = User.objects.select_for_update().get(pk=target.pk)

        new_role = target.role if role is None else role
        new_active = target.is_active if is_active is None else is_active
        loses_admin = target.pk in active_admin_ids and not (new_active and new_role == Role.ADMIN)

        if loses_admin and active_admin_ids == [target.pk]:
            raise Conflict("At least one active admin must remain.", code="last_active_admin")
        if loses_admin and target.pk == actor.pk:
            raise Conflict(
                "You cannot remove your own admin access. Ask another admin to do it.",
                code="cannot_change_own_access",
            )

        target.role = new_role
        target.is_active = new_active
        target.save(update_fields=["role", "is_active"])
        if not new_active:
            target.auth_tokens.all().delete()
    return target


def set_user_password(*, target, password):
    """Set a new password and end all of that user's sessions (they log in again)."""
    with transaction.atomic():
        target.set_password(password)
        target.save(update_fields=["password"])
        target.auth_tokens.all().delete()
    return target
