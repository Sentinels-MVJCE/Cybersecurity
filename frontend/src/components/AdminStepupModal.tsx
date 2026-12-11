import { useEffect, useState, type FormEvent } from "react";
import { ApiError, issueAdminStepupToken } from "../api/client";
import type { StepupIssueResponse, StepupScopeType } from "../api/types";

export function EditTokenCountdown({
  expiresAt,
  onExpired,
}: {
  expiresAt: string;
  onExpired?: () => void;
}) {
  const [remainingSec, setRemainingSec] = useState<number>(() =>
    Math.max(0, Math.floor((new Date(expiresAt).getTime() - Date.now()) / 1000))
  );

  useEffect(() => {
    const tick = () => {
      const secs = Math.max(0, Math.floor((new Date(expiresAt).getTime() - Date.now()) / 1000));
      setRemainingSec(secs);
      if (secs <= 0) {
        onExpired?.();
      }
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [expiresAt, onExpired]);

  const mins = String(Math.floor(remainingSec / 60)).padStart(2, "0");
  const secs = String(remainingSec % 60).padStart(2, "0");

  return (
    <span className="badge badge-approved mono" role="timer" aria-label="Step-up token remaining">
      Step-Up Active ({mins}:{secs})
    </span>
  );
}

export function AdminStepupModal({
  open,
  title,
  paperRef,
  targetRef,
  scopeType = "PAPER",
  onClose,
  onSuccess,
}: {
  open: boolean;
  title: string;
  paperRef?: string;
  targetRef?: string;
  scopeType?: StepupScopeType;
  onClose: () => void;
  onSuccess: (issued: StepupIssueResponse) => void;
}) {
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const [recoveryCode, setRecoveryCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await issueAdminStepupToken({
        password,
        ...(useRecovery
          ? { recovery_code: recoveryCode.trim() }
          : { totp_code: totpCode.trim() }),
        ...(paperRef ? { paper_ref: paperRef } : {}),
        ...(targetRef ? { target_ref: targetRef } : {}),
        scope_type: scopeType,
      });
      setPassword("");
      setTotpCode("");
      setRecoveryCode("");
      onSuccess(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Step-up verification failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="panel security-zone"
      role="dialog"
      aria-modal="true"
      aria-label={title}
      style={{ borderColor: "var(--accent, #2563eb)", marginBottom: "1rem" }}
    >
      <div className="panel-header">
        <div>
          <h3 className="panel-title">{title}</h3>
          <p className="page-subtitle">
            Re-enter your Admin password and authenticator TOTP code. Token is scoped strictly to{" "}
            <code>
              {scopeType === "PAPER_CAP"
                ? "PAPER_QUESTION_CAP"
                : scopeType === "INVESTIGATION"
                  ? targetRef ?? "investigation-case"
                  : scopeType === "BULK_FALSE_ALARM"
                    ? "BULK_FALSE_ALARM"
                    : paperRef ?? "this paper"}
            </code>{" "}
            and expires in 10 minutes.
          </p>
        </div>
        <button type="button" className="btn btn-sm" onClick={onClose}>
          Cancel
        </button>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      <form className="form-grid" onSubmit={(e) => void handleSubmit(e)}>
        <div className="field">
          <label htmlFor="stepup-password">Admin Password</label>
          <input
            id="stepup-password"
            type="password"
            className="input"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="current-password"
          />
        </div>

        {!useRecovery ? (
          <div className="field">
            <label htmlFor="stepup-totp">6-Digit TOTP Code</label>
            <input
              id="stepup-totp"
              type="text"
              inputMode="numeric"
              className="input mono"
              placeholder="123456"
              required
              value={totpCode}
              onChange={(e) => setTotpCode(e.target.value)}
            />
          </div>
        ) : (
          <div className="field">
            <label htmlFor="stepup-recovery">One-Time Recovery Code</label>
            <input
              id="stepup-recovery"
              type="text"
              className="input mono"
              placeholder="XXXX-XXXX-XXXX"
              required
              value={recoveryCode}
              onChange={(e) => setRecoveryCode(e.target.value)}
            />
          </div>
        )}

        <div className="actions-row" style={{ gap: "0.75rem" }}>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? "Verifying..." : "Verify & Issue Edit Token"}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setUseRecovery((v) => !v)}
          >
            {useRecovery ? "Use Authenticator TOTP" : "Use Recovery Code"}
          </button>
        </div>
      </form>
    </div>
  );
}
