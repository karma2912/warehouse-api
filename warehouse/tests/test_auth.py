from unittest import mock

from django.db import OperationalError
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from warehouse.models import Role

from .helpers import PASSWORD, client_for, make_user


class HealthTests(APITestCase):
    def test_health_is_public_and_ok(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_health_returns_503_when_database_is_down(self):
        with mock.patch("warehouse.views.connection") as connection:
            connection.cursor.side_effect = OperationalError("database is down")
            response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)


class LoginTests(APITestCase):
    def setUp(self):
        self.tech = make_user("tech", Role.TECHNICIAN)

    def login(self, username, password):
        return self.client.post("/api/auth/login/", {"username": username, "password": password})

    def test_login_returns_token_and_user(self):
        response = self.login("tech", PASSWORD)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["user"], {"id": self.tech.id, "username": "tech", "role": "technician"})
        self.assertEqual(response.data["token"], Token.objects.get(user=self.tech).key)

    def test_wrong_password_is_rejected(self):
        response = self.login("tech", "wrong-password")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "invalid_credentials")

    def test_inactive_user_cannot_log_in(self):
        make_user("gone", Role.AUDITOR, is_active=False)
        response = self.login("gone", PASSWORD)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], "account_disabled")
        self.assertFalse(Token.objects.filter(user__username="gone").exists())

    def test_me_and_logout(self):
        client = client_for(self.tech)
        self.assertEqual(client.get("/api/auth/me/").data["role"], "technician")
        self.assertEqual(client.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(client.get("/api/auth/me/").status_code, 401)

    def test_deactivation_kills_existing_token(self):
        admin = make_user("boss", Role.ADMIN)
        tech_client = client_for(self.tech)
        self.assertEqual(tech_client.get("/api/locations/").status_code, 200)

        response = client_for(admin).patch(f"/api/users/{self.tech.id}/", {"is_active": False})
        self.assertEqual(response.status_code, 200)

        self.assertFalse(Token.objects.filter(user=self.tech).exists())
        self.assertEqual(tech_client.get("/api/locations/").status_code, 401)
