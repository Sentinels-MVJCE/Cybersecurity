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

describe("Task 5 Leak Detection & Investigation UI", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders Admin Leak Investigation dashboard, overview metrics, and detection results", async () => {
    const user = userEvent.setup();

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
      if (url === "/api/admin/investigations/overview") {
        return jsonResponse({
          total: 2,
          new_count: 1,
          needs_investigation_count: 1,
          under_investigation_count: 0,
          suspected_source_identified_count: 0,
          insufficient_evidence_count: 0,
          false_alarms_count: 0,
          resolved_count: 0,
          affected_papers_count: 1,
          affected_questions_count: 1,
        });
      }
      if (url.startsWith("/api/admin/investigations/cases")) {
        return jsonResponse([
          {
            public_id: "case-pub-001",
            case_reference: "CASE-AB12CD34",
            status: "NEEDS_INVESTIGATION",
            opened_via: "CANDIDATE_CLICK",
            opened_by_username: null,
            primary_question_public_id: "q-pub-1",
            primary_paper_public_id: "paper-pub-1",
            paper_lock_status: "LEAK_LOCKED",
            reporter_username: "CAND-01",
            reporter_role: "CANDIDATE",
            report_source: "CANDIDATE_CLICK",
            top_match_method: "EXACT_HASH",
            top_similarity_score: 1.0,
            suspected_source: null,
            confidence: null,
            disclaimer: "Suspected, not proven",
            created_at: "2026-12-10T12:00:00Z",
            updated_at: "2026-12-10T12:00:00Z",
          },
        ]);
      }
      if (url === "/api/admin/security-alerts") {
        return jsonResponse([
          {
            event_type: "INVESTIGATION_CASE_OPENED",
            reason_code: "CANDIDATE_CLICK",
            actor_username: "system",
            session_id: null,
            source_ip: null,
            device_fingerprint: null,
            target_type: "INVESTIGATION_CASE",
            target_ref: "case-pub-001",
            case_public_id: "case-pub-001",
            investigation_flag: "NEEDS_INVESTIGATION",
            created_at: "2026-12-10T12:00:00Z",
          },
        ]);
      }
      if (url === "/api/admin/investigations/detect" && init?.method === "POST") {
        return jsonResponse({
          case_public_id: "case-pub-002",
          case_reference: "CASE-EF56GH78",
          threshold_used: 0.65,
          unfingerprinted_legacy_count: 3,
          evidence_recorded_public_id: "ev-pub-1",
          disclaimer:
            "Detection identifies potential sources and indicator strength; it never proves guilt.",
          matches: [
            {
              public_id: "m-1",
              question_public_id: "q-pub-1",
              topic_name: "Cryptography",
              difficulty: "MEDIUM",
              paper_public_ids: ["paper-pub-1"],
              match_method: "EXACT_HASH",
              similarity_score: 1.0,
              threshold_used: 0.65,
              version_number: 1,
              version_fingerprint_status: "AVAILABLE",
              candidate_match_count: 1,
              candidate_pool_count: 12,
              weak_indicator_note:
                "1 of 12 candidate(s) matched permutation; option permutations have 4! = 24 possibilities and remain an investigative indicator only, never proof.",
              matched_candidates: [],
              indicator_label: "SUSPECTED_SOURCE",
              disclaimer: "Suspected, not proven",
              created_at: "2026-12-10T12:05:00Z",
            },
          ],
        });
      }
      return jsonResponse({ detail: `Unhandled ${url}` }, 404);
    });

    vi.stubGlobal("fetch", fetchMock);
    renderWithRouter("/admin/investigations");

    expect(await screen.findByText(/Leak Detection & Investigation/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Leak Investigation" })).toBeInTheDocument();
    expect(await screen.findByText("CASE-AB12CD34")).toBeInTheDocument();

    const textarea = screen.getByPlaceholderText(/Paste suspected leaked stem text/i);
    await user.type(textarea, "Which block cipher mode enforces authentication?");
    await user.click(screen.getByRole("button", { name: /Run Leak Detection/i }));

    expect(await screen.findByText("CASE-EF56GH78")).toBeInTheDocument();
    expect(screen.getByText(/Matched 1 of 12 candidates/i)).toBeInTheDocument();
    expect(screen.getAllByText(/SUSPECTED_SOURCE/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/Suspected, not proven/i).length).toBeGreaterThanOrEqual(1);
  });

  it("renders case detail with separated provenance, suspected disclaimer, and step-up transition", async () => {
    const user = userEvent.setup();
    let transitioned = false;

    const baseDetail = {
      public_id: "case-pub-001",
      case_reference: "CASE-AB12CD34",
      status: "NEW",
      opened_via: "SHARE_CLICK",
      opened_by_username: "setter1",
      primary_question_public_id: "q-pub-1",
      primary_paper_public_id: "paper-pub-1",
      paper_lock_status: "LEAK_LOCKED",
      reporter_username: "setter1",
      reporter_role: "SETTER",
      report_source: "SHARE_CLICK",
      top_match_method: "EXACT_HASH",
      top_similarity_score: 1.0,
      suspected_source: null,
      confidence: null,
      disclaimer: "Suspected, not proven",
      created_at: "2026-12-10T12:00:00Z",
      updated_at: "2026-12-10T12:00:00Z",
      leak_report: null,
      matches: [
        {
          public_id: "m-1",
          question_public_id: "q-pub-1",
          topic_name: "Network Security",
          difficulty: "MEDIUM",
          paper_public_ids: ["paper-pub-1"],
          match_method: "EXACT_HASH",
          similarity_score: 1.0,
          threshold_used: 0.65,
          version_number: null,
          version_fingerprint_status: "NOT AVAILABLE",
          candidate_match_count: 1,
          candidate_pool_count: 8,
          weak_indicator_note: "4! = 24 permutations limit",
          matched_candidates: [],
          indicator_label: "SUSPECTED_SOURCE",
          disclaimer: "Suspected, not proven",
          created_at: "2026-12-10T12:00:00Z",
        },
      ],
      evidence: [],
      notes: [],
      status_history: [],
      provenance: {
        question_public_id: "q-pub-1",
        status: "LOCKED",
        topic_name: "Network Security",
        difficulty: "MEDIUM",
        creator: {
          activity_type: "CREATOR",
          username: "setter1",
          created_via: "SETTER",
          acting_session_id: "sess-1",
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
          timestamp: "2026-12-10T10:05:00Z",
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
      security_events: [],
    };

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
      if (url === "/api/admin/investigations/cases/case-pub-001") {
        return jsonResponse(transitioned ? { ...baseDetail, status: "FALSE_ALARM" } : baseDetail);
      }
      if (url === "/api/admin/stepup/issue" && init?.method === "POST") {
        return jsonResponse({
          edit_token: "step-tok-123",
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          ttl_seconds: 600,
          scope_type: "INVESTIGATION",
          paper_public_id: null,
          target_ref: "case-pub-001",
          session_id: "sess-admin-1",
        });
      }
      if (
        url === "/api/admin/investigations/cases/case-pub-001/transition" &&
        init?.method === "POST"
      ) {
        transitioned = true;
        return jsonResponse({ ...baseDetail, status: "FALSE_ALARM" });
      }
      return jsonResponse({ detail: `Unhandled ${url}` }, 404);
    });

    vi.stubGlobal("fetch", fetchMock);
    renderWithRouter("/admin/investigations/case-pub-001");

    expect(await screen.findByText(/Incident CASE-AB12CD34/i)).toBeInTheDocument();
    expect(screen.getByText(/Creator \(Separate\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Last Editor \(Separate\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Approver \(Separate\)/i)).toBeInTheDocument();
    expect(screen.getAllByText(/NOT AVAILABLE/i).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Source Analysis \(Suspected, not proven\)/i)).toBeInTheDocument();

    // Select FALSE_ALARM -> triggers step-up modal
    const select = screen.getByLabelText(/Transition Case Status/i);
    await user.selectOptions(select, "FALSE_ALARM");
    await user.type(screen.getByPlaceholderText(/Document supporting/i), "Confirmed false alarm in training.");
    await user.click(screen.getByRole("button", { name: /Verify Admin Step-Up/i }));

    expect(await screen.findByRole("dialog", { name: /Step-Up Required for Investigation Action/i })).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Admin Password/i), "admin-pw");
    await user.type(screen.getByLabelText(/6-Digit TOTP Code/i), "123456");
    await user.click(screen.getByRole("button", { name: /Verify & Issue Edit Token/i }));

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Apply Status Transition/i }));
    expect(await screen.findByText(/Status updated to FALSE_ALARM/i)).toBeInTheDocument();
  });

  it("hides Leak Investigation navigation and routes from Setters", async () => {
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
      if (url.startsWith("/api/questions")) return jsonResponse([]);
      if (url.startsWith("/api/topics")) return jsonResponse([]);
      if (url.startsWith("/api/leak-reports")) return jsonResponse([]);
      return jsonResponse({ detail: `Blocked or unexpected ${url}` }, 403);
    });

    vi.stubGlobal("fetch", fetchMock);
    renderWithRouter("/admin/investigations");

    await waitFor(() => {
      expect(screen.queryByRole("link", { name: "Leak Investigation" })).not.toBeInTheDocument();
    });
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes("/api/admin/investigations"))
    ).toBe(false);
  });
});
