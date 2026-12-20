# BharatPulse demo video script

## Before recording

1. Open the deployed Amplify site and enter the API Gateway Invoke URL when the connection box appears. Use the base URL only, without `/incidents` or `/assessment`.
2. Confirm the API status says **API connected** and the risk assessment card has loaded.
3. Keep the page in a wide browser window. Do not show AWS account IDs or credentials.

## 75-second walkthrough

**Opening (10 seconds)**  
“BharatPulse brings Dehradun weather estimates and community disruption reports together in one city-level view.”

**Live conditions (15 seconds)**  
Point to temperature, visibility, and PM2.5/PM10.  
“Weather and air-quality values come from Open-Meteo and are model estimates. Air quality is shown for context; it does not decide the road-disruption score.”

**Assessment (20 seconds)**  
Point to the disruption score, confidence, and evidence factors.  
“An hourly AWS evaluator combines fresh weather conditions with recent community reports. The score shows its evidence and is a prototype signal for human review, not an official warning.”

**Community report (20 seconds)**  
Choose **Report an issue**, select an incident type, keep or adjust the demo coordinates, then submit.  
“Reports are stored in DynamoDB and start as unverified. The page hides exact coordinates from the public list.”

**Close (10 seconds)**  
“The backend pipeline is running on AWS. Live traffic speeds and closures, public notifications, and a richer frontend are future improvements.”

Use a test report only. Avoid entering personal details or a private home location.
