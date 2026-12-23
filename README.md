# EV Battery Health Certification Engine

A prototype that estimates the State-of-Health (SoH) of electric two- and three-wheeler batteries from
charging telemetry, and writes a battery health report.

**This is not an official document or service.** BPAN is a planned Indian scheme. No government body
has issued, approved or reviewed anything here. The reports carry a SHA-256 checksum that shows
changes. It is not a signature and does not prove who made a report.

This repository contains a C++23 battery telemetry processing core, command-line application, automated tests, benchmarks, and a browser-based BPAN Tier 3 inspection interface. The processing pipeline covers ingestion, telemetry quality scoring, cleaning, denoising, ICA/DVA analysis, feature extraction, thermal analysis, calibration, estimation, uncertainty, GPR completion, and certificate output.

## Repository layout

- `include/ev/` - Public C++ headers.
- `src/modules/` - Core processing modules.
- `src/apps/cli/` - Command-line application.
- `tests/` - GoogleTest unit and integration tests.
- `benchmarks/` - Google Benchmark targets.
- `frontend/` - Interactive browser-based inspection and certificate UI.
- `docs/` - Architecture, requirements, rules, and evaluation notes.
- `data/` - Reference datasets.
- `backend/` - Local web server.
- `scripts/` - Dataset downloads and model training.

## Requirements

- CMake 3.25 or newer
- A compiler with C++23 support
- Git, for CMake FetchContent dependencies
- Python 3.9 or newer, optional, for the web interface

Dependencies are downloaded and configured automatically by CMake: Eigen, spdlog, GoogleTest, and Google Benchmark.

## Build

From the repository root:

```powershell
cmake --preset default
cmake --build --preset default --config Debug
```

For a release build:

```powershell
cmake --preset release
cmake --build --preset release --config Release
```

The generated `build/` and `build-release/` directories are intentionally ignored by Git.

## Test

After configuring and building the default preset:

```powershell
ctest --preset default -C Debug --output-on-failure
pip install -r requirements-dev.txt
python -m pytest tests/python
```

## Run the CLI

The executable is generated under the configuration-specific build output directory. On Visual Studio generators, run the CLI with:

```powershell
build\Debug\ev_battery_cli.exe
```

The exact executable path can vary by generator. The main application target is `ev_battery_cli`.

## Web interface

```powershell
python backend/server.py
```

Then open <http://localhost:8080>. Uploaded telemetry is analysed by the C++ tool, so build that first.
Set `EV_BATTERY_CLI` if it is not in a `build*` folder. Without an upload, the page shows a simulation
in the browser. The server has no login and only accepts connections from the same computer.

`POST /api/certify` takes the telemetry as CSV or JSON, or a JSON object with `telemetry_csv` and
options such as `profile`, `chemistry` and `nominal_capacity_ah`.

## Accuracy

The regression is fitted on 15 charge cycles of 4 NASA laboratory cells (18650, 2 Ah). For cells left
out of the fit, it is off by 3.3 percentage points on average and by 7.3 at most. Always guessing the
mean is off by 9.9. Run `python scripts/train_soh_model.py` to reproduce this.

Know these limits before you rely on a number:

- The regression needs the charging curve of the same battery when it was new. The command line tool
  and the server do not have it and use fixed reference values, so their errors are much larger.
  NASA cell B0005 at cycle 100 has 74% left, and the tool says 52%.
- Nothing is validated on LFP cells, whole packs or real vehicles.
- The errors are too large for the 5-point limit for automatic certification, so every report says
  `AUDIT_REQUIRED`. That is the right answer until there is better calibration data.

## Data and research context

Project requirements and the research context are documented in `docs/` and `context.txt`. Dataset download scripts are available in `scripts/`; review their source and destination paths before running them.

## License

No license has been declared for this repository yet.
