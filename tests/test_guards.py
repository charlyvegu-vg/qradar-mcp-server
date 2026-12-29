import pytest

from qradar_mcp.guards import GuardError, check_request, check_write, clamp_limit, sanitize_aql


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "siem/offenses"),
        ("GET", "/api/siem/offenses/12"),
        ("GET", "ariel/searches/abc-123/results"),
        ("POST", "ariel/searches"),
        ("DELETE", "ariel/searches/abc-123"),
        ("POST", "siem/offenses/12"),
        ("POST", "siem/offenses/12/notes"),
    ],
)
def test_allowed(method, path):
    check_request(method, path)


@pytest.mark.parametrize(
    "method,path",
    [
        ("DELETE", "siem/offenses/12"),
        ("POST", "siem/offenses"),
        ("POST", "siem/offense_closing_reasons"),
        ("DELETE", "reference_data/sets/foo"),
        ("PUT", "siem/offenses/1"),
        ("GET", "config/access/user_roles"),
        ("POST", "config/access/users"),
        ("GET", "siem/offenses/../config"),
        ("GET", "siem/offenses?x=1"),
    ],
)
def test_blocked(method, path):
    with pytest.raises(GuardError):
        check_request(method, path)


@pytest.mark.parametrize("path,params", [
    ("siem/offenses/1", {"status": "CLOSED", "closing_reason_id": 1, "fields": "id"}),
    ("siem/offenses/1", {"assigned_to": "ana.demo"}),
    ("siem/offenses/1/notes", {"note_text": "x"}),
])
def test_cambios_permitidos(path, params):
    check_write(path, params)


@pytest.mark.parametrize("path,params", [
    ("siem/offenses/1", {"status": "HIDDEN", "closing_reason_id": 1}),
    ("siem/offenses/1", {"status": "CLOSED"}),
    ("siem/offenses/1", {"protected": "true"}),
    ("siem/offenses/1", {"assigned_to": "a", "status": "CLOSED", "closing_reason_id": 1}),
    ("siem/offenses/1", {}),
    ("siem/offenses/1/notes", {"assigned_to": "a"}),
])
def test_otros_cambios_bloqueados(path, params):
    with pytest.raises(GuardError):
        check_write(path, params)


def test_clamp_limit():
    assert clamp_limit(None, 50) == 50
    assert clamp_limit(10, 50) == 10
    assert clamp_limit(500, 50) == 50


def test_aql_adds_limit_before_time_clause():
    q = sanitize_aql("SELECT sourceip FROM events LAST 24 HOURS", 1000, 7)
    assert q == "SELECT sourceip FROM events LIMIT 1000 LAST 24 HOURS"


def test_aql_caps_limit():
    q = sanitize_aql("select * from events limit 99999 last 1 days", 1000, 7)
    assert "limit 1000" in q


def test_aql_keeps_small_limit_and_start_stop():
    q = sanitize_aql(
        "SELECT * FROM events LIMIT 5 START '2026-12-01 00:00' STOP '2026-12-02 00:00'", 1000, 7
    )
    assert "LIMIT 5" in q


@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM events",  # sin ventana de tiempo
        "SELECT * FROM events LAST 30 DAYS",  # ventana demasiado grande
        "DELETE FROM events LAST 1 HOURS",
        "SELECT 1 FROM events LAST 1 HOURS; SELECT 2 FROM events LAST 1 HOURS",
        "",
    ],
)
def test_aql_rejected(query):
    with pytest.raises(GuardError):
        sanitize_aql(query, 1000, 7)
