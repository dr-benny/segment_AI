"use client";

import { ChevronRight, Check, Minus, Images, Settings } from "lucide-react";
import type { SurveyStatus } from "@/lib/types";
import { RouteStrip } from "./RouteStrip";
import { Gallery } from "./Gallery";
import { PipelinePanel } from "./PipelinePanel";
import type { LightboxImage } from "./Lightbox";

type TabName = "photos" | "pipeline";

function Badge({ on, children }: { on: boolean; children: React.ReactNode }) {
  return (
    <span
      className={
        "flex items-center gap-1 rounded-md border px-2 py-1 font-mono text-[11px] font-semibold tracking-wide uppercase " +
        (on ? "border-transparent bg-sun-wash text-sun" : "border-line bg-surface-3 text-ink-faint")
      }
    >
      {on ? <Check className="h-3 w-3" strokeWidth={3} /> : <Minus className="h-3 w-3" strokeWidth={3} />}
      {children}
    </span>
  );
}

export function SurveyCard({
  survey,
  expanded,
  activeTab,
  useAi,
  onToggle,
  onSwitchTab,
  onOpenImage,
  onRefreshNeeded,
}: {
  survey: SurveyStatus;
  expanded: boolean;
  activeTab: TabName;
  useAi: boolean;
  onToggle: () => void;
  onSwitchTab: (tab: TabName) => void;
  onOpenImage: (images: LightboxImage[], index: number) => void;
  onRefreshNeeded: () => void;
}) {
  return (
    <div
      className={
        "rounded-xl border transition-colors " + (expanded ? "border-shade" : "border-line-soft hover:border-ink-faint")
      }
    >
      <div className="cursor-pointer p-4" onClick={onToggle}>
        <div className="mb-2.5 flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            <ChevronRight
              className={"h-3.5 w-3.5 flex-shrink-0 text-ink-faint transition-transform " + (expanded ? "rotate-90 text-shade" : "")}
            />
            <span className="truncate font-mono text-[0.92rem] font-semibold tracking-tight">{survey.survey}</span>
          </div>
          <div className="flex flex-shrink-0 gap-1.5">
            <Badge on={survey.ingested}>ingest</Badge>
            <Badge on={survey.features_extracted}>features</Badge>
            <span
              className={
                "flex items-center gap-1 rounded-md border px-2 py-1 font-mono text-[11px] font-semibold tracking-wide uppercase " +
                (survey.segmented
                  ? "border-transparent bg-shade-wash text-shade"
                  : "border-line bg-surface-3 text-ink-faint")
              }
            >
              {survey.segmented ? (
                <>
                  <Check className="h-3 w-3" strokeWidth={3} />
                  segment ×{survey.segments.length}
                </>
              ) : (
                <>
                  <Minus className="h-3 w-3" strokeWidth={3} />
                  segment
                </>
              )}
            </span>
          </div>
        </div>
        <RouteStrip survey={survey} />
        <div className="mt-2 font-mono text-xs text-ink-faint">{survey.n_raw_images} photos</div>
      </div>

      {expanded && (
        <div className="border-t border-line-soft">
          <div className="flex gap-0 border-b border-line-soft px-4">
            <button
              onClick={(e) => {
                e.stopPropagation();
                onSwitchTab("photos");
              }}
              className={
                "mr-5 flex items-center gap-1.5 border-b-2 py-3 text-[0.78rem] font-semibold " +
                (activeTab === "photos" ? "border-shade text-shade" : "border-transparent text-ink-faint hover:text-ink")
              }
            >
              <Images className="h-4 w-4" />
              Photos
            </button>
            <button
              onClick={(e) => {
                e.stopPropagation();
                onSwitchTab("pipeline");
              }}
              className={
                "mr-5 flex items-center gap-1.5 border-b-2 py-3 text-[0.78rem] font-semibold " +
                (activeTab === "pipeline" ? "border-shade text-shade" : "border-transparent text-ink-faint hover:text-ink")
              }
            >
              <Settings className="h-4 w-4" />
              Pipeline
            </button>
          </div>

          <div className="p-4" onClick={(e) => e.stopPropagation()}>
            {activeTab === "photos" ? (
              <Gallery survey={survey} onOpenImage={onOpenImage} />
            ) : (
              <PipelinePanel survey={survey.survey} useAi={useAi} onRefreshNeeded={onRefreshNeeded} />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
