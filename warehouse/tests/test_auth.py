from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.db import OperationalError
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from warehouse.models import AuthToken, Role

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

    def login(self, username="tech", password=PASSWORD):
        return self.client.post("/api/auth/login/", {"username": username, "password": password})

    def session(self, token):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        return client

    def test_login_returns_token_and_user(self):
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["user"], {"id": self.tech.id, "username": "tech", "role": "technician"})
        # Only the hash is stored, never the raw key.
        token = AuthToken.objects.get(user=self.tech)
        self.assertEqual(token.key_hash, AuthToken.hash_key(response.data["token"]))
        self.assertNotEqual(token.key_hash, response.data["token"])

    def test_wrong_password_is_rejected(self):
        response = self.login(password="wrong-password")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "invalid_credentials")

    def test_inactive_user_cannot_log_in(self):
        make_user("gone", Role.AUDITOR, is_active=False)
        response = self.login("gone")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], "account_disabled")
        self.assertFalse(AuthToken.objects.filter(user__username="gone").exists())

    def test_me_and_logout(self):
        client = client_for(self.tech)
        self.assertEqual(client.get("/api/auth/me/").data["role"], "technician")
        self.assertEqual(client.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(client.get("/api/auth/me/").status_code, 401)

    def test_two_logins_give_two_working_tokens(self):
        first, second = self.login().data["token"], self.login().data["token"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.session(first).get("/api/auth/me/").status_code, 200)
        self.assertEqual(self.session(second).get("/api/auth/me/").status_code, 200)

    def test_logout_ends_only_that_session(self):
        first, second = self.session(self.login().data["token"]), self.session(self.login().data["token"])
        self.assertEqual(first.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(first.get("/api/auth/me/").status_code, 401)
        self.assertEqual(second.get("/api/auth/me/").status_code, 200)

    def test_deactivation_kills_every_session(self):
        admin = make_user("boss", Role.ADMIN)
        sessions = [self.session(self.login().data["token"]) for _ in range(2)]
        for session in sessions:
            self.assertEqual(session.get("/api/locations/").status_code, 200)

        response = client_for(admin).patch(f"/api/users/{self.tech.id}/", {"is_active": False})
        self.assertEqual(response.status_code, 200)

        self.assertFalse(AuthToken.objects.filter(user=self.tech).exists())
        for session in sessions:
            self.assertEqual(session.get("/api/locations/").status_code, 401)

    def test_expired_token_is_rejected_and_pruned_on_next_login(self):
        old = self.session(self.login().data["token"])
        AuthToken.objects.update(created_at=timezone.now() - settings.AUTH_TOKEN_TTL - timedelta(minutes=1))

        response = old.get("/api/auth/me/")
        self.assertEqual((response.status_code, response.data["code"]), (401, "token_expired"))

        self.login()
        self.assertEqual(AuthToken.objects.filter(user=self.tech).count(), 1)  # old one removed
