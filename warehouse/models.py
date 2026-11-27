import hashlib
import secrets

from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

GRID_COLUMNS = "ABCDE"
GRID_ROWS = range(1, 6)
TRANSFER_POINT_CODE = "A1"


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    AUDITOR = "auditor", "Auditor"
    TECHNICIAN = "technician", "Technician"


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        # `manage.py createsuperuser` should produce an app admin, not a read-only auditor.
        extra_fields.setdefault("role", Role.ADMIN)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    """
    Application user. Permissions come from `role`, not Django groups.
    Users are never deleted: is_active=False means "access removed", which keeps
    their name on historical pallets and movements.
    """

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.AUDITOR)

    objects = UserManager()

    class Meta:
        constraints = [
            # "Alice" and "alice" must not both exist.
            models.UniqueConstraint(Lower("username"), name="unique_username_case_insensitive"),
        ]

    @property
    def is_admin(self):
        return self.role == Role.ADMIN


class AuthToken(models.Model):
    """
    A login session. Each login creates a new token, so one account can be used in
    several browsers at once and logging out ends only that session.
    Only a SHA-256 hash of the key is stored (like a password), so a leaked database
    does not contain usable tokens. The raw key is shown once, in the login response.
    """

    key_hash = models.CharField(max_length=64, unique=True)  # unique => indexed
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="auth_tokens")
    created_at = models.DateTimeField(auto_now_add=True)

    @staticmethod
    def hash_key(key):
        return hashlib.sha256(key.encode()).hexdigest()

    @classmethod
    def issue(cls, user):
        """Create a token for `user` and return the raw key (not stored anywhere)."""
        key = secrets.token_hex(20)
        cls.objects.create(user=user, key_hash=cls.hash_key(key))
        return key

    @classmethod
    def expired(cls):
        return cls.objects.filter(created_at__lt=timezone.now() - settings.AUTH_TOKEN_TTL)

    def is_expired(self):
        return self.created_at < timezone.now() - settings.AUTH_TOKEN_TTL


class Location(models.Model):
    """One cell of the 5x5 floor. The 25 rows are created by a data migration."""

    code = models.CharField(max_length=2, unique=True)  # e.g. "B2"
    column = models.CharField(max_length=1)  # "A".."E"
    row = models.PositiveSmallIntegerField()  # 1..5
    is_transfer_point = models.BooleanField(default=False)  # True only for A1

    class Meta:
        ordering = ["row", "column"]
        constraints = [
            models.UniqueConstraint(fields=["column", "row"], name="unique_location_cell"),
            models.CheckConstraint(condition=Q(column__in=list(GRID_COLUMNS)), name="location_column_a_to_e"),
            models.CheckConstraint(condition=Q(row__gte=1, row__lte=5), name="location_row_1_to_5"),
        ]

    def __str__(self):
        return self.code


class Pallet(models.Model):
    """
    A pallet that is (or was) in the warehouse. Pallets are never deleted:
    unloading sets status=unloaded and clears location, so history is preserved
    and the same pallet number / barcode can be loaded again later.
    """

    class Status(models.TextChoices):
        IN_STOCK = "in_stock", "In stock"
        UNLOADED = "unloaded", "Unloaded"

    pallet_number = models.CharField(max_length=50)
    barcode = models.CharField(max_length=64)
    product_name = models.CharField(max_length=200)
    quantity = models.PositiveIntegerField()
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="pallets"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IN_STOCK)
    # Not auto_now_add: seed data needs to set past timestamps for the history chart.
    loaded_at = models.DateTimeField(default=timezone.now)
    loaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    unloaded_at = models.DateTimeField(null=True, blank=True)
    unloaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["-loaded_at", "-id"]
        # Partial unique indexes: uniqueness only applies to pallets currently in stock.
        # Supported by both SQLite and Postgres. These are the last line of defence
        # against double-booking if two requests race past the application checks.
        constraints = [
            models.UniqueConstraint(
                fields=["location"], condition=Q(status="in_stock"), name="one_pallet_per_location"
            ),
            models.UniqueConstraint(
                fields=["pallet_number"], condition=Q(status="in_stock"), name="unique_in_stock_pallet_number"
            ),
            models.UniqueConstraint(
                fields=["barcode"], condition=Q(status="in_stock"), name="unique_in_stock_barcode"
            ),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="pallet_quantity_positive"),
            # Status and location/unload fields must agree with each other.
            models.CheckConstraint(
                condition=(
                    Q(status="in_stock", location__isnull=False, unloaded_at__isnull=True)
                    | Q(status="unloaded", location__isnull=True, unloaded_at__isnull=False)
                ),
                name="pallet_status_consistent",
            ),
        ]

    def __str__(self):
        return f"{self.pallet_number} ({self.status})"


class Movement(models.Model):
    """Audit log: one row per load or unload, written in the same transaction."""

    class Type(models.TextChoices):
        LOAD = "load", "Load"
        UNLOAD = "unload", "Unload"

    type = models.CharField(max_length=10, choices=Type.choices)
    pallet = models.ForeignKey(Pallet, on_delete=models.PROTECT, related_name="movements")
    # The storage location involved (destination for load, source for unload).
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="movements")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="movements")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.type} {self.pallet_id} @ {self.location_id}"


class Shuttle(models.Model):
    """The shuttle shown on the status page. Values are stored, not simulated."""

    class Status(models.TextChoices):
        IDLE = "idle", "Idle"
        BUSY = "busy", "Busy"
        CHARGING = "charging", "Charging"
        OFFLINE = "offline", "Offline"

    identifier = models.CharField(max_length=20, unique=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.IDLE)
    battery_percent = models.PositiveSmallIntegerField(default=100)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(battery_percent__gte=0, battery_percent__lte=100), name="shuttle_battery_0_to_100"
            ),
        ]

    def __str__(self):
        return self.identifier
