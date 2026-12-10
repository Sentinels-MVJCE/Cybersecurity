import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderWithRouter(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe("Task 6 Compromised Question Blocking & Quarantine UI", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders Admin Compromised Questions dashboard with metrics, limitation notice, and registry", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          username: "admin",
          role: "ADMIN",
          is_active: true,
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url === "/api/admin/compromised-questions/overview") {
        return jsonResponse({
          suspected_count: 1,
          quarantined_count: 2,
          permanently_blocked_count: 1,
          replaced_count: 0,
          pending_replacements_count: 1,
          flagged_duplicates_count: 1,
          affected_papers_count: 3,
        });
      }
      if (url.startsWith("/api/admin/compromised-questions")) {
        return jsonResponse([
          {
            question_public_id: "q-comp-001",
            topic_id: 1,
            topic_name: "Cryptography",
            difficulty: "MEDIUM",
            setter_username: "setter1",
            latest_version_number: 2,
            version_fingerprint_status: "AVAILABLE",
            investigation_public_id: "case-001",
            investigation_reference: "CASE-998877",
            question_status: "LEAKED",
            security_status: "QUARANTINED",
            quarantined_at: "2026-12-10T15:00:00Z",
            approving_admin_username: "admin",
            quarantine_reason: "Verified online copy",
            permanently_blocked_at: null,
            permanently_blocked_by_username: null,
            replacement_status: "PENDING_REVIEW",
            pending_replacements_count: 1,
            affected_papers_count: 2,
            duplicate_flag_status: "NONE",
          },
        ]);
      }
      if (url === "/api/admin/topics") return jsonResponse([]);
      return jsonResponse({ detail: `Unhandled ${url}` }, 404);
    });

    vi.stubGlobal("fetch", fetchMock);
    renderWithRouter("/admin/compromised-questions");

    expect(await screen.findByText(/Compromised Questions & Quarantine/i)).toBeInTheDocument();
    expect(
      screen.getByText(/cannot recall or erase copies that were already downloaded, photographed, or shared/i)
    ).toBeInTheDocument();
    expect(await screen.findByText("q-comp-001")).toBeInTheDocument();
    expect(screen.getByText("CASE-998877")).toBeInTheDocument();
    expect(screen.getAllByText("QUARANTINED").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("link", { name: "Compromised Questions" })).toBeInTheDocument();
  });

  it("renders CompromisedQuestionDetailPage with affected papers, disabled approve while duplicate flagged, and step-up approval", async () => {
    const user = userEvent.setup();
    let flagStatus = "FLAGGED";
    let repStatus = "PENDING";
    let secStatus = "QUARANTINED";

    const buildDetail = () => ({
      question_public_id: "q-comp-001",
      topic_id: 1,
      topic_name: "Cryptography",
      difficulty: "MEDIUM",
      setter_username: "setter1",
      latest_version_number: 1,
      version_fingerprint_status: "AVAILABLE",
      investigation_public_id: "case-001",
      investigation_reference: "CASE-998877",
      question_status: "LEAKED",
      security_status: secStatus,
      quarantined_at: "2026-12-10T15:00:00Z",
      approving_admin_username: "admin",
      quarantine_reason: "Confirmed compromise",
      permanently_blocked_at: null,
      permanently_blocked_by_username: null,
      replacement_status: repStatus === "APPROVED" ? "APPROVED" : "PENDING_REVIEW",
      pending_replacements_count: repStatus === "PENDING" ? 1 : 0,
      affected_papers_count: 1,
      duplicate_flag_status: "NONE",
      provenance: {
        question_public_id: "q-comp-001",
        status: "LEAKED",
        topic_name: "Cryptography",
        difficulty: "MEDIUM",
        creator: {
          activity_type: "CREATOR",
          username: "setter1",
          created_via: "SETTER",
          acting_session_id: "s1",
          source_ip: "127.0.0.1",
          device_fingerprint: null,
          timestamp: "2026-12-10T10:00:00Z",
          status: "AVAILABLE",
        },
        last_editor: {
          activity_type: "LAST_EDITOR",
          username: "NOT AVAILABLE",
          created_via: null,
          acting_session_id: null,
          source_ip: null,
          device_fingerprint: null,
          timestamp: null,
          status: "NOT AVAILABLE",
        },
        approver: {
          activity_type: "APPROVER",
          username: "admin",
          created_via: null,
          acting_session_id: null,
          source_ip: null,
          device_fingerprint: null,
          timestamp: "2026-12-10T11:00:00Z",
          status: "AVAILABLE",
        },
        version_history: [],
        papers: [],
        centre_assignments: [],
        packages_and_distributions: [],
        candidate_recipients: [],
        share_tripwire_reports: [],
        related_audit_events: [],
      },
      investigations: [
        {
          public_id: "case-001",
          case_reference: "CASE-998877",
          status: "SUSPECTED_SOURCE_IDENTIFIED",
          created_at: "2026-12-10T12:00:00Z",
        },
      ],
      evidence_references: [],
      affected_papers: [
        {
          public_id: "ap-1",
          paper_id: 10,
          paper_public_id: "paper-aff-1",
          question_version_number: 1,
          paper_state_snapshot: "PACKAGED",
          paper_leak_status: "LEAK_LOCKED",
          package_revoked_count: 1,
          package_statuses: ["REVOKED"],
          release_statuses: ["REVOKED"],
          identified_at: "2026-12-10T15:00:00Z",
        },
      ],
      status_history: [
        {
          public_id: "h-1",
          previous_status: "ACTIVE",
          new_status: "QUARANTINED",
          actor_username: "admin",
          investigation_public_id: "case-001",
          investigation_reference: "CASE-998877",
          paper_public_id: "paper-aff-1",
          reason: "Confirmed compromise",
          created_at: "2026-12-10T15:00:00Z",
        },
      ],
      replacements: [
        {
          public_id: "rep-q-001",
          status: repStatus,
          security_status: "ACTIVE",
          setter_username: "setter1",
          topic_name: "Cryptography",
          difficulty: "MEDIUM",
          duplicate_flag_status: flagStatus,
          duplicate_flag_details: null,
          reviewer_username: null,
          reviewed_at: null,
          replacement_approval_reason:
            repStatus === "APPROVED" ? "Approved replacement" : null,
          rejection_reason: null,
          created_at: "2026-12-10T16:00:00Z",
        },
      ],
      related_audit_events: [],
      quarantine_limitation_notice:
        "Quarantine prevents future paper generation and unreleased centre use only.",
    });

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
      if (url === "/api/admin/compromised-questions/q-comp-001") {
        return jsonResponse(buildDetail());
      }
      if (url === "/api/admin/stepup/issue" && init?.method === "POST") {
        return jsonResponse({
          edit_token: "step-rep-tok",
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          ttl_seconds: 600,
          scope_type: "INVESTIGATION",
          paper_public_id: null,
          target_ref: "rep-q-001",
          session_id: "sess-a1",
        });
      }
      if (
        url === "/api/admin/compromised-questions/replacements/rep-q-001/clear-duplicate-flag" &&
        init?.method === "POST"
      ) {
        flagStatus = "CLEARED";
        return jsonResponse({
          replacement_public_id: "rep-q-001",
          duplicate_flag_status: "CLEARED",
          clear_reason: "Distinct wording reviewed",
        });
      }
      if (
        url === "/api/admin/compromised-questions/replacements/rep-q-001/approve" &&
        init?.method === "POST"
      ) {
        repStatus = "APPROVED";
        secStatus = "PERMANENTLY_BLOCKED";
        return jsonResponse({
          replacement_public_id: "rep-q-001",
          replacement_status: "APPROVED",
          original_security_status: "PERMANENTLY_BLOCKED",
        });
      }
      return jsonResponse({ detail: `Unhandled ${url}` }, 404);
    });

    vi.stubGlobal("fetch", fetchMock);
    renderWithRouter("/admin/compromised-questions/q-comp-001");

    expect(await screen.findByText(/Affected Papers & Package Status/i)).toBeInTheDocument();
    expect(screen.getByText("paper-aff-1")).toBeInTheDocument();
    expect(screen.getAllByText("REVOKED").length).toBeGreaterThanOrEqual(1);

    // Approve button must be disabled while duplicate flag is FLAGGED
    const approveBtn = screen.getByRole("button", { name: /Step-Up & Approve/i });
    expect(approveBtn).toBeDisabled();

    // Enter review reason and trigger Clear Flag -> opens Step-Up modal
    const repReason = screen.getByPlaceholderText(/Written review reason/i);
    await user.type(repReason, "Verified distinct domain and phrasing");
    await user.click(screen.getByRole("button", { name: /Step-Up & Clear Flag/i }));

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Admin Password/i), "admin-pw");
    await user.type(screen.getByLabelText(/6-Digit TOTP Code/i), "654321");
    await user.click(screen.getByRole("button", { name: /Verify & Issue Edit Token/i }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: /Clear Duplicate Flag/i }));
    expect(await screen.findByText(/Derivative flag cleared/i)).toBeInTheDocument();

    // Now Approve button is enabled!
    const enabledApprove = screen.getByRole("button", { name: /Approve Replacement/i });
    expect(enabledApprove).not.toBeDisabled();
    await user.type(screen.getByPlaceholderText(/Written review reason/i), "Approve clean replacement");
    await user.click(enabledApprove);

    expect(
      await screen.findByText(/Replacement approved; original question moved to PERMANENTLY_BLOCKED/i)
    ).toBeInTheDocument();
  });

  it("displays Setter safe status badge & restriction message only and hides Admin Compromised nav", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          username: "setter1",
          role: "SETTER",
          is_active: true,
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url.startsWith("/api/questions/mine")) {
        return jsonResponse({
          items: [
            {
              public_id: "q-comp-s1",
              topic_id: 1,
              topic_name: "Cryptography",
              difficulty: "MEDIUM",
              text: "Protected setter question text",
              option_a: "A",
              option_b: "B",
              option_c: "C",
              option_d: "D",
              correct_option: "A",
              status: "LEAKED",
              rejection_reason: null,
              security_status: "QUARANTINED",
              security_restriction_message:
                "This question is unavailable for examination generation due to a security restriction. Contact Admin if you believe this is an error.",
              created_at: "2026-12-10T10:00:00Z",
              updated_at: "2026-12-10T10:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
        });
      }
      if (url.startsWith("/api/leak-reports")) return jsonResponse([]);
      return jsonResponse({ detail: `Blocked ${url}` }, 403);
    });

    vi.stubGlobal("fetch", fetchMock);
    renderWithRouter("/setter");

    expect(await screen.findByText("QUARANTINED")).toBeInTheDocument();
    expect(
      screen.getByText(
        /This question is unavailable for examination generation due to a security restriction/i
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Compromised Questions" })).not.toBeInTheDocument();
  });
});
