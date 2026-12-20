"""Normalize API snapshots into run-partitioned files and flag suspect rows."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
from pathlib import Path

import pandas as pd


PROJECT = Path(__file__).resolve().parents[1]
RAW = PROJECT / "data" / "raw"
PROCESSED = PROJECT / "data" / "processed"
REVIEW = PROJECT / "data" / "review"
NONNEGATIVE_VARIABLES = {
    "pm10", "pm2_5", "precipitation_probability", "precipitation", "rain",
    "wind_speed_10m", "visibility", "relative_humidity_2m",
}


def partition_value(source: Path, prefix: str) -> str:
    for part in source.parts:
        if part.startswith(prefix + "="):
            return part.split("=", 1)[1]
    return "unknown"


def write_manifest(source: Path, destination: Path) -> dict:
    manifest_path = source.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    destination.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def freshness(manifest: dict, dataset: str) -> dict:
    fetched_at_text = manifest.get("fetched_at_utc")
    if not fetched_at_text:
        return {"status": "unknown", "reason": "Fetch timestamp is missing."}
    fetched_at = datetime.fromisoformat(fetched_at_text.replace("Z", "+00:00"))
    age_minutes = max(0, int((datetime.now(timezone.utc) - fetched_at).total_seconds() / 60))
    max_age_hours = {"weather": 2, "air_quality": 18, "roads": 24 * 8}[dataset]
    return {
        "status": "fresh" if age_minutes <= max_age_hours * 60 else "stale",
        "fetched_at_utc": fetched_at_text,
        "age_minutes_at_processing": age_minutes,
        "freshness_limit_hours": max_age_hours,
    }


def output_folder(dataset: str, ingestion_date: str, run_id: str) -> Path:
    folder = PROCESSED / f"dataset={dataset}" / f"ingestion_date={ingestion_date}" / f"run_id={run_id}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def quality_flags(row: dict, variables: list[str]) -> list[str]:
    flags = []
    for variable in variables:
        value = pd.to_numeric(pd.Series([row.get(variable)]), errors="coerce").iloc[0]
        if pd.isna(value):
            flags.append(f"missing_or_non_numeric_{variable}")
        elif variable in NONNEGATIVE_VARIABLES and value < 0:
            flags.append(f"negative_{variable}")
        elif variable in {"relative_humidity_2m", "precipitation_probability"} and value > 100:
            flags.append(f"{variable}_above_100_percent")
    return flags


def review_folder(dataset: str, ingestion_date: str, run_id: str) -> Path:
    folder = REVIEW / f"dataset={dataset}" / f"ingestion_date={ingestion_date}" / f"run_id={run_id}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def flatten_forecast(source: Path, dataset: str) -> dict:
    payload = json.loads(source.read_text(encoding="utf-8"))
    hourly = payload.get("hourly", {})
    times = hourly.get("time", [])
    if not times:
        raise ValueError("API response has no hourly timestamps.")
    variables = [key for key, value in hourly.items() if key != "time" and isinstance(value, list)]
    expected_variables = (
        {"temperature_2m", "relative_humidity_2m", "precipitation_probability", "precipitation", "rain", "visibility", "weather_code"}
        if dataset == "weather" else {"pm10", "pm2_5"}
    )
    missing_variables = expected_variables.difference(variables)
    if missing_variables:
        raise ValueError(f"Hourly response is missing requested fields: {sorted(missing_variables)}")
    for key in variables:
        if len(hourly[key]) != len(times):
            raise ValueError(f"Hourly values for {key} do not match the time count.")

    ingestion_date = partition_value(source, "ingestion_date")
    run_id = partition_value(source, "run_id")
    manifest = json.loads((source.parent / "manifest.json").read_text(encoding="utf-8"))
    rows = []
    flagged_rows = []
    for index, valid_time in enumerate(times):
        row = {"valid_time": valid_time, "fetched_at_utc": manifest.get("fetched_at_utc")}
        for variable in variables:
            row[variable] = hourly[variable][index]
        row.update({
            "latitude": payload.get("latitude"),
            "longitude": payload.get("longitude"),
            "timezone": payload.get("timezone"),
            "source_type": (
                "Open-Meteo weather model forecast" if dataset == "weather"
                else "Open-Meteo air-quality model forecast"
            ),
        })
        flags = quality_flags(row, variables)
        row["quality_flags"] = ";".join(flags)
        rows.append(row)
        if flags:
            issue = dict(row)
            issue["review_reason"] = "Missing, non-numeric, or out-of-range model value; retained for review."
            flagged_rows.append(issue)

    frame = pd.DataFrame(rows)
    frame["valid_date"] = frame["valid_time"].astype(str).str[:10]
    destination = output_folder(dataset, ingestion_date, run_id)
    csv_path = destination / "hourly.csv"
    frame.to_csv(csv_path, index=False)
    write_manifest(source, destination / "manifest.json")
    report = {
        "source_file": str(source.relative_to(PROJECT)),
        "dataset": dataset,
        "input_rows": len(frame),
        "output_rows": len(frame),
        "flagged_rows": int(frame["quality_flags"].ne("").sum()),
        "freshness": freshness(manifest, dataset),
        "processed_file": str(csv_path.relative_to(PROJECT)),
        "notes": ["valid_time and valid_date are columns; units are in the adjacent manifest."],
    }
    if flagged_rows:
        review_path = review_folder(dataset, ingestion_date, run_id) / "hourly_review.csv"
        pd.DataFrame(flagged_rows).to_csv(review_path, index=False)
        report["review_file"] = str(review_path.relative_to(PROJECT))
    reports = [report]

    current = payload.get("current")
    if isinstance(current, dict) and current.get("time"):
        current_row = {"valid_time": current["time"], "fetched_at_utc": manifest.get("fetched_at_utc")}
        current_variables = []
        for variable, value in current.items():
            if variable not in {"time", "interval"}:
                current_row[variable] = value
                current_variables.append(variable)
        expected_current = (
            {"temperature_2m", "relative_humidity_2m", "precipitation", "rain", "weather_code", "wind_speed_10m", "visibility"}
            if dataset == "weather" else {"pm10", "pm2_5"}
        )
        missing_current = expected_current.difference(current_variables)
        if missing_current:
            raise ValueError(f"Current response is missing requested fields: {sorted(missing_current)}")
        current_row.update({
            "latitude": payload.get("latitude"),
            "longitude": payload.get("longitude"),
            "timezone": payload.get("timezone"),
            "source_type": "Open-Meteo model current estimate",
        })
        current_flags = quality_flags(current_row, current_variables)
        current_row["quality_flags"] = ";".join(current_flags)
        current_path = destination / "current.csv"
        pd.DataFrame([current_row]).to_csv(current_path, index=False)
        if current_flags:
            review_path = review_folder(dataset, ingestion_date, run_id) / "current_review.csv"
            review_row = dict(current_row)
            review_row["review_reason"] = "Missing, non-numeric, or out-of-range current model value; retained for review."
            pd.DataFrame([review_row]).to_csv(review_path, index=False)
            report["current_flagged_rows"] = 1
            report["current_review_file"] = str(review_path.relative_to(PROJECT))
        else:
            report["current_flagged_rows"] = 0
        if reports:
            reports[0]["current_file"] = str(current_path.relative_to(PROJECT))
    return {"dataset": dataset, "source_file": str(source.relative_to(PROJECT)), "dates": reports}


def osm_identifier(element: dict) -> tuple[str, str]:
    return str(element.get("type", "")), str(element.get("id", ""))


def flatten_roads(source: Path) -> dict:
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload.get("elements"), list):
        raise ValueError("Overpass response has no elements list.")
    ingestion_date = partition_value(source, "ingestion_date")
    run_id = partition_value(source, "run_id")
    manifest = json.loads((source.parent / "manifest.json").read_text(encoding="utf-8"))
    grouped: OrderedDict[tuple[str, str], list[dict]] = OrderedDict()
    issues = []
    for element in payload["elements"]:
        if not isinstance(element, dict):
            issues.append({"element": element, "review_reason": "OSM element is not an object."})
            continue
        if element.get("type") != "way" or "highway" not in element.get("tags", {}):
            continue
        key = osm_identifier(element)
        if not all(key):
            issues.append({"element": element, "review_reason": "Missing OSM element type or ID."})
            continue
        coords = []
        for point in (element.get("geometry") or []):
            if not isinstance(point, dict):
                coords = []
                break
            lat, lon = point.get("lat"), point.get("lon")
            if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                coords = []
                break
            coords.append([lon, lat])
        if len(coords) < 2:
            issues.append({"osm_type": key[0], "osm_id": key[1], "element": element, "review_reason": "Missing or invalid road line geometry."})
            continue
        grouped.setdefault(key, []).append({"element": element, "coordinates": coords})

    features = []
    duplicates_removed = 0
    conflicts = 0
    for key, records in grouped.items():
        signatures = {
            json.dumps(record["element"], sort_keys=True, separators=(",", ":"))
            for record in records
        }
        if len(signatures) > 1:
            conflicts += 1
            issues.extend({
                "osm_type": key[0], "osm_id": key[1], "element": record["element"],
                "review_reason": "Same OSM element ID has conflicting raw records.",
            } for record in records)
            continue
        duplicates_removed += len(records) - 1
        record = records[0]
        features.append({
            "type": "Feature",
            "id": f"{key[0]}/{key[1]}",
            "properties": {**record["element"].get("tags", {}), "osm_type": key[0], "osm_id": key[1]},
            "geometry": {"type": "LineString", "coordinates": record["coordinates"]},
        })

    collection = {
        "type": "FeatureCollection",
        "name": "Dehradun OpenStreetMap road snapshot",
        "attribution": "OpenStreetMap contributors",
        "osm_base_timestamp": (payload.get("osm3s") or {}).get("timestamp_osm_base"),
        "retrieved_at_utc": manifest.get("fetched_at_utc"),
        "features": features,
    }
    destination = PROCESSED / "dataset=roads" / f"ingestion_date={ingestion_date}" / f"run_id={run_id}"
    destination.mkdir(parents=True, exist_ok=True)
    geojson_path = destination / "roads.geojson"
    geojson_path.write_text(json.dumps(collection), encoding="utf-8")
    write_manifest(source, destination / "manifest.json")
    report = {
        "dataset": "roads",
        "source_file": str(source.relative_to(PROJECT)),
        "input_elements": len(payload["elements"]),
        "output_features": len(features),
        "exact_duplicates_removed": duplicates_removed,
        "conflicting_osm_ids": conflicts,
        "flagged_features": len(issues),
        "freshness": freshness(manifest, "roads"),
        "processed_file": str(geojson_path.relative_to(PROJECT)),
        "osm_base_timestamp": collection["osm_base_timestamp"],
        "notes": ["Static road geometry only; no live traffic or closure information."],
    }
    if issues:
        review_path = review_folder("roads", ingestion_date, run_id) / "roads_review.json"
        review_path.write_text(json.dumps(issues, indent=2), encoding="utf-8")
        report["review_file"] = str(review_path.relative_to(PROJECT))
    return report


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", help="Clean only snapshots from this ingestion run.")
    args = parser.parse_args()
    if not RAW.exists():
        raise SystemExit("No API snapshots found. Run scripts/ingest_data.py first.")
    reports_by_run: dict[str, list[dict]] = {}
    for source in RAW.rglob("response.json"):
        dataset = partition_value(source, "dataset")
        if dataset not in {"weather", "air_quality", "roads"}:
            continue
        run_id = partition_value(source, "run_id")
        if args.run_id and run_id != args.run_id:
            continue
        ingestion_date = partition_value(source, "ingestion_date")
        try:
            if dataset in {"weather", "air_quality"}:
                report = flatten_forecast(source, dataset)
                reports_by_run.setdefault(run_id, []).extend(report["dates"])
            else:
                reports_by_run.setdefault(run_id, []).append(flatten_roads(source))
        except Exception as error:
            reports_by_run.setdefault(run_id, []).append({
                "dataset": dataset,
                "source_file": str(source.relative_to(PROJECT)),
                "status": "failed",
                "error": str(error),
            })

    if not reports_by_run:
        raise SystemExit("No partitioned API response files found under data/raw.")
    for run_id, reports in reports_by_run.items():
        ingestion_date = next((partition_value(Path(item.get("source_file", "")), "ingestion_date")
                               for item in reports if item.get("source_file")), "unknown")
        report_folder = REVIEW / "dataset=quality_reports" / f"ingestion_date={ingestion_date}" / f"run_id={run_id}"
        report_folder.mkdir(parents=True, exist_ok=True)
        report_path = report_folder / "quality_report.json"
        report_path.write_text(json.dumps({"run_id": run_id, "sources": reports}, indent=2), encoding="utf-8")
        print(f"Processed run {run_id}; report: {report_path.relative_to(PROJECT)}")


if __name__ == "__main__":
    main()
