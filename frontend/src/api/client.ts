import type {
  AddSessionAssignmentsPayload,
  AssignmentDetail,
  AssignmentStatus,
  AssignmentUpdatePayload,
  BatchEnqueueResponse,
  BatchPaperDetail,
  EligibleBatch,
  EligibleBatchPaper,
  ExamCentreCreatePayload,
  ExamCentreDetail,
  ExamCentreUpdatePayload,
  ExamPackageDetail,
  ExamSessionCreatePayload,
  ExamSessionUpdatePayload,
  ExamSessionWithAssignments,
  ExtendedPaperVerifyResult,
  GenerationConfig,
  GenerationConfigCreatePayload,
  JobStatusInfo,
  KeyCustodianRoster,
  KeyReleaseSession,
  PackageDownload,
  PackageReadiness,
  PackageStatus,
  PackageVerification,
  PaginatedAssignments,
  PaginatedAuditLogs,
  PaginatedExamCentres,
  PaginatedExamPackages,
  PaginatedExamSessions,
  PaginatedQuestions,
  PaginatedSetterQuestions,
  PaperBatchDetail,
  PaperBatchSummary,
  PaperDetail,
  PaperDistribution,
  PaperSummary,
  PaperVerifyResult,
  Question,
  QuestionPayload,
  QuestionStatus,
  ReconstructReleaseResult,
  SetterQuestion,
  SetterSummary,
  Topic,
  TopicAdmin,
  User,
} from "./types";

export class ApiError extends Error {
  status: number;
  fieldErrors: Record<string, string>;

  constructor(status: number, message: string, fieldErrors: Record<string, string> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

interface ValidationDetailItem {
  loc?: Array<string | number>;
  msg?: string;
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...options,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers ?? {}),
    },
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    const fieldErrors: Record<string, string> = {};
    try {
      const data = await response.json();
      if (typeof data?.detail === "string") {
        message = data.detail;
      } else if (Array.isArray(data?.detail)) {
        const items = data.detail as ValidationDetailItem[];
        const messages: string[] = [];
        for (const item of items) {
          const field = item.loc?.[item.loc.length - 1];
          const msg = (item.msg ?? "Invalid value").replace(/^Value error,\s*/i, "");
          const fieldKey = field !== undefined ? String(field) : "";
          messages.push(fieldKey && fieldKey !== "body" ? `${fieldKey}: ${msg}` : msg);
          if (field !== undefined && fieldKey !== "body") {
            fieldErrors[fieldKey] = msg;
          }
        }
        if (messages.length > 0) {
          message = messages.join("; ");
        }
      }
    } catch {
      // Non-JSON error response; retain default message
    }
    throw new ApiError(response.status, message, fieldErrors);
  }

  return (await response.json()) as T;
}

