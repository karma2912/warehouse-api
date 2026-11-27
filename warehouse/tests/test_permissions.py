from rest_framework.test import APIClient, APITestCase

from warehouse.models import Role

from .helpers import client_for, load_body, make_user

# (method, path, body)
READ_ENDPOINTS = [
    ("get", "/api/locations/", None),
    ("get", "/api/pallets/", None),
    ("get", "/api/movements/", None),
    ("get", "/api/shuttle/", None),
]
STOCK_ENDPOINTS = [
    ("post", "/api/operations/load/", load_body()),
    ("post", "/api/operations/unload/", {"location": "B2"}),
]
DASHBOARD = [("get", "/api/dashboard/", None)]
USER_ADMIN = [
    ("get", "/api/users/", None),
    ("post", "/api/users/", {"username": "new", "password": "Long-enough-pw-1", "role": "auditor"}),
]


class RoleMatrixTests(APITestCase):
    def setUp(self):
        self.clients = {
            role: client_for(make_user(f"user_{role}", role)) for role in (Role.ADMIN, Role.AUDITOR, Role.TECHNICIAN)
        }

    def call(self, client, method, path, body):
        return getattr(client, method)(path, body) if body is not None else getattr(client, method)(path)

    def assert_status(self, roles, endpoints, allowed):
        for role in roles:
            for method, path, body in endpoints:
                with self.subTest(role=role, path=path):
                    status = self.call(self.clients[role], method, path, body).status_code
                    if allowed:
                        self.assertNotIn(status, (401, 403))
                    else:
                        self.assertEqual(status, 403)

    def test_everyone_can_read_map_pallets_movements_shuttle(self):
        self.assert_status(list(self.clients), READ_ENDPOINTS, allowed=True)

    def test_only_technician_and_admin_can_load_and_unload(self):
        self.assert_status([Role.AUDITOR], STOCK_ENDPOINTS, allowed=False)
        self.assert_status([Role.TECHNICIAN, Role.ADMIN], STOCK_ENDPOINTS, allowed=True)

    def test_only_auditor_and_admin_can_open_dashboard(self):
        self.assert_status([Role.TECHNICIAN], DASHBOARD, allowed=False)
        self.assert_status([Role.AUDITOR, Role.ADMIN], DASHBOARD, allowed=True)

    def test_only_admin_can_manage_users(self):
        self.assert_status([Role.TECHNICIAN, Role.AUDITOR], USER_ADMIN, allowed=False)
        self.assert_status([Role.ADMIN], USER_ADMIN, allowed=True)

    def test_unauthenticated_requests_get_401(self):
        anonymous = APIClient()
        for method, path, body in READ_ENDPOINTS + STOCK_ENDPOINTS + DASHBOARD + USER_ADMIN:
            with self.subTest(path=path):
                response = self.call(anonymous, method, path, body)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.data["code"], "not_authenticated")
