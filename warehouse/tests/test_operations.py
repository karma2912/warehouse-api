from unittest import mock

from rest_framework.test import APITestCase

from warehouse import services
from warehouse.models import Movement, Pallet, Role

from .helpers import client_for, load_body, make_user

LOAD = "/api/operations/load/"
UNLOAD = "/api/operations/unload/"


class OperationTestCase(APITestCase):
    def setUp(self):
        self.tech = make_user("tech", Role.TECHNICIAN)
        self.client = client_for(self.tech)

    def cell(self, code):
        cells = {c["code"]: c for c in self.client.get("/api/locations/").data}
        return cells[code]


class MapTests(OperationTestCase):
    def test_map_lists_25_cells_in_row_then_column_order(self):
        cells = self.client.get("/api/locations/").data
        self.assertEqual(len(cells), 25)
        self.assertEqual([c["code"] for c in cells[:6]], ["A1", "B1", "C1", "D1", "E1", "A2"])
        self.assertEqual(cells[0]["state"], "transfer")
        self.assertEqual(sum(c["state"] == "free" for c in cells), 24)

    def test_map_query_count_does_not_grow_with_pallets(self):
        for i, code in enumerate(["B1", "C1", "D1", "E1"]):
            self.client.post(LOAD, load_body(pallet_number=f"P-{i}", barcode=f"B-{i}", location=code))
        # 1 token lookup + 1 locations + 1 prefetch of in-stock pallets (with loaded_by).
        with self.assertNumQueries(3):
            self.client.get("/api/locations/")


class LoadTests(OperationTestCase):
    def test_load_occupies_location_and_writes_movement(self):
        response = self.client.post(LOAD, load_body(location="b2", product_name="  Bottled water  "))

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["location"]["state"], "occupied")
        self.assertEqual(response.data["pallet"]["product_name"], "Bottled water")  # trimmed
        cell = self.cell("B2")
        self.assertEqual(cell["state"], "occupied")
        self.assertEqual(cell["pallet"]["pallet_number"], "P-001")

        movement = Movement.objects.get()
        self.assertEqual(
            (movement.type, movement.location.code, movement.user, movement.pallet.pallet_number),
            ("load", "B2", self.tech, "P-001"),
        )

    def test_load_into_occupied_location_is_409(self):
        self.client.post(LOAD, load_body())
        response = self.client.post(LOAD, load_body(pallet_number="P-002", barcode="other"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "location_occupied")
        self.assertEqual(Pallet.objects.count(), 1)

    def test_load_into_transfer_point_is_rejected(self):
        response = self.client.post(LOAD, load_body(location="A1"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "transfer_point_not_allowed")

    def test_load_into_unknown_location_is_400(self):
        response = self.client.post(LOAD, load_body(location="F9"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("location", response.data["errors"])

    def test_bad_quantities_are_400(self):
        for quantity in [0, -5, 2.5, "10", True, None, 100_001]:
            with self.subTest(quantity=quantity):
                response = self.client.post(LOAD, load_body(quantity=quantity))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data["code"], "validation_error")
                self.assertIn("quantity", response.data["errors"])
        self.assertEqual(Pallet.objects.count(), 0)

    def test_blank_and_missing_fields_are_400(self):
        response = self.client.post(LOAD, load_body(pallet_number="   ", barcode="has space", product_name=""))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.data["errors"]), {"pallet_number", "barcode", "product_name"})

    def test_duplicate_in_stock_pallet_number_or_barcode_is_409(self):
        self.client.post(LOAD, load_body(location="B2"))

        response = self.client.post(LOAD, load_body(location="C3", barcode="different"))
        self.assertEqual((response.status_code, response.data["code"]), (409, "duplicate_pallet_number"))

        response = self.client.post(LOAD, load_body(location="C3", pallet_number="P-999"))
        self.assertEqual((response.status_code, response.data["code"]), (409, "duplicate_barcode"))

    def test_same_pallet_number_can_be_loaded_again_after_unload(self):
        self.client.post(LOAD, load_body(location="B2"))
        self.client.post(UNLOAD, {"location": "B2"})
        response = self.client.post(LOAD, load_body(location="C3"))
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Pallet.objects.filter(pallet_number="P-001").count(), 2)

    def test_database_constraint_turns_a_race_into_409(self):
        """
        Simulate two requests racing: the second one's application check runs before
        the first one commits, so only the partial unique index can stop it.
        """
        self.client.post(LOAD, load_body(location="B2"))
        real_check = services._load_conflict
        calls = []

        def check_that_misses_the_race(*args):
            calls.append(args)
            return None if len(calls) == 1 else real_check(*args)

        with mock.patch.object(services, "_load_conflict", side_effect=check_that_misses_the_race):
            response = self.client.post(LOAD, load_body(location="B2", pallet_number="P-2", barcode="B-2"))

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["code"], "location_occupied")
        self.assertEqual(Pallet.objects.filter(location__code="B2").count(), 1)
        self.assertEqual(Movement.objects.count(), 1)  # the failed load left no movement


class UnloadTests(OperationTestCase):
    def setUp(self):
        super().setUp()
        self.pallet_id = self.client.post(LOAD, load_body(location="D4")).data["pallet"]["id"]

    def test_unload_frees_location_and_writes_movement(self):
        response = self.client.post(UNLOAD, {"location": "D4"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["location"]["state"], "free")
        self.assertEqual(self.cell("D4")["state"], "free")

        pallet = Pallet.objects.get(pk=self.pallet_id)
        self.assertEqual(pallet.status, Pallet.Status.UNLOADED)
        self.assertIsNone(pallet.location)
        self.assertEqual(pallet.unloaded_by, self.tech)
        self.assertIsNotNone(pallet.unloaded_at)

        movement = Movement.objects.filter(type="unload").get()
        self.assertEqual((movement.location.code, movement.pallet_id), ("D4", self.pallet_id))

    def test_unload_empty_location_is_409(self):
        response = self.client.post(UNLOAD, {"location": "E5"})
        self.assertEqual((response.status_code, response.data["code"]), (409, "location_empty"))

    def test_unload_transfer_point_is_409(self):
        response = self.client.post(UNLOAD, {"location": "A1"})
        self.assertEqual((response.status_code, response.data["code"]), (409, "transfer_point_not_allowed"))

    def test_unload_with_stale_pallet_id_changes_nothing(self):
        response = self.client.post(UNLOAD, {"location": "D4", "pallet_id": self.pallet_id + 1})
        self.assertEqual((response.status_code, response.data["code"]), (409, "pallet_mismatch"))
        self.assertEqual(Pallet.objects.get(pk=self.pallet_id).status, Pallet.Status.IN_STOCK)
