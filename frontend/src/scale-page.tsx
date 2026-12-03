import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { api, ApiError } from "./api";
import { CameraIcon, CheckIcon, FlameIcon, ScaleIcon } from "./icons";
import "./scale.css";

type Esp32Meal = {
  id: number;
  meal_id?: number;
  dish: string;
  full_dish?: string;
  weight_g: number;
  cal: number;
  pro: number;
  carb: number;
  fat: number;
  nutrition_source?: string;
  micros?: {
    calcium_mg?: number;
    iron_mg?: number;
    potassium_mg?: number;
    sodium_mg?: number;
    vitc_mg?: number;
  };
  timestamp: string;
  status: string;
  logged?: boolean;
  message?: string;
};

type Esp32StatusResponse = {
  customer_id: string;
  user_name: string;
  latest_meal: Esp32Meal | null;
  history: Esp32Meal[];
};

type Esp32UploadResponse = {
  status: string;
  logged: boolean;
  dish?: string;
  weight_g?: number;
  cal?: number;
  pro?: number;
  carb?: number;
  fat?: number;
  nutrition_source?: string;
  message?: string;
};

export function ScalePage() {
  const [data, setData] = useState<Esp32StatusResponse | null>(null);
  const [copied, setCopied] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastSync, setLastSync] = useState<Date>(new Date());
  const [uploadBusy, setUploadBusy] = useState(false);
  const [testResult, setTestResult] = useState<Esp32UploadResponse | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const fetchStatus = async () => {
    try {
      const res = await api<Esp32StatusResponse>("/api/esp32/status");
      setData(res);
      setLastSync(new Date());
      setError(null);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Unable to sync scale status.");
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void fetchStatus();
    // Poll every 3 seconds for live ESP32 scale updates
    const interval = setInterval(() => {
      void fetchStatus();
    }, 3000);
    return () => clearInterval(interval);
  }, []);

  const copyCustomerId = () => {
    if (!data?.customer_id) return;
    void navigator.clipboard.writeText(data.customer_id);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleTestUpload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !data?.customer_id) return;

    setUploadBusy(true);
    setTestResult(null);

    try {
      const arrayBuffer = await file.arrayBuffer();
      const res = await fetch("/api/esp32/log-meal", {
        method: "POST",
        headers: {
          "Content-Type": "image/jpeg",
          "X-Customer-ID": data.customer_id,
        },
        body: arrayBuffer,
      });

      const json = (await res.json()) as Esp32UploadResponse;
      setTestResult(json);
      // Immediately refresh dashboard
      await fetchStatus();
    } catch (err) {
      setTestResult({
        status: "error",
        logged: false,
        message: "Upload failed",
      });
    } finally {
      setUploadBusy(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  // Format 20x4 LCD Lines
  const formatLcdLines = (m: Esp32Meal | Esp32UploadResponse | null | undefined) => {
    if (!m || (m.logged === false)) {
      return [
        "SWASTHYA VISION".padEnd(20),
        "Scale: Ready".padEnd(20),
        "Place dish on plate".padEnd(20),
        "Waiting for scan...".padEnd(20),
      ];
    }
    const dish = (m.dish || "Meal").slice(0, 20).padEnd(20);
    const line2 = `${m.weight_g || 0}g       ${m.cal || 0} kcal`.slice(0, 20).padEnd(20);
    const line3 = `P:${m.pro || 0} C:${m.carb || 0} F:${m.fat || 0}`.slice(0, 20).padEnd(20);
    const line4 = (m.message || "Meal Logged!").slice(0, 20).padEnd(20);
    return [dish, line2, line3, line4];
  };

  const activeLcdData = (testResult?.logged ? testResult : data?.latest_meal) || null;
  const lcdLines = formatLcdLines(activeLcdData);

  return (
    <div className="fit-page scale-page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Hardware Integration</p>
          <h1>Smart Scale (ESP32)</h1>
          <p className="muted">
            Live AI food identification and digital scale nutrition logger. Headless scans automatically sync to your diary.
          </p>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
          <span className="scale-pill is-live">
            <span className="scale-pulse" />
            Live Polling (3s)
          </span>
          <span className="muted" style={{ fontSize: "0.75rem" }}>
            Updated: {lastSync.toLocaleTimeString()}
          </span>
        </div>
      </header>

      {error && (
        <div className="card" style={{ borderColor: "#fca5a5", background: "#fef2f2", color: "#991b1b", padding: "1rem" }}>
          <p style={{ margin: 0, fontWeight: 500 }}>{error}</p>
        </div>
      )}

      {/* Hero Section: Firmware Credentials & LCD Preview */}
      <div className="scale-hero-grid">
        {/* Hardware Setup Card */}
        <div className="scale-card">
          <div className="scale-card-header">
            <h2 className="scale-card-title">
              <ScaleIcon size={20} />
              Scale Setup & Firmware Config
            </h2>
            <span className="scale-pill is-idle">Hardware Endpoint</span>
          </div>

          <p className="scale-config-meta">
            Flash your ESP32-CAM firmware with your unique Customer ID. The scale POSTs camera frames with this header:
          </p>

          <div className="scale-id-box">
            <div>
              <div style={{ fontSize: "0.725rem", color: "var(--color-muted)", textTransform: "uppercase", marginBottom: "0.25rem" }}>
                Your Scale Customer ID (X-Customer-ID)
              </div>
              <div className="scale-id-value">
                {data?.customer_id || (loading ? "Loading..." : "Unavailable")}
              </div>
            </div>
            <button
              type="button"
              className="button"
              onClick={copyCustomerId}
              disabled={!data?.customer_id}
              style={{ minWidth: "110px" }}
            >
              {copied ? (
                <>
                  <CheckIcon size={16} /> Copied!
                </>
              ) : (
                "Copy ID"
              )}
            </button>
          </div>

          <p className="scale-config-meta">
            <strong>Endpoint:</strong> <code>POST /api/esp32/log-meal</code><br />
            <strong>Header:</strong> <code>X-Customer-ID: {data?.customer_id || "YOUR_CUSTOMER_ID"}</code><br />
            <strong>Payload:</strong> Raw binary <code>image/jpeg</code> bytes directly from camera sensor.
          </p>
        </div>

        {/* 20x4 LCD Display Simulation */}
        <div className="scale-card">
          <div className="scale-card-header">
            <h2 className="scale-card-title">
              20x4 Digital LCD Monitor
            </h2>
            <span className="scale-pill is-live">Hardware Output</span>
          </div>

          <div className="lcd-container">
            <div className="lcd-screen">
              {lcdLines.map((line, idx) => (
                <div key={idx} className="lcd-line">
                  {line}
                </div>
              ))}
            </div>
          </div>

          <p className="scale-config-meta">
            Exact payload received and rendered on the ESP32 physical I2C/LiquidCrystal 2004 display.
          </p>
        </div>
      </div>

      {/* Latest Scanned Meal Highlight */}
      <div className="scale-card scale-meal-hero">
        <div className="scale-card-header">
          <h2 className="scale-card-title">
            <FlameIcon size={20} />
            Latest Smart Scale Meal
          </h2>
          {data?.latest_meal ? (
            <span className="scale-pill is-live">
              {new Date(data.latest_meal.timestamp).toLocaleString()}
            </span>
          ) : (
            <span className="scale-pill is-idle">No Scale Meal Logged Yet</span>
          )}
        </div>

        {data?.latest_meal ? (
          <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
            <div className="scale-dish-heading">
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                  <h3 className="scale-dish-name">{data.latest_meal.dish}</h3>
                  {data.latest_meal.nutrition_source === "INDB" && (
                    <span className="scale-pill" style={{ background: "#e0f2fe", color: "#0369a1", fontSize: "0.75rem" }}>
                      INDB Verified
                    </span>
                  )}
                  {data.latest_meal.nutrition_source === "web_search" && (
                    <span className="scale-pill" style={{ background: "#ede9fe", color: "#6d28d9", fontSize: "0.75rem" }}>
                      USDA Web Search
                    </span>
                  )}
                  {data.latest_meal.nutrition_source === "llm_fallback" && (
                    <span className="scale-pill is-idle" style={{ fontSize: "0.75rem" }}>
                      USDA Fallback
                    </span>
                  )}
                </div>
                {data.latest_meal.full_dish && data.latest_meal.full_dish !== data.latest_meal.dish && (
                  <p className="muted" style={{ margin: "0.25rem 0 0", fontSize: "0.85rem" }}>
                    Matched: {data.latest_meal.full_dish}
                  </p>
                )}
              </div>
              <span className="scale-weight-badge">{data.latest_meal.weight_g} g</span>
            </div>

            <div className="scale-macro-grid">
              <div className="scale-macro-item is-cal">
                <div className="scale-macro-value">{data.latest_meal.cal}</div>
                <div className="scale-macro-label">Calories (kcal)</div>
              </div>
              <div className="scale-macro-item">
                <div className="scale-macro-value">{data.latest_meal.pro}g</div>
                <div className="scale-macro-label">Protein</div>
              </div>
              <div className="scale-macro-item">
                <div className="scale-macro-value">{data.latest_meal.carb}g</div>
                <div className="scale-macro-label">Carbs</div>
              </div>
              <div className="scale-macro-item">
                <div className="scale-macro-value">{data.latest_meal.fat}g</div>
                <div className="scale-macro-label">Fats</div>
              </div>
            </div>

            {data.latest_meal.micros && (
              <div className="scale-micros-row">
                <span className="scale-micro-tag">Calcium: {data.latest_meal.micros.calcium_mg ?? 0}mg</span>
                <span className="scale-micro-tag">Iron: {data.latest_meal.micros.iron_mg ?? 0}mg</span>
                <span className="scale-micro-tag">Potassium: {data.latest_meal.micros.potassium_mg ?? 0}mg</span>
                <span className="scale-micro-tag">Sodium: {data.latest_meal.micros.sodium_mg ?? 0}mg</span>
                <span className="scale-micro-tag">Vitamin C: {data.latest_meal.micros.vitc_mg ?? 0}mg</span>
              </div>
            )}
          </div>
        ) : (
          <div style={{ padding: "1.5rem 0", textAlign: "center", color: "var(--color-muted)" }}>
            <ScaleIcon size={36} />
            <p style={{ marginTop: "0.5rem" }}>
              Ready for your first scan! Place food on the ESP32 smart scale, or use the test uploader below.
            </p>
          </div>
        )}
      </div>

      {/* Manual Test Ingestion Panel */}
      <div className="scale-card">
        <div className="scale-card-header">
          <h2 className="scale-card-title">
            <CameraIcon size={20} />
            Simulate ESP32 Camera Upload
          </h2>
          <span className="scale-pill is-idle">Hardware Simulator</span>
        </div>
        <p className="scale-config-meta">
          Test the end-to-end pipeline (Pillow Compression &rarr; OpenRouter Vision &rarr; Anuvaad INDB RAG &rarr; Native Database Logging) by uploading a test photo of a meal with a digital scale:
        </p>

        <div
          className="scale-upload-zone"
          onClick={() => fileInputRef.current?.click()}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept="image/jpeg,image/png"
            style={{ display: "none" }}
            onChange={handleTestUpload}
          />
          <CameraIcon size={32} />
          <p style={{ margin: "0.5rem 0 0.25rem", fontWeight: 600 }}>
            {uploadBusy ? "Processing image via Vision & RAG..." : "Click to select a food/scale JPEG image"}
          </p>
          <span className="muted" style={{ fontSize: "0.75rem" }}>
            Sent directly as binary JPEG stream with your X-Customer-ID header
          </span>
        </div>

        {testResult && (
          <div
            style={{
              padding: "0.75rem 1rem",
              borderRadius: "0.5rem",
              background: testResult.logged ? "#ecfdf5" : "#fef2f2",
              border: `1px solid ${testResult.logged ? "#a7f3d0" : "#fca5a5"}`,
              fontSize: "0.875rem",
              color: testResult.logged ? "#065f46" : "#991b1b",
            }}
          >
            <strong>Status: {testResult.status}</strong> &mdash; {testResult.message}
            {testResult.logged && (
              <span style={{ marginLeft: "0.5rem" }}>
                ({testResult.dish}, {testResult.weight_g}g, {testResult.cal} kcal)
              </span>
            )}
          </div>
        )}
      </div>

      {/* Recent ESP32 Scans History */}
      <div className="scale-card">
        <div className="scale-card-header">
          <h2 className="scale-card-title">
            ESP32 Meal Scan History
          </h2>
          <span className="scale-pill is-idle">{data?.history?.length || 0} Scans</span>
        </div>

        {data?.history && data.history.length > 0 ? (
          <div style={{ overflowX: "auto" }}>
            <table className="scale-history-table">
              <thead>
                <tr>
                  <th>Dish</th>
                  <th>Source</th>
                  <th>Weight</th>
                  <th>Calories</th>
                  <th>Macros (P / C / F)</th>
                  <th>Timestamp</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.history.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <strong>{item.dish}</strong>
                    </td>
                    <td>
                      {item.nutrition_source === "INDB" ? (
                        <span className="scale-pill" style={{ background: "#e0f2fe", color: "#0369a1", fontSize: "0.7rem" }}>
                          INDB
                        </span>
                      ) : item.nutrition_source === "web_search" ? (
                        <span className="scale-pill" style={{ background: "#ede9fe", color: "#6d28d9", fontSize: "0.7rem" }}>
                          USDA Search
                        </span>
                      ) : (
                        <span className="scale-pill is-idle" style={{ fontSize: "0.7rem" }}>
                          {item.nutrition_source || "Estimated"}
                        </span>
                      )}
                    </td>
                    <td>{item.weight_g} g</td>
                    <td>{item.cal} kcal</td>
                    <td>{item.pro}g / {item.carb}g / {item.fat}g</td>
                    <td className="muted" style={{ fontSize: "0.8rem" }}>
                      {new Date(item.timestamp).toLocaleString()}
                    </td>
                    <td>
                      <span className="scale-pill is-live" style={{ fontSize: "0.7rem" }}>
                        Logged
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted" style={{ textAlign: "center", padding: "1.5rem 0" }}>
            No recent ESP32 scale logs found.
          </p>
        )}
      </div>
    </div>
  );
}
