// Typed client for the FastAPI backend (proxied at /api by next.config.ts).

export type Evidence = { start: number; end: number; text: string; weight: number };

export type CodeItem = {
  code: string;
  title: string;
  category: string;
  confidence: number | null;
  source: "model" | "rule";
  rule: string | null;
  evidence: Evidence[];
};

export type CodingResult = {
  decision: "auto" | "review";
  router_score: number | null;
  router_threshold: number | null;
  reasons: string[];
  watch: string[];
  codes: CodeItem[];
  em: {
    code: string | null;
    title: string;
    mdm: { problems: string; data: string; risk: string; level: string };
    detail: {
      problems_addressed: string[];
      data_items: number;
      independent_historian: boolean;
      prescription_management: boolean;
      otc_only: boolean;
      hospitalization_discussed: boolean;
    };
  };
  concepts: { code: string; title: string; confidence: number }[];
  candidates: { code: string; title: string; confidence: number }[];
  audit: { rule: string; action: string; detail: string }[];
  facts: { bmi: number | null; abnormal_findings: boolean };
  specialty: string;
  validation?: Finding[];
  assertions?: { code: string; status: AssertionStatus; spans: (Evidence & { status: AssertionStatus; section: string })[] }[];
  provenance?: Provenance;
  llm?: { agree: boolean; rationale: string; provider: string; model: string; confidence?: number };
  edits?: EditResult;
  would_auto?: boolean;
  autonomy?: "auto" | "shadow";
};

export type EditFinding = { edit: string; pack: string; title: string; severity: "deny" | "review"; message: string; source: string };
export type EditResult = {
  payer: string;
  date_of_service: string;
  packs: { id: string; name: string; version: string }[];
  edits_run: number;
  not_in_force: string[];
  findings: EditFinding[];
  clean: boolean;
};
export type EditCatalog = {
  payers: Record<string, string[]>;
  packs: { id: string; name: string; scope: string; version: string;
    edits: { id: string; title: string; severity: string; source: string; effective_from: string | null; effective_to: string | null }[] }[];
};
export type EditReplay = { encounter_id: string; recorded: EditResult | null; replayed: EditResult; same_packs: boolean; added: string[]; removed: string[] };

export type AssertionStatus = "affirmed" | "negated" | "historical" | "family" | "uncertain";
export type Finding = { id: string; severity: "hard" | "soft" | "info"; message: string; code?: string };
export type Provenance = {
  model_version: string | null;
  code_set: { system: string; release: string; effective_from: string };
  rules_version: string;
  safety_version: string;
  flow_id: string | null;
  flow_version: number | null;
  llm: { provider: string; model: string } | null;
  edit_packs?: Record<string, string>;
  decided_at: number;
};
export type AuditEvent = {
  event_id: string;
  event_type: string;
  occurred_at: number;
  actor: string | null;
  payload: Record<string, unknown>;
  versions: Partial<Provenance>;
};
export type ReviewAction = "approve" | "edit" | "reject" | "escalate" | "return";
// The review ladder (ml/codingict/ladder.py): a waiting case is at level 1 (a coder), 2 (a team lead) or 3 (a
// physician). A level is a queue: "supervisor" is level 2, "physician" is level 3, every other queue is level 1.
export type Hop = { action: "escalate" | "return"; from: string; to: string; by: string | null; note: string | null; at: number | null };
export type Ladder = { levels: { level: number; name: string; queue: string | null; waiting?: number }[]; you: { role: string | null; levels: number[]; signed_in: boolean };
  time_limit_hours?: number | null; team_lead_when?: string[] };
export const levelOfQueue = (queue?: string | null) => (queue === "physician" ? 3 : queue === "supervisor" ? 2 : 1);
export const LEVEL_NAME: Record<number, string> = { 1: "coder", 2: "team lead", 3: "physician" };

export type TraceStep = { node: string; type: string; label: string; port: string | null; ms: number };

export type Claim = {
  encounter_id: string;
  icd10: { code: string; title: string }[];
  em: { code: string; title: string } | null;
  source: "autonomous" | "coder";
  reviewer_note: string | null;
  changed_from_proposal: string[] | null;
  em_changed: boolean;
  edits?: EditResult;
};

