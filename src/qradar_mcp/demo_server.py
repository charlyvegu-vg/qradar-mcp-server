"""El mismo servidor MCP contra un QRadar inventado, para probar la interfaz sin datos reales.

Todas las direcciones son de los rangos reservados para documentación (RFC 5737).
"""

from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, unquote

import httpx

from . import context
from .client import QRadarClient
from .config import Settings
from .server import main as serve

NOW = int(time.time() * 1000)
HOUR = 3_600_000
IPS = ["192.0.2.15", "192.0.2.77", "198.51.100.23", "198.51.100.140", "203.0.113.9", "203.0.113.200"]
USERS = ["ana.demo", "luis.demo", "svc-backup", "admin.demo", None]
ATTACKS = ["Multiple failed logins followed by a successful one", "Port scan from a remote host",
           "Traffic to an IP with a poor reputation", "Privileged account created outside working hours",
           "Possible data exfiltration over DNS", "Malware detected on a host", "Firewall policy change"]
EVENTS = ["Failed login", "Successful login", "Connection denied", "Connection allowed",
          "DNS query", "Process created", "Account changed"]
SOURCE_NAMES = ["Firewall-Demo", "Windows-Demo", "Linux-Demo", "Proxy-Demo", "DNS-Demo", "VPN-Demo"]

OFFENSES = [
    {"id": 1000 + i, "description": ATTACKS[i % 7], "status": "CLOSED" if i % 6 == 5 else "OPEN",
     "magnitude": 1 + (i * 7) % 10, "severity": 1 + (i * 3) % 10, "credibility": 1 + i % 10, "relevance": 1 + (i * 5) % 10,
     "offense_type": i % 2 * 3, "offense_source": (USERS[i % 4] if i % 2 else IPS[i % 6]),
     "event_count": (i * 7919) % 25_000 + 3, "flow_count": (i * 31) % 90, "start_time": NOW - (i * 5 + 9) * HOUR,
     "last_updated_time": NOW - i * 3 * HOUR - 600_000, "assigned_to": "analyst.demo" if i % 4 == 0 else None,
     "categories": [EVENTS[i % 7], EVENTS[(i + 2) % 7]], "source_count": 1, "device_count": 2, "username_count": i % 3,
     "log_sources": [{"id": 50 + i % 6, "name": SOURCE_NAMES[i % 6], "type_name": "Demo"}], "rules": [{"id": 100500 + i, "type": "CRE_RULE"}]}
    for i in range(64)
]
REASONS = [{"id": 1, "text": "Non-Issue"}, {"id": 2, "text": "False-Positive, Tuned"}, {"id": 3, "text": "Policy Violation"}]
DEMO_USERS = ["analyst.demo", "ana.demo", "luis.demo"]
NOTES: dict[int, list[dict]] = {}
SOURCES = [
    {"id": 50 + i, "name": f"{SOURCE_NAMES[i % 6]}-{i:02d}", "description": "Fictitious source", "type_id": 12, "enabled": i % 9 != 8,
     "status": {"status": ["SUCCESS", "SUCCESS", "SUCCESS", "WARN", "ERROR"][i % 5]},
     "last_event_time": 0 if i % 13 == 12 else NOW - (i % 5) ** 3 * HOUR - i * 1000, "creation_date": NOW - 900 * HOUR}
    for i in range(38)
]
SETS = [
    {"name": name, "element_type": kind, "number_of_elements": count, "timeout_type": "UNKNOWN", "creation_time": NOW - 2000 * HOUR}
    for name, kind, count in [
        ("Demo - Blocked IPs", "IP", 340), ("Demo - Privileged users", "ALNIC", 12), ("Demo - Critical servers", "IP", 28),
        ("Demo - Suspicious domains", "ALNIC", 95), ("Demo - Allowed ports", "PORT", 9), ("Demo - Empty list", "ALN", 0)]
]


def _events(aql: str) -> list[dict]:
    limit = int(re.search(r"LIMIT (\d+)", aql).group(1))
    if "COUNT(" in aql.upper():
        return [{"sourceip": ip, "total": 5400 - n * 811} for n, ip in enumerate(IPS)][:limit]
    rows = [
        {"event_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW / 1000 - i * 47)), "event_name": EVENTS[i * 5 % 7],
         "category_name": "Authentication" if i * 5 % 7 < 2 else "Network", "log_source": SOURCE_NAMES[i % 6], "sourceip": IPS[i % 6],
         "destinationip": IPS[(i * 5 + 1) % 6], "username": USERS[i % 5], "magnitude": 1 + i * 3 % 10, "eventcount": 1 + i % 4,
         "payload": f"<13>demo {SOURCE_NAMES[i % 6]} event={i} action=fictitious"}
        for i in range(600)
    ]
    if ip := re.search(r"sourceip='([^']+)'", aql):
        rows = [r for r in rows if ip.group(1) in (r["sourceip"], r["destinationip"])]
    for column, key in (("QIDNAME(qid)", "event_name"), ("username", "username"), ("LOGSOURCENAME(logsourceid)", "log_source")):
        if found := re.search(re.escape(column) + r" ILIKE '%([^']*)%'", aql):
            rows = [r for r in rows if found.group(1).lower() in (r[key] or "").lower()]
    return rows[:limit]


_searches: dict[str, str] = {}


