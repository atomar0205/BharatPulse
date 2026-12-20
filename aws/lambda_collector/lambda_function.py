"""Small AWS Lambda collector for BharatPulse public API snapshots."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid

import boto3


S3 = boto3.client("s3")
BUCKET = os.environ.get("BUCKET_NAME")
PREFIX = os.environ.get("DATA_PREFIX", "bharatpulse").strip("/")
LATITUDE = 30.3244
LONGITUDE = 78.0339
TIMEZONE = "Asia/Kolkata"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
NONNEGATIVE_FIELDS = {
    "pm10", "pm2_5", "precipitation_probability", "precipitation", "rain",
    "wind_speed_10m", "visibility", "relative_humidity_2m",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def compact_time(value: datetime) -> str:
    return value.strftime("%Y%m%dT%H%M%S.%fZ")


def object_key(*parts: str) -> str:
    return "/".join(part.strip("/") for part in (PREFIX, *parts) if part)


def put_json(key: str, value: dict) -> None:
    S3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
        ContentType="application/json; charset=utf-8",
    )


def put_text(key: str, value: str, content_type: str) -> None:
    S3.put_object(Bucket=BUCKET, Key=key, Body=value.encode("utf-8"), ContentType=content_type)


def get_api_data(source: str) -> tuple[str, bytes, dict, str, dict]:
    """Return provider, exact response bytes, request details, URL, and notes."""
    if source == "weather":
        base_url = "https://api.open-meteo.com/v1/forecast"
        params = {
            "latitude": LATITUDE,
            "longitude": LONGITUDE,
            "current": "temperature_2m,relative_humidity_2m,precipitation,rain,weather_code,wind_speed_10m,visibility",
            "hourly": "temperature_2m,relative_humidity_2m,precipitation_probability,precipitation,rain,visibility,weather_code",
            "forecast_days": 2,
            "timezone": TIMEZONE,
        }
        url = base_url + "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={"User-Agent": "BharatPulse/0.1"})
        notes = ["Weather values are model-based current estimates and forecasts."]
        provider = "open_meteo"
        request_info = {"url": url, "parameters": params}
    elif source == "air_quality":
        base_url = "https://air-quality-api.open-meteo.com/v1/air-quality"
        params = {
            "latitude": LATITUDE,
            "longitude": LONGITUDE,
            "current": "pm10,pm2_5",
            "hourly": "pm10,pm2_5",
            "forecast_days": 2,
            "timezone": TIMEZONE,
        }
        url = base_url + "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers={"User-Agent": "BharatPulse/0.1"})
        notes = ["PM values are model estimates, not direct CPCB monitor readings or official CPCB AQI."]
        provider = "open_meteo"
        request_info = {"url": url, "parameters": params}
    elif source == "roads":
        query = """[out:json][timeout:60];
