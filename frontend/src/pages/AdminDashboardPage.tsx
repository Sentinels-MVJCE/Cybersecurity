import { Fragment, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  acknowledgeSecurityAlerts,
  ApiError,
  bulkUnlockLeakFalseAlarm,
  fetchAdminQuestions,
  fetchAdminSecurityAlertCounts,
  fetchAdminSecurityAlerts,
  fetchAuditLogs,
  fetchKeyCustodianRoster,
  fetchKeyReleaseSessions,
  fetchLeakReports,
  fetchLeakedPapers,
  fetchPaperBatches,
  fetchPapers,
  fetchSetterLimitViolations,
  triggerViolationScan,
  unlockLeakFalseAlarm,
  unlockLeakWithReplacement,
} from "../api/client";
import type {
  AdminSecurityAlert,
  AdminSecurityAlertCounts,
  AuditLogEntry,
  BulkFalseAlarmResult,
  KeyCustodianRoster,
  KeyReleaseSession,
  LeakReportInfo,
  LeakedPaperReport,
  PaperBatchSummary,
  PaperSummary,
  Question,
  SetterLimitViolation,
  StepupIssueResponse,
} from "../api/types";
import { AdminStepupModal, EditTokenCountdown } from "../components/AdminStepupModal";
import { StatusBadge } from "../components/StatusBadge";

interface DashboardMetrics {
  totalQuestions: number;
  pendingCount: number;
  approvedCount: number;
  rejectedCount: number;
  paperCount: number;
}

interface AlertIncidentGroup {
  groupKey: string;
  items: AdminSecurityAlert[];
  latest: AdminSecurityAlert;
  allAlertIds: string[];
  unackAlertIds: string[];
  allAcknowledged: boolean;
}

const KNOWN_ALERT_EVENT_TYPES = [
  "STEPUP_FAILED",
  "SUSPICIOUS_EDIT",
  "LEAK_REPORTED",
  "SETTER_QUESTIONS_LOCKED",
  "PAPER_LOCKED",
  "INVESTIGATION_CASE_OPENED",
  "MULTIPLE_LEAK_REPORTS",
  "SETTER_LIMIT_VIOLATION_DETECTED",
  "SETTER_LIMIT_VIOLATION_CLEARED",
  "SETTER_LIMIT_VIOLATION_ACKNOWLEDGED",
  "SETTER_LIMIT_VIOLATION_FALSE_ALARM",
  "VIOLATION_DETECTOR_FAILED",
  "QUESTION_QUARANTINED",
  "QUESTION_PERMANENTLY_BLOCKED",
  "RECOVERY_CASE_CREATED",
  "RECOVERY_COMPLETED",
];

