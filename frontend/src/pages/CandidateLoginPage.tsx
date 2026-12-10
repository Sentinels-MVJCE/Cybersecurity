import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, candidateLogin } from "../api/client";

export function CandidateLoginPage() {
  const navigate = useNavigate();

  const [assignmentId, setAssignmentId] = useState("");
  const [centreCode, setCentreCode] = useState("");
  const [rollNumber, setRollNumber] = useState("");
  const [passcode, setPasscode] = useState("");
  const [deviceToken, setDeviceToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const enteredPin = passcode;
    const enteredDevToken = deviceToken.trim();
    setPasscode("");
    setDeviceToken("");
    setError(null);
    setBusy(true);
    try {
      await candidateLogin(
        {
          assignment_public_id: assignmentId.trim(),
          centre_code: centreCode.trim(),
          roll_number: rollNumber.trim(),
          passcode: enteredPin,
        },
        enteredDevToken || undefined
      );
      navigate("/cbt/exam", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Candidate sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-shell">
      <div className="panel" style={{ width: "100%", maxWidth: "460px" }}>
        <div className="panel-header">
          <div>
            <h1 className="page-title">Offline CBT Terminal</h1>
            <p className="page-subtitle">
              Local Centre LAN Exam Portal — Enter seat credentials issued by your invigilator.
            </p>
          </div>
        </div>

        {error && (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        )}

        <form onSubmit={(e) => void handleSubmit(e)} autoComplete="off">
          <div className="field" style={{ marginBottom: "12px" }}>
            <label htmlFor="cbt_centre_code">Centre Code</label>
            <input
              id="cbt_centre_code"
              className="input mono"
              autoComplete="off"
              value={centreCode}
              onChange={(e) => setCentreCode(e.target.value)}
              placeholder="e.g. CTR-NORTH"
              required
            />
          </div>

          <div className="field" style={{ marginBottom: "12px" }}>
            <label htmlFor="cbt_assignment_id">Exam Assignment Reference</label>
            <input
              id="cbt_assignment_id"
              className="input mono"
              autoComplete="off"
              value={assignmentId}
              onChange={(e) => setAssignmentId(e.target.value)}
              placeholder="Provided by exam centre server"
              required
            />
          </div>

          <div className="field" style={{ marginBottom: "12px" }}>
            <label htmlFor="cbt_roll_number">Roll Number</label>
            <input
              id="cbt_roll_number"
              className="input mono"
              autoComplete="off"
              value={rollNumber}
              onChange={(e) => setRollNumber(e.target.value)}
              placeholder="e.g. CAND-001"
              required
            />
          </div>

          <div className="field" style={{ marginBottom: "16px" }}>
            <label htmlFor="cbt_passcode">One-Time Exam Passcode / PIN</label>
            <input
              id="cbt_passcode"
              type="password"
              className="input mono"
              autoComplete="off"
              value={passcode}
              onChange={(e) => setPasscode(e.target.value)}
              required
            />
          </div>

          <div className="field" style={{ marginBottom: "16px" }}>
            <label htmlFor="cbt_device_token">
              Workstation Enrolment Token (optional unless required by LAN policy)
            </label>
            <input
              id="cbt_device_token"
              type="password"
              className="input mono"
              autoComplete="off"
              placeholder="DEV1_... (set once as httpOnly workstation cookie)"
              value={deviceToken}
              onChange={(e) => setDeviceToken(e.target.value)}
            />
          </div>

          <button type="submit" className="btn btn-primary" disabled={busy} style={{ width: "100%" }}>
            {busy ? "Authenticating..." : "Start / Resume Examination"}
          </button>
        </form>
      </div>
    </div>
  );
}
