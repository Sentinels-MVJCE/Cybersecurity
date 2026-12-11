import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { AdminDashboardPage } from "../pages/AdminDashboardPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderDashboard() {
  return render(
    <MemoryRouter initialEntries={["/admin"]}>
      <AuthProvider>
        <Routes>
          <Route path="/admin" element={<AdminDashboardPage />} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>
  );
}

describe("Admin Dashboard Alert Cleanup, Grouping, Bulk False-Alarm & Empty States", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("groups same-incident alerts, toggles acknowledged alerts, paginates 10/page, and handles bulk false-alarm + history", async () => {
    const user = userEvent.setup();

    let ackedIncident = false;
    let bulkUnlocked = false;

    const incidentAlerts = [
      {
        alert_id: "h-1",
        event_type: "INVESTIGATION_CASE_OPENED",
        reason_code: "SHARE_CLICK",
        actor_username: "admin",
        session_id: "sess-1",
        source_ip: "127.0.0.1",
        device_fingerprint: null,
        target_type: "INVESTIGATION_CASE",
        target_ref: "case-1",
        paper_public_id: "paper-1",
        case_public_id: "case-1",
        report_public_id: "rep-1",
        incident_key: "report:rep-1:paper:paper-1",
        investigation_flag: "NEEDS_INVESTIGATION",
        created_at: "2026-12-11T05:00:04Z",
        acknowledged: false,
      },
      {
        alert_id: "h-2",
        event_type: "LEAK_REPORTED",
        reason_code: "SHARE_CLICK",
        actor_username: "admin",
        session_id: "sess-1",
        source_ip: "127.0.0.1",
        device_fingerprint: null,
        target_type: "LEAK_REPORT",
        target_ref: "rep-1",
        paper_public_id: "paper-1",
        case_public_id: "case-1",
        report_public_id: "rep-1",
        incident_key: "report:rep-1:paper:paper-1",
        investigation_flag: "NEEDS_INVESTIGATION",
        created_at: "2026-12-11T05:00:03Z",
        acknowledged: false,
      },
      {
        alert_id: "h-3",
        event_type: "SETTER_QUESTIONS_LOCKED",
        reason_code: "SETTER_LOCK",
        actor_username: "admin",
        session_id: "sess-1",
        source_ip: "127.0.0.1",
        device_fingerprint: null,
        target_type: "USER",
        target_ref: "setter1",
        paper_public_id: "paper-1",
        case_public_id: "case-1",
        report_public_id: "rep-1",
        incident_key: "report:rep-1:paper:paper-1",
        investigation_flag: "NEEDS_INVESTIGATION",
        created_at: "2026-12-11T05:00:02Z",
        acknowledged: false,
      },
      {
        alert_id: "h-4",
        event_type: "PAPER_LOCKED",
        reason_code: "PAPER_LOCKED",
        actor_username: "admin",
        session_id: "sess-1",
        source_ip: "127.0.0.1",
        device_fingerprint: null,
        target_type: "PAPER",
        target_ref: "paper-1",
        paper_public_id: "paper-1",
        case_public_id: "case-1",
        report_public_id: "rep-1",
        incident_key: "report:rep-1:paper:paper-1",
        investigation_flag: "NEEDS_INVESTIGATION",
        created_at: "2026-12-11T05:00:01Z",
        acknowledged: false,
      },
    ];

    const extraAlerts = Array.from({ length: 11 }, (_, idx) => ({
      alert_id: `step-${idx}`,
      event_type: "STEPUP_FAILED",
      reason_code: "TOTP_NOT_ENROLLED",
      actor_username: "admin",
      session_id: `sess-${idx}`,
      source_ip: "127.0.0.1",
      device_fingerprint: null,
      target_type: "PAPER",
      target_ref: "paper-1",
      paper_public_id: "paper-1",
      case_public_id: null,
      report_public_id: null,
      incident_key: `alert:step-${idx}`,
      investigation_flag: "NEEDS_INVESTIGATION",
      created_at: `2026-12-11T04:${String(10 + idx).padStart(2, "0")}:00Z`,
      acknowledged: false,
    }));

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          username: "admin",
          role: "ADMIN",
          is_active: true,
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url.startsWith("/api/admin/questions")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 5, total_pages: 1 });
      }
      if (url === "/api/admin/papers" || url === "/api/admin/batches" || url === "/api/admin/key-release/sessions") {
        return jsonResponse([]);
      }
      if (url === "/api/admin/key-release/roster") {
        return jsonResponse({
          initialized: true,
          threshold: 3,
          total_shares: 5,
          master_public_key_hex: "aa",
          custodians: [],
        });
      }
      if (url.startsWith("/api/admin/audit-logs")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 5, total_pages: 1, chain_valid: true });
      }
      if (url === "/api/admin/violations" || url === "/api/admin/leak-reports/leaked-papers") {
        return jsonResponse([]);
      }
      if (url === "/api/admin/security-alerts/counts") {
        return jsonResponse({
          unacknowledged_count: ackedIncident ? 11 : 15,
          acknowledged_count: ackedIncident ? 4 : 0,
          total_count: 15,
          event_types: [
            "INVESTIGATION_CASE_OPENED",
            "LEAK_REPORTED",
            "PAPER_LOCKED",
            "SETTER_QUESTIONS_LOCKED",
            "STEPUP_FAILED",
          ],
        });
      }
      if (url.startsWith("/api/admin/security-alerts/acknowledge") && init?.method === "POST") {
        ackedIncident = true;
        return jsonResponse({
          acknowledged_count: 4,
          already_acknowledged_count: 0,
          results: [],
        });
      }
      if (url.startsWith("/api/admin/security-alerts")) {
        const incAck = url.includes("include_acknowledged=true");
        const all = [
          ...incidentAlerts.map((a) => ({
            ...a,
            acknowledged: ackedIncident,
            acknowledged_by: ackedIncident ? "admin" : null,
            acknowledged_at: ackedIncident ? "2026-12-11T05:10:00Z" : null,
            acknowledgement_note: ackedIncident ? "Test click triaged" : null,
          })),
          ...extraAlerts,
        ];
        return jsonResponse(incAck ? all : all.filter((a) => !a.acknowledged));
      }
      if (url === "/api/admin/leak-reports?status=ACTIVE_LOCK") {
        return jsonResponse(
          bulkUnlocked
            ? []
            : [
                {
                  public_id: "rep-1",
                  source: "SHARE_CLICK",
                  reporter_username: "admin",
                  question_public_id: "q-1",
                  paper_public_id: "paper-1",
                  session_public_id: null,
                  client_request_id: "req-1",
                  reason: "Demo share 1",
                  investigation_flag: "NEEDS_INVESTIGATION",
                  status: "ACTIVE_LOCK",
                  replacement_question_public_id: null,
                  resolved_by_username: null,
                  resolution_reason: null,
                  resolved_at: null,
                  created_at: "2026-12-11T05:00:00Z",
                  idempotent_replay: false,
                  locked_papers_count: 1,
                  revoked_packages_count: 0,
                  invalidated_releases_count: 0,
                },
                {
                  public_id: "rep-2",
                  source: "SHARE_CLICK",
                  reporter_username: "admin",
                  question_public_id: "q-2",
                  paper_public_id: "paper-1",
                  session_public_id: null,
                  client_request_id: "req-2",
                  reason: "Demo share 2",
                  investigation_flag: "NEEDS_INVESTIGATION",
                  status: "ACTIVE_LOCK",
                  replacement_question_public_id: null,
                  resolved_by_username: null,
                  resolution_reason: null,
                  resolved_at: null,
                  created_at: "2026-12-11T05:01:00Z",
                  idempotent_replay: false,
                  locked_papers_count: 1,
                  revoked_packages_count: 0,
                  invalidated_releases_count: 0,
                },
              ]
        );
      }
      if (url === "/api/admin/leak-reports?resolved_only=true") {
        return jsonResponse(
          bulkUnlocked
            ? [
                {
                  public_id: "rep-1",
                  source: "SHARE_CLICK",
                  reporter_username: "admin",
                  question_public_id: "q-1",
                  paper_public_id: "paper-1",
                  session_public_id: null,
                  client_request_id: "req-1",
                  reason: "Demo share 1",
                  investigation_flag: "NEEDS_INVESTIGATION",
                  status: "RESOLVED_FALSE_ALARM",
                  replacement_question_public_id: null,
                  resolved_by_username: "admin",
                  resolution_reason: "Cleared test locks",
                  resolved_at: "2026-12-11T05:12:00Z",
                  created_at: "2026-12-11T05:00:00Z",
                  idempotent_replay: false,
                  locked_papers_count: 0,
                  revoked_packages_count: 0,
                  invalidated_releases_count: 0,
                },
              ]
            : []
        );
      }
      if (url === "/api/admin/stepup/issue" && init?.method === "POST") {
        return jsonResponse({
          edit_token: "tok-bulk-1",
          expires_at: "2099-01-01T00:00:00Z",
          ttl_seconds: 600,
          scope_type: "BULK_FALSE_ALARM",
          paper_public_id: null,
          target_ref: "BULK_FALSE_ALARM",
          session_id: "sess-1",
        });
      }
      if (url === "/api/admin/leak-reports/bulk-false-alarm" && init?.method === "POST") {
        bulkUnlocked = true;
        return jsonResponse({
          total_requested: 2,
          succeeded_count: 2,
          failed_count: 0,
          reason: "Cleared test locks",
          results: [
            {
              report_public_id: "rep-1",
              ok: true,
              status: "RESOLVED_FALSE_ALARM",
              regenerated_paper_public_ids: ["paper-1"],
              repackaged_package_public_ids: [],
              requires_fresh_phase3c_release: true,
              error: null,
            },
            {
              report_public_id: "rep-2",
              ok: true,
              status: "RESOLVED_FALSE_ALARM",
              regenerated_paper_public_ids: ["paper-1"],
              repackaged_package_public_ids: [],
              requires_fresh_phase3c_release: true,
              error: null,
            },
          ],
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderDashboard();

    // Setter-Limit Violations panel collapses and displays "No open violations"
    await waitFor(() => {
      expect(screen.getByText("No open violations")).toBeInTheDocument();
    });

    // Grouped incident row renders as 1 row with Expand (4) and 10 per page + View all (12)
    expect(screen.getByText("Incident (4 events)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Expand (4)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /View all \(12\)/i })).toBeInTheDocument();

    // Expand incident row shows individual sub-events
    await user.click(screen.getByRole("button", { name: "Expand (4)" }));
    expect(screen.getAllByText("PAPER_LOCKED").length).toBeGreaterThanOrEqual(1);

    // Acknowledge the incident group
    await user.type(screen.getByLabelText("Alert acknowledgement note"), "Test click triaged");
    await user.click(screen.getAllByRole("button", { name: "Acknowledge" })[0]);
    await waitFor(() => {
      expect(screen.queryByText("Incident (4 events)")).not.toBeInTheDocument();
    });

    // Toggle Show acknowledged reveals it again
    await user.click(screen.getByLabelText(/Show acknowledged/i));
    await waitFor(() => {
      expect(screen.getByText("Incident (4 events)")).toBeInTheDocument();
    });

    // Leak-Response Lock panel starts collapsed (<details> not open) with active count
    const lockSummary = screen.getByText(/Leak-Response Lock Alert \(2 active locks\)/i);
    const lockDetails = lockSummary.closest("details")!;
    expect(lockDetails).not.toHaveAttribute("open");

    // Expand lock panel, select all active locks, enter reason, run bulk false-alarm unlock
    await user.click(lockSummary);
    await user.click(screen.getByLabelText("Select all active locks"));
    await user.type(screen.getByLabelText("Bulk false-alarm reason"), "Cleared test locks");
    await user.click(screen.getByRole("button", { name: "Bulk False-Alarm Unlock" }));

    await user.type(screen.getByLabelText("Admin Password"), "AdminPass123!");
    await user.type(screen.getByLabelText("6-Digit TOTP Code"), "123456");
    await user.click(screen.getByRole("button", { name: "Verify & Issue Edit Token" }));

    await waitFor(() => {
      expect(screen.getByText(/Bulk False-Alarm Results \(2\/2 succeeded\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText("No active leak-response locks.")).toBeInTheDocument();
    expect(screen.getByText(/History \(1 resolved lock\)/i)).toBeInTheDocument();
  });
});
