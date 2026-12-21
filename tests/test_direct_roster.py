"""Direct K14 roster discovery uses only local names and never grants access."""
from contextlib import closing

from app.db import connect, initialize
from app.device_access import authorized_ids
from app.k14_sync import sync_direct_roster, _ROSTER_BRIDGE


def test_direct_roster_discovery_and_rename(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "roster.sqlite3"))
    monkeypatch.setenv("K14_ROSTER_DISCOVERY_ENABLED", "true")
    monkeypatch.setenv("K14_ROSTER_SOURCE", "device")
    monkeypatch.setenv("K14_ROSTER_EXCLUDED_IDS", "91")
    monkeypatch.setenv("K14_HOST", "192.168.254.201")
    monkeypatch.setenv("K14_PORT", "4370")
    python = tmp_path / "reader.exe"
    python.touch()
    monkeypatch.setenv("K14_POLLER_PYTHON", str(python))
    initialize()
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,name_source) VALUES('1','Verified Name','manual')")
        before = authorized_ids(con)
    rows = [["1", "Abbreviated"], ["91", "Excluded"], ["92", "Newname"]]
    def frames(*args, **kwargs):
        yield {"phase":"roster","snapshot":rows}
        yield {"phase":"done","live":None}
    monkeypatch.setattr(_ROSTER_BRIDGE,"exchange",frames)
    assert sync_direct_roster() == 1
    assert sync_direct_roster() == 0
    rows[2][1] = "Updatedname"
    assert sync_direct_roster() == 1
    with closing(connect()) as con:
        assert con.execute("SELECT display_name FROM employees WHERE employee_code='1'").fetchone()[0] == "Verified Name"
        assert con.execute("SELECT display_name FROM employees WHERE employee_code='92'").fetchone()[0] == "Updatedname"
        assert con.execute("SELECT 1 FROM employees WHERE employee_code='91'").fetchone() is None
        assert authorized_ids(con) == before
        assert con.execute("SELECT COUNT(*) FROM punches").fetchone()[0] == 0
    monkeypatch.setenv("K14_ROSTER_DISCOVERY_ENABLED", "false")
    assert sync_direct_roster() == 0
