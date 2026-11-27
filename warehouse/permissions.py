"""
Role checks, enforced on every request by DRF before the view runs.
The role is read from the database on each request (TokenAuthentication loads the
user), so a role change or deactivation takes effect immediately.

If the request has no valid token, DRF answers 401; a valid token with the wrong
role gets 403.
"""
from rest_framework.permissions import BasePermission

from .models import Role


class IsActiveUser(BasePermission):
    """Default for all API views: any logged-in, active user (every role)."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active)


class HasRole(IsActiveUser):
    allowed_roles = ()
    message = "Your role does not allow this action."

    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.role in self.allowed_roles


class CanOperateStock(HasRole):
    """Load / unload."""

    allowed_roles = (Role.TECHNICIAN, Role.ADMIN)


class CanViewDashboard(HasRole):
    """Auditor dashboard."""

    allowed_roles = (Role.AUDITOR, Role.ADMIN)


class IsAdmin(HasRole):
    """User administration."""

    allowed_roles = (Role.ADMIN,)
