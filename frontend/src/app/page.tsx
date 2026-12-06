"use client";

import React, { useEffect, useState } from "react";
import {
  ResponsiveContainer,
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  ReferenceLine,
  Legend,
} from "recharts";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const WS_URL = process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:8000/ws/telemetry";

interface TrendPoint {
  time: string;
  measured_w: number;
  forecast_5s_w: number;
  budget_w: number;
}

export default function D5Dashboard() {
  const [data, setData] = useState<any>(null);
  const [budget, setBudget] = useState<number>(8.0);
  const [trend, setTrend] = useState<TrendPoint[]>([]);
  const [testLog, setTestLog] = useState<string>("Ready for acceptance verification.");

  useEffect(() => {
    const ws = new WebSocket(WS_URL);
    ws.onmessage = (event) => {
      const parsed = JSON.parse(event.data);
      setData(parsed);

      const nowLabel = new Date().toLocaleTimeString([], {
        hour12: false,
        minute: "2-digit",
        second: "2-digit",
      });
      const measured = Number(parsed?.total_watts ?? 0);
      const forecast5s = Number(parsed?.event_chain?.inference?.forecast?.pred_5s_w ?? measured);
      const cap = Number(parsed?.budget_watts ?? 8.0);

      setTrend((prev) => [
        ...prev.slice(-39),
        {
          time: nowLabel,
          measured_w: measured,
          forecast_5s_w: forecast5s,
          budget_w: cap,
        },
      ]);
    };
    return () => ws.close();
  }, []);

  const ages = data?.sensor_ages_sec ? Object.values(data.sensor_ages_sec as Record<string, number>) : [];
  const maxAge = ages.length > 0 ? Math.max(...ages) : 0;
  const isStale = Boolean(data?.current_state === "STALE_SAFE_SHED" || maxAge > 2.0);
  const isLatched = Boolean(data?.latched_fault);

  const updateBudget = async (val: number) => {
    setBudget(val);
    await fetch(`${API_URL}/api/control/budget`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ budget_watts: val }),
    });
  };

  const runAction = async (endpoint: string, label: string) => {
    const res = await fetch(`${API_URL}${endpoint}`, { method: "POST" });
    const json = await res.json();
    setTestLog(`${label}: ${JSON.stringify(json)}`);
  };

  const chain = data?.event_chain || {};

  return (
    <main className="min-h-screen bg-slate-950 text-slate-100 p-6 space-y-6">
      {/* Top-Level Stale / Fault Banner */}
      {(isStale || isLatched) && (
        <div className="rounded-xl border border-red-500/60 bg-red-950/70 px-4 py-3 text-sm font-semibold text-red-200 flex items-center justify-between">
          <span>
            DATA NOT READY —{" "}
            {isLatched
              ? `LATCHED FAULT ACTIVE (${data?.current_state}). Manual operator reset required.`
              : `Stale telemetry detected (max sensor age ${maxAge.toFixed(2)}s > 2.0s). Station in STALE_SAFE_SHED.`}
          </span>
          <button
            onClick={() => runAction("/api/control/reset", "Manual Station Reset")}
            className="ml-4 px-3 py-1 rounded bg-red-600 hover:bg-red-500 text-white text-xs font-semibold shrink-0"
          >
            Reset Station
          </button>
        </div>
      )}

      {/* Header & Visibly Labeled Mode Badge */}
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">
            D5: AI Decision for Energy Load Balancing
          </h1>
          <p className="text-sm text-slate-400">
            Asset: <span className="font-mono text-slate-200">{data?.asset_id || "station_5_microgrid"}</span> | Session:{" "}
            <span className="font-mono text-slate-200">{data?.session_id || "connecting..."}</span>
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <a
            href={`${API_URL}/api/export/csv`}
            className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-cyan-300 border border-slate-700"
          >
            Export Audit CSV
          </a>
          <span className="px-3 py-1 rounded-full text-xs font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/40">
            INPUT MODE: {data?.mode || "SYNTHETIC"}
          </span>
          <span
            className={`px-3 py-1 rounded-full text-xs font-semibold border ${
              isLatched || isStale
                ? "bg-red-500/20 text-red-300 border-red-500/40"
                : "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
            }`}
          >
            STATE: {data?.current_state || "LOADING"}
          </span>
        </div>
      </header>

      {/* Top KPI Cards */}
      <section className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <p className="text-xs text-slate-400 uppercase">Measured Total Load</p>
          <p className="text-3xl font-bold mt-1">{data?.total_watts?.toFixed(2) ?? "--"} W</p>
          <p className="text-xs text-slate-400 mt-1">Budget Cap: {data?.budget_watts?.toFixed(1) ?? budget} W</p>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <p className="text-xs text-slate-400 uppercase">5s / 10s Forecast + Margin</p>
          <p className="text-xl font-bold mt-1">
            {chain.inference?.forecast?.pred_5s_w ?? "--"}W / {chain.inference?.forecast?.pred_10s_w ?? "--"}W
          </p>
          <p className="text-xs text-slate-400 mt-1">
            Margin: +{chain.inference?.error_margin ?? "--"} W ({chain.inference?.validity ?? "--"})
          </p>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <p className="text-xs text-slate-400 uppercase">Versions Loaded</p>
          <p className="text-xs font-mono mt-2 text-cyan-300">{chain.inference?.model_version || "d5_ridge_v1.2.0"}</p>
          <p className="text-xs font-mono mt-1 text-indigo-300">{chain.decision?.policy_version || "d5_policy_v1.1.0"}</p>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <p className="text-xs text-slate-400 uppercase">Sensor Freshness (&le; 2.0s)</p>
          <div className="mt-1 space-y-1 text-xs font-mono">
            {data?.sensor_ages_sec ? (
              Object.entries(data.sensor_ages_sec).map(([k, v]: [string, any]) => (
                <div key={k} className="flex justify-between">
                  <span className="truncate max-w-[150px]">{k.replace("node_5_", "")}</span>
                  <span className={v > 2.0 ? "text-red-400 font-bold" : "text-emerald-400"}>{v}s</span>
                </div>
              ))
            ) : (
              <span>Waiting for telemetry...</span>
            )}
          </div>
        </div>
      </section>

      {/* Live Measured vs. Forecasted Demand Trend Chart */}
      <section className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold uppercase text-slate-300">
            Demand Trend (Rolling ~40s Window)
          </h2>
          <span className="text-xs text-slate-400 font-mono">
            Red dashed line = Active Power Budget ({data?.budget_watts?.toFixed(1) ?? budget} W)
          </span>
        </div>
        <div className="h-64 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={trend}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis dataKey="time" stroke="#94a3b8" tick={{ fontSize: 11 }} />
              <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} domain={[0, "auto"]} unit="W" />
              <Tooltip
                contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155", fontSize: "12px" }}
              />
              <Legend wrapperStyle={{ fontSize: "12px" }} />
              <ReferenceLine
                y={Number(data?.budget_watts ?? budget)}
                stroke="#f87171"
                strokeDasharray="4 4"
                label={{ value: "Budget", fill: "#f87171", fontSize: 11 }}
              />
              <Line
                type="monotone"
                dataKey="measured_w"
                name="Measured Load (W)"
                stroke="#38bdf8"
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
              />
              <Line
                type="monotone"
                dataKey="forecast_5s_w"
                name="5s Ridge Forecast (W)"
                stroke="#34d399"
                strokeWidth={2}
                strokeDasharray="5 5"
                dot={false}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      </section>

      {/* Operator Policy Controls & Acceptance Test Suite */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
          <h2 className="text-sm font-semibold uppercase text-slate-300">Approved Policy Envelope Control</h2>
          <label className="block text-xs text-slate-400">
            Station Power Budget: <span className="text-slate-100 font-bold">{budget.toFixed(1)} W</span> (2.0 W – 15.0 W)
          </label>
          <input
            type="range"
            min={2.0}
            max={15.0}
            step={0.5}
            value={budget}
            onChange={(e) => updateBudget(parseFloat(e.target.value))}
            className="w-full accent-cyan-400"
          />
          <div className="pt-2">
            <button
              onClick={() => runAction("/api/control/reset", "Manual Operator Reset")}
              className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold"
            >
              Manual Station Reset (Clear Latch)
            </button>
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
          <h2 className="text-sm font-semibold uppercase text-slate-300">Required Acceptance & Fault Injection Tests</h2>
          <div className="flex flex-wrap gap-2">
            <button
              onClick={() => runAction("/api/test/toggle-sensor-disconnect", "Toggle Sensor Disconnect")}
              className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-xs font-semibold"
            >
              1. Toggle Sensor Disconnect (&gt;2s Stale)
            </button>
            <button
              onClick={() => runAction("/api/test/replay-duplicate-command", "Replay Duplicate Command ID")}
              className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold"
            >
              2. Replay Duplicate Command ID
            </button>
            <button
              onClick={() => runAction("/api/test/send-expired-command", "Send Expired Command")}
              className="px-3 py-1.5 rounded-lg bg-purple-600 hover:bg-purple-500 text-xs font-semibold"
            >
              3. Send Expired Command
            </button>
            <button
              onClick={() => runAction("/api/test/inject-actuator-fault", "Inject Actuator Feedback Fault")}
              className="px-3 py-1.5 rounded-lg bg-rose-600 hover:bg-rose-500 text-xs font-semibold"
            >
              4. Inject Actuator Fault (Latch)
            </button>
          </div>
          <pre className="text-xs font-mono bg-slate-950 p-2.5 rounded border border-slate-800 overflow-x-auto text-slate-300">
            {testLog}
          </pre>
        </div>
      </section>

      {/* Live 5-Link Minimum Data Contract Chain */}
      <section className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
        <h2 className="text-sm font-semibold uppercase text-slate-300">
          Live Traceable Event Chain (Sensor &rarr; Inference &rarr; Decision &rarr; Command &rarr; Feedback)
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-5 gap-3 text-xs font-mono">
          <div className="bg-slate-950 p-3 rounded border border-slate-800">
            <p className="text-cyan-400 font-bold mb-1">1. SENSOR EVENT</p>
            <pre className="whitespace-pre-wrap break-all text-slate-300">
              {JSON.stringify(chain.sensor, null, 2)}
            </pre>
          </div>
          <div className="bg-slate-950 p-3 rounded border border-slate-800">
            <p className="text-indigo-400 font-bold mb-1">2. MODEL INFERENCE</p>
            <pre className="whitespace-pre-wrap break-all text-slate-300">
              {JSON.stringify(chain.inference, null, 2)}
            </pre>
          </div>
          <div className="bg-slate-950 p-3 rounded border border-slate-800">
            <p className="text-amber-400 font-bold mb-1">3. POLICY DECISION</p>
            <pre className="whitespace-pre-wrap break-all text-slate-300">
              {JSON.stringify(chain.decision, null, 2)}
            </pre>
          </div>
          <div className="bg-slate-950 p-3 rounded border border-slate-800">
            <p className="text-purple-400 font-bold mb-1">4. EXPLICIT COMMAND</p>
            <pre className="whitespace-pre-wrap break-all text-slate-300">
              {JSON.stringify(chain.command, null, 2)}
            </pre>
          </div>
          <div className="bg-slate-950 p-3 rounded border border-slate-800">
            <p className="text-emerald-400 font-bold mb-1">5. CONTROLLER FEEDBACK</p>
            <pre className="whitespace-pre-wrap break-all text-slate-300">
              {JSON.stringify(chain.feedback, null, 2)}
            </pre>
          </div>
        </div>
      </section>
    </main>
  );
}
