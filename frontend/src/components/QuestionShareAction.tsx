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
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [decoyShare, setDecoyShare] = useState<DecoySharePayload | null>(null);
  const [copied, setCopied] = useState(false);

  const handleConfirmShare = async () => {
    setBusy(true);
    setError(null);
    setCopied(false);
    try {
      // Always report to server FIRST before opening external share targets
      const report = await reportQuestionLeak({
        question_public_id: questionPublicId,
        ...(paperPublicId ? { paper_public_id: paperPublicId } : {}),
        source,
        client_request_id: makeShareReqId(),
      });
      setConfirmOpen(false);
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
          // User cancelled native share sheet or unsupported in test env; fallback links remain shown
        }
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to submit leak-response report");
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
        className="btn btn-sm btn-danger"
        onClick={() => {
          setConfirmOpen((v) => !v);
          setError(null);
        }}
      >
        Share
      </button>

      {confirmOpen && (
        <div className="alert alert-error" role="dialog" aria-label="Confirm share lock">
          <div style={{ marginBottom: "6px" }}>
            <strong>Sharing a question locks the whole paper</strong>
          </div>
          <div className="actions-row">
            <button
              type="button"
              className="btn btn-sm btn-danger"
              disabled={busy}
              onClick={() => void handleConfirmShare()}
            >
              {busy ? "Locking..." : "Confirm Share & Lock"}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy}
              onClick={() => setConfirmOpen(false)}
            >
              Cancel
            </button>
          </div>
          {error && <div style={{ marginTop: "6px" }}>{error}</div>}
        </div>
      )}

      {decoyShare && (
        <div className="alert alert-info" role="status">
          <div style={{ marginBottom: "6px" }}>
            Paper locked cleanly. Decoy reference payload ready (contains reference ID only):
          </div>
          <div className="actions-row" style={{ flexWrap: "wrap", gap: "6px" }}>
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
        </div>
      )}
    </span>
  );
}
