import React, { useCallback, useEffect, useMemo, useState } from "react";

const DEFAULT_LAT = 30.3244;
const DEFAULT_LON = 78.0339;
const ENV_API_BASE = (import.meta.env.VITE_INCIDENT_API_URL || "").trim().replace(/\/$/, "");
const INCIDENT_TYPES = ["fog", "waterlogging", "blocked_road"];

function readSavedApi() {
  try {
    return localStorage.getItem("bharatpulse_api_base") || ENV_API_BASE;
  } catch {
    return ENV_API_BASE;
  }
}

function displayType(value = "") {
  return value.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function displayTime(value) {
  if (!value) return "Time unavailable";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
}

function weatherLabel(code) {
  if ([45, 48].includes(code)) return "Foggy";
  if ([51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82].includes(code)) return "Rain nearby";
  if ([71, 73, 75, 77, 85, 86].includes(code)) return "Snow";
  if ([95, 96, 99].includes(code)) return "Thunderstorm";
  if (code === 0) return "Clear skies";
  if ([1, 2, 3].includes(code)) return "Cloudy";
  return "Current conditions";
}

function Glyph({ name, size = 20 }) {
  const common = { width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.7, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true };
  const paths = {
    pulse: <><path d="M3 12h4l3-8 4 16 3-8h4" /><circle cx="3" cy="12" r="1" fill="currentColor" stroke="none" /><circle cx="21" cy="12" r="1" fill="currentColor" stroke="none" /></>,
    cloud: <><path d="M7 18h10a4 4 0 0 0 .3-8A6 6 0 0 0 6 8a4.5 4.5 0 0 0 1 10Z" /><path d="m9 21 1-2m4 2 1-2" /></>,
    wind: <><path d="M3 8h12a2 2 0 1 0-2-2M2 12h17a2 2 0 1 1-2 2M4 16h7a2 2 0 1 1-2 2" /></>,
    pin: <><path d="M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0Z" /><circle cx="12" cy="10" r="2.5" /></>,
    plus: <><path d="M12 5v14M5 12h14" /></>,
    refresh: <><path d="M20 7v5h-5M4 17v-5h5" /><path d="M5.6 9A7 7 0 0 1 18 6l2 2M4 16l2 2a7 7 0 0 0 12.4-3" /></>,
    shield: <><path d="M12 3 20 6v5c0 5-3.4 8.2-8 10-4.6-1.8-8-5-8-10V6l8-3Z" /><path d="m9 12 2 2 4-4" /></>,
    arrow: <><path d="M7 17 17 7M8 7h9v9" /></>,
    close: <><path d="m6 6 12 12M18 6 6 18" /></>,
  };
  return <svg {...common}>{paths[name] || paths.pulse}</svg>;
}

function TrendChart({ values = [] }) {
  const numbers = values.map(Number).filter(Number.isFinite).slice(0, 12);
  if (numbers.length < 2) return <div className="chart-empty">Hourly outlook will appear when the feed is ready.</div>;
  const min = Math.min(...numbers);
  const max = Math.max(...numbers);
  const span = Math.max(1, max - min);
  const points = numbers.map((value, index) => `${12 + index * (276 / (numbers.length - 1))},${74 - ((value - min) / span) * 58}`).join(" ");
  const area = `12,80 ${points} 288,80`;
  return (
    <div className="chart-wrap">
      <svg className="trend-chart" viewBox="0 0 300 90" role="img" aria-label="Visibility estimate for the next hours">
        <defs><linearGradient id="chartFill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="#a8d6a5" stopOpacity=".5" /><stop offset="100%" stopColor="#a8d6a5" stopOpacity="0" /></linearGradient></defs>
        <path d="M12 16H288M12 45H288M12 74H288" className="chart-grid" />
        <polygon points={area} fill="url(#chartFill)" />
        <polyline points={points} className="chart-line" />
      </svg>
      <div className="chart-labels"><span>Now</span><span>+6 hours</span></div>
    </div>
  );
}

export default function App() {
  const [apiBase, setApiBase] = useState(readSavedApi);
  const [apiDraft, setApiDraft] = useState(readSavedApi);
  const [settingsOpen, setSettingsOpen] = useState(!readSavedApi());
  const [apiState, setApiState] = useState("checking");
  const [conditions, setConditions] = useState({ weather: null, air: null, fetchedAt: null, error: "" });
  const [community, setCommunity] = useState({ incidents: [], assessment: null, loading: false, error: "" });
  const [reportOpen, setReportOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [reportMessage, setReportMessage] = useState(null);
  const [form, setForm] = useState({ incident_type: "fog", latitude: String(DEFAULT_LAT), longitude: String(DEFAULT_LON), description: "" });
  const [conditionLoading, setConditionLoading] = useState(false);

  const refreshConditions = useCallback(async () => {
    setConditionLoading(true);
    const weatherUrl = "https://api.open-meteo.com/v1/forecast?latitude=30.3244&longitude=78.0339&current=temperature_2m,relative_humidity_2m,precipitation,rain,weather_code,wind_speed_10m,visibility&hourly=visibility,precipitation_probability,precipitation&forecast_days=1&timezone=Asia%2FKolkata";
    const airUrl = "https://air-quality-api.open-meteo.com/v1/air-quality?latitude=30.3244&longitude=78.0339&current=pm10,pm2_5&timezone=Asia%2FKolkata";
    try {
      const [weatherResponse, airResponse] = await Promise.all([fetch(weatherUrl), fetch(airUrl)]);
      if (!weatherResponse.ok) throw new Error(`Weather source returned ${weatherResponse.status}`);
      if (!airResponse.ok) throw new Error(`Air-quality source returned ${airResponse.status}`);
      const [weather, air] = await Promise.all([weatherResponse.json(), airResponse.json()]);
      setConditions({ weather, air, fetchedAt: new Date().toISOString(), error: "" });
    } catch (error) {
      setConditions((current) => ({ ...current, error: `${error.message}. Existing values may be from the previous refresh.` }));
    } finally {
      setConditionLoading(false);
    }
  }, []);

  const refreshCommunity = useCallback(async (base = apiBase) => {
    if (!base) {
      setApiState("not-connected");
      setCommunity((current) => ({ ...current, loading: false, error: "Connect your API Gateway URL to load reports and the AWS assessment." }));
      return;
    }
    setCommunity((current) => ({ ...current, loading: true, error: "" }));
    const normalized = base.trim().replace(/\/$/, "");
    try {
      const [reportsResponse, assessmentResponse] = await Promise.all([
        fetch(`${normalized}/incidents?limit=50`),
        fetch(`${normalized}/assessment`),
      ]);
      const [reports, assessment] = await Promise.all([reportsResponse.json(), assessmentResponse.json()]);
      if (!reportsResponse.ok) throw new Error(reports.error || `Incident API returned ${reportsResponse.status}`);
      if (!assessmentResponse.ok && assessmentResponse.status !== 404) throw new Error(assessment.error || `Assessment API returned ${assessmentResponse.status}`);
      setCommunity({ incidents: Array.isArray(reports.incidents) ? reports.incidents : [], assessment: assessmentResponse.ok ? assessment : null, loading: false, error: assessmentResponse.status === 404 ? "No assessment is available yet. The hourly evaluator has not saved one." : "" });
      setApiState("connected");
    } catch (error) {
      setCommunity((current) => ({ ...current, loading: false, error: `${error.message}. Check the API URL, routes, and CORS settings.` }));
      setApiState("error");
    }
  }, [apiBase]);

  useEffect(() => {
    refreshConditions();
    const timer = window.setInterval(refreshConditions, 10 * 60 * 1000);
    return () => window.clearInterval(timer);
  }, [refreshConditions]);

  useEffect(() => {
    refreshCommunity();
  }, [refreshCommunity]);

  const current = conditions.weather?.current || {};
  const currentAir = conditions.air?.current || {};
  const hourly = conditions.weather?.hourly || {};
  const visibilityKm = Number.isFinite(Number(current.visibility)) ? Number(current.visibility) / 1000 : null;
  const risk = community.assessment;
  const localSignalCount = useMemo(() => community.incidents.filter((incident) => {
    const age = Date.now() - new Date(incident.reported_at_utc).getTime();
    return Number.isFinite(age) && age <= 6 * 60 * 60 * 1000;
  }).length, [community.incidents]);

  function saveApi(event) {
    event.preventDefault();
    const cleaned = apiDraft.trim().replace(/\/$/, "");
    if (!/^https:\/\//i.test(cleaned) || /\/incidents$/i.test(cleaned) || /\/assessment$/i.test(cleaned)) {
      setCommunity((state) => ({ ...state, error: "Paste the API Gateway Invoke URL only. Do not add /incidents or /assessment." }));
      return;
    }
    try { localStorage.setItem("bharatpulse_api_base", cleaned); } catch { /* in-memory setting still works */ }
    setApiBase(cleaned);
    setApiDraft(cleaned);
    setSettingsOpen(false);
    setCommunity((state) => ({ ...state, error: "" }));
  }

  async function submitReport(event) {
    event.preventDefault();
    setSubmitting(true);
    setReportMessage(null);
    try {
      const response = await fetch(`${apiBase.replace(/\/$/, "")}/incidents`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ incident_type: form.incident_type, latitude: Number(form.latitude), longitude: Number(form.longitude), description: form.description.trim() }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `API returned ${response.status}`);
      setReportMessage({ type: "success", text: `Report received for review. Status: ${data.status}.` });
      setForm((state) => ({ ...state, description: "" }));
      await refreshCommunity();
    } catch (error) {
      setReportMessage({ type: "error", text: `${error.message}. Check API Gateway CORS and the Invoke URL.` });
    } finally {
      setSubmitting(false);
    }
  }

  const apiLabel = apiState === "connected" ? "API connected" : apiState === "error" ? "API needs attention" : apiState === "checking" ? "Checking API" : "Connect API";
  const weatherTime = current.time ? displayTime(current.time) : "Waiting for weather";
  const assessmentFactors = risk?.factors || [];

  return (
    <div className="app-frame">
      <aside className="side-rail">
        <a className="brand" href="#top" aria-label="BharatPulse home"><span className="brand-icon"><Glyph name="pulse" size={24} /></span><span>bharat<span>pulse</span></span></a>
        <div className="rail-section-label">WORKSPACE</div>
        <a className="rail-link active" href="#overview"><span className="rail-glyph"><Glyph name="pulse" size={18} /></span>Overview</a>
        <a className="rail-link" href="#conditions"><span className="rail-glyph"><Glyph name="cloud" size={18} /></span>Conditions</a>
        <a className="rail-link" href="#community"><span className="rail-glyph"><Glyph name="pin" size={18} /></span>Community reports</a>
        <div className="rail-bottom">
          <div className="rail-status"><span className={`status-dot ${apiState === "connected" ? "online" : ""}`} /><span>{apiState === "connected" ? "AWS API online" : "AWS API not linked"}</span></div>
          <div className="rail-note">A city-level view of changing conditions.</div>
        </div>
      </aside>

      <main className="main-content" id="top">
        <header className="topbar">
          <div className="breadcrumb"><span>India</span><b>/</b><strong>Dehradun</strong><span className="location-tag"><Glyph name="pin" size={13} /> Uttarakhand</span></div>
          <div className="top-actions">
            <span className={`api-pill ${apiState}`}><i />{apiLabel}</span>
            <button className="settings-button" type="button" onClick={() => { setApiDraft(apiBase); setSettingsOpen(true); }}>API settings</button>
            <button className="report-button" type="button" onClick={() => { setReportMessage(null); setReportOpen(true); }}><Glyph name="plus" size={17} /> Report an issue</button>
          </div>
        </header>

        <section className="welcome-row" id="overview">
          <div>
            <div className="eyebrow"><span className="tiny-live" /> CITY INTELLIGENCE <span className="eyebrow-divider">/</span> DEMO VIEW</div>
            <h1>See what’s changing<br /><em>around Dehradun.</em></h1>
            <p className="welcome-copy">Weather models, air-quality estimates, and community reports in one clear view.</p>
            <div className="freshness-line"><span className="fresh-bullet" /> {conditions.fetchedAt ? `Sources refreshed ${displayTime(conditions.fetchedAt)}` : "Connecting to live sources..."}<span className="dot-separator">·</span> Weather and air data are model estimates</div>
          </div>
          <div className="hero-visual" aria-label="Decorative city pulse illustration">
            <div className="hero-orbit orbit-one" /><div className="hero-orbit orbit-two" />
            <div className="hero-pulse"><Glyph name="pulse" size={46} /></div>
            <span className="hero-node node-a" /><span className="hero-node node-b" /><span className="hero-node node-c" />
            <span className="hero-caption">DEHRADUN<br /><b>30.32° N · 78.03° E</b></span>
          </div>
        </section>

        {conditions.error && <div className="inline-alert"><span>!</span>{conditions.error}</div>}
        {community.error && <div className={`inline-alert ${community.error.includes("No assessment") ? "soft-alert" : ""}`}><span>{community.error.includes("No assessment") ? "i" : "!"}</span>{community.error}</div>}

        <section className="metrics-grid" id="conditions" aria-label="Current conditions">
          <article className="metric-card weather-card">
            <div className="metric-top"><span className="metric-icon weather-icon"><Glyph name="cloud" size={21} /></span><span className="source-badge">OPEN-METEO</span></div>
            <div className="metric-label">AIR & WEATHER</div>
            <div className="metric-main"><strong>{current.temperature_2m ?? "--"}<small>°C</small></strong><span className="weather-condition">{current.weather_code !== undefined ? weatherLabel(Number(current.weather_code)) : "Loading live data"}</span></div>
            <div className="metric-foot"><span>Humidity {current.relative_humidity_2m ?? "--"}%</span><span>Wind {current.wind_speed_10m ?? "--"} km/h</span></div>
            <div className="metric-timestamp">Model current estimate · {weatherTime}</div>
          </article>
          <article className="metric-card visibility-card">
            <div className="metric-top"><span className="metric-icon visibility-icon"><Glyph name="wind" size={20} /></span><span className="metric-tag">ROAD VISIBILITY</span></div>
            <div className="metric-label">VISIBILITY</div>
            <div className="metric-main"><strong>{visibilityKm === null ? "--" : visibilityKm.toFixed(1)}<small> km</small></strong><span className={`condition-chip ${visibilityKm !== null && visibilityKm < 3 ? "watch" : "calm"}`}>{visibilityKm !== null && visibilityKm < 3 ? "Reduced" : "View range"}</span></div>
            <div className="mini-meter"><span style={{ width: `${visibilityKm === null ? 0 : Math.max(8, Math.min(100, visibilityKm / 10 * 100))}%` }} /></div>
            <div className="metric-timestamp">Weather model · {current.time || "Awaiting update"}</div>
          </article>
          <article className="metric-card air-card">
            <div className="metric-top"><span className="metric-icon air-icon"><span className="particle-mark">PM</span></span><span className="source-badge">CAMS MODEL</span></div>
            <div className="metric-label">PARTICULATE MATTER</div>
            <div className="particle-values"><div><strong>{currentAir.pm2_5 ?? "--"}</strong><span>PM2.5 <small>µg/m³</small></span></div><div className="particle-divider" /><div><strong>{currentAir.pm10 ?? "--"}</strong><span>PM10 <small>µg/m³</small></span></div></div>
            <div className="metric-timestamp">Model estimates · Not official CPCB AQI</div>
          </article>
          <article className="metric-card reports-metric">
            <div className="metric-top"><span className="metric-icon reports-icon"><Glyph name="pin" size={19} /></span><span className="source-badge">COMMUNITY</span></div>
            <div className="metric-label">REPORTS · LAST 6 HOURS</div>
            <div className="metric-main"><strong>{apiState === "connected" ? localSignalCount : "--"}</strong><span className="report-summary">{localSignalCount === 1 ? "local report" : "local reports"}</span></div>
            <div className="metric-foot"><span>{community.incidents.filter((item) => item.status === "verified").length} verified</span><span>{community.incidents.filter((item) => item.status !== "verified").length} unverified</span></div>
            <div className="metric-timestamp">Citizen submissions · Check status before acting</div>
          </article>
        </section>

        <section className="dashboard-grid">
          <article className="surface outlook-card">
            <div className="surface-heading"><div><span className="eyebrow">NEXT HOURS</span><h2>Visibility outlook</h2></div><span className="surface-icon"><Glyph name="wind" size={18} /></span></div>
            <div className="outlook-stats"><strong>{visibilityKm === null ? "--" : `${visibilityKm.toFixed(1)} km`}</strong><span>current model visibility</span></div>
            <TrendChart values={hourly.visibility?.slice(0, 12) || []} />
            <div className="outlook-footer"><span><i className="legend-line" /> Visibility estimate</span><span>Next 12 model hours</span></div>
          </article>

          <article className="surface assessment-card">
            <div className="surface-heading"><div><span className="eyebrow">AWS RISK EVALUATOR</span><h2>Disruption assessment</h2></div><span className="surface-icon"><Glyph name="shield" size={18} /></span></div>
            {risk ? (
              <>
                <div className="risk-score-row"><div className="risk-score"><strong>{risk.disruption_score}</strong><span>/100</span></div><div><span className={`risk-level ${risk.disruption_level}`}>{risk.disruption_level} signal</span><p className="risk-meta">Confidence {risk.confidence_score}% · city-level</p></div></div>
                <div className="risk-meter"><span className={`risk-fill ${risk.disruption_level}`} style={{ width: `${Math.min(100, Number(risk.disruption_score) || 0)}%` }} /></div>
                <div className="decision-banner"><Glyph name="shield" size={16} /><span>{risk.decision === "candidate_for_review" ? "Candidate for human review" : "No candidate alert right now"}</span><b>NOT AN OFFICIAL WARNING</b></div>
                <div className="factor-list">
                  {assessmentFactors.length ? assessmentFactors.slice(0, 3).map((factor) => <div className="factor-row" key={factor.name}><span className="factor-dot" /><span>{factor.evidence}</span><b>+{factor.points}</b></div>) : <div className="factor-row"><span className="factor-dot calm" /><span>No disruption signals crossed the demo rules.</span><b>+0</b></div>}
                </div>
                <div className="assessment-time">Updated {displayTime(risk.generated_at_utc)}</div>
              </>
            ) : (
              <div className="assessment-empty"><div className="empty-shield"><Glyph name="shield" size={25} /></div><strong>{community.loading ? "Loading latest assessment..." : apiBase ? "Waiting for an assessment" : "Connect your AWS API"}</strong><p>{apiBase ? "The evaluator writes a city-level assessment to S3 each hour. It appears here after the API route is connected." : "Add your API Gateway Invoke URL to load the AWS assessment and community reports."}</p><button type="button" onClick={() => setSettingsOpen(true)}>Connect API <Glyph name="arrow" size={14} /></button></div>
            )}
          </article>
        </section>

        <section className="surface community-section" id="community">
          <div className="community-heading"><div><span className="eyebrow">LOCAL EYES, SHARED SIGNALS</span><h2>Community reports</h2><p>Reports are unverified until reviewed by a person.</p></div><div className="community-actions"><button className="quiet-button" type="button" onClick={() => refreshCommunity()} disabled={community.loading}><Glyph name="refresh" size={15} /> {community.loading ? "Refreshing" : "Refresh"}</button><button className="dark-button" type="button" onClick={() => { setReportMessage(null); setReportOpen(true); }}><Glyph name="plus" size={16} /> Add report</button></div></div>
          <div className="report-table-head"><span>INCIDENT</span><span>STATUS</span><span>REPORTED</span><span>AREA</span></div>
          {community.incidents.length ? community.incidents.slice(0, 6).map((incident) => <div className="report-row" key={incident.incident_id}><div className="report-kind"><span className={`incident-mark ${incident.incident_type || ""}`}><Glyph name={incident.incident_type === "fog" ? "cloud" : incident.incident_type === "blocked_road" ? "wind" : "pin"} size={17} /></span><strong>{displayType(incident.incident_type)}</strong></div><span><i className={`status-indicator ${incident.status === "verified" ? "verified" : "unverified"}`} />{incident.status || "unverified"}</span><span className="report-time">{displayTime(incident.reported_at_utc)}</span><span className="coarse-area">Dehradun demo area</span></div>) : <div className="report-empty"><span className="empty-report-icon"><Glyph name="pin" size={20} /></span><strong>{community.loading ? "Loading reports..." : apiBase ? "No recent reports found" : "Connect to load reports"}</strong><p>{apiBase ? "When residents report fog, waterlogging, or a blocked road, it will appear here." : "Your API Gateway URL connects this page to the live incident feed."}</p></div>}
          <div className="table-foot"><span>Showing the latest reports from the incident API</span><span>Exact coordinates are hidden in this view</span></div>
        </section>

        <footer className="page-footer"><div><span className="footer-brand"><Glyph name="pulse" size={17} /> BharatPulse</span><span>Hyperlocal disruption intelligence · Dehradun</span></div><div><span className="footer-note"><i /> Model estimates and community reports can be delayed or incomplete.</span><span className="footer-credit">Open-Meteo · OpenStreetMap contributors</span></div></footer>
      </main>

      {settingsOpen && <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setSettingsOpen(false); }}><section className="modal-card" role="dialog" aria-modal="true" aria-labelledby="settings-title"><button className="modal-close" onClick={() => setSettingsOpen(false)} aria-label="Close settings"><Glyph name="close" size={18} /></button><span className="modal-icon"><Glyph name="pulse" size={22} /></span><span className="eyebrow">ONE-TIME SETUP</span><h2 id="settings-title">Connect the incident API</h2><p>Paste the API Gateway Invoke URL from your AWS console. The URL is saved only in this browser.</p><form onSubmit={saveApi}><label>API Gateway Invoke URL<input value={apiDraft} onChange={(event) => setApiDraft(event.target.value)} placeholder="https://your-api.execute-api.ap-south-1.amazonaws.com" autoFocus /></label><small>Paste the base URL. Do not add <code>/incidents</code> or <code>/assessment</code>.</small><button className="modal-submit" type="submit">Save and connect <Glyph name="arrow" size={16} /></button></form><div className="modal-footnote"><Glyph name="shield" size={15} /> No AWS credentials are stored in this page.</div></section></div>}

      {reportOpen && <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setReportOpen(false); }}><section className="modal-card report-modal" role="dialog" aria-modal="true" aria-labelledby="report-modal-title"><button className="modal-close" onClick={() => setReportOpen(false)} aria-label="Close report form"><Glyph name="close" size={18} /></button><span className="modal-icon report-modal-icon"><Glyph name="pin" size={21} /></span><span className="eyebrow">COMMUNITY SIGNAL</span><h2 id="report-modal-title">Report a local disruption</h2><p>Share an approximate point in the Dehradun demo area. Submissions start as unverified.</p>{reportMessage && <div className={`form-result ${reportMessage.type}`}>{reportMessage.text}</div>}<form onSubmit={submitReport}><label>What are you seeing?<select value={form.incident_type} onChange={(event) => setForm((state) => ({ ...state, incident_type: event.target.value }))}>{INCIDENT_TYPES.map((type) => <option value={type} key={type}>{displayType(type)}</option>)}</select></label><div className="coordinate-row"><label>Latitude<input type="number" step="any" min="30.25" max="30.45" value={form.latitude} onChange={(event) => setForm((state) => ({ ...state, latitude: event.target.value }))} required /></label><label>Longitude<input type="number" step="any" min="77.95" max="78.15" value={form.longitude} onChange={(event) => setForm((state) => ({ ...state, longitude: event.target.value }))} required /></label></div><small className="privacy-hint">Use approximate public-road coordinates. Never report a private home or include personal information.</small><label>Extra detail <span className="optional">(optional)</span><textarea rows="3" maxLength="500" value={form.description} onChange={(event) => setForm((state) => ({ ...state, description: event.target.value }))} placeholder="A short detail about the disruption" /></label><button className="modal-submit" type="submit" disabled={submitting || apiState !== "connected"}>{submitting ? "Sending..." : apiState === "connected" ? "Send for review" : "Connect API first"} <Glyph name="arrow" size={16} /></button></form><div className="modal-footnote"><Glyph name="shield" size={15} /> Reports are unverified until checked.</div></section></div>}
    </div>
  );
}
