"use client";

import { useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";

export function UploadPanel({
  open,
  onClose,
  onUploaded,
}: {
  open: boolean;
  onClose: () => void;
  onUploaded: (survey: string) => void;
}) {
  const [name, setName] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ text: string; cls: "running" | "succeeded" | "failed" } | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  if (!open) return null;

  function addFiles(list: FileList | null) {
    if (!list) return;
    setFiles((prev) => [...prev, ...Array.from(list)]);
  }

  async function doUpload() {
    if (!name.trim() || files.length === 0) return;
    setBusy(true);
    setStatus({ text: ` Uploading ${files.length} files...`, cls: "running" });
    try {
      const data = await api.upload(name.trim(), files);
      setStatus({ text: ` Uploaded ${data.n_uploaded} files successfully`, cls: "succeeded" });
      const uploadedSurvey = name.trim();
      setFiles([]);
      setName("");
      onUploaded(uploadedSurvey);
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : (e as Error).message;
      setStatus({ text: ` ${msg}`, cls: "failed" });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mb-4 rounded-xl border border-line-soft bg-surface p-5">
      <label className="mb-1.5 block text-sm font-semibold text-ink-dim">Survey name (new folder in the bucket)</label>
      <input
        type="text"
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="e.g. sukhumvit_soi12_2026_07"
        className="mb-4 w-full rounded-lg border border-line bg-surface-2 px-3 py-2.5 font-mono text-[0.88rem] text-ink"
      />

      <label className="mb-1.5 block text-sm font-semibold text-ink-dim">Photos</label>
      <div
        onClick={() => fileInputRef.current?.click()}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          addFiles(e.dataTransfer.files);
        }}
        className={
          "mb-3.5 cursor-pointer rounded-lg border-[1.5px] border-dashed p-7 text-center text-sm transition-colors " +
          (dragging ? "border-sun bg-sun-wash text-ink" : "border-line text-ink-faint")
        }
      >
        {files.length ? (
          <span>
            <strong className="text-ink">{files.length} files</strong> ready to upload — click to add more
          </span>
        ) : (
          <span>
            Drag photos here, or <strong className="text-ink">click to choose files</strong>
          </span>
        )}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".jpg,.jpeg,.png,.heic,.webp"
          className="hidden"
          onChange={(e) => addFiles(e.target.files)}
        />
      </div>

      {files.length > 0 && (
        <div className="mb-3.5 flex flex-wrap gap-1.5">
          {files.map((f, i) => (
            <span key={i} className="rounded border border-line bg-surface-2 px-2 py-1 font-mono text-xs text-ink-dim">
              {f.name}
            </span>
          ))}
        </div>
      )}

      <div className="flex gap-2">
        <button
          disabled={busy}
          onClick={doUpload}
          className="rounded-md bg-sun px-4 py-2 text-sm font-semibold text-white hover:bg-[#163e6d] disabled:bg-surface-3 disabled:text-ink-faint"
        >
          Upload to raw_images/
        </button>
        <button
          onClick={() => {
            onClose();
            setFiles([]);
            setStatus(null);
          }}
          className="rounded-md border border-line px-4 py-2 text-sm font-semibold text-ink-dim hover:border-ink-faint hover:text-ink"
        >
          Cancel
        </button>
      </div>

      {status && (
        <div className="mt-2 font-mono text-xs text-ink-faint">
          <span
            className={
              "mr-2 rounded-full px-2 py-0.5 text-[10px] font-bold uppercase " +
              (status.cls === "running"
                ? "bg-sun-wash text-sun"
                : status.cls === "succeeded"
                  ? "bg-shade-wash text-shade"
                  : "bg-danger-wash text-danger")
            }
          >
            {status.cls}
          </span>
          {status.text}
        </div>
      )}
    </div>
  );
}
