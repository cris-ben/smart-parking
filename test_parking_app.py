"""Automated tests for Smart Parking Management System web application."""

import http.cookiejar
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from app import create_server
from parking_core import ParkingError, ParkingManager, billable_hours


class TestParkingCore(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.manager = ParkingManager(base_dir=self.tmpdir.name)

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_billable_hours(self):
        t0 = datetime(2026, 12, 10, 10, 0, 0)
        self.assertEqual(billable_hours(t0, t0), 1)
        self.assertEqual(billable_hours(t0, t0 + timedelta(minutes=30)), 1)
        self.assertEqual(billable_hours(t0, t0 + timedelta(hours=2)), 2)
        self.assertEqual(billable_hours(t0, t0 + timedelta(hours=2, minutes=10)), 3)

    def test_entry_space_reuse_and_exit(self):
        t0 = datetime(2026, 12, 10, 9, 0, 0)
        r1 = self.manager.vehicle_entry("mh 12-ab 1234", "Car", now=t0)
        r2 = self.manager.vehicle_entry("KA01CD5678", "Car", now=t0)
        b1 = self.manager.vehicle_entry("DL05XY9999", "Bike", now=t0)

        self.assertEqual(r1["vehicle_number"], "MH12AB1234")
        self.assertEqual(r1["space_label"], "C1")
        self.assertEqual(r2["space_label"], "C2")
        self.assertEqual(b1["space_label"], "B1")

        # Duplicate entry rejected
        with self.assertRaises(ParkingError):
            self.manager.vehicle_entry("MH12AB1234", "Car", now=t0)

        # Exit C1 and verify next car reuses C1
        exit_res = self.manager.vehicle_exit("MH12AB1234", now=t0 + timedelta(hours=2, minutes=5))
        self.assertEqual(exit_res["hours"], 3)
        self.assertEqual(exit_res["fee"], 60)
        self.assertEqual(exit_res["receipt_no"], "R0001")
        self.assertTrue(os.path.exists(os.path.join(self.tmpdir.name, "receipts", "receipt_R0001.txt")))

        r3 = self.manager.vehicle_entry("GJ01ZZ1111", "Car", now=t0 + timedelta(hours=3))
        self.assertEqual(r3["space_label"], "C1")

        # Reload from CSV and verify persistence
        reloaded = ParkingManager(base_dir=self.tmpdir.name)
        status = reloaded.get_status(now=t0 + timedelta(hours=4))
        self.assertEqual(status["occupied"], 3)
        self.assertEqual(status["by_type"]["Car"]["occupied"], 2)
        self.assertEqual(status["by_type"]["Bike"]["occupied"], 1)

    def test_capacity_and_validation(self):
        t0 = datetime(2026, 12, 10, 8, 0, 0)
        for i in range(5):
            self.manager.vehicle_entry(f"BK01AA000{i}", "Bike", now=t0)
        with self.assertRaises(ParkingError):
            self.manager.vehicle_entry("BK01AA9999", "Bike", now=t0)

        with self.assertRaises(ParkingError):
            self.manager.vehicle_entry("AB", "Car", now=t0)

    def test_search_and_reports(self):
        t0 = datetime(2026, 12, 10, 10, 0, 0)
        self.manager.vehicle_entry("MH12AB1234", "Car", now=t0)
        self.manager.vehicle_exit("MH12AB1234", now=t0 + timedelta(hours=1, minutes=15))
        self.manager.vehicle_entry("MH12AB1234", "Car", now=t0 + timedelta(hours=2))
        self.manager.vehicle_entry("MH14BK2222", "Bike", now=t0 + timedelta(hours=2))
        self.manager.vehicle_exit("MH14BK2222", now=t0 + timedelta(hours=3))

        search = self.manager.search_vehicle("mh12ab1234", now=t0 + timedelta(hours=3))
        self.assertTrue(search["parked_now"])
        self.assertEqual(search["total_visits"], 1)
        self.assertEqual(search["total_paid"], 40)

        daily = self.manager.get_daily_report("2026-12-10")
        self.assertEqual(daily["vehicles_served"], 2)
        self.assertEqual(daily["total_earnings"], 50)

        monthly = self.manager.get_monthly_report("2026-12")
        self.assertEqual(monthly["days_with_earnings"], 1)
        self.assertEqual(monthly["total_earnings"], 50)

    def test_damaged_admin_file_denied(self):
        with open(os.path.join(self.tmpdir.name, "admin_password.txt"), "w", encoding="utf-8") as f:
            f.write("corrupt-data")
        self.assertEqual(self.manager.admin_password_state(), "damaged")
        with self.assertRaises(ParkingError):
            self.manager.setup_admin_password("secret123", "secret123")


class TestWebAPI(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.server = create_server(host="127.0.0.1", port=0, data_dir=self.tmpdir.name)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookie_jar)
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmpdir.cleanup()

    def request(self, path, method="GET", payload=None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with self.opener.open(req) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, raw, resp.headers
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            headers = err.headers
            code = err.code
            err.close()
            return code, raw, headers

    def test_full_web_flow(self):
        # Root HTML served
        code, html, _ = self.request("/")
        self.assertEqual(code, 200)
        self.assertIn("Smart Parking Management System", html)

        # Path traversal blocked
        code, _, _ = self.request("/../app.py")
        self.assertIn(code, (403, 404))

        # Entry & Exit via API
        code, raw, _ = self.request(
            "/api/entry",
            method="POST",
            payload={"vehicle_number": "KA05MN4321", "vehicle_type": "Car"},
        )
        self.assertEqual(code, 201)
        self.assertEqual(json.loads(raw)["space_label"], "C1")

        code, raw, _ = self.request("/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["occupied"], 1)

        code, raw, _ = self.request(
            "/api/exit",
            method="POST",
            payload={"vehicle_number": "KA05MN4321"},
        )
        self.assertEqual(code, 200)
        exit_data = json.loads(raw)
        self.assertEqual(exit_data["fee"], 20)

        code, raw, _ = self.request(f"/api/receipts/{exit_data['receipt_no']}")
        self.assertEqual(code, 200)
        self.assertIn("KA05MN4321", json.loads(raw)["receipt_text"])

        # Unauthorized admin endpoints return 401
        code, _, _ = self.request("/api/admin/records")
        self.assertEqual(code, 401)

        # Admin setup, logout, wrong login, valid login, and reports
        code, raw, _ = self.request(
            "/api/admin/setup",
            method="POST",
            payload={"password": "mypassword", "confirm": "mypassword"},
        )
        self.assertEqual(code, 201)
        self.assertTrue(json.loads(raw)["logged_in"])

        code, raw, _ = self.request("/api/admin/records")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["total_collected"], 20)

        code, _, _ = self.request("/api/admin/logout", method="POST", payload={})
        self.assertEqual(code, 200)

        code, _, _ = self.request(
            "/api/admin/login", method="POST", payload={"password": "wrong"}
        )
        self.assertEqual(code, 401)

        code, raw, _ = self.request(
            "/api/admin/login", method="POST", payload={"password": "mypassword"}
        )
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)["logged_in"])

        code, raw, _ = self.request("/api/admin/daily")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["total_earnings"], 20)

        code, raw, _ = self.request("/api/admin/monthly")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["total_earnings"], 20)


if __name__ == "__main__":
    unittest.main()
