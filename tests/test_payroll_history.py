"""Historical originals remain private and read-only."""
from app.payroll_history import archive_items, archive_file


def test_archive_listing_and_access(admin, tmp_path, monkeypatch):
    client, headers = admin
    monkeypatch.setenv("PAYROLL_ARCHIVE_DIR", str(tmp_path))
    (tmp_path / "2026-01.xlsx").write_bytes(b"fictional workbook")
    (tmp_path / "2026-09-special.xlsx").write_bytes(b"fictional special workbook")
    (tmp_path / "unrelated.txt").write_text("not a source")
    assert archive_file("../2026-01.xlsx") is None
    assert len(archive_items()) == 2
    response = client.get("/api/payroll/history")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["items"][0]["special"] is True
    assert client.get("/api/payroll/history/2026-01.xlsx/file").content == b"fictional workbook"
    assert client.get("/api/payroll/history/2026-01.xlsx/preview").status_code == 400
    assert client.get("/api/payroll/history/2026-09-special.xlsx/preview").status_code == 400
    assert client.post("/api/logout", headers=headers).status_code == 200
    assert client.get("/api/payroll/history").status_code == 401
    login = client.post("/api/login", json={"username":"reviewer-test","password":"local-reviewer-test-password"})
    assert login.status_code == 200
    for url in ("/api/payroll/history", "/api/payroll/history/2026-01.xlsx/file",
                "/api/payroll/history/2026-01.xlsx/preview"):
        assert client.get(url).status_code == 403
