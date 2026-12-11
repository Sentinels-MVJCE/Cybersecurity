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

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe("Setter-Limit Violation Report, Paper-Leaked Banner & Unique Paper Key UI", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders QP LEAKED (SUSPECTED) violations, Paper-Leaked report, scan, and step-up Acknowledge flow", async () => {
    const user = userEvent.setup();
    let violationStatus: "OPEN" | "ACKNOWLEDGED" = "OPEN";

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
      if (url.startsWith("/api/admin/violations/scan")) {
        return jsonResponse({
          scanned_papers: 3,
          new_violations: 0,
          updated_violations: 1,
          cleared_violations: 0,
          open_violations: 1,
        });
      }
      if (url.includes("/acknowledge")) {
        violationStatus = "ACKNOWLEDGED";
        return jsonResponse({
          public_id: "viol-1",
          paper_id: 12,
          paper_public_id: "paper-abc",
          unique_paper_key: "PAPER-ABC12345-DEF678901234",
          paper_version: 1,
          paper_badge: "QP LEAKED (SUSPECTED)",
          setter_username: "setter1",
          violation_type: "DIRECT_SETTER_LIMIT",
          question_count: 7,
          limit_value: 6,
          question_public_ids: ["q-1", "q-2", "q-3", "q-4", "q-5", "q-6", "q-7"],
          detection_point: "SCHEDULED_RESCAN",
          severity: "HIGH",
          status: "ACKNOWLEDGED",
          investigation_case_public_id: "inv-case-1",
          investigation_case_reference: "INV-2026-0001",
          details: {},
          resolved_by_username: "admin",
          resolution_reason: "Controller reviewed indicator",
          resolved_at: "2026-12-11T05:00:00Z",
          detected_at: "2026-12-11T04:50:00Z",
          updated_at: "2026-12-11T05:00:00Z",
          indicator_notice:
            "Indicator only — report-only alert does not lock papers or imply proof of guilt.",
        });
      }
      if (url.startsWith("/api/admin/violations")) {
        return jsonResponse([
          {
            public_id: "viol-1",
            paper_id: 12,
            paper_public_id: "paper-abc",
            unique_paper_key: "PAPER-ABC12345-DEF678901234",
            paper_version: 1,
            paper_badge: "QP LEAKED (SUSPECTED)",
            setter_username: "setter1",
            violation_type: "DIRECT_SETTER_LIMIT",
            question_count: 7,
            limit_value: 6,
            question_public_ids: ["q-1", "q-2", "q-3", "q-4", "q-5", "q-6", "q-7"],
            detection_point: "SCHEDULED_RESCAN",
            severity: "HIGH",
            status: violationStatus,
            investigation_case_public_id: "inv-case-1",
            investigation_case_reference: "INV-2026-0001",
            details: {},
            resolved_by_username: violationStatus === "ACKNOWLEDGED" ? "admin" : null,
            resolution_reason:
              violationStatus === "ACKNOWLEDGED" ? "Controller reviewed indicator" : null,
            resolved_at: violationStatus === "ACKNOWLEDGED" ? "2026-12-11T05:00:00Z" : null,
            detected_at: "2026-12-11T04:50:00Z",
            updated_at: "2026-12-11T04:50:00Z",
            indicator_notice:
              "Indicator only — report-only alert does not lock papers or imply proof of guilt.",
          },
        ]);
      }
      if (url === "/api/admin/leak-reports/leaked-papers") {
        return jsonResponse([
          {
            paper_id: 99,
            paper_public_id: "paper-locked-99",
            unique_paper_key: "PAPER-LOCK9900-AAAABBBBCCCC",
            version_number: 1,
            leak_status: "LEAK_LOCKED",
            is_paper_leaked: true,
            recovery_status: "RECOVERY_REQUIRED",
            reporter_username: "setter2",
            leak_source: "SHARE_CLICK",
            leaked_question_public_id: "q-leak-9",
            leaked_setter_username: "setter2",
            paper_leaked_at: "2026-12-11T04:40:00Z",
            paper_leak_reason: "Share clicked",
            investigation_case_public_id: "inv-case-2",
            investigation_case_reference: "INV-2026-0002",
            investigation_flag: "NEEDS_INVESTIGATION",
          },
        ]);
      }
      if (url === "/api/admin/stepup/issue" && init?.method === "POST") {
        return jsonResponse({
          edit_token: "stepup-tok-1",
          expires_at: "2099-01-01T00:00:00Z",
          ttl_seconds: 600,
          scope_type: "INVESTIGATION",
          paper_public_id: null,
          target_ref: "inv-case-1",
          session_id: "sess-1",
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAt("/admin/violations");

    expect(await screen.findByText(/PAPER-ABC12345-DEF678901234/)).toBeInTheDocument();
    expect(screen.getAllByText(/QP LEAKED \(SUSPECTED\)/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/7 \/ 6/)).toBeInTheDocument();
    expect(screen.getByText(/PAPER-LOCK9900-AAAABBBBCCCC/)).toBeInTheDocument();
    expect(screen.getByText("PAPER LEAKED")).toBeInTheDocument();

    // Scan Non-Completed Papers button works
    await user.click(screen.getByRole("button", { name: /Scan Non-Completed Papers/i }));
    await waitFor(() => {
      expect(screen.getByText(/Scanned 3 paper\(s\)/)).toBeInTheDocument();
    });

    // Enter reason + trigger step-up Acknowledge
    await user.type(
      screen.getByLabelText("Resolution reason for viol-1"),
      "Controller reviewed indicator"
    );
    await user.click(screen.getByRole("button", { name: /Acknowledge \(Step-Up\)/i }));

    await screen.findByText(/Admin Step-Up Required to Acknowledge Violation/i);
    await user.type(screen.getByLabelText(/Admin Password/i), "AdminPass123!");
    await user.type(screen.getByLabelText(/6-Digit TOTP Code/i), "123456");
    await user.click(screen.getByRole("button", { name: /Verify & Issue Edit Token/i }));

    await waitFor(() => {
      expect(screen.getByText(/Violation viol-1 marked ACKNOWLEDGED/)).toBeInTheDocument();
    });
  });

  it("displays Unique Paper Key, Contributing Setters, and QP LEAKED badge on BatchPaperDetailsPage", async () => {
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
      if (url === "/api/admin/batch-papers/bp-xyz") {
        return jsonResponse({
          public_id: "bp-xyz",
          unique_paper_key: "PAPER-BPXYZ123-998877665544",
          paper_index: 1,
          version_number: 2,
          supersedes_paper_public_id: "bp-old",
          supersedes_paper_key: "PAPER-OLD11111-000011112222",
          batch_public_id: "batch-1",
          creator_username: "admin",
          created_at: "2026-12-11T04:00:00Z",
          random_seed: 42,
          manifest_content_json: "{}",
          manifest_content_hash: "abc",
          manifest_metadata_json: null,
          paper_content_json: null,
          paper_content_hash: "def",
          is_encrypted: true,
          leak_status: "NONE",
          is_paper_leaked: false,
          recovery_status: "RECOVERED",
          has_setter_limit_violation: true,
          setter_limit_violation_badge: "QP LEAKED (SUSPECTED)",
          contributing_setters: [
            { setter_username: "setter1", question_count: 7 },
            { setter_username: "setter2", question_count: 3 },
          ],
          expected_scores: { "-1": 6.1, "0": 5.0, "+1": 3.8 },
          questions: [
            {
              position: 1,
              question: {
                id: 1,
                public_id: "q-pub-1",
                setter_username: "setter1",
                topic_id: 1,
                topic_name: "Network Security",
                difficulty: "MEDIUM",
                text: "Sample question",
                option_a: "A",
                option_b: "B",
                option_c: "C",
                option_d: "D",
                correct_option: "A",
                status: "APPROVED",
                normalized_hash: "h1",
                reviewer_username: "admin",
                reviewed_at: "2026-12-11T04:00:00Z",
                rejection_reason: null,
                created_at: "2026-12-11T03:00:00Z",
                updated_at: "2026-12-11T03:00:00Z",
              },
            },
          ],
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAt("/admin/batch-papers/bp-xyz");

    expect(await screen.findByText("PAPER-BPXYZ123-998877665544")).toBeInTheDocument();
    expect(screen.getByText(/Supersedes PAPER-OLD11111-000011112222/)).toBeInTheDocument();
    expect(screen.getByText("QP LEAKED (SUSPECTED)")).toBeInTheDocument();
    expect(screen.getByText("setter1 (7), setter2 (3)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Copy Key/i })).toBeInTheDocument();
    expect(screen.getByText("q-pub-1")).toBeInTheDocument();
  });
});
