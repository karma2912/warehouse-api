import os
from datetime import datetime, timedelta
from io import StringIO
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from warehouse import demo
from warehouse.models import AuthToken, Location, Movement, Pallet, Role, User

from .helpers import client_for, load_body, make_user

ENV = {
    "EVAL_ADMIN_USERNAME": "eval_admin",
    "EVAL_ADMIN_PASSWORD": "Admin-pass-for-tests-1",
    "EVAL_AUDITOR_PASSWORD": "Auditor-pass-for-tests-1",  # username var missing -> demo_auditor
    "EVAL_TECHNICIAN_USERNAME": "eval_tech",
    "EVAL_TECHNICIAN_PASSWORD": "Tech-pass-for-tests-1",
}
FIXED_NOW = datetime(2026, 11, 20, 15, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def run(command, *args, env=ENV):
    out, err = StringIO(), StringIO()
    with mock.patch.dict(os.environ, env, clear=True):
        call_command(command, *args, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def snapshot():
    """Everything the sample history consists of, in a comparable form."""
    return list(
        Movement.objects.order_by("created_at", "id").values_list(
            "created_at", "type", "pallet__pallet_number", "location__code", "user__username"
        )
    )


class SeedDemoTests(TestCase):
    def test_creates_accounts_with_env_or_default_usernames(self):
        out, _ = run("seed_demo")
        users = {u.username: u.role for u in User.objects.all()}
        self.assertEqual(users, {"eval_admin": Role.ADMIN, "demo_auditor": Role.AUDITOR, "eval_tech": Role.TECHNICIAN})
        self.assertTrue(User.objects.get(username="eval_tech").check_password(ENV["EVAL_TECHNICIAN_PASSWORD"]))
        for password in (v for k, v in ENV.items() if k.endswith("PASSWORD")):
            self.assertNotIn(password, out)  # passwords are never printed

    def test_running_twice_creates_nothing_new(self):
        run("seed_demo")
        counts = (User.objects.count(), Pallet.objects.count(), Movement.objects.count())
        self.assertGreater(counts[1], 0)

        out, _ = run("seed_demo")

        self.assertEqual((User.objects.count(), Pallet.objects.count(), Movement.objects.count()), counts)
        self.assertIn("0 day(s) seeded, 7 already seeded", out)

    def test_existing_account_is_repaired_and_its_sessions_end(self):
        user = make_user("demo_auditor", Role.TECHNICIAN, is_active=False)
        AuthToken.issue(user)
        run("seed_demo")
        user.refresh_from_db()
        self.assertEqual((user.role, user.is_active), (Role.AUDITOR, True))
        self.assertTrue(user.check_password(ENV["EVAL_AUDITOR_PASSWORD"]))
        self.assertFalse(user.auth_tokens.exists())

    def test_missing_password_skips_that_account_with_a_warning(self):
        env = {k: v for k, v in ENV.items() if k != "EVAL_TECHNICIAN_PASSWORD"}
        _, err = run("seed_demo", env=env)
        self.assertIn("EVAL_TECHNICIAN_PASSWORD is not set", err)
        self.assertFalse(User.objects.filter(username="eval_tech").exists())
        # History is then made by the demo admin instead.
        self.assertEqual(set(Movement.objects.values_list("user__username", flat=True)), {"eval_admin"})


class SampleHistoryTests(TestCase):
    def setUp(self):
        self.operators = [make_user("demo_technician", Role.TECHNICIAN), make_user("demo_admin", Role.ADMIN)]

    def test_history_is_reproducible_and_follows_the_rules(self):
        stats = demo.seed_history(self.operators, now=FIXED_NOW)
        first = snapshot()

        self.assertEqual(stats["days_seeded"], 7)
        self.assertTrue(10 <= Pallet.objects.filter(status="in_stock").count() <= 14)
        self.assertFalse(Movement.objects.filter(location__code="A1").exists())
        self.assertTrue(all(m[0] <= FIXED_NOW for m in first))
        # One movement per pallet event, and every unloaded pallet was loaded earlier.
        self.assertEqual(Movement.objects.filter(type="load").count(), Pallet.objects.count())
        for pallet in Pallet.objects.filter(status="unloaded"):
            self.assertLess(pallet.loaded_at, pallet.unloaded_at)

        demo.delete_demo_stock()
        demo.seed_history(self.operators, now=FIXED_NOW)
        self.assertEqual(snapshot(), first)

    def test_real_pallets_are_never_touched(self):
        tech = self.operators[0]
        real = Pallet.objects.create(
            pallet_number="REAL-1",
            barcode="DEMO00000003",  # clashes with a barcode the generator would use
            product_name="Real stock",
            quantity=5,
            location=Location.objects.get(code="B1"),
            loaded_at=FIXED_NOW - timedelta(days=10),
            loaded_by=tech,
        )
        Movement.objects.create(type="load", pallet=real, location=real.location, user=tech, created_at=real.loaded_at)

        stats = demo.seed_history(self.operators, now=FIXED_NOW)

        real.refresh_from_db()
        self.assertEqual((real.status, real.location.code), ("in_stock", "B1"))
        self.assertEqual(Movement.objects.filter(location__code="B1").count(), 1)  # only the real load
        self.assertEqual(stats["events_skipped"], 1)  # the clashing barcode was skipped, not forced

    def test_cells_used_by_real_pallets_during_the_window_are_avoided(self):
        # A real pallet was in E5 from three days ago until two days ago.
        client = client_for(self.operators[0])
        with mock.patch("django.utils.timezone.now", return_value=FIXED_NOW - timedelta(days=3)):
            client.post("/api/operations/load/", load_body(location="E5"))
        with mock.patch("django.utils.timezone.now", return_value=FIXED_NOW - timedelta(days=2)):
            client.post("/api/operations/unload/", {"location": "E5"})

        stats = demo.seed_history(self.operators, now=FIXED_NOW)

        self.assertEqual(stats["days_seeded"], 7)
        # Demo pallets may use E5 only after the real pallet left it - never overlapping.
        real_unload = Movement.objects.get(type="unload", pallet__pallet_number="P-001").created_at
        self.assertFalse(demo.demo_movements().filter(location__code="E5", created_at__lte=real_unload).exists())

    def test_rerun_on_a_later_day_tops_up_only_the_new_days(self):
        demo.seed_history(self.operators, now=FIXED_NOW)
        before = snapshot()

        stats = demo.seed_history(self.operators, now=FIXED_NOW + timedelta(days=3))

        self.assertEqual((stats["days_already_seeded"], stats["days_seeded"]), (4, 3))
        self.assertEqual(snapshot()[: len(before)], before)  # earlier history unchanged
        self.assertTrue(10 <= Pallet.objects.filter(status="in_stock").count() <= 14)


class ResetDemoTests(TestCase):
    def test_refuses_without_confirmation_flag(self):
        with self.assertRaisesMessage(CommandError, "--yes-really-reset"):
            run("reset_demo")

    @override_settings(DATABASE_URL="postgres://user:secret@example.com/db")
    def test_refuses_hosted_database_without_extra_flag(self):
        with self.assertRaisesMessage(CommandError, "--allow-hosted-database"):
            run("reset_demo", "--yes-really-reset")

    def test_deletes_only_demo_data_then_reseeds(self):
        run("seed_demo")
        tech = User.objects.get(username="eval_tech")
        response = client_for(tech).post("/api/operations/load/", load_body(location="E5"))
        if response.status_code == 409:  # E5 happened to hold a demo pallet
            response = client_for(tech).post("/api/operations/load/", load_body(location="A5"))
        real_id = response.data["pallet"]["id"]

        out, _ = run("reset_demo", "--yes-really-reset")

        self.assertIn("Deleted", out)
        self.assertTrue(Pallet.objects.filter(pk=real_id, status="in_stock").exists())
        self.assertEqual(User.objects.count(), 3)
        self.assertTrue(demo.demo_pallets().exists())  # re-seeded


class ReservedPrefixTests(TestCase):
    def test_load_api_refuses_demo_prefix(self):
        client = client_for(make_user("tech", Role.TECHNICIAN))
        response = client.post("/api/operations/load/", load_body(pallet_number="plt-demo-0001"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("pallet_number", response.data["errors"])
