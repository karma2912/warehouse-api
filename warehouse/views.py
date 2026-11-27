from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import update_last_login
from django.db import Error as DatabaseError
from django.db import IntegrityError, connection
from django.db.models import Prefetch, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import exceptions, status
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .models import Location, Movement, Pallet, Shuttle, User
from .permissions import CanOperateStock, CanViewDashboard, IsAdmin
from .serializers import (
    CurrentUserSerializer,
    DashboardPalletSerializer,
    LoadSerializer,
    LocationSerializer,
    LoginSerializer,
    MovementSerializer,
    PalletDetailSerializer,
    PalletSerializer,
    SetPasswordSerializer,
    ShuttleSerializer,
    UnloadSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)


def health(request):
    """Public readiness check: 200 if the app is up and the database answers, else 503."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "error", "detail": "Database unavailable."}, status=503)
    return JsonResponse({"status": "ok"})


# --- Helpers ---------------------------------------------------------------------------------


def parse_limit(request, default, maximum):
    """Read ?limit=N: must be a positive integer; values above `maximum` are capped."""
    raw = request.query_params.get("limit")
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise exceptions.ValidationError({"limit": ["Must be an integer."]})
    if value < 1:
        raise exceptions.ValidationError({"limit": ["Must be at least 1."]})
    return min(value, maximum)


def locations_with_pallets():
    """All 25 cells (ordered row, column) with their in-stock pallet: 2 queries in total."""
    in_stock = Pallet.objects.filter(status=Pallet.Status.IN_STOCK).select_related("loaded_by")
    return Location.objects.prefetch_related(Prefetch("pallets", queryset=in_stock, to_attr="in_stock_pallets"))


def movements_query():
    return Movement.objects.select_related("pallet", "location", "user")


# --- Authentication ------------------------------------------------------------------------


class InvalidCredentials(exceptions.APIException):
    # 400 rather than 401, so the UI can treat every 401 as "your session has ended".
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "Invalid username or password."
    default_code = "invalid_credentials"


class LoginView(APIView):
    authentication_classes = []  # an old/invalid token header must not block logging in
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username = serializer.validated_data["username"]
        password = serializer.validated_data["password"]

        user = authenticate(request, username=username, password=password)
        if user is None:
            # authenticate() returns None for inactive users too. Only reveal that the
            # account is disabled when the password is correct.
            disabled = User.objects.filter(username=username, is_active=False).first()
            if disabled and disabled.check_password(password):
                raise exceptions.PermissionDenied(
                    "This account has been deactivated. Contact an administrator.", code="account_disabled"
                )
            raise InvalidCredentials()

        # One token per user (DRF's model), reused across that user's sessions/tabs.
        token, _ = Token.objects.get_or_create(user=user)
        update_last_login(None, user)
        return Response({"token": token.key, "user": CurrentUserSerializer(user).data})


class LogoutView(APIView):
    def post(self, request):
        Token.objects.filter(user=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    def get(self, request):
        return Response(CurrentUserSerializer(request.user).data)


# --- Warehouse (all roles) -------------------------------------------------------------------


class LocationListView(APIView):
    """The warehouse map. Polled by the UI every few seconds, so kept cheap."""

    def get(self, request):
        return Response(LocationSerializer(locations_with_pallets(), many=True).data)


class PalletListView(APIView):
    def get(self, request):
        pallets = Pallet.objects.select_related("location", "loaded_by", "unloaded_by")

        status_filter = request.query_params.get("status")
        if status_filter:
            if status_filter not in Pallet.Status.values:
                allowed = ", ".join(Pallet.Status.values)
                raise exceptions.ValidationError({"status": [f"Must be one of: {allowed}."]})
            pallets = pallets.filter(status=status_filter)

        search = request.query_params.get("search", "").strip()[:100]
        if search:
            pallets = pallets.filter(
                Q(pallet_number__icontains=search)
                | Q(barcode__icontains=search)
                | Q(product_name__icontains=search)
                | Q(location__code__iexact=search)
            )

        limit = parse_limit(request, default=100, maximum=500)
        return Response(PalletSerializer(pallets[:limit], many=True).data)


class PalletDetailView(APIView):
    def get(self, request, pk):
        pallets = Pallet.objects.select_related("location", "loaded_by", "unloaded_by").prefetch_related(
            Prefetch("movements", queryset=movements_query())
        )
        return Response(PalletDetailSerializer(get_object_or_404(pallets, pk=pk)).data)


class MovementListView(APIView):
    def get(self, request):
        limit = parse_limit(request, default=20, maximum=100)
        return Response(MovementSerializer(movements_query()[:limit], many=True).data)


class ShuttleView(APIView):
    def get(self, request):
        shuttle = Shuttle.objects.order_by("id").first()
        if shuttle is None:
            raise exceptions.NotFound("No shuttle is configured.")
        return Response(ShuttleSerializer(shuttle).data)


# --- Stock operations (technician, admin) ------------------------------------------------------


def operation_response(pallet, location, status_code):
    """Return the pallet and the updated map cell so the UI can show the result at once."""
    location.in_stock_pallets = [pallet] if pallet.status == Pallet.Status.IN_STOCK else []
    return Response(
        {"pallet": PalletSerializer(pallet).data, "location": LocationSerializer(location).data},
        status=status_code,
    )


class LoadView(APIView):
    permission_classes = [CanOperateStock]

    def post(self, request):
        serializer = LoadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        pallet, location = services.load_pallet(
            user=request.user,
            location_code=data["location"],
            pallet_number=data["pallet_number"],
            barcode=data["barcode"],
            product_name=data["product_name"],
            quantity=data["quantity"],
        )
        return operation_response(pallet, location, status.HTTP_201_CREATED)


class UnloadView(APIView):
    permission_classes = [CanOperateStock]

    def post(self, request):
        serializer = UnloadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pallet, location = services.unload_pallet(
            user=request.user,
            location_code=serializer.validated_data["location"],
            expected_pallet_id=serializer.validated_data.get("pallet_id"),
        )
        return operation_response(pallet, location, status.HTTP_200_OK)


# --- Dashboard (auditor, admin) ---------------------------------------------------------------


class DashboardView(APIView):
    permission_classes = [CanViewDashboard]

    def get(self, request):
        now = timezone.now()
        capacity = services.storage_capacity()
        in_stock = list(
            Pallet.objects.filter(status=Pallet.Status.IN_STOCK)
            .select_related("location", "loaded_by")
            .order_by("location__row", "location__column")
        )
        pallets = DashboardPalletSerializer(in_stock, many=True, context={"today": timezone.localdate(now)})
        return Response(
            {
                "totals": {
                    "storage_locations": capacity,
                    "occupied": len(in_stock),
                    "free": capacity - len(in_stock),
                },
                "history": services.occupancy_history(days=7, now=now),
                "pallets_in_stock": pallets.data,
                "recent_movements": MovementSerializer(movements_query()[:10], many=True).data,
                "definition": services.HISTORY_DEFINITION.format(tz=settings.TIME_ZONE, capacity=capacity),
                "generated_at": now,
            }
        )


# --- User administration (admin) ------------------------------------------------------------------


class UserListCreateView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        return Response(UserSerializer(User.objects.order_by("username"), many=True).data)

    def post(self, request):
        serializer = UserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            user = serializer.save()
        except IntegrityError:  # same username created by a parallel request
            raise exceptions.ValidationError({"username": ["A user with that username already exists."]})
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


class UserDetailView(APIView):
    permission_classes = [IsAdmin]

    def patch(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        serializer = UserUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = services.update_user_access(actor=request.user, target=target, **serializer.validated_data)
        return Response(UserSerializer(user).data)


class UserSetPasswordView(APIView):
    permission_classes = [IsAdmin]

    def post(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        serializer = SetPasswordSerializer(data=request.data, context={"user": target})
        serializer.is_valid(raise_exception=True)
        services.set_user_password(
            actor=request.user, target=target, password=serializer.validated_data["password"]
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
