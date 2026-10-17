import type {
  Health,
  ImageRef,
  Job,
  JobRef,
  IngestResult,
  SegmentReason,
  SegmentsPreview,
  SummaryTable,
  SurveyStatus,
  UploadResult,
} from "./types";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {}

async function request<T>(method: string, path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { method });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(data.detail ?? `HTTP ${res.status}`);
  return data as T;
}

export const api = {
  health: () => request<Health>("GET", "/health"),

  listSurveys: () => request<SurveyStatus[]>("GET", "/surveys"),

  ingest: (survey: string) =>
    request<IngestResult>("POST", `/surveys/${encodeURIComponent(survey)}/ingest`),

  features: (survey: string, syncEvery?: number, concurrency?: number) => {
    const q = new URLSearchParams();
    if (syncEvery != null) q.set("sync_every", String(syncEvery));
    if (concurrency != null) q.set("concurrency", String(concurrency));
    return request<JobRef>("POST", `/surveys/${encodeURIComponent(survey)}/features?${q}`);
  },

  preview: (survey: string, useAi: boolean) =>
    request<SegmentsPreview>(
      "GET",
      `/surveys/${encodeURIComponent(survey)}/segments/preview?use_ai=${useAi}`
    ),

  organize: (survey: string, useAi: boolean, version?: string) => {
    const q = new URLSearchParams({ use_ai: String(useAi) });
    if (version) q.set("version", version);
    return request<JobRef>("POST", `/surveys/${encodeURIComponent(survey)}/organize?${q}`);
  },

  summary: (survey: string, useAi: boolean) =>
    request<SummaryTable>("GET", `/surveys/${encodeURIComponent(survey)}/summary?use_ai=${useAi}`),

  runAll: (survey: string, useAi: boolean) =>
    request<JobRef>("POST", `/surveys/${encodeURIComponent(survey)}/run?use_ai=${useAi}`),

  job: (jobId: string) => request<Job>("GET", `/jobs/${encodeURIComponent(jobId)}`),

  browse: (survey: string, folder: string) =>
    request<ImageRef[]>(
      "GET",
      `/surveys/${encodeURIComponent(survey)}/browse?folder=${encodeURIComponent(folder)}`
    ),

  segmentReason: (survey: string, segment: string) =>
    request<SegmentReason>(
      "GET",
      `/surveys/${encodeURIComponent(survey)}/segments/${encodeURIComponent(segment)}/reason`
    ),

  async upload(survey: string, files: File[]): Promise<UploadResult> {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    const res = await fetch(`${API_BASE}/surveys/${encodeURIComponent(survey)}/upload`, {
      method: "POST",
      body: form,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiError(data.detail ?? `HTTP ${res.status}`);
    return data as UploadResult;
  },
};
