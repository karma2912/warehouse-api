from django.urls import path

from . import views

urlpatterns = [
    # Authentication
    path("auth/login/", views.LoginView.as_view(), name="login"),
    path("auth/logout/", views.LogoutView.as_view(), name="logout"),
    path("auth/me/", views.MeView.as_view(), name="me"),
    # Warehouse (all roles)
    path("locations/", views.LocationListView.as_view(), name="locations"),
    path("pallets/", views.PalletListView.as_view(), name="pallets"),
    path("pallets/<int:pk>/", views.PalletDetailView.as_view(), name="pallet-detail"),
    path("movements/", views.MovementListView.as_view(), name="movements"),
    path("shuttle/", views.ShuttleView.as_view(), name="shuttle"),
    # Stock operations (technician, admin)
    path("operations/load/", views.LoadView.as_view(), name="load"),
    path("operations/unload/", views.UnloadView.as_view(), name="unload"),
    # Dashboard (auditor, admin)
    path("dashboard/", views.DashboardView.as_view(), name="dashboard"),
    # User administration (admin)
    path("users/", views.UserListCreateView.as_view(), name="users"),
    path("users/<int:pk>/", views.UserDetailView.as_view(), name="user-detail"),
    path("users/<int:pk>/set-password/", views.UserSetPasswordView.as_view(), name="user-set-password"),
]
