export type ViewName = 'response-spaces' | 'nodes' | 'capabilities' | 'environments' | 'credentials' | 'models' | 'personal-assistant' | 'model-capabilities' | 'ldap-users' | 'conversation-management' | 'flows' | 'runs' | 'cases' | 'schedules' | 'workbench' | 'agent-workbench';

export interface NodeDirectory {
  id: string; parent_id?: string | null; name: string; position: number; row_version: number;
}
export type ArtifactDataType = 'URL' | 'FILE';
export interface IOField {
  id?: string; field_key: string; display_name: string; data_type: ArtifactDataType;
  description: string; position?: number; required?: boolean;
  runtime_port?: boolean; output_scope?: 'FLOW' | 'OBSERVATION' | 'CASE';
}
export interface ExecutorConfig {
  startup_prompt: string; context_prompt: string; context_capability_ids: string[];
}
export type CapabilityAssetType =
  | 'SKILL' | 'PLUGIN' | 'MCP' | 'HOOK' | 'AGENT_DEFINITION'
  | 'CONTEXT'
  | 'CONTEXT_POLICY' | 'MEMORY_POLICY' | 'CRITIC_POLICY' | 'AGENT_PROFILE';
export interface CapabilityRef {
  id?: string; capability_id?: string; capability_type: CapabilityAssetType; capability_key: string;
  normalized_config: Record<string, unknown>; position?: number;
}
export interface CapabilityAsset {
  id: string; lineage_id: string; revision_number: number; is_latest: boolean;
  capability_type: CapabilityAssetType; capability_key: string;
  description: string; version: string; filename: string; content_hash: string; digest?: string;
  byte_size: number; import_id: string; created_at: string; reference_count: number;
  is_builtin: boolean; document: Record<string, unknown>;
  dependencies: Record<string, Record<string, string>>;
  dependency_build_state: 'NOT_REQUIRED' | 'PENDING' | 'READY' | 'FAILED';
  dependency_build_error?: string | null;
}
export interface CapabilityLineage {
  id: string; latest: CapabilityAsset; versions: CapabilityAsset[];
}
export type CapabilitySort = 'created_at' | 'name' | 'byte_size' | 'revision_number';
export type CapabilityCollectionSort = 'created_at' | 'name' | 'category' | 'member_count' | 'updated_at';
export interface RepositoryPage<T> { items: T[]; total: number; page: number; page_size: number }
export interface CapabilityDirectoryPage extends RepositoryPage<CapabilityLineage> {
  counts: Partial<Record<CapabilityAssetType, number>>; collection_total: number;
}
export interface CapabilityValidationResult {
  id: string; capability_version_id: string; environment_version_id: string | null;
  validator: string; status: 'RUNNING' | 'PASSED' | 'FAILED';
  report: {
    connection_ok?: boolean; error_kind?: string | null; error_code?: string;
    tool_catalog?: Array<{ name: string }>;
  };
  created_at: string; completed_at?: string | null;
}

export interface ContextBundleDocument { path: string; title: string; content_sha256: string }
export interface ContextBundleManifest { entrypoint: string | null; documents: ContextBundleDocument[]; conflict_policy: 'ORDERED_DOCUMENTS_LATER_WINS' }
export interface CapabilityCollection {
  id: string; name: string; category: string; description: string; row_version: number;
  members: CapabilityAsset[]; created_at: string; updated_at: string;
}
export interface CapabilityCollectionWrite {
  name: string; category: string; description: string; capability_ids: string[];
  row_version?: number | null;
}
export interface SkillSource {
  id: string; capability_key: string; filename: string; entry: string; content: string;
}
export interface SkillVersionComparison {
  previous: SkillSource; current: SkillSource; diff: string;
}
export interface CapabilityPackageMetadata {
  id: string; capability_key: string; capability_type: 'SKILL' | 'CONTEXT';
  filename: string; digest: string; version_no: number;
}
export interface CapabilityPackageFiles extends CapabilityPackageMetadata {
  entry: string; compiled_content: string | null; manifest: ContextBundleManifest | null;
  files: Array<{ path: string; title: string; byte_size: number; sha256: string; editable: boolean }>;
}
export interface CapabilityPackageFile {
  path: string; content: string | null; byte_size: number; editable: boolean;
  preview_unavailable: boolean; image: string | null;
}
export interface CapabilityPackageComparison {
  previous: CapabilityPackageMetadata; current: CapabilityPackageMetadata;
  files: Array<{ path: string; status: 'added' | 'deleted' | 'modified' | 'unchanged'; before_size: number; after_size: number }>;
}
export interface CapabilityPackageFileDiff {
  path: string; diff: string; preview_unavailable: boolean; previous_id: string; current_id: string;
}
export interface McpAuthenticationWrite {
  strategy: 'none' | 'bearer'; credential_id: string | null; expected_row_version: number;
}
export interface McpAuthentication {
  capability_version_id: string; strategy: 'none' | 'bearer'; credential_id: string | null;
  credential_name: string | null; row_version: number; editable: boolean; valid: boolean;
}
export interface McpSource {
  id: string; capability_key: string; filename: string; content: string;
  mcp_scripts: Array<{ server: string; filename: string; content_base64: string }>;
}
export interface CapabilityImportResult {
  id: string; capability_type: CapabilityAssetType; filename: string;
  content_hash: string; storage_key: string; capabilities: CapabilityAsset[];
}
export interface PluginSourceResolution {
  id: string; source_kind: 'GIT' | 'MARKETPLACE'; source_url: string; requested_commit: string; repo_path?: string | null;
  marketplace_plugin_name?: string | null; resolved_source_url?: string | null;
  resolved_commit?: string | null; resolved_repo_path?: string | null;
  state: 'PENDING' | 'READY' | 'PUBLISHED' | 'FAILED' | 'EXPIRED'; state_version: number;
  content_hash?: string | null; byte_size?: number | null; error_detail?: string | null;
  preview: {
    contributions?: { skills?: string[]; commands?: string[]; mcp_servers?: string[]; hook_events?: string[] };
    file_count?: number;
  };
  capability?: { capability_id: string; capability_type: 'PLUGIN'; capability_key?: string } | null;
  expires_at: string; resolved_at?: string | null; published_at?: string | null;
}
export interface MarketplaceCatalog {
  total?: number; page?: number; page_size?: number; query?: string;
  schema_version: 1; source: string; commit: string; repo_path?: string | null;
  marketplace_name: string; description?: string | null; version?: string | null; owner: string;
  plugins: Array<{ name: string; description?: string | null; version?: string | null; category?: string | null; author?: string | null }>;
}
export interface AgentProfileVersion {
  id: string; package_id: string; capability_key: string; version_no: number;
  digest: string; content_hash: string; state: 'PUBLISHED' | 'RETIRED';
  document: Record<string, unknown>; compatibility: {
    openhands_version: string; source_commit: string; schema_version: number;
    fields: Record<string, string>; server_profile_store: string; activation_semantics: string;
  }; created_at: string;
}
export interface NamedDeleteReference { id: string; name: string }
export interface BlockedCapabilityDelete {
  id: string; name: string; relation: 'NODE_CAPABILITY' | 'NODE_CONTEXT' | 'CAPABILITY_COLLECTION' | 'BUILTIN_CAPABILITY' | 'AGENT_WORKSPACE' | 'AGENT_CONVERSATION' | 'AUTOMATIC_RUN' | 'CAPABILITY_GOVERNANCE';
  nodes?: NamedDeleteReference[]; collections?: NamedDeleteReference[];
  workspaces?: NamedDeleteReference[]; conversations?: NamedDeleteReference[]; automatic_runs?: NamedDeleteReference[]; governance?: Array<{ id: string; relation: string }>;
}
export interface BlockedNodeDelete {
  id: string; name: string; relation: 'FLOW_NODE';
  flows: Array<NamedDeleteReference & { reference_count: number }>;
}
export interface BulkDeleteResult<T> { deleted_ids: string[]; blocked: T[] }
export interface ProviderBulkDeleteResult {
  deleted_ids: string[];
  session_reconfigured: number; automatic_reconfigured: number;
  automatic_needs_model_configuration: number;
}
export interface CapabilityBulkDeleteResult extends BulkDeleteResult<BlockedCapabilityDelete> {
  collection_changes: { updated: string[]; deleted: string[] };
}
export interface EnvironmentVersion {
  id: string; environment_id: string; version_no: number; parent_version_id?: string | null;
  description: string;
  state: 'PUBLISHING' | 'READY' | 'FAILED'; image_reference: string; image_digest: string;
  base_image_reference: string; base_image_digest: string;
  runtime_capabilities: string[];
  manifest: { commands?: Record<string, string>; [key: string]: unknown };
  error_detail?: string | null; run_reference_count: number; flow_run_reference_count?: number;
  reference_count: number; created_at: string;
}
export interface EnvironmentVersionRunPage {
  items: Array<{
    id: string; name: string; flow_definition_id: string; run_no: number; run_mode: 'MANUAL' | 'AUTOMATIC';
    parent_flow_run_id: string | null; state: string; started_at: string; finished_at: string | null;
  }>;
  total: number; page: number; page_size: number;
}
export interface EnvironmentSetupSession {
  id: string; environment_id: string; base_version_id?: string | null;
  state: 'STARTING' | 'RUNNING' | 'PUBLISHING' | 'PUBLISHED' | 'FAILED' | 'CANCELLED' | 'EXPIRED';
  base_image_reference: string; expires_at: string; error_detail?: string | null;
}
export interface TerminalEnvironment {
  id: string; name: string; description: string; row_version: number;
  versions: EnvironmentVersion[]; active_sessions: EnvironmentSetupSession[];
  created_at: string; updated_at: string;
}
export interface TerminalEnvironmentWrite {
  name: string; description: string; row_version?: number | null;
}
export interface WebsiteCredential {
  id: string; name: string; target_host: string; target_path: string; include_subdomains: boolean;
  auth_type: 'USERNAME_PASSWORD' | 'PASSWORD' | 'TOKEN'; has_username: boolean; has_secret: boolean;
  secret_hint?: string | null; row_version: number;
  environment_names: { username?: string; password?: string; token?: string };
  created_at: string; updated_at: string;
}
export interface WebsiteCredentialWrite {
  name: string; target_host: string; target_path: string; include_subdomains: boolean;
  auth_type: 'USERNAME_PASSWORD' | 'PASSWORD' | 'TOKEN'; username?: string | null; secret?: string | null;
  row_version?: number | null;
}
export interface AgentWorkspaceGitCredentialBinding {
  id: string; repository_url: string; has_token: boolean;
}
export interface AgentConversationCredentialSyncEntry extends WebsiteCredential {
  sync_state: 'CURRENT' | 'NEW' | 'MODIFIED' | 'UNRECORDED';
  inherited_from_binding_id?: string;
  registered_in_runtime?: boolean;
}
export interface AgentConversationCredentialSyncState {
  initialized_at?: string | null;
  credentials: AgentConversationCredentialSyncEntry[];
}
export interface NodeAsset {
  id: string; directory_id?: string | null; name: string; description: string;
  icon_kind: string; icon_value: string; row_version: number;
  workspace_ref?: string;
  inputs: IOField[]; outputs: IOField[]; executor: ExecutorConfig | null;
  context_capabilities: Array<{ id: string; capability_key: string; digest: string; content_hash: string; text: string }>;
  created_at: string; updated_at: string;
}
export interface NodeAssetWrite {
  directory_id?: string | null; name: string; description: string;
  icon_kind: string; icon_value: string;
  row_version?: number | null; inputs: IOField[]; outputs: IOField[];
  executor: ExecutorConfig;
}

