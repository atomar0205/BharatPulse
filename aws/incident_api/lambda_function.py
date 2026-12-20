"""Accept a Dehradun citizen incident report through API Gateway HTTP API."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import os
import uuid

import boto3
from boto3.dynamodb.conditions import Key


TABLE_NAME = os.environ.get("TABLE_NAME")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "").strip()
DATA_PREFIX = os.environ.get("DATA_PREFIX", "bharatpulse").strip("/")
DYNAMODB = boto3.resource("dynamodb")
S3 = boto3.client("s3")
ALLOWED_TYPES = {"fog", "waterlogging", "blocked_road"}
CITY_ID = "dehradun"
# Keep report coordinates within the same Dehradun area used by the road-map feed.
LATITUDE_RANGE = (30.25, 30.45)
LONGITUDE_RANGE = (77.95, 78.15)
MAX_DESCRIPTION_LENGTH = 500


def response(status_code: int, body: dict) -> dict:
    return {
        "statusCode": status_code,
        "headers": {"content-type": "application/json; charset=utf-8"},
        "body": json.dumps(body, ensure_ascii=False, default=json_default),
    }


def json_default(value):
    if isinstance(value, Decimal):
        return float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable.")


def list_recent_incidents(event: dict) -> dict:
    parameters = event.get("queryStringParameters") or {}
    try:
        limit = int(parameters.get("limit", "50"))
    except (TypeError, ValueError):
        return response(400, {"error": "limit must be a whole number from 1 to 50."})
    if not 1 <= limit <= 50:
        return response(400, {"error": "limit must be from 1 to 50."})

    result = DYNAMODB.Table(TABLE_NAME).query(
        KeyConditionExpression=Key("city_id").eq(CITY_ID),
        ScanIndexForward=False,
        Limit=limit,
        ProjectionExpression="incident_id, incident_type, latitude, longitude, reported_at_utc, #report_status",
        ExpressionAttributeNames={"#report_status": "status"},
    )
    # Keep the public response small; descriptions stay in DynamoDB for review.
    incidents = [
        {
            "incident_id": item.get("incident_id"),
            "incident_type": item.get("incident_type"),
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            "reported_at_utc": item.get("reported_at_utc"),
            "status": item.get("status"),
        }
        for item in result.get("Items", [])
    ]
    return response(200, {"count": len(incidents), "incidents": incidents})


def list_child_prefixes(prefix: str) -> list[str]:
    paginator = S3.get_paginator("list_objects_v2")
    return [
        item["Prefix"]
        for page in paginator.paginate(Bucket=BUCKET_NAME, Prefix=prefix, Delimiter="/")
        for item in page.get("CommonPrefixes", [])
        if item.get("Prefix")
    ]


def latest_assessment() -> dict:
    if not BUCKET_NAME:
        return response(500, {"error": "BUCKET_NAME Lambda environment variable is not set."})
    base = "/".join(part.strip("/") for part in (DATA_PREFIX, "curated", "assessments") if part) + "/"
    dates = list_child_prefixes(base)
    for date_prefix in sorted(dates, reverse=True):
        assessment_folders = list_child_prefixes(date_prefix)
        for folder in sorted(assessment_folders, reverse=True):
            key = folder + "assessment.json"
            matches = S3.list_objects_v2(Bucket=BUCKET_NAME, Prefix=key, MaxKeys=1).get("Contents", [])
            if not any(item.get("Key") == key for item in matches):
                continue
            payload = S3.get_object(Bucket=BUCKET_NAME, Key=key)["Body"].read()
            try:
                assessment = json.loads(payload)
            except (UnicodeDecodeError, json.JSONDecodeError):
                return response(500, {"error": "Latest assessment object is not valid JSON."})
            if not isinstance(assessment, dict):
                return response(500, {"error": "Latest assessment object is not a JSON object."})
            return response(200, assessment)
    return response(404, {"error": "No risk assessment has been saved yet."})


def parse_body(event: dict) -> dict:
    body = event.get("body")
    if not isinstance(body, str):
        raise ValueError("Request body must be JSON text.")
    if event.get("isBase64Encoded"):
        try:
            body = base64.b64decode(body, validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise ValueError("Request body could not be decoded as UTF-8 JSON.") from error
    try:
        value = json.loads(body)
    except json.JSONDecodeError as error:
        raise ValueError("Request body is not valid JSON.") from error
    if not isinstance(value, dict):
        raise ValueError("Request body must be a JSON object.")
    return value


def validate_report(body: dict) -> tuple[str, float, float, str]:
    incident_type = body.get("incident_type")
    if not isinstance(incident_type, str) or incident_type not in ALLOWED_TYPES:
        raise ValueError("incident_type must be fog, waterlogging, or blocked_road.")

    try:
        latitude = float(body.get("latitude"))
        longitude = float(body.get("longitude"))
    except (TypeError, ValueError) as error:
        raise ValueError("latitude and longitude must be numbers.") from error

    if not math.isfinite(latitude) or not math.isfinite(longitude):
        raise ValueError("latitude and longitude must be finite numbers.")

    if not LATITUDE_RANGE[0] <= latitude <= LATITUDE_RANGE[1]:
        raise ValueError("latitude is outside the Dehradun demo area.")
    if not LONGITUDE_RANGE[0] <= longitude <= LONGITUDE_RANGE[1]:
        raise ValueError("longitude is outside the Dehradun demo area.")

    description = body.get("description", "")
    if not isinstance(description, str):
        raise ValueError("description must be text.")
    description = description.strip()
    if len(description) > MAX_DESCRIPTION_LENGTH:
        raise ValueError(f"description must be {MAX_DESCRIPTION_LENGTH} characters or fewer.")
    return incident_type, latitude, longitude, description


def lambda_handler(event: dict, context) -> dict:
    if not TABLE_NAME:
        return response(500, {"error": "TABLE_NAME Lambda environment variable is not set."})

    request_context = event.get("requestContext") or {}
    http_context = request_context.get("http") or {}
    method = str(http_context.get("method", "POST")).upper()
    if method == "GET":
        request_path = event.get("rawPath") or http_context.get("path") or ""
        if request_path.rstrip("/").endswith("/assessment"):
            try:
                return latest_assessment()
            except Exception:
                print("Failed to read the latest risk assessment from S3.")
                raise
        try:
            return list_recent_incidents(event)
        except Exception:
            print("Failed to query recent incident reports from DynamoDB.")
            raise
    if method != "POST":
        return response(405, {"error": "Only GET and POST are supported."})

    try:
        body = parse_body(event)
        incident_type, latitude, longitude, description = validate_report(body)
    except ValueError as error:
        return response(400, {"error": str(error)})

    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    incident_id = str(uuid.uuid4())
    item = {
        "city_id": CITY_ID,
        "reported_at_id": f"{now}#{incident_id}",
        "incident_id": incident_id,
        "incident_type": incident_type,
        "latitude": Decimal(str(latitude)),
        "longitude": Decimal(str(longitude)),
        "description": description,
        "reported_at_utc": now,
        "status": "unverified",
        "source": "citizen_report",
    }

    try:
        DYNAMODB.Table(TABLE_NAME).put_item(Item=item)
    except Exception:
        # Do not return internal AWS details to a public caller. The exception
        # still reaches CloudWatch so an operator can diagnose the failure.
        print("Failed to save incident report to DynamoDB.")
        raise

    return response(201, {
        "message": "Incident report received for review.",
        "incident_id": incident_id,
        "status": "unverified",
        "reported_at_utc": now,
    })
