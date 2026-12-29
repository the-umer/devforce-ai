export type Json = Record<string, unknown>;

export interface User { id: string; email: string; display_name: string; settings: { default_budget_usd?: number; default_require_plan_approval?: boolean } }

export interface Project {
  id: string; name: string; request: string; workflow: string; status: string; complexity: string | null; error: string | null;
  budget_usd: number; created_at: string; updated_at: string; completed_at: string | null; tasks_total: number; tasks_completed: number;
  pending_approvals: number; cost_usd: number; scripted: boolean;
}
export interface Criterion { id: string; text: string; check: string; target: string }
export interface PlannedTask {
  key: string; title: string; description: string; agent: string; depends_on: string[]; priority: string; expected_outputs: string[];
  write_paths: string[]; acceptance_criteria: Criterion[]; requirement_keys: string[];
}
export interface Check { name: string; passed: boolean; detail: string; informational: boolean }
export interface FinalReport {
  commit?: string; passed?: boolean; checks?: Check[]; changed_files?: string[];
  suites?: { suite: string; state: string; passed: number; failed: number; skipped: number; coverage_percent: number | null }[];
  reviews?: { total: number; rejected: number };
  validation?: { summary: string; criteria: { criterion_id: string; met: boolean; evidence: string }[]; known_limitations: string[]; ready_for_owner: boolean };
  resolution?: { root_cause?: string; fix?: string; regression_tests?: string[] };
}
export interface ProjectDetail extends Project {
  source: Json & { baseline_summary?: string[] };
  plan: { intake?: { summary: string; risks: string[]; assumptions: string[] }; proposal?: { summary: string; tasks: PlannedTask[] }; without?: string[] };
  final_report: FinalReport; require_plan_approval: boolean; max_parallel_tasks: number; max_attempts: number;
  milestones: { name: string; reached_at: string | null }[];
  requirements: { key: string; kind: string; text: string; acceptance_criteria: Criterion[] }[];
  repository: string | null; pull_request_url: string | null;
}
export interface Task {
  id: string; project_id: string; project_name: string; key: string; title: string; phase: string; agent_key: string; active_agent: string | null;
  priority: string; status: string; outcome: string | null; paused: boolean; blocked_reason: string | null; attempt: number; max_attempts: number;
  deadline: string | null; requires_approval: boolean; latest_report: string | null; dependencies: string[]; started_at: string | null;
  completed_at: string | null; created_at: string;
}
export interface TaskDetail extends Task {
  description: string; required_inputs: string[]; expected_outputs: string[]; acceptance_criteria: Criterion[]; requirement_keys: string[];
  write_paths: string[]; merged_commit: string | null; checks: Record<string, { passed: boolean; checks: Check[] }>; report: Record<string, Json>;
  assignments: { agent_key: string; assigned_by: string; attempt: number; outcome: string | null; created_at: string; ended_at: string | null }[];
  cost_usd: number;
}
export interface Step {
  id: number; run_id: string; agent_key: string; kind: string; created_at: string; model: string | null; provider: string | null;
  output_tokens: number; cost_usd: number; text: string; calls: { id: string; name: string; input: Json }[];
  results: { id: string; content: string; is_error: boolean }[];
}
export interface Approval {
  id: string; project_id: string; project_name: string; task_id: string | null; kind: string; requested_by: string; title: string; explanation: string;
  action: Json & { plan?: { tasks: PlannedTask[] }; questions?: string[]; tool?: string; arguments?: Json }; action_hash: string; status: string;
  created_at: string; decided_at: string | null; comment: string;
}
export interface Message {
  id: string; sender_agent_id: string; receiver_agent_id: string; project_id: string; task_id: string | null; message_type: string;
  message_content: Json; timestamp: string; priority: string;
}
export interface Finding { severity: string; file: string; line: number; title: string; detail: string; suggestion: string }
export interface Review {
  id: string; project_id: string; project_name: string; task_id: string; task_key: string; task_title: string; attempt: number; reviewer: string; kind: string;
  decision: string; summary: string; findings: Finding[]; created_at: string;
}
export interface TestReport {
  id: string; project_id: string; project_name: string; task_id: string | null; task_key: string; attempt: number; suite: string; trigger: string; state: string;
  total: number; passed: number; failed: number; skipped: number; coverage_percent: number | null; duration_ms: number; created_at: string;
}
export interface TestReportDetail extends TestReport { cases: { name: string; state: string; message: string }[]; output_tail: string }
export interface Event { id: number; project_id: string | null; task_id: string | null; actor: string; event: string; summary: string; created_at: string }
export interface Memory { id: string; kind: string; key: string; content: string; source: string; updated_at: string }
export interface Agent {
  key: string; role: string; description: string; display_name: string; model: string; tools: { name: string; allowed: boolean }[]; write_paths: string[];
  working_on: { task_id: string; key: string; title: string; project: string }[]; completed_assignments: number; average_seconds: number | null;
  cost_usd: number; lessons: string[];
}
export interface Metrics {
  projects_total: number; projects_active: number; projects_completed: number; tasks_failed: number; pending_approvals: number; active_agents: number;
  completed_assignments: number; average_task_seconds: number | null; input_tokens: number; output_tokens: number; cost_usd: number;
}
export interface System {
  models: Record<string, string>; scripted: boolean; anthropic_key: boolean; openai_key: boolean; google_key: boolean; openrouter_key: boolean; nvidia_key: boolean; github_token: boolean; sandbox: boolean;
  vector_search: boolean; limits: Record<string, number>;
}
export interface Notification { id: string; project_id: string | null; event: string; level: string; title: string; body: string; created_at: string; read_at: string | null }
