"use client";

import { useEffect, useCallback } from "react";
import { X, ChevronLeft, ChevronRight } from "lucide-react";

export interface LightboxImage {
  url: string;
  name: string;
}

export interface LightboxState {
  images: LightboxImage[];
  index: number;
}

export function Lightbox({
  state,
  onClose,
  onNavigate,
}: {
  state: LightboxState | null;
  onClose: () => void;
  onNavigate: (index: number) => void;
}) {
  const count = state?.images.length ?? 0;

  const goNext = useCallback(() => {
    if (!state) return;
    onNavigate((state.index + 1) % count);
  }, [state, count, onNavigate]);

  const goPrev = useCallback(() => {
    if (!state) return;
    onNavigate((state.index - 1 + count) % count);
  }, [state, count, onNavigate]);

  useEffect(() => {
    if (!state) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowRight") goNext();
      if (e.key === "ArrowLeft") goPrev();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [state, onClose, goNext, goPrev]);

  if (!state) return null;
  const image = state.images[state.index];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/90 p-10 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <button
        aria-label="Close"
        onClick={onClose}
        className="absolute top-4 right-5 flex h-9 w-9 items-center justify-center rounded-full border border-line bg-surface text-ink hover:border-ink-faint"
      >
        <X className="h-4 w-4" />
      </button>

      {count > 1 && (
        <>
          <button
            aria-label="Previous image"
            onClick={(e) => {
              e.stopPropagation();
              goPrev();
            }}
            className="absolute left-3 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full border border-line bg-surface text-ink hover:border-ink-faint sm:left-5"
          >
            <ChevronLeft className="h-5 w-5" />
          </button>
          <button
            aria-label="Next image"
            onClick={(e) => {
              e.stopPropagation();
              goNext();
            }}
            className="absolute right-3 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded-full border border-line bg-surface text-ink hover:border-ink-faint sm:right-5"
          >
            <ChevronRight className="h-5 w-5" />
          </button>
        </>
      )}

      <figure className="m-0 flex max-h-[88vh] max-w-[min(92vw,900px)] flex-col items-center gap-2.5">
        {/* eslint-disable-next-line @next/next/no-img-element -- presigned S3 URL, does not go through the Next Image loader */}
        <img
          key={image.url}
          src={image.url}
          alt={image.name}
          className="max-h-[78vh] max-w-full rounded-lg shadow-[0_20px_60px_rgba(0,0,0,0.5)]"
        />
        <figcaption className="flex items-center gap-2 font-mono text-sm text-ink-dim">
          {image.name}
          {count > 1 && <span className="text-ink-faint">· {state.index + 1} / {count}</span>}
        </figcaption>
      </figure>
    </div>
  );
}
