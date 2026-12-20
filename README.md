# BharatPulse

BharatPulse combines current Dehradun weather and air-quality estimates with community reports to make a simple, explainable city-level disruption assessment.

## Live demo

- **Dashboard:** [BharatPulse Dehradun](https://bharatpulse-dehradun.amplify.app/)
- **Connect the dashboard:** Open the dashboard's API settings and enter the API Gateway Invoke URL for the incident API. Use the base URL only; the page adds `/incidents` and `/assessment` itself.

## MVP status

| Part | Status |
|---|---|
| Weather, air-quality, and road-map collection | Deployed and scheduled in AWS |
| Incident API | Deployed; `POST /incidents` and `GET /incidents` verified |
| Risk evaluator | Deployed, tested, and scheduled hourly; writes assessments to S3 |
| Frontend dashboard | Deployed with AWS Amplify; enter the API Gateway URL in browser settings to load reports |
| Assessment display | Dashboard expects `GET /assessment`; enable this API Gateway route to show the latest assessment in the UI |
| Notifications | Not implemented in this prototype |

Road geometry is an OpenStreetMap snapshot. BharatPulse does not have a live traffic-speed or road-closure feed.

## Data flow

```text
EventBridge schedules -> Collector Lambda -> private S3 raw, processed, and review data
API Gateway -> Incident Lambda -> DynamoDB community reports
EventBridge hourly -> Risk evaluator -> private S3 assessment JSON
Dashboard on Amplify -> API Gateway -> incident reports and latest assessment
```

The risk evaluator reads the newest complete weather and air-quality `current.csv` objects from S3 and recent reports from DynamoDB. It writes results under:

```text
bharatpulse/curated/assessments/assessment_date=YYYY-MM-DD/assessment_id=.../assessment.json
```

The score uses demo rules for low visibility, rain, and recent reports. Repeated same-type reports in roughly the same 100 m area count as one signal. Verified reports carry more weight than unverified reports. Confidence reflects fresh weather data and access to the incident table; it does not confirm an incident is true. Air-quality estimates are context only. The evaluator does not send notifications or identify affected neighborhoods.

## AWS resources

- **S3 bucket:** `bharatpulse-dehradun-data` in Mumbai (`ap-south-1`), kept private.
- **Collector Lambda:** fetches Open-Meteo weather and air-quality estimates and OpenStreetMap road geometry.
- **Incident API:** API Gateway routes `POST /incidents` and `GET /incidents`; DynamoDB table `bharatpulse-incidents` stores reports.
- **Risk evaluator Lambda:** reads current data and incidents, then writes private assessment JSON to S3.
- **EventBridge Scheduler:** collector schedules run hourly for weather, every 12 hours for air quality, and weekly for road geometry; evaluator runs hourly.
- **Amplify Hosting:** serves the dashboard at the live demo link above.

Deployment details and the least-privilege policy template are in [the evaluator folder](aws/risk_evaluator/).

## Data limits

- Open-Meteo provides model-based estimates. PM values are not official CPCB AQI or monitor readings. See [Open-Meteo terms and limits](https://open-meteo.com/en/pricing).
- OpenStreetMap via Overpass provides road geometry, not traffic speeds or closures. Credit [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) when displaying it.
- Community reports remain unverified until reviewed. Do not submit personal details or private home locations.
- Demo thresholds are not official warnings or safety advice.

## Repository contents

- `aws/lambda_collector/` - scheduled public-data collector and deployment ZIP.
- `aws/incident_api/` - incident submission/list API and deployment ZIP.
- `aws/risk_evaluator/` - assessment Lambda, deployment ZIP, and IAM policy template.
- `scripts/` - local ingestion and cleanup scripts for development.
- `frontend/` - React and Vite dashboard source.
- `docs/proof-of-work.md` - evidence summary and screenshot checklist.
- `docs/demo-video-script.md` - short project walkthrough script.

Install local development dependencies with:

```powershell
py -m pip install -r requirements.txt
```

Local scripts are for development only. Scheduled collection and evaluation run in AWS.
