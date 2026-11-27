from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APITestCase

from warehouse import services
from warehouse.models import AuthToken, Role, User

from .helpers import PASSWORD, client_for, make_user


class UserAdminTests(APITestCase):
    def setUp(self):
        self.admin = make_user("boss", Role.ADMIN)
        self.client = client_for(self.admin)

    def test_create_user_and_log_in(self):
        response = self.client.post(
            "/api/users/", {"username": " alice ", "password": "Pallet-Mover-42", "role": "technician"}
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual((response.data["username"], response.data["role"]), ("alice", "technician"))

        login = self.client.post("/api/auth/login/", {"username": "alice", "password": "Pallet-Mover-42"})
        self.assertEqual(login.status_code, 200)

    def test_username_is_unique_case_insensitively(self):
        make_user("Alice", Role.AUDITOR)
        response = self.client.post("/api/users/", {"username": "alice", "password": "Pallet-Mover-42", "role": "auditor"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("username", response.data["errors"])

    def test_weak_password_is_rejected_by_django_validators(self):
        response = self.client.post("/api/users/", {"username": "bob", "password": "12345678", "role": "auditor"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("password", response.data["errors"])

    def test_admin_cannot_deactivate_or_demote_self(self):
        make_user("other_admin", Role.ADMIN)  # so the last-admin rule is not what blocks it
        for change in ({"is_active": False}, {"role": "auditor"}):
            with self.subTest(change=change):
                response = self.client.patch(f"/api/users/{self.admin.id}/", change)
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.data["code"], "cannot_change_own_access")
        self.admin.refresh_from_db()
        self.assertEqual((self.admin.role, self.admin.is_active), (Role.ADMIN, True))

    def test_last_active_admin_cannot_be_demoted(self):
        response = self.client.patch(f"/api/users/{self.admin.id}/", {"role": "technician"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "last_active_admin")
        self.assertEqual(User.objects.filter(role=Role.ADMIN, is_active=True).count(), 1)

    def test_admin_can_demote_another_admin_when_one_remains(self):
        other = make_user("other_admin", Role.ADMIN)
        response = self.client.patch(f"/api/users/{other.id}/", {"role": "technician"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["role"], "technician")

    def test_admin_who_lost_access_meanwhile_cannot_change_others(self):
        # Two admins act on each other at the same time; the other request won and
        # deactivated "boss". The service re-checks the actor inside its transaction.
        other = make_user("other_admin", Role.ADMIN)
        User.objects.filter(pk=self.admin.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            services.update_user_access(actor=self.admin, target=other, is_active=False)
        other.refresh_from_db()
        self.assertTrue(other.is_active)

    def test_password_reset_logs_the_user_out(self):
        tech = make_user("tech", Role.TECHNICIAN)
        tech_clients = [client_for(tech), client_for(tech)]  # two sessions
        response = self.client.post(f"/api/users/{tech.id}/set-password/", {"password": "Fresh-Pass-2026"})
        self.assertEqual(response.status_code, 204)
        self.assertFalse(AuthToken.objects.filter(user=tech).exists())
        for client in tech_clients:
            self.assertEqual(client.get("/api/auth/me/").status_code, 401)
        tech.refresh_from_db()
        self.assertTrue(tech.check_password("Fresh-Pass-2026"))
        self.assertFalse(tech.check_password(PASSWORD))
