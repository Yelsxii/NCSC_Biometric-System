"""Payroll is restricted to the Regional Admin role."""
from contextlib import closing

from app.db import connect
from app.security import hash_password


def upload(client, headers=None):
    return client.post(
        "/api/payroll/preview",
        data={"month": "2026-12"},
        files={"file": ("fictional.xlsx", b"not an Excel workbook")},
        headers=headers or {},
    )


def test_payroll_regional_admin_access(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("PAYROLL_AUTHORIZED_USERS", "different-user")
    assert client.get("/api/me").json()["payroll_access"] is True
    login = client.post("/api/login", json={
        "username": "workspace-test", "password": "local-workspace-test-password"})
    assert login.status_code == 200
    assert login.json()["payroll_access"] is True
    assert upload(client, {"X-CSRF-Token": login.json()["csrf"]}).status_code == 400
    assert upload(client).status_code == 403


def test_payroll_reviewer_employee_and_anonymous_denied(admin, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("PAYROLL_AUTHORIZED_USERS", "reviewer-test,employee-test")
    assert client.post("/api/logout", headers=headers).status_code == 200
    assert upload(client).status_code == 401
    login = client.post("/api/login", json={
        "username": "reviewer-test", "password": "local-reviewer-test-password"})
    assert login.status_code == 200
    assert login.json()["payroll_access"] is False
    assert client.get("/api/me").json()["payroll_access"] is False
    headers = {"X-CSRF-Token": login.json()["csrf"]}
    assert upload(client, headers).status_code == 403
    assert client.post("/api/logout", headers=headers).status_code == 200
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                    ("payroll-test-employee", "Fictional Employee", "Test Division"))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                    ("payroll-test-employee", "employee-test", hash_password("local-employee-test-password")))
    login = client.post("/api/employee-portal/login", json={
        "username": "employee-test", "password": "local-employee-test-password"})
    assert login.status_code == 200
    assert "payroll_access" not in login.json()
    assert client.get("/api/me").status_code == 401
    assert upload(client, {"X-CSRF-Token": login.json()["csrf"]}).status_code == 401
