export type UserRole = "SETTER" | "ADMIN";
export type Difficulty = "EASY" | "MEDIUM" | "HARD";
export type QuestionStatus = "PENDING" | "APPROVED" | "REJECTED";
export type CorrectOption = "A" | "B" | "C" | "D";
export type DistributionStatus = "SEALED" | "RELEASED" | "REVOKED";
export type KeySessionStatus = "OPEN" | "AUTHORIZED" | "RELEASED" | "EXPIRED";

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
}

export interface PaperQuestionItem {
  position: number;
  question: Question;
}

export interface PaperSummary {
  id: number;
  creator_username: string;
  created_at: string;
  random_seed: number;
  fingerprint_sha256: string;
  question_count: number;
}

export interface PaperDetail {
  id: number;
  creator_username: string;
  created_at: string;
  random_seed: number;
  manifest_json: string;
  fingerprint_sha256: string;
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
  code: string;
  name: string;
  location: string;
  is_active: boolean;
  created_at: string;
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
  paper_index: number | null;
  manifest_content_hash: string;
  paper_content_hash: string | null;
  is_encrypted: boolean;
  expected_scores: Record<string, number>;
  created_at: string;
}

export interface PaperBatchDetail {
  summary: PaperBatchSummary;
  papers: BatchPaperSummary[];
}

export interface BatchPaperDetail {
  public_id: string;
  paper_index: number | null;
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
