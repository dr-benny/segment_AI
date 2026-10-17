"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Route, RefreshCw, Plus, Search, X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { SurveyStatus } from "@/lib/types";
import { SurveyCard } from "@/components/SurveyCard";
import { UploadPanel } from "@/components/UploadPanel";
import { Lightbox, type LightboxState } from "@/components/Lightbox";

type TabName = "photos" | "pipeline";
type FilterKey = "ingested" | "features" | "segmented";
type SortKey = "name-asc" | "name-desc" | "images-desc" | "images-asc";

const FILTER_META: Record<FilterKey, string> = {
  ingested: "Ingested",
  features: "Features",
  segmented: "Segmented",
};

const SORT_LABELS: Record<SortKey, string> = {
  "name-asc": "Name (A–Z)",
  "name-desc": "Name (Z–A)",
  "images-desc": "Most photos",
  "images-asc": "Fewest photos",
};

export default function Home() {
  const [health, setHealth] = useState<{ ok: boolean; text: string }>({ ok: false, text: "Connecting..." });
  const [useAi, setUseAi] = useState(true);
  const [surveys, setSurveys] = useState<SurveyStatus[] | null>(null);
  const [surveysError, setSurveysError] = useState<string | null>(null);
  const [expandedSurvey, setExpandedSurvey] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<TabName>("photos");
  const [uploadOpen, setUploadOpen] = useState(false);
  const [lightbox, setLightbox] = useState<LightboxState | null>(null);

  const [searchQuery, setSearchQuery] = useState("");
  const [activeFilters, setActiveFilters] = useState<Set<FilterKey>>(new Set());
  const [sortBy, setSortBy] = useState<SortKey>("name-asc");

  const loadSurveys = useCallback(async () => {
    try {
      const list = await api.listSurveys();
      setSurveys(list);
      setSurveysError(null);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : (e as Error).message;
      setSurveysError(msg);
    }
  }, []);

  useEffect(() => {
    const stored = localStorage.getItem("heat_use_ai");
    // localStorage isn't available during SSR — hydrate the real value only after mount
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (stored !== null) setUseAi(stored === "true");

    api
      .health()
      .then((h) => setHealth({ ok: true, text: `${h.bucket || "(bucket not set)"} · ${h.vision_model}` }))
      .catch(() => setHealth({ ok: false, text: "Could not connect to API" }));

    const hashSurvey = decodeURIComponent(location.hash.replace(/^#/, ""));
    if (hashSurvey) {
      setExpandedSurvey(hashSurvey);
      setActiveTab("pipeline");
    }

    loadSurveys();
  }, [loadSurveys]);

  useEffect(() => {
    if (!expandedSurvey || surveys === null) return;
    const el = document.querySelector(`[data-survey-card="${CSS.escape(expandedSurvey)}"]`);
    el?.scrollIntoView({ behavior: "smooth", block: "start" });
    // only run once when surveys finish loading (deep-link), not on every expandedSurvey change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [surveys !== null]);

  function toggleUseAi() {
    setUseAi((prev) => {
      localStorage.setItem("heat_use_ai", String(!prev));
      return !prev;
    });
  }

  function toggleCard(survey: string) {
    const willExpand = expandedSurvey !== survey;
    setExpandedSurvey(willExpand ? survey : null);
    if (willExpand) {
      history.replaceState(null, "", `#${encodeURIComponent(survey)}`);
      setActiveTab("photos");
    }
  }

  function toggleFilter(key: FilterKey) {
    setActiveFilters((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  const visibleSurveys = useMemo(() => {
    if (!surveys) return null;
    let list = surveys;
    if (searchQuery.trim()) {
      const q = searchQuery.trim().toLowerCase();
      list = list.filter((s) => s.survey.toLowerCase().includes(q));
    }
    if (activeFilters.size) {
      list = list.filter((s) => {
        if (activeFilters.has("ingested") && !s.ingested) return false;
        if (activeFilters.has("features") && !s.features_extracted) return false;
        if (activeFilters.has("segmented") && !s.segmented) return false;
        return true;
      });
    }
    const sorted = [...list];
    sorted.sort((a, b) => {
      switch (sortBy) {
        case "name-asc":
          return a.survey.localeCompare(b.survey);
        case "name-desc":
          return b.survey.localeCompare(a.survey);
        case "images-desc":
          return b.n_raw_images - a.n_raw_images;
        case "images-asc":
          return a.n_raw_images - b.n_raw_images;
      }
    });
    return sorted;
  }, [surveys, searchQuery, activeFilters, sortBy]);

  const hasActiveQuery = searchQuery.trim().length > 0 || activeFilters.size > 0;

  return (
    <div className="mx-auto max-w-[880px] px-5 pb-16">
      <header className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-2.5 border-b border-line-soft bg-bg py-4">
        <div className="flex items-center gap-2.5">
          <Route className="h-5 w-5 text-sun" aria-hidden="true" />
          <h1 className="font-display text-[1.1rem] font-semibold tracking-wide">Heat Survey Segmentation</h1>
        </div>
        <div className="flex items-center gap-4">
          <label className="flex cursor-pointer items-center gap-1.5 text-[0.78rem] font-medium text-ink-dim">
            <input type="checkbox" checked={useAi} onChange={toggleUseAi} className="accent-shade" />
            Use AI (Gemini)
          </label>
          <span className="flex items-center gap-1.5 font-mono text-xs whitespace-nowrap text-ink-dim">
            <span className={"h-1.5 w-1.5 rounded-full " + (health.ok ? "bg-shade" : "bg-danger")} />
            {health.text}
          </span>
        </div>
      </header>

      <div className="mb-3.5 flex flex-wrap items-center justify-between gap-3 pt-7">
        <div>
          <span className="mb-0.5 block font-mono text-[0.68rem] tracking-[0.12em] text-ink-faint uppercase">
            Bucket
          </span>
          <h2 className="font-display text-[0.95rem] font-semibold">Survey Routes</h2>
        </div>
        <div className="flex gap-2">
          <button
            onClick={loadSurveys}
            className="flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-xs text-ink-dim hover:border-ink-faint hover:text-ink"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Refresh
          </button>
          <button
            onClick={() => setUploadOpen((o) => !o)}
            className="flex items-center gap-1.5 rounded-md bg-sun px-4 py-2 text-sm font-semibold text-white hover:bg-[#163e6d]"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            New Survey
          </button>
        </div>
      </div>

      <UploadPanel
        open={uploadOpen}
        onClose={() => setUploadOpen(false)}
        onUploaded={async (survey) => {
          setUploadOpen(false);
          await loadSurveys();
          setExpandedSurvey(survey);
          setActiveTab("photos");
        }}
      />

      {surveys && surveys.length > 0 && (
        <div className="mb-4 flex flex-col gap-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[180px] flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-4 w-4 -translate-y-1/2 text-ink-faint" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search surveys..."
                className="w-full rounded-md border border-line bg-surface-2 py-1.5 pr-8 pl-8 text-sm text-ink placeholder:text-ink-faint"
              />
              {searchQuery && (
                <button
                  onClick={() => setSearchQuery("")}
                  aria-label="Clear search"
                  className="absolute top-1/2 right-2 -translate-y-1/2 text-ink-faint hover:text-ink"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortKey)}
              className="rounded-md border border-line bg-surface-2 px-2.5 py-1.5 text-xs text-ink-dim"
            >
              {(Object.keys(SORT_LABELS) as SortKey[]).map((key) => (
                <option key={key} value={key}>
                  Sort: {SORT_LABELS[key]}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {(Object.keys(FILTER_META) as FilterKey[]).map((key) => {
              const active = activeFilters.has(key);
              return (
                <button
                  key={key}
                  onClick={() => toggleFilter(key)}
                  className={
                    "rounded-md border px-2.5 py-1 font-mono text-[11px] font-semibold tracking-wide uppercase " +
                    (active
                      ? "border-transparent bg-sun-wash text-sun"
                      : "border-line bg-surface-2 text-ink-faint hover:text-ink-dim")
                  }
                >
                  {FILTER_META[key]}
                </button>
              );
            })}
            {hasActiveQuery && (
              <span className="ml-1 font-mono text-xs text-ink-faint">
                Showing {visibleSurveys?.length ?? 0} of {surveys.length}
              </span>
            )}
          </div>
        </div>
      )}

      <div className="mb-8 flex flex-col gap-2.5">
        {surveysError && (
          <div className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-ink-faint">
            Could not load surveys: {surveysError}
          </div>
        )}
        {!surveysError && surveys === null && (
          <div className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-ink-faint">
            Loading...
          </div>
        )}
        {!surveysError && surveys?.length === 0 && (
          <div className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-ink-faint">
            No surveys in this bucket yet — click &quot;+ New Survey&quot; to upload your first batch of photos.
          </div>
        )}
        {!surveysError && surveys && surveys.length > 0 && visibleSurveys?.length === 0 && (
          <div className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-ink-faint">
            No surveys match your search/filter.
          </div>
        )}
        {visibleSurveys?.map((s) => (
          <div key={s.survey} data-survey-card={s.survey}>
            <SurveyCard
              survey={s}
              expanded={expandedSurvey === s.survey}
              activeTab={activeTab}
              useAi={useAi}
              onToggle={() => toggleCard(s.survey)}
              onSwitchTab={setActiveTab}
              onOpenImage={(images, index) => setLightbox({ images, index })}
              onRefreshNeeded={loadSurveys}
            />
          </div>
        ))}
      </div>

      <Lightbox
        state={lightbox}
        onClose={() => setLightbox(null)}
        onNavigate={(index) => setLightbox((prev) => (prev ? { ...prev, index } : prev))}
      />
    </div>
  );
}
