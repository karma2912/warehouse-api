from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from warehouse.models import Location, Pallet, User

PASSWORD = "Test-password-123"


def make_user(username, role, **extra):
    return User.objects.create_user(username=username, password=PASSWORD, role=role, **extra)


def client_for(user):
    """An API client authenticated with the user's token (like the UI after login)."""
    client = APIClient()
    token, _ = Token.objects.get_or_create(user=user)
    client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
    return client


def load_body(**overrides):
    body = {
        "pallet_number": "P-001",
        "barcode": "4006381333931",
        "product_name": "Bottled water",
        "quantity": 40,
        "location": "B2",
    }
    body.update(overrides)
    return body


def make_pallet(user, number, *, location=None, loaded_at, unloaded_at=None):
    """Create a pallet row directly (for history tests), consistent with the DB constraints."""
    in_stock = unloaded_at is None
    return Pallet.objects.create(
        pallet_number=number,
        barcode=f"BC-{number}",
        product_name="Test product",
        quantity=1,
        location=Location.objects.get(code=location) if in_stock else None,
        status=Pallet.Status.IN_STOCK if in_stock else Pallet.Status.UNLOADED,
        loaded_at=loaded_at,
        loaded_by=user,
        unloaded_at=unloaded_at,
        unloaded_by=None if in_stock else user,
    )
