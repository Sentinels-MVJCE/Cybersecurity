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

describe("Phase 4 Stage 4-4 UI Integration", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("enrols and revokes LAN workstations on Centre Detail without leaking tokens", async () => {
    const user = userEvent.setup();
    const devicesState: Array<Record<string, unknown>> = [];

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
      if (url === "/api/admin/centres/centre-pub-1") {
        return jsonResponse({
          public_id: "centre-pub-1",
          centre_code: "CTR-MUM-01",
          name: "Mumbai LAN Hub",
          address: "1 Marine Drive",
          city: "Mumbai",
          state: "Maharashtra",
          country: "India",
          postal_code: "400001",
          contact_person: "Ops Lead",
          contact_email: "ops@centre.example",
          contact_phone: "+912240001000",
          is_active: true,
          active_assignment_count: 1,
          created_at: "2026-12-10T10:00:00Z",
          updated_at: "2026-12-10T10:00:00Z",
          assignment_status_counts: {},
        });
      }
      if (url.startsWith("/api/admin/assignments?")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 20, total_pages: 1 });
      }
      if (url === "/api/admin/centres/centre-pub-1/devices" && (!init?.method || init.method === "GET")) {
        return jsonResponse(devicesState);
      }
      if (url === "/api/admin/centres/centre-pub-1/devices" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        const item = {
          public_id: "dev-pub-1",
          device_label: body.device_label,
          token_prefix: "DEV1_demo123",
          is_active: true,
          revoked_at: null,
          revoke_reason: null,
          last_seen_at: null,
          created_at: "2026-12-10T10:10:00Z",
        };
        devicesState.push(item);
        return jsonResponse(
          {
            ...item,
            enrolment_token: "DEV1_demo1234567890_SECRET",
            one_time_notice: "Store this device enrolment token securely on the workstation.",
          },
          201
        );
      }
      if (url === "/api/admin/centres/centre-pub-1/devices/dev-pub-1/revoke" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        devicesState[0].is_active = false;
        devicesState[0].revoke_reason = body.reason;
        return jsonResponse(devicesState[0]);
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/centres/centre-pub-1");
    await screen.findByText(/Enrolled LAN Workstations/i);

    await user.type(screen.getByLabelText(/Workstation Label/i), "Lab-1 Seat-09");
    await user.click(screen.getByRole("button", { name: /Enrol Workstation/i }));

    await screen.findByText(/DEV1_demo1234567890_SECRET/);
    await screen.findByRole("cell", { name: "Lab-1 Seat-09" });

    await user.click(screen.getByRole("button", { name: /^Revoke$/i }));
    await user.type(screen.getByLabelText(/Revoke reason for Lab-1 Seat-09/i), "Hardware replaced");
    await user.click(screen.getByRole("button", { name: /^Confirm$/i }));

    await screen.findByText("REVOKED");
    expect(screen.queryByText(/DEV1_demo1234567890_SECRET/)).not.toBeInTheDocument();
  });

  it("displays sync conflicts and verified offline audit chain on Admin CBT Monitor", async () => {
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
      if (url.startsWith("/api/admin/assignments?")) {
        return jsonResponse({
          items: [
            {
              public_id: "assign-1",
              status: "COMPLETED",
              paper_index: 1,
              exam_session: { public_id: "sess-1", title: "Demo Exam", exam_date: "2026-12-10" },
              centre: { public_id: "c-1", centre_code: "CTR-01", name: "Centre One" },
            },
          ],
          total: 1,
          page: 1,
          page_size: 100,
          total_pages: 1,
        });
      }
      if (url === "/api/admin/cbt/assignments/assign-1/candidates") return jsonResponse([]);
      if (url === "/api/admin/cbt/backups/assign-1") return jsonResponse([]);
      if (url === "/api/admin/cbt/sync/assign-1") {
        return jsonResponse([
          {
            public_id: "b-1",
            bundle_uuid: "11112222-3333-4444-5555-666677778888",
            assignment_public_id: "assign-1",
            centre_code: "CTR-01",
            direction: "IMPORT",
            bundle_sha256: "a".repeat(64),
            signing_key_id: "k-1",
            record_counts: { candidates: 2, answers: 8 },
            storage_path: "CTR-01/assign-1/import.sync.json",
            status: "IMPORTED_WITH_CONFLICTS",
            actor_username: "admin",
            source_created_at: "2026-12-10T11:00:00Z",
            conflicts_count: 1,
            imported_audit_count: 1,
            created_at: "2026-12-10T11:05:00Z",
            replayed_existing: false,
          },
        ]);
      }
      if (url === "/api/admin/cbt/sync/assign-1/conflicts") {
        return jsonResponse([
          {
            public_id: "conf-1",
            bundle_uuid: "11112222-3333-4444-5555-666677778888",
            assignment_public_id: "assign-1",
            candidate_public_id: "cand-1",
            conflict_type: "SUBMISSION_ALREADY_FINALIZED",
            question_ref: "q-ref-99",
            existing_version: { option: "A", revision: 1 },
            incoming_version: { option: "B", revision: 2 },
            resolution_status: "PENDING_REVIEW",
            created_at: "2026-12-10T11:05:00Z",
          },
        ]);
      }
      if (url === "/api/admin/cbt/sync/assign-1/imported-audit") {
        return jsonResponse([
          {
            public_id: "ia-1",
            bundle_uuid: "11112222-3333-4444-5555-666677778888",
            assignment_public_id: "assign-1",
            centre_code: "CTR-01",
            source_sequence: 12,
            event_type: "CANDIDATE_SUBMITTED_EXAM",
            actor_username: "CAND-01",
            target_type: "CANDIDATE",
            target_ref: "cand-1",
            details: {},
            prev_hash: "0".repeat(64),
            event_hash: "b".repeat(64),
            source_created_at: "2026-12-10T10:59:00Z",
            imported_at: "2026-12-10T11:05:00Z",
          },
        ]);
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/cbt-monitor");
    await screen.findByText("IMPORTED_WITH_CONFLICTS");
    await screen.findByText("SUBMISSION_ALREADY_FINALIZED");
    await screen.findByText("CANDIDATE_SUBMITTED_EXAM");
  });

  it("forwards X-Device-Token header cleanly and clears secret input on CandidateLoginPage", async () => {
    const user = userEvent.setup();
    let seenDeviceHeader = "";
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") return jsonResponse({ detail: "Not logged in" }, 401);
      if (url === "/api/cbt/login" && init?.method === "POST") {
        const hdrs = (init.headers ?? {}) as Record<string, string>;
        seenDeviceHeader = hdrs["X-Device-Token"] ?? "";
        return jsonResponse({ detail: "Exam release handle not active" }, 409);
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/cbt/login");
    await user.type(screen.getByLabelText(/Centre Code/i), "CTR-1");
    await user.type(screen.getByLabelText(/Exam Assignment Reference/i), "assign-1");
    await user.type(screen.getByLabelText(/Roll Number/i), "CAND-1");
    await user.type(screen.getByLabelText(/One-Time Exam Passcode/i), "Pass123!");
    const devInput = screen.getByLabelText(/Workstation Enrolment Token/i) as HTMLInputElement;
    await user.type(devInput, "DEV1_lan_secret_99");

    await user.click(screen.getByRole("button", { name: /Start \/ Resume Examination/i }));
    await waitFor(() => expect(seenDeviceHeader).toBe("DEV1_lan_secret_99"));
    expect(devInput.value).toBe("");
  });
});
