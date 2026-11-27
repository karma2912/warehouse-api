"""
One error format for every API error:

    {"detail": "<human message>", "code": "<machine_code>", "errors": {field: [messages]}}

`errors` is present for validation errors (and for conflicts tied to one field),
so the UI can show a message next to the right input.
"""
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.views import exception_handler


class Conflict(exceptions.APIException):
    """409: the request is valid but clashes with the current warehouse/account state."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state."
    default_code = "conflict"

    def __init__(self, detail=None, code=None, field=None):
        super().__init__(detail, code)
        self.field = field  # optional input field the conflict is about


def _first_message(errors):
    """Pick one readable message out of a DRF error dict for `detail`."""
    for field, messages in errors.items():
        message = messages[0] if isinstance(messages, list) and messages else messages
        if isinstance(message, dict):  # nested serializer errors
            return _first_message(message)
        return str(message) if field == "non_field_errors" else f"{field}: {message}"
    return "Invalid input."


def api_exception_handler(exc, context):
    # Translate Django's own exceptions so they get the same format.
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()

    response = exception_handler(exc, context)
    if response is None:
        return None  # unexpected error -> Django's normal 500 handling

    if isinstance(exc, exceptions.ValidationError):
        errors = exc.detail if isinstance(exc.detail, dict) else {"non_field_errors": exc.detail}
        response.data = {"detail": _first_message(errors), "code": "validation_error", "errors": errors}
    else:
        codes = exc.get_codes()
        data = {"detail": str(exc.detail), "code": codes if isinstance(codes, str) else exc.default_code}
        if getattr(exc, "field", None):
            data["errors"] = {exc.field: [str(exc.detail)]}
        response.data = data
    return response