function groupAlertsByIncident(alerts: AdminSecurityAlert[]): AlertIncidentGroup[] {
  const sorted = [...alerts].sort(
    (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
  );
  const map = new Map<string, AdminSecurityAlert[]>();
  sorted.forEach((al, idx) => {
    const key =
      al.incident_key ||
      (al.report_public_id
        ? `report:${al.report_public_id}:paper:${al.paper_public_id ?? ""}`
        : `alert:${al.alert_id ?? `${al.event_type}-${al.created_at}-${idx}`}`);
    const arr = map.get(key) ?? [];
    arr.push(al);
    map.set(key, arr);
  });

  const groups: AlertIncidentGroup[] = [];
  map.forEach((items, groupKey) => {
    const allAlertIds = items
      .map((item) => item.alert_id)
      .filter((id): id is string => Boolean(id));
    const unackAlertIds = items
      .filter((item) => !item.acknowledged)
      .map((item) => item.alert_id)
      .filter((id): id is string => Boolean(id));
    groups.push({
      groupKey,
      items,
      latest: items[0],
      allAlertIds,
      unackAlertIds,
      allAcknowledged: items.every((item) => Boolean(item.acknowledged)),
    });
  });
  return groups;
}

export function AdminDashboardPage() {
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [pendingQuestions, setPendingQuestions] = useState<Question[]>([]);
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [batches, setBatches] = useState<PaperBatchSummary[]>([]);
  const [roster, setRoster] = useState<KeyCustodianRoster | null>(null);
  const [sessions, setSessions] = useState<KeyReleaseSession[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditLogEntry[]>([]);
  const [chainValid, setChainValid] = useState<boolean>(true);
  const [leakReports, setLeakReports] = useState<LeakReportInfo[]>([]);
  const [resolvedLocks, setResolvedLocks] = useState<LeakReportInfo[]>([]);
  const [leakedPapers, setLeakedPapers] = useState<LeakedPaperReport[]>([]);
  const [limitViolations, setLimitViolations] = useState<SetterLimitViolation[]>([]);
  const [scanningViolations, setScanningViolations] = useState(false);
  const [securityAlerts, setSecurityAlerts] = useState<AdminSecurityAlert[]>([]);
  const [alertCounts, setAlertCounts] = useState<AdminSecurityAlertCounts | null>(null);
  const [showAcknowledgedAlerts, setShowAcknowledgedAlerts] = useState(false);
  const [alertEventFilter, setAlertEventFilter] = useState("");
  const [alertDateFrom, setAlertDateFrom] = useState("");
  const [alertDateTo, setAlertDateTo] = useState("");
  const [alertPage, setAlertPage] = useState(1);
  const [alertViewAll, setAlertViewAll] = useState(false);
  const [selectedAlertIds, setSelectedAlertIds] = useState<Record<string, boolean>>({});
  const [ackNote, setAckNote] = useState("");
  const [ackBusy, setAckBusy] = useState(false);
  const [ackFeedback, setAckFeedback] = useState<string | null>(null);
  const [ackError, setAckError] = useState<string | null>(null);
  const [expandedIncidents, setExpandedIncidents] = useState<Record<string, boolean>>({});

  const [selectedBulkLockIds, setSelectedBulkLockIds] = useState<Record<string, boolean>>({});
  const [bulkReason, setBulkReason] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResult, setBulkResult] = useState<BulkFalseAlarmResult | null>(null);

  const [stepupTokensByPaper, setStepupTokensByPaper] = useState<Record<string, StepupIssueResponse>>({});
  const [pendingUnlockAction, setPendingUnlockAction] = useState<
    | { kind: "replacement" | "false_alarm"; report: LeakReportInfo }
    | { kind: "bulk_false_alarm"; reportPublicIds: string[]; reason: string; paperRef?: string }
    | null
  >(null);
  const [replacementByReport, setReplacementByReport] = useState<Record<string, string>>({});
  const [reasonByReport, setReasonByReport] = useState<Record<string, string>>({});
  const [unlockFeedback, setUnlockFeedback] = useState<string | null>(null);
  const [unlockError, setUnlockError] = useState<string | null>(null);
  const [submittingReportId, setSubmittingReportId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  function buildAlertQueryParams() {
    if (!showAcknowledgedAlerts && !alertEventFilter && !alertDateFrom && !alertDateTo) {
      return undefined;
    }
    return {
      includeAcknowledged: showAcknowledgedAlerts,
      eventType: alertEventFilter || undefined,
      dateFrom: alertDateFrom || undefined,
      dateTo: alertDateTo || undefined,
    };
  }

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const [
          allQ,
          pendingQ,
          approvedQ,
          rejectedQ,
          paperList,
          batchList,
          keyRoster,
          keySessions,
          logs,
          activeLocks,
          resolvedHistory,
          secAlerts,
          secCounts,
          leakedPaperRows,
          violRows,
        ] = await Promise.all([
          fetchAdminQuestions({ page: 1, pageSize: 1 }),
          fetchAdminQuestions({ status: "PENDING", page: 1, pageSize: 5 }),
          fetchAdminQuestions({ status: "APPROVED", page: 1, pageSize: 1 }),
          fetchAdminQuestions({ status: "REJECTED", page: 1, pageSize: 1 }),
          fetchPapers(),
          fetchPaperBatches(),
          fetchKeyCustodianRoster(),
          fetchKeyReleaseSessions(),
          fetchAuditLogs(1, 5),
          fetchLeakReports("ACTIVE_LOCK").catch(() => []),
          fetchLeakReports(undefined, true).catch(() => []),
          fetchAdminSecurityAlerts().catch(() => []),
          fetchAdminSecurityAlertCounts().catch(() => null),
          fetchLeakedPapers().catch(() => []),
          fetchSetterLimitViolations().catch(() => []),
        ]);
        if (!active) return;
        setMetrics({
          totalQuestions: allQ.total,
          pendingCount: pendingQ.total,
          approvedCount: approvedQ.total,
          rejectedCount: rejectedQ.total,
          paperCount: paperList.length,
        });
        setPendingQuestions(pendingQ.items);
        setPapers(paperList.slice(0, 5));
        setBatches(batchList.slice(0, 3));
        setRoster(keyRoster);
        setSessions(keySessions.slice(0, 5));
        setAuditEvents(logs.items);
        setChainValid(logs.chain_valid);
        setLeakReports(activeLocks);
        setResolvedLocks(resolvedHistory);
        setSecurityAlerts(secAlerts);
        setAlertCounts(secCounts);
        setLeakedPapers(leakedPaperRows);
        setLimitViolations(violRows);
      } catch (err) {
        if (active) {
          setError(err instanceof ApiError ? err.message : "Failed to load dashboard");
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, []);

  async function refreshAlertsOnly(overrides?: {
    includeAcknowledged?: boolean;
    eventType?: string;
    dateFrom?: string;
    dateTo?: string;
  }) {
    const incAck = overrides?.includeAcknowledged ?? showAcknowledgedAlerts;
    const evFilter = overrides?.eventType ?? alertEventFilter;
    const dFrom = overrides?.dateFrom ?? alertDateFrom;
    const dTo = overrides?.dateTo ?? alertDateTo;
    const params =
      !incAck && !evFilter && !dFrom && !dTo
        ? undefined
        : {
            includeAcknowledged: incAck,
            eventType: evFilter || undefined,
            dateFrom: dFrom || undefined,
            dateTo: dTo || undefined,
          };
    const [secAlerts, secCounts, logs] = await Promise.all([
      fetchAdminSecurityAlerts(params).catch(() => []),
      fetchAdminSecurityAlertCounts().catch(() => null),
      fetchAuditLogs(1, 5).catch(() => null),
    ]);
    setSecurityAlerts(secAlerts);
    if (secCounts) setAlertCounts(secCounts);
    if (logs) {
      setAuditEvents(logs.items);
      setChainValid(logs.chain_valid);
    }
  }

  async function refreshActiveLocks() {
    const [activeLocks, resolvedHistory, secAlerts, secCounts, leakedPaperRows, violRows, logs] =
      await Promise.all([
        fetchLeakReports("ACTIVE_LOCK").catch(() => []),
        fetchLeakReports(undefined, true).catch(() => []),
        fetchAdminSecurityAlerts(buildAlertQueryParams()).catch(() => []),
        fetchAdminSecurityAlertCounts().catch(() => null),
        fetchLeakedPapers().catch(() => []),
        fetchSetterLimitViolations().catch(() => []),
        fetchAuditLogs(1, 5).catch(() => null),
      ]);
    setLeakReports(activeLocks);
    setResolvedLocks(resolvedHistory);
    setSecurityAlerts(secAlerts);
    if (secCounts) setAlertCounts(secCounts);
    setLeakedPapers(leakedPaperRows);
    setLimitViolations(violRows);
    if (logs) {
      setAuditEvents(logs.items);
      setChainValid(logs.chain_valid);
    }
  }

  async function handleRunViolationScan() {
    setScanningViolations(true);
    try {
      await triggerViolationScan();
      await refreshActiveLocks();
    } catch {
      // Ignore transient refresh failure inside summary trigger
    } finally {
      setScanningViolations(false);
    }
  }

  function getActiveTokenForPaper(paperPub: string | null): StepupIssueResponse | null {
    if (!paperPub) return null;
    const tok = stepupTokensByPaper[paperPub];
    if (!tok) return null;
    if (new Date(tok.expires_at).getTime() <= Date.now()) return null;
    return tok;
  }

  async function executeReplacementUnlock(report: LeakReportInfo, editToken: string) {
    const replacementId = (replacementByReport[report.public_id] ?? "").trim();
    const reason = (reasonByReport[report.public_id] ?? "").trim();
    setSubmittingReportId(report.public_id);
    setUnlockError(null);
    setUnlockFeedback(null);
    try {
      const res = await unlockLeakWithReplacement(report.public_id, replacementId, reason, editToken);
      setUnlockFeedback(
        `Unlocked with replacement. Regenerated ${res.regenerated_paper_public_ids.length} paper(s) and repackaged ${res.repackaged_package_public_ids.length} package(s). Fresh Phase 3C release is required.`
      );
      await refreshActiveLocks();
    } catch (err) {
      setUnlockError(err instanceof ApiError ? err.message : "Replacement unlock failed");
    } finally {
      setSubmittingReportId(null);
    }
  }

  async function executeFalseAlarmUnlock(report: LeakReportInfo, editToken: string) {
    const reason = (reasonByReport[report.public_id] ?? "").trim();
    setSubmittingReportId(report.public_id);
    setUnlockError(null);
    setUnlockFeedback(null);
    try {
      const res = await unlockLeakFalseAlarm(report.public_id, reason, editToken);
      setUnlockFeedback(
        `Unlocked as false alarm (${res.resolution_reason}). Fresh Phase 3C release is required before resuming delivery.`
      );
      await refreshActiveLocks();
    } catch (err) {
      setUnlockError(err instanceof ApiError ? err.message : "False-alarm unlock failed");
    } finally {
      setSubmittingReportId(null);
    }
  }

  async function handleReplacementUnlock(report: LeakReportInfo) {
    const replacementId = (replacementByReport[report.public_id] ?? "").trim();
    const reason = (reasonByReport[report.public_id] ?? "").trim();
    if (!replacementId) {
      setUnlockError("Provide the replacement question public ID before approving unlock.");
      return;
    }
    if (reason.length < 5) {
      setUnlockError("Provide a written unlock reason (at least 5 characters).");
      return;
    }
    const existing = getActiveTokenForPaper(report.paper_public_id);
    if (existing) {
      await executeReplacementUnlock(report, existing.edit_token);
    } else {
      setPendingUnlockAction({ kind: "replacement", report });
    }
  }

  async function handleFalseAlarmUnlock(report: LeakReportInfo) {
    const reason = (reasonByReport[report.public_id] ?? "").trim();
    if (reason.length < 5) {
      setUnlockError("Provide a written false-alarm reason (at least 5 characters).");
      return;
    }
    const existing = getActiveTokenForPaper(report.paper_public_id);
    if (existing) {
      await executeFalseAlarmUnlock(report, existing.edit_token);
    } else {
      setPendingUnlockAction({ kind: "false_alarm", report });
    }
  }

  async function executeBulkFalseAlarm(reportPublicIds: string[], reason: string, editToken: string) {
    setBulkBusy(true);
    setUnlockError(null);
    setUnlockFeedback(null);
    setBulkResult(null);
    try {
      const res = await bulkUnlockLeakFalseAlarm(reportPublicIds, reason, editToken);
      setBulkResult(res);
      setUnlockFeedback(
        `Bulk false-alarm unlock finished: ${res.succeeded_count} succeeded, ${res.failed_count} failed. Fresh Phase 3C release is required for unlocked papers.`
      );
      setSelectedBulkLockIds({});
      await refreshActiveLocks();
    } catch (err) {
      setUnlockError(err instanceof ApiError ? err.message : "Bulk false-alarm unlock failed");
    } finally {
      setBulkBusy(false);
    }
  }

  async function handleBulkFalseAlarm() {
    const selectedIds = leakReports
      .filter((r) => selectedBulkLockIds[r.public_id])
      .map((r) => r.public_id);
    if (selectedIds.length === 0) {
      setUnlockError("Select at least one active lock for bulk false-alarm unlock.");
      return;
    }
    const reason = bulkReason.trim();
    if (reason.length < 5) {
      setUnlockError("Provide a written bulk false-alarm reason (at least 5 characters).");
      return;
    }
    const distinctPapers = Array.from(
      new Set(
        leakReports
          .filter((r) => selectedBulkLockIds[r.public_id])
          .map((r) => r.paper_public_id)
          .filter((p): p is string => Boolean(p))
      )
    );
    const singlePaper = distinctPapers.length === 1 ? distinctPapers[0] : undefined;
    const existing = singlePaper ? getActiveTokenForPaper(singlePaper) : null;
    if (existing) {
      await executeBulkFalseAlarm(selectedIds, reason, existing.edit_token);
      return;
    }
    setPendingUnlockAction({
      kind: "bulk_false_alarm",
      reportPublicIds: selectedIds,
      reason,
      paperRef: singlePaper,
    });
  }

  async function handleAcknowledgeIds(alertIds: string[]) {
    if (alertIds.length === 0) {
      setAckError("This alert has no persistent identifier available to acknowledge.");
      return;
    }
    setAckBusy(true);
    setAckError(null);
    setAckFeedback(null);
    try {
      const res = await acknowledgeSecurityAlerts(alertIds, ackNote);
      setAckFeedback(
        `Acknowledged ${res.acknowledged_count} alert(s)${
          res.already_acknowledged_count > 0
            ? ` (${res.already_acknowledged_count} already acknowledged)`
            : ""
        }. Audit chain and locks remain unchanged.`
      );
      setSelectedAlertIds((prev) => {
        const next = { ...prev };
        for (const id of alertIds) delete next[id];
        return next;
      });
      await refreshAlertsOnly();
    } catch (err) {
      setAckError(err instanceof ApiError ? err.message : "Failed to acknowledge alerts");
    } finally {
      setAckBusy(false);
    }
  }

  const filteredAlerts = useMemo(() => {
    return securityAlerts.filter((al) => {
      if (!showAcknowledgedAlerts && al.acknowledged) return false;
      if (alertEventFilter && al.event_type !== alertEventFilter) return false;
      if (alertDateFrom) {
        const day = al.created_at.slice(0, 10);
        if (day < alertDateFrom) return false;
      }
      if (alertDateTo) {
        const day = al.created_at.slice(0, 10);
        if (day > alertDateTo) return false;
      }
      return true;
    });
  }, [securityAlerts, showAcknowledgedAlerts, alertEventFilter, alertDateFrom, alertDateTo]);

  const groupedAlerts = useMemo(() => groupAlertsByIncident(filteredAlerts), [filteredAlerts]);

  const totalAlertPages = Math.max(1, Math.ceil(groupedAlerts.length / 10));
  const clampedAlertPage = Math.min(alertPage, totalAlertPages);
  const visibleAlertGroups = useMemo(() => {
    if (alertViewAll) return groupedAlerts;
    const start = (clampedAlertPage - 1) * 10;
    return groupedAlerts.slice(start, start + 10);
  }, [groupedAlerts, alertViewAll, clampedAlertPage]);

  const eventTypeOptions = useMemo(() => {
    const set = new Set<string>(KNOWN_ALERT_EVENT_TYPES);
    for (const et of alertCounts?.event_types ?? []) set.add(et);
    for (const al of securityAlerts) set.add(al.event_type);
    return Array.from(set).sort();
  }, [alertCounts, securityAlerts]);

  const selectedUnackIds = useMemo(
    () =>
      Object.entries(selectedAlertIds)
        .filter(([, checked]) => checked)
        .map(([id]) => id),
    [selectedAlertIds]
  );

  const openViolations = useMemo(
    () => limitViolations.filter((v) => v.status === "OPEN"),
    [limitViolations]
  );
  const activeLeakedPapers = useMemo(
    () => leakedPapers.filter((lp) => lp.leak_status === "LEAK_LOCKED" || lp.is_paper_leaked),
    [leakedPapers]
  );

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Admin / Trustee Dashboard</h2>
          <p className="page-subtitle">
            Unified examination bank administration, paper generation, and Shamir 3-of-5 key authorization.
          </p>
        </div>
        <div className="actions-row">
          <Link to="/admin/questions" className="btn">
            Review Question Bank
          </Link>
          <Link to="/admin/manage" className="btn">
            Setters & Topics
          </Link>
          <Link to="/admin/papers" className="btn btn-primary">
            Generate Paper
          </Link>
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      {unlockError && (
        <div className="alert alert-error" role="alert">
          {unlockError}
        </div>
      )}

      {unlockFeedback && (
        <div className="alert alert-success" role="status">
          {unlockFeedback}
        </div>
      )}

      {pendingUnlockAction && (
        <AdminStepupModal
          open={true}
          title={
            pendingUnlockAction.kind === "replacement"
              ? "Admin Step-Up Required to Approve Unlock"
              : pendingUnlockAction.kind === "bulk_false_alarm"
                ? "Admin Step-Up Required for Bulk False-Alarm Unlock"
                : "Admin Step-Up Required for False-Alarm Unlock"
          }
          paperRef={
            pendingUnlockAction.kind === "bulk_false_alarm"
              ? undefined
              : pendingUnlockAction.report.paper_public_id ?? undefined
          }
          targetRef={
            pendingUnlockAction.kind === "bulk_false_alarm" ? "BULK_FALSE_ALARM" : undefined
          }
          scopeType={
            pendingUnlockAction.kind === "bulk_false_alarm" ? "BULK_FALSE_ALARM" : "PAPER"
          }
          onClose={() => setPendingUnlockAction(null)}
          onSuccess={(issued) => {
            const action = pendingUnlockAction;
            setPendingUnlockAction(null);
            if (action.kind === "bulk_false_alarm") {
              void executeBulkFalseAlarm(
                action.reportPublicIds,
                action.reason,
                issued.edit_token
              );
              return;
            }
            if (action.report.paper_public_id) {
              setStepupTokensByPaper((prev) => ({
                ...prev,
                [action.report.paper_public_id as string]: issued,
              }));
            }
            if (action.kind === "replacement") {
              void executeReplacementUnlock(action.report, issued.edit_token);
            } else {
              void executeFalseAlarmUnlock(action.report, issued.edit_token);
            }
          }}
        />
      )}

      <div className="panel security-zone" role="region" aria-label="Step-Up and Suspicious Edit Alerts">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">
              Security Alerts: Step-Up &amp; Anomaly Flags ({filteredAlerts.length})
            </h3>
            <p className="page-subtitle">
              STEPUP_FAILED, SUSPICIOUS_EDIT, and INVESTIGATION indicators require investigation and are not
              conclusive proof of compromise.{" "}
              <Link to="/admin/investigations">Open Leak Investigation Workspace</Link>
              {alertCounts && (
                <>
                  {" "}·{" "}
                  <span>
                    {alertCounts.unacknowledged_count} unacknowledged ·{" "}
                    {alertCounts.acknowledged_count} acknowledged
                  </span>
                </>
              )}
            </p>
          </div>
          <div className="actions-row" style={{ gap: "0.5rem", flexWrap: "wrap" }}>
            <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem" }}>
              <input
                type="checkbox"
                checked={showAcknowledgedAlerts}
                onChange={(e) => {
                  const checked = e.target.checked;
                  setShowAcknowledgedAlerts(checked);
                  setAlertPage(1);
                  void refreshAlertsOnly({ includeAcknowledged: checked });
                }}
              />
              Show acknowledged
            </label>
            <select
              className="input"
              aria-label="Filter alerts by event type"
              value={alertEventFilter}
              onChange={(e) => {
                const next = e.target.value;
                setAlertEventFilter(next);
                setAlertPage(1);
                void refreshAlertsOnly({ eventType: next });
              }}
            >
              <option value="">All event types</option>
              {eventTypeOptions.map((et) => (
                <option key={et} value={et}>
                  {et.replace(/_/g, " ")}
                </option>
              ))}
            </select>
            <input
              type="date"
              className="input"
              aria-label="Filter alerts from date"
              value={alertDateFrom}
              onChange={(e) => {
                const next = e.target.value;
                setAlertDateFrom(next);
                setAlertPage(1);
                void refreshAlertsOnly({ dateFrom: next });
              }}
            />
            <input
              type="date"
              className="input"
              aria-label="Filter alerts to date"
              value={alertDateTo}
              onChange={(e) => {
                const next = e.target.value;
                setAlertDateTo(next);
                setAlertPage(1);
                void refreshAlertsOnly({ dateTo: next });
              }}
            />
          </div>
        </div>

        {ackError && (
          <div className="alert alert-error" role="alert">
            {ackError}
          </div>
        )}
        {ackFeedback && (
          <div className="alert alert-success" role="status">
            {ackFeedback}
          </div>
        )}

        <div className="actions-row" style={{ gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.75rem" }}>
          <input
            type="text"
            className="input"
            aria-label="Alert acknowledgement note"
            placeholder="Optional acknowledgement note"
            value={ackNote}
            onChange={(e) => setAckNote(e.target.value)}
            style={{ minWidth: "240px" }}
          />
          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={ackBusy || selectedUnackIds.length === 0}
            onClick={() => void handleAcknowledgeIds(selectedUnackIds)}
          >
            {ackBusy
              ? "Acknowledging..."
              : `Acknowledge selected (${selectedUnackIds.length})`}
          </button>
          {groupedAlerts.length > 10 && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setAlertViewAll((v) => !v);
                setAlertPage(1);
              }}
            >
              {alertViewAll ? "Show 10 per page" : `View all (${groupedAlerts.length})`}
            </button>
          )}
          {!alertViewAll && groupedAlerts.length > 10 && (
            <>
              <button
                type="button"
                className="btn btn-sm"
                disabled={clampedAlertPage <= 1}
                onClick={() => setAlertPage((p) => Math.max(1, p - 1))}
              >
                Prev
              </button>
              <span className="page-subtitle">
                Page {clampedAlertPage} of {totalAlertPages}
              </span>
              <button
                type="button"
                className="btn btn-sm"
                disabled={clampedAlertPage >= totalAlertPages}
                onClick={() => setAlertPage((p) => Math.min(totalAlertPages, p + 1))}
              >
                Next
              </button>
            </>
          )}
        </div>

        {visibleAlertGroups.length === 0 ? (
          <p className="page-subtitle">
            {showAcknowledgedAlerts || alertEventFilter || alertDateFrom || alertDateTo
              ? "No security alerts match the current filters."
              : "No unacknowledged security alerts to display."}
          </p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Select</th>
                  <th>Event</th>
                  <th>Reason Code</th>
                  <th>User</th>
                  <th>Session ID</th>
                  <th>Source IP</th>
                  <th>Incident</th>
                  <th>Time</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {visibleAlertGroups.map((group) => {
                  if (group.items.length === 1) {
                    const al = group.latest;
                    const rowId = al.alert_id ?? `${al.event_type}-${al.created_at}`;
                    return (
                      <tr key={group.groupKey}>
                        <td>
                          {al.alert_id && !al.acknowledged ? (
                            <input
                              type="checkbox"
                              aria-label={`Select alert ${al.alert_id}`}
                              checked={Boolean(selectedAlertIds[al.alert_id])}
                              onChange={(e) => {
                                const aid = al.alert_id!;
                                setSelectedAlertIds((prev) => ({
                                  ...prev,
                                  [aid]: e.target.checked,
                                }));
                              }}
                            />
                          ) : (
                            "—"
                          )}
                        </td>
                        <td>
                          <span className="badge badge-rejected">{al.event_type}</span>
                        </td>
                        <td className="mono">{al.reason_code}</td>
                        <td>{al.actor_username}</td>
                        <td className="mono">{al.session_id ?? "—"}</td>
                        <td className="mono">{al.source_ip ?? "—"}</td>
                        <td>
                          <div className="actions-row">
                            {al.paper_public_id && (
                              <Link to={`/admin/batch-papers/${al.paper_public_id}`}>Open Paper</Link>
                            )}
                            {al.case_public_id && (
                              <Link to={`/admin/investigations/${al.case_public_id}`}>Open Case</Link>
                            )}
                            {!al.paper_public_id && !al.case_public_id && "—"}
                          </div>
                        </td>
                        <td>{new Date(al.created_at).toLocaleString()}</td>
                        <td>
                          {al.acknowledged ? (
                            <span className="badge badge-approved" title={al.acknowledgement_note ?? undefined}>
                              Acknowledged by {al.acknowledged_by ?? "admin"}
                              {al.acknowledgement_note ? `: ${al.acknowledgement_note}` : ""}
                            </span>
                          ) : al.alert_id ? (
                            <button
                              type="button"
                              className="btn btn-sm"
                              disabled={ackBusy}
                              aria-label={`Acknowledge alert ${rowId}`}
                              onClick={() => void handleAcknowledgeIds([al.alert_id!])}
                            >
                              Acknowledge
                            </button>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    );
                  }

                  const isExpanded = Boolean(expandedIncidents[group.groupKey]);
                  const summaryNames = Array.from(
                    new Set(group.items.map((item) => item.event_type))
                  ).join(", ");
                  const allGroupChecked =
                    group.unackAlertIds.length > 0 &&
                    group.unackAlertIds.every((id) => Boolean(selectedAlertIds[id]));
                  return (
                    <Fragment key={group.groupKey}>
                      <tr>
                        <td>
                          {group.unackAlertIds.length > 0 ? (
                            <input
                              type="checkbox"
                              aria-label={`Select incident group ${group.groupKey}`}
                              checked={allGroupChecked}
                              onChange={(e) => {
                                const checked = e.target.checked;
                                setSelectedAlertIds((prev) => {
                                  const next = { ...prev };
                                  for (const id of group.unackAlertIds) {
                                    next[id] = checked;
                                  }
                                  return next;
                                });
                              }}
                            />
                          ) : (
                            "—"
                          )}
                        </td>
                        <td>
                          <span className="badge badge-pending">
                            Incident ({group.items.length} events)
                          </span>{" "}
                          <span className="mono">{summaryNames}</span>
                        </td>
                        <td className="mono">{group.latest.reason_code}</td>
                        <td>{group.latest.actor_username}</td>
                        <td className="mono">{group.latest.session_id ?? "—"}</td>
                        <td className="mono">{group.latest.source_ip ?? "—"}</td>
                        <td>
                          <div className="actions-row">
                            {group.latest.paper_public_id && (
                              <Link to={`/admin/batch-papers/${group.latest.paper_public_id}`}>
                                Open Paper
                              </Link>
                            )}
                            {group.latest.case_public_id && (
                              <Link to={`/admin/investigations/${group.latest.case_public_id}`}>
                                Open Case
                              </Link>
                            )}
                          </div>
                        </td>
                        <td>{new Date(group.latest.created_at).toLocaleString()}</td>
                        <td>
                          <div className="actions-row" style={{ gap: "0.35rem", flexWrap: "wrap" }}>
                            <button
                              type="button"
                              className="btn btn-sm"
                              onClick={() =>
                                setExpandedIncidents((prev) => ({
                                  ...prev,
                                  [group.groupKey]: !prev[group.groupKey],
                                }))
                              }
                            >
                              {isExpanded
                                ? "Collapse"
                                : `Expand (${group.items.length})`}
                            </button>
                            {!group.allAcknowledged && group.unackAlertIds.length > 0 ? (
                              <button
                                type="button"
                                className="btn btn-sm btn-primary"
                                disabled={ackBusy}
                                onClick={() => void handleAcknowledgeIds(group.unackAlertIds)}
                              >
                                Acknowledge
                              </button>
                            ) : group.allAcknowledged ? (
                              <span className="badge badge-approved">
                                Acknowledged ({group.items.length})
                              </span>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                      {isExpanded &&
                        group.items.map((sub, subIdx) => (
                          <tr
                            key={`${group.groupKey}-sub-${sub.alert_id ?? subIdx}`}
                            style={{ background: "rgba(148, 163, 184, 0.06)" }}
                          >
                            <td />
                            <td>
                              ↳ <span className="badge badge-rejected">{sub.event_type}</span>
                            </td>
                            <td className="mono">{sub.reason_code}</td>
                            <td>{sub.actor_username}</td>
                            <td className="mono">{sub.session_id ?? "—"}</td>
                            <td className="mono">{sub.source_ip ?? "—"}</td>
                            <td className="mono">
                              {sub.target_type}: {sub.target_ref}
                            </td>
                            <td>{new Date(sub.created_at).toLocaleString()}</td>
                            <td>
                              {sub.acknowledged ? (
                                <span className="badge badge-approved">
                                  Acknowledged by {sub.acknowledged_by ?? "admin"}
                                </span>
                              ) : sub.alert_id ? (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  disabled={ackBusy}
                                  onClick={() => void handleAcknowledgeIds([sub.alert_id!])}
                                >
                                  Acknowledge
                                </button>
                              ) : (
                                "—"
                              )}
                            </td>
                          </tr>
                        ))}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div
        className="panel security-zone"
        role="region"
        aria-label="Setter-Limit Violations and Paper-Leaked Alerts"
      >
        <div className="panel-header">
          <div>
            <h3 className="panel-title">
              Setter-Limit Violations &amp; Paper-Leaked Alerts (Report-Only)
            </h3>
            <p className="page-subtitle">
              {openViolations.length === 0
                ? "No open violations"
                : `${openViolations.length} open violation(s) — QP LEAKED (SUSPECTED) is report-only: exam delivery continues uninterrupted.`}
            </p>
          </div>
          <div className="actions-row">
            <button
              type="button"
              className="btn btn-sm"
              disabled={scanningViolations}
              onClick={() => void handleRunViolationScan()}
            >
              {scanningViolations ? "Scanning..." : "Scan Papers"}
            </button>
            <Link to="/admin/violations" className="btn btn-sm btn-primary">
              Manage Violations
            </Link>
          </div>
        </div>

        <details open={openViolations.length > 0 || activeLeakedPapers.length > 0}>
          <summary style={{ cursor: "pointer", fontWeight: 600 }}>
            {openViolations.length === 0 && activeLeakedPapers.length === 0
              ? "No open violations (click to inspect details)"
              : `View violations & leaked-paper indicators (${openViolations.length} open violation(s), ${activeLeakedPapers.length} leaked paper(s))`}
          </summary>

          <div style={{ marginTop: "0.75rem" }}>
            {openViolations.length === 0 && activeLeakedPapers.length === 0 ? (
              <p className="page-subtitle">No open setter-limit violations or active paper-leaked records.</p>
            ) : (
              <>
                {openViolations.map((v) => (
                  <div key={v.public_id} className="card" style={{ marginBottom: "0.5rem" }}>
                    <div className="actions-row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
                      <div>
                        <strong className="mono">{v.unique_paper_key ?? v.paper_public_id}</strong>{" "}
                        <span className="badge badge-pending">
                          {v.paper_badge ?? "QP LEAKED (SUSPECTED)"}
                        </span>{" "}
                        <span className="badge badge-rejected">{v.violation_type}</span>{" "}
                        <span className="badge badge-neutral">
                          Setter: {v.setter_username} ({v.question_count}/{v.limit_value})
                        </span>
                      </div>
                      <div className="actions-row">
                        <Link to={`/admin/batch-papers/${v.paper_public_id}`} className="btn btn-sm">
                          Open Paper
                        </Link>
                        {v.investigation_case_public_id && (
                          <Link
                            to={`/admin/investigations/${v.investigation_case_public_id}`}
                            className="btn btn-sm"
                          >
                            Open Case
                          </Link>
                        )}
                      </div>
                    </div>
                  </div>
                ))}

                {activeLeakedPapers.slice(0, 5).map((lp) => (
                  <div key={lp.paper_public_id} className="card" style={{ marginBottom: "0.5rem" }}>
                    <div className="actions-row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
                      <div>
                        <strong className="mono">{lp.unique_paper_key}</strong>{" "}
                        <span className="badge badge-rejected">
                          {lp.is_paper_leaked ? "PAPER LEAKED" : lp.leak_status}
                        </span>{" "}
                        <span className="badge badge-neutral">
                          Setter: {lp.leaked_setter_username ?? "—"} · Reporter: {lp.reporter_username ?? "—"}
                        </span>{" "}
                        <span className="badge badge-pending">{lp.investigation_flag}</span>
                      </div>
                      <div className="actions-row">
                        <Link to={`/admin/batch-papers/${lp.paper_public_id}`} className="btn btn-sm">
                          Open Paper
                        </Link>
                        {lp.investigation_case_public_id && (
                          <Link
                            to={`/admin/investigations/${lp.investigation_case_public_id}`}
                            className="btn btn-sm"
                          >
                            Open Case
                          </Link>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </>
            )}
          </div>
        </details>
      </div>

      <div className="panel security-zone" role="region" aria-label="Active Leak-Response Locks">
        <details>
          <summary style={{ cursor: "pointer" }}>
            <h3 className="panel-title" style={{ display: "inline" }}>
              Leak-Response Lock Alert ({leakReports.length} active lock
              {leakReports.length === 1 ? "" : "s"})
            </h3>
          </summary>

          <p className="page-subtitle" style={{ marginTop: "0.5rem" }}>
            Affected paper(s) are locked, in-memory handles wiped, and unreleased packages revoked. Insert an
            approved replacement question referencing the leaked question or record a false-alarm unlock, then issue
            a fresh Phase 3C release.
          </p>

          {bulkResult && (
            <div className="card" style={{ marginBottom: "0.75rem" }}>
              <strong>
                Bulk False-Alarm Results ({bulkResult.succeeded_count}/{bulkResult.total_requested} succeeded):
              </strong>
              <ul>
                {bulkResult.results.map((item) => (
                  <li key={item.report_public_id} className="mono">
                    {item.report_public_id}:{" "}
                    {item.ok
                      ? `OK (${item.status ?? "RESOLVED_FALSE_ALARM"})`
                      : `FAILED (${item.error ?? "error"})`}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {leakReports.length === 0 ? (
            <p className="page-subtitle">No active leak-response locks.</p>
          ) : (
            <>
              <div
                className="card"
                style={{ marginBottom: "0.75rem", display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}
              >
                <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem" }}>
                  <input
                    type="checkbox"
                    aria-label="Select all active locks"
                    checked={
                      leakReports.length > 0 &&
                      leakReports.every((r) => Boolean(selectedBulkLockIds[r.public_id]))
                    }
                    onChange={(e) => {
                      const checked = e.target.checked;
                      const next: Record<string, boolean> = {};
                      if (checked) {
                        for (const r of leakReports) next[r.public_id] = true;
                      }
                      setSelectedBulkLockIds(next);
                    }}
                  />
                  Select all active locks ({leakReports.length})
                </label>
                <input
                  type="text"
                  className="input"
                  aria-label="Bulk false-alarm reason"
                  placeholder="Written bulk false-alarm reason (min 5 chars)"
                  value={bulkReason}
                  onChange={(e) => setBulkReason(e.target.value)}
                  style={{ minWidth: "260px" }}
                />
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={bulkBusy}
                  onClick={() => void handleBulkFalseAlarm()}
                >
                  {bulkBusy ? "Unlocking Selected..." : "Bulk False-Alarm Unlock"}
                </button>
              </div>

              <div style={{ display: "grid", gap: "0.75rem" }}>
                {leakReports.map((report) => {
                  const busy = submittingReportId === report.public_id || bulkBusy;
                  return (
                    <div
                      key={report.public_id}
                      className="card"
                      style={{ borderColor: "var(--danger, #dc2626)" }}
                    >
                      <div className="actions-row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
                        <div>
                          <input
                            type="checkbox"
                            aria-label={`Select lock ${report.public_id}`}
                            checked={Boolean(selectedBulkLockIds[report.public_id])}
                            onChange={(e) =>
                              setSelectedBulkLockIds((prev) => ({
                                ...prev,
                                [report.public_id]: e.target.checked,
                              }))
                            }
                            style={{ marginRight: "0.45rem" }}
                          />
                          <strong>Report {report.public_id}</strong>{" "}
                          <span className="badge badge-rejected">{report.source}</span>{" "}
                          {report.investigation_flag === "NEEDS_INVESTIGATION" && (
                            <span className="badge badge-pending">NEEDS_INVESTIGATION (not proven leak)</span>
                          )}
                        </div>
                        <span className="page-subtitle">{new Date(report.created_at).toLocaleString()}</span>
                      </div>
                      {report.paper_public_id && getActiveTokenForPaper(report.paper_public_id) && (
                        <div style={{ marginTop: "0.35rem" }}>
                          <EditTokenCountdown
                            expiresAt={getActiveTokenForPaper(report.paper_public_id)!.expires_at}
                            onExpired={() => {
                              setStepupTokensByPaper((prev) => {
                                const next = { ...prev };
                                delete next[report.paper_public_id as string];
                                return next;
                              });
                            }}
                          />
                        </div>
                      )}
                      <p style={{ marginTop: "0.35rem" }}>
                        <strong>Reporter:</strong> {report.reporter_username} · <strong>Question Ref:</strong>{" "}
                        <code>{report.question_public_id}</code> · <strong>Paper Ref:</strong>{" "}
                        <code>{report.paper_public_id ?? "N/A"}</code> · <strong>Reason:</strong> {report.reason}
                      </p>

                      <div className="actions-row" style={{ gap: "0.5rem", flexWrap: "wrap", marginTop: "0.5rem" }}>
                        <input
                          type="text"
                          className="input"
                          aria-label={`Replacement question reference for ${report.public_id}`}
                          placeholder="Replacement question public ID (e.g. q_...)"
                          value={replacementByReport[report.public_id] ?? ""}
                          onChange={(e) =>
                            setReplacementByReport((prev) => ({
                              ...prev,
                              [report.public_id]: e.target.value,
                            }))
                          }
                          style={{ minWidth: "240px" }}
                        />
                        <input
                          type="text"
                          className="input"
                          aria-label={`Unlock reason for ${report.public_id}`}
                          placeholder="Written unlock / false-alarm reason"
                          value={reasonByReport[report.public_id] ?? ""}
                          onChange={(e) =>
                            setReasonByReport((prev) => ({
                              ...prev,
                              [report.public_id]: e.target.value,
                            }))
                          }
                          style={{ minWidth: "240px" }}
                        />
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          disabled={busy}
                          onClick={() => void handleReplacementUnlock(report)}
                        >
                          Approve Unlock with Replacement
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={busy}
                          onClick={() => void handleFalseAlarmUnlock(report)}
                        >
                          Unlock (False Alarm)
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}

          <details style={{ marginTop: "0.85rem" }}>
            <summary style={{ cursor: "pointer", fontWeight: 600 }}>
              History ({resolvedLocks.length} resolved lock{resolvedLocks.length === 1 ? "" : "s"})
            </summary>
            <div style={{ marginTop: "0.5rem" }}>
              {resolvedLocks.length === 0 ? (
                <p className="page-subtitle">No resolved lock history yet.</p>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Report</th>
                        <th>Status</th>
                        <th>Paper</th>
                        <th>Resolved By</th>
                        <th>Reason</th>
                        <th>Resolved At</th>
                      </tr>
                    </thead>
                    <tbody>
                      {resolvedLocks.map((item) => (
                        <tr key={item.public_id}>
                          <td className="mono">{item.public_id}</td>
                          <td>
                            <span className="badge badge-approved">{item.status}</span>
                          </td>
                          <td className="mono">{item.paper_public_id ?? "—"}</td>
                          <td>{item.resolved_by_username ?? "—"}</td>
                          <td>{item.resolution_reason ?? "—"}</td>
                          <td>
                            {item.resolved_at
                              ? new Date(item.resolved_at).toLocaleString()
                              : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </details>
        </details>
      </div>

      <div className="card-grid">
        <div className="card">
          <div className="card-label">Total Questions</div>
          <div className="card-value">{loading ? "—" : metrics?.totalQuestions ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Pending Review</div>
          <div className="card-value">{loading ? "—" : metrics?.pendingCount ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Approved Pool</div>
          <div className="card-value">{loading ? "—" : metrics?.approvedCount ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Rejected</div>
          <div className="card-value">{loading ? "—" : metrics?.rejectedCount ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Generated Papers</div>
          <div className="card-value">{loading ? "—" : metrics?.paperCount ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Paper Batches</div>
          <div className="card-value">{loading ? "—" : batches.length}</div>
        </div>
      </div>

      {/* Visually separated Sensitive Key Authorization Status */}
      <div className="panel security-zone">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Sensitive Key Authorization & Release Status</h3>
            <p className="page-subtitle">
              Shamir Secret Sharing ({roster?.threshold ?? 3}-of-{roster?.total_shares ?? 5} threshold required;
              no single Admin can reconstruct the master key independently)
            </p>
          </div>
          <Link to="/admin/release" className="btn btn-primary btn-sm">
            Open Key Release Console
          </Link>
        </div>

        {loading ? (
          <p>Loading cryptographic authorization state...</p>
        ) : (
          <>
            <p>
              <strong>Ceremony Status:</strong>{" "}
              <span className={roster?.initialized ? "badge badge-approved" : "badge badge-rejected"}>
                {roster?.initialized ? "3-OF-5 ACTIVE" : "NOT INITIALIZED"}
              </span>{" "}
              | <strong>Authorized Custodians:</strong>{" "}
              {roster?.custodians.map((c) => c.username).join(", ") || "None"}
            </p>
            {sessions.length === 0 ? (
              <p>No active or historical key release sessions yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Centre</th>
                      <th>Paper</th>
                      <th>Shares Collected</th>
                      <th>Threshold Status</th>
                      <th>Session State</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sessions.map((s) => (
                      <tr key={s.session_uid}>
                        <td className="mono">{s.centre_code}</td>
                        <td className="mono">Paper #{s.paper_id}</td>
                        <td className="mono">
                          {s.shares_collected} / {s.total_custodians}
                        </td>
                        <td>
                          <span
                            className={
                              s.threshold_reached ? "badge badge-approved" : "badge badge-pending"
                            }
                          >
                            {s.threshold_reached ? "3-OF-5 THRESHOLD REACHED" : "AWAITING SHARES"}
                          </span>
                        </td>
                        <td>
                          <span className="badge badge-neutral">{s.status}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Pending Review Queue</h3>
          <Link to="/admin/questions">Open Question Bank</Link>
        </div>
        {loading ? (
          <p>Loading pending queue...</p>
        ) : pendingQuestions.length === 0 ? (
          <p>No pending questions awaiting review.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Setter</th>
                  <th>Topic</th>
                  <th>Question</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {pendingQuestions.map((q) => (
                  <tr key={q.id}>
                    <td>{q.setter_username}</td>
                    <td>{q.topic_name}</td>
                    <td>{q.text}</td>
                    <td>
                      <StatusBadge status={q.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Recent Examination Papers</h3>
          <Link to="/admin/papers">Open Paper Generator</Link>
        </div>
        {loading ? (
          <p>Loading papers...</p>
        ) : papers.length === 0 ? (
          <p>No examination papers generated yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Paper</th>
                  <th>Seed</th>
                  <th>SHA-256 Fingerprint</th>
                  <th>Created</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {papers.map((p) => (
                  <tr key={p.id}>
                    <td className="mono">#{p.id}</td>
                    <td className="mono">{p.random_seed}</td>
                    <td className="mono">{p.fingerprint_sha256.slice(0, 24)}...</td>
                    <td>{new Date(p.created_at).toLocaleString()}</td>
                    <td>
                      <Link to={`/admin/papers/${p.id}`} className="btn btn-sm">
                        Inspect & Verify
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Recent Security Audit Events</h3>
          <div className="actions-row">
            <span className={chainValid ? "badge badge-approved" : "badge badge-rejected"}>
              {chainValid ? "AUDIT CHAIN VERIFIED" : "AUDIT CHAIN BROKEN"}
            </span>
            <Link to="/admin/audit">View All Logs</Link>
          </div>
        </div>
        {loading ? (
          <p>Loading audit events...</p>
        ) : auditEvents.length === 0 ? (
          <p>No audit events recorded yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Event</th>
                  <th>Actor</th>
                  <th>Target</th>
                  <th>Timestamp (UTC)</th>
                </tr>
              </thead>
              <tbody>
                {auditEvents.map((ev, idx) => (
                  <tr key={`${ev.event_hash}-${idx}`}>
                    <td className="mono">{ev.event_type}</td>
                    <td>{ev.actor_username}</td>
                    <td className="mono">
                      {ev.target_type}: {ev.target_ref}
                    </td>
                    <td className="mono">{ev.created_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
