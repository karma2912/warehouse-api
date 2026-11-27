"""
Serializers convert between JSON and Python/model objects, and validate input.
DRF CharFields trim surrounding whitespace and reject blank values by default;
passwords are the exception (trim_whitespace=False) because spaces are significant.
"""
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import RegexValidator
from django.utils import timezone
from rest_framework import serializers

from .models import Location, Movement, Pallet, Role, Shuttle, User

MAX_QUANTITY = 100_000
DEMO_PALLET_PREFIX = "PLT-DEMO-"

no_whitespace = RegexValidator(r"^\S+$", "Must not contain spaces.")


class StrictIntegerField(serializers.IntegerField):
    """
    Accept only real JSON integers. DRF's IntegerField also accepts "5" and 5.0,
    which would hide client bugs, so strings, decimals and booleans are rejected.
    """

    def to_internal_value(self, data):
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail("invalid")
        return super().to_internal_value(data)


class LocationCodeField(serializers.CharField):
    """A location code such as "b2" -> "B2". Existence is checked by the service."""

    def __init__(self, **kwargs):
        super().__init__(max_length=10, **kwargs)

    def to_internal_value(self, data):
        return super().to_internal_value(data).upper()


# --- Auth / users -----------------------------------------------------------------------


class CurrentUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "role"]


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


def _check_password_rules(password, user):
    """Run Django's AUTH_PASSWORD_VALIDATORS and report failures as a field error."""
    try:
        validate_password(password, user=user)
    except DjangoValidationError as exc:
        raise serializers.ValidationError({"password": list(exc.messages)})


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "username", "role", "is_active", "date_joined", "last_login"]


class UserCreateSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150, validators=[UnicodeUsernameValidator()])
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)
    role = serializers.ChoiceField(choices=Role.choices)

    def validate_username(self, value):
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("A user with that username already exists.")
        return value

    def validate(self, attrs):
        _check_password_rules(attrs["password"], User(username=attrs["username"]))
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class UserUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices, required=False)
    is_active = serializers.BooleanField(required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Provide 'role' and/or 'is_active'.")
        return attrs


class SetPasswordSerializer(serializers.Serializer):
    password = serializers.CharField(max_length=128, trim_whitespace=False)

    def validate(self, attrs):
        _check_password_rules(attrs["password"], self.context["user"])
        return attrs


# --- Warehouse ------------------------------------------------------------------------------


class PalletSerializer(serializers.ModelSerializer):
    location = serializers.SlugRelatedField(slug_field="code", read_only=True)
    loaded_by = serializers.SlugRelatedField(slug_field="username", read_only=True)
    unloaded_by = serializers.SlugRelatedField(slug_field="username", read_only=True)

    class Meta:
        model = Pallet
        fields = [
            "id",
            "pallet_number",
            "barcode",
            "product_name",
            "quantity",
            "status",
            "location",
            "loaded_at",
            "loaded_by",
            "unloaded_at",
            "unloaded_by",
        ]


class MovementSerializer(serializers.ModelSerializer):
    pallet_number = serializers.CharField(source="pallet.pallet_number", read_only=True)
    product_name = serializers.CharField(source="pallet.product_name", read_only=True)
    location = serializers.SlugRelatedField(slug_field="code", read_only=True)
    user = serializers.SlugRelatedField(slug_field="username", read_only=True)

    class Meta:
        model = Movement
        fields = ["id", "type", "pallet", "pallet_number", "product_name", "location", "user", "created_at"]


class PalletDetailSerializer(PalletSerializer):
    """Pallet plus its movement history (shows where an unloaded pallet used to be)."""

    movements = MovementSerializer(many=True, read_only=True)

    class Meta(PalletSerializer.Meta):
        fields = PalletSerializer.Meta.fields + ["movements"]


class DashboardPalletSerializer(PalletSerializer):
    days_in_stock = serializers.SerializerMethodField()

    class Meta(PalletSerializer.Meta):
        fields = PalletSerializer.Meta.fields + ["days_in_stock"]

    def get_days_in_stock(self, pallet):
        # Calendar days in settings.TIME_ZONE: loaded today = 0.
        return (self.context["today"] - timezone.localdate(pallet.loaded_at)).days


class LocationSerializer(serializers.ModelSerializer):
    """
    A map cell. Expects `location.in_stock_pallets` (a list of 0 or 1 pallets),
    which the view fills with a single prefetch query instead of one query per cell.
    """

    state = serializers.SerializerMethodField()
    pallet = serializers.SerializerMethodField()

    class Meta:
        model = Location
        fields = ["code", "row", "column", "is_transfer_point", "state", "pallet"]

    def _pallet(self, location):
        pallets = location.in_stock_pallets
        return pallets[0] if pallets else None

    def get_state(self, location):
        if location.is_transfer_point:
            return "transfer"
        return "occupied" if self._pallet(location) else "free"

    def get_pallet(self, location):
        pallet = self._pallet(location)
        return PalletSerializer(pallet).data if pallet else None


class ShuttleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shuttle
        fields = ["identifier", "status", "battery_percent", "updated_at"]


class LoadSerializer(serializers.Serializer):
    pallet_number = serializers.CharField(max_length=50, validators=[no_whitespace])
    barcode = serializers.CharField(max_length=64, validators=[no_whitespace])
    product_name = serializers.CharField(max_length=200)
    quantity = StrictIntegerField(min_value=1, max_value=MAX_QUANTITY)
    location = LocationCodeField()

    def validate_pallet_number(self, value):
        # The prefix marks sample data, which reset_demo may delete; keep real pallets out of it.
        if value.upper().startswith(DEMO_PALLET_PREFIX):
            raise serializers.ValidationError(f"Numbers starting with {DEMO_PALLET_PREFIX} are reserved for demo data.")
        return value


class UnloadSerializer(serializers.Serializer):
    location = LocationCodeField()
    # Optional: the pallet the user saw in that cell; protects against a stale screen.
    pallet_id = StrictIntegerField(min_value=1, required=False)