export type ModelProtocol = 'CHAT_COMPLETIONS' | 'RESPONSES' | 'ANTHROPIC';
export interface ProviderModel {
  id?: string; model_name: string; enabled: boolean; is_default: boolean;
  /** Manual override; null/undefined = Talos derives it from the model name. */
  protocol?: ModelProtocol | null;
  /** Read-only: the protocol actually used for this model. */
  effective_protocol?: ModelProtocol;
  default_reasoning_effort?: string | null; supported_reasoning_efforts?: string[];
  context_window?: number | null;
}
export interface ProviderUsageQuery {
  url: string; method: 'GET' | 'POST'; expression: string; headers: Record<string, string>;
}
export interface ModelCapability {
  model_name: string;
  supports_vision: boolean;
  default_supports_vision: boolean;
  customized: boolean;
}

export interface ModelProvider {
  id: string; name: string; base_url: string; auth_type: 'API_KEY' | 'CODEX_OAUTH';
  protocols: ModelProtocol[];
  usage_query?: ProviderUsageQuery | null;
  has_api_key: boolean; api_key_hint?: string | null; oauth_connected: boolean;
  oauth_account_email?: string | null; oauth_device_pending: boolean;
  connection_state: string; reference_node_count: number; available_for_nodes: boolean;
  /** At most one provider is primary; new conversations default to it. */
  is_primary: boolean;
  available_for_prompt_gates: boolean;
  row_version: number; models: ProviderModel[];
  created_at: string; updated_at: string;
}

export interface PersonalAssistantProfile {
  default_model_provider_id: string | null;
  default_model_name: string | null;
  default_reasoning_effort: string | null;
  workspace_id?: string | null;
  capability_version_ids: string[];
  credential_ids: string[];
  /** Most recent unresolved background evaluation error, if any. */
  evaluation_status?: PersonalAssistantEvaluationStatus | null;
}

export interface PersonalAssistantEvaluationStatus {
  error_code: string | null;
  attempts: number;
  configuration_error: boolean;
  updated_at?: string;
}

export interface PersonalAssistantMemory {
  id: string; text: string; type: string; state: string; entities: string[];
  occurred_start: string | null; mentioned_at: string | null; document_id: string | null;
  binding_id: string | null;
}

export interface PersonalAssistantMemoryPage { items: PersonalAssistantMemory[]; total: number; }
export interface ModelProviderWrite {
  name: string; auth_type: 'API_KEY' | 'CODEX_OAUTH'; base_url: string;
  api_key?: string | null; row_version?: number | null;
  usage_query?: ProviderUsageQuery | null;
  models: ProviderModel[];
}
export interface ModelProviderDiscoveryWrite {
  base_url: string; api_key?: string | null; provider_id?: string | null;
}
export interface ModelProviderUsage {
  metrics?: Array<{ label: string; value: number | null; currency: boolean; percentage: boolean }>;
  status: 'AVAILABLE' | 'UNLIMITED' | 'UNAVAILABLE';
  spend?: number; max_budget?: number; remaining?: number; reason?: string;
}
export interface ModelProviderUsagePreviewWrite extends ModelProviderDiscoveryWrite {
  usage_query: ProviderUsageQuery | null;
}
export interface CodexDeviceAuthorization {
  verification_url: string; user_code: string; expires_at: string; interval: number;
}
export interface CodexOAuthStatus {
  state: string; connected: boolean; account_email?: string | null;
  model_count?: number; model_sync_error?: string | null;
}
export interface GatePolicy {
  id?: string; stage: 'START' | 'END'; position: number;
  gate_type: 'PROMPT' | 'PYTHON'; enabled: boolean;
  timeout_seconds: number; config: Record<string, unknown>; content_hash?: string;
  /** This policy always runs in a separate sidecar Agent conversation. */
  agent_preset?: GateAgentPreset | null;
}
/** A gate has a deliberately narrow, isolated Agent model preset. */
export interface GateAgentPreset {
  model_provider_id?: string | null;
  model_name?: string | null;
  reasoning_effort?: string | null;
}
/** A per-launch Agent preset. Capability versions are frozen when the first
 * automatic FlowNode conversation is reserved. */
export interface AgentPreset {
  capability_version_ids: string[];
  model_provider_id?: string | null;
  model_name?: string | null;
  reasoning_effort?: string | null;
  /** Ordered alternatives used only when this frozen policy explicitly permits fallback. */
  fallback_models?: Array<{ model_provider_id: string; model_name: string; reasoning_effort?: string | null }>;
  /** Enables only the node's own free-text context, never repository Context. */
  node_context_enabled: boolean;
  /** Launch-only editable copy of the node's own free-text context. */
  node_context_prompt?: string | null;
}
export interface FlowNode {
  id?: string; instance_key: string; node_asset_id: string; alias?: string | null;
  position_x: number; position_y: number; config_override: Record<string, unknown>;
  gates: GatePolicy[];
}
export interface FlowEdge {
  id?: string; source_instance_key: string; target_instance_key: string;
  position: number;
}
export interface FlowPortMapping {
  id?: string; source_instance_key: string; source_output_key: string;
  target_instance_key: string; target_input_key: string;
  runtime_port?: boolean;
}
export interface FlowDefinition {
  id: string; name: string; description: string; default_entry_key?: string | null;
  row_version: number; nodes: FlowNode[]; edges: FlowEdge[]; port_mappings: FlowPortMapping[];
  created_at: string; updated_at: string;
}
export interface FlowWrite {
  name: string; description: string; default_entry_key?: string | null;
  row_version?: number | null; nodes: FlowNode[]; edges: FlowEdge[]; port_mappings: FlowPortMapping[];
}

