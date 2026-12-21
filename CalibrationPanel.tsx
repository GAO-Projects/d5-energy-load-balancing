"use client";

import React from "react";

export interface TrendPoint {
  label: string;
  actualW: number;
  forecastW: number;
}

interface CalibrationPanelProps {
  points: TrendPoint[];
  marginW: number;
  sensorAgesSec?: Record<string, number>;
  budgetWatts: number;
}

function buildPolyline(values: number[], width: number, height: number, maxVal: number): string {
  if (values.length === 0) return "";
  const safeMax = Math.max(1, maxVal);
  const stepX = values.length > 1 ? width / (values.length - 1) : width;
  return values
    .map((v, i) => {
      const x = (i * stepX).toFixed(1);
      const y = (height - (Math.max(0, v) / safeMax) * height).toFixed(1);
      return `${x},${y}`;
    })
    .join(" ");
}

export function CalibrationPanel({
  points,
  marginW,
  sensorAgesSec = {},
  budgetWatts,
}: CalibrationPanelProps) {
  const width = 420;
  const height = 110;

  const actuals = points.map((p) => p.actualW);
  const forecasts = points.map((p) => p.forecastW);
  const maxVal = Math.max(budgetWatts, ...actuals, ...forecasts, 10);

  const actualLine = buildPolyline(actuals, width, height, maxVal);
  const forecastLine = buildPolyline(forecasts, width, height, maxVal);
  const budgetY = (height - (Math.max(0, budgetWatts) / maxVal) * height).toFixed(1);

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold">Forecast vs. Actual Load & Sensor Freshness</h2>
        <span className="text-xs text-slate-600">
          Residual Margin: <strong>±{marginW.toFixed(2)} W</strong>
        </span>
      </div>

      <div className="overflow-x-auto">
        <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-28 bg-slate-50 rounded border border-slate-100">
          <line
            x1="0"
            y1={budgetY}
            x2={width}
            y2={budgetY}
            stroke="#dc2626"
            strokeDasharray="4 4"
            strokeWidth="1.5"
          />
          {forecastLine && (
            <polyline fill="none" stroke="#2563eb" strokeWidth="2" points={forecastLine} />
          )}
          {actualLine && (
            <polyline fill="none" stroke="#059669" strokeWidth="2" points={actualLine} />
          )}
        </svg>
        <div className="flex gap-4 text-xs text-slate-600 mt-1">
          <span className="text-emerald-700 font-medium">● Actual Load (W)</span>
          <span className="text-blue-700 font-medium">● 5s Forecast (W)</span>
          <span className="text-red-700 font-medium">--- Budget Cap ({budgetWatts.toFixed(1)} W)</span>
        </div>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1">
        {Object.entries(sensorAgesSec).map(([sensorId, age]) => {
          const isStale = age > 2.0;
          return (
            <div
              key={sensorId}
              className={`rounded border px-3 py-1.5 text-xs flex justify-between ${
                isStale
                  ? "border-amber-300 bg-amber-50 text-amber-900"
                  : "border-slate-200 bg-slate-50 text-slate-700"
              }`}
            >
              <span className="font-mono truncate">{sensorId}</span>
              <span className="font-semibold">{age.toFixed(2)}s</span>
            </div>
          );
        })}
      </div>
    </section>
  );
}