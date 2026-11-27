"""
Reads "Authorization: Token <key>" and finds the matching AuthToken.

DRF's TokenAuthentication already parses the header and tells the client to use
the "Token" scheme on 401 responses; we only replace the lookup, because our
model stores a hash and allows many tokens per user.
"""
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .models import AuthToken


class MultiTokenAuthentication(TokenAuthentication):
    keyword = "Token"
    model = AuthToken

    def authenticate_credentials(self, key):
        token = AuthToken.objects.select_related("user").filter(key_hash=AuthToken.hash_key(key)).first()
        if token is None:
            raise AuthenticationFailed("Invalid token.")
        if token.is_expired():
            raise AuthenticationFailed("Your session has expired. Please log in again.", code="token_expired")
        if not token.user.is_active:
            raise AuthenticationFailed("This account has been deactivated.", code="account_disabled")
        # request.user = the user, request.auth = this token (used by logout).
        return (token.user, token)