export type EncounterView = {
  encounter_id: string;
  flow_id: string;
  status: "pending_review" | "finalized" | string;
  waiting_on: string[];
  pending: { queue: string; reasons: string[]; proposed_codes: string[]; proposed_em: string | null; level?: number; home_queue?: string; passed?: Hop[] } | null;
  text: string;
  result: CodingResult | null;
  review: { action: string; codes?: string[]; em?: string | null; note?: string | null } | null;
  claim: Claim | null;
  outputs: Record<string, unknown> | null;
  trace: TraceStep[];
  latency_ms?: number;
};

export type EncounterRow = {
  encounter_id: string;
  created: number;
  flow_id: string;
  specialty: string;
  status: string;
  decision: string | null;
  router_score: number | null;
  n_codes: number;
  queue: string | null;
  preview: string;
};

export type PaletteField = {
  name: string;
  label: string;
  type: "number" | "select" | "multiselect" | "text" | "boolean";
  default: unknown;
  options: string[] | null;
  help: string;
};

export type PaletteNode = {
  type: string;
  label: string;
  category: "input" | "model" | "logic" | "review" | "output";
  description: string;
  outputs: string[];
  inputs: number;
  requires: string[];
  produces: string[];
  fields: PaletteField[];
};

export type FlowNode = {
  id: string;
  type: string;
  position: { x: number; y: number };
  config: Record<string, unknown>;
};
export type FlowEdge = { id?: string; source: string; sourceHandle?: string | null; target: string };
export type Flow = {
  id: string;
  name: string;
  description: string;
  settings: { model?: string };
  nodes: FlowNode[];
  edges: FlowEdge[];
};
export type Problem = { node: string | null; message: string; level: "error" | "warning" };

export type FlowSummary = {
  id: string;
  name: string;
  description: string;
  model: string;
  nodes: number;
  updated: number;
  valid: boolean;
};

export type ModelInfo = {
  name: string;
  dataset: { source: string; train: number; dev: number; test: number; synthetic: boolean } | null;
  claim_accuracy: number | null;
  automation_rate: number | null;
  auto_accuracy: number | null;
  trained_at: number;
  champion?: boolean;
  router_model?: string | null;
  rl?: string | null;
};

export type AutoLearn = {
  every: number;
  feedback: number;
  feedback_at_last_run: number;
  champion: string;
  running: string | null;
  runs: { job: string; model: string; base: string; reason: string; feedback: number; started: number; status?: string }[];
  shadow?: { reviewed_in_shadow: number; would_auto: number; agreed: number; agreement: number | null; agreement_lower_95: number | null };
};

export type LlmSettings = {
  default: { provider: string; model: string; configured: boolean; sends_phi_off_site: boolean; patient_details_held_back?: boolean };
  ollama: { provider: string; model: string; configured: boolean };
  openrouter: { provider: string; model: string; configured: boolean };
  privacy: string;
};

export type RlInfo = {
  base: string;
  decision: string;
  comparison: Record<string, { base: number | null; new: number | null }>;
  history: { epoch: number; mean_sample_reward: number | null; greedy_claim_accuracy: number | null; kl_to_reference: number }[];
  n_feedback: number;
  group: number;
};

export type Sample = { id: string; specialty: string; text: string; gold_codes: string[]; gold_em: string | null };

export type Job = {
  id: string;
  model: string;
  kind?: "train" | "rl";
  dataset?: string;
  epochs?: number;
  started: number;
  status: "running" | "succeeded" | "failed";
  log_tail: string[];
};

export type Dataset = {
  name: string;
  format: string;
  size?: number;
  builtin?: boolean;
  summary: Record<string, unknown> | null;
};

export type Metrics = { micro_precision: number; micro_recall: number; micro_f1: number; macro_f1: number; exact_match: number };

