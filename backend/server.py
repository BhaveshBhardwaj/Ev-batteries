"""Local web server: serves the frontend and runs the C++ command line tool on uploaded telemetry.

Uses only the Python standard library. It has no login, so it only listens on this computer.
"""

import argparse
import http.server
import json
import math
import mimetypes
import os
import re
import subprocess
import tempfile
import urllib.parse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
MAX_BODY_BYTES = 20 * 1024 * 1024
CLI_TIMEOUT_S = 15

# The id becomes part of a file name.
BPAN_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
LABEL = re.compile(r"[A-Za-z0-9 ._/-]{1,64}")


def find_cli():
    """The tool that was built last, or EV_BATTERY_CLI if that is set."""
    configured = os.environ.get("EV_BATTERY_CLI")
    if configured:
        return Path(configured)
    name = "ev_battery_cli.exe" if os.name == "nt" else "ev_battery_cli"
    builds = [path for path in PROJECT_ROOT.glob(f"build*/**/{name}") if path.is_file()]
    return max(builds, key=lambda path: path.stat().st_mtime, default=None)


INDIAN_VEHICLE_PROFILES = {
    "ola_s1_lfp": {
        "name": "Ola S1 Pro / Air (Commercial Delivery)",
        "chemistry": "LFP",
        "series_cells": 16,
        "nominal_capacity_ah": 30.0,
        "nominal_voltage_v": 51.2,
        "vehicle_category": "2W",
        "default_bpan": "IN-BPAN-2W-LFP-OLA01"
    },
    "ather_450x_nmc": {
        "name": "Ather 450X Gen 3 (Urban Micro-Mobility)",
        "chemistry": "NMC",
        "series_cells": 14,
        "nominal_capacity_ah": 58.0,
        "nominal_voltage_v": 51.8,
        "vehicle_category": "2W",
        "default_bpan": "IN-BPAN-2W-NMC-ATH02"
    },
    "tvs_iqube_nmc": {
        "name": "TVS iQube Electric (Commuter Fleet)",
        "chemistry": "NMC",
        "series_cells": 14,
        "nominal_capacity_ah": 60.0,
        "nominal_voltage_v": 50.4,
        "vehicle_category": "2W",
        "default_bpan": "IN-BPAN-2W-NMC-TVS03"
    },
    "blusmart_3w_lfp": {
        "name": "BluSmart Commercial 3W / Mahindra Treo",
        "chemistry": "LFP",
        "series_cells": 16,
        "nominal_capacity_ah": 150.0,
        "nominal_voltage_v": 51.2,
        "vehicle_category": "3W",
        "default_bpan": "IN-BPAN-3W-LFP-BLU04"
    },
    "zypp_cargo_lfp": {
        "name": "Zypp Cargo Delivery Swap Pack",
        "chemistry": "LFP",
        "series_cells": 16,
        "nominal_capacity_ah": 32.0,
        "nominal_voltage_v": 51.2,
        "vehicle_category": "2W",
        "default_bpan": "IN-BPAN-2W-LFP-ZYP05"
    },
    "nasa_single_cell": {
        "name": "Laboratory Reference 18650 Single Cell (NASA PCoE)",
        "chemistry": "NMC",
        "series_cells": 1,
        "nominal_capacity_ah": 2.0,
        "nominal_voltage_v": 4.2,
        "vehicle_category": "LAB",
        "default_bpan": "IN-BPAN-LAB-NMC-B0005"
    }
}


class RequestError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _number(request, names, default, low, high):
    value = next((request[name] for name in names if request.get(name) not in (None, "")), default)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise RequestError(f"{names[0]} must be a number") from None
    if not (math.isfinite(number) and low <= number <= high):
        raise RequestError(f"{names[0]} must be between {low:g} and {high:g}")
    return number


def _text(request, names, default, pattern):
    value = next((request[name] for name in names if request.get(name)), default)
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise RequestError(f"{names[0]} has characters that are not allowed, or is too long")
    return value


