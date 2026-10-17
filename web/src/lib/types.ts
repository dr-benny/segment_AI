export interface SegmentInfo {
  name: string;
  n_images: number;
}

export interface SurveyStatus {
  survey: string;
  n_raw_images: number;
  ingested: boolean;
  features_extracted: boolean;
  segmented: boolean;
  segments: SegmentInfo[];
}

export interface ImageRef {
  filename: string;
  key: string;
  url: string;
}

export interface SegmentReason {
  survey: string;
  segment: string;
  text: string | null;
}

export interface Job {
  job_id: string;
  kind: string;
  survey: string;
  status: "queued" | "running" | "succeeded" | "failed";
  created_at: string;
  finished_at: string | null;
  result: unknown;
  error: string | null;
}

export interface JobRef {
  job_id: string;
  status: string;
  poll: string;
}

export interface IngestResult {
  survey: string;
  n_images: number;
  total_distance_m: number;
  warnings: string[];
  manifest_key: string;
}

export interface SegmentsPreview {
  survey: string;
  n_segments: number;
  n_cut_events: number;
  segments: Record<string, unknown>[];
  log: string[];
}

export interface SummaryTable {
  survey: string;
  n_segments: number;
  rows: Record<string, unknown>[];
}

export interface UploadResult {
  survey: string;
  n_uploaded: number;
  uploaded: string[];
  skipped: string[];
}

export interface Health {
  status: string;
  bucket: string;
  vision_model: string;
}