export interface ArtifactVersion {
  id: string; flow_run_id: string; producer_attempt_id?: string | null;
  consumer_node_key?: string | null;
  field_key: string; version_no: number; artifact_type: string;
  storage_key?: string | null; uri?: string | null; inline_content?: string | null;
  content_hash: string; byte_size: number; mime_type: string; source: string;
  metadata: Record<string, unknown>; created_at: string;
}
export interface ArtifactVersionPage {
  items: ArtifactVersion[]; total: number; page: number; page_size: number;
}
export interface RuntimeArtifactAuditPage {
  items: Array<{
    producer_attempt_id: string; producer_node_run_id: string; field_key: string; content_hash: string;
    evidence: { kind: 'FORMAL_COMPLETION_ID_REPLAY' | 'CONTENT_HASH_MATCH_ONLY'; runtime_completion_event_ids: string[] };
    artifacts: Array<{
      id: string; version_no: number; artifact_type: string; byte_size: number; mime_type: string;
      runtime_completion_event_id?: string | null; created_at: string;
      input_references: Array<{ consumer_attempt_id: string; input_field_key: string; binding_source: string }>;
    }>;
    workspace_impact: { workspace_ref_recorded: boolean; work_directory_count: number };
    cleanup: { state: 'CONFIRMATION_REQUIRED'; proposed_action: 'NO_ACTION_IN_THIS_RELEASE'; plan_reference_artifact_ids: string[]; reasons: string[] };
  }>;
  total: number; page: number; page_size: number; read_only: true;
  cleanup: { state: 'CONFIRMATION_REQUIRED'; message: string };
}
export interface InputBinding {
  id: string; input_field_key: string; artifact_version_id: string; binding_source: string;
}
export interface GateEvaluation {
  id: string; stage: 'START' | 'END'; policy_snapshot_key: string; policy_position: number;
  evaluation_attempt: number; state: string; decision: 'PASS' | 'FAIL' | 'ERROR';
  result: { summary?: string; reasons?: string[]; [key: string]: unknown };
  /** Platform-owned output-contract review, rather than an author gate. */
  is_platform_output_review?: boolean;
  reviewed_artifacts?: Array<{ id: string; field_key: string; filename: string; artifact_type: string; byte_size: number }>;
  reviewed_downstream_consumers?: Array<{
    instance_key: string; alias?: string | null; asset_name?: string | null;
    mappings: Array<{ source_output_key: string; target_input: { field_key: string; display_name?: string; data_type?: string; description?: string; declared?: boolean } }>
  }> ;
  conversation_available?: boolean;
  /** Safe, immutable explanation of what this Gate Agent was asked to review. */
  review_projection?: {
    schema_version: number;
    criteria: { instructions: string; script: string };
    review_context: {
      stage?: string;
      node?: { instance_key?: string; alias?: string | null; asset_name?: string | null; inputs?: unknown[]; outputs?: unknown[] };
      input_bindings: Array<{ input_field_key?: string; binding_source?: string; artifact: GateReviewArtifact }>;
      candidate_outputs: GateReviewArtifact[];
      downstream_consumers: Array<{ instance_key?: string; alias?: string | null; asset_name?: string | null; mappings?: unknown[] }>;
    };
  } | null;
  /** The isolated Gate Agent configuration recorded for this execution. */
  agent_preset?: GateAgentPreset | null;
  usage?: TokenUsageSummary;
  error_code?: string | null; log_excerpt?: string; created_at: string;
}
export interface GateReviewArtifact {
  id?: string; field_key?: string; version_no?: number; filename?: string;
  artifact_type?: string; content_hash?: string; byte_size?: number; mime_type?: string; source?: string;
  review_preview?: { kind: 'TEXT' | 'BINARY' | 'URL'; character_count?: number; byte_count?: number; truncated?: boolean };
}
export type AttemptState =
  | 'WAITING_INPUT' | 'START_GATES' | 'START_BLOCKED' | 'WAITING_START_CONFIRMATION'
  | 'EXECUTING' | 'WAITING_HUMAN' | 'WAITING_CONFIRMATION' | 'END_GATES' | 'END_BLOCKED'
  | 'WAITING_ACCEPTANCE' | 'ACCEPTED' | 'REJECTED' | 'CANCELLED';
export interface RuntimeConfirmationAction {
  action_id: string; tool_call_id: string; tool_name: string;
  arguments: Record<string, unknown>; security_risk: string; summary: string; digest: string;
}
export interface RuntimeConfirmationBatch {
  id: string; attempt_id: string; conversation_id: string; runtime_conversation_id: string;
  runtime_cursor?: string | null; pending_actions_digest: string;
  pending_actions: RuntimeConfirmationAction[];
  risk_summary: Array<{ action_id: string; security_risk: string; summary: string }>;
  action_count: number; state: 'PENDING' | 'DECIDING' | 'APPROVED' | 'REJECTED' | 'EXPIRED' | 'CANCELLED';
  decision_accept?: boolean | null; decision_reason?: string | null; decided_by?: string | null;
  decided_at?: string | null; runtime_response_cursor?: string | null; state_version: number;
  created_at: string; updated_at: string;
}
export interface NodeAttempt {
  id: string; node_run_id: string; attempt_no: number; snapshot_id: string;
  state: AttemptState; state_version: number; runtime_phase?: string | null;
  runtime_adapter?: string | null;
  runtime_job_id?: string | null; conversation_id?: string | null; binding_id?: string | null; runtime_cursor?: string | null;
  workspace_ref?: string | null; error_code?: string | null; error_detail?: string | null;
  runtime_cancel_recovery_modes: Array<'RECONCILE_PARENT' | 'DELETE_MANAGED_RUNTIME'>;
  startup_mode?: 'SKILL' | 'PROMPT' | 'CHAT'; startup_capability_key?: string | null;
  startup_prompt?: string | null;
  context_ids?: string[] | null;
  /** Context versions actually frozen on this Attempt's first Agent session. */
  frozen_session_contexts?: Array<{ id: string; capability_key: string; digest: string; text: string }>;
  /** Immutable launch capabilities configured for this node execution. */
  frozen_agent_capabilities?: Array<{
    id: string; capability_type: string; capability_key: string; digest: string; text?: string;
  }>;
  automatic_progress?: {
    stage: string; task_type?: string | null; task_state?: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'RETRY' | 'DEAD' | null;
    attempts: number; max_attempts: number; last_processed_at?: string | null; next_retry_at?: string | null;
    task_error?: string | null; needs_attention: boolean;
    runtime_wakeup?: {
      task_state: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'RETRY' | 'DEAD';
      attempts: number; max_attempts: number; last_processed_at?: string | null; next_retry_at?: string | null;
    } | null;
    runtime_poll?: {
      task_state: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'RETRY' | 'DEAD';
      attempts: number; max_attempts: number; last_processed_at?: string | null; next_retry_at?: string | null;
    } | null;
  } | null;
  agent_preset?: AgentPreset | null;
  gate_policies: GatePolicy[];
  output_targets?: Record<string, { artifact_type: 'URL' | 'FILE'; display_name?: string; description?: string; title?: string }>;
  /** Immutable output IDs selected from this Attempt's current formal completion. */
  candidate_output_set?: {
    id: string; completion_event_id: string; status: string; artifact_ids: string[];
    gate_error_code?: string | null; created_at: string;
  } | null;
  input_bindings: InputBinding[]; artifacts: ArtifactVersion[];
  gate_evaluations: GateEvaluation[]; runtime_confirmation_batches: RuntimeConfirmationBatch[];
  usage?: TokenUsageSummary;
  created_at: string; updated_at: string;
}
export interface GateRemediationResult {
  attempt: NodeAttempt;
  /** Safe Talos binding identity used to open the newly created revision conversation. */
  binding_id: string;
}
export interface NodeRun {
  id: string; flow_run_id: string; flow_node_snapshot_key: string; sequence_no: number;
  name?: string | null;
  state: 'ACTIVE' | 'ACCEPTED' | 'FAILED' | 'CANCELLED'; accepted_attempt_id?: string | null;
  created_from: string; activated_at: string; attempts: NodeAttempt[]; usage?: TokenUsageSummary;
}
export interface AutomaticNodePlan {
  startup_prompt: string;
  agent_preset: AgentPreset;
  gates: GatePolicy[];
  artifact_ids: Record<string, string>;
  input_urls: Record<string, string>;
}
export interface FlowRunAutomaticRecord extends FlowRun {
  flow_run_id: string;
  start_node_key: string; reachable_node_keys: string[];
  node_plans: Record<string, AutomaticNodePlan>;
  readiness: { ready: boolean; issues: Array<{ code: string; node_key: string; message: string }> };
}
export interface StepwiseRuntimePortMapping {
  source_instance_key: string; source_output_key: string;
  target_instance_key: string; target_input_key: string;
}
export interface StepwiseRuntimePortFieldWrite {
  field_key: string; display_name: string; data_type: ArtifactDataType; description: string;
}
export interface StepwiseRuntimePortsWrite {
  expected_active_snapshot_version: number;
  node_ports: Record<string, { inputs: StepwiseRuntimePortFieldWrite[]; outputs: StepwiseRuntimePortFieldWrite[] }>;
  port_mappings: StepwiseRuntimePortMapping[];
}
export interface StepwiseNodeDraft {
  row_version: number;
  rerun_source_node_run_id?: string | null;
  startup_mode: 'PROMPT';
  startup_prompt?: string | null;
  agent_preset?: AgentPreset | null;
  gates: GatePolicy[];
  context_ids?: string[] | null;
  input_bindings: Array<Pick<InputBinding, 'input_field_key' | 'artifact_version_id' | 'binding_source'>>;
}
export interface FlowRunStepwiseRecord extends FlowRun {
  /** The top-level FlowRun whose workbench owns this stepwise execution. */
  parent_flow_run_id: string;
  /** Persisted initial canvas selection for records that have no NodeRun yet. */
  start_node_key?: string | null;
  /** Editable node configuration; an Attempt exists only after explicit start. */
  stepwise_node_drafts?: Record<string, StepwiseNodeDraft>;
}

