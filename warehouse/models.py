from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import models
from django.db.models.functions import Lower


class Role(models.TextChoices):
    ADMIN = "admin", "Admin"
    AUDITOR = "auditor", "Auditor"
    TECHNICIAN = "technician", "Technician"


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        # `manage.py createsuperuser` should produce an app admin, not a read-only auditor.
        extra_fields.setdefault("role", Role.ADMIN)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    """
    Application user. Permissions come from `role`, not Django groups.
    Users are never deleted: is_active=False means "access removed", which keeps
    their name on historical pallets and movements.
    """

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.AUDITOR)

    objects = UserManager()

    class Meta:
        constraints = [
            # "Alice" and "alice" must not both exist.
            models.UniqueConstraint(Lower("username"), name="unique_username_case_insensitive"),
        ]

    @property
    def is_admin(self):
        return self.role == Role.ADMIN
