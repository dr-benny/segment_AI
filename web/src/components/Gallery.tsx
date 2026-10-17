"use client";

import { useEffect, useState } from "react";
import { ChevronDown, Info } from "lucide-react";
import { api } from "@/lib/api";
import type { ImageRef, SurveyStatus } from "@/lib/types";
import type { LightboxImage } from "./Lightbox";

const galleryCache = new Map<string, ImageRef[]>();
const reasonCache = new Map<string, string | null>();

export function Gallery({
  survey,
  onOpenImage,
}: {
  survey: SurveyStatus;
  onOpenImage: (images: LightboxImage[], index: number) => void;
}) {
  const folders = [
    { label: `Raw images (${survey.n_raw_images})`, folder: "raw_images" },
    ...survey.segments.map((seg) => ({
      label: `${seg.name} (${seg.n_images})`,
      folder: `segments/${seg.name}`,
    })),
  ];

  const [activeFolder, setActiveFolder] = useState(folders[0].folder);
  const [images, setImages] = useState<ImageRef[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reason, setReason] = useState<string | null>(null);
  const [reasonOpen, setReasonOpen] = useState(false);

  const segmentName = activeFolder.startsWith("segments/") ? activeFolder.slice("segments/".length) : null;

  useEffect(() => {
    if (!segmentName) {
      // raw_images has no reason.txt — clear synchronously, same as the cache-hit
      // branch below (external Map lookup, not a subscribable store)
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setReason(null);
      return;
    }
    const cacheKey = `${survey.survey}::${segmentName}`;
    const cached = reasonCache.get(cacheKey);
    if (cached !== undefined) {
      setReason(cached);
      return;
    }
    setReason(null);
    let cancelled = false;
    api
      .segmentReason(survey.survey, segmentName)
      .then((data) => {
        if (cancelled) return;
        reasonCache.set(cacheKey, data.text);
        setReason(data.text);
      })
      .catch(() => {
        if (cancelled) return;
        reasonCache.set(cacheKey, null);
        setReason(null);
      });
    return () => {
      cancelled = true;
    };
  }, [survey.survey, segmentName]);

  useEffect(() => {
    const cacheKey = `${survey.survey}::${activeFolder}`;
    const cached = galleryCache.get(cacheKey);
    if (cached) {
      // cache is a plain external Map, not a subscribable external store —
      // checking cache then setState immediately is the correct flow for a cache hit
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setImages(cached);
      setError(null);
      return;
    }
    setImages(null);
    setError(null);
    let cancelled = false;
    api
      .browse(survey.survey, activeFolder)
      .then((data) => {
        if (cancelled) return;
        galleryCache.set(cacheKey, data);
        setImages(data);
      })
      .catch((e) => {
        if (cancelled) return;
        setError(e.message ?? "Could not load images");
      });
    return () => {
      cancelled = true;
    };
  }, [survey.survey, activeFolder]);

  return (
    <div>
      <div className="mb-3 flex flex-wrap gap-1.5">
        {folders.map((t) => (
          <button
            key={t.folder}
            onClick={() => {
              setActiveFolder(t.folder);
              setReasonOpen(false);
            }}
            className={
              "rounded-md border px-2.5 py-1.5 font-mono text-xs " +
              (t.folder === activeFolder
                ? "border-transparent bg-shade font-bold text-white"
                : "border-line bg-surface-2 text-ink-dim hover:text-ink")
            }
          >
            {t.label}
          </button>
        ))}
      </div>

      {segmentName && reason && (
        <div className="mb-3 rounded-md border border-line-soft bg-surface-2">
          <button
            onClick={() => setReasonOpen((v) => !v)}
            className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-xs font-semibold text-ink-dim hover:text-ink"
          >
            <Info className="h-3.5 w-3.5 flex-shrink-0 text-sun" />
            Why this segment?
            <ChevronDown
              className={"ml-auto h-3.5 w-3.5 transition-transform " + (reasonOpen ? "rotate-180" : "")}
            />
          </button>
          {reasonOpen && (
            <pre className="max-h-[200px] overflow-y-auto border-t border-line-soft px-3 py-2 font-mono text-[0.72rem] leading-relaxed whitespace-pre-wrap text-ink-dim">
              {reason}
            </pre>
          )}
        </div>
      )}

      <div className="grid max-h-[360px] grid-cols-[repeat(auto-fill,minmax(84px,1fr))] gap-1.5 overflow-y-auto pr-1">
        {error && (
          <div className="col-span-full py-4 text-center text-sm text-ink-faint">
            Could not load images: {error}
          </div>
        )}
        {!error && images === null && (
          <div className="col-span-full py-4 text-center text-sm text-ink-faint">Loading images...</div>
        )}
        {!error && images !== null && images.length === 0 && (
          <div className="col-span-full py-4 text-center text-sm text-ink-faint">No images in this folder</div>
        )}
        {!error &&
          images?.map((img, i) => (
            <button
              key={img.key}
              title={img.filename}
              onClick={() => onOpenImage(images.map((im) => ({ url: im.url, name: im.filename })), i)}
              className="group relative aspect-square cursor-zoom-in overflow-hidden rounded-md border border-line-soft bg-surface-2 p-0"
            >
              {/* eslint-disable-next-line @next/next/no-img-element -- presigned S3 URL, does not go through the Next Image loader */}
              <img
                src={img.url}
                alt={img.filename}
                loading="lazy"
                className="h-full w-full object-cover transition-transform duration-150 group-hover:scale-110"
              />
            </button>
          ))}
      </div>
    </div>
  );
}
