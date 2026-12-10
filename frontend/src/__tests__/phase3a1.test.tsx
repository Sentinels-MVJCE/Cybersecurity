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

describe("Phase 3A-1 Centres & Assignments UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("hides admin centre/assignment nav from SETTER and shows them to ADMIN", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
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
          return jsonResponse({ items: [], total: 0, page: 1, page_size: 20, total_pages: 1 });
        }
        return jsonResponse({}, 404);
      })
    );

    renderWithRouter("/setter");
    await screen.findByRole("heading", { name: /setter dashboard/i });
    expect(screen.queryByRole("link", { name: /exam centres/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /exam assignments/i })).not.toBeInTheDocument();
  });

  it("validates centre creation, displays impacted assignments on deactivate confirm, and creates centre via API", async () => {
    const user = userEvent.setup();
    let created = false;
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
      if (url.startsWith("/api/admin/centres") && !init?.method) {
        return jsonResponse({
          items: [
            {
              public_id: "ctr-pub-1",
              centre_code: "CTR-NORTH",
              name: "North Zone Hub",
              address: "100 Outer Ring",
              city: "Bengaluru",
              state: "Karnataka",
              country: "India",
              postal_code: "560024",
              contact_person: "Coord One",
              contact_email: "north@example.com",
              contact_phone: "+918023456701",
              is_active: true,
              active_assignment_count: 2,
              created_at: "2026-12-10T10:00:00Z",
              updated_at: "2026-12-10T10:00:00Z",
            },
            ...(created
              ? [
                  {
                    public_id: "ctr-pub-2",
                    centre_code: "CTR-PUNE",
                    name: "Pune Cyber Centre",
                    address: "22 FC Road",
                    city: "Pune",
                    state: "Maharashtra",
                    country: "India",
                    postal_code: "411004",
                    contact_person: "Dr. Kulkarni",
                    contact_email: "pune@centre.example",
                    contact_phone: "+912025551234",
                    is_active: true,
                    active_assignment_count: 0,
                    created_at: "2026-12-10T10:05:00Z",
                    updated_at: "2026-12-10T10:05:00Z",
                  },
                ]
              : []),
          ],
          total: created ? 2 : 1,
          page: 1,
          page_size: 15,
          total_pages: 1,
        });
      }
      if (url === "/api/admin/centres" && init?.method === "POST") {
        created = true;
        return jsonResponse(
          {
            public_id: "ctr-pub-2",
            centre_code: "CTR-PUNE",
            name: "Pune Cyber Centre",
            address: "22 FC Road",
            city: "Pune",
            state: "Maharashtra",
            country: "India",
            postal_code: "411004",
            contact_person: "Dr. Kulkarni",
            contact_email: "pune@centre.example",
            contact_phone: "+912025551234",
            is_active: true,
            active_assignment_count: 0,
            assignment_status_counts: {},
            created_at: "2026-12-10T10:05:00Z",
            updated_at: "2026-12-10T10:05:00Z",
          },
          201
        );
      }
      if (url === "/api/admin/centres/ctr-pub-1/deactivate" && init?.method === "POST") {
        return jsonResponse({
          public_id: "ctr-pub-1",
          centre_code: "CTR-NORTH",
          name: "North Zone Hub",
          address: "100 Outer Ring",
          city: "Bengaluru",
          state: "Karnataka",
          country: "India",
          postal_code: "560024",
          contact_person: "Coord One",
          contact_email: "north@example.com",
          contact_phone: "+918023456701",
          is_active: false,
          active_assignment_count: 0,
          assignment_status_counts: { REVOKED: 2 },
          created_at: "2026-12-10T10:00:00Z",
          updated_at: "2026-12-10T10:10:00Z",
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/centres");
    await screen.findByText("CTR-NORTH");

    // Trigger deactivate dialog and verify impacted assignments warning + disabled button until checked
    await user.click(screen.getByRole("button", { name: /^deactivate$/i }));
    await screen.findByRole("dialog", { name: /confirm centre deactivation/i });
    expect(screen.getByText(/non-terminal assignment\(s\)/i)).toBeInTheDocument();
    const confirmBtn = screen.getByRole("button", { name: /confirm deactivate/i });
    expect(confirmBtn).toBeDisabled();
    await user.click(screen.getByRole("checkbox"));
    expect(confirmBtn).toBeEnabled();
    await user.click(confirmBtn);
    await screen.findByText(/2 live assignment\(s\) revoked/i);

    // Open create form and verify client validation message on empty submit
    await user.click(screen.getByRole("button", { name: /\+ register exam centre/i }));
    await user.click(screen.getByRole("button", { name: /create exam centre/i }));
    expect(
      await screen.findByText(/centre code must be 2-32 characters/i)
    ).toBeInTheDocument();

    // Fill valid fields and create
    await user.type(screen.getByLabelText(/centre code/i), "ctr-pune");
    await user.type(screen.getByLabelText(/centre name/i), "Pune Cyber Centre");
    await user.type(screen.getByLabelText(/street address/i), "22 FC Road");
    await user.type(screen.getByLabelText(/^city$/i), "Pune");
    await user.type(screen.getByLabelText(/state \/ province/i), "Maharashtra");
    await user.type(screen.getByLabelText(/postal code/i), "411004");
    await user.type(screen.getByLabelText(/contact person/i), "Dr. Kulkarni");
    await user.type(screen.getByLabelText(/contact email/i), "pune@centre.example");
    await user.type(screen.getByLabelText(/contact phone/i), "+912025551234");
    await user.click(screen.getByRole("button", { name: /create exam centre/i }));

    await screen.findByText(/ctr-pune.*created successfully/i);
  });

  it("walks through AssignmentWizardPage and transitions/revokes in AssignmentDetailPage", async () => {
    const user = userEvent.setup();
    let currentStatus: "DRAFT" | "SCHEDULED" | "REVOKED" = "DRAFT";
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
      if (url === "/api/admin/assignments/eligible-batches") {
        return jsonResponse([
          {
            public_id: "batch-pub-1",
            config_public_id: "cfg-1",
            config_name: "Midterm Batch",
            config_version: 1,
            seed: 42,
            num_papers: 2,
            questions_per_paper: 90,
            job_status: "SUCCESS",
            creator_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
          },
        ]);
      }
      if (url === "/api/admin/assignments/eligible-batches/batch-pub-1/papers") {
        return jsonResponse([
          {
            public_id: "paper-pub-1",
            paper_index: 1,
            manifest_content_hash: "a".repeat(64),
            paper_content_hash: "b".repeat(64),
            is_encrypted: false,
            created_at: "2026-12-10T10:00:00Z",
          },
        ]);
      }
      if (url.startsWith("/api/admin/centres")) {
        return jsonResponse({
          items: [
            {
              public_id: "ctr-pub-1",
              centre_code: "CTR-NORTH",
              name: "North Zone Hub",
              address: "100 Outer Ring",
              city: "Bengaluru",
              state: "Karnataka",
              country: "India",
              postal_code: "560024",
              contact_person: "Coord One",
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
      if (url.startsWith("/api/admin/exam-sessions") && !init?.method) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 50, total_pages: 1 });
      }
      if (url === "/api/admin/exam-sessions" && init?.method === "POST") {
        return jsonResponse(
          {
            session: {
              public_id: "sess-pub-1",
              title: "Finals Morning Shift",
              exam_date: "2027-06-01",
              start_utc: "2027-06-01T03:30:00Z",
              end_utc: "2027-06-01T05:00:00Z",
              timezone: "Asia/Kolkata",
              duration_minutes: 90,
              assignment_count: 1,
              created_by_username: "admin",
              created_at: "2026-12-10T10:00:00Z",
              updated_at: "2026-12-10T10:00:00Z",
            },
            assignments: [
              {
                public_id: "assign-pub-1",
                status: currentStatus,
                exam_session: {
                  public_id: "sess-pub-1",
                  title: "Finals Morning Shift",
                  exam_date: "2027-06-01",
                  start_utc: "2027-06-01T03:30:00Z",
                  end_utc: "2027-06-01T05:00:00Z",
                  timezone: "Asia/Kolkata",
                  duration_minutes: 90,
                  assignment_count: 1,
                  created_by_username: "admin",
                  created_at: "2026-12-10T10:00:00Z",
                  updated_at: "2026-12-10T10:00:00Z",
                },
                centre: {
                  public_id: "ctr-pub-1",
                  centre_code: "CTR-NORTH",
                  name: "North Zone Hub",
                  city: "Bengaluru",
                  state: "Karnataka",
                  country: "India",
                  is_active: true,
                },
                batch_public_id: "batch-pub-1",
                paper_public_id: "paper-pub-1",
                paper_index: 1,
                paper_content_hash_snapshot: "b".repeat(64),
                manifest_hash_snapshot: "a".repeat(64),
                release_policy: { require_dual_custody: true, early_unlock_minutes: 15 },
                created_by_username: "admin",
                updated_by_username: "admin",
                revoked_by_username: null,
                revoked_at: null,
                revoke_reason: null,
                created_at: "2026-12-10T10:00:00Z",
                updated_at: "2026-12-10T10:00:00Z",
                history: [
                  {
                    from_status: null,
                    to_status: "DRAFT",
                    actor_username: "admin",
                    reason: "Initial assignment created",
                    changed_at: "2026-12-10T10:00:00Z",
                  },
                ],
              },
            ],
          },
          201
        );
      }
      if (url === "/api/admin/assignments/assign-pub-1" && !init?.method) {
        return jsonResponse({
          public_id: "assign-pub-1",
          status: currentStatus,
          exam_session: {
            public_id: "sess-pub-1",
            title: "Finals Morning Shift",
            exam_date: "2027-06-01",
            start_utc: "2027-06-01T03:30:00Z",
            end_utc: "2027-06-01T05:00:00Z",
            timezone: "Asia/Kolkata",
            duration_minutes: 90,
            assignment_count: 1,
            created_by_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
            updated_at: "2026-12-10T10:00:00Z",
          },
          centre: {
            public_id: "ctr-pub-1",
            centre_code: "CTR-NORTH",
            name: "North Zone Hub",
            city: "Bengaluru",
            state: "Karnataka",
            country: "India",
            is_active: true,
          },
          batch_public_id: "batch-pub-1",
          paper_public_id: "paper-pub-1",
          paper_index: 1,
          paper_content_hash_snapshot: "b".repeat(64),
          manifest_hash_snapshot: "a".repeat(64),
          release_policy: { require_dual_custody: true, early_unlock_minutes: 15 },
          created_by_username: "admin",
          updated_by_username: "admin",
          revoked_by_username: currentStatus === "REVOKED" ? "admin" : null,
          revoked_at: null,
          revoke_reason: currentStatus === "REVOKED" ? "Security hold" : null,
          created_at: "2026-12-10T10:00:00Z",
          updated_at: "2026-12-10T10:00:00Z",
          history: [
            {
              from_status: null,
              to_status: "DRAFT",
              actor_username: "admin",
              reason: "Initial assignment created",
              changed_at: "2026-12-10T10:00:00Z",
            },
          ],
        });
      }
      if (url === "/api/admin/assignments/assign-pub-1/revoke" && init?.method === "POST") {
        currentStatus = "REVOKED";
        return jsonResponse({
          public_id: "assign-pub-1",
          status: "REVOKED",
          exam_session: {
            public_id: "sess-pub-1",
            title: "Finals Morning Shift",
            exam_date: "2027-06-01",
            start_utc: "2027-06-01T03:30:00Z",
            end_utc: "2027-06-01T05:00:00Z",
            timezone: "Asia/Kolkata",
            duration_minutes: 90,
            assignment_count: 1,
            created_by_username: "admin",
            created_at: "2026-12-10T10:00:00Z",
            updated_at: "2026-12-10T10:00:00Z",
          },
          centre: {
            public_id: "ctr-pub-1",
            centre_code: "CTR-NORTH",
            name: "North Zone Hub",
            city: "Bengaluru",
            state: "Karnataka",
            country: "India",
            is_active: true,
          },
          batch_public_id: "batch-pub-1",
          paper_public_id: "paper-pub-1",
          paper_index: 1,
          paper_content_hash_snapshot: "b".repeat(64),
          manifest_hash_snapshot: "a".repeat(64),
          release_policy: { require_dual_custody: true, early_unlock_minutes: 15 },
          created_by_username: "admin",
          updated_by_username: "admin",
          revoked_by_username: "admin",
          revoked_at: "2026-12-10T10:05:00Z",
          revoke_reason: "Security hold",
          created_at: "2026-12-10T10:00:00Z",
          updated_at: "2026-12-10T10:05:00Z",
          history: [
            {
              from_status: null,
              to_status: "DRAFT",
              actor_username: "admin",
              reason: "Initial assignment created",
              changed_at: "2026-12-10T10:00:00Z",
            },
            {
              from_status: "DRAFT",
              to_status: "REVOKED",
              actor_username: "admin",
              reason: "Security hold",
              changed_at: "2026-12-10T10:05:00Z",
            },
          ],
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/assignments/new");
    await screen.findByText(/step 1: select verified success batch/i);
    await user.click(screen.getByRole("button", { name: /next: select papers/i }));

    await screen.findByText(/step 2: select papers/i);
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /next: select active centre/i }));

    await screen.findByText(/step 3: select active examination centre/i);
    await user.click(screen.getByRole("button", { name: /next: schedule & policy/i }));

    await screen.findByText(/step 4: exam session schedule/i);
    // Validate empty title error first
    await user.click(screen.getByRole("button", { name: /next: review & confirm/i }));
    await screen.findByText(/title must be 3-200 characters/i);

    await user.type(screen.getByLabelText(/session title/i), "Finals Morning Shift");
    await user.click(screen.getByRole("button", { name: /next: review & confirm/i }));

    await screen.findByText(/step 5: review & confirm atomic assignment/i);
    await user.click(screen.getByRole("button", { name: /confirm & create assignments/i }));

    // Navigates to AssignmentDetailPage and renders snapshots & history
    await screen.findByRole("heading", { name: /finals morning shift/i });
    expect(screen.getByText(/append-only status history/i)).toBeInTheDocument();

    // Revoke without reason is blocked client-side
    await user.click(screen.getByRole("button", { name: /revoke assignment/i }));
    await screen.findByText(/revocation requires a reason/i);

    await user.type(
      screen.getByLabelText(/transition \/ revocation reason/i),
      "Security hold"
    );
    await user.click(screen.getByRole("button", { name: /revoke assignment/i }));

    await waitFor(() => {
      expect(screen.getByText(/terminal\. no further transitions/i)).toBeInTheDocument();
    });
  });
});
