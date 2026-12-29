"use client";

import React, { useEffect, useState } from "react";

export interface PreflightCheck {
  name: string;
  ok: boolean;
  detail: string;
}

export interface PreflightReport {
  ready_for_hardware: boolean;
  recommended_mode: "HARDWARE" | "SYNTHETIC";
  checks: PreflightCheck[];
}

interface PreflightStatusCardProps {
  apiBaseUrl?: string;
}

export function PreflightStatusCard({
  apiBaseUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000",
}: PreflightStatusCardProps) {
  const [report, setReport] = useState<PreflightReport | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const fetchPreflight = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/api/system/preflight`);
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data: PreflightReport = await res.json();
      setReport(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load pre-flight status");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void fetchPreflight();
  }, [apiBaseUrl]);

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">HIL Pre-Flight Readiness</h2>
          {report && (
            <p className="text-xs text-slate-600">
              Recommended Mode:{" "}
              <strong className={report.ready_for_hardware ? "text-emerald-700" : "text-amber-700"}>
                {report.recommended_mode}
              </strong>
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={() => void fetchPreflight()}
          disabled={loading}
          className="rounded border border-slate-300 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
        >
          {loading ? "Checking..." : "Re-run Checks"}
        </button>
      </div>

      {error && (
        <div className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
          Unable to fetch pre-flight checks: {error}
        </div>
      )}

      {report && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
          {report.checks.map((chk) => (
            <div
              key={chk.name}
              className={`rounded border px-3 py-2 text-xs space-y-0.5 ${
                chk.ok
                  ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                  : "border-amber-200 bg-amber-50 text-amber-900"
              }`}
            >
              <div className="flex items-center justify-between font-semibold">
                <span className="font-mono">{chk.name}</span>
                <span>{chk.ok ? "PASS" : "WAIT"}</span>
              </div>
              <p className="text-[11px] opacity-90 truncate" title={chk.detail}>
                {chk.detail}
              </p>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}