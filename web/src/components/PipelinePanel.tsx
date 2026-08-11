"use client";

import { useState } from "react";
import { Play, Circle, Loader2, CheckCircle2, XCircle, MinusCircle, ChevronDown, Eye } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { Job } from "@/lib/types";

type StepId = "ingest" | "features" | "organize" | "summary";
type StepStatus = "pending" | "running" | "succeeded" | "failed" | "skipped";

interface StepState {
  status: StepStatus;
  detail: string | null;
}

const STEP_META: Record<StepId, { label: string; desc: string }> = {
  ingest: { label: "Ingest", desc: "Read EXIF/GPS → manifest.csv" },
  features: { label: "Extract Features (Gemini)", desc: "resumable" },
  organize: { label: "Organize", desc: "Write segments/ to S3" },
  summary: { label: "Summary", desc: "Segment summary table" },
};

const initialSteps: Record<StepId, StepState> = {
  ingest: { status: "pending", detail: null },
  features: { status: "pending", detail: null },
  organize: { status: "pending", detail: null },
  summary: { status: "pending", detail: null },
};

function errMsg(e: unknown): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e);
}

async function pollJobUntilDone(jobId: string): Promise<Job> {
  while (true) {
    await new Promise((r) => setTimeout(r, 2000));
    const job = await api.job(jobId);
    if (job.status === "succeeded" || job.status === "failed") return job;
  }
}

function StepIcon({ status }: { status: StepStatus }) {
  switch (status) {
    case "pending":
      return <Circle className="h-5 w-5 text-ink-faint" />;
    case "running":
      return <Loader2 className="h-5 w-5 animate-spin text-sun" />;
    case "succeeded":
      return <CheckCircle2 className="h-5 w-5 text-shade" />;
    case "failed":
      return <XCircle className="h-5 w-5 text-danger" />;
    case "skipped":
      return <MinusCircle className="h-5 w-5 text-ink-faint" />;
  }
}