export function login(username: string, password: string): Promise<User> {
  return request<User>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export function logout(): Promise<{ message: string }> {
  return request<{ message: string }>("/api/auth/logout", {
    method: "POST",
  });
}

export function fetchMe(): Promise<User> {
  return request<User>("/api/me");
}

export function fetchTopics(): Promise<Topic[]> {
  return request<Topic[]>("/api/topics");
}

export function createTopic(name: string): Promise<Topic> {
  return request<Topic>("/api/topics", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

export function fetchMyQuestions(page = 1, pageSize = 20): Promise<PaginatedSetterQuestions> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return request<PaginatedSetterQuestions>(`/api/questions/mine?${params.toString()}`);
}

export function fetchSetterQuestion(publicId: string): Promise<SetterQuestion> {
  return request<SetterQuestion>(`/api/questions/${publicId}`);
}

export function createQuestion(payload: QuestionPayload): Promise<SetterQuestion> {
  return request<SetterQuestion>("/api/questions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateSetterQuestion(
  publicId: string,
  payload: QuestionPayload
): Promise<SetterQuestion> {
  return request<SetterQuestion>(`/api/questions/${publicId}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function fetchAdminSetters(): Promise<SetterSummary[]> {
  return request<SetterSummary[]>("/api/admin/setters");
}

export function createSetterAccount(
  username: string,
  password: string
): Promise<SetterSummary> {
  return request<SetterSummary>("/api/admin/setters", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export function updateSetterStatus(
  username: string,
  is_active: boolean
): Promise<SetterSummary> {
  return request<SetterSummary>(`/api/admin/setters/${encodeURIComponent(username)}/status`, {
    method: "PATCH",
    body: JSON.stringify({ is_active }),
  });
}

export function fetchAdminTopics(): Promise<TopicAdmin[]> {
  return request<TopicAdmin[]>("/api/admin/topics");
}

export function adminCreateTopic(name: string): Promise<TopicAdmin> {
  return request<TopicAdmin>("/api/admin/topics", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

export function adminUpdateTopic(
  topicId: number,
  payload: { name?: string; is_active?: boolean }
): Promise<TopicAdmin> {
  return request<TopicAdmin>(`/api/admin/topics/${topicId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export interface AdminQuestionFilters {
  topicId?: number;
  setterUsername?: string;
  status?: QuestionStatus;
  page?: number;
  pageSize?: number;
}

export function fetchAdminQuestions(
  filters: AdminQuestionFilters = {}
): Promise<PaginatedQuestions> {
  const params = new URLSearchParams();
  if (filters.topicId) params.set("topic_id", String(filters.topicId));
  if (filters.setterUsername) params.set("setter_username", filters.setterUsername);
  if (filters.status) params.set("status", filters.status);
  params.set("page", String(filters.page ?? 1));
  params.set("page_size", String(filters.pageSize ?? 20));
  return request<PaginatedQuestions>(`/api/admin/questions?${params.toString()}`);
}

export function fetchAdminQuestionDetail(questionId: number): Promise<Question> {
  return request<Question>(`/api/admin/questions/${questionId}`);
}

export function approveQuestion(questionId: number): Promise<Question> {
  return request<Question>(`/api/admin/questions/${questionId}/approve`, {
    method: "POST",
  });
}

export function rejectQuestion(questionId: number, reason: string): Promise<Question> {
  return request<Question>(`/api/admin/questions/${questionId}/reject`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function generatePaper(seed?: number): Promise<PaperDetail> {
  return request<PaperDetail>("/api/admin/papers/generate", {
    method: "POST",
    body: JSON.stringify(seed !== undefined ? { seed } : {}),
  });
}

export function fetchPapers(): Promise<PaperSummary[]> {
  return request<PaperSummary[]>("/api/admin/papers");
}

export function fetchPaperDetail(paperId: number): Promise<PaperDetail> {
  return request<PaperDetail>(`/api/admin/papers/${paperId}`);
}

export function verifyPaper(paperId: number): Promise<PaperVerifyResult> {
  return request<PaperVerifyResult>(`/api/admin/papers/${paperId}/verify`, {
    method: "POST",
  });
}

export interface ExamCentreFilters {
  search?: string;
  isActive?: boolean;
  state?: string;
  country?: string;
  sortBy?: string;
  sortDir?: "asc" | "desc";
  page?: number;
  pageSize?: number;
}

export function fetchExamCentres(
  filters: ExamCentreFilters = {}
): Promise<PaginatedExamCentres> {
  const params = new URLSearchParams();
  if (filters.search) params.set("search", filters.search);
  if (filters.isActive !== undefined) params.set("is_active", String(filters.isActive));
  if (filters.state) params.set("state", filters.state);
  if (filters.country) params.set("country", filters.country);
  if (filters.sortBy) params.set("sort_by", filters.sortBy);
  if (filters.sortDir) params.set("sort_dir", filters.sortDir);
  params.set("page", String(filters.page ?? 1));
  params.set("page_size", String(filters.pageSize ?? 20));
  return request<PaginatedExamCentres>(`/api/admin/centres?${params.toString()}`);
}

export function fetchExamCentreDetail(centrePublicId: string): Promise<ExamCentreDetail> {
  return request<ExamCentreDetail>(
    `/api/admin/centres/${encodeURIComponent(centrePublicId)}`
  );
}

export function createExamCentre(
  payload: ExamCentreCreatePayload
): Promise<ExamCentreDetail> {
  return request<ExamCentreDetail>("/api/admin/centres", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateExamCentre(
  centrePublicId: string,
  payload: ExamCentreUpdatePayload
): Promise<ExamCentreDetail> {
  return request<ExamCentreDetail>(
    `/api/admin/centres/${encodeURIComponent(centrePublicId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export function activateExamCentre(centrePublicId: string): Promise<ExamCentreDetail> {
  return request<ExamCentreDetail>(
    `/api/admin/centres/${encodeURIComponent(centrePublicId)}/activate`,
    { method: "POST" }
  );
}

export function deactivateExamCentre(
  centrePublicId: string,
  options: { confirm_revoke?: boolean; reason?: string } = {}
): Promise<ExamCentreDetail> {
  return request<ExamCentreDetail>(
    `/api/admin/centres/${encodeURIComponent(centrePublicId)}/deactivate`,
    {
      method: "POST",
      body: JSON.stringify({
        confirm_revoke: Boolean(options.confirm_revoke),
        ...(options.reason ? { reason: options.reason } : {}),
      }),
    }
  );
}

export function fetchEligibleBatches(): Promise<EligibleBatch[]> {
  return request<EligibleBatch[]>("/api/admin/assignments/eligible-batches");
}

export function fetchEligibleBatchPapers(
  batchPublicId: string
): Promise<EligibleBatchPaper[]> {
  return request<EligibleBatchPaper[]>(
    `/api/admin/assignments/eligible-batches/${encodeURIComponent(batchPublicId)}/papers`
  );
}

export interface AssignmentFilters {
  search?: string;
  status?: AssignmentStatus;
  centrePublicId?: string;
  batchPublicId?: string;
  sessionPublicId?: string;
  dateFrom?: string;
  dateTo?: string;
  page?: number;
  pageSize?: number;
}

export function fetchAssignments(
  filters: AssignmentFilters = {}
): Promise<PaginatedAssignments> {
  const params = new URLSearchParams();
  if (filters.search) params.set("search", filters.search);
  if (filters.status) params.set("status", filters.status);
  if (filters.centrePublicId) params.set("centre_public_id", filters.centrePublicId);
  if (filters.batchPublicId) params.set("batch_public_id", filters.batchPublicId);
  if (filters.sessionPublicId) params.set("session_public_id", filters.sessionPublicId);
  if (filters.dateFrom) params.set("date_from", filters.dateFrom);
  if (filters.dateTo) params.set("date_to", filters.dateTo);
  params.set("page", String(filters.page ?? 1));
  params.set("page_size", String(filters.pageSize ?? 20));
  return request<PaginatedAssignments>(`/api/admin/assignments?${params.toString()}`);
}

export function fetchAssignmentDetail(
  assignmentPublicId: string
): Promise<AssignmentDetail> {
  return request<AssignmentDetail>(
    `/api/admin/assignments/${encodeURIComponent(assignmentPublicId)}`
  );
}

export function fetchExamSessions(page = 1, pageSize = 50): Promise<PaginatedExamSessions> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return request<PaginatedExamSessions>(`/api/admin/exam-sessions?${params.toString()}`);
}

export function fetchExamSessionDetail(
  sessionPublicId: string
): Promise<ExamSessionWithAssignments> {
  return request<ExamSessionWithAssignments>(
    `/api/admin/exam-sessions/${encodeURIComponent(sessionPublicId)}`
  );
}

export function createExamSessionWithAssignments(
  payload: ExamSessionCreatePayload
): Promise<ExamSessionWithAssignments> {
  return request<ExamSessionWithAssignments>("/api/admin/exam-sessions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function addAssignmentsToSession(
  sessionPublicId: string,
  payload: AddSessionAssignmentsPayload
): Promise<ExamSessionWithAssignments> {
  return request<ExamSessionWithAssignments>(
    `/api/admin/exam-sessions/${encodeURIComponent(sessionPublicId)}/assignments`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function updateExamSession(
  sessionPublicId: string,
  payload: ExamSessionUpdatePayload
): Promise<ExamSessionWithAssignments> {
  return request<ExamSessionWithAssignments>(
    `/api/admin/exam-sessions/${encodeURIComponent(sessionPublicId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export function updateAssignment(
  assignmentPublicId: string,
  payload: AssignmentUpdatePayload
): Promise<AssignmentDetail> {
  return request<AssignmentDetail>(
    `/api/admin/assignments/${encodeURIComponent(assignmentPublicId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export function transitionAssignmentStatus(
  assignmentPublicId: string,
  targetStatus: AssignmentStatus,
  reason?: string
): Promise<AssignmentDetail> {
  return request<AssignmentDetail>(
    `/api/admin/assignments/${encodeURIComponent(assignmentPublicId)}/transition`,
    {
      method: "POST",
      body: JSON.stringify({
        target_status: targetStatus,
        ...(reason ? { reason } : {}),
      }),
    }
  );
}

export function cancelAssignment(
  assignmentPublicId: string,
  reason?: string
): Promise<AssignmentDetail> {
  return request<AssignmentDetail>(
    `/api/admin/assignments/${encodeURIComponent(assignmentPublicId)}/cancel`,
    {
      method: "POST",
      body: JSON.stringify(reason ? { reason } : {}),
    }
  );
}

export function revokeAssignment(
  assignmentPublicId: string,
  reason: string
): Promise<AssignmentDetail> {
  return request<AssignmentDetail>(
    `/api/admin/assignments/${encodeURIComponent(assignmentPublicId)}/revoke`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    }
  );
}

export interface PackageListFilters {
  assignmentPublicId?: string;
  centrePublicId?: string;
  status?: PackageStatus;
  currentOnly?: boolean;
  page?: number;
  pageSize?: number;
}

export function fetchPackages(
  filters: PackageListFilters = {}
): Promise<PaginatedExamPackages> {
  const params = new URLSearchParams();
  if (filters.assignmentPublicId) params.set("assignment_public_id", filters.assignmentPublicId);
  if (filters.centrePublicId) params.set("centre_public_id", filters.centrePublicId);
  if (filters.status) params.set("status", filters.status);
  if (filters.currentOnly) params.set("current_only", "true");
  params.set("page", String(filters.page ?? 1));
  params.set("page_size", String(filters.pageSize ?? 20));
  return request<PaginatedExamPackages>(`/api/admin/packages?${params.toString()}`);
}

export function fetchPackageDetail(packagePublicId: string): Promise<ExamPackageDetail> {
  return request<ExamPackageDetail>(
    `/api/admin/packages/${encodeURIComponent(packagePublicId)}`
  );
}

export function fetchAssignmentPackageVersions(
  assignmentPublicId: string
): Promise<ExamPackageDetail[]> {
  return request<ExamPackageDetail[]>(
    `/api/admin/packages/assignments/${encodeURIComponent(assignmentPublicId)}/versions`
  );
}

export function generateExamPackage(payload: {
  assignment_public_id: string;
  centre_public_id?: string;
  force_regenerate?: boolean;
  regenerate_reason?: string;
}): Promise<ExamPackageDetail> {
  return request<ExamPackageDetail>("/api/admin/packages/generate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function revokeExamPackage(
  packagePublicId: string,
  reason: string
): Promise<ExamPackageDetail> {
  return request<ExamPackageDetail>(
    `/api/admin/packages/${encodeURIComponent(packagePublicId)}/revoke`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    }
  );
}

export function startPackageDownload(
  packagePublicId: string,
  options: { maxChunks?: number } = {}
): Promise<PackageDownload> {
  return request<PackageDownload>(
    `/api/admin/packages/${encodeURIComponent(packagePublicId)}/download/start`,
    {
      method: "POST",
      body: JSON.stringify(
        options.maxChunks !== undefined ? { max_chunks: options.maxChunks } : {}
      ),
    }
  );
}

export function resumePackageDownload(
  packagePublicId: string,
  options: { maxChunks?: number } = {}
): Promise<PackageDownload> {
  return request<PackageDownload>(
    `/api/admin/packages/${encodeURIComponent(packagePublicId)}/download/resume`,
    {
      method: "POST",
      body: JSON.stringify(
        options.maxChunks !== undefined ? { max_chunks: options.maxChunks } : {}
      ),
    }
  );
}

export function verifyExamPackage(
  packagePublicId: string,
  target: "centre" | "central" = "centre"
): Promise<PackageVerification> {
  return request<PackageVerification>(
    `/api/admin/packages/${encodeURIComponent(packagePublicId)}/verify`,
    {
      method: "POST",
      body: JSON.stringify({ target }),
    }
  );
}

export function checkAssignmentReadiness(
  assignmentPublicId: string
): Promise<PackageReadiness> {
  return request<PackageReadiness>(
    `/api/admin/packages/assignments/${encodeURIComponent(assignmentPublicId)}/readiness`,
    {
      method: "POST",
      body: JSON.stringify({}),
    }
  );
}

export function fetchDistributions(): Promise<PaperDistribution[]> {
  return request<PaperDistribution[]>("/api/admin/distributions");
}

export function sealPaperForCentre(
  paper_id: number,
  centre_code: string
): Promise<PaperDistribution> {
  return request<PaperDistribution>("/api/admin/distributions", {
    method: "POST",
    body: JSON.stringify({ paper_id, centre_code }),
  });
}

export function fetchKeyCustodianRoster(): Promise<KeyCustodianRoster> {
  return request<KeyCustodianRoster>("/api/admin/key-release/roster");
}

export function fetchKeyReleaseSessions(): Promise<KeyReleaseSession[]> {
  return request<KeyReleaseSession[]>("/api/admin/key-release/sessions");
}

export function openKeyReleaseSession(distribution_uid: string): Promise<KeyReleaseSession> {
  return request<KeyReleaseSession>("/api/admin/key-release/sessions", {
    method: "POST",
    body: JSON.stringify({ distribution_uid }),
  });
}

export function contributeKeyShare(
  sessionUid: string,
  share: string
): Promise<KeyReleaseSession> {
  return request<KeyReleaseSession>(
    `/api/admin/key-release/sessions/${encodeURIComponent(sessionUid)}/contribute`,
    {
      method: "POST",
      body: JSON.stringify({ share }),
    }
  );
}

export function reconstructAndRelease(
  sessionUid: string
): Promise<ReconstructReleaseResult> {
  return request<ReconstructReleaseResult>(
    `/api/admin/key-release/sessions/${encodeURIComponent(sessionUid)}/reconstruct-release`,
    {
      method: "POST",
    }
  );
}

export function fetchAuditLogs(page = 1, pageSize = 25): Promise<PaginatedAuditLogs> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return request<PaginatedAuditLogs>(`/api/admin/audit-logs?${params.toString()}`);
}

export function fetchGenerationConfigs(): Promise<GenerationConfig[]> {
  return request<GenerationConfig[]>("/api/admin/generation-configs");
}

export function createGenerationConfig(
  payload: GenerationConfigCreatePayload
): Promise<GenerationConfig> {
  return request<GenerationConfig>("/api/admin/generation-configs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function startBatchGeneration(
  config_public_id: string,
  seed?: number
): Promise<BatchEnqueueResponse> {
  return request<BatchEnqueueResponse>("/api/admin/batches/generate", {
    method: "POST",
    body: JSON.stringify({
      config_public_id,
      ...(seed !== undefined ? { seed } : {}),
    }),
  });
}

export function fetchGenerationJobs(): Promise<JobStatusInfo[]> {
  return request<JobStatusInfo[]>("/api/admin/jobs");
}

export function fetchJobStatus(jobPublicId: string): Promise<JobStatusInfo> {
  return request<JobStatusInfo>(
    `/api/admin/jobs/${encodeURIComponent(jobPublicId)}`
  );
}

export function cancelGenerationJob(jobPublicId: string): Promise<JobStatusInfo> {
  return request<JobStatusInfo>(
    `/api/admin/jobs/${encodeURIComponent(jobPublicId)}/cancel`,
    { method: "POST" }
  );
}

export function fetchPaperBatches(): Promise<PaperBatchSummary[]> {
  return request<PaperBatchSummary[]>("/api/admin/batches");
}

export function fetchPaperBatchDetail(
  batchPublicId: string
): Promise<PaperBatchDetail> {
  return request<PaperBatchDetail>(
    `/api/admin/batches/${encodeURIComponent(batchPublicId)}`
  );
}

export function fetchBatchPaperDetail(
  paperPublicId: string
): Promise<BatchPaperDetail> {
  return request<BatchPaperDetail>(
    `/api/admin/batch-papers/${encodeURIComponent(paperPublicId)}`
  );
}

export function verifyBatchPaper(
  paperPublicId: string
): Promise<ExtendedPaperVerifyResult> {
  return request<ExtendedPaperVerifyResult>(
    `/api/admin/batch-papers/${encodeURIComponent(paperPublicId)}/verify`,
    { method: "POST" }
  );
}

export function provisionCentreAuthCode(payload: {
  assignment_public_id: string;
  centre_public_id: string;
  ttl_seconds?: number;
}): Promise<import("./types").CentreAuthCodeProvisionResponse> {
  return request<import("./types").CentreAuthCodeProvisionResponse>(
    "/api/admin/releases/auth-codes",
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function fetchCentreAuthCodes(
  assignmentPublicId?: string
): Promise<import("./types").CentreAuthCode[]> {
  const params = new URLSearchParams();
  if (assignmentPublicId) params.set("assignment_public_id", assignmentPublicId);
  const qs = params.toString();
  return request<import("./types").CentreAuthCode[]>(
    `/api/admin/releases/auth-codes${qs ? `?${qs}` : ""}`
  );
}

export function revokeCentreAuthCode(
  codePublicId: string,
  reason: string,
  centrePublicId?: string
): Promise<import("./types").CentreAuthCode> {
  return request<import("./types").CentreAuthCode>(
    `/api/admin/releases/auth-codes/${encodeURIComponent(codePublicId)}/revoke`,
    {
      method: "POST",
      body: JSON.stringify({
        reason,
        ...(centrePublicId ? { centre_public_id: centrePublicId } : {}),
      }),
    }
  );
}

export function validateCentreAuthCode(payload: {
  assignment_public_id: string;
  centre_public_id: string;
  authorization_code: string;
}): Promise<import("./types").AssignmentRelease> {
  return request<import("./types").AssignmentRelease>(
    "/api/admin/releases/validate-code",
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function fetchAssignmentReleases(
  assignmentPublicId?: string
): Promise<import("./types").AssignmentRelease[]> {
  const params = new URLSearchParams();
  if (assignmentPublicId) params.set("assignment_public_id", assignmentPublicId);
  const qs = params.toString();
  return request<import("./types").AssignmentRelease[]>(
    `/api/admin/releases${qs ? `?${qs}` : ""}`
  );
}

export function fetchReleaseForAssignment(
  assignmentPublicId: string
): Promise<import("./types").AssignmentRelease> {
  return request<import("./types").AssignmentRelease>(
    `/api/admin/releases/assignments/${encodeURIComponent(assignmentPublicId)}`
  );
}

export function submitReleaseCustodianShare(
  releasePublicId: string,
  payload: {
    share: string;
    assignment_public_id?: string;
    centre_public_id?: string;
  }
): Promise<import("./types").AssignmentRelease> {
  return request<import("./types").AssignmentRelease>(
    `/api/admin/releases/${encodeURIComponent(releasePublicId)}/shares`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function triggerReleaseUnlock(
  releasePublicId: string,
  payload: { assignment_public_id?: string; centre_public_id?: string } = {}
): Promise<import("./types").AssignmentRelease> {
  return request<import("./types").AssignmentRelease>(
    `/api/admin/releases/${encodeURIComponent(releasePublicId)}/unlock`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function revokeAssignmentRelease(
  releasePublicId: string,
  reason: string,
  centrePublicId?: string
): Promise<import("./types").AssignmentRelease> {
  return request<import("./types").AssignmentRelease>(
    `/api/admin/releases/${encodeURIComponent(releasePublicId)}/revoke`,
    {
      method: "POST",
      body: JSON.stringify({
        reason,
        ...(centrePublicId ? { centre_public_id: centrePublicId } : {}),
      }),
    }
  );
}

export function rearmAssignmentRelease(
  releasePublicId: string,
  reason: string,
  centrePublicId?: string
): Promise<import("./types").AssignmentRelease> {
  return request<import("./types").AssignmentRelease>(
    `/api/admin/releases/${encodeURIComponent(releasePublicId)}/rearm`,
    {
      method: "POST",
      body: JSON.stringify({
        reason,
        ...(centrePublicId ? { centre_public_id: centrePublicId } : {}),
      }),
    }
  );
}

export function candidateLogin(
  payload: {
    assignment_public_id: string;
    centre_code: string;
    roll_number: string;
    passcode: string;
  },
  deviceToken?: string
): Promise<import("./types").CandidateExamState> {
  return request<import("./types").CandidateExamState>("/api/cbt/login", {
    method: "POST",
    body: JSON.stringify(payload),
    ...(deviceToken ? { headers: { "X-Device-Token": deviceToken } } : {}),
  });
}

export function candidateLogout(): Promise<{ message: string }> {
  return request<{ message: string }>("/api/cbt/logout", { method: "POST" });
}

export function fetchCandidateState(): Promise<import("./types").CandidateExamState> {
  return request<import("./types").CandidateExamState>("/api/cbt/me");
}

export function fetchCandidateQuestion(
  questionIndex: number
): Promise<import("./types").CandidateQuestion> {
  return request<import("./types").CandidateQuestion>(
    `/api/cbt/questions/${questionIndex}`
  );
}

export function saveCandidateAnswer(payload: {
  question_index: number;
  question_ref: string;
  selected_slot_index: number;
  revision: number;
  client_request_id: string;
}): Promise<import("./types").CandidateSaveAnswerResponse> {
  return request<import("./types").CandidateSaveAnswerResponse>("/api/cbt/answers", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function submitCandidateExam(
  clientRequestId: string
): Promise<import("./types").CandidateSubmitResponse> {
  return request<import("./types").CandidateSubmitResponse>("/api/cbt/submit", {
    method: "POST",
    body: JSON.stringify({ client_request_id: clientRequestId }),
  });
}

export function provisionCandidateRoster(payload: {
  assignment_public_id: string;
  centre_public_id: string;
  candidates: Array<{
    roll_number: string;
    full_name: string;
    seat_label?: string;
    passcode: string;
  }>;
}): Promise<import("./types").CandidateMonitorItem[]> {
  return request<import("./types").CandidateMonitorItem[]>("/api/admin/cbt/roster", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function fetchCandidateMonitoring(
  assignmentPublicId: string
): Promise<import("./types").CandidateMonitorItem[]> {
  return request<import("./types").CandidateMonitorItem[]>(
    `/api/admin/cbt/assignments/${encodeURIComponent(assignmentPublicId)}/candidates`
  );
}

export function extendCandidateDeadline(
  candidatePublicId: string,
  extraMinutes: number,
  reason: string
): Promise<import("./types").CandidateMonitorItem> {
  return request<import("./types").CandidateMonitorItem>(
    `/api/admin/cbt/candidates/${encodeURIComponent(candidatePublicId)}/extend-time`,
    {
      method: "POST",
      body: JSON.stringify({ extra_minutes: extraMinutes, reason }),
    }
  );
}

export function fetchCandidateVariantMapping(
  candidatePublicId: string
): Promise<import("./types").CandidateVariantAudit> {
  return request<import("./types").CandidateVariantAudit>(
    `/api/admin/cbt/candidates/${encodeURIComponent(candidatePublicId)}/variant-mapping`
  );
}

export function triggerEncryptedBackup(
  assignmentPublicId: string
): Promise<import("./types").EncryptedAnswerBackup> {
  return request<import("./types").EncryptedAnswerBackup>("/api/admin/cbt/backups", {
    method: "POST",
    body: JSON.stringify({ assignment_public_id: assignmentPublicId }),
  });
}

export function fetchBackups(
  assignmentPublicId: string
): Promise<import("./types").EncryptedAnswerBackup[]> {
  return request<import("./types").EncryptedAnswerBackup[]>(
    `/api/admin/cbt/backups/${encodeURIComponent(assignmentPublicId)}`
  );
}

export function provisionAnswerKey(
  assignmentPublicId: string
): Promise<import("./types").AnswerKeyStatus> {
  return request<import("./types").AnswerKeyStatus>("/api/admin/cbt/answer-key/provision", {
    method: "POST",
    body: JSON.stringify({ assignment_public_id: assignmentPublicId }),
  });
}

export function fetchAnswerKeyStatus(
  assignmentPublicId: string
): Promise<import("./types").AnswerKeyStatus> {
  return request<import("./types").AnswerKeyStatus>(
    `/api/admin/cbt/answer-key/${encodeURIComponent(assignmentPublicId)}`
  );
}

export function submitAnswerKeyShare(
  assignmentPublicId: string,
  share: string
): Promise<import("./types").AnswerKeyStatus> {
  return request<import("./types").AnswerKeyStatus>(
    `/api/admin/cbt/answer-key/${encodeURIComponent(assignmentPublicId)}/shares`,
    {
      method: "POST",
      body: JSON.stringify({ share }),
    }
  );
}

export function unlockAndScoreAnswerKey(
  assignmentPublicId: string
): Promise<import("./types").AnswerKeyStatus> {
  return request<import("./types").AnswerKeyStatus>(
    `/api/admin/cbt/answer-key/${encodeURIComponent(assignmentPublicId)}/unlock`,
    { method: "POST" }
  );
}

export function exportSyncBundle(
  assignmentPublicId: string
): Promise<import("./types").SyncBundleInfo> {
  return request<import("./types").SyncBundleInfo>("/api/admin/cbt/sync/export", {
    method: "POST",
    body: JSON.stringify({ assignment_public_id: assignmentPublicId }),
  });
}

export function importSyncBundle(
  assignmentPublicId: string,
  storagePath?: string,
  bundleJson?: string
): Promise<import("./types").SyncBundleInfo> {
  return request<import("./types").SyncBundleInfo>("/api/admin/cbt/sync/import", {
    method: "POST",
    body: JSON.stringify({
      assignment_public_id: assignmentPublicId,
      ...(storagePath ? { storage_path: storagePath } : {}),
      ...(bundleJson ? { bundle_json: bundleJson } : {}),
    }),
  });
}

export function fetchSyncBundles(
  assignmentPublicId: string
): Promise<import("./types").SyncBundleInfo[]> {
  return request<import("./types").SyncBundleInfo[]>(
    `/api/admin/cbt/sync/${encodeURIComponent(assignmentPublicId)}`
  );
}

export function fetchSyncConflicts(
  assignmentPublicId: string
): Promise<import("./types").SyncConflictItem[]> {
  return request<import("./types").SyncConflictItem[]>(
    `/api/admin/cbt/sync/${encodeURIComponent(assignmentPublicId)}/conflicts`
  );
}

export function fetchImportedAuditLogs(
  assignmentPublicId: string
): Promise<import("./types").ImportedAuditItem[]> {
  return request<import("./types").ImportedAuditItem[]>(
    `/api/admin/cbt/sync/${encodeURIComponent(assignmentPublicId)}/imported-audit`
  );
}

export function fetchCentreDevices(
  centrePublicId: string
): Promise<import("./types").CentreDevice[]> {
  return request<import("./types").CentreDevice[]>(
    `/api/admin/centres/${encodeURIComponent(centrePublicId)}/devices`
  );
}

export function enrolCentreDevice(
  centrePublicId: string,
  deviceLabel: string
): Promise<import("./types").CentreDeviceEnrolled> {
  return request<import("./types").CentreDeviceEnrolled>(
    `/api/admin/centres/${encodeURIComponent(centrePublicId)}/devices`,
    {
      method: "POST",
      body: JSON.stringify({ device_label: deviceLabel }),
    }
  );
}

export function revokeCentreDevice(
  centrePublicId: string,
  devicePublicId: string,
  reason: string
): Promise<import("./types").CentreDevice> {
  return request<import("./types").CentreDevice>(
    `/api/admin/centres/${encodeURIComponent(centrePublicId)}/devices/${encodeURIComponent(devicePublicId)}/revoke`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    }
  );
}

export function fetchCandidateShareConfig(): Promise<{ candidate_share_enabled: boolean }> {
  return request<{ candidate_share_enabled: boolean }>("/api/cbt/share-config");
}

export function reportQuestionLeak(payload: {
  question_public_id: string;
  paper_public_id?: string;
  source: import("./types").LeakReportSource;
  client_request_id: string;
  reason?: string;
}): Promise<import("./types").LeakReportInfo> {
  return request<import("./types").LeakReportInfo>("/api/leak-reports", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function fetchLeakReports(
  statusFilter?: import("./types").LeakReportStatus,
  resolvedOnly?: boolean
): Promise<import("./types").LeakReportInfo[]> {
  const params = new URLSearchParams();
  if (statusFilter) params.set("status", statusFilter);
  if (resolvedOnly) params.set("resolved_only", "true");
  const qs = params.toString();
  return request<import("./types").LeakReportInfo[]>(
    `/api/admin/leak-reports${qs ? `?${qs}` : ""}`
  );
}

export function manualLockPaper(
  paperId: number,
  reason: string,
  clientRequestId: string
): Promise<import("./types").LeakReportInfo> {
  return request<import("./types").LeakReportInfo>(`/api/admin/papers/${paperId}/lock`, {
    method: "POST",
    body: JSON.stringify({ reason, client_request_id: clientRequestId }),
  });
}

export function manualLockBatchPaper(
  paperPublicId: string,
  reason: string,
  clientRequestId: string
): Promise<import("./types").LeakReportInfo> {
  return request<import("./types").LeakReportInfo>(
    `/api/admin/batch-papers/${encodeURIComponent(paperPublicId)}/lock`,
    {
      method: "POST",
      body: JSON.stringify({ reason, client_request_id: clientRequestId }),
    }
  );
}

export function unlockLeakWithReplacement(
  reportPublicId: string,
  replacementQuestionPublicId: string,
  reason: string,
  editToken?: string
): Promise<import("./types").LeakUnlockResult> {
  return request<import("./types").LeakUnlockResult>(
    `/api/admin/leak-reports/${encodeURIComponent(reportPublicId)}/unlock-with-replacement`,
    {
      method: "POST",
      headers: editToken ? { "X-Admin-Edit-Token": editToken } : undefined,
      body: JSON.stringify({
        replacement_question_public_id: replacementQuestionPublicId,
        reason,
      }),
    }
  );
}

export function unlockLeakFalseAlarm(
  reportPublicId: string,
  reason: string,
  editToken?: string
): Promise<import("./types").LeakUnlockResult> {
  return request<import("./types").LeakUnlockResult>(
    `/api/admin/leak-reports/${encodeURIComponent(reportPublicId)}/unlock-false-alarm`,
    {
      method: "POST",
      headers: editToken ? { "X-Admin-Edit-Token": editToken } : undefined,
      body: JSON.stringify({ reason }),
    }
  );
}

export function fetchAdminTotpStatus(): Promise<import("./types").TotpStatus> {
  return request<import("./types").TotpStatus>("/api/admin/totp/status");
}

export function startAdminTotpEnrollment(): Promise<import("./types").TotpEnrollStart> {
  return request<import("./types").TotpEnrollStart>("/api/admin/totp/enroll/start", {
    method: "POST",
  });
}

export function confirmAdminTotpEnrollment(
  totpCode: string
): Promise<import("./types").TotpEnrollConfirm> {
  return request<import("./types").TotpEnrollConfirm>("/api/admin/totp/enroll/confirm", {
    method: "POST",
    body: JSON.stringify({ totp_code: totpCode }),
  });
}

export function issueAdminStepupToken(payload: {
  password: string;
  totp_code?: string;
  recovery_code?: string;
  paper_ref?: string;
  target_ref?: string;
  scope_type?: import("./types").StepupScopeType;
}): Promise<import("./types").StepupIssueResponse> {
  return request<import("./types").StepupIssueResponse>("/api/admin/stepup/issue", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function bulkUnlockLeakFalseAlarm(
  reportPublicIds: string[],
  reason: string,
  editToken?: string
): Promise<import("./types").BulkFalseAlarmResult> {
  return request<import("./types").BulkFalseAlarmResult>(
    "/api/admin/leak-reports/bulk-false-alarm",
    {
      method: "POST",
      headers: editToken ? { "X-Admin-Edit-Token": editToken } : undefined,
      body: JSON.stringify({
        report_public_ids: reportPublicIds,
        reason,
      }),
    }
  );
}

export function fetchAdminSecurityAlerts(params?: {
  includeAcknowledged?: boolean;
  eventType?: string;
  dateFrom?: string;
  dateTo?: string;
  limit?: number;
}): Promise<import("./types").AdminSecurityAlert[]> {
  const qs = new URLSearchParams();
  if (params?.includeAcknowledged) qs.set("include_acknowledged", "true");
  if (params?.eventType) qs.set("event_type", params.eventType);
  if (params?.dateFrom) qs.set("date_from", params.dateFrom);
  if (params?.dateTo) qs.set("date_to", params.dateTo);
  if (params?.limit) qs.set("limit", String(params.limit));
  const query = qs.toString();
  return request<import("./types").AdminSecurityAlert[]>(
    `/api/admin/security-alerts${query ? `?${query}` : ""}`
  );
}

export function fetchAdminSecurityAlertCounts(): Promise<
  import("./types").AdminSecurityAlertCounts
> {
  return request<import("./types").AdminSecurityAlertCounts>("/api/admin/security-alerts/counts");
}

export function acknowledgeSecurityAlerts(
  alertIds: string[],
  note?: string
): Promise<import("./types").AlertAcknowledgeBatchResult> {
  return request<import("./types").AlertAcknowledgeBatchResult>(
    "/api/admin/security-alerts/acknowledge",
    {
      method: "POST",
      body: JSON.stringify({
        alert_ids: alertIds,
        ...(note && note.trim() ? { note: note.trim() } : {}),
      }),
    }
  );
}

export function acknowledgeSingleSecurityAlert(
  alertId: string,
  note?: string
): Promise<import("./types").AlertAcknowledgeBatchResult> {
  return request<import("./types").AlertAcknowledgeBatchResult>(
    `/api/admin/security-alerts/${encodeURIComponent(alertId)}/acknowledge`,
    {
      method: "POST",
      body: JSON.stringify({
        ...(note && note.trim() ? { note: note.trim() } : {}),
      }),
    }
  );
}

export function adminInsertPaperQuestion(
  paperRef: string,
  payload: QuestionPayload,
  editToken: string
): Promise<Question> {
  return request<Question>(
    `/api/admin/papers/${encodeURIComponent(paperRef)}/questions`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify(payload),
    }
  );
}

export function adminEditPaperQuestion(
  paperRef: string,
  questionRef: string,
  payload: QuestionPayload,
  editToken: string
): Promise<Question> {
  return request<Question>(
    `/api/admin/papers/${encodeURIComponent(paperRef)}/questions/${encodeURIComponent(questionRef)}`,
    {
      method: "PUT",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify(payload),
    }
  );
}

export function adminDeletePaperQuestion(
  paperRef: string,
  questionRef: string,
  editToken: string
): Promise<{ message: string; paper_public_id: string }> {
  return request<{ message: string; paper_public_id: string }>(
    `/api/admin/papers/${encodeURIComponent(paperRef)}/questions/${encodeURIComponent(questionRef)}`,
    {
      method: "DELETE",
      headers: { "X-Admin-Edit-Token": editToken },
    }
  );
}

export function fetchPaperQuestionCap(): Promise<import("./types").PaperQuestionCapInfo> {
  return request<import("./types").PaperQuestionCapInfo>("/api/admin/settings/paper-question-cap");
}

export function updatePaperQuestionCap(
  paperQuestionCap: number,
  editToken: string
): Promise<import("./types").PaperQuestionCapInfo> {
  return request<import("./types").PaperQuestionCapInfo>("/api/admin/settings/paper-question-cap", {
    method: "PUT",
    headers: { "X-Admin-Edit-Token": editToken },
    body: JSON.stringify({ paper_question_cap: paperQuestionCap }),
  });
}

export function fetchInvestigationOverview(): Promise<import("./types").LeakInvestigationOverview> {
  return request<import("./types").LeakInvestigationOverview>("/api/admin/investigations/overview");
}

export function fetchInvestigationCases(filters?: {
  status?: string;
  question_public_id?: string;
  paper_public_id?: string;
  reporter?: string;
  method?: string;
  date_from?: string;
}): Promise<import("./types").LeakInvestigationSummary[]> {
  const params = new URLSearchParams();
  if (filters?.status) params.set("status", filters.status);
  if (filters?.question_public_id) params.set("question_public_id", filters.question_public_id);
  if (filters?.paper_public_id) params.set("paper_public_id", filters.paper_public_id);
  if (filters?.reporter) params.set("reporter", filters.reporter);
  if (filters?.method) params.set("method", filters.method);
  if (filters?.date_from) params.set("date_from", filters.date_from);
  const qs = params.toString();
  return request<import("./types").LeakInvestigationSummary[]>(
    `/api/admin/investigations/cases${qs ? `?${qs}` : ""}`
  );
}

export function fetchInvestigationCaseDetail(
  casePublicId: string
): Promise<import("./types").LeakInvestigationDetail> {
  return request<import("./types").LeakInvestigationDetail>(
    `/api/admin/investigations/cases/${encodeURIComponent(casePublicId)}`
  );
}

export function detectQuestionLeak(payload: {
  case_public_id?: string;
  suspected_text: string;
  suspected_options?: string[];
  question_position?: number;
  threshold?: number;
  open_case_if_missing?: boolean;
}): Promise<import("./types").DetectLeakResponse> {
  return request<import("./types").DetectLeakResponse>("/api/admin/investigations/detect", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function transitionInvestigationCase(
  casePublicId: string,
  payload: {
    target_status: import("./types").InvestigationStatus;
    reason?: string;
    confidence?: import("./types").InvestigationConfidence;
    suspected_source?: string;
  },
  editToken?: string
): Promise<import("./types").LeakInvestigationDetail> {
  return request<import("./types").LeakInvestigationDetail>(
    `/api/admin/investigations/cases/${encodeURIComponent(casePublicId)}/transition`,
    {
      method: "POST",
      headers: editToken ? { "X-Admin-Edit-Token": editToken } : undefined,
      body: JSON.stringify(payload),
    }
  );
}

export function addInvestigationNote(
  casePublicId: string,
  payload: {
    note_kind: "GENERAL" | "SUPPORTING" | "CONTRADICTING" | "FINDING";
    body: string;
    confidence?: import("./types").InvestigationConfidence;
  }
): Promise<import("./types").InvestigationNote> {
  return request<import("./types").InvestigationNote>(
    `/api/admin/investigations/cases/${encodeURIComponent(casePublicId)}/notes`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function uploadInvestigationEvidence(
  casePublicId: string,
  payload: {
    evidence_type: import("./types").EvidenceType;
    title: string;
    filename?: string;
    content_b64?: string;
    text_content?: string;
    external_url?: string;
  }
): Promise<import("./types").InvestigationEvidence> {
  return request<import("./types").InvestigationEvidence>(
    `/api/admin/investigations/cases/${encodeURIComponent(casePublicId)}/evidence`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function getInvestigationEvidenceDownloadUrl(
  casePublicId: string,
  evidencePublicId: string
): string {
  return `/api/admin/investigations/cases/${encodeURIComponent(casePublicId)}/evidence/${encodeURIComponent(evidencePublicId)}/download`;
}

export function fetchQuestionProvenance(
  questionPublicId: string
): Promise<import("./types").QuestionProvenance> {
  return request<import("./types").QuestionProvenance>(
    `/api/admin/investigations/provenance/questions/${encodeURIComponent(questionPublicId)}`
  );
}

export function confirmLeakOnCase(
  casePublicId: string,
  payload: {
    disposition: "QUARANTINED" | "PERMANENTLY_BLOCKED";
    reason: string;
    question_public_id?: string;
    version_number?: number;
  },
  editToken: string
): Promise<import("./types").ConfirmLeakResponse> {
  return request<import("./types").ConfirmLeakResponse>(
    `/api/admin/investigations/cases/${encodeURIComponent(casePublicId)}/confirm-leak`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify(payload),
    }
  );
}

export function fetchCompromisedOverview(): Promise<import("./types").CompromisedOverview> {
  return request<import("./types").CompromisedOverview>(
    "/api/admin/compromised-questions/overview"
  );
}

export function fetchCompromisedQuestions(filters?: {
  security_status?: string;
  topic_id?: number;
  setter?: string;
  date_from?: string;
  paper_public_id?: string;
}): Promise<import("./types").CompromisedQuestionSummary[]> {
  const params = new URLSearchParams();
  if (filters?.security_status) params.set("security_status", filters.security_status);
  if (filters?.topic_id) params.set("topic_id", String(filters.topic_id));
  if (filters?.setter) params.set("setter", filters.setter);
  if (filters?.date_from) params.set("date_from", filters.date_from);
  if (filters?.paper_public_id) params.set("paper_public_id", filters.paper_public_id);
  const qs = params.toString();
  return request<import("./types").CompromisedQuestionSummary[]>(
    `/api/admin/compromised-questions${qs ? `?${qs}` : ""}`
  );
}

export function fetchCompromisedQuestionDetail(
  questionPublicId: string
): Promise<import("./types").CompromisedQuestionDetail> {
  return request<import("./types").CompromisedQuestionDetail>(
    `/api/admin/compromised-questions/${encodeURIComponent(questionPublicId)}`
  );
}

export function clearFalseAlarmQuestionSecurity(
  questionPublicId: string,
  reason: string,
  editToken: string
): Promise<import("./types").CompromisedQuestionDetail> {
  return request<import("./types").CompromisedQuestionDetail>(
    `/api/admin/compromised-questions/${encodeURIComponent(questionPublicId)}/clear-false-alarm`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({ reason }),
    }
  );
}

export function permanentlyBlockQuestion(
  questionPublicId: string,
  reason: string,
  editToken: string
): Promise<import("./types").CompromisedQuestionDetail> {
  return request<import("./types").CompromisedQuestionDetail>(
    `/api/admin/compromised-questions/${encodeURIComponent(questionPublicId)}/permanently-block`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({ reason }),
    }
  );
}

export function clearDuplicateFlagOnReplacement(
  replacementPublicId: string,
  reason: string,
  editToken: string
): Promise<{ replacement_public_id: string; duplicate_flag_status: string; clear_reason: string }> {
  return request(
    `/api/admin/compromised-questions/replacements/${encodeURIComponent(replacementPublicId)}/clear-duplicate-flag`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({ reason }),
    }
  );
}

export function approveCompromisedReplacement(
  replacementPublicId: string,
  reason: string,
  editToken: string
): Promise<Record<string, unknown>> {
  return request(
    `/api/admin/compromised-questions/replacements/${encodeURIComponent(replacementPublicId)}/approve`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({ reason }),
    }
  );
}

export function rejectCompromisedReplacement(
  replacementPublicId: string,
  reason: string,
  editToken: string
): Promise<Record<string, unknown>> {
  return request(
    `/api/admin/compromised-questions/replacements/${encodeURIComponent(replacementPublicId)}/reject`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({ reason }),
    }
  );
}

// --- Task 7: Replacement Question & Examination Recovery Workflow ---

export function fetchSetterReplacementRequests(): Promise<
  import("./types").SetterReplacementRequest[]
> {
  return request<import("./types").SetterReplacementRequest[]>(
    "/api/questions/replacement-requests"
  );
}

export function submitReplacementQuestion(
  payload: QuestionPayload
): Promise<SetterQuestion> {
  return request<SetterQuestion>("/api/questions/replacements", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function fetchRecoveryOverview(): Promise<import("./types").RecoveryOverview> {
  return request<import("./types").RecoveryOverview>("/api/admin/recovery-cases/overview");
}

export function fetchRecoveryCases(
  status?: import("./types").RecoveryStatus | ""
): Promise<import("./types").RecoveryCaseSummary[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  return request<import("./types").RecoveryCaseSummary[]>(
    `/api/admin/recovery-cases${qs}`
  );
}

export function fetchRecoveryCaseDetail(
  casePublicId: string
): Promise<import("./types").RecoveryCaseDetail> {
  return request<import("./types").RecoveryCaseDetail>(
    `/api/admin/recovery-cases/${encodeURIComponent(casePublicId)}`
  );
}

export function requestRecoveryReplacement(
  casePublicId: string,
  payload: { setter_username?: string; note?: string }
): Promise<import("./types").SetterReplacementRequest> {
  return request<import("./types").SetterReplacementRequest>(
    `/api/admin/recovery-cases/${encodeURIComponent(casePublicId)}/request-replacement`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function approveRecoveryReplacement(
  casePublicId: string,
  replacementPublicId: string,
  reason: string,
  editToken: string
): Promise<import("./types").RecoveryCaseDetail> {
  return request<import("./types").RecoveryCaseDetail>(
    `/api/admin/recovery-cases/${encodeURIComponent(casePublicId)}/approve-replacement`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({
        replacement_public_id: replacementPublicId,
        reason,
      }),
    }
  );
}

export function rejectRecoveryReplacement(
  casePublicId: string,
  replacementPublicId: string,
  reason: string,
  editToken: string
): Promise<import("./types").RecoveryCaseDetail> {
  return request<import("./types").RecoveryCaseDetail>(
    `/api/admin/recovery-cases/${encodeURIComponent(casePublicId)}/reject-replacement`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({
        replacement_public_id: replacementPublicId,
        reason,
      }),
    }
  );
}

export function regenerateRecoveryPaper(
  casePublicId: string,
  editToken: string,
  regenerationMode: import("./types").RegenerationMode = "MINIMAL_CHANGE"
): Promise<import("./types").RecoveryCaseDetail> {
  return request<import("./types").RecoveryCaseDetail>(
    `/api/admin/recovery-cases/${encodeURIComponent(casePublicId)}/regenerate`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({ regeneration_mode: regenerationMode }),
    }
  );
}

export function fetchLeakedPapers(): Promise<import("./types").LeakedPaperReport[]> {
  return request<import("./types").LeakedPaperReport[]>("/api/admin/leak-reports/leaked-papers");
}

export function fetchLeakSetterScope(): Promise<import("./types").LeakSetterScopeInfo> {
  return request<import("./types").LeakSetterScopeInfo>("/api/admin/settings/leak-setter-scope");
}

export function updateLeakSetterScope(
  leakSetterScope: import("./types").LeakSetterScopeValue,
  reason?: string
): Promise<import("./types").LeakSetterScopeInfo> {
  return request<import("./types").LeakSetterScopeInfo>("/api/admin/settings/leak-setter-scope", {
    method: "PUT",
    body: JSON.stringify({
      leak_setter_scope: leakSetterScope,
      reason: reason || null,
    }),
  });
}

export function fetchSetterLimitViolations(filters?: {
  status?: string;
  violationType?: string;
  paperPublicId?: string;
  setterUsername?: string;
}): Promise<import("./types").SetterLimitViolation[]> {
  const params = new URLSearchParams();
  if (filters?.status) params.set("status", filters.status);
  if (filters?.violationType) params.set("violation_type", filters.violationType);
  if (filters?.paperPublicId) params.set("paper_public_id", filters.paperPublicId);
  if (filters?.setterUsername) params.set("setter_username", filters.setterUsername);
  const qs = params.toString() ? `?${params.toString()}` : "";
  return request<import("./types").SetterLimitViolation[]>(`/api/admin/violations${qs}`);
}

export function triggerViolationScan(): Promise<import("./types").ViolationScanResult> {
  return request<import("./types").ViolationScanResult>("/api/admin/violations/scan", {
    method: "POST",
  });
}

export function acknowledgeSetterLimitViolation(
  violationPublicId: string,
  reason: string,
  editToken: string
): Promise<import("./types").SetterLimitViolation> {
  return request<import("./types").SetterLimitViolation>(
    `/api/admin/violations/${encodeURIComponent(violationPublicId)}/acknowledge`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({ reason }),
    }
  );
}

export function falseAlarmSetterLimitViolation(
  violationPublicId: string,
  reason: string,
  editToken: string
): Promise<import("./types").SetterLimitViolation> {
  return request<import("./types").SetterLimitViolation>(
    `/api/admin/violations/${encodeURIComponent(violationPublicId)}/false-alarm`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({ reason }),
    }
  );
}

export function packageAndPrepareRecovery(
  casePublicId: string,
  activeExamPolicy: import("./types").ActiveExamRecoveryPolicy,
  reason: string,
  editToken: string
): Promise<import("./types").RecoveryCaseDetail> {
  return request<import("./types").RecoveryCaseDetail>(
    `/api/admin/recovery-cases/${encodeURIComponent(casePublicId)}/package-and-prepare`,
    {
      method: "POST",
      headers: { "X-Admin-Edit-Token": editToken },
      body: JSON.stringify({
        active_exam_policy: activeExamPolicy,
        reason,
      }),
    }
  );
}