def _filtered(items: list[dict], params: dict[str, str]) -> list[dict]:
    query = params.get("filter", "")
    if m := re.search(r'status="(\w+)"', query):
        items = [i for i in items if i["status"] == m.group(1)]
    if m := re.search(r"magnitude>=(\d+)", query):
        items = [i for i in items if i["magnitude"] >= int(m.group(1))]
    if m := re.search(r"last_updated_time>(\d+)", query):
        items = [i for i in items if i["last_updated_time"] > int(m.group(1))]
    if m := re.search(r"start_time>(\d+)", query):
        items = [i for i in items if i["start_time"] > int(m.group(1))]
    if m := re.search(r'name ILIKE "%(.*?)%"', query):
        items = [i for i in items if m.group(1).lower() in i["name"].lower()]
    if m := re.search(r"enabled=(true|false)", query):
        items = [i for i in items if i["enabled"] == (m.group(1) == "true")]
    if sort := params.get("sort"):
        items = sorted(items, key=lambda i: i[sort[1:]], reverse=sort[0] == "-")
    return items


def respond(request: httpx.Request) -> httpx.Response:
    path = unquote(request.url.path).removeprefix("/api/")
    params = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
    lists = {"siem/offenses": OFFENSES, "reference_data/sets": SETS,
             "config/event_sources/log_source_management/log_sources": SOURCES}
    if path in lists:
        items = _filtered(lists[path], params)
        first, last = map(int, request.headers["Range"].removeprefix("items=").split("-"))
        return httpx.Response(200, json=items[first : last + 1], headers={"Content-Range": f"items {first}-{last}/{len(items)}"})
    if path == "siem/offense_types":
        return httpx.Response(200, json=[{"id": 0, "name": "Source IP"}, {"id": 3, "name": "Username"}])
    if path == "config/access/users":  # como un token sin permiso de administrador
        return httpx.Response(200, json=[])
    if path == "siem/offense_closing_reasons":
        return httpx.Response(200, json=REASONS)
    if m := re.fullmatch(r"siem/offenses/(\d+)(/notes)?", path):
        found = [o for o in OFFENSES if o["id"] == int(m.group(1))]
        if not found:
            return httpx.Response(404, json={"message": "No existe esa offense"})
        offense = found[0]
        notes = NOTES.setdefault(offense["id"], [{"id": 1, "create_time": NOW - HOUR, "username": "analyst.demo", "note_text": "Fictitious example note."}])
        if m.group(2) and request.method == "POST":
            notes.append({"id": len(notes) + 1, "create_time": int(time.time() * 1000), "username": "api.demo", "note_text": params["note_text"]})
            return httpx.Response(201, json=notes[-1])
        if m.group(2):
            return httpx.Response(200, json=notes)
        if request.method == "POST":
            if "assigned_to" in params and params["assigned_to"] not in DEMO_USERS:
                return httpx.Response(422, json={"message": "The assigned_to user does not exist"})
            offense.update({k: v for k, v in params.items() if k in {"status", "assigned_to"}})
        return httpx.Response(200, json=offense)
    if path.startswith("config/"):
        return httpx.Response(200, json=next((s for s in SOURCES if str(s["id"]) == path.rsplit("/", 1)[1]), {}))
    if path.startswith("reference_data/sets/"):
        found = next((s for s in SETS if s["name"] == path.split("/", 2)[2]), None)
        if not found:
            return httpx.Response(404, json={"message": "No existe ese reference set"})
        data = [{"value": f"198.51.100.{n % 255}" if found["element_type"] == "IP" else f"demo-item-{n}", "source": "demo",
                 "first_seen": NOW - n * HOUR, "last_seen": NOW - n * 60_000} for n in range(found["number_of_elements"])]
        return httpx.Response(200, json={**found, "data": data})
    if path == "ariel/searches":
        search_id = f"demo-{len(_searches)}"
        _searches[search_id] = params["query_expression"]
        # Buscar "slow" simula una consulta que no termina, para probar el tiempo máximo.
        status = "EXECUTE" if "slow" in params["query_expression"].lower() else "COMPLETED"
        return httpx.Response(201, json={"search_id": search_id, "status": status, "record_count": 600})
    if path.startswith("ariel/searches/") and path.count("/") == 2:
        return httpx.Response(200, json={"status": "EXECUTE"})
    if path.endswith("/results"):
        return httpx.Response(200, json={"events": _events(_searches[path.split("/")[2]])})
    if path == "ariel/databases":
        return httpx.Response(200, json=["events", "flows"])
    if path.startswith("ariel/databases/"):
        names = ["starttime", "sourceip", "destinationip", "username", "qid", "logsourceid", "magnitude", "eventcount", "category"]
        return httpx.Response(200, json={"columns": [{"name": n, "argument_type": "OTHER", "indexable": False} for n in names]})
    if path == "help/versions":
        return httpx.Response(200, json=[{"version": "29.0", "deprecated": False}])
    if path == "system/about":
        return httpx.Response(200, json={"external_version": "DEMO", "release_name": "Fictitious data"})
    return httpx.Response(200, json={})


def main() -> None:
    client = QRadarClient(Settings(url="https://qradar.demo.invalid", token="ficticio", max_items=500))
    client._http = httpx.AsyncClient(base_url="https://qradar.demo.invalid/api/", transport=httpx.MockTransport(respond))
    context._client = client
    serve()


if __name__ == "__main__":
    main()