export interface StepwiseTemplateNodeReadiness {
  node_key: string; node_name: string; status: 'READY' | 'INCOMPLETE' | 'MISSING_DRAFT';
  missing_fields: string[]; has_prompt: boolean; has_agent: boolean; gate_count: number;
  mapped_input_fields: string[];
}
export interface StepwiseTemplateReadiness {
  ready: boolean; start_node_key: string; reachable_node_keys: string[];
  missing_node_keys: string[]; incomplete: Record<string, string[]>;
  nodes: StepwiseTemplateNodeReadiness[];
}

export interface FlowRunStepwiseRecordWrite {
  name?: string;
  start_node_key: string;
}
export interface FlowRunAutomaticRecordSummary {
  git_identity?: GitIdentity | null;
  id: string; flow_run_id?: string | null; run_no: number; name: string; state: FlowRun['state'];
  row_version: number; schedule_id?: string | null; schedule_name?: string | null;
  schedule_occurrence_id?: string | null; started_at: string; finished_at?: string | null;
  plan: { start_node_key: string; reachable_node_count: number; configured_node_count: number;
    readiness: { ready: boolean; issue_count: number } };
  progress: { node_runs: number; accepted: number; terminal: number; active: number };
  usage?: TokenUsageSummary;
}
export interface FlowRunAutomaticRecordWrite {
  name?: string; environment_version_id: string; start_node_key: string;
  node_plans?: Record<string, AutomaticNodePlan>;
}
export interface FlowRunAutomaticRecordUpdate {
  expected_row_version: number; name: string; start_node_key: string;
  node_plans: Record<string, AutomaticNodePlan>;
}
export interface AutomaticRecordConfig {
  name?: string | null; start_node_key: string;
  node_plans: Record<string, AutomaticNodePlan>;
}
export interface AutomaticRecordConfigDocument {
  format: 'talos.continuous-record-config' | 'flowweave.continuous-record-config'; version: 1;
  exported_at?: string; source?: { flow_definition_id?: string; flow_run_id?: string };
  records: AutomaticRecordConfig[];
}
export interface StepwiseInitialConfiguration {
  startup_prompt?: string | null;
  agent_preset: AgentPreset;
  gates: GatePolicy[];
  input_urls: Record<string, string>;
}
export interface StepwiseRecordConfig {
  name?: string | null;
  start_node_key: string;
  initial_configuration: StepwiseInitialConfiguration;
}
export interface StepwiseRecordConfigDocument {
  format: 'talos.stepwise-record-config' | 'flowweave.stepwise-record-config'; version: 1;
  exported_at?: string; source?: { flow_definition_id?: string; flow_run_id?: string };
  records: StepwiseRecordConfig[];
}
export type RecordConfigDocument = AutomaticRecordConfigDocument | StepwiseRecordConfigDocument;
export interface SnapshotFlowNode extends FlowNode {
  asset: NodeAsset;
  runtime_port_overrides?: { inputs?: IOField[]; outputs?: IOField[] };
}
export interface SnapshotDefinition extends Omit<FlowDefinition, 'nodes'> {
  nodes: SnapshotFlowNode[];
}
export interface RunSnapshot {
  id: string; version: number; schema_version: number; definition_hash: string;
  environment_version_id?: string | null;
  definition: SnapshotDefinition;
  created_at: string;
}
export interface CaseStageExecution {
  flow_run_id?: string; parent_flow_run_id?: string | null; run_mode?: 'MANUAL' | 'AUTOMATIC'; state: string; message?: string;
  progress?: { accepted: number; terminal: number; active: number };
  active_node?: { node_key: string; node_name: string; state: AttemptState; error_code?: string | null } | null;
  nodes?: Array<{ node_key: string; node_name: string; state: string; active: boolean }>;
  edges?: Array<{ source: string; target: string }>;
  ready_node_keys?: string[];
  automatic_block?: FlowRun['automatic_block'];
  finished_at?: string | null;
}
export interface CaseStage {
  id: string; case_id: string; stage_key: string; name: string; objective: string;
  position: number; flow_run_id?: string | null; current_execution_flow_run_id?: string | null; execution_mode: 'STEPWISE' | 'CONTINUOUS';
  state: 'PENDING' | 'ACTIVE' | 'REVIEW_PENDING' | 'COMPLETED' | 'SKIPPED'; execution?: CaseStageExecution | null;
  created_at: string; updated_at: string;
}
export interface CaseStageTemplate {
  id: string; name: string; execution_mode: 'STEPWISE' | 'CONTINUOUS'; state: string;
  parent_flow_run_id?: string | null; start_node_key: string; reachable_node_keys: string[];
}
export interface CaseAgentTask {
  id: string; case_id: string; stage_id?: string | null; task_key: string;
  task_type: 'OBSERVE' | 'PROPOSE_REVISION' | 'REVIEW';
  state: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  flow_run_id?: string | null; node_attempt_id?: string | null;
  input_context: Record<string, unknown>; result: Record<string, unknown>;
  created_at: string; updated_at: string;
}
export interface CaseControlPlan {
  id: string; case_id: string; stage_id: string; source_binding_id?: string | null;
  execution_flow_run_id?: string | null; node_run_id?: string | null; node_attempt_id?: string | null;
  action: 'CREATE_EXECUTION_COPY' | 'CONFIGURE_EXECUTION' | 'START_EXECUTION' | 'START_STEPWISE_NODE' | 'ACCEPT_STEPWISE_ATTEMPT' | 'REJECT_STEPWISE_ATTEMPT' | 'CANCEL_STEPWISE_ATTEMPT' | 'STOP_EXECUTION' | 'RERUN_STEPWISE_NODE' | 'COPY_CONTINUOUS_EXECUTION' | 'ADVANCE_CASE_STAGE' | 'COMPLETE_CASE' | 'CONCLUDE_CASE';
  state: 'PENDING' | 'VALIDATED' | 'EXECUTING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  idempotency_key: string; retry_of_plan_id?: string | null; reason: string; input_snapshot: Record<string, unknown>; result: Record<string, unknown>;
  error_code?: string | null; created_at: string; validated_at?: string | null; executed_at?: string | null;
}
export interface CaseFeedbackDelivery {
  id: string; round_id: string; binding_id: string; source_kind: 'EXECUTION' | 'CASE_CHANGE';
  execution_event_id?: string | null;
  state: 'PENDING' | 'HELD' | 'LEASED' | 'SUBMITTING' | 'ACKNOWLEDGED' | 'RUN_REQUESTED' | 'DELIVERED' | 'FAILED' | 'AMBIGUOUS' | 'AUDIT_ONLY';
  batch_id?: string | null; message_event_id?: string | null; error_code?: string | null;
}

