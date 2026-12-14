"use client";

import React, { useEffect, useMemo, useState } from "react";

interface ChannelStatus {
  channel_id: string;
  label: string;
  priority: number;
  requested_w: number;
  allocated_w: number;
  duty_pct: number;
  status: string;
}

interface ForecastSummary {
  predicted_total_w: number;
  predicted_ch1_w: number;
  predicted_ch2_w: number;
  predicted_ch3_w: number;
  horizon_s: number;
  margin_w: number;
}

interface TelemetryPayload {
  session_id?: string;
  asset_id?: string;
  mode?: string;
  budget_watts: number;
  current_state: string;
  reason_code?: string;
  latched_fault: boolean;
  total_watts: number;
  allocated_watts?: number;
  shed_watts?: number;
  channels?: ChannelStatus[];
  forecast?: ForecastSummary;
  sensor_ages_sec?: Record<string, number>;
  calibration?: Record<string, unknown>;
  event_chain?: Record<string, string | null>;
  timestamp_utc?: string;
}

interface DiagnosticEvent {
  timestamp_utc: string;
  category: string;
  reason_code: string;
  detail: Record<string, unknown>;
}

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.trim() || "http://localhost:8000";

function toWsUrl(apiBase: string): string {
  const normalized = apiBase.replace(/\/+$/, "");
  if (normalized.startsWith("https://")) {
    return `${normalized.replace(/^https:\/\//, "wss://")}/ws/telemetry`;
  }
  return `${normalized.replace(/^http:\/\//, "ws://")}/ws/telemetry`;
}

