from django.db import Error as DatabaseError
from django.db import connection
from django.http import JsonResponse


def health(request):
    """Public readiness check: 200 if the app is up and the database answers, else 503."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "error", "detail": "Database unavailable."}, status=503)
    return JsonResponse({"status": "ok"})
