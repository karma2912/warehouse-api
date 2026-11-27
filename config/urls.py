from django.urls import include, path

from warehouse.views import health

urlpatterns = [
    path("health/", health, name="health"),
    path("api/", include("warehouse.urls")),
]
