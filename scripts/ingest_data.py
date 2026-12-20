"""Fetch timestamped weather, air-quality, and road snapshots from APIs."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
import uuid

import requests


PROJECT = Path(__file__).resolve().parents[1]
RAW = PROJECT / "data" / "raw"
REVIEW = PROJECT / "data" / "review"
LATITUDE = 30.3244
LONGITUDE = 78.0339
TIMEZONE = "Asia/Kolkata"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + "-" + uuid.uuid4().hex[:8]


def timestamp_partitions() -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    return now.date().isoformat(), now.isoformat()


def write_api_snapshot(source: str, dataset: str, url: str, params: dict,
                       response: requests.Response, payload: dict,
                       run_id: str, notes: list[str] | None = None) -> Path:
    ingestion_date, fetched_at = timestamp_partitions()
    folder = (
        RAW / f"source={source}" / f"dataset={dataset}"
        / f"ingestion_date={ingestion_date}" / f"run_id={run_id}"
    )
    folder.mkdir(parents=True, exist_ok=False)
    response_file = folder / "response.json"
    response_file.write_bytes(response.content)
    manifest = {
        "schema_version": 1,
        "source": source,
        "dataset": dataset,
        "request_url": url,
        "request_parameters": params,
        "fetched_at_utc": fetched_at,
        "requested_coordinates": (
            {"latitude": LATITUDE, "longitude": LONGITUDE}
            if source == "open_meteo" else None
        ),
        "requested_area": "30.25,77.95,30.45,78.15" if source == "osm_overpass" else None,
        "returned_coordinates": {
            "latitude": payload.get("latitude"),
            "longitude": payload.get("longitude"),
        },
        "returned_timezone": payload.get("timezone"),
        "returned_units": payload.get("hourly_units", {}),
        "returned_current_units": payload.get("current_units", {}),
        "osm_base_timestamp": (payload.get("osm3s") or {}).get("timestamp_osm_base"),
        "response_sha256": hashlib.sha256(response.content).hexdigest(),
        "run_id": run_id,
        "notes": notes or [],
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return response_file


def fetch_open_meteo(dataset: str, run_id: str) -> Path:
    if dataset == "weather":
        url = "https://api.open-meteo.com/v1/forecast"
        params = {
            "latitude": LATITUDE,
            "longitude": LONGITUDE,
            "current": "temperature_2m,relative_humidity_2m,precipitation,rain,weather_code,wind_speed_10m,visibility",
            "hourly": "temperature_2m,relative_humidity_2m,precipitation_probability,precipitation,rain,visibility,weather_code",
            "forecast_days": 2,
            "timezone": TIMEZONE,
        }
        expected_hourly = {"temperature_2m", "relative_humidity_2m", "precipitation_probability", "precipitation", "rain", "visibility", "weather_code"}
        expected_current = {"temperature_2m", "relative_humidity_2m", "precipitation", "rain", "weather_code", "wind_speed_10m", "visibility"}
        notes = ["Weather values are model-based current estimates and forecasts."]
    else:
        url = "https://air-quality-api.open-meteo.com/v1/air-quality"
        params = {
            "latitude": LATITUDE,
            "longitude": LONGITUDE,
            "current": "pm10,pm2_5",
            "hourly": "pm10,pm2_5",
            "forecast_days": 2,
            "timezone": TIMEZONE,
        }
        expected_hourly = {"pm10", "pm2_5"}
        expected_current = {"pm10", "pm2_5"}
        notes = ["PM values are model estimates, not direct CPCB monitor readings or official CPCB AQI."]

    response = requests.get(url, params=params, timeout=45)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError(f"Open-Meteo {dataset} response was not a JSON object.")
    hourly = payload.get("hourly", {})
    if not hourly.get("time"):
        raise ValueError(f"Open-Meteo {dataset} response has no hourly timestamps.")
    missing_hourly = expected_hourly.difference(hourly)
    current = payload.get("current") or {}
    missing_current = expected_current.difference(current)
    if missing_hourly or missing_current:
        raise ValueError(
            f"Open-Meteo {dataset} response is missing requested fields: "
            f"hourly={sorted(missing_hourly)}, current={sorted(missing_current)}"
        )
    return write_api_snapshot("open_meteo", dataset, url, params, response, payload, run_id, notes)


def fetch_osm_roads(run_id: str) -> Path:
    query = f"""[out:json][timeout:60];
(
  way[\"highway\"~\"^(trunk|primary|secondary|tertiary)$\"]
  (30.25,77.95,30.45,78.15);
);
out geom;"""
    headers = {"User-Agent": "BharatPulse/0.1 (Dehradun hackathon prototype; https://github.com/atomar0205)"}
    response = None
    for attempt in range(3):
        response = requests.post(
            OVERPASS_URL, data={"data": query}, headers=headers, timeout=90
        )
        if response.status_code not in {406, 429, 502, 503} or attempt == 2:
            break
        delay_seconds = 30 * (attempt + 1)
        print(f"Overpass is busy (HTTP {response.status_code}); retrying in {delay_seconds}s.")
        time.sleep(delay_seconds)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
        raise ValueError("Overpass response did not contain an elements list.")
    return write_api_snapshot(
        "osm_overpass", "roads", OVERPASS_URL, {"query": query}, response,
        payload, run_id,
        ["Road geometry is a map snapshot; it does not contain live traffic or road closures.",
         "Credit OpenStreetMap contributors when showing this data."],
    )


def ingest_one(source: str, run_id: str) -> dict:
    try:
        if source in {"weather", "air_quality"}:
            response_file = fetch_open_meteo(source, run_id)
        else:
            response_file = fetch_osm_roads(run_id)
        return {"source": source, "status": "success", "raw_file": str(response_file.relative_to(PROJECT))}
    except Exception as error:
        return {"source": source, "status": "failed", "error": str(error)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", choices=("weather", "air_quality", "roads", "all"),
        action="append", help="Choose one or more APIs. Default: weather and air_quality.",
    )
    parser.add_argument("--run-id", help=argparse.SUPPRESS)
    args = parser.parse_args()
    selected = args.source or ["weather", "air_quality"]
    if "all" in selected:
        selected = ["weather", "air_quality", "roads"]
    selected = list(dict.fromkeys(selected))
    run_id = args.run_id or new_run_id()
    results = [ingest_one(source, run_id) for source in selected]

    ingestion_date = datetime.now(timezone.utc).date().isoformat()
    report_folder = REVIEW / f"dataset=ingestion_runs" / f"ingestion_date={ingestion_date}"
    report_folder.mkdir(parents=True, exist_ok=True)
    report_path = report_folder / f"run_id={run_id}.json"
    report_path.write_text(json.dumps({"run_id": run_id, "sources": results}, indent=2), encoding="utf-8")
    for result in results:
        if result["status"] == "success":
            print(f"{result['source']}: saved {result['raw_file']}")
        else:
            print(f"{result['source']}: failed - {result['error']}")
    print(f"Run report: {report_path.relative_to(PROJECT)}")
    if any(result["status"] == "failed" for result in results):
        raise SystemExit("One or more sources failed; successful source snapshots were kept.")


if __name__ == "__main__":
    main()
