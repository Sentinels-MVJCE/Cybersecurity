import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ApiError,
  cancelAssignment,
  fetchAssignmentDetail,
  fetchExamCentres,
  revokeAssignment,
  transitionAssignmentStatus,
  updateAssignment,
} from "../api/client";
import type { AssignmentDetail, ExamCentre } from "../api/types";
import { AssignmentStatusBadge } from "../components/StatusBadge";
import { formatInTimezone } from "../utils/phase3Validation";

export function AssignmentDetailPage() {
  const { assignmentPublicId = "" } = useParams<{ assignmentPublicId: string }>();

  const [assignment, setAssignment] = useState<AssignmentDetail | null>(null);
  const [activeCentres, setActiveCentres] = useState<ExamCentre[]>([]);

  const [editCentreId, setEditCentreId] = useState("");
  const [editTitle, setEditTitle] = useState("");
  const [editNotes, setEditNotes] = useState("");
  const [editEarlyUnlock, setEditEarlyUnlock] = useState("");

  const [actionReason, setActionReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [detail, cRes] = await Promise.all([
        fetchAssignmentDetail(assignmentPublicId),
        fetchExamCentres({ isActive: true, page: 1, pageSize: 100 }),
      ]);
      setAssignment(detail);
      setActiveCentres(cRes.items);
      setEditCentreId(detail.centre.public_id);
      setEditTitle(detail.exam_session.title);
      setEditNotes(detail.release_policy?.notes ?? "");
      setEditEarlyUnlock(
        detail.release_policy?.early_unlock_minutes !== undefined &&
          detail.release_policy?.early_unlock_minutes !== null
          ? String(detail.release_policy.early_unlock_minutes)
          : ""
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load assignment detail");
    } finally {
      setLoading(false);
    }
  }, [assignmentPublicId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const isEditable =
    assignment?.status === "DRAFT" || assignment?.status === "SCHEDULED";

  const handleSaveEdit = async (e: FormEvent) => {
    e.preventDefault();
    if (!assignment || !isEditable) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const updated = await updateAssignment(assignment.public_id, {
        centre_public_id: editCentreId,
        release_policy: {
          require_dual_custody: assignment.release_policy?.require_dual_custody ?? true,
          ...(editNotes.trim() ? { notes: editNotes.trim() } : {}),
          ...(editEarlyUnlock.trim() !== ""
            ? { early_unlock_minutes: Number(editEarlyUnlock) }
            : {}),
        },
        ...(editTitle.trim() !== assignment.exam_session.title
          ? { session: { title: editTitle.trim() } }
          : {}),
      });
      setAssignment(updated);
      setNotice("Assignment updated successfully.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update assignment");
    } finally {
      setBusy(false);
    }
  };

  const handleTransition = async (
    targetStatus: "SCHEDULED" | "ACTIVE" | "COMPLETED"
  ) => {
    if (!assignment) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const updated = await transitionAssignmentStatus(
        assignment.public_id,
        targetStatus,
        actionReason.trim() || undefined
      );
      setAssignment(updated);
      setActionReason("");
      setNotice(`Assignment transitioned to ${updated.status}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Status transition failed");
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async () => {
    if (!assignment) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const updated = await cancelAssignment(
        assignment.public_id,
        actionReason.trim() || undefined
      );
      setAssignment(updated);
      setActionReason("");
      setNotice("Assignment cancelled.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to cancel assignment");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async () => {
    if (!assignment) return;
    setError(null);
    setNotice(null);
    if (actionReason.trim().length < 3) {
      setError("Revocation requires a reason of at least 3 characters.");
      return;
    }
    setBusy(true);
    try {
      const updated = await revokeAssignment(assignment.public_id, actionReason.trim());
      setAssignment(updated);
      setActionReason("");
      setNotice("Assignment revoked.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to revoke assignment");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">
            {assignment ? assignment.exam_session.title : "Assignment Detail"}
          </h2>
          <p className="page-subtitle">
            {assignment
              ? `Centre ${assignment.centre.centre_code} • Paper #${assignment.paper_index ?? "?"}`
              : "Inspect assignment lifecycle, fingerprints, and status history."}
          </p>
        </div>
        <div className="actions-row">
          {assignment && (
            <Link
              to={`/admin/secure-release?assignment=${encodeURIComponent(assignment.public_id)}`}
              className="btn btn-primary"
            >
              Secure Release
            </Link>
          )}
          <Link to="/admin/packages" className="btn btn-primary">
            Encrypted Packages
          </Link>
          <Link to="/admin/assignments" className="btn">
            Back to Assignments
          </Link>
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}
      {notice && (
        <div className="alert alert-success" role="status">
          {notice}
        </div>
      )}

      {loading ? (
        <div className="panel">Loading assignment detail...</div>
      ) : !assignment ? (
        <div className="panel">Assignment not found.</div>
      ) : (
        <>
          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Binding & Schedule Summary</h3>
              <AssignmentStatusBadge status={assignment.status} />
            </div>

            <div className="table-wrap">
              <table>
                <tbody>
                  <tr>
                    <th>Exam Session</th>
                    <td>{assignment.exam_session.title}</td>
                  </tr>
                  <tr>
                    <th>Exam Date / Timezone</th>
                    <td className="mono">
                      {assignment.exam_session.exam_date} ({assignment.exam_session.timezone})
                    </td>
                  </tr>
                  <tr>
                    <th>UTC Window</th>
                    <td className="mono">
                      {assignment.exam_session.start_utc} → {assignment.exam_session.end_utc}{" "}
                      ({assignment.exam_session.duration_minutes} min)
                    </td>
                  </tr>
                  <tr>
                    <th>Local Window</th>
                    <td>
                      {formatInTimezone(
                        assignment.exam_session.start_utc,
                        assignment.exam_session.timezone
                      )}{" "}
                      →{" "}
                      {formatInTimezone(
                        assignment.exam_session.end_utc,
                        assignment.exam_session.timezone
                      )}
                    </td>
                  </tr>
                  <tr>
                    <th>Assigned Centre</th>
                    <td>
                      <Link to={`/admin/centres/${assignment.centre.public_id}`}>
                        <span className="mono">{assignment.centre.centre_code}</span> —{" "}
                        {assignment.centre.name}
                      </Link>
                    </td>
                  </tr>
                  <tr>
                    <th>Paper Reference</th>
                    <td className="mono">
                      Paper #{assignment.paper_index ?? "?"} ({assignment.paper_public_id})
                    </td>
                  </tr>
                  <tr>
                    <th>Snapshot Content Hash (SHA-256)</th>
                    <td className="mono">{assignment.paper_content_hash_snapshot}</td>
                  </tr>
                  <tr>
                    <th>Snapshot Manifest Hash (SHA-256)</th>
                    <td className="mono">{assignment.manifest_hash_snapshot}</td>
                  </tr>
                  {assignment.revoke_reason && (
                    <tr>
                      <th>Revocation</th>
                      <td>
                        <span className="badge badge-rejected">
                          {assignment.revoke_reason}
                        </span>{" "}
                        (by {assignment.revoked_by_username})
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Manual Lifecycle Transitions</h3>
              <span className="badge badge-neutral">Manual Admin Triggered</span>
            </div>

            {assignment.status === "COMPLETED" ||
            assignment.status === "CANCELLED" ||
            assignment.status === "REVOKED" ? (
              <p>
                Status <strong>{assignment.status}</strong> is terminal. No further
                transitions or edits are allowed.
              </p>
            ) : (
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="transition_reason">
                    Transition / Revocation Reason (required for Revoke)
                  </label>
                  <input
                    id="transition_reason"
                    className="input"
                    value={actionReason}
                    onChange={(e) => setActionReason(e.target.value)}
                    placeholder="Enter operational reason (required to revoke)"
                  />
                </div>
                <div className="actions-row">
                  {assignment.status === "DRAFT" && (
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={busy}
                      onClick={() => void handleTransition("SCHEDULED")}
                    >
                      Mark SCHEDULED
                    </button>
                  )}
                  {assignment.status === "SCHEDULED" && (
                    <button
                      type="button"
                      className="btn btn-success"
                      disabled={busy}
                      onClick={() => void handleTransition("ACTIVE")}
                    >
                      Activate Assignment
                    </button>
                  )}
                  {assignment.status === "ACTIVE" && (
                    <button
                      type="button"
                      className="btn btn-success"
                      disabled={busy}
                      onClick={() => void handleTransition("COMPLETED")}
                    >
                      Mark COMPLETED
                    </button>
                  )}
                  {(assignment.status === "DRAFT" ||
                    assignment.status === "SCHEDULED") && (
                    <button
                      type="button"
                      className="btn"
                      disabled={busy}
                      onClick={() => void handleCancel()}
                    >
                      Cancel Assignment
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-danger"
                    disabled={busy}
                    onClick={() => void handleRevoke()}
                  >
                    Revoke Assignment
                  </button>
                </div>
              </div>
            )}
          </div>

          {isEditable && (
            <div className="panel">
              <div className="panel-header">
                <h3 className="panel-title">Edit Assignment (DRAFT / SCHEDULED Only)</h3>
              </div>
              <form className="form-grid" onSubmit={(e) => void handleSaveEdit(e)}>
                <div className="form-row-2">
                  <div className="field">
                    <label htmlFor="edit_assign_centre">Assigned Active Centre</label>
                    <select
                      id="edit_assign_centre"
                      className="select"
                      value={editCentreId}
                      onChange={(e) => setEditCentreId(e.target.value)}
                    >
                      {activeCentres.map((c) => (
                        <option key={c.public_id} value={c.public_id}>
                          {c.centre_code} — {c.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="edit_assign_title">Session Title</label>
                    <input
                      id="edit_assign_title"
                      className="input"
                      value={editTitle}
                      onChange={(e) => setEditTitle(e.target.value)}
                    />
                  </div>
                </div>
                <div className="form-row-2">
                  <div className="field">
                    <label htmlFor="edit_assign_early">
                      Early Unlock Minutes (optional)
                    </label>
                    <input
                      id="edit_assign_early"
                      type="number"
                      min={0}
                      max={120}
                      className="input"
                      value={editEarlyUnlock}
                      onChange={(e) => setEditEarlyUnlock(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="edit_assign_notes">Release Policy Notes</label>
                    <input
                      id="edit_assign_notes"
                      className="input"
                      value={editNotes}
                      onChange={(e) => setEditNotes(e.target.value)}
                    />
                  </div>
                </div>
                <div>
                  <button type="submit" className="btn btn-primary" disabled={busy}>
                    {busy ? "Saving..." : "Save Assignment Changes"}
                  </button>
                </div>
              </form>
            </div>
          )}

          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Append-Only Status History</h3>
            </div>
            {assignment.history.length === 0 ? (
              <p>No status history recorded.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Changed At (UTC)</th>
                      <th>From</th>
                      <th>To</th>
                      <th>Actor</th>
                      <th>Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {assignment.history.map((h, idx) => (
                      <tr key={`${h.changed_at}-${idx}`}>
                        <td className="mono">{h.changed_at}</td>
                        <td className="mono">{h.from_status ?? "—"}</td>
                        <td>
                          <AssignmentStatusBadge status={h.to_status} />
                        </td>
                        <td>{h.actor_username}</td>
                        <td>{h.reason ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