export type Report = {
  dataset: { source?: string; train: number; dev: number; test: number; synthetic: boolean; concept_labels: number; icd_codes: number };
  concept_extraction: Record<string, Metrics>;
  claim_codes: Record<string, Metrics>;
  em_accuracy: number | null;
  pipeline_claim_accuracy: number;
  code_quality?: { unsupported_code_rate: number; missed_code_rate: number; evidence_coverage: number | null; evidence_sample: number };
  claim_edits?: { deny_rate_predicted: number; deny_precision_predicted: number | null; deny_rate_gold: number };
  routing: {
    target_precision: number;
    threshold: number;
    automation_rate: number;
    auto_accuracy: number | null;
    review_rate: number;
    hard_flag_rate: number;
    errors_caught_by_review: number;
    curve: { threshold: number; automation_rate: number; auto_accuracy: number | null }[];
    budget_curve: { automation_rate: number; auto_accuracy: number }[];
    feature_importance: Record<string, number>;
    coverage?: number;
    selective_risk?: number | null;
    router_model?: string;
    calibration?: { ece: number; brier: number; reliability: { bin: string; n: number; mean_score: number; accuracy: number }[] };
  };
  by_specialty: { specialty: string; n: number; automation_rate: number; auto_accuracy: number | null; pipeline_accuracy: number }[];
  per_code: { code: string; support: number; precision: number; recall: number; f1: number }[];
  transformer_threshold: number;
  train_seconds: number;
  automl?: {
    blend?: { blend: number; threshold: number; leaderboard: { blend: number; threshold: number; claim_exact_match: number }[] } | number;
    router?: { selected: string; leaderboard: { model: string; automation_at_target: number; average_precision: number; threshold: number }[] };
    jepa?: Record<string, unknown> | null;
    rl?: RlInfo;
  };
};

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(typeof detail === "string" ? detail : (detail as { message?: string })?.message ?? `HTTP ${status}`);
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!res.ok) {
    let detail: unknown = res.statusText;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

const body = (b: unknown) => ({ body: JSON.stringify(b) });

export type ReleaseEntry = { seq: number; at: number; action: string; model: string; previous?: string | null; by: string;
  approved_by?: string | null; reason: string; fingerprint?: string | null; evidence?: Record<string, unknown> };
export type ReleaseStatus = { mode: "approval" | "auto"; min_shadow_cases: number; live: string; live_fingerprint: string | null;
  pending: ReleaseEntry[]; history: ReleaseEntry[] };
export type ShadowReport = { candidate: string; live: string; cases: number; live_correct: number; candidate_correct: number;
  candidate_only_correct: number; live_only_correct: number; agreement: number | null; verdict: string };

// The intelligence dashboard (GET /intelligence/dashboard). Sections are loosely typed: each may carry an error.
type Sec = { source?: string; error?: string; [k: string]: any }; // eslint-disable-line @typescript-eslint/no-explicit-any
export type Dashboard = { generated_at: number; note: string; automation: Sec; quality: Sec; documentation: Sec;
  us_claims: Sec; india_claims: Sec; model: Sec; sources: Sec; alerts: Sec; revenue_opportunities: { source: string; note: string } };

// Customer setup (GET /customer-config): provider and payer masters and coding conventions, with their review trail.
export type ConfigKind = "provider" | "payer" | "convention";
export type ConfigRecord = { record_id: string; id: string; version: string; kind: ConfigKind; market: string; title: string; source: string;
  effective_from: string; effective_to: string | null; status: "draft" | "review" | "approved" | "published" | "superseded" | "retired";
  author: string; reviewer: string | null; approver: string | null; supersedes?: string | null;
  content: Record<string, any> }; // eslint-disable-line @typescript-eslint/no-explicit-any
export type ConfigOverview = { markets: string[]; kinds: ConfigKind[]; convention_types: string[]; edit_packs: string[];
  in_force: { as_of: string; fingerprint: string | null; counts: Record<ConfigKind, number> }; waiting: Record<string, number>; records: ConfigRecord[] };

export type OpsAlerts = { open: number; channels: { webhook: boolean; email: boolean };
  alerts: { key: string; severity: string; title: string; detail: string; source: string; open: boolean; count: number; last: number }[] };

export type AssuranceReport = { week: string; reverified: number; with_hard_findings: number; hard_rate: number | null;
  findings_by_rule: Record<string, number>; hard_by_family: Record<string, number>; llm_disagreement_rate: number | null;
  controls: { families: Record<string, { reason: string; at: number }>; all: { reason: string; at: number } | null };
  chain: { ok: boolean; entries: number };
  store: { mode: "file" | "postgres"; separated: boolean; problems: string[]; reader?: string | null; writer?: string | null; owner?: string | null } };

export type SecondLook = {
  encounter_id: string; decision: string; reasons: string[]; case_id: string | null;
  plan: { tool: string; why: string; required: boolean }[];
  date_of_service?: string | null; date_of_service_source?: string | null;
  context?: { payer?: string | null; case_id?: string | null; unresolved?: string[]; prior_decisions?: { by?: string; action?: string }[] };
  planner?: { mode: "rules" | "llm"; requested?: string; model?: string; intent?: string; notes?: string[]; fallback?: string };
  trace: { id: string; steps: { tool: string; output: any; error: { kind: string; message: string } | null }[] };
};

export type ConnectionState = "ready" | "needs_setup" | "sandbox" | "not_built";
export type ConnectionLine = { id: string; system: string; carries: string; standard: string; state: ConnectionState; detail: string;
  address?: string; try_it?: boolean; counts?: Record<string, number> };
/** A sending system's key. `key` is present once only, in the reply that made it. */
export type IntegrationKey = { id: string; name: string; created: number; created_by: string | null; revoked: number | null;
  revoked_by: string | null; last_used: number | null; uses: number; active: boolean; key?: string };
export type IntegrationKeys = { keys: IntegrationKey[]; door: string; file_door?: string; max_in_use: number; per_minute: number };
// One thing a system sent. A document (HL7 v2, FHIR, C-CDA) is coded and names its encounter; a file (PDF, image,
// Word, text) is filed and names its cases. `source_ref` is the sender's own reference: a control id, or a file name.
export type InboundMessage = { id: string; key_id: string; source: string; received: number; sha256: string; bytes: number;
  format: string | null; document_type: string | null; source_ref: string | null;
  status: "received" | "coded" | "filed" | "route_to_person" | "rejected" | "failed"; reason: string | null;
  encounter_id: string | null; encounter_status: string | null; cases?: string[] };
export type InboundLog = { messages: InboundMessage[]; keys_in_use: number; messages_total: number; messages_last_day: number;
  last_received: number | null };
export type OutboxMessage = { id: string; state: "pending" | "sending" | "acknowledged" | "dead"; attempts: number;
  last_status: number | null; last_error: string | null; duplicate?: boolean };
export type Connections = { markets: string[]; coming_in: ConnectionLine[]; going_out: ConnectionLine[]; inside: ConnectionLine[];
  counts: Record<ConnectionState, number>; note: string };
export type ConnectionSample = { id: string; label: string; format: string; synthetic: boolean; text: string };
export type InboundDocument = { source_format: string; note_text: string; date_of_service: string | null; setting: string;
  payer: string | null; document_type: string | null; unresolved: string[]; findings?: unknown[] };
export type InteropCoded = { document: InboundDocument; status: "coded" | "route_to_person"; reason?: string; payer?: string | null;
  notes?: string[]; encounter?: { encounter_id?: string; status?: string; result?: { decision?: string; codes?: { code: string; title?: string }[];
    em?: { code?: string } | null; reasons?: string[] } } };

export const api = {
  secondLook: (id: string, dos?: string) =>
    req<SecondLook>(`/intelligence/check/${encodeURIComponent(id)}${dos ? `?date_of_service=${dos}` : ""}`, { method: "POST" }),
  health: () => req<{ ok: boolean; models: string[]; default_model: string }>("/health"),
  catalog: () => req<{ icd10: { code: string; title: string; category: string }[]; em: { code: string; title: string }[] }>("/catalog"),
  palette: () => req<PaletteNode[]>("/palette"),
  flows: () => req<FlowSummary[]>("/flows"),
  flow: (id: string) => req<{ flow: Flow; problems: Problem[] }>(`/flows/${id}`),
  saveFlow: (f: Flow) => req<{ flow: Flow; problems: Problem[] }>(`/flows/${f.id}`, { method: "PUT", ...body(f) }),
  createFlow: (f: Omit<Flow, "id"> & { id?: string }) => req<{ flow: Flow; problems: Problem[] }>("/flows", { method: "POST", ...body(f) }),
  deleteFlow: (id: string) => req<{ deleted: string }>(`/flows/${id}`, { method: "DELETE" }),
  validateFlow: (f: Flow) => req<{ problems: Problem[] }>("/flows/validate", { method: "POST", ...body(f) }),
  run: (text: string, flow_id: string, payer?: string, date_of_service?: string) =>
    req<EncounterView>("/encounters", { method: "POST", ...body({ text, flow_id, payer: payer || null, date_of_service: date_of_service || null }) }),
  editPacks: () => req<EditCatalog>("/edits/packs"),
  replayEdits: (eid: string, payer?: string, dos?: string) =>
    req<EditReplay>(`/encounters/${eid}/edits/replay?${new URLSearchParams({ ...(payer ? { payer } : {}), ...(dos ? { date_of_service: dos } : {}) })}`),
  encounters: (status?: string) =>
    req<{ items: EncounterRow[]; stats: Record<string, number> }>(`/encounters${status ? `?status=${status}` : ""}`),
  encounter: (id: string) => req<EncounterView>(`/encounters/${id}`),
  review: (id: string, r: { action: ReviewAction; codes?: string[]; em?: string | null; note?: string; reason?: string; to_queue?: string }) =>
    req<EncounterView>(`/encounters/${id}/review`, { method: "POST", ...body(r) }),
  advise: (id: string, sel?: { codes: string[]; em: string | null }) =>
    req<Advice>(`/encounters/${id}/advise`, { method: "POST", ...body(sel ?? {}) }),
  models: () => req<ModelInfo[]>("/models"),
  report: (model?: string) => req<Report>(`/report${model ? `?model=${model}` : ""}`),
  samples: (model?: string) => req<Sample[]>(`/samples${model ? `?model=${model}` : ""}`),
  datasets: () => req<Dataset[]>("/datasets"),
  uploadDataset: (name: string, format: string, content: string) =>
    req<{ name: string; summary: Record<string, unknown>; preview: { text: string; codes: string[]; em: string | null; specialty: string }[] }>(
      "/datasets",
      { method: "POST", ...body({ name, format, content }) },
    ),
  train: (b: { dataset: string; model_name: string; epochs: number; n?: number; target_precision?: number; jepa_epochs?: number; include_feedback?: boolean }) =>
    req<Job>("/train", { method: "POST", ...body(b) }),
  jobs: () => req<Job[]>("/jobs"),
  feedback: () => req<Record<string, unknown>[]>("/feedback"),
  audit: (id: string) => req<AuditEvent[]>(`/encounters/${id}/audit`),
  reviewReasons: () => req<{ reasons: Record<string, string>; trainable: string[] }>("/review-reasons"),
  reviewLadder: () => req<Ladder>("/review-ladder"),
  autolearn: () => req<AutoLearn>("/autolearn"),
  releases: () => req<ReleaseStatus>("/releases"),
  assurance: () => req<AssuranceReport>("/assurance"),
  opsAlerts: () => req<OpsAlerts>("/ops/alerts"),
  dashboard: () => req<Dashboard>("/intelligence/dashboard"),
  drift: () => req<Drift>("/assurance/drift"),
  policyRules: (market?: string) => req<PolicyRule[]>(`/policy-registry/rules${market ? `?market=${market}` : ""}`),
  policyCreateDraft: (rule: Record<string, unknown>) => req<PolicyRule>("/policy-registry/drafts", { method: "POST", body: JSON.stringify({ rule }) }),
  policyUpdateDraft: (ref: string, changes: Record<string, unknown>) =>
    req<PolicyRule>(`/policy-registry/drafts/${encodeURIComponent(ref)}`, { method: "PUT", body: JSON.stringify(changes) }),
  policyStep: (ref: string, action: string, body: Record<string, unknown> = {}) =>
    req<PolicyRule>(`/policy-registry/${encodeURIComponent(ref)}/${action}`, { method: "POST", body: JSON.stringify(body) }),
  confidenceSet: (id: string) => req<ConfidenceSet>(`/encounters/${encodeURIComponent(id)}/confidence-set`),
  conformal: () => req<{ model: string; calibration: Calibration | null }>("/conformal"),
  calibrate: (coverage = 0.9) => req<Calibration>("/conformal/calibrate", { method: "POST", body: JSON.stringify({ coverage }) }),
  connections: () => req<Connections>("/connections"),
  connectionSamples: () => req<ConnectionSample[]>("/connections/samples"),
  connectionKeys: () => req<IntegrationKeys>("/connections/keys"),
  makeConnectionKey: (name: string) => req<IntegrationKey>("/connections/keys", { method: "POST", ...body({ name }) }),
  revokeConnectionKey: (id: string) => req<IntegrationKey>(`/connections/keys/${id}/revoke`, { method: "POST" }),
  connectionReceived: () => req<InboundLog>("/connections/received"),
  sendToBilling: (eid: string) => req<OutboxMessage>(`/encounters/${eid}/send`, { method: "POST" }),
  outbox: () => req<{ counts: Record<string, number>; messages: OutboxMessage[]; signing_configured: boolean }>("/outbox?limit=100"),
  interopRead: (text: string) => req<InboundDocument>("/interop/read", { method: "POST", body: text, headers: { "Content-Type": "text/plain" } }),
  interopCode: (text: string) => req<InteropCoded>("/interop/code", { method: "POST", body: text, headers: { "Content-Type": "text/plain" } }),
  customerConfig: () => req<ConfigOverview>("/customer-config"),
  configDraft: (record: unknown) => req<ConfigRecord>("/customer-config/drafts", { method: "POST", ...body({ record }) }),
  configStep: (ref: string, step: "submit-review" | "approve" | "publish") =>
    req<ConfigRecord>(`/customer-config/${encodeURIComponent(ref)}/${step}`, { method: "POST", ...body({}) }),
  configRevise: (ref: string, changes: unknown) =>
    req<ConfigRecord>(`/customer-config/${encodeURIComponent(ref)}/revise`, { method: "POST", ...body(changes) }),
  configRetire: (ref: string, reason: string) =>
    req<ConfigRecord>(`/customer-config/${encodeURIComponent(ref)}/retire`, { method: "POST", ...body({ reason }) }),
  opsAlertResolve: (key: string, note: string) => req<unknown>("/ops/alerts/resolve", { method: "POST", ...body({ key, note }) }),
  assuranceRun: () => req<{ reverified: number; demoted: string[] }>("/assurance/run", { method: "POST" }),
  assuranceRestore: (family: string | null, reason: string) =>
    req<unknown>("/assurance/restore", { method: "POST", ...body({ family, reason }) }),
  releaseShadow: (m: string) => req<ShadowReport>(`/releases/${encodeURIComponent(m)}/shadow`, { method: "POST" }),
  releaseNominate: (m: string) => req<ReleaseEntry>(`/releases/${encodeURIComponent(m)}/nominate`, { method: "POST", ...body({}) }),
  releaseApprove: (m: string) => req<ReleaseEntry>(`/releases/${encodeURIComponent(m)}/approve`, { method: "POST", ...body({}) }),
  releaseReject: (m: string) => req<ReleaseEntry>(`/releases/${encodeURIComponent(m)}/reject`, { method: "POST", ...body({}) }),
  releaseRollback: (reason: string) => req<ReleaseEntry>("/releases/rollback", { method: "POST", ...body({ reason }) }),
  runAutolearn: () => req<Job>("/autolearn/run", { method: "POST" }),
  llm: () => req<LlmSettings>("/settings/llm"),
  draftQuery: (id: string, issues?: string[]) =>
    req<{ query: string; issues: string[] }>(`/encounters/${id}/query`, { method: "POST", ...body({ issues }) }),
};

export const pct = (x: number | null | undefined, d = 1) => (x == null ? "–" : `${(x * 100).toFixed(d)}%`);

export type Advice = {
  journey: {
    stages: { id: string; label: string; state: "done" | "now" | "next" }[];
    output: { summary: string; icd10: string[]; em: string | null; contains: string[] };
  };
  recommendations: { level: "act" | "check" | "info"; title: string; why: string; code: string | null; action: string | null }[];
};

// Drift of the last days against the weeks before (ml/codingict/drift.py).
export type DriftSignal = { key: string; label: string; status: "ok" | "watch" | "alert" | "not_enough"; measure?: string; value?: number;
  watch?: number; alert?: number; n_recent: number; n_baseline: number; detail: string };
export type Drift = { status: DriftSignal["status"]; signals: DriftSignal[]; recent_days: number; baseline_days: number; note: string };

// A payer policy rule in the registry (ml/codingict/policies/registry.py).
export type PolicyRule = { record_id: string; id: string; version: string; market: string; title: string; kind: string;
  source: string; licence: string; effective_from: string; effective_to: string | null; status: string; author: string;
  reviewer: string | null; approver: string | null; supersedes: string | null; content: Record<string, unknown>;
  metadata?: Record<string, unknown> };
// Confidence sets (ml/codingict/conformal.py): the codes the model cannot rule out at the calibrated coverage.
export type Calibration = { model: string; coverage: number; source: "reviews" | "synthetic"; n_codes: number; n_notes: number;
  probability_floor: number; note: string; at: number };
export type ConfidenceSet = { calibrated: boolean; model?: string; note?: string; coverage?: number; source?: string;
  codes?: { code: string; title?: string; confidence: number; proposed: boolean }[]; not_proposed?: string[]; incomplete?: string };
