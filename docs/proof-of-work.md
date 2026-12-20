# BharatPulse - Proof of Work

This document records the working project components and the evidence available for each. The AWS console screenshots and response outputs were shared during project setup; they are not automatically saved into this repository. Before making the repository public, add sanitized screenshots to `docs/evidence/` if you want the images included.

## Evidence summary

| Feature | Evidence observed | Result |
|---|---|---|
| Scheduled data collection | AWS Lambda test succeeded and returned an S3 quality-report key. | Weather and air-quality collector runs save timestamped data and quality reports. |
| Collector schedules | AWS Lambda trigger view showed enabled weather, air-quality, and road schedules. | Hourly weather, 12-hour air quality, and weekly roads. |
| Incident submission | `POST /incidents` returned an incident ID and `unverified` status. | API accepted the report. |
| Incident storage and listing | DynamoDB contained the submitted reports; `GET /incidents` returned three reports during testing. | API persistence and listing worked. The three entries were test reports. |
| Risk evaluation | User confirmed the evaluator deployment and scheduled run were completed. | The evaluator writes assessment JSON to S3. Capture its successful Lambda result and S3 object as screenshots for a stronger demo record. |

## What to capture for a presentation

Save images in `docs/evidence/` and use simple names such as:

1. `collector-schedules-enabled.png` - the three collector schedules shown as enabled.
2. `incident-api-post-success.png` - successful `POST /incidents` response. Hide account IDs and any personal information.
3. `dynamodb-incident-records.png` - test records in the incidents table. Hide account details and avoid exposing precise private locations.
4. `risk-evaluator-success.png` - successful evaluator Lambda response showing the S3 assessment key.
5. `s3-assessment-object.png` - the assessment JSON path in the S3 bucket.

The evaluator score is a prototype rule result, not an official warning. Community reports in the test evidence are unverified.

## Reproducibility

Deployment source and packages are in `aws/`. The evaluator Lambda package is `aws/risk_evaluator/lambda_function.zip`; its function source is `aws/risk_evaluator/lambda_function.py`. Its IAM policy template is next to the source file and contains a placeholder for the AWS account ID, which must be replaced before applying it.
