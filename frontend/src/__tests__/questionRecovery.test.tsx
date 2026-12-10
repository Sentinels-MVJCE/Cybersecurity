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

describe("Task 7 Replacement Question & Examination Recovery UI", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders Admin Recovery Workflow dashboard with overview cards and cases table", async () => {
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
      if (url === "/api/admin/recovery-cases/overview") {
        return jsonResponse({
          total: 2,
          recovery_required: 1,
          awaiting_replacement: 0,
          pending_approval: 1,
          rejected_replacements: 0,
          awaiting_regeneration: 0,
          regeneration_failures: 0,
          awaiting_packaging: 0,
          ready_for_release: 0,
          recovered: 0,
        });
      }
      if (url.startsWith("/api/admin/recovery-cases")) {
        return jsonResponse([
          {
            public_id: "rec-case-001",
            case_reference: "REC-2026-0001",
            investigation_public_id: "inv-001",
            investigation_reference: "CASE-2026-0001",
            compromised_question_public_id: "q-comp-111",
            compromised_question_version: 1,
            compromised_question_security_status: "QUARANTINED",
            topic_id: 1,
            topic_name: "Cryptography",
            difficulty: "MEDIUM",
            original_setter_username: "setter1",
            affected_paper_public_id: "paper-001",
            affected_paper_version: 1,
            regenerated_paper_public_id: null,
            regenerated_paper_version: null,
            approved_replacement_public_id: null,
            assigned_admin_username: "admin",
            recovery_status: "RECOVERY_REQUIRED",
            active_exam_policy: "MANUAL_ADMIN_DECISION",
            policy_reason: null,
            validation_passed: null,
            failure_reason: null,
            affected_assignments_count: 1,
            package_statuses: ["REVOKED"],
            latest_release_public_id: null,
            created_at: "2026-12-10T10:05:00Z",
            updated_at: "2026-12-10T10:05:00Z",
            recovered_at: null,
          },
        ]);
      }
      return jsonResponse({ detail: `Unhandled ${url}` }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/recovery-cases");

    expect(
      await screen.findByRole("heading", { name: "Examination Recovery Workflow" })
    ).toBeInTheDocument();
    expect(await screen.findByText("REC-2026-0001")).toBeInTheDocument();
    expect(screen.getAllByText(/Recovery Required/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/LEAK_LOCKED until a fresh Phase 3C release/i)).toBeInTheDocument();
  });

  it("executes Admin step-up replacement approval, paper regeneration, and packaging on Recovery Detail page", async () => {
    const user = userEvent.setup();
    let approved = false;
    let regenerated = false;
    let packaged = false;

    const buildDetail = () => ({
      public_id: "rec-case-001",
      case_reference: "REC-2026-0001",
      investigation_public_id: "inv-001",
      investigation_reference: "CASE-2026-0001",
      compromised_question_public_id: "q-comp-111",
      compromised_question_version: 1,
      compromised_question_security_status: approved ? "PERMANENTLY_BLOCKED" : "QUARANTINED",
      topic_id: 1,
      topic_name: "Cryptography",
      difficulty: "MEDIUM",
      original_setter_username: "setter1",
      affected_paper_public_id: "paper-001",
      affected_paper_version: 1,
      regenerated_paper_public_id: regenerated ? "paper-002" : null,
      regenerated_paper_version: regenerated ? 2 : null,
      approved_replacement_public_id: approved ? "q-rep-222" : null,
      assigned_admin_username: "admin",
      recovery_status: packaged
        ? "READY_FOR_RELEASE"
        : regenerated
          ? "VALIDATED_AWAITING_PACKAGING"
          : approved
            ? "APPROVED_AWAITING_REGENERATION"
            : "PENDING_APPROVAL",
      active_exam_policy: packaged ? "RESTART_REQUIRED" : "MANUAL_ADMIN_DECISION",
      policy_reason: packaged ? "Restart candidate sessions cleanly" : null,
      validation_passed: regenerated ? true : null,
      failure_reason: null,
      affected_assignments_count: 1,
      package_statuses: packaged ? ["GENERATED"] : ["REVOKED"],
      latest_release_public_id: null,
      created_at: "2026-12-10T10:05:00Z",
      updated_at: "2026-12-10T10:05:00Z",
      recovered_at: null,
      validation_report: regenerated ? { paper_question_count: 4, validation_passed: true } : null,
      affected_assignments: [{ assignment_public_id: "assign-1", centre_code: "CTR-1" }],
      package_snapshots: [],
      candidate_replacements: [
        {
          public_id: "q-rep-222",
          setter_username: "setter1",
          topic_name: "Cryptography",
          difficulty: "MEDIUM",
          status: approved ? "APPROVED" : "PENDING",
          security_status: "ACTIVE",
          duplicate_flag_status: "NONE",
          rejection_reason: null,
          created_at: "2026-12-10T10:10:00Z",
        },
      ],
      setter_requests: [],
      history: [],
      audit_events: [],
    });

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
      if (url === "/api/admin/recovery-cases/rec-case-001") {
        return jsonResponse(buildDetail());
      }
      if (url === "/api/admin/stepup/issue") {
        return jsonResponse({
          edit_token: "stepup-tok-123",
          scope_type: "INVESTIGATION",
          target_ref: "rec-case-001",
          expires_at: "2099-01-01T00:10:00Z",
          ttl_seconds: 600,
        });
      }
      if (url === "/api/admin/recovery-cases/rec-case-001/approve-replacement") {
        approved = true;
        return jsonResponse(buildDetail());
      }
      if (url === "/api/admin/recovery-cases/rec-case-001/regenerate") {
        regenerated = true;
        return jsonResponse(buildDetail());
      }
      if (url === "/api/admin/recovery-cases/rec-case-001/package-and-prepare") {
        packaged = true;
        return jsonResponse(buildDetail());
      }
      return jsonResponse({ detail: `Unhandled ${url}` }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/recovery-cases/rec-case-001");

    expect(
      await screen.findByText(/Recovery Case REC-2026-0001 \(PENDING_APPROVAL\)/i)
    ).toBeInTheDocument();

    // Authorize step-up first
    await user.click(screen.getByRole("button", { name: /Authorize Step-Up/i }));
    await user.type(screen.getByLabelText(/Admin Password/i), "AdminPass123!");
    await user.type(screen.getByLabelText(/6-Digit TOTP Code/i), "123456");
    await user.click(screen.getByRole("button", { name: /Verify & Issue Edit Token/i }));
    await waitFor(() => expect(screen.getByRole("timer")).toBeInTheDocument());

    // Approve replacement -> Regenerate -> Package
    await user.type(
      screen.getByLabelText(/Mandatory Written Reason For Approval or Rejection/i),
      "Verified replacement question quality"
    );
    await user.click(screen.getByRole("button", { name: /Approve Replacement/i }));
    await waitFor(() =>
      expect(
        screen.getByText(/Recovery Case REC-2026-0001 \(APPROVED_AWAITING_REGENERATION\)/i)
      ).toBeInTheDocument()
    );

    await user.click(screen.getByRole("button", { name: /Regenerate & Validate Paper/i }));
    await waitFor(() =>
      expect(
        screen.getByText(/Recovery Case REC-2026-0001 \(VALIDATED_AWAITING_PACKAGING\)/i)
      ).toBeInTheDocument()
    );

    await user.type(
      screen.getByLabelText(/Mandatory Policy Justification/i),
      "Restart active sessions cleanly after release"
    );
    await user.click(
      screen.getByRole("button", { name: /Generate Recovery Packages & Prepare Release/i })
    );
    await waitFor(() =>
      expect(
        screen.getByText(/Recovery Case REC-2026-0001 \(READY_FOR_RELEASE\)/i)
      ).toBeInTheDocument()
    );
    expect(screen.getByRole("link", { name: /Open Secure Release Console/i })).toBeInTheDocument();
  });

  it("shows Setter Replacement Requests cleanly without confidential details and opens Create Replacement Question flow", async () => {
    const user = userEvent.setup();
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
          items: [],
          total: 0,
          page: 1,
          page_size: 20,
          total_pages: 1,
        });
      }
      if (url === "/api/questions/replacement-requests") {
        return jsonResponse([
          {
            public_id: "req-1",
            recovery_case_public_id: "rec-case-001",
            recovery_case_reference: "REC-2026-0001",
            compromised_question_public_id: "q-comp-111",
            topic_id: 1,
            topic_name: "Cryptography",
            required_difficulty: "MEDIUM",
            note: "Provide a clean symmetric cipher item.",
            status: "OPEN",
            created_at: "2026-12-10T10:05:00Z",
            fulfilled_at: null,
          },
        ]);
      }
      if (url === "/api/topics") {
        return jsonResponse([{ id: 1, name: "Cryptography", is_active: true }]);
      }
      return jsonResponse({ detail: `Unhandled ${url}` }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/setter");

    expect(await screen.findByText(/Replacement Requests \(1 Open\)/i)).toBeInTheDocument();
    expect(screen.getByText("REC-2026-0001")).toBeInTheDocument();
    expect(screen.queryByText(/investigation/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Create Replacement Question/i }));
    expect(
      await screen.findByText(/Creating Replacement Question/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/rec-case-001/i)).toBeInTheDocument();
  });
});
