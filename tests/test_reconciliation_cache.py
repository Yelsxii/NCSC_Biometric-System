"""Regression coverage for the private, versioned reconciliation cache."""
import pytest
from app import dtr_reconciliation as reconciliation


def test_reconciliation_cache_reuses_decode_and_invalidates(tmp_path, monkeypatch):
    path = tmp_path / "reconciliation.json"
    path.write_bytes(b"first")
    monkeypatch.setattr(reconciliation, "reconciliation_path", lambda: path)
    monkeypatch.setattr(reconciliation, "_CACHE_KEY", None)
    monkeypatch.setattr(reconciliation, "_CACHE_PEOPLE", None)
    calls = []

    def decode(raw):
        calls.append(raw)
        if raw == b"invalid":
            raise ValueError("invalid file")
        return {
            "1": ("Example Employee", {
                "2026-11-30": {"data": {"times": {"pm_out": raw.decode()}}},
                "2026-12-01": {"data": {"times": {"pm_out": raw.decode()}}},
            }),
            "2": ("Other Employee", {}),
        }

    monkeypatch.setattr(reconciliation, "_decode", decode)
    get = reconciliation.local_reconciliation
    first = get("1", "Example Employee", "2026-12-01", "2026-12-01")
    assert list(first) == ["2026-12-01"]
    first["2026-12-01"]["data"]["times"]["pm_out"] = "mutated"
    assert get("1", "Example Employee")["2026-12-01"]["data"]["times"]["pm_out"] == "first"
    assert get("2", "Other Employee") == {}
    assert get("1", "Wrong Employee") == {}
    assert calls == [b"first"]
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"second")
    replacement.replace(path)
    assert get("1", "Example Employee")["2026-12-01"]["data"]["times"]["pm_out"] == "second"
    assert calls == [b"first", b"second"]
    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="invalid file"):
        get("1", "Example Employee")
    path.unlink()
    assert get("1", "Example Employee") == {}