(
  way["highway"~"^(trunk|primary|secondary|tertiary)$"](30.25,77.95,30.45,78.15);
);
out geom;"""
        data = urllib.parse.urlencode({"data": query}).encode("utf-8")
        request = urllib.request.Request(
            OVERPASS_URL,
            data=data,
            headers={"User-Agent": "BharatPulse/0.1 (Dehradun hackathon prototype)"},
            method="POST",
        )
        notes = [
            "Road geometry is a map snapshot; it does not contain live traffic or road closures.",
            "Credit OpenStreetMap contributors when displaying this data.",
        ]
        provider = "osm_overpass"
        request_info = {"url": OVERPASS_URL, "query": query}
        response_bytes = request_bytes(request, timeout=90)
        return provider, response_bytes, request_info, OVERPASS_URL, {"notes": notes}
    else:
        raise ValueError("source must be weather, air_quality, or roads")

    response_bytes = request_bytes(request, timeout=45)
    return provider, response_bytes, request_info, url, {"notes": notes}


def request_bytes(request: urllib.request.Request, timeout: int) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        detail = error.read(1000).decode("utf-8", errors="replace")
        raise RuntimeError(f"API returned HTTP {error.code}: {detail}") from error


def csv_text(rows: list[dict]) -> str:
    if not rows:
        return ""
    fields = list(dict.fromkeys(key for row in rows for key in row))
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def row_flags(row: dict, fields: list[str]) -> list[str]:
    flags = []
    for field in fields:
        value = row.get(field)
        if value is None or isinstance(value, bool):
            flags.append(f"missing_or_non_numeric_{field}")
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            flags.append(f"missing_or_non_numeric_{field}")
            continue
        if field in NONNEGATIVE_FIELDS and numeric < 0:
            flags.append(f"negative_{field}")
        elif field in {"relative_humidity_2m", "precipitation_probability"} and numeric > 100:
            flags.append(f"{field}_above_100_percent")
    return flags


def freshness(fetched_at: datetime, source: str) -> dict:
    max_age_hours = {"weather": 2, "air_quality": 18, "roads": 192}[source]
    age_minutes = max(0, int((utc_now() - fetched_at).total_seconds() / 60))
    return {
        "status": "fresh" if age_minutes <= max_age_hours * 60 else "stale",
        "age_minutes_at_processing": age_minutes,
        "freshness_limit_hours": max_age_hours,
    }


def process_forecast(source: str, payload: dict, fetched_at: datetime, run_id: str) -> tuple[dict[str, str], dict]:
    dataset = source
    hourly = payload["hourly"]
    times = hourly["time"]
    if not times:
        raise ValueError("API response has no hourly timestamps.")
    expected = (
        ["temperature_2m", "relative_humidity_2m", "precipitation_probability", "precipitation", "rain", "visibility", "weather_code"]
        if source == "weather" else ["pm10", "pm2_5"]
    )
    for field in expected:
        if not isinstance(hourly.get(field), list) or len(hourly[field]) != len(times):
            raise ValueError(f"Hourly values for {field} are absent or do not match the time count.")

    hourly_rows = []
    flagged_hourly = []
    for index, valid_time in enumerate(times):
        row = {"valid_time": valid_time, "valid_date": str(valid_time)[:10], "fetched_at_utc": fetched_at.isoformat()}
        row.update({field: hourly[field][index] for field in expected})
        row.update({"latitude": payload.get("latitude"), "longitude": payload.get("longitude"), "timezone": payload.get("timezone")})
        row["source_type"] = "Open-Meteo model forecast"
        flags = row_flags(row, expected)
        row["quality_flags"] = ";".join(flags)
        hourly_rows.append(row)
        if flags:
            flagged_hourly.append({**row, "review_reason": "Unusual or missing value retained for review."})

    current = payload.get("current") or {}
    if not isinstance(current, dict) or not isinstance(current.get("time"), str) or not current["time"].strip():
        raise ValueError("Current data is missing its valid-time timestamp.")
    current_fields = (
        ["temperature_2m", "relative_humidity_2m", "precipitation", "rain", "weather_code", "wind_speed_10m", "visibility"]
        if source == "weather" else ["pm10", "pm2_5"]
    )
    missing_current = [field for field in current_fields if field not in current]
    if missing_current:
        raise ValueError(f"Current response is missing requested fields: {missing_current}")
    current_row = {"valid_time": current["time"], "fetched_at_utc": fetched_at.isoformat()}
    current_row.update({field: current.get(field) for field in current_fields})
    current_row.update({"latitude": payload.get("latitude"), "longitude": payload.get("longitude"), "timezone": payload.get("timezone")})
    current_row["source_type"] = "Open-Meteo model current estimate"
    current_flags = row_flags(current_row, current_fields)
    current_row["quality_flags"] = ";".join(current_flags)

    paths = {}
    base = f"dataset={dataset}/ingestion_date={fetched_at.date().isoformat()}/run_id={run_id}"
    paths["hourly_csv"] = object_key("processed", base, "hourly.csv")
    put_text(paths["hourly_csv"], csv_text(hourly_rows), "text/csv; charset=utf-8")

    paths["current_csv"] = object_key("processed", base, "current.csv")
    put_text(paths["current_csv"], csv_text([current_row]), "text/csv; charset=utf-8")

    review_paths = []
    if flagged_hourly:
        key = object_key("review", f"dataset={dataset}", f"ingestion_date={fetched_at.date().isoformat()}", f"run_id={run_id}", "hourly_review.json")
        put_json(key, {"rows": flagged_hourly})
        review_paths.append(key)
    if current_flags:
        key = object_key("review", f"dataset={dataset}", f"ingestion_date={fetched_at.date().isoformat()}", f"run_id={run_id}", "current_review.json")
        put_json(key, {"row": current_row})
        review_paths.append(key)

    report = {
        "dataset": dataset,
        "input_rows": len(hourly_rows),
        "output_rows": len(hourly_rows),
        "flagged_rows": len(flagged_hourly),
        "current_flagged_rows": int(bool(current_flags)),
        "freshness": freshness(fetched_at, source),
        "processed_files": paths,
        "review_files": review_paths,
        "notes": ["Model estimates; valid_time is separate from fetched_at_utc."],
    }
    return paths, report


def process_roads(payload: dict, fetched_at: datetime, run_id: str) -> tuple[dict, dict]:
    if not isinstance(payload.get("elements"), list):
        raise ValueError("Overpass response did not contain an elements list.")
    grouped = {}
    features = []
    issues = []
    duplicates_removed = 0
    conflicts = 0
    for element in payload["elements"]:
        if not isinstance(element, dict) or element.get("type") != "way" or "highway" not in (element.get("tags") or {}):
            continue
        key = (str(element.get("type", "")), str(element.get("id", "")))
        if not key[0] or not key[1]:
            issues.append({"element": element, "review_reason": "Missing ID or invalid road line geometry."})
            continue
        grouped.setdefault(key, []).append(element)

    for key, records in grouped.items():
        signatures = {json.dumps(item, sort_keys=True, separators=(",", ":")) for item in records}
        if len(signatures) > 1:
            conflicts += 1
            issues.extend({"element": item, "review_reason": "Duplicate OSM ID has conflicting records; all copies excluded."} for item in records)
            continue
        duplicates_removed += len(records) - 1
        element = records[0]
        coordinates = []
        for point in (element.get("geometry") or []):
            if not isinstance(point, dict):
                coordinates = []
                break
            lat, lon = point.get("lat"), point.get("lon")
            if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                coordinates = []
                break
            coordinates.append([lon, lat])
        if len(coordinates) < 2:
            issues.extend({"element": item, "review_reason": "Missing or invalid road line geometry."} for item in records)
            continue
        features.append({
            "type": "Feature",
            "id": f"{key[0]}/{key[1]}",
            "properties": {**element.get("tags", {}), "osm_type": key[0], "osm_id": key[1]},
            "geometry": {"type": "LineString", "coordinates": coordinates},
        })

    geojson = {
        "type": "FeatureCollection",
        "name": "Dehradun OpenStreetMap major-road snapshot",
        "attribution": "OpenStreetMap contributors",
        "osm_base_timestamp": (payload.get("osm3s") or {}).get("timestamp_osm_base"),
        "retrieved_at_utc": fetched_at.isoformat(),
        "features": features,
    }
    base = f"dataset=roads/ingestion_date={fetched_at.date().isoformat()}/run_id={run_id}"
    roads_key = object_key("processed", base, "roads.geojson")
    put_json(roads_key, geojson)
    review_paths = []
    if issues:
        issue_key = object_key("review", f"dataset=roads", f"ingestion_date={fetched_at.date().isoformat()}", f"run_id={run_id}", "roads_review.json")
        put_json(issue_key, {"issues": issues})
        review_paths.append(issue_key)
    return {"roads_geojson": roads_key}, {
        "dataset": "roads",
        "input_elements": len(payload["elements"]),
        "output_features": len(features),
        "exact_duplicates_removed": duplicates_removed,
        "conflicting_osm_ids": conflicts,
        "flagged_features": len(issues),
        "freshness": freshness(fetched_at, "roads"),
        "processed_files": {"roads_geojson": roads_key},
        "review_files": review_paths,
        "notes": ["Static map geometry only; no live traffic speed or closure information."],
    }


def lambda_handler(event: dict, context) -> dict:
    source = event.get("source") if isinstance(event, dict) else None
    if source not in {"weather", "air_quality", "roads"}:
        raise ValueError("Send an event with source set to weather, air_quality, or roads.")
    if not BUCKET:
        raise ValueError("Set the BUCKET_NAME Lambda environment variable to your private S3 bucket name.")

    fetched_at = utc_now()
    run_id = compact_time(fetched_at) + "-" + uuid.uuid4().hex[:8]
    ingestion_date = fetched_at.date().isoformat()
    provider, response_bytes, request_info, request_url, source_details = get_api_data(source)
    raw_base = object_key(
        "raw", f"source={provider}", f"dataset={source}",
        f"ingestion_date={ingestion_date}", f"run_id={run_id}",
    )
    raw_response_key = raw_base + "/response.json"
    S3.put_object(Bucket=BUCKET, Key=raw_response_key, Body=response_bytes, ContentType="application/json")

    payload = {}
    parse_error = None
    try:
        payload = json.loads(response_bytes)
        if not isinstance(payload, dict):
            raise ValueError("API response was not a JSON object.")
    except (json.JSONDecodeError, ValueError) as error:
        parse_error = str(error)
        payload = {}

    manifest = {
        "schema_version": 1,
        "source": provider,
        "dataset": source,
        "request": request_info,
        "fetched_at_utc": fetched_at.isoformat(),
        "requested_coordinates": {"latitude": LATITUDE, "longitude": LONGITUDE} if provider == "open_meteo" else None,
        "returned_coordinates": {"latitude": payload.get("latitude"), "longitude": payload.get("longitude")},
        "returned_timezone": payload.get("timezone"),
        "returned_units": payload.get("hourly_units", {}),
        "returned_current_units": payload.get("current_units", {}),
        "osm_base_timestamp": ((payload.get("osm3s") or {}).get("timestamp_osm_base")
                               if isinstance(payload.get("osm3s") or {}, dict) else None),
        "response_sha256": hashlib.sha256(response_bytes).hexdigest(),
        "run_id": run_id,
        **source_details,
    }
    manifest_key = raw_base + "/manifest.json"
    put_json(manifest_key, manifest)

    try:
        if parse_error:
            raise ValueError(f"API returned invalid JSON: {parse_error}")
        if source == "roads":
            processed_files, source_report = process_roads(payload, fetched_at, run_id)
        else:
            processed_files, source_report = process_forecast(source, payload, fetched_at, run_id)
    except Exception as error:
        failed_report = {
            "run_id": run_id,
            "fetched_at_utc": fetched_at.isoformat(),
            "source": source,
            "status": "failed_validation_or_processing",
            "error": str(error),
            "raw_response": raw_response_key,
            "manifest": manifest_key,
        }
        failed_key = object_key(
            "review", "dataset=quality_reports",
            f"ingestion_date={ingestion_date}", f"run_id={run_id}", "quality_report.json",
        )
        put_json(failed_key, failed_report)
        raise

    quality_report = {
        "run_id": run_id,
        "fetched_at_utc": fetched_at.isoformat(),
        "source": source,
        "raw_response": raw_response_key,
        "manifest": manifest_key,
        **source_report,
    }
    report_key = object_key(
        "review", "dataset=quality_reports",
        f"ingestion_date={ingestion_date}", f"run_id={run_id}", "quality_report.json",
    )
    put_json(report_key, quality_report)
    print(json.dumps({"run_id": run_id, "source": source, "raw": raw_response_key, "report": report_key}))
    return {"status": "success", "source": source, "run_id": run_id, "report_key": report_key}
