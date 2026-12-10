import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderWithRouter(initialPath: string) {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={[initialPath]}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>
  );
}

describe("SentinelExam Frontend", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows login error, routes SETTER to setter-only nav, and hides internal IDs", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({ detail: "Authentication required" }, 401);
      }
      if (url === "/api/auth/login" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        if (body.username === "bad") {
          return jsonResponse({ detail: "Invalid username or password" }, 401);
        }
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
              public_id: "9c8d7e6f-0000-4000-8000-000000000001",
              topic_id: 1,
              topic_name: "Network Security",
              difficulty: "EASY",
              text: "What port does HTTPS use?",
              option_a: "80",
              option_b: "443",
              option_c: "22",
              option_d: "53",
              correct_option: "B",
              status: "REJECTED",
              rejection_reason: "Be more specific",
              created_at: "2026-12-10T10:00:00Z",
              updated_at: "2026-12-10T10:05:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/login");

    await screen.findByRole("button", { name: /sign in/i });
    await user.type(screen.getByLabelText(/username/i), "bad");
    await user.type(screen.getByLabelText(/password/i), "wrong");
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    await screen.findByText(/invalid username or password/i);

    await user.clear(screen.getByLabelText(/username/i));
    await user.type(screen.getByLabelText(/username/i), "setter1");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    await screen.findByRole("heading", { name: /setter dashboard/i });
    expect(screen.getByRole("link", { name: /submit question/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /paper generator/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /question bank/i })).not.toBeInTheDocument();
    expect(await screen.findByText(/be more specific/i)).toBeInTheDocument();
    // Ensure internal IDs or public_id UUID are never rendered visibly to setter
    expect(screen.queryByText(/9c8d7e6f/)).not.toBeInTheDocument();
    expect(screen.queryByText(/#11/)).not.toBeInTheDocument();
  });

  it("allows SETTER to create a new topic inline, auto-select it, and displays 422 errors", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          username: "setter1",
          role: "SETTER",
          is_active: true,
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url === "/api/topics" && !init?.method) {
        return jsonResponse([{ id: 1, name: "Network Security", is_active: true }]);
      }
      if (url === "/api/topics" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        return jsonResponse({ id: 9, name: body.name, is_active: true }, 201);
      }
      if (url === "/api/questions" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        if (body.text === "short") {
          return jsonResponse(
            {
              detail: [
                {
                  loc: ["body", "text"],
                  msg: "Question text must be at least 10 non-whitespace characters",
                },
              ],
            },
            422
          );
        }
        return jsonResponse(
          {
            public_id: "uuid-created",
            topic_id: body.topic_id,
            topic_name: "Cloud Security",
            difficulty: body.difficulty,
            text: body.text,
            option_a: body.option_a,
            option_b: body.option_b,
            option_c: body.option_c,
            option_d: body.option_d,
            correct_option: body.correct_option,
            status: "PENDING",
            rejection_reason: null,
            created_at: "2026-12-10T10:00:00Z",
            updated_at: "2026-12-10T10:00:00Z",
          },
          201
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/setter/submit");
    await screen.findByLabelText(/question text/i);

    // Create a new topic inline
    await user.click(screen.getByRole("button", { name: /create new topic/i }));
    await user.type(screen.getByLabelText(/new topic name/i), "Cloud Security");
    await user.click(screen.getByRole("button", { name: /add topic/i }));

    await screen.findByText(/topic "cloud security" created and selected/i);
    const select = screen.getByLabelText(/examination topic/i) as HTMLSelectElement;
    expect(select.value).toBe("9");

    // 422 validation display
    await user.type(screen.getByLabelText(/question text/i), "short");
    await user.type(screen.getByLabelText(/option a/i), "One");
    await user.type(screen.getByLabelText(/option b/i), "Two");
    await user.type(screen.getByLabelText(/option c/i), "Three");
    await user.type(screen.getByLabelText(/option d/i), "Four");
    await user.click(screen.getByRole("button", { name: /submit question/i }));

    await screen.findByRole("alert");
    expect(
      screen.getAllByText(/at least 10 non-whitespace characters/i).length
    ).toBeGreaterThanOrEqual(1);
  });

  it("allows unified ADMIN/TRUSTEE to verify paper integrity and hides setter nav", async () => {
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
      if (url === "/api/admin/papers/5" && !init?.method) {
        return jsonResponse({
          id: 5,
          creator_username: "admin",
          created_at: "2026-12-10T10:00:00Z",
          random_seed: 42,
          manifest_json:
            '{"generated_at_utc":"2026-12-10T10:00:00Z","paper_id":5,"question_ids":[1,2]}',
          fingerprint_sha256: "a".repeat(64),
          questions: [
            {
              position: 1,
              question: {
                id: 1,
                public_id: "q-uuid-1",
                setter_username: "setter1",
                topic_id: 1,
                topic_name: "Network Security",
                difficulty: "EASY",
                text: "Sample question one?",
                option_a: "A",
                option_b: "B",
                option_c: "C",
                option_d: "D",
                correct_option: "A",
                status: "APPROVED",
                normalized_hash: "h1",
                reviewer_username: "admin",
                reviewed_at: "2026-12-10T09:50:00Z",
                rejection_reason: null,
                created_at: "2026-12-10T09:00:00Z",
                updated_at: "2026-12-10T09:50:00Z",
              },
            },
          ],
        });
      }
      if (url === "/api/admin/papers/5/verify" && init?.method === "POST") {
        return jsonResponse({
          paper_id: 5,
          valid: true,
          stored_fingerprint: "a".repeat(64),
          computed_fingerprint_from_manifest: "a".repeat(64),
          computed_fingerprint_from_rows: "a".repeat(64),
          manifest_matches_rows: true,
          reason: null,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/papers/5");

    await screen.findByRole("heading", { name: /paper details #5/i });
    expect(screen.getByRole("link", { name: /question bank/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /exam centres/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /exam assignments/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /key release/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /submit question/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /verify fingerprint/i }));
    await waitFor(() => {
      expect(screen.getByText(/VERIFIED/)).toBeInTheDocument();
    });
  });

  it("renders Shamir 3-of-5 key release progress and enforces threshold in CentresReleasePage", async () => {
    const user = userEvent.setup();
    let sharesCollected = 2;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          username: "admin3",
          role: "ADMIN",
          is_active: true,
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url.startsWith("/api/admin/centres")) {
        return jsonResponse({
          items: [
            {
              public_id: "ctr-north-uuid",
              centre_code: "CTR-NORTH",
              name: "North Zone",
              address: "100 Main Rd",
              city: "Bengaluru",
              state: "Karnataka",
              country: "India",
              postal_code: "560024",
              contact_person: "Coordinator",
              contact_email: "north@example.com",
              contact_phone: "+918023456701",
              is_active: true,
              active_assignment_count: 0,
              created_at: "2026-12-10T10:00:00Z",
              updated_at: "2026-12-10T10:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 100,
          total_pages: 1,
        });
      }
      if (url === "/api/admin/papers") {
        return jsonResponse([
          {
            id: 1,
            creator_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
            random_seed: 42,
            fingerprint_sha256: "f".repeat(64),
            question_count: 10,
          },
        ]);
      }
      if (url === "/api/admin/distributions") {
        return jsonResponse([]);
      }
      if (url === "/api/admin/key-release/roster") {
        return jsonResponse({
          initialized: true,
          threshold: 3,
          total_shares: 5,
          custodians: [
            { username: "admin", is_active: true },
            { username: "admin2", is_active: true },
            { username: "admin3", is_active: true },
            { username: "admin4", is_active: true },
            { username: "admin5", is_active: true },
          ],
        });
      }
      if (url === "/api/admin/key-release/sessions" && !init?.method) {
        return jsonResponse([
          {
            session_uid: "sess-1",
            distribution_uid: "dist-1",
            paper_id: 1,
            centre_code: "CTR-NORTH",
            status: sharesCollected >= 3 ? "AUTHORIZED" : "OPEN",
            required_threshold: 3,
            total_custodians: 5,
            shares_collected: sharesCollected,
            threshold_reached: sharesCollected >= 3,
            contributed_by: sharesCollected >= 3 ? ["admin", "admin2", "admin3"] : ["admin", "admin2"],
            current_user_is_custodian: true,
            current_user_has_contributed: sharesCollected >= 3,
            initiated_by_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
            authorized_at: null,
            released_at: null,
          },
        ]);
      }
      if (url.endsWith("/contribute") && init?.method === "POST") {
        sharesCollected = 3;
        return jsonResponse({
          session_uid: "sess-1",
          distribution_uid: "dist-1",
          paper_id: 1,
          centre_code: "CTR-NORTH",
          status: "AUTHORIZED",
          required_threshold: 3,
          total_custodians: 5,
          shares_collected: 3,
          threshold_reached: true,
          contributed_by: ["admin", "admin2", "admin3"],
          current_user_is_custodian: true,
          current_user_has_contributed: true,
          initiated_by_username: "admin",
          created_at: "2026-12-10T10:00:00Z",
          authorized_at: "2026-12-10T10:02:00Z",
          released_at: null,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/release");
    await screen.findByText(/2 \/ 5 shares collected/i);
    const releaseBtn = screen.getByRole("button", {
      name: /reconstruct master key & release paper/i,
    });
    expect(releaseBtn).toBeDisabled();

    await user.type(
      screen.getByLabelText(/shamir share for ctr-north/i),
      "SSS1:3:deadbeef"
    );
    await user.click(screen.getByRole("button", { name: /submit my share/i }));

    await screen.findByText(/3 \/ 5 shares collected/i);
    expect(screen.getByText(/3-of-5 threshold reached/i)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /reconstruct master key & release paper/i })
    ).toBeEnabled();
  });

  it("allows ADMIN to inspect and reject questions with required reason", async () => {
    const user = userEvent.setup();
    const pendingQuestion = {
      id: 21,
      public_id: "q-21",
      setter_username: "setter1",
      topic_id: 1,
      topic_name: "Network Security",
      difficulty: "MEDIUM",
      text: "Which protocol protects BGP origin validation?",
      option_a: "RPKI",
      option_b: "ARP",
      option_c: "RIP",
      option_d: "SNMP",
      correct_option: "A",
      status: "PENDING",
      normalized_hash: "h21",
      reviewer_username: null,
      reviewed_at: null,
      rejection_reason: null,
      created_at: "2026-12-10T10:00:00Z",
      updated_at: "2026-12-10T10:00:00Z",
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
      if (url === "/api/topics") {
        return jsonResponse([{ id: 1, name: "Network Security", is_active: true }]);
      }
      if (url === "/api/admin/setters") {
        return jsonResponse([
          { username: "setter1", is_active: true, created_at: "2026-12-10T10:00:00Z" },
        ]);
      }
      if (url.startsWith("/api/admin/questions?")) {
        return jsonResponse({
          items: [pendingQuestion],
          total: 1,
          page: 1,
          page_size: 10,
          total_pages: 1,
        });
      }
      if (url === "/api/admin/questions/21" && !init?.method) {
        return jsonResponse(pendingQuestion);
      }
      if (url === "/api/admin/questions/21/reject" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        return jsonResponse({
          ...pendingQuestion,
          status: "REJECTED",
          reviewer_username: "admin",
          rejection_reason: body.reason,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/questions");
    await screen.findByRole("button", { name: /inspect \/ review/i });
    await user.click(screen.getByRole("button", { name: /inspect \/ review/i }));

    const rejectBtn = await screen.findByRole("button", { name: /reject question/i });
    expect(rejectBtn).toBeDisabled();

    await user.type(
      screen.getByLabelText(/rejection reason/i),
      "Add distraction clarity"
    );
    expect(rejectBtn).toBeEnabled();
    await user.click(rejectBtn);

    await screen.findByText(/question #21 rejected\./i);
  });

  it("renders Phase 2 batch fairness report, model-fairness notice, and dual verification", async () => {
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
      if (url === "/api/admin/topics") {
        return jsonResponse([
          {
            id: 1,
            name: "Network Security",
            is_active: true,
            question_count: 300,
            created_by_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
          },
        ]);
      }
      if (url === "/api/admin/generation-configs") {
        return jsonResponse([
          {
            public_id: "cfg-uuid-1",
            name: "Phase 2 Target (500 x 90)",
            version: 1,
            is_active: true,
            num_papers: 500,
            questions_per_paper: 90,
            topic_quotas: { "1": 9 },
            max_per_setter: 6,
            difficulty_map: { EASY: -1.0, MEDIUM: 0.0, HARD: 1.0 },
            fairness_target_spread: 0.5,
            max_question_usage: null,
            usage_cap_buffer: 2,
            max_pairwise_overlap: null,
            overlap_is_hard: false,
            creator_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
          },
        ]);
      }
      if (url === "/api/admin/jobs") {
        return jsonResponse([]);
      }
      if (url === "/api/admin/papers") {
        return jsonResponse([]);
      }
      if (url === "/api/admin/batches") {
        return jsonResponse([
          {
            public_id: "batch-uuid-1",
            config_public_id: "cfg-uuid-1",
            config_version: 1,
            snapshot_hash: "s".repeat(64),
            seed: 42,
            algorithm_version: "greedy-swap-1.0.0",
            idempotency_key: "k".repeat(64),
            num_papers: 500,
            questions_per_paper: 90,
            overall_fairness_target_met: true,
            fairness_explanation: null,
            fairness_by_ability: [
              {
                ability: -1,
                min_score: 26.64,
                max_score: 26.87,
                mean_score: 26.65,
                spread: 0.23,
                target_spread: 0.5,
                target_met: true,
              },
              {
                ability: 0,
                min_score: 45.0,
                max_score: 45.23,
                mean_score: 45.0,
                spread: 0.23,
                target_spread: 0.5,
                target_met: true,
              },
              {
                ability: 1,
                min_score: 63.27,
                max_score: 63.5,
                mean_score: 63.36,
                spread: 0.23,
                target_spread: 0.5,
                target_met: true,
              },
            ],
            overlap_stats: {
              usage_min: 14,
              usage_max: 16,
              effective_usage_cap_by_topic: { "1": 17 },
              max_pairwise_overlap: 12,
              pairwise_limit: null,
              overlap_is_hard: false,
              usage_cap_met: true,
              pairwise_limit_met: true,
              notes: null,
            },
            topic_distribution: { "Network Security": 4500 },
            setter_distribution: { setter1: 1125 },
            difficulty_distribution: { EASY: 15000, MEDIUM: 15000, HARD: 15000 },
            duration_ms: 3800,
            creator_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
            reused_existing: false,
          },
        ]);
      }
      if (url === "/api/admin/batches/batch-uuid-1") {
        return jsonResponse({
          summary: {
            public_id: "batch-uuid-1",
            config_public_id: "cfg-uuid-1",
            config_version: 1,
            snapshot_hash: "s".repeat(64),
            seed: 42,
            algorithm_version: "greedy-swap-1.0.0",
            idempotency_key: "k".repeat(64),
            num_papers: 500,
            questions_per_paper: 90,
            overall_fairness_target_met: true,
            fairness_explanation: null,
            fairness_by_ability: [
              {
                ability: -1,
                min_score: 26.64,
                max_score: 26.87,
                mean_score: 26.65,
                spread: 0.23,
                target_spread: 0.5,
                target_met: true,
              },
              {
                ability: 0,
                min_score: 45.0,
                max_score: 45.23,
                mean_score: 45.0,
                spread: 0.23,
                target_spread: 0.5,
                target_met: true,
              },
              {
                ability: 1,
                min_score: 63.27,
                max_score: 63.5,
                mean_score: 63.36,
                spread: 0.23,
                target_spread: 0.5,
                target_met: true,
              },
            ],
            overlap_stats: {
              usage_min: 14,
              usage_max: 16,
              effective_usage_cap_by_topic: { "1": 17 },
              max_pairwise_overlap: 12,
              pairwise_limit: null,
              overlap_is_hard: false,
              usage_cap_met: true,
              pairwise_limit_met: true,
              notes: null,
            },
            topic_distribution: { "Network Security": 4500 },
            setter_distribution: { setter1: 1125 },
            difficulty_distribution: { EASY: 15000, MEDIUM: 15000, HARD: 15000 },
            duration_ms: 3800,
            creator_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
            reused_existing: false,
          },
          papers: [
            {
              public_id: "paper-pub-1",
              paper_index: 1,
              manifest_content_hash: "m".repeat(64),
              paper_content_hash: "p".repeat(64),
              is_encrypted: true,
              expected_scores: { "-1": 26.65, "0": 45.0, "+1": 63.36 },
              created_at: "2026-12-10T10:00:00Z",
            },
          ],
        });
      }
      if (url === "/api/admin/batch-papers/paper-pub-1" && !init?.method) {
        return jsonResponse({
          public_id: "paper-pub-1",
          paper_index: 1,
          batch_public_id: "batch-uuid-1",
          creator_username: "admin",
          created_at: "2026-12-10T10:00:00Z",
          random_seed: 42,
          manifest_content_json: '{"paper_index":1}',
          manifest_content_hash: "m".repeat(64),
          manifest_metadata_json: '{"creator":"admin"}',
          paper_content_json: "[]",
          paper_content_hash: "p".repeat(64),
          is_encrypted: true,
          expected_scores: { "-1": 26.65, "0": 45.0, "+1": 63.36 },
          questions: [],
        });
      }
      if (url === "/api/admin/batch-papers/paper-pub-1/verify" && init?.method === "POST") {
        return jsonResponse({
          paper_public_id: "paper-pub-1",
          valid: true,
          stored_fingerprint: "m".repeat(64),
          computed_fingerprint_from_manifest: "m".repeat(64),
          computed_fingerprint_from_rows: "m".repeat(64),
          manifest_matches_rows: true,
          manifest_content_hash: "m".repeat(64),
          computed_manifest_content_hash: "m".repeat(64),
          paper_content_hash: "p".repeat(64),
          computed_paper_content_hash: "p".repeat(64),
          reason: null,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/papers");
    await screen.findByText(/model fairness notice/i);
    await screen.findByText(/fairness target met: yes/i);
    expect(screen.getByText(/greedy-swap-1\.0\.0/i)).toBeInTheDocument();

    // Navigate to BatchPaperDetailsPage and verify dual fingerprints
    await user.click(screen.getByRole("link", { name: /inspect & verify/i }));
    await screen.findByRole("heading", { name: /batch paper #1/i });
    await user.click(screen.getByRole("button", { name: /verify dual fingerprints/i }));
    await screen.findByText(/VERIFIED/);
  });
});
