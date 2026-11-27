from datetime import datetime
from zoneinfo import ZoneInfo

from rest_framework.test import APITestCase

from warehouse.models import Pallet, Role
from warehouse.services import occupancy_history

from .helpers import client_for, load_body, make_user, make_pallet

IST = ZoneInfo("Asia/Kolkata")  # settings.TIME_ZONE default


def ist(day, hour=0, minute=0, second=0, microsecond=0):
    return datetime(2026, 11, day, hour, minute, second, microsecond, tzinfo=IST)


class OccupancyHistoryTests(APITestCase):
    def test_seven_daily_values_from_known_pallet_times(self):
        user = make_user("tech", Role.TECHNICIAN)
        now = ist(28, 15, 0)  # "today" is 28 Nov, 3pm

        # In stock for the whole window.
        make_pallet(user, "P1", location="B1", loaded_at=ist(20, 10))
        # In stock end of 23rd and 24th; unloaded at noon on the 25th.
        make_pallet(user, "P2", loaded_at=ist(23, 9), unloaded_at=ist(25, 12))
        # Loaded half a second before midnight: counts for the 24th.
        make_pallet(user, "P3", location="C1", loaded_at=ist(24, 23, 59, 59, 500_000))
        # Unloaded exactly at midnight starting the 27th: still there at end of the 26th.
        make_pallet(user, "P4", loaded_at=ist(26, 8), unloaded_at=ist(27, 0))
        # Loaded this morning, still in stock: counts today.
        make_pallet(user, "P5", location="D1", loaded_at=ist(28, 10))
        # Loaded and unloaded earlier today: not counted today.
        make_pallet(user, "P6", loaded_at=ist(28, 14), unloaded_at=ist(28, 14, 30))
        # Gone at 1am on the first day of the window: never counted.
        make_pallet(user, "P7", loaded_at=ist(21, 22), unloaded_at=ist(22, 1))

        history = occupancy_history(days=7, now=now)

        self.assertEqual(
            [(h["date"], h["occupied"], h["free"]) for h in history],
            [
                ("2026-11-22", 1, 23),  # P1
                ("2026-11-23", 2, 22),  # P1 P2
                ("2026-11-24", 3, 21),  # P1 P2 P3
                ("2026-11-25", 2, 22),  # P1 P3
                ("2026-11-26", 3, 21),  # P1 P3 P4
                ("2026-11-27", 2, 22),  # P1 P3
                ("2026-11-28", 3, 21),  # P1 P3 P5
            ],
        )
        # Today's value equals the live occupied count.
        self.assertEqual(history[-1]["occupied"], Pallet.objects.filter(status="in_stock").count())

    def test_dashboard_today_matches_live_totals(self):
        tech = make_user("tech", Role.TECHNICIAN)
        tech_client = client_for(tech)
        tech_client.post("/api/operations/load/", load_body(location="B2"))
        tech_client.post("/api/operations/load/", load_body(location="C2", pallet_number="P-2", barcode="B-2"))
        tech_client.post("/api/operations/unload/", {"location": "C2"})

        response = client_for(make_user("aud", Role.AUDITOR)).get("/api/dashboard/")

        self.assertEqual(response.status_code, 200)
        data = response.data
        self.assertEqual(data["totals"], {"storage_locations": 24, "occupied": 1, "free": 23})
        self.assertEqual(len(data["history"]), 7)
        self.assertEqual((data["history"][-1]["occupied"], data["history"][-1]["free"]), (1, 23))
        self.assertEqual([p["location"] for p in data["pallets_in_stock"]], ["B2"])
        self.assertEqual(data["pallets_in_stock"][0]["days_in_stock"], 0)
        self.assertEqual([m["type"] for m in data["recent_movements"]], ["unload", "load", "load"])
        self.assertIn("end of that day", data["definition"])