export interface CaseDecisionProposal {
  id: string; case_id: string; flow_run_id: string; node_run_id?: string | null;
  node_attempt_id?: string | null; proposal_key: string;
  action: 'START_STAGE_EXECUTION' | 'CONTINUE_STEPWISE' | 'STOP_FLOW_RUN' | 'RERUN_STEPWISE_NODE' | 'COPY_AUTOMATIC_RUN';
  state: 'PROPOSED' | 'EXECUTED' | 'FAILED' | 'SUPERSEDED'; reason: string;
  payload: Record<string, unknown>; result: Record<string, unknown>; created_at: string; executed_at?: string | null;
}
export interface CaseArtifactMaterial {
  id: string; kind: 'ARTIFACT'; artifact_version_id: string; stage_key: string;
  execution_flow_run_id: string; node_key: string; node_run_id: string; node_attempt_id: string;
  completion_event_id?: string | null; field_key: string; version_no: number;
  artifact_type: 'URL' | 'FILE'; name: string; mime_type?: string | null; byte_size?: number | null;
  content_hash?: string | null; state: 'CANDIDATE' | 'ACCEPTED' | 'REJECTED' | 'CANCELLED' | 'SUPERSEDED';
  candidate_status?: string | null; uri?: string | null; content_url?: string | null;
  registered_at: string; content_access: 'EXTERNAL_URI' | 'PLATFORM_ARTIFACT';
}
export interface CaseMaterial {
  kind: 'LINK' | 'FILE'; name: string; value: string;
}
export interface CaseBasics {
  name: string; description: string; objective: string;
  materials: CaseMaterial[]; work_directory_id: string | null;
}
export interface CaseSessionConfig {
  model_provider_id: string; model_name: string; reasoning_effort: string | null;
  capability_version_ids: string[]; credential_ids: string[];
}
export interface Case {
  id: string; name: string; objective: string;
  description?: string; materials?: CaseMaterial[]; work_directory_id?: string | null;
  session_config?: CaseSessionConfig;
  state: 'DRAFT' | 'ACTIVE' | 'PAUSED' | 'COMPLETED' | 'ARCHIVED';
  pause_reason?: 'MANUAL' | 'WAITING_HUMAN' | 'CONCLUSION_PROPOSED' | 'EXECUTION_CANCELLED' | null;
  pause_note?: string | null;
  control_conversation_binding_id?: string | null;
  control_work_directory_id?: string | null;
  current_control_round_id?: string | null;
  control_rounds?: CaseControlRound[];
  row_version: number; stages: CaseStage[]; flow_run_ids: string[]; tasks: CaseAgentTask[];
  control_plans: CaseControlPlan[]; decision_proposals: CaseDecisionProposal[];
  feedback_deliveries?: CaseFeedbackDelivery[];
  created_at: string; updated_at: string;
}

export interface CaseControlRound {
  id: string; binding_id: string | null; display_title?: string | null; state: 'PENDING' | 'STARTED' | 'FAILED' | 'DELETED';
  is_current: boolean; error_code: string | null; created_at: string; started_at: string | null;
}

export interface FlowRunSummary {
  id: string; flow_definition_id: string; flow_name?: string | null;
  flow_row_version?: number | null; run_no: number; name: string; state: string;
  run_mode?: 'MANUAL' | 'AUTOMATIC';
  completion_mode?: string | null; active_snapshot_version?: number | null;
  environment_version_id?: string | null;
  runtime_status?: string | null; runtime_write_available?: boolean;
  runtime_message?: string | null;
  usage?: TokenUsageSummary;
  started_at: string; updated_at: string; finished_at?: string | null;
}
export interface GitIdentity { author: string; email: string }
export interface FlowRun extends FlowRunSummary {
  git_identity?: GitIdentity | null;
  row_version: number; active_snapshot_id: string; active_snapshot_version: number;
  parent_flow_run_id?: string | null;
  schedule_id?: string | null; schedule_name?: string | null;
  schedule_occurrence_id?: string | null;
  environment_version?: EnvironmentVersion | null;
  lark_folder_token: string | null; lark_folder_url: string | null;
  automatic_block?: {
    code: 'AUTOMATIC_PLAN_GATE_ID_MISSING';
    gates: Array<{ node_key: string; position: number }>;
  } | null;
  progress: { accepted: number; terminal: number; active: number };
  snapshots: RunSnapshot[]; node_runs: NodeRun[]; artifacts: ArtifactVersion[];
}
export interface FlowRunScheduleOccurrence {
  id: string; scheduled_for?: string | null; trigger_kind: 'SCHEDULED' | 'MANUAL';
  config_version: number; state: 'PENDING' | 'STARTED' | 'FAILED'; error_detail?: string | null; flow_run?: FlowRun | null;
}
export interface FlowRunScheduleOccurrencePage {
  items: FlowRunScheduleOccurrence[]; total: number; page: number; page_size: number;
}
export interface FlowRunSchedule {
  id: string; flow_definition_id: string; environment_version_id: string; name: string;
  source_flow_run_id?: string | null; run_mode: 'MANUAL' | 'AUTOMATIC'; start_node_key: string; interval_minutes: number;
  cron_expression?: string | null;
  source_flow_run?: { id: string; name: string; run_no: number; state: string } | null;
  status: 'ACTIVE' | 'PAUSED'; next_run_at?: string | null; row_version: number;
  config_version: number; last_run_at?: string | null; has_execution: boolean;
  created_at: string; updated_at: string;
}
export interface FlowRunScheduleWrite {
  name: string; source_flow_run_id: string; cron_expression: string;
}
export interface FlowRunScheduleTemplate {
  id: string; name: string; flow_definition_id: string; flow_name?: string | null;
  parent_flow_run_id: string; parent_flow_run_name?: string | null; parent_flow_run_no?: number | null;
  state: string; run_no: number;
}
export interface RunEvent {
  cursor: number; flow_run_id: string; node_run_id?: string | null; attempt_id?: string | null;
  event_type: string; payload: Record<string, unknown>; occurred_at: string;
}
export interface ArtifactInput {
  field_key: string; artifact_type: 'URL'; uri: string;
  mime_type?: string; metadata?: Record<string, unknown>;
}


