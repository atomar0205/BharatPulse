"""Create a small, explainable Dehradun disruption assessment from fresh inputs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import csv
import io
import json
import math
import os
import uuid

import boto3
from boto3.dynamodb.conditions import Key


S3 = boto3.client("s3")
DYNAMODB = boto3.resource("dynamodb")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "").strip()
TABLE_NAME = os.environ.get("TABLE_NAME", "").strip()
DATA_PREFIX = os.environ.get("DATA_PREFIX", "bharatpulse").strip("/")
CITY_ID = os.environ.get("CITY_ID", "dehradun").strip()
FRESHNESS_LIMIT_HOURS = {"weather": 2, "air_quality": 18}
INCIDENT_LOOKBACK_HOURS = 6


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def as_number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def s3_key(*parts: str) -> str:
    return "/".join(part.strip("/") for part in (DATA_PREFIX, *parts) if part)


def list_child_prefixes(prefix: str) -> list[str]:
    paginator = S3.get_paginator("list_objects_v2")
    return [
        item["Prefix"]
        for page in paginator.paginate(Bucket=BUCKET_NAME, Prefix=prefix, Delimiter="/")
        for item in page.get("CommonPrefixes", [])
        if item.get("Prefix")
    ]


def get_latest_current(dataset: str, generated_at: datetime) -> dict:
    """Read the newest complete current.csv for one collector dataset."""
    prefix = s3_key("processed", f"dataset={dataset}") + "/"
    date_prefixes = list_child_prefixes(prefix)
    if not date_prefixes:
        return {"dataset": dataset, "status": "missing", "reason": "No current.csv was found in processed S3 data."}
    key = None
    # Date partitions and fixed-width UTC run IDs sort chronologically. Skip
    # incomplete runs that failed before writing current.csv.
    for date_prefix in sorted(date_prefixes, reverse=True):
        for run_prefix in sorted(list_child_prefixes(date_prefix), reverse=True):
            candidate = run_prefix + "current.csv"
            objects = S3.list_objects_v2(Bucket=BUCKET_NAME, Prefix=candidate, MaxKeys=1).get("Contents", [])
            if any(item.get("Key") == candidate for item in objects):
                key = candidate
                break
        if key:
            break
    if not key:
        return {"dataset": dataset, "status": "missing", "reason": "No completed current.csv was found in processed S3 data."}
    response = S3.get_object(Bucket=BUCKET_NAME, Key=key)
    text = response["Body"].read().decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return {"dataset": dataset, "status": "invalid", "key": key, "reason": "current.csv has no data row."}

    row = rows[0]
    fetched_at = parse_time(row.get("fetched_at_utc"))
    future_timestamp = fetched_at is not None and fetched_at > generated_at + timedelta(minutes=5)
    age_minutes = None if fetched_at is None or future_timestamp else int((generated_at - fetched_at).total_seconds() / 60)
    limit_hours = FRESHNESS_LIMIT_HOURS[dataset]
    fresh = age_minutes is not None and age_minutes <= limit_hours * 60
    return {
        "dataset": dataset,
        "status": "fresh" if fresh else ("invalid_future_timestamp" if future_timestamp else ("stale" if fetched_at else "unknown_freshness")),
        "key": key,
        "fetched_at_utc": row.get("fetched_at_utc"),
        "age_minutes": age_minutes,
        "freshness_limit_hours": limit_hours,
        "quality_flags": [flag for flag in (row.get("quality_flags") or "").split(";") if flag],
        "row": row,
    }


def recent_incidents(generated_at: datetime) -> dict:
    """Query recent reports and collapse same-type reports in one ~100m cell."""
    table = DYNAMODB.Table(TABLE_NAME)
    cutoff = generated_at - timedelta(hours=INCIDENT_LOOKBACK_HOURS)
    cutoff_key = cutoff.isoformat(timespec="seconds").replace("+00:00", "Z") + "#"
    query = {
        "KeyConditionExpression": Key("city_id").eq(CITY_ID) & Key("reported_at_id").gte(cutoff_key),
        "ScanIndexForward": False,
        "Limit": 100,
        "ProjectionExpression": "incident_type, latitude, longitude, reported_at_utc, #report_status",
        "ExpressionAttributeNames": {"#report_status": "status"},
    }
    groups = {}
    recent_count = 0
    while True:
        result = table.query(**query)
        for item in result.get("Items", []):
            reported_at = parse_time(item.get("reported_at_utc"))
            if reported_at is None or reported_at < cutoff or reported_at > generated_at + timedelta(minutes=5):
                continue
            incident_type = item.get("incident_type")
            status = item.get("status")
            latitude = as_number(item.get("latitude"))
            longitude = as_number(item.get("longitude"))
            if incident_type not in {"fog", "waterlogging", "blocked_road"} or status not in {"verified", "unverified"} or latitude is None or longitude is None:
                continue
            recent_count += 1
            # Reports of the same type in a roughly 100m cell count as one signal,
            # so repeated test clicks do not look like independent confirmations.
            cell = (incident_type, round(latitude, 3), round(longitude, 3))
            group = groups.setdefault(cell, {
                "incident_type": incident_type,
                "status": status,
                "report_count": 0,
                "latest_reported_at_utc": item.get("reported_at_utc"),
            })
            group["report_count"] += 1
            if status == "verified":
                group["status"] = "verified"
            if reported_at > (parse_time(group["latest_reported_at_utc"]) or reported_at):
                group["latest_reported_at_utc"] = item.get("reported_at_utc")
        last_key = result.get("LastEvaluatedKey")
        if not last_key:
            break
        query["ExclusiveStartKey"] = last_key

    summaries = list(groups.values())
    return {
        "status": "available",
        "lookback_hours": INCIDENT_LOOKBACK_HOURS,
        "recent_reports": recent_count,
        "distinct_report_signals": len(summaries),
        "verified_signals": sum(group["status"] == "verified" for group in summaries),
        "unverified_signals": sum(group["status"] != "verified" for group in summaries),
        "report_signals": summaries,
        "by_type": {
            incident_type: sum(group["incident_type"] == incident_type for group in summaries)
            for incident_type in ("fog", "waterlogging", "blocked_road")
        },
        "_groups": summaries,
    }


def decimal_safe(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}.")


def assess(weather: dict, air_quality: dict, incidents: dict, generated_at: datetime) -> dict:
    score = 0
    factors = []
    weather_row = weather.get("row") or {}
    weather_flags = set(weather.get("quality_flags", []))

    if weather.get("status") == "fresh":
        visibility = as_number(weather_row.get("visibility"))
        weather_code = as_number(weather_row.get("weather_code"))
        precipitation = as_number(weather_row.get("precipitation"))
        if visibility is not None and not any(flag.endswith("visibility") for flag in weather_flags):
            if visibility <= 1000:
                factors.append({"name": "very_low_visibility", "points": 35, "evidence": f"Visibility estimate is {visibility:g} m."})
                score += 35
            elif visibility <= 3000:
                factors.append({"name": "reduced_visibility", "points": 20, "evidence": f"Visibility estimate is {visibility:g} m."})
                score += 20
        if weather_code in {45, 48} and not any(item["name"] in {"very_low_visibility", "reduced_visibility"} for item in factors):
            factors.append({"name": "fog_weather_code", "points": 25, "evidence": f"Weather model code is {int(weather_code)} (fog)."})
            score += 25
        if precipitation is not None and not any(flag.endswith("precipitation") for flag in weather_flags):
            if precipitation >= 5:
                factors.append({"name": "heavy_rain_signal", "points": 25, "evidence": f"Current precipitation estimate is {precipitation:g} mm."})
                score += 25
            elif precipitation >= 2:
                factors.append({"name": "rain_signal", "points": 12, "evidence": f"Current precipitation estimate is {precipitation:g} mm."})
                score += 12

    verified = incidents.get("verified_signals", 0)
    unverified = incidents.get("unverified_signals", 0)
    if verified:
        points = min(40, verified * 20)
        factors.append({"name": "verified_community_reports", "points": points, "evidence": f"{verified} distinct verified report signal(s) in the last {INCIDENT_LOOKBACK_HOURS} hours."})
        score += points
    if unverified:
        points = min(16, unverified * 8)
        factors.append({"name": "unverified_community_reports", "points": points, "evidence": f"{unverified} distinct unverified report signal(s) in the last {INCIDENT_LOOKBACK_HOURS} hours; these add only a small signal."})
        score += points

    score = min(100, score)
    level = "high" if score >= 50 else "moderate" if score >= 25 else "low"
    confidence = (60 if weather.get("status") == "fresh" else 0) + (40 if incidents.get("status") == "available" else 0)
    aq_row = air_quality.get("row") or {}

    return {
        "schema_version": 1,
        "assessment_id": generated_at.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8],
        "generated_at_utc": generated_at.isoformat().replace("+00:00", "Z"),
        "city_id": CITY_ID,
        "coverage": "City-level Dehradun demo area; this result does not identify affected neighborhoods.",
        "assessment_type": "prototype_disruption_assessment",
        "disruption_score": score,
        "disruption_level": level,
        "confidence_score": confidence,
        "confidence_note": "Confidence measures whether weather and incident inputs were available and fresh. It does not prove an incident is true. Air quality is context only.",
        "decision": "candidate_for_review" if score >= 25 and confidence >= 80 else "no_candidate_alert",
        "alert_sent": False,
        "factors": factors,
        "inputs": {
            "weather": {key: value for key, value in weather.items() if key != "row"},
            "air_quality": {
                **{key: value for key, value in air_quality.items() if key != "row"},
                "pm2_5_ug_m3": as_number(aq_row.get("pm2_5")),
                "pm10_ug_m3": as_number(aq_row.get("pm10")),
                "interpretation": "Model estimates shown as context only; not official CPCB AQI and not included in the road-disruption score.",
            },
            "incidents": {key: value for key, value in incidents.items() if key != "_groups"},
        },
        "rules_note": "Prototype heuristics only: visibility <= 1,000 m adds 35; <= 3,000 m adds 20; fog code 45/48 adds 25 only when visibility did not already score; precipitation >= 5 mm adds 25 or >= 2 mm adds 12; each distinct verified report adds 20 (max 40), each distinct unverified report adds 8 (max 16). A report signal is grouped by incident type and coordinates rounded to 0.001 degrees. These are demo rules, not official warnings.",
    }


def lambda_handler(event, context):
    if not BUCKET_NAME:
        raise ValueError("Set BUCKET_NAME to your private S3 bucket name.")
    if not TABLE_NAME:
        raise ValueError("Set TABLE_NAME to your DynamoDB incidents table name.")

    generated_at = now_utc()
    weather = get_latest_current("weather", generated_at)
    air_quality = get_latest_current("air_quality", generated_at)
    incidents = recent_incidents(generated_at)
    assessment = assess(weather, air_quality, incidents, generated_at)

    day = generated_at.date().isoformat()
    key = s3_key(
        "curated", "assessments", f"assessment_date={day}",
        f"assessment_id={assessment['assessment_id']}", "assessment.json",
    )
    S3.put_object(
        Bucket=BUCKET_NAME,
        Key=key,
        Body=json.dumps(assessment, ensure_ascii=False, separators=(",", ":"), default=decimal_safe).encode("utf-8"),
        ContentType="application/json; charset=utf-8",
    )
    print(json.dumps({"status": "success", "assessment_key": key, "score": assessment["disruption_score"], "confidence": assessment["confidence_score"]}))
    return {
        "status": "success",
        "assessment_key": key,
        "disruption_score": assessment["disruption_score"],
        "disruption_level": assessment["disruption_level"],
        "confidence_score": assessment["confidence_score"],
        "decision": assessment["decision"],
        "alert_sent": False,
    }
