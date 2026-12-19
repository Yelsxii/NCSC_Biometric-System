"""Independent salary checks on fictional records only."""
import os
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal
from unittest.mock import patch

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from app.db import connect, initialize
from app.payroll_rates import RATES, monthly_rate, salary_check
from app.payroll_salary import attach_history, history_check, salary_router


class SalaryRatesTests(unittest.TestCase):
    def test_four_tranches(self):
        for year, amount in enumerate((38413, 40208, 42178, 44148), 2024):
            self.assertEqual(monthly_rate(year, 15, 1), Decimal(amount))
            self.assertEqual(len(RATES[year]), 34)
            for sg, steps in enumerate(RATES[year][1:], 1):
                self.assertEqual(len(steps), 2 if sg == 33 else 8)
                self.assertEqual(list(steps), sorted(set(steps)))
        self.assertEqual(monthly_rate(2026, 33, 2), Decimal("462329"))
        self.assertEqual(monthly_rate(2026, 15, 8), Decimal("45202"))
        self.assertIsNone(monthly_rate(2026, 33, 3))
        self.assertIsNone(monthly_rate(2028, 15, 1))

    def test_basic_difference_and_unknown_year(self):
        check, issue = salary_check(2026, 15, 1, Decimal("42178.01"), "J17")
        self.assertEqual(check["status"], "difference")
        self.assertIn("J17", issue)
        self.assertEqual(salary_check(2028, 15, 1, Decimal("42178"), "J17")[0]["status"], "unavailable")
        self.assertEqual(salary_check(2026, 33, 3, Decimal("42178"), "J17")[0]["status"], "invalid")


class SalaryHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, DATABASE_PATH=os.path.join(temp.name, "fictional.sqlite3"))
        env.start()
        self.addCleanup(env.stop)
        initialize()
        with closing(connect()) as con, con:
            con.execute("INSERT INTO users(username,password_hash,role) VALUES('QA','unused','admin')")
        self.user = {"id": 1, "role": "admin"}

        def require_admin():
            if self.user["role"] != "admin":
                raise HTTPException(403)
            return self.user

        def require_token(request: Request):
            if request.headers.get("x-csrf-token") != "test":
                raise HTTPException(403)

        app = FastAPI()
        app.include_router(salary_router(require_admin, require_token))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.payload = dict(employee_no="QA-001", sg=15, step=1, effective="2026-12-01",
                            month="2026-12", workbook_sg=15, workbook_step=1, reference="Test order 001")

    def save(self, token="test", **changes):
        return self.client.post("/api/payroll/salary-history", json={**self.payload, **changes},
                                headers={"X-CSRF-Token":token})

    def test_permissions_and_validation(self):
        self.assertEqual(self.save(token="").status_code, 403)
        self.user["role"] = "reviewer"
        self.assertEqual(self.save().status_code, 403)
        self.user["role"] = "admin"
        for bad in (dict(sg=33, step=3), dict(sg=True), dict(step=0), dict(reference="  "),
                    dict(effective="2026-02-30"), dict(employee_no=" "), dict(effective="2028-01-01")):
            self.assertEqual(self.save(**bad).status_code, 422)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM payroll_salary_changes").fetchone()[0], 0)

    def test_before_after_duplicate_and_mid_month(self):
        self.assertEqual(self.save().status_code, 201)
        self.assertEqual(self.save(employee_no="qa-001", sg=16).status_code, 409)
        self.assertEqual(self.save(effective="2025-03-01", sg=11).status_code, 201)
        response = self.save(effective="2027-04-05", sg=16)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.headers["cache-control"], "no-store")
        rec = response.json()["records"]
        self.assertIsNone(response.json()["history_issue"])
        self.assertEqual([r["sg"] for r in rec], [16, 15, 11])
        self.assertIsNone(history_check(rec, "2024-12", 8, 1))
        self.assertIsNone(history_check(rec, "2026-10", 11, 1))
        self.assertIsNone(history_check(rec, "2026-12", 15, 1))
        self.assertIn("during", history_check(rec, "2027-04", 16, 1))
        self.assertIn("2027-04-05", history_check(rec, "2027-05", 15, 1))

    def test_month_defaults_without_manual_reference(self):
        payload = {key: value for key, value in self.payload.items()
                   if key not in ("effective", "reference")}
        payload.update(sg=16)
        response = self.client.post("/api/payroll/salary-history", json=payload,
                                    headers={"X-CSRF-Token": "test"})
        self.assertEqual(response.status_code, 201)
        record = response.json()["records"][0]
        self.assertEqual(record["effective"], "2026-12-01")
        self.assertEqual(record["reference"], "Payroll review (2026-12)")
        self.assertIn("Check the workbook", response.json()["history_issue"])
        self.assertEqual(self.client.post("/api/payroll/salary-history", json=payload,
                                         headers={"X-CSRF-Token": "test"}).status_code, 409)

    def test_unchanged_adjustment_creates_no_record(self):
        payload = {key: value for key, value in self.payload.items()
                   if key not in ("effective", "reference")}
        post = lambda values: self.client.post("/api/payroll/salary-history", json=values,
                                               headers={"X-CSRF-Token":"test"})
        self.assertEqual(post(payload).status_code, 409)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM payroll_salary_changes").fetchone()[0], 0)
        self.assertEqual(post({**payload, "step":2}).status_code, 201)
        # Recorded grade/step, rather than a stale workbook, is now the baseline.
        self.assertEqual(post({**payload, "month":"2027-01", "step":2}).status_code, 409)
        self.assertEqual(post({**payload, "month":"2027-01", "step":1}).status_code, 201)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM payroll_salary_changes").fetchone()[0], 2)

    def test_read_only_preview_preserves_employee_and_amounts(self):
        self.assertEqual(self.save().status_code, 201)
        initialize()
        def preview(month):
            return attach_history({"month":month, "rows":[
                dict(employee_no=code, sg=11, step=1, basic="31705.00", issues=[], review_details=[])
                for code in ("QA-001","QA-002")]})
        self.assertEqual(preview("2026-11")["review_count"], 0)
        now = preview("2026-12")
        self.assertEqual(now["review_count"], 1)
        self.assertEqual(now["rows"][0]["sg"], 11)
        self.assertEqual(now["rows"][0]["basic"], "31705.00")
        self.assertEqual(now["rows"][1]["salary_history"], [])
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM payroll_salary_changes").fetchone()[0], 1)
