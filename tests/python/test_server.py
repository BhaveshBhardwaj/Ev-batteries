"""The web server. Tests that analyse telemetry are skipped if the C++ tool isn't built."""

import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from backend import server

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = (ROOT / "data" / "sample_fleet_certified.csv").read_text(encoding="utf-8")
needs_cli = pytest.mark.skipif(server.find_cli() is None, reason="the C++ tool is not built")


@pytest.fixture(scope="module")
def port():
    with ThreadingHTTPServer(("127.0.0.1", 0), server.BatteryPassportHandler) as httpd:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        yield httpd.server_address[1]
        httpd.shutdown()


def call(port, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    connection.request(method, path, body, headers or {})
    response = connection.getresponse()
    return response.status, response.read()


def certify(port, **fields):
    status, body = call(port, "POST", "/api/certify", json.dumps({"telemetry_csv": SAMPLE} | fields))
    return status, json.loads(body)


def test_frontend_is_served(port):
    assert call(port, "GET", "/frontend/")[0] == 200
    assert call(port, "GET", "/frontend/app.js")[0] == 200


@pytest.mark.parametrize("path", ["../backend/server.py", "..%2fREADME.md", "/etc/passwd", "C:/Windows/win.ini"])
def test_other_files_are_not_served(port, path):
    assert call(port, "GET", f"/frontend/{path}")[0] == 404


@pytest.mark.parametrize(
    "fields",
    [
        {"bpan_id": "../../evil"},
        {"nominal_capacity_ah": "many"},
        {"nominal_capacity_ah": "nan"},
        {"series_cells": 0},
        {"chemistry": "LEAD"},
        {"profile": "rocket"},
        {"telemetry_csv": ""},
    ],
)
def test_invalid_requests_are_refused(port, fields):
    status, body = certify(port, **fields)
    assert status == 400 and body["error"]


def test_broken_and_large_bodies_are_refused(port):
    assert call(port, "POST", "/api/certify", "{")[0] == 400
    assert call(port, "POST", "/api/certify", "[1]", {"Content-Type": "application/json"})[0] == 400
    assert call(port, "POST", "/api/certify")[0] == 400
    assert call(port, "POST", "/api/certify", headers={"Content-Length": "99999999"})[0] == 413


@needs_cli
def test_telemetry_is_analysed(port):
    status, body = certify(port, bpan_id="TEST-1")
    assert status == 200
    assert body["certificate"]["bpan_metadata"]["bpan_id"] == "TEST-1"
    valuation = body["certificate"]["certified_health_valuation"]
    assert 50 < valuation["certified_soh_pct"] <= 100
    assert "NOT AN OFFICIAL DOCUMENT" in body["report"]


@needs_cli
def test_unreadable_telemetry_is_an_error(port):
    status, body = certify(port, telemetry_csv="hello")
    assert status == 422 and body["error"]