export interface MessageAttachmentInput {
  filename: string; mime_type: string; content_base64: string; byte_size: number;
}
export interface FlowRunConversation {
  id: string;
  flow_run_id: string;
  runtime_session_id: string;
  openhands_conversation_id: string;
  display_label?: string | null;
  created_at: string;
  last_connected_at: string;
}
export interface OpenHandsConversationEvent {
  id: string;
  event_type: 'MESSAGE' | 'TOOL_CALL' | 'TOOL_RESULT' | 'THOUGHT' | 'STATE' | 'ERROR' | 'COMPLETED' | 'CONDENSATION_REQUESTED' | 'CONDENSATION_COMPLETED' | 'SECURITY_ANALYSIS';
  payload: {
    source_type?: string;
    source?: string | null;
    parent_id?: string | null;
    action_id?: string;
    tool_call_id?: string;
    /** Formal OpenHands completion identity that produced this action. */
    llm_response_id?: string;
    tool_name?: string;
    security_risk?: string;
    content?: string;
    thought?: string;
    summary?: string;
    timestamp?: string;
    event_name?: string;
    details?: Record<string, unknown>;
    /** Formal OpenHands analyzer verdicts; analyzer-specific details are never projected. */
    security_analysis?: {
      analyzer: string;
      policy: string;
      risks: Array<{
        action_id: string;
        security_risk: 'UNKNOWN' | 'LOW' | 'MEDIUM' | 'HIGH';
      }>;
    };
    /** OpenHands-owned Goal Loop lifecycle state from ConversationStateUpdateEvent(key="goal"). */
    goal_status?: {
      active: boolean;
      status: 'running' | 'complete' | 'capped' | 'interrupted';
      iteration: number;
      max_iterations: number;
      objective: string;
      verdict?: { score: number; complete: boolean; missing: string } | null;
    };
    /**
     * Set on the `source=user` MessageEvent that OpenHands' Goal loop sends after
     * the Judge finds the objective incomplete. It is loop control input, not
     * something the person typed; `missing` is the Judge's structured verdict.
     */
    goal_followup?: { iteration: number; max_iterations?: number; missing: string };
    /** Server-confirmed terminal delivery for this assistant MessageEvent. */
    final_reply?: boolean;
    /** Safe projection of the formal OpenHands TaskAction/TaskObservation lifecycle. */
    runtime_task?: {
      phase: 'REQUESTED' | 'COMPLETED' | 'ERROR';
      action_event_id: string;
      observation_event_id?: string;
      tool_call_id?: string;
      llm_response_id?: string;
      task_id?: string;
      subagent_type: string;
      description?: string | null;
      resume_task_id?: string | null;
      status?: string;
      outcome?: { is_error?: boolean; content?: unknown };
    };
    /** Safe projection of the formal OpenHands InvokeSkill lifecycle. */
    runtime_skill?: {
      phase: 'INVOKED' | 'LOADED' | 'ERROR';
      skill_name: string;
      action_event_id: string;
      observation_event_id?: string;
      tool_call_id?: string;
      llm_response_id?: string;
    };
    display_content?: string;
    /** The ask_user question this user reply answers (server-projected from the message envelope). */
    answered_question?: string;
    /** Server-projected: this user message was the first sent after the model changed. */
    model_change?: { from: string; to: string };
    attachments?: AgentAttachment[];
    conversation_references?: AgentConversationReference[];
    workspace_references?: AgentWorkspaceReference[];
    collaboration_annotations?: AgentConversationAnnotation[];
    /** Native FinishTool structured output, validated against the originating user message. */
    collaboration_annotation_ids?: string[];
    [key: string]: unknown;
  };
}
export interface OpenHandsConversationEventBatch {
  condensation_task?: { task_id: string; state: string; failure_reason?: string | null } | null;
  events: OpenHandsConversationEvent[];
  next_cursor?: string | null;
  history_cursor?: string | null;
  result?: { status?: string; final_message?: string | null; error?: string | null } | null;
  task_usage?: RuntimeTaskUsageSnapshot[];
  task_control?: RuntimeTaskControlSnapshot[];
  monitoring?: AgentActivitySummary;
}
export interface AgentConversationMessageIndex {
  history_cursor: string;
  messages: Array<{ id: string; content: string }>;
}

export interface AgentConversationHydration {
  /** Native ancestry-validated continuation; omitted on a full recovery. */
  incremental_from?: string;
  events: OpenHandsConversationEventBatch;
  context: AgentConversationContext;
  readiness: AgentConversationInputReadiness;
}
/** Formal OpenHands active-branch leaf identity used only to validate a browser cache. */
export interface AgentConversationHead {
  cursor?: string | null;
}
export interface AgentActivitySummary {
  last_event_id?: string | null;
  last_event_type?: string | null;
  last_event_at?: string | null;
  seconds_since_event?: number | null;
  stale_after_seconds: number;
  possibly_stuck: boolean;
  /** Native execution ended without a formal completion or failure event. */
  terminal_event_missing?: boolean;
  subagent_count: number;
  /** Read-only native-event coverage; tool summaries are deliberately excluded. */
  native_progress_tool_batches?: number;
  native_progress_covered_tool_batches?: number;
  native_progress_uncovered_tool_batches?: number;
  active_subagents: Array<{
    action_event_id: string;
    tool_call_id?: string | null;
    task_id?: string | null;
    subagent_type: string;
    status: 'RUNNING' | 'COMPLETED' | 'ERROR';
    last_event_id?: string | null;
    last_event_type?: string | null;
    last_event_at?: string | null;
    seconds_since_event?: number | null;
    possibly_stuck?: boolean;
  }>;
}
export interface RuntimeTaskControlSnapshot {
  action_event_id: string;
  tool_call_id: string;
  identity_digest: string;
  task_type: string;
  state: string;
  control_state: string;
  requested_at?: string | null;
  deadline_at?: string | null;
  updated_at?: string | null;
  attempts: number;
  last_error?: string | null;
}
export interface RuntimeTaskUsageSnapshot {
  task_id: string;
  source_cursor?: string | null;
  digest: string;
  model_name: string;
  accumulated_cost: number;
  prompt_tokens: number;
  completion_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  reasoning_tokens: number;
  context_window: number;
  per_turn_tokens: number;
}
export interface TokenUsageSummary {
  prompt_tokens: number;
  completion_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
  accumulated_cost: number;
  session_count: number;
  bucket_count: number;
  observed_at?: string | null;
}
/**
 * Host-neutral data consumed by the shared Agent session workbench. A host
 * adapter may expose the current Agent Workspace, a future node scope, or
 * another authorized session scope without changing the workbench contract.
 */
export interface AgentSessionHostDetails {
  id: string;
  display_name: string;
  desired_state: 'RUNNING' | 'MAINTENANCE';
  updated_at: string;
}
export type AgentWorkspace = AgentSessionHostDetails;

export interface AgentSessionRuntime {
  state: 'ACTIVE' | 'RECOVERING';
  write_available: boolean;
  /** Completed node Attempts may create or fork detached conversations without reopening execution. */
  fork_available?: boolean;
  /** Workspace terminal availability is independent from conversation writes. */
  terminal_available?: boolean;
  message?: string | null;
  updated_at: string;
}
export type AgentWorkspaceRuntime = AgentSessionRuntime;

export interface AgentSessionCapability {
  id: string;
  capability_type: 'SKILL' | 'MCP' | 'PLUGIN' | 'CONTEXT' | 'AGENT_DEFINITION' | 'HOOK';
  capability_key: string;
  revision_number?: number;
  digest: string;
}
export type AgentWorkspaceCapability = AgentSessionCapability;

export interface AgentWorkspaceSessionConfiguration {
  capability_version_ids: string[];
  credential_ids: string[];
}

export interface AgentConversationCapabilityRegistration {
  conversation: AgentConversation;
  completed: boolean;
  loaded_capability_version_ids: string[];
  already_loaded_capability_version_ids: string[];
  failure?: {
    capability_version_id: string;
    code: string;
    message: string;
  } | null;
}

export interface AgentSessionMcpReadiness {
  read_only_tool_call?: { name: string; is_error: boolean | null; business_code: number | null };
  invalid_tools?: Array<{ index: number; name: string }>;
  state: 'READY' | 'UNAVAILABLE';
  error_kind: 'timeout' | 'connection' | 'unknown' | null;
  checked_at: string;
  tools?: string[];
  reason?: string | null;
}
export type AgentWorkspaceMcpReadiness = AgentSessionMcpReadiness;

