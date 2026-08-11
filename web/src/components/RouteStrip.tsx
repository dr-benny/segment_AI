import { Fragment } from "react";
import type { SurveyStatus } from "@/lib/types";

/** Signature element — a strip of every photo in sequence. Gray = not yet segmented, green groups = segmented. */
export function RouteStrip({ survey }: { survey: SurveyStatus }) {
  const n = survey.n_raw_images;
  if (!n) return <div className="flex h-5 gap-0.5 rounded" />;

  if (!survey.segmented) {
    const count = Math.min(n, 80);
    return (
      <div className="flex h-5 gap-0.5 overflow-hidden rounded">
        {Array.from({ length: count }).map((_, i) => (
          <div key={i} className="min-w-[2px] flex-1 bg-neutral" />
        ))}
      </div>
    );
  }

  return (
    <div className="flex h-5 overflow-hidden rounded">
      {survey.segments.map((seg, i) => {
        const nTicks = Math.max(1, Math.round((seg.n_images / n) * 80));
        return (
          <Fragment key={seg.name}>
            {i > 0 && <div className="w-1 flex-none bg-bg" />}
            <div
              className={i % 2 === 0 ? "bg-shade" : "bg-shade-2"}
              style={{ flexGrow: nTicks }}
              title={`${seg.name}: ${seg.n_images} photos`}
            />
          </Fragment>
        );
      })}
    </div>
  );
}
