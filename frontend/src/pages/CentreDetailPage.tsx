import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  activateExamCentre,
  ApiError,
  deactivateExamCentre,
  enrolCentreDevice,
  fetchAssignments,
  fetchCentreDevices,
  fetchExamCentreDetail,
  revokeCentreDevice,
  updateExamCentre,
} from "../api/client";
import type {
  AssignmentSummary,
  CentreDevice,
  CentreDeviceEnrolled,
  ExamCentreDetail,
} from "../api/types";
import { AssignmentStatusBadge } from "../components/StatusBadge";
import { validateCentreForm, type CentreFormValues } from "../utils/phase3Validation";

export function CentreDetailPage() {
  const { centrePublicId = "" } = useParams<{ centrePublicId: string }>();

  const [centre, setCentre] = useState<ExamCentreDetail | null>(null);
  const [assignments, setAssignments] = useState<AssignmentSummary[]>([]);
  const [devices, setDevices] = useState<CentreDevice[]>([]);
  const [newDeviceLabel, setNewDeviceLabel] = useState("");
  const [issuedDevice, setIssuedDevice] = useState<CentreDeviceEnrolled | null>(null);
  const [revokeDeviceId, setRevokeDeviceId] = useState<string | null>(null);
  const [revokeDeviceReason, setRevokeDeviceReason] = useState("");
  const [formValues, setFormValues] = useState<CentreFormValues>({
    centre_code: "",
    name: "",
    address: "",
    city: "",
    state: "",
    country: "",
    postal_code: "",
    contact_person: "",
    contact_email: "",
    contact_phone: "",
  });
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const [showDeactivateConfirm, setShowDeactivateConfirm] = useState(false);
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const [deactivateReason, setDeactivateReason] = useState("");

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadDetail = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [detail, assignRes, devRes] = await Promise.all([
        fetchExamCentreDetail(centrePublicId),
        fetchAssignments({ centrePublicId, page: 1, pageSize: 20 }),
        fetchCentreDevices(centrePublicId).catch(() => []),
      ]);
      setCentre(detail);
      setAssignments(assignRes.items);
      setDevices(devRes);
      setFormValues({
        centre_code: detail.centre_code,
        name: detail.name,
        address: detail.address,
        city: detail.city,
        state: detail.state,
        country: detail.country,
        postal_code: detail.postal_code,
        contact_person: detail.contact_person,
        contact_email: detail.contact_email,
        contact_phone: detail.contact_phone,
      });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load exam centre");
    } finally {
      setLoading(false);
    }
  }, [centrePublicId]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  const handleSaveEdit = async (e: FormEvent) => {
    e.preventDefault();
    if (!centre) return;
    setError(null);
    setNotice(null);

    const localErrors = validateCentreForm(formValues, { requireCode: false });
    setFieldErrors(localErrors);
    if (Object.keys(localErrors).length > 0) {
      return;
    }

    setBusy(true);
    try {
      await updateExamCentre(centre.public_id, {
        name: formValues.name,
        address: formValues.address,
        city: formValues.city,
        state: formValues.state,
        country: formValues.country,
        postal_code: formValues.postal_code,
        contact_person: formValues.contact_person,
        contact_email: formValues.contact_email,
        contact_phone: formValues.contact_phone.trim().replace(/[\s()-]/g, ""),
      });
      setFieldErrors({});
      setNotice(`Exam centre "${centre.centre_code}" updated.`);
      await loadDetail();
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
        if (Object.keys(err.fieldErrors).length > 0) {
          setFieldErrors(err.fieldErrors);
        }
      } else {
        setError("Failed to update exam centre");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleActivate = async () => {
    if (!centre) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await activateExamCentre(centre.public_id);
      setNotice(`Centre "${centre.centre_code}" reactivated.`);
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to activate centre");
    } finally {
      setBusy(false);
    }
  };

  const handleDeactivateConfirm = async (e: FormEvent) => {
    e.preventDefault();
    if (!centre) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await deactivateExamCentre(centre.public_id, {
        confirm_revoke: confirmRevoke,
        reason: deactivateReason.trim() || undefined,
      });
      setShowDeactivateConfirm(false);
      setNotice(`Centre "${centre.centre_code}" deactivated.`);
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to deactivate centre");
    } finally {
      setBusy(false);
    }
  };

  const setField = (key: keyof CentreFormValues, value: string) => {
    setFormValues((prev) => ({ ...prev, [key]: value }));
  };

  const handleEnrolDevice = async (e: FormEvent) => {
    e.preventDefault();
    if (!centre || !newDeviceLabel.trim()) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const enrolled = await enrolCentreDevice(centre.public_id, newDeviceLabel.trim());
      setIssuedDevice(enrolled);
      setNewDeviceLabel("");
      setNotice(`Enrolled workstation "${enrolled.device_label}". Copy the one-time token now.`);
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to enrol workstation");
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeDevice = async (devicePublicId: string) => {
    if (!centre || revokeDeviceReason.trim().length < 5) {
      setError("Device revocation reason must be at least 5 characters.");
      return;
    }
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await revokeCentreDevice(centre.public_id, devicePublicId, revokeDeviceReason.trim());
      setRevokeDeviceId(null);
      setRevokeDeviceReason("");
      setIssuedDevice(null);
      setNotice("Workstation revoked and bound candidate sessions terminated.");
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to revoke workstation");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">
            {centre ? `${centre.centre_code} — ${centre.name}` : "Exam Centre Detail"}
          </h2>
          <p className="page-subtitle">
            View assignment posture, edit contact/address details, and manage active status.
          </p>
        </div>
        <div className="actions-row">
          <Link to="/admin/centres" className="btn">
            Back to Centres
          </Link>
          {centre &&
            (centre.is_active ? (
              <button
                type="button"
                className="btn btn-danger"
                disabled={busy}
                onClick={() => {
                  setShowDeactivateConfirm(true);
                  setConfirmRevoke(false);
                  setDeactivateReason("");
                }}
              >
                Deactivate Centre
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-success"
                disabled={busy}
                onClick={() => void handleActivate()}
              >
                Reactivate Centre
              </button>
            ))}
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
        <div className="panel">Loading exam centre details...</div>
      ) : !centre ? (
        <div className="panel">Exam centre not found.</div>
      ) : (
        <>
          <div className="card-grid">
            <div className="card">
              <div className="card-label">Centre Status</div>
              <div className="card-value" style={{ fontSize: 18 }}>
                <span
                  className={
                    centre.is_active ? "badge badge-approved" : "badge badge-rejected"
                  }
                >
                  {centre.is_active ? "ACTIVE" : "INACTIVE"}
                </span>
              </div>
            </div>
            <div className="card">
              <div className="card-label">Live Assignments</div>
              <div className="card-value">{centre.active_assignment_count}</div>
            </div>
            <div className="card">
              <div className="card-label">Scheduled / Active</div>
              <div className="card-value">
                {(centre.assignment_status_counts.SCHEDULED ?? 0) +
                  (centre.assignment_status_counts.ACTIVE ?? 0)}
              </div>
            </div>
            <div className="card">
              <div className="card-label">Completed / Revoked</div>
              <div className="card-value">
                {(centre.assignment_status_counts.COMPLETED ?? 0) +
                  (centre.assignment_status_counts.REVOKED ?? 0)}
              </div>
            </div>
          </div>

          {showDeactivateConfirm && (
            <div className="panel security-zone" role="dialog" aria-modal="true">
              <div className="panel-header">
                <h3 className="panel-title">Confirm Deactivation of {centre.centre_code}</h3>
              </div>
              {centre.active_assignment_count > 0 ? (
                <div className="alert alert-error">
                  Impacted assignments: DRAFT={centre.assignment_status_counts.DRAFT ?? 0},
                  SCHEDULED={centre.assignment_status_counts.SCHEDULED ?? 0}, ACTIVE=
                  {centre.assignment_status_counts.ACTIVE ?? 0}. Confirm below to revoke all{" "}
                  {centre.active_assignment_count} non-terminal assignment(s).
                </div>
              ) : (
                <p>No active or draft assignments will be impacted.</p>
              )}
              <form className="form-grid" onSubmit={(e) => void handleDeactivateConfirm(e)}>
                {centre.active_assignment_count > 0 && (
                  <>
                    <label className="actions-row" style={{ cursor: "pointer" }}>
                      <input
                        type="checkbox"
                        checked={confirmRevoke}
                        onChange={(e) => setConfirmRevoke(e.target.checked)}
                      />
                      <span>Revoke all non-terminal assignments atomically</span>
                    </label>
                    <div className="field">
                      <label htmlFor="detail_deactivate_reason">Revocation Reason</label>
                      <input
                        id="detail_deactivate_reason"
                        className="input"
                        value={deactivateReason}
                        onChange={(e) => setDeactivateReason(e.target.value)}
                        placeholder="Operational shutdown / audit hold"
                      />
                    </div>
                  </>
                )}
                <div className="actions-row">
                  <button
                    type="submit"
                    className="btn btn-danger"
                    disabled={
                      busy || (centre.active_assignment_count > 0 && !confirmRevoke)
                    }
                  >
                    Confirm Deactivate
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => setShowDeactivateConfirm(false)}
                  >
                    Cancel
                  </button>
                </div>
              </form>
            </div>
          )}

          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Edit Centre Profile</h3>
              <span className="badge badge-neutral">Code is immutable</span>
            </div>
            <form className="form-grid" onSubmit={(e) => void handleSaveEdit(e)} noValidate>
              <div className="form-row-2">
                <div className="field">
                  <label htmlFor="edit_centre_code">Centre Code (Read-Only)</label>
                  <input
                    id="edit_centre_code"
                    className="input mono"
                    value={formValues.centre_code}
                    disabled
                  />
                </div>
                <div className="field">
                  <label htmlFor="edit_centre_name">Centre Name</label>
                  <input
                    id="edit_centre_name"
                    className="input"
                    value={formValues.name}
                    onChange={(e) => setField("name", e.target.value)}
                  />
                  {fieldErrors.name && (
                    <span className="field-error">{fieldErrors.name}</span>
                  )}
                </div>
              </div>

              <div className="field">
                <label htmlFor="edit_centre_address">Address</label>
                <input
                  id="edit_centre_address"
                  className="input"
                  value={formValues.address}
                  onChange={(e) => setField("address", e.target.value)}
                />
                {fieldErrors.address && (
                  <span className="field-error">{fieldErrors.address}</span>
                )}
              </div>

              <div className="form-row-2">
                <div className="field">
                  <label htmlFor="edit_centre_city">City</label>
                  <input
                    id="edit_centre_city"
                    className="input"
                    value={formValues.city}
                    onChange={(e) => setField("city", e.target.value)}
                  />
                  {fieldErrors.city && (
                    <span className="field-error">{fieldErrors.city}</span>
                  )}
                </div>
                <div className="field">
                  <label htmlFor="edit_centre_state">State</label>
                  <input
                    id="edit_centre_state"
                    className="input"
                    value={formValues.state}
                    onChange={(e) => setField("state", e.target.value)}
                  />
                  {fieldErrors.state && (
                    <span className="field-error">{fieldErrors.state}</span>
                  )}
                </div>
              </div>

              <div className="form-row-2">
                <div className="field">
                  <label htmlFor="edit_centre_country">Country</label>
                  <input
                    id="edit_centre_country"
                    className="input"
                    value={formValues.country}
                    onChange={(e) => setField("country", e.target.value)}
                  />
                  {fieldErrors.country && (
                    <span className="field-error">{fieldErrors.country}</span>
                  )}
                </div>
                <div className="field">
                  <label htmlFor="edit_centre_postal">Postal Code</label>
                  <input
                    id="edit_centre_postal"
                    className="input"
                    value={formValues.postal_code}
                    onChange={(e) => setField("postal_code", e.target.value)}
                  />
                  {fieldErrors.postal_code && (
                    <span className="field-error">{fieldErrors.postal_code}</span>
                  )}
                </div>
              </div>

              <div className="form-row-2">
                <div className="field">
                  <label htmlFor="edit_contact_person">Contact Person</label>
                  <input
                    id="edit_contact_person"
                    className="input"
                    value={formValues.contact_person}
                    onChange={(e) => setField("contact_person", e.target.value)}
                  />
                  {fieldErrors.contact_person && (
                    <span className="field-error">{fieldErrors.contact_person}</span>
                  )}
                </div>
                <div className="field">
                  <label htmlFor="edit_contact_email">Contact Email</label>
                  <input
                    id="edit_contact_email"
                    type="email"
                    className="input"
                    value={formValues.contact_email}
                    onChange={(e) => setField("contact_email", e.target.value)}
                  />
                  {fieldErrors.contact_email && (
                    <span className="field-error">{fieldErrors.contact_email}</span>
                  )}
                </div>
              </div>

              <div className="field">
                <label htmlFor="edit_contact_phone">Contact Phone</label>
                <input
                  id="edit_contact_phone"
                  className="input"
                  value={formValues.contact_phone}
                  onChange={(e) => setField("contact_phone", e.target.value)}
                />
                {fieldErrors.contact_phone && (
                  <span className="field-error">{fieldErrors.contact_phone}</span>
                )}
              </div>

              <div>
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  {busy ? "Saving..." : "Save Changes"}
                </button>
              </div>
            </form>
          </div>

          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Assignments at {centre.centre_code}</h3>
              <Link to="/admin/assignments/new" className="btn btn-sm btn-primary">
                + Assign Papers
              </Link>
            </div>
            {assignments.length === 0 ? (
              <p>No assignments recorded for this centre yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Exam Session</th>
                      <th>Date</th>
                      <th>Paper</th>
                      <th>Status</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {assignments.map((a) => (
                      <tr key={a.public_id}>
                        <td>{a.exam_session.title}</td>
                        <td className="mono">{a.exam_session.exam_date}</td>
                        <td className="mono">Paper #{a.paper_index ?? "?"}</td>
                        <td>
                          <AssignmentStatusBadge status={a.status} />
                        </td>
                        <td>
                          <Link
                            to={`/admin/assignments/${a.public_id}`}
                            className="btn btn-sm"
                          >
                            Inspect
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="panel security-zone">
            <div className="panel-header">
              <h3 className="panel-title">Enrolled LAN Workstations ({devices.length})</h3>
            </div>
            <p className="page-subtitle" style={{ marginBottom: "12px" }}>
              Centre-bound device tokens are HMAC-hashed at rest and required for CBT login when strict LAN device enrolment is enabled.
            </p>
            {issuedDevice && (
              <div className="alert alert-success" role="status" style={{ marginBottom: "12px" }}>
                <strong>One-Time Enrolment Token ({issuedDevice.device_label}):</strong>{" "}
                <code className="mono">{issuedDevice.enrolment_token}</code>
                <div style={{ marginTop: "6px" }}>{issuedDevice.one_time_notice}</div>
                <button
                  type="button"
                  className="btn btn-sm"
                  style={{ marginTop: "6px" }}
                  onClick={() => setIssuedDevice(null)}
                >
                  Dismiss Token
                </button>
              </div>
            )}
            <form onSubmit={(e) => void handleEnrolDevice(e)} style={{ marginBottom: "12px" }}>
              <div className="filter-bar">
                <div className="field" style={{ flex: 1 }}>
                  <label htmlFor="new_device_label">Workstation Label</label>
                  <input
                    id="new_device_label"
                    className="input"
                    value={newDeviceLabel}
                    onChange={(e) => setNewDeviceLabel(e.target.value)}
                    placeholder="e.g. Lab-A Seat-01"
                    required
                  />
                </div>
                <button type="submit" className="btn btn-primary" disabled={busy || !centre.is_active}>
                  Enrol Workstation
                </button>
              </div>
            </form>
            {devices.length === 0 ? (
              <p>No workstations enrolled for this centre yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Label</th>
                      <th>Token Prefix</th>
                      <th>Status</th>
                      <th>Last Seen</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {devices.map((d) => (
                      <tr key={d.public_id}>
                        <td>{d.device_label}</td>
                        <td className="mono">{d.token_prefix}***</td>
                        <td>
                          <span className={`badge ${d.is_active ? "badge-approved" : "badge-rejected"}`}>
                            {d.is_active ? "ACTIVE" : "REVOKED"}
                          </span>
                        </td>
                        <td className="mono">{d.last_seen_at ?? "—"}</td>
                        <td>
                          {d.is_active ? (
                            revokeDeviceId === d.public_id ? (
                              <div className="actions-row">
                                <input
                                  aria-label={`Revoke reason for ${d.device_label}`}
                                  className="input"
                                  placeholder="Revocation reason"
                                  value={revokeDeviceReason}
                                  onChange={(e) => setRevokeDeviceReason(e.target.value)}
                                />
                                <button
                                  type="button"
                                  className="btn btn-sm btn-danger"
                                  disabled={busy}
                                  onClick={() => void handleRevokeDevice(d.public_id)}
                                >
                                  Confirm
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  onClick={() => setRevokeDeviceId(null)}
                                >
                                  Cancel
                                </button>
                              </div>
                            ) : (
                              <button
                                type="button"
                                className="btn btn-sm btn-danger"
                                disabled={busy}
                                onClick={() => {
                                  setRevokeDeviceId(d.public_id);
                                  setRevokeDeviceReason("");
                                }}
                              >
                                Revoke
                              </button>
                            )
                          ) : (
                            <span className="muted">{d.revoke_reason ?? "Revoked"}</span>
                          )}
                        </td>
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
