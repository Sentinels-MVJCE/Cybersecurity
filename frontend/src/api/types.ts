export type UserRole = "SETTER" | "ADMIN";
export type Difficulty = "EASY" | "MEDIUM" | "HARD";
export type QuestionStatus = "PENDING" | "APPROVED" | "REJECTED" | "LOCKED" | "LEAKED";
export type QuestionSecurityStatus =
  | "ACTIVE"
  | "SUSPECTED"
  | "QUARANTINED"
  | "PERMANENTLY_BLOCKED"
  | "REPLACED";
export type LeakReportSource = "SHARE_CLICK" | "ADMIN_MANUAL" | "CANDIDATE_CLICK";
export type LeakReportStatus = "ACTIVE_LOCK" | "RESOLVED_REPLACED" | "RESOLVED_FALSE_ALARM";
export type CorrectOption = "A" | "B" | "C" | "D";
export type DistributionStatus = "SEALED" | "RELEASED" | "REVOKED";
export type KeySessionStatus = "OPEN" | "AUTHORIZED" | "RELEASED" | "EXPIRED";
export type AssignmentStatus =
  | "DRAFT"
  | "SCHEDULED"
  | "ACTIVE"
  | "COMPLETED"
  | "CANCELLED"
  | "REVOKED";

export interface User {
  username: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface Topic {
  id: number;
  name: string;
  is_active: boolean;
}

export interface TopicAdmin {
  id: number;
  name: string;
  is_active: boolean;
  question_count: number;
  created_by_username: string | null;
  created_at: string;
}

export interface SetterSummary {
  username: string;
  is_active: boolean;
  created_at: string;
}

export interface SetterQuestion {
  public_id: string;
  setter_username?: string;
  topic_id: number;
  topic_name: string;
  difficulty: Difficulty;
  text: string;
  option_a: string;
  option_b: string;
  option_c: string;
  option_d: string;
  correct_option: CorrectOption;
  status: QuestionStatus;
  rejection_reason: string | null;
  replaces_question_public_id?: string | null;
  recovery_case_public_id?: string | null;
  replacement_workflow_status?: string | null;
  security_status?: QuestionSecurityStatus;
  security_restriction_message?: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaginatedSetterQuestions {
  items: SetterQuestion[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface Question {
  id: number;
  public_id: string;
  setter_username: string;
  topic_id: number;
  topic_name: string;
  difficulty: Difficulty;
  text: string;
  option_a: string;
  option_b: string;
  option_c: string;
  option_d: string;
  correct_option: CorrectOption;
  status: QuestionStatus;
  normalized_hash: string;
  reviewer_username: string | null;
  reviewed_at: string | null;
  rejection_reason: string | null;
  replaces_question_id?: number | null;
  replaces_question_public_id?: string | null;
  recovery_case_public_id?: string | null;
  replacement_workflow_status?: string | null;
  security_status?: QuestionSecurityStatus;
  quarantined_at?: string | null;
  quarantine_reason?: string | null;
  permanently_blocked_at?: string | null;
  duplicate_flag_status?: string;
  duplicate_flag_details_json?: string | null;
  author_username?: string | null;
  acting_session_id?: string | null;
  source_ip?: string | null;
  device_fingerprint?: string | null;
  created_via?: string;
  created_at: string;
  updated_at: string;
}

export interface PaginatedQuestions {
  items: Question[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface QuestionPayload {
  topic_id: number;
  difficulty: Difficulty;
  text: string;
  option_a: string;
  option_b: string;
  option_c: string;
  option_d: string;
  correct_option: CorrectOption;
  replaces_question_public_id?: string;
  recovery_case_public_id?: string;
}

export interface PaperQuestionItem {
  position: number;
  question: Question;
}

export interface ContributingSetter {
  setter_username: string;
  question_count: number;
}

export interface PaperSummary {
  id: number;
  public_id?: string;
  unique_paper_key?: string;
  version_number?: number;
  supersedes_paper_public_id?: string | null;
  supersedes_paper_key?: string | null;
  creator_username: string;
  created_at: string;
  random_seed: number;
  fingerprint_sha256: string;
  question_count: number;
  leak_status?: string;
  is_paper_leaked?: boolean;
  paper_leaked_at?: string | null;
  paper_leaked_by_username?: string | null;
  paper_leak_reason?: string | null;
  leaked_question_public_id?: string | null;
  leaked_setter_username?: string | null;
  leak_source?: string | null;
  recovery_status?: string;
  has_setter_limit_violation?: boolean;
  setter_limit_violation_badge?: string | null;
  contributing_setters?: ContributingSetter[];
}

export interface PaperDetail {
  id: number;
  public_id?: string;
  unique_paper_key?: string;
  version_number?: number;
  supersedes_paper_public_id?: string | null;
  supersedes_paper_key?: string | null;
  creator_username: string;
  created_at: string;
  random_seed: number;
  manifest_json: string;
  fingerprint_sha256: string;
  leak_status?: string;
  is_paper_leaked?: boolean;
  paper_leaked_at?: string | null;
  paper_leaked_by_username?: string | null;
  paper_leak_reason?: string | null;
  leaked_question_public_id?: string | null;
  leaked_setter_username?: string | null;
  leak_source?: string | null;
  recovery_status?: string;
  has_setter_limit_violation?: boolean;
  setter_limit_violation_badge?: string | null;
  contributing_setters?: ContributingSetter[];
  questions: PaperQuestionItem[];
}

export interface PaperVerifyResult {
  paper_id: number;
  valid: boolean;
  stored_fingerprint: string;
  computed_fingerprint_from_manifest: string;
  computed_fingerprint_from_rows: string;
  manifest_matches_rows: boolean;
  reason: string | null;
}

export interface ExamCentre {
  public_id: string;
  centre_code: string;
  name: string;
  address: string;
  city: string;
  state: string;
  country: string;
  postal_code: string;
  contact_person: string;
  contact_email: string;
  contact_phone: string;
  is_active: boolean;
  active_assignment_count: number;
  created_at: string;
  updated_at: string;
  created_by_username: string | null;
  updated_by_username: string | null;
}

export interface ExamCentreDetail extends ExamCentre {
  assignment_status_counts: Record<string, number>;
}

export interface PaginatedExamCentres {
  items: ExamCentre[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ExamCentreCreatePayload {
  centre_code: string;
  name: string;
  address: string;
  city: string;
  state: string;
  country: string;
  postal_code: string;
  contact_person: string;
  contact_email: string;
  contact_phone: string;
}

export interface ExamCentreUpdatePayload {
  name?: string;
  address?: string;
  city?: string;
  state?: string;
  country?: string;
  postal_code?: string;
  contact_person?: string;
  contact_email?: string;
  contact_phone?: string;
}

export interface ReleasePolicy {
  notes?: string | null;
  early_unlock_minutes?: number | null;
  require_dual_custody?: boolean;
  allow_late_entry_minutes?: number | null;
}

export interface EligibleBatch {
  public_id: string;
  config_public_id: string;
  config_name: string;
  config_version: number;
  seed: number;
  num_papers: number;
  questions_per_paper: number;
  job_status: string;
  creator_username: string;
  created_at: string;
}

export interface EligibleBatchPaper {
  public_id: string;
  paper_index: number | null;
  manifest_content_hash: string;
  paper_content_hash: string;
  is_encrypted: boolean;
  created_at: string;
}

export interface ExamSessionSummary {
  public_id: string;
  title: string;
  exam_date: string;
  start_utc: string;
  end_utc: string;
  timezone: string;
  duration_minutes: number;
  assignment_count: number;
  created_by_username: string;
  created_at: string;
  updated_at: string;
}

export interface AssignmentStatusHistoryItem {
  from_status: AssignmentStatus | null;
  to_status: AssignmentStatus;
  actor_username: string;
  reason: string | null;
  changed_at: string;
}

export interface AssignmentCentreRef {
  public_id: string;
  centre_code: string;
  name: string;
  city: string;
  state: string;
  country: string;
  is_active: boolean;
}

export interface AssignmentSummary {
  public_id: string;
  status: AssignmentStatus;
  exam_session: ExamSessionSummary;
  centre: AssignmentCentreRef;
  batch_public_id: string;
  paper_public_id: string;
  paper_index: number | null;
  paper_content_hash_snapshot: string;
  manifest_hash_snapshot: string;
  release_policy: ReleasePolicy | null;
  created_by_username: string;
  updated_by_username: string | null;
  revoked_by_username: string | null;
  revoked_at: string | null;
  revoke_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface AssignmentDetail extends AssignmentSummary {
  history: AssignmentStatusHistoryItem[];
}

export interface ExamSessionWithAssignments {
  session: ExamSessionSummary;
  assignments: AssignmentDetail[];
}

export interface PaginatedAssignments {
  items: AssignmentSummary[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface PaginatedExamSessions {
  items: ExamSessionSummary[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ExamSessionCreatePayload {
  title: string;
  exam_date: string;
  start_utc: string;
  end_utc: string;
  timezone: string;
  duration_minutes: number;
  batch_public_id: string;
  centre_public_id: string;
  paper_public_ids: string[];
  release_policy?: ReleasePolicy | null;
}

export interface AddSessionAssignmentsPayload {
  batch_public_id: string;
  centre_public_id: string;
  paper_public_ids: string[];
  release_policy?: ReleasePolicy | null;
}

export interface ExamSessionUpdatePayload {
  title?: string;
  exam_date?: string;
  start_utc?: string;
  end_utc?: string;
  timezone?: string;
  duration_minutes?: number;
}

export interface AssignmentUpdatePayload {
  centre_public_id?: string;
  release_policy?: ReleasePolicy | null;
  clear_release_policy?: boolean;
  session?: ExamSessionUpdatePayload;
}

export interface PaperDistribution {
  distribution_uid: string;
  paper_id: number;
  centre_code: string;
  centre_name: string;
  status: DistributionStatus;
  watermark_sha256: string;
  created_by_username: string;
  released_by_username: string | null;
  created_at: string;
  released_at: string | null;
  active_session_uid: string | null;
  shares_collected: number;
  required_threshold: number;
  total_custodians: number;
}

export interface KeyCustodianRoster {
  initialized: boolean;
  threshold: number;
  total_shares: number;
  custodians: Array<{ username: string; is_active: boolean }>;
}

export interface KeyReleaseSession {
  session_uid: string;
  distribution_uid: string;
  paper_id: number;
  centre_code: string;
  status: KeySessionStatus;
  required_threshold: number;
  total_custodians: number;
  shares_collected: number;
  threshold_reached: boolean;
  contributed_by: string[];
  current_user_is_custodian: boolean;
  current_user_has_contributed: boolean;
  initiated_by_username: string;
  created_at: string;
  authorized_at: string | null;
  released_at: string | null;
}

export interface ReconstructReleaseResult {
  session_uid: string;
  distribution_uid: string;
  status: DistributionStatus;
  paper_id: number;
  centre_code: string;
  watermark_sha256: string;
  verified_manifest_sha256: string;
  question_count: number;
}

export interface AuditLogEntry {
  event_type: string;
  actor_username: string;
  target_type: string;
  target_ref: string;
  details_json: string;
  prev_hash: string;
  event_hash: string;
  created_at: string;
}

export interface PaginatedAuditLogs {
  items: AuditLogEntry[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  chain_valid: boolean;
}

export type JobStatus = "QUEUED" | "RUNNING" | "SUCCESS" | "FAILED" | "CANCELLED";

export interface GenerationConfig {
  public_id: string;
  name: string;
  version: number;
  is_active: boolean;
  num_papers: number;
  questions_per_paper: number;
  topic_quotas: Record<string, number>;
  max_per_setter: number;
  difficulty_map: Record<"EASY" | "MEDIUM" | "HARD", number>;
  fairness_target_spread: number;
  max_question_usage: number | null;
  usage_cap_buffer: number;
  max_pairwise_overlap: number | null;
  overlap_is_hard: boolean;
  creator_username: string;
  created_at: string;
}

export interface GenerationConfigCreatePayload {
  name: string;
  num_papers: number;
  questions_per_paper: number;
  topic_quotas: Record<number, number>;
  max_per_setter: number;
  difficulty_map: Record<"EASY" | "MEDIUM" | "HARD", number>;
  fairness_target_spread: number;
  max_question_usage?: number | null;
  usage_cap_buffer: number;
  max_pairwise_overlap?: number | null;
  overlap_is_hard: boolean;
}

export interface JobStatusInfo {
  public_id: string;
  type: string;
  status: JobStatus;
  progress_done: number;
  progress_total: number;
  stage_message: string | null;
  error_detail: string | null;
  cancel_requested: boolean;
  creator_username: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  batch_public_id: string | null;
}

export interface AbilityFairnessStats {
  ability: number;
  min_score: number;
  max_score: number;
  mean_score: number;
  spread: number;
  target_spread: number;
  target_met: boolean;
}

export interface OverlapStats {
  usage_min: number;
  usage_max: number;
  effective_usage_cap_by_topic: Record<string, number>;
  max_pairwise_overlap: number;
  pairwise_limit: number | null;
  overlap_is_hard: boolean;
  usage_cap_met: boolean;
  pairwise_limit_met: boolean;
  notes: string | null;
}

export interface PaperBatchSummary {
  public_id: string;
  config_public_id: string;
  config_version: number;
  snapshot_hash: string;
  seed: number;
  algorithm_version: string;
  idempotency_key: string;
  num_papers: number;
  questions_per_paper: number;
  overall_fairness_target_met: boolean;
  fairness_explanation: string | null;
  fairness_by_ability: AbilityFairnessStats[];
  overlap_stats: OverlapStats;
  topic_distribution: Record<string, number>;
  setter_distribution: Record<string, number>;
  difficulty_distribution: Record<string, number>;
  duration_ms: number;
  creator_username: string;
  created_at: string;
  reused_existing: boolean;
}

export interface BatchPaperSummary {
  public_id: string;
  unique_paper_key?: string;
  paper_index: number | null;
  version_number?: number;
  supersedes_paper_public_id?: string | null;
  supersedes_paper_key?: string | null;
  manifest_content_hash: string;
  paper_content_hash: string | null;
  is_encrypted: boolean;
  leak_status?: string;
  is_paper_leaked?: boolean;
  paper_leaked_at?: string | null;
  paper_leaked_by_username?: string | null;
  paper_leak_reason?: string | null;
  leaked_question_public_id?: string | null;
  leaked_setter_username?: string | null;
  leak_source?: string | null;
  recovery_status?: string;
  has_setter_limit_violation?: boolean;
  setter_limit_violation_badge?: string | null;
  contributing_setters?: ContributingSetter[];
  expected_scores: Record<string, number>;
  created_at: string;
}

export interface PaperBatchDetail {
  summary: PaperBatchSummary;
  papers: BatchPaperSummary[];
}

export interface BatchPaperDetail {
  public_id: string;
  unique_paper_key?: string;
  paper_index: number | null;
  version_number?: number;
  supersedes_paper_public_id?: string | null;
  supersedes_paper_key?: string | null;
  batch_public_id: string | null;
  creator_username: string;
  created_at: string;
  random_seed: number;
  manifest_content_json: string;
  manifest_content_hash: string;
  manifest_metadata_json: string | null;
  paper_content_json: string | null;
  paper_content_hash: string | null;
  is_encrypted: boolean;
  leak_status?: string;
  is_paper_leaked?: boolean;
  paper_leaked_at?: string | null;
  paper_leaked_by_username?: string | null;
  paper_leak_reason?: string | null;
  leaked_question_public_id?: string | null;
  leaked_setter_username?: string | null;
  leak_source?: string | null;
  recovery_status?: string;
  has_setter_limit_violation?: boolean;
  setter_limit_violation_badge?: string | null;
  contributing_setters?: ContributingSetter[];
  expected_scores: Record<string, number>;
  questions: PaperQuestionItem[];
}

export interface ExtendedPaperVerifyResult {
  paper_public_id: string;
  valid: boolean;
  stored_fingerprint: string;
  computed_fingerprint_from_manifest: string;
  computed_fingerprint_from_rows: string;
  manifest_matches_rows: boolean;
  manifest_content_hash: string | null;
  computed_manifest_content_hash: string | null;
  paper_content_hash: string | null;
  computed_paper_content_hash: string | null;
  reason: string | null;
}

export interface BatchEnqueueResponse {
  status: "QUEUED" | "EXISTING_BATCH";
  reused_existing: boolean;
  job: JobStatusInfo | null;
  batch: PaperBatchSummary | null;
}

export type PackageStatus =
  | "GENERATING"
  | "GENERATED"
  | "ACTIVE"
  | "FAILED"
  | "SUPERSEDED"
  | "REVOKED";

export type PackageDownloadStatus =
  | "PENDING"
  | "IN_PROGRESS"
  | "INCOMPLETE"
  | "COMPLETED"
  | "FAILED";

export type VerificationOutcome = "PASS" | "FAIL";
export type ReadinessStatus = "READY_FOR_OFFLINE_EXAM" | "NOT_READY";

export interface PackageDownload {
  public_id: string;
  package_public_id: string;
  centre_code: string;
  centre_name: string;
  status: PackageDownloadStatus;
  etag: string;
  total_bytes: number;
  bytes_downloaded: number;
  chunk_size: number;
  total_chunks: number;
  verified_chunks: number;
  progress_percent: number;
  centre_storage_path: string | null;
  error_detail: string | null;
  started_by_username: string;
  started_at: string;
  completed_at: string | null;
  updated_at: string;
}

export interface VerificationCheckItem {
  name: string;
  status: "PASS" | "FAIL" | "NOT CHECKED";
  detail: string;
  checked_at: string;
}

export interface PackageVerification {
  public_id: string;
  package_public_id: string;
  mode: "ONLINE" | "OFFLINE_CHECK";
  overall_status: VerificationOutcome;
  failure_reason: string | null;
  checks: VerificationCheckItem[];
  verified_by_username: string;
  verified_at: string;
}

export interface ReadinessCheckItem {
  name: string;
  status: "PASS" | "FAIL" | "NOT CHECKED";
  detail: string;
  checked_at: string;
}

export interface PackageReadiness {
  public_id: string;
  assignment_public_id: string;
  package_public_id: string | null;
  package_version: number | null;
  status: ReadinessStatus;
  is_valid: boolean;
  invalidation_reason: string | null;
  checks: ReadinessCheckItem[];
  checked_by_username: string;
  checked_at: string;
}

export interface ExamPackageSummary {
  public_id: string;
  assignment_public_id: string;
  centre_public_id: string;
  centre_code: string;
  centre_name: string;
  session_public_id: string;
  session_title: string;
  exam_date: string;
  paper_public_id: string;
  paper_index: number | null;
  batch_public_id: string;
  version: number;
  is_current: boolean;
  status: PackageStatus;
  format_version: string;
  size_bytes: number;
  chunk_size: number;
  file_sha256_prefix: string | null;
  content_sha256_prefix: string | null;
  manifest_sha256_prefix: string | null;
  signing_key_id: string | null;
  recipient_key_ref: string | null;
  latest_download_status: PackageDownloadStatus | null;
  latest_verification_status: VerificationOutcome | null;
  latest_readiness_status: ReadinessStatus | null;
  latest_readiness_valid: boolean | null;
  revoke_reason: string | null;
  revoked_by_username: string | null;
  revoked_at: string | null;
  created_by_username: string;
  created_at: string;
  updated_at: string;
  reused_existing: boolean;
}

export interface ExamPackageDetail extends ExamPackageSummary {
  file_sha256: string | null;
  content_sha256: string | null;
  manifest_sha256: string | null;
  manifest_json: string | null;
  wrapped_key_ref: string | null;
  source_paper_content_hash: string;
  source_manifest_hash: string;
  central_storage_path: string | null;
  error_detail: string | null;
  latest_download: PackageDownload | null;
  latest_verification: PackageVerification | null;
  latest_readiness: PackageReadiness | null;
}

export interface PaginatedExamPackages {
  items: ExamPackageSummary[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export type AuthCodeStatus = "ACTIVE" | "USED" | "REVOKED" | "EXPIRED";

export type ReleaseStatus =
  | "PENDING"
  | "VERIFYING"
  | "AUTHORIZED"
  | "DECRYPTED"
  | "FAILED"
  | "INTERRUPTED"
  | "REVOKED"
  | "EXPIRED";

export interface CentreAuthCode {
  public_id: string;
  assignment_public_id: string;
  centre_public_id: string;
  centre_code: string;
  session_public_id: string;
  session_title: string;
  package_public_id: string;
  package_version: number;
  format_version: string;
  status: AuthCodeStatus;
  expires_at: string;
  created_by_username: string;
  created_at: string;
  used_at: string | null;
  used_by_username: string | null;
  revoked_at: string | null;
  revoked_by_username: string | null;
  revoke_reason: string | null;
}

export interface CentreAuthCodeProvisionResponse {
  auth_code_record: CentreAuthCode;
  raw_authorization_code: string;
  one_time_notice: string;
}

export interface CustodianApprovalSlot {
  custodian_username: string;
  share_index: number;
  approved_at: string;
}

export interface AssignmentRelease {
  public_id: string;
  assignment_public_id: string;
  centre_public_id: string;
  centre_code: string;
  centre_name: string;
  session_public_id: string;
  session_title: string;
  start_utc: string;
  end_utc: string;
  timezone: string;
  package_public_id: string | null;
  package_version: number | null;
  package_status: string | null;
  status: ReleaseStatus;
  required_threshold: number;
  approvals_collected: number;
  in_memory_shares_present: number;
  in_memory_plaintext_active: boolean;
  approvals: CustodianApprovalSlot[];
  current_user_is_custodian: boolean;
  current_user_has_approved: boolean;
  initiated_by_username: string | null;
  initiated_at: string | null;
  code_verified_at: string | null;
  verified_at: string | null;
  authorized_at: string | null;
  decrypted_at: string | null;
  expires_at: string | null;
  revocation_check_status: string | null;
  deployment_mode: string;
  verification_checks: VerificationCheckItem[];
  failure_reason: string | null;
  revoked_by_username: string | null;
  revoked_at: string | null;
  revoke_reason: string | null;
  created_at: string;
  updated_at: string;
}

export type CandidateStatus =
  | "NOT_STARTED"
  | "IN_PROGRESS"
  | "DISCONNECTED"
  | "SUBMITTED";

export type AnswerKeyReleaseStatus =
  | "SEALED"
  | "PENDING"
  | "AUTHORIZED"
  | "DECRYPTED"
  | "FAILED"
  | "REVOKED";

export interface CandidateMonitorItem {
  public_id: string;
  assignment_public_id: string;
  centre_code: string;
  roll_number: string;
  full_name: string;
  seat_label: string | null;
  status: CandidateStatus;
  has_variant: boolean;
  started_at: string | null;
  deadline_at: string | null;
  submitted_at: string | null;
  last_seen_at: string | null;
  save_count: number;
  answered_count: number;
  anomaly_count: number;
  time_extension_minutes: number;
  time_extension_reason: string | null;
}

export interface CandidateVariantAudit {
  candidate_public_id: string;
  assignment_public_id: string;
  roll_number: string;
  question_order: string[];
  option_orders: Record<string, string[]>;
  variant_fingerprint_sha256: string;
  investigative_notice: string;
}

export interface CandidateExamState {
  candidate_public_id: string;
  assignment_public_id: string;
  centre_code: string;
  centre_name: string;
  session_title: string;
  roll_number: string;
  full_name: string;
  seat_label: string | null;
  status: CandidateStatus;
  total_questions: number;
  answered_indices: number[];
  current_revisions: Record<string, number>;
  started_at: string | null;
  deadline_at: string | null;
  server_utc: string;
  remaining_seconds: number;
  submitted_at: string | null;
  submission_receipt_code: string | null;
}

export interface ShuffledOption {
  slot_index: number;
  label: string;
  text: string;
}

export interface CandidateQuestion {
  question_index: number;
  total_questions: number;
  question_ref: string;
  topic_name: string;
  text: string;
  options: ShuffledOption[];
  selected_slot_index: number | null;
  revision: number;
  server_utc: string;
  deadline_at: string;
  remaining_seconds: number;
}

export interface CandidateSaveAnswerResponse {
  question_ref: string;
  selected_slot_index: number;
  revision: number;
  client_request_id: string;
  idempotent_replay: boolean;
  saved_at: string;
  server_utc: string;
  remaining_seconds: number;
}

export interface CandidateSubmitResponse {
  candidate_public_id: string;
  assignment_public_id: string;
  status: CandidateStatus;
  total_answered: number;
  total_questions: number;
  submission_digest_sha256: string;
  receipt_code: string;
  submitted_at: string;
  idempotent_replay: boolean;
}

export interface EncryptedAnswerBackup {
  public_id: string;
  assignment_public_id: string;
  centre_code: string;
  trigger_reason: string;
  candidate_count: number;
  storage_path: string;
  ciphertext_sha256: string;
  wrapped_key_ref: string;
  created_by_label: string;
  created_at: string;
}

export interface AnswerKeyCandidateScore {
  candidate_public_id: string;
  roll_number: string;
  submitted: boolean;
  total_answered: number;
  correct_count: number;
  total_questions: number;
}

export interface AnswerKeyStatus {
  public_id: string;
  assignment_public_id: string;
  package_public_id: string;
  package_version: number;
  status: AnswerKeyReleaseStatus;
  required_threshold: number;
  approvals_collected: number;
  approved_by_slots: Array<{ username: string; share_index: number; approved_at: string }>;
  signing_key_id: string;
  recipient_key_ref: string;
  key_sha256: string;
  authorized_at: string | null;
  decrypted_at: string | null;
  scores: AnswerKeyCandidateScore[] | null;
  created_at: string;
}

export interface SyncBundleInfo {
  public_id: string;
  bundle_uuid: string;
  assignment_public_id: string;
  centre_code: string;
  direction: string;
  bundle_sha256: string;
  signing_key_id: string;
  record_counts: Record<string, number>;
  storage_path: string | null;
  status: string;
  actor_username: string;
  source_created_at: string | null;
  conflicts_count: number;
  imported_audit_count: number;
  created_at: string;
  replayed_existing: boolean;
}

export interface SyncConflictItem {
  public_id: string;
  bundle_uuid: string;
  assignment_public_id: string;
  candidate_public_id: string;
  conflict_type: string;
  question_ref: string | null;
  existing_version: Record<string, unknown>;
  incoming_version: Record<string, unknown>;
  resolution_status: string;
  created_at: string;
}

export interface ImportedAuditItem {
  public_id: string;
  bundle_uuid: string;
  assignment_public_id: string;
  centre_code: string;
  source_sequence: number;
  event_type: string;
  actor_username: string;
  target_type: string;
  target_ref: string;
  details: Record<string, unknown>;
  prev_hash: string;
  event_hash: string;
  source_created_at: string;
  imported_at: string;
}

export interface CentreDevice {
  public_id: string;
  device_label: string;
  token_prefix: string;
  is_active: boolean;
  revoked_at: string | null;
  revoke_reason: string | null;
  last_seen_at: string | null;
  created_at: string;
}

export interface CentreDeviceEnrolled extends CentreDevice {
  enrolment_token: string;
  one_time_notice: string;
}

export interface DecoySharePayload {
  title: string;
  text: string;
  reference_id: string;
  url: string;
}

export interface LeakReportInfo {
  public_id: string;
  source: LeakReportSource;
  reporter_username: string;
  question_public_id: string;
  paper_public_id: string | null;
  session_public_id: string | null;
  client_request_id: string;
  reason: string;
  investigation_flag: string;
  status: LeakReportStatus;
  replacement_question_public_id: string | null;
  resolved_by_username: string | null;
  resolution_reason: string | null;
  resolved_at: string | null;
  created_at: string;
  idempotent_replay: boolean;
  locked_papers_count: number;
  revoked_packages_count: number;
  invalidated_releases_count: number;
  decoy_share?: DecoySharePayload | null;
}

export interface LeakUnlockResult {
  report_public_id: string;
  status: LeakReportStatus;
  regenerated_paper_public_ids: string[];
  repackaged_package_public_ids: string[];
  requires_fresh_phase3c_release: boolean;
  resolution_reason: string;
}

export interface TotpStatus {
  enrolled: boolean;
  pending_confirmation: boolean;
  unused_recovery_codes_count: number;
}

export interface TotpEnrollStart {
  otpauth_uri: string;
  issuer: string;
  account_name: string;
  notice: string;
}

export interface TotpEnrollConfirm {
  enabled: boolean;
  recovery_codes: string[];
  one_time_notice: string;
}

export type StepupScopeType = "PAPER" | "PAPER_CAP" | "INVESTIGATION" | "BULK_FALSE_ALARM";

export interface StepupIssueResponse {
  edit_token: string;
  expires_at: string;
  ttl_seconds: number;
  scope_type: StepupScopeType;
  paper_public_id: string | null;
  target_ref?: string | null;
  session_id: string;
}

export interface AdminSecurityAlert {
  alert_id?: string;
  event_type: string;
  reason_code: string;
  actor_username: string;
  session_id: string | null;
  source_ip: string | null;
  device_fingerprint: string | null;
  target_type: string;
  target_ref: string;
  paper_public_id?: string | null;
  case_public_id?: string | null;
  report_public_id?: string | null;
  question_public_id?: string | null;
  incident_key?: string;
  investigation_flag: string;
  created_at: string;
  acknowledged?: boolean;
  acknowledged_by?: string | null;
  acknowledged_at?: string | null;
  acknowledgement_note?: string | null;
}

export interface AdminSecurityAlertCounts {
  unacknowledged_count: number;
  acknowledged_count: number;
  total_count: number;
  event_types: string[];
}

export interface AlertAcknowledgeItemResult {
  alert_id: string;
  acknowledged: boolean;
  already_acknowledged: boolean;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  note: string | null;
}

export interface AlertAcknowledgeBatchResult {
  acknowledged_count: number;
  already_acknowledged_count: number;
  results: AlertAcknowledgeItemResult[];
}

export interface BulkFalseAlarmItemResult {
  report_public_id: string;
  ok: boolean;
  status: string | null;
  regenerated_paper_public_ids: string[];
  repackaged_package_public_ids: string[];
  requires_fresh_phase3c_release: boolean;
  error: string | null;
}

export interface BulkFalseAlarmResult {
  total_requested: number;
  succeeded_count: number;
  failed_count: number;
  reason: string;
  results: BulkFalseAlarmItemResult[];
}

export type LeakSetterScopeValue =
  | "PAPER_ONLY"
  | "SETTER_IN_AFFECTED_PAPERS"
  | "SETTER_ALL_QUESTIONS";

export interface LeakSetterScopeInfo {
  leak_setter_scope: LeakSetterScopeValue;
  updated_by_username: string | null;
  updated_at: string | null;
}

export interface LeakedPaperReport {
  paper_id: number;
  paper_public_id: string;
  unique_paper_key: string;
  version_number: number;
  leak_status: string;
  is_paper_leaked: boolean;
  recovery_status: string;
  reporter_username: string | null;
  leak_source: string | null;
  leaked_question_public_id: string | null;
  leaked_setter_username: string | null;
  paper_leaked_at: string | null;
  paper_leak_reason: string | null;
  investigation_case_public_id: string | null;
  investigation_case_reference: string | null;
  investigation_flag: string;
}

export interface SetterLimitViolation {
  public_id: string;
  paper_id: number;
  paper_public_id: string;
  unique_paper_key: string | null;
  paper_version: number;
  paper_badge: string | null;
  setter_username: string;
  violation_type: string;
  question_count: number;
  limit_value: number;
  question_public_ids: string[];
  detection_point: string;
  severity: string;
  status: "OPEN" | "ACKNOWLEDGED" | "FALSE_ALARM" | "CLEARED";
  investigation_case_public_id: string | null;
  investigation_case_reference: string | null;
  details: Record<string, unknown>;
  resolved_by_username: string | null;
  resolution_reason: string | null;
  resolved_at: string | null;
  detected_at: string;
  updated_at: string;
  indicator_notice: string;
}

export interface ViolationScanResult {
  scanned_papers: number;
  new_violations: number;
  updated_violations: number;
  cleared_violations: number;
  open_violations: number;
}

export type RegenerationMode = "MINIMAL_CHANGE" | "FULL";

export interface PaperQuestionCapInfo {
  paper_question_cap: number;
  updated_by_username: string | null;
  updated_at: string | null;
}

export type InvestigationStatus =
  | "NEW"
  | "NEEDS_INVESTIGATION"
  | "UNDER_INVESTIGATION"
  | "SUSPECTED_SOURCE_IDENTIFIED"
  | "INSUFFICIENT_EVIDENCE"
  | "FALSE_ALARM"
  | "RESOLVED";

export type InvestigationConfidence = "LOW" | "MEDIUM" | "HIGH";

export type EvidenceType =
  | "SUSPECTED_TEXT"
  | "SCREENSHOT"
  | "DOCUMENT"
  | "EXTERNAL_REFERENCE"
  | "NOTE";

export interface CandidateMatchIndicator {
  candidate_public_id: string;
  roll_number: string;
  assignment_public_id: string;
  centre_code: string;
  label: string;
  matched_question_position: boolean | null;
}

export interface InvestigationMatch {
  public_id: string;
  question_public_id: string;
  topic_name: string;
  difficulty: string;
  paper_public_ids: string[];
  match_method: string;
  similarity_score: number;
  threshold_used: number;
  version_number: number | null;
  version_fingerprint_status: string;
  candidate_match_count: number | null;
  candidate_pool_count: number | null;
  weak_indicator_note: string | null;
  matched_candidates: CandidateMatchIndicator[];
  indicator_label: string;
  disclaimer: string;
  created_at: string;
}

export interface InvestigationEvidence {
  public_id: string;
  evidence_type: EvidenceType;
  title: string;
  original_filename: string | null;
  mime_type: string | null;
  size_bytes: number;
  sha256_hex: string;
  external_url: string | null;
  encrypted_at_rest: boolean;
  uploaded_by_username: string;
  created_at: string;
}

export interface InvestigationNote {
  public_id: string;
  note_kind: string;
  body: string;
  confidence: InvestigationConfidence | null;
  author_username: string;
  created_at: string;
}

export interface InvestigationStatusHistory {
  public_id: string;
  from_status: InvestigationStatus | null;
  to_status: InvestigationStatus;
  reason: string | null;
  changed_by_username: string;
  changed_at: string;
}

export interface ProvenanceActor {
  activity_type: string;
  username: string;
  created_via: string | null;
  acting_session_id: string | null;
  source_ip: string | null;
  device_fingerprint: string | null;
  timestamp: string | null;
  status: string;
}

export interface QuestionVersionProvenance {
  version_number: number;
  action: string;
  author_username: string;
  created_via: string;
  acting_session_id: string | null;
  source_ip: string | null;
  device_fingerprint: string | null;
  exact_text_sha256: string;
  exact_full_sha256: string;
  timestamp: string;
}

export interface QuestionProvenance {
  question_public_id: string;
  status: string;
  topic_name: string;
  difficulty: string;
  creator: ProvenanceActor;
  last_editor: ProvenanceActor;
  approver: ProvenanceActor;
  version_history: QuestionVersionProvenance[];
  papers: Array<Record<string, unknown>>;
  centre_assignments: Array<Record<string, unknown>>;
  packages_and_distributions: Array<Record<string, unknown>>;
  candidate_recipients: Array<Record<string, unknown>>;
  share_tripwire_reports: Array<Record<string, unknown>>;
  related_audit_events: Array<Record<string, unknown>>;
}

export interface LeakInvestigationOverview {
  total: number;
  new_count: number;
  needs_investigation_count: number;
  under_investigation_count: number;
  suspected_source_identified_count: number;
  insufficient_evidence_count: number;
  false_alarms_count: number;
  resolved_count: number;
  affected_papers_count: number;
  affected_questions_count: number;
}

export interface LeakInvestigationSummary {
  public_id: string;
  case_reference: string;
  status: InvestigationStatus;
  opened_via: string;
  opened_by_username: string | null;
  primary_question_public_id: string | null;
  primary_paper_public_id: string | null;
  paper_lock_status: string | null;
  reporter_username: string | null;
  reporter_role: string | null;
  report_source: string | null;
  top_match_method: string | null;
  top_similarity_score: number | null;
  suspected_source: string | null;
  confidence: InvestigationConfidence | null;
  disclaimer: string;
  created_at: string;
  updated_at: string;
}

export interface LeakInvestigationDetail extends LeakInvestigationSummary {
  leak_report: Record<string, unknown> | null;
  matches: InvestigationMatch[];
  evidence: InvestigationEvidence[];
  notes: InvestigationNote[];
  status_history: InvestigationStatusHistory[];
  provenance: QuestionProvenance | null;
  security_events: Array<Record<string, unknown>>;
}

export interface DetectLeakResponse {
  case_public_id: string;
  case_reference: string;
  threshold_used: number;
  unfingerprinted_legacy_count: number;
  matches: InvestigationMatch[];
  evidence_recorded_public_id: string | null;
  disclaimer: string;
}

export interface AffectedPaperItem {
  public_id: string;
  paper_id: number;
  paper_public_id: string;
  question_version_number: number | null;
  paper_state_snapshot: string;
  paper_leak_status: string;
  package_revoked_count: number;
  package_statuses: string[];
  release_statuses: string[];
  identified_at: string;
}

export interface ConfirmLeakResponse {
  question_public_id: string;
  version_number: number | null;
  version_fingerprint_status: string;
  topic_name: string;
  original_setter_username: string;
  investigation_reference: string;
  case_public_id: string;
  security_status: QuestionSecurityStatus;
  affected_papers: AffectedPaperItem[];
  confirmed_at: string;
  approving_admin_username: string;
  reason: string;
  idempotent_replay: boolean;
}

export interface CompromisedHistoryItem {
  public_id: string;
  previous_status: string;
  new_status: string;
  actor_username: string;
  investigation_public_id: string | null;
  investigation_reference: string | null;
  paper_public_id: string | null;
  reason: string;
  created_at: string;
}

export interface DuplicateFlagDetail {
  status: string;
  matches: Array<Record<string, unknown>>;
  cleared_by_username: string | null;
  cleared_at: string | null;
  clear_reason: string | null;
}

export interface ReplacementLinkItem {
  public_id: string;
  status: QuestionStatus;
  security_status: QuestionSecurityStatus;
  setter_username: string;
  topic_name: string;
  difficulty: string;
  duplicate_flag_status: string;
  duplicate_flag_details: DuplicateFlagDetail | null;
  reviewer_username: string | null;
  reviewed_at: string | null;
  replacement_approval_reason: string | null;
  rejection_reason: string | null;
  created_at: string;
}

export interface CompromisedOverview {
  suspected_count: number;
  quarantined_count: number;
  permanently_blocked_count: number;
  replaced_count: number;
  pending_replacements_count: number;
  flagged_duplicates_count: number;
  affected_papers_count: number;
}

export interface CompromisedQuestionSummary {
  question_public_id: string;
  topic_id: number;
  topic_name: string;
  difficulty: string;
  setter_username: string;
  latest_version_number: number | null;
  version_fingerprint_status: string;
  investigation_public_id: string | null;
  investigation_reference: string | null;
  question_status: QuestionStatus;
  security_status: QuestionSecurityStatus;
  quarantined_at: string | null;
  approving_admin_username: string | null;
  quarantine_reason: string | null;
  permanently_blocked_at: string | null;
  permanently_blocked_by_username: string | null;
  replacement_status: string;
  pending_replacements_count: number;
  affected_papers_count: number;
  duplicate_flag_status: string;
}

export interface CompromisedQuestionDetail extends CompromisedQuestionSummary {
  provenance: QuestionProvenance;
  investigations: Array<Record<string, unknown>>;
  evidence_references: Array<Record<string, unknown>>;
  affected_papers: AffectedPaperItem[];
  status_history: CompromisedHistoryItem[];
  replacements: ReplacementLinkItem[];
  related_audit_events: Array<Record<string, unknown>>;
  quarantine_limitation_notice: string;
}

export type RecoveryStatus =
  | "RECOVERY_REQUIRED"
  | "AWAITING_REPLACEMENT"
  | "PENDING_APPROVAL"
  | "REPLACEMENT_REJECTED"
  | "APPROVED_AWAITING_REGENERATION"
  | "REGENERATION_FAILED"
  | "VALIDATED_AWAITING_PACKAGING"
  | "READY_FOR_RELEASE"
  | "RECOVERED";

export type ActiveExamRecoveryPolicy =
  | "RESTART_REQUIRED"
  | "RESUME_FROM_CHECKPOINT"
  | "MANUAL_ADMIN_DECISION";

export interface SetterReplacementRequest {
  public_id: string;
  recovery_case_public_id: string;
  recovery_case_reference: string;
  compromised_question_public_id: string;
  topic_id: number;
  topic_name: string;
  required_difficulty: Difficulty;
  note: string | null;
  status: string;
  created_at: string;
  fulfilled_at: string | null;
}

export interface RecoveryOverview {
  total: number;
  recovery_required: number;
  awaiting_replacement: number;
  pending_approval: number;
  rejected_replacements: number;
  awaiting_regeneration: number;
  regeneration_failures: number;
  awaiting_packaging: number;
  ready_for_release: number;
  recovered: number;
}

export interface RecoveryCaseSummary {
  public_id: string;
  case_reference: string;
  investigation_public_id: string | null;
  investigation_reference: string | null;
  compromised_question_public_id: string;
  compromised_question_version: number | null;
  compromised_question_security_status: string;
  topic_id: number;
  topic_name: string;
  difficulty: string;
  original_setter_username: string;
  affected_paper_public_id: string;
  affected_paper_unique_key?: string | null;
  affected_paper_version: number;
  regenerated_paper_public_id: string | null;
  regenerated_paper_unique_key?: string | null;
  regenerated_paper_version: number | null;
  regeneration_mode?: string | null;
  fallback_reason?: string | null;
  approved_replacement_public_id: string | null;
  assigned_admin_username: string | null;
  recovery_status: RecoveryStatus;
  active_exam_policy: ActiveExamRecoveryPolicy;
  policy_reason: string | null;
  validation_passed: boolean | null;
  failure_reason: string | null;
  affected_assignments_count: number;
  package_statuses: string[];
  latest_release_public_id: string | null;
  created_at: string;
  updated_at: string;
  recovered_at: string | null;
}

export interface RecoveryHistoryItem {
  public_id: string;
  from_status: string | null;
  to_status: string;
  actor_username: string;
  reason: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface RecoveryCaseDetail extends RecoveryCaseSummary {
  validation_report: Record<string, unknown> | null;
  affected_assignments: Array<Record<string, unknown>>;
  package_snapshots: Array<Record<string, unknown>>;
  candidate_replacements: Array<{
    public_id: string;
    setter_username: string;
    topic_name: string;
    difficulty: string;
    status: QuestionStatus;
    security_status: QuestionSecurityStatus;
    duplicate_flag_status: string;
    rejection_reason: string | null;
    created_at: string;
  }>;
  setter_requests: SetterReplacementRequest[];
  history: RecoveryHistoryItem[];
  audit_events: Array<{
    event_type: string;
    actor_username: string;
    details: Record<string, unknown>;
    created_at: string;
  }>;
}