export interface AgentConversationInputReadiness {
  ready: boolean;
  execution_status?: string | null;
}
export interface AgentPendingConfirmationAction {
  action_id: string; tool_call_id: string; tool_name: string; arguments: Record<string, unknown>;
  security_risk: string; summary: string; digest: string;
}
export interface AgentPendingConfirmation {
  pending: boolean; pending_actions_digest?: string; cursor?: string | null;
  actions?: AgentPendingConfirmationAction[];
}
/** The formal ask_user ActionEvent a conversation is waiting on. */
export interface AgentPendingQuestion {
  pending: boolean; action_id?: string; tool_call_id?: string; question?: string;
  options?: string[]; recommendation?: string | null; cursor?: string | null;
  /** Extra questions of the same ask_user call, answered as later steps. */
  questions?: { question: string; options?: string[]; recommendation?: string | null }[];
}
export interface AgentAttachment {
  url?: string;
  filename: string; mime_type: string; byte_size: number; path: string; image_data_url?: string | null;
}
/** A server-authorized local workspace entry, distinct from an uploaded attachment. */
export interface AgentWorkspaceReference {
  path: string;
  kind: 'file' | 'directory';
  display_name: string;
  /** A 1-based, end-exclusive range in a text file. */
  selection?: { start_line: number; start_column: number; end_line: number; end_column: number };
  /** Server-derived path relative to the current workspace root. */
  relative_path?: string;
}
export interface AgentConversationReference {
  kind?: 'conversation';
  title?: string;
  source_conversation_id?: string;
  history_tool?: string;
  event_id: string;
  content: string;
  /** Server-authorized Talos binding; required for new requests, absent only in legacy history. */
  source_binding_id?: string;
  /** Whitespace-normalized offsets within the referenced formal event. */
  selection?: { compact_start: number; compact_end: number };
}
export interface AgentConversationAnnotation {
  id: string;
  anchor_kind: 'CONVERSATION_TEXT' | 'WORKSPACE_FILE_RANGE';
  anchor: Record<string, unknown>;
  comment: string;
}
export interface AgentConversationContext {
  used_tokens?: number | null; window_tokens?: number | null; cumulative_tokens?: number | null;
  view_event_count?: number | null;
  provider_id?: string | null;
  model_name?: string | null; reasoning_effort?: string | null;
  condenser_max_size?: number | null; condenser_max_tokens?: number | null;
  usage_current?: boolean;
}
export interface AgentConversationDeletion {
  task_id: string;
  state: 'PENDING' | 'RUNNING' | 'RETRY' | 'SUCCEEDED' | 'DEAD';
  phase: 'CHILDREN' | 'PARENT' | 'FINAL' | 'RECORD' | 'COMPLETE';
  child_binding_ids: string[];
  completed_children: number;
  failure_code?: string | null;
}
export type AgentConversationDeleteResult = (AgentConversationDeletion & { parent_binding_id: string }) | void;

export interface AgentConversation {
  id: string;
  display_title?: string | null;
  title_state?: 'PENDING' | 'GENERATED' | 'MANUAL' | 'FALLBACK';
  model_provider_id?: string | null;
  model_name?: string | null;
  reasoning_effort?: string | null;
  work_directory_id?: string | null;
  work_directory_version_id?: string | null;
  working_directory?: string | null;
  capabilities?: AgentSessionCapability[];
  streaming_callback_ready: boolean;
  /** A detached native Fork is independently writable even when its source node has completed. */
  write_available?: boolean;
  execution_status?: string | null;
  pinned?: boolean;
  unread?: boolean;
  archived_at?: string | null;
  unread_origin?: 'MANUAL' | 'SYSTEM' | null;
  /** Server-confirmed terminal assistant MESSAGE for a newly unread conversation. */
  final_reply_preview?: { event_id: string; content: string } | null;
  lifecycle: 'PROVISIONING' | 'ACTIVE' | 'DELETE_PENDING' | 'FAILED';
  created_at: string;
  updated_at: string;
  last_connected_at?: string | null;
  /** Server-owned effective ordering key. Untouched conversations use creation time. */
  sort_key?: string;
  usage?: TokenUsageSummary;
  deletion?: AgentConversationDeletion | null;
  child_summary?: AgentChildSummary;
}

export interface AgentConversationSchedule {
  id: string;
  workspace_id: string;
  binding_id?: string | null;
  conversation_title?: string | null;
  work_directory_id?: string | null;
  work_directory_name?: string | null;
  workspace_mode: 'AUTOMATION' | 'EXISTING';
  conversation_mode: 'NEW' | 'CONTINUE';
  model_provider_id?: string | null;
  model_name?: string | null;
  reasoning_effort?: string | null;
  capability_version_ids: string[];
  credential_ids: string[];
  name: string;
  prompt: string;
  cron_expression: string;
  status: 'ACTIVE' | 'PAUSED';
  next_run_at?: string | null;
  last_run_at?: string | null;
  execution_blocker?: string | null;
  row_version: number;
  created_at: string;
  updated_at: string;
}
export interface AgentConversationScheduleOccurrence {
  latest_run_at?: string;
  latest_trigger_kind?: 'SCHEDULED' | 'MANUAL';
  id: string;
  scheduled_for?: string | null;
  trigger_kind: 'SCHEDULED' | 'MANUAL';
  state: 'PENDING' | 'STARTED' | 'FAILED';
  binding_id: string;
  conversation_title?: string | null;
  conversation?: AgentConversation | null;
  message_cursor?: string | null;
  error_detail?: string | null;
  can_delete?: boolean;
  created_at: string;
}

export interface AgentConversationPage {
  items: AgentConversation[];
  next_cursor?: string | null;
}
export interface AgentScheduleRunConversationPage {
  items: AgentConversationScheduleOccurrence[];
  next_cursor: string | null;
  total: number;
}
export interface ManagedAgentConversation {
  id: string;
  display_title?: string | null;
  stored_event_count?: number | null;
  total_tokens?: number | null;
  pinned: boolean;
  unread: boolean;
  archived_at?: string | null;
  created_at: string;
  updated_at: string;
  last_message_at?: string | null;
}
export interface AgentConversationManagementPage {
  items: ManagedAgentConversation[];
  truncated: boolean;
}
export interface AgentConversationManagementArchiveResult {
  archived: Array<{ id: string; archived_at: string }>;
  skipped: Array<{ id: string; code: string }>;
}
export interface AgentConversationManagementDeleteResult {
  pending_ids?: string[];
  deleted_ids: string[];
  skipped: Array<{ id: string; code: string }>;
}
export interface AgentChildSummary {
  total: number;
  unread: number;
  running: number | null;
  attention: number | null;
  condensing: number | null;
  unknown: number | null;
  pending: number | null;
}
export interface AgentChildConversation {
  id: string;
  parent_binding_id: string;
  display_title?: string | null;
  lifecycle: AgentConversation['lifecycle'];
  unread: boolean;
  unread_origin?: 'MANUAL' | 'SYSTEM' | null;
  final_reply_preview?: { event_id: string; content: string } | null;
  created_at: string;
}
export interface AgentChildActivity {
  id: string;
  parent_binding_id: string;
  execution_status: string;
  possibly_stuck: boolean;
  failed: boolean;
  condensing: boolean;
  sync_pending: boolean;
  unread: boolean;
  unread_origin?: 'MANUAL' | 'SYSTEM' | null;
}

export interface AgentConversationDeletionJob extends AgentConversationManagementDeleteResult {
  id: string;
  workspace_id: string;
  work_directory_id: string | null;
  workspace_label: string;
  state: 'PENDING' | 'RUNNING' | 'RETRY' | 'SUCCEEDED' | 'DEAD';
  total: number;
  processed: number;
  binding_ids: string[];
  remaining_ids: string[];
  created_at: string;
  updated_at: string;
}
export interface AgentConversationActivity {
  deleting_binding_ids?: string[];
  child_activity?: AgentChildActivity[];
  child_activity_parent_binding_ids?: string[];
  /** Complete summaries for every binding that belongs in the activity panel. */
  conversations?: AgentConversation[];
  running_binding_ids: string[];
  condensing_binding_ids?: string[];
  condensation_failed_binding_ids?: string[];
  condensation_tasks?: Array<{
    binding_id: string;
    task_id: string;
    state: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'RETRY' | 'DEAD';
    /** Safe server-side category; raw Runtime errors are never exposed. */
    failure_reason?: 'runtime_rate_limited' | 'runtime_service_unavailable' | 'runtime_auth_failed' | 'runtime_request_rejected' | 'runtime_response_invalid' | 'runtime_timeout_unknown' | 'runtime_connection_unknown' | 'runtime_unavailable_unknown' | 'runtime_unknown' | null;
  }>;
  /** Read-only formal-event projection; no conversation state is changed. */
  possibly_stuck_binding_ids?: string[];
  /** Native OpenHands execution status is `error` or `stuck`. */
  failed_binding_ids?: string[];
  /** Native status is `waiting_for_user_input` (the agent asked via ask_user). */
  waiting_user_input_binding_ids?: string[];
  /** Binding id -> action id of its open ask_user question. */
  waiting_user_input_actions?: Record<string, string>;
}
export interface AgentConversationSearchHit {
  archived_at?: string | null;
  binding_id: string;
  event_id: string;
  title: string;
  content: string;
  timestamp?: string | null;
  source?: string | null;
}
export interface AgentConversationSearch {
  id: string;
  query: string;
  /** `null` means every workspace; otherwise only these work-directory groups. */
  work_directory_ids?: string[] | null;
  include_root?: boolean;
  state: 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'FAILED';
  /** Newest results are available, but the low-priority scan stopped at its safety budget. */
  is_partial?: boolean;
  partial_summary?: string | null;
  failure_summary?: string | null;
  created_at: string;
  completed_at?: string | null;
  hits?: AgentConversationSearchHit[];
  next_cursor?: string | null;
}
export interface AgentSessionWorkDirectory {
  id: string;
  display_name: string;
  state: 'ACTIVE' | 'ARCHIVED';
  archived_at?: string | null;
  current_version: {
    id: string;
    version: number;
    selected_paths: string[];
    working_directory: string;
  };
}
export type AgentWorkDirectory = AgentSessionWorkDirectory;