function SummaryTableView({ rows }: { rows: Record<string, unknown>[] }) {
  if (!rows.length) return null;
  const cols = Object.keys(rows[0]);
  return (
    <div className="mt-3 overflow-x-auto rounded-lg">
      <table className="w-full border-collapse font-mono text-xs">
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c} className="border border-line-soft bg-surface-2 p-1.5 text-left text-ink-dim">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {cols.map((c) => (
                <td key={c} className="border border-line-soft p-1.5 whitespace-nowrap">
                  {String(r[c] ?? "")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function PipelinePanel({
  survey,
  useAi,
  onRefreshNeeded,
}: {
  survey: string;
  useAi: boolean;
  onRefreshNeeded: () => void;
}) {
  const [steps, setSteps] = useState<Record<StepId, StepState>>(initialSteps);
  const [running, setRunning] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [syncEvery, setSyncEvery] = useState(5);
  const [concurrency, setConcurrency] = useState<number | "">("");
  const [version, setVersion] = useState("");
  const [summaryRows, setSummaryRows] = useState<Record<string, unknown>[] | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewResult, setPreviewResult] = useState<{ text: string; isError: boolean } | null>(null);

  function setStep(id: StepId, patch: Partial<StepState>) {
    setSteps((prev) => ({ ...prev, [id]: { ...prev[id], ...patch } }));
  }

  async function runPipeline() {
    setRunning(true);
    setSteps(initialSteps);
    setSummaryRows(null);

    setStep("ingest", { status: "running" });
    try {
      const data = await api.ingest(survey);
      setStep("ingest", { status: "succeeded", detail: `${data.n_images} photos · ${data.total_distance_m.toFixed(1)} m` });
      onRefreshNeeded();
    } catch (e) {
      setStep("ingest", { status: "failed", detail: errMsg(e) });
      setRunning(false);
      return;
    }

    if (useAi) {
      setStep("features", { status: "running" });
      try {
        const jobRef = await api.features(survey, syncEvery, concurrency === "" ? undefined : concurrency);
        const job = await pollJobUntilDone(jobRef.job_id);
        if (job.status === "failed") {
          setStep("features", { status: "failed", detail: job.error ?? "Failed" });
          setRunning(false);
          return;
        }
        const result = job.result as
          | { n_features?: number; n_attempted?: number; n_succeeded?: number }
          | undefined;
        const attempted = result?.n_attempted ?? 0;
        const succeeded = result?.n_succeeded ?? 0;
        if (attempted > 0 && succeeded === 0) {
          // every photo attempted this run failed (e.g. Gemini quota/billing) — the job still
          // "succeeds" technically (errors are caught per-photo so one bad photo can't kill the
          // whole run), but 0 real extractions must not read as a green checkmark
          setStep("features", {
            status: "failed",
            detail: `0/${attempted} extracted — check server logs for the Gemini API error`,
          });
          setRunning(false);
          return;
        }
        const detail =
          result?.n_features == null
            ? "Done"
            : attempted > 0 && succeeded < attempted
              ? `${result.n_features} photos total (${succeeded}/${attempted} succeeded this run)`
              : `${result.n_features} photos`;
        setStep("features", { status: "succeeded", detail });
      } catch (e) {
        setStep("features", { status: "failed", detail: errMsg(e) });
        setRunning(false);
        return;
      }
    } else {
      setStep("features", { status: "skipped", detail: "AI is off — skipped" });
    }

    setStep("organize", { status: "running" });
    try {
      const jobRef = await api.organize(survey, useAi, version || undefined);
      const job = await pollJobUntilDone(jobRef.job_id);
      if (job.status === "failed") {
        setStep("organize", { status: "failed", detail: job.error ?? "Failed" });
        setRunning(false);
        return;
      }
      const result = job.result as { n_segments?: number } | undefined;
      setStep("organize", { status: "succeeded", detail: result?.n_segments != null ? `${result.n_segments} segments` : "Done" });
      onRefreshNeeded();
    } catch (e) {
      setStep("organize", { status: "failed", detail: errMsg(e) });
      setRunning(false);
      return;
    }

    setStep("summary", { status: "running" });
    try {
      const data = await api.summary(survey, useAi);
      setSummaryRows(data.rows);
      setStep("summary", { status: "succeeded", detail: `${data.n_segments} segments` });
    } catch (e) {
      setStep("summary", { status: "failed", detail: errMsg(e) });
    }

    setRunning(false);
  }

  async function doPreview() {
    setPreviewBusy(true);
    setPreviewResult(null);
    try {
      const data = await api.preview(survey, useAi);
      setPreviewResult({
        text: `Would create ${data.n_segments} segments (${data.n_cut_events} cut points) — not saved to S3 yet`,
        isError: false,
      });
    } catch (e) {
      setPreviewResult({ text: errMsg(e), isError: true });
    } finally {
      setPreviewBusy(false);
    }
  }

  return (
    <div>
      <button
        onClick={() => setShowAdvanced((v) => !v)}
        className="mb-3 flex items-center gap-1 text-xs font-medium text-ink-faint hover:text-ink"
      >
        <ChevronDown className={"h-3.5 w-3.5 transition-transform " + (showAdvanced ? "rotate-180" : "")} />
        Advanced options
      </button>

      {showAdvanced && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-line-soft bg-surface-2 p-3">
          <label className="flex items-center gap-1.5 text-xs text-ink-faint">
            sync every
            <input
              type="number"
              min={1}
              value={syncEvery}
              onChange={(e) => setSyncEvery(Number(e.target.value))}
              className="input-sm"
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs text-ink-faint">
            concurrency
            <input
              type="number"
              min={1}
              placeholder="default"
              value={concurrency}
              onChange={(e) => setConcurrency(e.target.value === "" ? "" : Number(e.target.value))}
              className="input-sm"
            />
          </label>
          <label className="flex items-center gap-1.5 text-xs text-ink-faint">
            organize version
            <input
              type="text"
              placeholder="blank = default"
              value={version}
              onChange={(e) => setVersion(e.target.value)}
              className="input-sm w-[7.5rem]"
            />
          </label>
        </div>
      )}

      <div className="flex items-center gap-2.5">
        <button
          disabled={running}
          onClick={runPipeline}
          className="flex items-center gap-2 rounded-md bg-sun px-5 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-[#163e6d] disabled:bg-surface-3 disabled:text-ink-faint"
        >
          <Play className="h-4 w-4" fill="currentColor" />
          Run Pipeline
        </button>
        <button
          disabled={previewBusy}
          onClick={doPreview}
          className="flex items-center gap-1.5 rounded-md border border-line px-3 py-2.5 text-sm font-medium text-ink-dim hover:border-ink-faint hover:text-ink disabled:opacity-50"
        >
          <Eye className="h-4 w-4" />
          Preview first
        </button>
      </div>

      {previewResult && (
        <div className={"mt-2 text-xs " + (previewResult.isError ? "text-danger" : "text-ink-faint")}>
          {previewResult.text}
        </div>
      )}

      <div className="mt-5 flex flex-col gap-3.5 border-t border-line-soft pt-4">
        {(Object.keys(STEP_META) as StepId[]).map((id) => (
          <div key={id} className="flex items-start gap-3">
            <StepIcon status={steps[id].status} />
            <div className="min-w-0 flex-1">
              <div className="flex items-baseline gap-2">
                <span className="text-sm font-semibold">{STEP_META[id].label}</span>
                <span className="text-xs text-ink-faint">{STEP_META[id].desc}</span>
              </div>
              {steps[id].detail && (
                <div className={"font-mono text-xs " + (steps[id].status === "failed" ? "text-danger" : "text-ink-faint")}>
                  {steps[id].detail}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>

      {summaryRows && <SummaryTableView rows={summaryRows} />}
    </div>
  );
}