def parse_request(body, content_type, query):
    """Reads a request. The body is JSON with a telemetry_* field, or the telemetry itself."""
    text = body.decode("utf-8", errors="replace")
    if "application/json" in content_type or text.lstrip().startswith("{"):
        try:
            request = json.loads(text)
        except ValueError as error:
            raise RequestError(f"Invalid JSON: {error}") from None
        if not isinstance(request, dict):
            raise RequestError("The JSON body must be an object")
    else:
        request = {"telemetry_raw": text}
    for name, values in urllib.parse.parse_qs(query).items():
        request[name] = values[0]

    telemetry = next(
        (request[name] for name in ("telemetry_csv", "telemetry_json", "telemetry_raw") if request.get(name)),
        None,
    )
    if isinstance(telemetry, (list, dict)):
        telemetry = json.dumps(telemetry)
    if not isinstance(telemetry, str):
        raise RequestError("telemetry_csv, telemetry_json or telemetry_raw is missing")

    name = request.get("profile") or request.get("vehicle") or "ola_s1_lfp"
    profile = INDIAN_VEHICLE_PROFILES.get(name) if isinstance(name, str) else None
    if profile is None:
        raise RequestError(f"Unknown profile, choose one of {', '.join(INDIAN_VEHICLE_PROFILES)}")

    chemistry = _text(request, ["chemistry"], profile["chemistry"], LABEL).upper()
    if chemistry not in ("LFP", "NMC"):
        raise RequestError("chemistry must be LFP or NMC")
    options = {
        "--bpan-id": _text(request, ["bpan_id"], profile["default_bpan"], BPAN_ID),
        "--serial": _text(request, ["serial_number"], "UNKNOWN", LABEL),
        "--chemistry": chemistry,
        "--category": _text(request, ["vehicle_category", "category"], profile["vehicle_category"], LABEL),
        "--capacity": _number(
            request, ["nominal_capacity_ah", "nominal_capacity", "capacity"], profile["nominal_capacity_ah"], 0.1, 2000
        ),
        "--voltage": _number(
            request, ["nominal_voltage_v", "nominal_voltage", "voltage"], profile["nominal_voltage_v"], 1, 1500
        ),
        "--cells": int(_number(request, ["series_cells", "cells"], profile["series_cells"], 1, 400)),
        "--efc": _number(request, ["lifetime_efc", "efc"], 120.0, 0, 20000),
    }
    return telemetry, options


def certify(telemetry, options):
    cli = find_cli()
    if cli is None or not cli.is_file():
        raise RequestError("The C++ tool is not built. See Build in README.md", 503)

    suffix = ".json" if telemetry.lstrip().startswith(("[", "{")) else ".csv"
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder, f"telemetry{suffix}")
        source.write_text(telemetry, encoding="utf-8")
        command = [str(cli), "--input", str(source), "--format", "both", "--out", folder]
        for name, value in options.items():
            command += [name, str(value)]
        try:
            process = subprocess.run(
                command, capture_output=True, encoding="utf-8", errors="replace", timeout=CLI_TIMEOUT_S
            )
        except subprocess.TimeoutExpired:
            raise RequestError(f"The analysis took longer than {CLI_TIMEOUT_S} seconds", 504) from None

        certificate = Path(folder, f"{options['--bpan-id']}_certificate.json")
        if not certificate.is_file():
            lines = [line for line in process.stderr.splitlines() if line.startswith("[ERROR]")]
            raise RequestError(lines[0][8:] if lines else "The telemetry could not be analysed", 422)
        data = json.loads(certificate.read_text(encoding="utf-8"))
        report = Path(folder, f"{options['--bpan-id']}_inspection_report.txt").read_text(encoding="utf-8")

    return {
        "success": True,
        "is_certified": data["certification_status"]["is_certified"],
        "return_code": process.returncode,
        "certificate": data,
        "report": report,
    }


class BatteryPassportHandler(http.server.BaseHTTPRequestHandler):
    def _send(self, content, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _send_json(self, data, status=200):
        self._send(json.dumps(data).encode("utf-8"), "application/json", status)

    def do_GET(self):
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/frontend/")
            self.end_headers()
        elif path == "/api/status":
            self._send_json(
                {
                    "status": "ONLINE",
                    "core_engine": "C++23 ev_battery_core",
                    "cli_ready": find_cli() is not None,
                    "profiles": len(INDIAN_VEHICLE_PROFILES),
                }
            )
        elif path == "/api/profiles":
            self._send_json(INDIAN_VEHICLE_PROFILES)
        else:
            self._send_static(path)

    def _send_static(self, path):
        if path.startswith("/frontend/"):
            file = (FRONTEND_DIR / (path[len("/frontend/"):].lstrip("/") or "index.html")).resolve()
            if file.is_relative_to(FRONTEND_DIR) and file.is_file():
                content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                self._send(file.read_bytes(), content_type)
                return
        self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        try:
            if url.path != "/api/certify":
                raise RequestError("Not found", 404)
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or int(length) == 0:
                raise RequestError("The request body is empty")
            if int(length) > MAX_BODY_BYTES:
                self.close_connection = True
                raise RequestError(f"The telemetry is larger than {MAX_BODY_BYTES // 1024**2} MB", 413)
            body = self.rfile.read(int(length))
            telemetry, options = parse_request(body, self.headers.get("Content-Type", ""), url.query)
            self._send_json(certify(telemetry, options))
        except RequestError as error:
            self._send_json({"error": str(error)}, error.status)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8080)
    port = parser.parse_args().port
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), BatteryPassportHandler) as server:
        print(f"Listening on http://localhost:{port}, using {find_cli() or 'no C++ tool (not built yet)'}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("Stopped")


if __name__ == "__main__":
    main()