export interface AgentSessionWorkDirectoryList {
  root: { kind: 'ROOT'; display_name: string; working_directory: string };
  items: AgentSessionWorkDirectory[];
}
export type AgentWorkDirectoryList = AgentSessionWorkDirectoryList;

export type AgentConversationManagementWorkspaceKind = 'AGENT' | 'AGENT_SCHEDULE' | 'CASE';
export interface AgentConversationManagementWorkspace extends AgentSessionWorkDirectory {
  workspace_kind: AgentConversationManagementWorkspaceKind;
  source_id?: string | null;
}
export interface AgentConversationManagementWorkspaceList {
  root: AgentSessionWorkDirectoryList['root'] & { workspace_kind: 'AGENT' };
  items: AgentConversationManagementWorkspace[];
}

export interface AgentSessionWorkspaceDetails {
  root: string;
  scope: { kind: 'ROOT' | 'WORK_DIRECTORY'; id?: string; display_name: string };
  working_directory: string;
  work_directory?: AgentSessionWorkDirectory | null;
  files: Array<{ path: string; kind: 'file' | 'directory'; size: number }>;
  repositories: WorkspaceGitRepository[];
  runtime: { container_id?: string | null; state?: string; write_available?: boolean };
  ide: {
    workspace_path: string;
    gateway: {
      supported: boolean;
      status: string;
      note: string;
      transport?: 'SSH_REMOTE';
      host?: string;
      port?: number;
      user?: string;
      path?: string;
      ssh_command?: string;
    };
  };
}
export interface AgentSessionWorkspaceDirectory {
  parent_path: string;
  entries: Array<{ path: string; kind: 'file' | 'directory'; size: number }>;
  next_cursor?: string | null;
}
export interface WorkspaceGitRepository {
  path: string;
  remote?: string;
  branch?: string;
  head?: string;
  upstream?: string;
  remote_status?: 'verified' | 'unverified';
  ahead?: number;
  behind?: number;
  dirty?: boolean;
}
export interface AgentSessionWorkspaceGitRepositories { repositories: WorkspaceGitRepository[] }
export interface WorkspaceGitCommit {
  id: string;
  short_id: string;
  author: string;
  date: string;
  subject: string;
  local_only?: boolean;
  author_email?: string;
  authored_at?: string;
  committer?: string;
  committer_email?: string;
  committed_at?: string;
  message?: string;
}
export interface WorkspaceGitBranches { repository: WorkspaceGitRepository; branches: Array<{ ref: string; name: string; remote: boolean }> }
export interface WorkspaceGitSwitchWrite { ref: string; expected_head: string; expected_ref: string }
export interface WorkspaceGitLog { repository: WorkspaceGitRepository; commits: WorkspaceGitCommit[] }
export interface WorkspaceGitCommitDetails { repository: WorkspaceGitRepository; commit: WorkspaceGitCommit; files: Array<{ path: string; status: string }> }
export type WorkspaceGitChangeKind = 'STAGED' | 'UNSTAGED';
export interface WorkspaceGitChangedFile { path: string; status: string }
export interface WorkspaceGitChanges { repository: WorkspaceGitRepository; staged: WorkspaceGitChangedFile[]; unstaged: WorkspaceGitChangedFile[] }
export interface WorkspaceGitFileDiff { path: string; diff: string; truncated: boolean; next_cursor?: string | null; continued_hunk?: boolean; hunk_too_large?: boolean; conflicted?: boolean }
export type AgentWorkspaceDetails = AgentSessionWorkspaceDetails;
export interface FlowRunRuntimeGeneration {
  generation: number;
  state: 'PROVISIONING' | 'READY' | 'DRAINING' | 'STOPPED' | 'DELETED' | 'FAILED';
  row_version: number;
  failure_code?: string | null;
  failure_summary?: string | null;
  started_at?: string | null;
  ready_at?: string | null;
  draining_at?: string | null;
  stopped_at?: string | null;
  deleted_at?: string | null;
}
export interface FlowRunRuntimeOverview {
  flow_run_id: string;
  runtime_session_id?: string | null;
  status: 'NOT_STARTED' | 'ARCHIVED' | 'STARTING' | 'ACTIVE' | 'REPLACING' | 'RECONNECTING' | 'DEGRADED' | 'STOPPED' | 'DELETING';
  connection_state: 'NOT_STARTED' | 'READY' | 'ARCHIVED' | 'STARTING' | 'REPLACING' | 'RECONNECTING' | 'DEGRADED' | 'STOPPED' | 'DELETING';
  active_generation?: number | null;
  replacement_generation?: number | null;
  session_row_version?: number | null;
  write_available: boolean;
  read_only: boolean;
  rerun_required: boolean;
  diagnostic_code?: string | null;
  diagnostic_summary?: string | null;
  generations: FlowRunRuntimeGeneration[];
  retention: {
    mode: 'FLOW_RUN_LIFETIME';
    workspace_preserved_during_replacement: boolean;
    physical_delete_operation: 'DELETE_FLOW_RUN';
  };
}
export interface FlowRunRuntimeResource {
  flow_run_id: string;
  resource: {
    generation: number;
    container_id: string;
    cpu_limit: string;
    memory_limit: string;
    cpu_usage_percent: number;
    memory_usage_bytes: number;
    host_project_mount_path: string | null;
  } | null;
}
export interface AuthUser {
  id: string;
  username: string;
  role: 'SUPER_ADMIN' | 'USER';
  is_super_admin: boolean;
  can_use_agent_sessions?: boolean;
}

export interface LdapUser {
  external_subject: string;
  username: string;
  display_name: string;
  email?: string | null;
  organization_id?: string | null;
  enabled: boolean;
  agent_session_access: boolean;
  agent_session_direct_access: boolean;
  agent_session_inherited_access: boolean;
}

export interface LdapOrganization {
  id: string;
  parent_id?: string | null;
  name: string;
  agent_session_access: boolean;
  agent_session_direct_access: boolean;
}

export interface LdapDirectory {
  organizations: LdapOrganization[];
  users: LdapUser[];
  platform_users?: PlatformUser[];
  ldap_warning?: string;
}

export interface PlatformUser {
  id: string;
  username: string;
  display_name: string | null;
  email: string | null;
  role: 'SUPER_ADMIN' | 'USER';
  enabled: boolean;
  agent_session_access: boolean;
}

export interface FlowRunDirectoryRecord {
  id: string; name: string; kind: 'MANUAL' | 'AUTOMATIC'; state: FlowRun['state'];
  started_at: string; detail: string; schedule_id?: string | null; schedule_name?: string | null;
}
export interface FlowRunDirectoryPage { items: FlowRunDirectoryRecord[]; next_cursor: string | null }

export interface MarketSource {
  id: string; name: string; kind: 'PLUGIN_GIT' | 'SKILL_GIT' | 'SKILLS_SH'; url: string;
  ref: string; repo_path: string; enabled: boolean; builtin: boolean;
}
export interface MarketSources { revision: string; sources: MarketSource[] }
export interface MarketSkill {
  id: string; repository: string; skill_id: string; name: string; description: string;
  installs?: number | null; commit?: string | null; path?: string | null;
}
export interface MarketSkillSearch { mode?: 'popular'; skills: MarketSkill[]; query: string; search_required: boolean; commit?: string }