export default function DashboardPage() {
  const [telemetry, setTelemetry] = useState<TelemetryPayload | null>(null);
  const [diagnostics, setDiagnostics] = useState<DiagnosticEvent[]>([]);
  const [budgetInput, setBudgetInput] = useState<string>("8.0");
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [statusBanner, setStatusBanner] = useState<string>("");

  const wsUrl = useMemo(() => toWsUrl(API_BASE), []);

  async function fetchDiagnostics() {
    try {
      const res = await fetch(`${API_BASE}/api/telemetry/diagnostics?limit=25`);
      if (res.ok) {
        const data = await res.json();
        setDiagnostics(Array.isArray(data.events) ? data.events : []);
      }
    } catch {
      // Ignore transient network errors when backend is starting up
    }
  }

  async function fetchLatest() {
    try {
      const res = await fetch(`${API_BASE}/api/telemetry/latest`);
      if (res.ok) {
        const data: TelemetryPayload = await res.json();
        setTelemetry(data);
        setBudgetInput(String(data.budget_watts ?? 8.0));
      }
    } catch {
      // Ignore transient startup errors
    }
  }

  useEffect(() => {
    fetchLatest();
    fetchDiagnostics();

    let socket: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let closed = false;

    const connect = () => {
      if (closed) return;
      socket = new WebSocket(wsUrl);
      socket.onopen = () => setWsConnected(true);
      socket.onclose = () => {
        setWsConnected(false);
        if (!closed) {
          reconnectTimer = setTimeout(connect, 2000);
        }
      };
      socket.onerror = () => setWsConnected(false);
      socket.onmessage = (event) => {
        try {
          const parsed: TelemetryPayload = JSON.parse(event.data);
          setTelemetry(parsed);
        } catch {
          // Ignore malformed frame
        }
      };
    };

    connect();
    const diagInterval = setInterval(fetchDiagnostics, 3000);

    return () => {
      closed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      clearInterval(diagInterval);
      if (socket) socket.close();
    };
  }, [wsUrl]);

  async function handleBudgetUpdate(e: React.FormEvent) {
    e.preventDefault();
    const parsed = Number(budgetInput);
    if (Number.isNaN(parsed)) return;
    try {
      const res = await fetch(`${API_BASE}/api/control/budget`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ budget_watts: parsed }),
      });
      const data = await res.json();
      if (!res.ok) {
        setStatusBanner(`Budget rejected: ${JSON.stringify(data)}`);
      } else {
        setStatusBanner(`Budget updated to ${data.budget_watts} W`);
        await fetchLatest();
      }
    } catch (err) {
      setStatusBanner(`Failed to update budget: ${String(err)}`);
    }
  }

  async function triggerAction(path: string, label: string) {
    try {
      const res = await fetch(`${API_BASE}${path}`, { method: "POST" });
      const data = await res.json();
      setStatusBanner(`${label}: ${JSON.stringify(data)}`);
      await Promise.all([fetchLatest(), fetchDiagnostics()]);
    } catch (err) {
      setStatusBanner(`${label} error: ${String(err)}`);
    }
  }

  const stateBadgeClass = useMemo(() => {
    const st = telemetry?.current_state ?? "NORMAL_BALANCED";
    if (st === "LATCHED_FAULT") return "bg-red-100 text-red-800 border-red-300";
    if (st === "STALE_SAFE_SHED" || st === "SHED_AUX_LED")
      return "bg-amber-100 text-amber-800 border-amber-300";
    return "bg-emerald-100 text-emerald-800 border-emerald-300";
  }, [telemetry?.current_state]);

  return (
    <main className="min-h-screen bg-slate-50 text-slate-900 p-6">
      <div className="max-w-6xl mx-auto space-y-6">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 pb-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">
              D5: Energy Load Balancing Control Console
            </h1>
            <p className="text-sm text-slate-600">
              Station: {telemetry?.asset_id ?? "station_5_microgrid"} • Mode:{" "}
              {telemetry?.mode ?? "SYNTHETIC"} • Session:{" "}
              {telemetry?.session_id ?? "pending"}
            </p>
          </div>
          <div className="flex items-center gap-3">
            <span
              className={`px-3 py-1 rounded-full text-xs font-semibold border ${stateBadgeClass}`}
            >
              {telemetry?.current_state ?? "NORMAL_BALANCED"}
            </span>
            <span className="px-3 py-1 rounded-full text-xs font-medium bg-slate-200 text-slate-800">
              WS: {wsConnected ? "LIVE" : "RECONNECTING"}
            </span>
            <a
              href={`${API_BASE}/api/export/csv`}
              className="px-3 py-1.5 rounded bg-slate-800 text-white text-xs font-medium hover:bg-slate-700"
            >
              Export Audit CSV
            </a>
          </div>
        </header>

        {statusBanner && (
          <div className="rounded border border-slate-300 bg-white px-4 py-2 text-xs text-slate-700">
            {statusBanner}
          </div>
        )}

        {/* Top KPIs */}
        <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs text-slate-500">Power Budget</div>
            <div className="text-2xl font-bold mt-1">
              {(telemetry?.budget_watts ?? 8.0).toFixed(2)} W
            </div>
            <div className="text-xs text-slate-500 mt-1">
              Reason: {telemetry?.reason_code ?? "WITHIN_BUDGET_OPTIMAL"}
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs text-slate-500">Measured / Allocated</div>
            <div className="text-2xl font-bold mt-1">
              {(telemetry?.total_watts ?? 0).toFixed(2)} W{" "}
              <span className="text-sm font-normal text-slate-500">
                / {(telemetry?.allocated_watts ?? 0).toFixed(2)} W
              </span>
            </div>
            <div className="text-xs text-slate-500 mt-1">
              Shed: {(telemetry?.shed_watts ?? 0).toFixed(2)} W
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs text-slate-500">
              Forecast ({telemetry?.forecast?.horizon_s ?? 5.0}s)
            </div>
            <div className="text-2xl font-bold mt-1">
              {(telemetry?.forecast?.predicted_total_w ?? 0).toFixed(2)} W
            </div>
            <div className="text-xs text-slate-500 mt-1">
              Margin: ±{(telemetry?.forecast?.margin_w ?? 0.75).toFixed(2)} W
            </div>
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs text-slate-500">Latched Fault</div>
            <div className="text-2xl font-bold mt-1">
              {telemetry?.latched_fault ? "YES" : "NO"}
            </div>
            <div className="text-xs text-slate-500 mt-1">
              Max Sensor Age:{" "}
              {Math.max(0, ...Object.values(telemetry?.sensor_ages_sec ?? { x: 0 })).toFixed(2)}s
            </div>
          </div>
        </section>

        {/* Priority Channels */}
        <section className="rounded-lg border border-slate-200 bg-white p-4 space-y-3">
          <h2 className="text-base font-semibold">Priority Encoding Channels</h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {(telemetry?.channels ?? []).map((ch) => (
              <div
                key={ch.channel_id}
                className="rounded border border-slate-200 p-3 bg-slate-50 space-y-1"
              >
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold">{ch.label}</span>
                  <span className="text-xs font-mono px-2 py-0.5 rounded bg-white border border-slate-200">
                    {ch.status}
                  </span>
                </div>
                <div className="text-xs text-slate-600">
                  Allocated: <strong>{ch.allocated_w.toFixed(2)} W</strong> (Req:{" "}
                  {ch.requested_w.toFixed(2)} W)
                </div>
                <div className="text-xs text-slate-600">
                  PWM / Output Duty: <strong>{ch.duty_pct.toFixed(1)}%</strong>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Budget & Fault Controls */}
        <section className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <form
            onSubmit={handleBudgetUpdate}
            className="rounded-lg border border-slate-200 bg-white p-4 space-y-3"
          >
            <h2 className="text-base font-semibold">Set Station Power Budget (W)</h2>
            <div className="flex gap-2">
              <input
                type="number"
                step="0.5"
                value={budgetInput}
                onChange={(e) => setBudgetInput(e.target.value)}
                className="w-40 rounded border border-slate-300 px-3 py-1.5 text-sm"
              />
              <button
                type="submit"
                className="rounded bg-blue-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-blue-700"
              >
                Apply Budget
              </button>
            </div>
          </form>

          <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-3">
            <h2 className="text-base font-semibold">Safety & Fault Simulation Controls</h2>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => triggerAction("/api/control/reset", "Manual Reset")}
                className="rounded bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-700"
              >
                Manual Reset
              </button>
              <button
                type="button"
                onClick={() =>
                  triggerAction("/api/test/toggle-sensor-disconnect", "Toggle Sensor Disconnect")
                }
                className="rounded bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700"
              >
                Toggle Sensor Disconnect
              </button>
              <button
                type="button"
                onClick={() =>
                  triggerAction("/api/test/replay-duplicate-command", "Replay Duplicate Command")
                }
                className="rounded bg-slate-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
              >
                Replay Dup Command
              </button>
              <button
                type="button"
                onClick={() => triggerAction("/api/test/send-expired-command", "Expired Command")}
                className="rounded bg-slate-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
              >
                Send Expired Cmd
              </button>
              <button
                type="button"
                onClick={() =>
                  triggerAction("/api/test/inject-actuator-fault", "Inject Actuator Fault")
                }
                className="rounded bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-700"
              >
                Inject Actuator Fault
              </button>
            </div>
          </div>
        </section>

        {/* Diagnostics Feed */}
        <section className="rounded-lg border border-slate-200 bg-white p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold">
              Telemetry & Command Diagnostics ({diagnostics.length})
            </h2>
            <button
              type="button"
              onClick={fetchDiagnostics}
              className="text-xs text-blue-600 hover:underline"
            >
              Refresh
            </button>
          </div>
          {diagnostics.length === 0 ? (
            <p className="text-xs text-slate-500">No rejected frames or fault events recorded.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs border-collapse">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500">
                    <th className="py-1.5 pr-3">Time (UTC)</th>
                    <th className="py-1.5 pr-3">Category</th>
                    <th className="py-1.5 pr-3">Reason Code</th>
                    <th className="py-1.5">Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {diagnostics.map((ev, idx) => (
                    <tr key={`${ev.timestamp_utc}-${idx}`} className="border-b border-slate-100">
                      <td className="py-1.5 pr-3 font-mono">{ev.timestamp_utc}</td>
                      <td className="py-1.5 pr-3 font-semibold">{ev.category}</td>
                      <td className="py-1.5 pr-3 font-mono">{ev.reason_code}</td>
                      <td className="py-1.5 font-mono">{JSON.stringify(ev.detail)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </main>
  );
}