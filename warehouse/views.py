from django.contrib.auth import authenticate
from django.contrib.auth.models import update_last_login
from django.db import Error as DatabaseError
from django.db import connection
from django.http import JsonResponse
from rest_framework import exceptions, status
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import User
from .serializers import CurrentUserSerializer, LoginSerializer


def health(request):
    """Public readiness check: 200 if the app is up and the database answers, else 503."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "error", "detail": "Database unavailable."}, status=503)
    return JsonResponse({"status": "ok"})


# --- Authentication ------------------------------------------------------------------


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
