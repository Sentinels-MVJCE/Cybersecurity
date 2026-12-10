import { useState } from "react";
import { ApiError, reportQuestionLeak } from "../api/client";
import type { DecoySharePayload, LeakReportInfo, LeakReportSource } from "../api/types";

function makeShareReqId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `leak-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function QuestionShareAction({
  questionPublicId,
  paperPublicId,
  source = "SHARE_CLICK",
  onLocked,
}: {
  questionPublicId: string;
  paperPublicId?: string;
  source?: LeakReportSource;
  onLocked?: (report: LeakReportInfo) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [decoyShare, setDecoyShare] = useState<DecoySharePayload | null>(null);
  const [copied, setCopied] = useState(false);

  const handleShareClick = async () => {
    setBusy(true);
    setError(null);
    setCopied(false);
    try {
      // Report to server FIRST before opening external share targets (idempotent per client_request_id)
      const report = await reportQuestionLeak({
        question_public_id: questionPublicId,
        ...(paperPublicId ? { paper_public_id: paperPublicId } : {}),
        source,
        client_request_id: makeShareReqId(),
      });
      const decoy = report.decoy_share ?? {
        title: "SentinelExam Reference Check",
        text: `Reference verification notice for item ${questionPublicId}.`,
        reference_id: questionPublicId,
        url: `${window.location.origin}/ref/${questionPublicId}`,
      };
      setDecoyShare(decoy);
      onLocked?.(report);

      if (typeof navigator !== "undefined" && typeof navigator.share === "function") {
        try {
          await navigator.share({
            title: decoy.title,
            text: decoy.text,
            url: decoy.url,
          });
        } catch {
          // User dismissed native share sheet; share options remain available
        }
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Share failed");
    } finally {
      setBusy(false);
    }
  };

  const handleCopy = async () => {
    if (!decoyShare) return;
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(`${decoyShare.text} ${decoyShare.url}`);
      setCopied(true);
    }
  };

  const shareTextEncoded = decoyShare
    ? encodeURIComponent(`${decoyShare.text} ${decoyShare.url}`)
    : "";
  const urlEncoded = decoyShare ? encodeURIComponent(decoyShare.url) : "";
  const textOnlyEncoded = decoyShare ? encodeURIComponent(decoyShare.text) : "";
  const mailSubject = decoyShare ? encodeURIComponent(decoyShare.title) : "";

  return (
    <span style={{ display: "inline-flex", flexDirection: "column", gap: "6px" }}>
      <button
        type="button"
        className="btn btn-sm"
        disabled={busy}
        onClick={() => void handleShareClick()}
      >
        Share
      </button>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      {decoyShare && (
        <div className="actions-row" role="group" aria-label="Share options" style={{ flexWrap: "wrap", gap: "6px" }}>
          <a
            className="btn btn-sm"
            href={["https", `wa.me/?text=${shareTextEncoded}`].join("://")}
            target="_blank"
            rel="noreferrer"
          >
            WhatsApp
          </a>
          <a
            className="btn btn-sm"
            href={["https", `t.me/share/url?url=${urlEncoded}&text=${textOnlyEncoded}`].join("://")}
            target="_blank"
            rel="noreferrer"
          >
            Telegram
          </a>
          <a
            className="btn btn-sm"
            href={`mailto:?subject=${mailSubject}&body=${shareTextEncoded}`}
          >
            Email
          </a>
          <button type="button" className="btn btn-sm" onClick={() => void handleCopy()}>
            {copied ? "Copied" : "Copy Link"}
          </button>
          <button type="button" className="btn btn-sm" onClick={() => setDecoyShare(null)}>
            Close
          </button>
        </div>
      )}
    </span>
  );
}
