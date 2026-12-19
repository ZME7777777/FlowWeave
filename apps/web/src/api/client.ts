import { writableAgentPreset, writableGates } from '../utils/agentPresetWrite';
import type { MarketSources, MarketSkillSearch, MarketSkill, CapabilityPackageFiles, CapabilityPackageFile, CapabilityPackageComparison, CapabilityPackageFileDiff, CapabilityAssetType, CapabilityDirectoryPage, CapabilityCollectionSort, CapabilitySort, RepositoryPage } from '../types';
import type {
  AuthUser, LdapDirectory, LdapUser, ModelCapability, PlatformUser,
  AgentProfileVersion, ArtifactInput, ArtifactVersion, ArtifactVersionPage, RuntimeArtifactAuditPage, CapabilityAsset, CapabilityImportResult, FlowDefinition, FlowRun, FlowRunAutomaticRecord, FlowRunAutomaticRecordUpdate, FlowRunAutomaticRecordWrite, FlowRunConversation, FlowRunRuntimeOverview, FlowRunRuntimeResource, FlowRunSummary, FlowWrite, MessageAttachmentInput, OpenHandsConversationEventBatch, McpSource, SkillSource, SkillVersionComparison,
  BlockedNodeDelete, BulkDeleteResult, CapabilityBulkDeleteResult, CodexDeviceAuthorization, CodexOAuthStatus, GateRemediationResult, ModelProtocol, ModelProvider, ModelProviderDiscoveryWrite, ModelProviderUsage, ModelProviderWrite, NodeAsset, NodeAssetWrite, NodeAttempt, FlowRunAutomaticRecordSummary, ProviderBulkDeleteResult,
  AgentAttachment, AgentConversation, AgentConversationAnnotation, AgentConversationContext, AgentConversationHead, AgentConversationInputReadiness, AgentConversationReference, AgentConversationSchedule, AgentConversationScheduleOccurrence, AgentPendingConfirmation, AgentWorkDirectory, AgentWorkDirectoryList, AgentWorkspace, AgentWorkspaceCapability, AgentWorkspaceDetails, AgentWorkspaceMcpReadiness, AgentWorkspaceReference, AgentWorkspaceRuntime, AutomaticRecordConfigDocument, CapabilityCollection, CapabilityCollectionWrite, Case, ContextBundleManifest, MarketplaceCatalog, NodeDirectory, NodeRun, OpenHandsConversationEvent, PluginSourceResolution, RunEvent, RuntimeConfirmationBatch, TerminalEnvironment, TerminalEnvironmentWrite, EnvironmentSetupSession, GatePolicy, WebsiteCredential, WebsiteCredentialWrite, FlowRunSchedule, FlowRunScheduleOccurrencePage, FlowRunScheduleWrite, FlowRunScheduleTemplate, FlowRunStepwiseRecord, FlowRunStepwiseRecordWrite, StepwiseNodeDraft, StepwiseRecordConfigDocument, StepwiseRuntimePortsWrite,
} from '../types';
import { deploymentBasePath } from '../deploymentPath';

// Docker declares VITE_API_BASE_URL even when no explicit override is given.
// Treat that empty value as absent so prefix deployments keep requests under
// /flowweave instead of accidentally sending them to the host application's
// root-level /api route.
const API_BASE = import.meta.env.VITE_API_BASE_URL || deploymentBasePath;
const ROOT = '/api/v1';
const INTERACTIVE_REQUEST_TIMEOUT_MS = 15_000;
export type AgentGitIdentity = { author: string; email: string; configured: boolean };
const absoluteApiUrl = (path: string) => new URL(`${API_BASE}${ROOT}${path}`, window.location.origin);
const notifyAuthenticationRequired = () => window.dispatchEvent(new Event('talos:auth-required'));
export const randomId = () => {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const value = Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
  return `${value.slice(0, 8)}-${value.slice(8, 12)}-${value.slice(12, 16)}-${value.slice(16, 20)}-${value.slice(20)}`;
};

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly code: string,
    public readonly details: Record<string, unknown>,
    public readonly status: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

async function responseError(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => ({}));
  const code = body?.error?.code ?? 'REQUEST_FAILED';
  const backendMessage = typeof body?.error?.message === 'string' ? body.error.message : '';
  const chineseMessages: Record<string, string> = {
    FLOW_NAME_CONFLICT: '流程名称已存在，请使用其他名称。',
    NODE_ASSET_NAME_CONFLICT: '当前目录已存在同名节点中心，请使用其他名称。',
    FLOW_IN_USE: '该流程仍有关联运行，请先删除关联运行后再永久删除流程。',
    NODE_ASSET_IN_USE: '该节点仍被流程引用，请先从相关流程中移除节点。',
    CAPABILITY_IN_USE: '该能力仍被节点引用，请先解除引用后再删除。',
    ENVIRONMENT_VERSION_IN_USE: '该环境版本仍被运行引用，暂时不能删除。',
    ENVIRONMENT_RUNTIME_INCOMPATIBLE: '该终端镜像缺少完整的冻结构建证据，无法安全启动运行。',
    RESOURCE_NOT_FOUND: '请求的资源不存在或已被删除，请刷新页面后重试。',
    VERSION_CONFLICT: '该供应商版本已更新。请保留当前编辑内容并重试保存；若仍失败，请重新打开编辑窗口。',
    DATA_CONFLICT: '提交的数据与现有记录冲突，请检查是否存在重名或重复关联。',
    INVALID_COMMAND: '提交的数据不符合要求，请检查必填项和输入格式。',
    FLOW_GRAPH_INVALID: '流程配置无效，请检查节点、连线、端口映射和门禁设置。',
    FLOW_START_NODE_MISSING: '未找到一个启动节点。请为流程添加节点，并保留一个没有上游连线的起始节点。',
    RUN_STATE_INVALID: '该逐步运行记录还没有可复制或导出的起始节点配置。请先选中起始节点并保存配置。',
    RUN_ENVIRONMENT_REQUIRED: '当前运行还没有绑定运行环境，暂时不能执行此操作。',
    RUN_ENVIRONMENT_VERSION_INVALID: '当前运行绑定的环境版本不可用，请刷新后重试。',
    INPUT_BINDING_INVALID: '导入配置中的节点输入与当前流程不匹配，请检查起始节点和输入字段。',
    ILLEGAL_STATE_TRANSITION: '当前状态不允许执行此操作，请刷新页面确认最新状态。',
    MODEL_PROVIDER_ENTITLEMENT_UNAVAILABLE: '模型服务的订阅、余额或可用额度已到期或耗尽。请在上游续费，或更换仍有可用额度的 API Key 后再测试连接。',
    MODEL_PROVIDER_RATE_LIMITED: '模型服务当前触发了请求或使用限额。请稍后再试，或在上游调整限额后重试。',
    MODEL_PROVIDER_CREDENTIAL_REJECTED: '模型服务拒绝了当前 API Key。请检查密钥是否有效、已启用且具备模型列表访问权限。',
    MODEL_PROVIDER_ENDPOINT_NOT_FOUND: '未找到模型服务的模型列表接口。请检查服务地址和 API 路径是否正确。',
    MODEL_PROVIDER_CONNECTION_TIMEOUT: '连接模型服务超时。请检查服务地址和网络连通性后重试。',
    MODEL_PROVIDER_CONNECTION_FAILED: '无法连接模型服务。请检查服务地址、网络和网关状态后重试。',
    MODEL_PROVIDER_UPSTREAM_UNAVAILABLE: '模型服务或其上游网关暂时不可用，请稍后重试。',
    MODEL_PROVIDER_RESPONSE_INVALID: '模型服务返回的模型列表无法识别。请检查该服务是否兼容 OpenAI 模型列表接口。',
    MODEL_PROVIDER_MODEL_IN_USE: '该模型仍被 FlowRun 节点会话或自动运行引用。请先在对应运行记录中调整模型配置，再停用或移除。',
    EXECUTOR_UNAVAILABLE: '执行服务暂时不可用，请稍后重试。',
    AGENT_RUN_CAPACITY_EXCEEDED: '消息已保存，但 Agent 暂无可用运行容量。请点击继续，仅重试启动运行。',
    REQUEST_FAILED: '请求处理失败，请稍后重试。',
  };
  const message = /[\u3400-\u9fff]/u.test(backendMessage)
    ? backendMessage
    : chineseMessages[code]
      ?? (response.status >= 500
        ? '服务器处理请求时发生错误，请稍后重试。'
        : response.status === 403
          ? '当前账号没有执行此操作的权限。'
          : response.status === 401
            ? '登录状态已失效，请重新登录。'
            : response.status === 404
              ? '请求的资源不存在或已被删除。'
              : '请求处理失败，请检查输入后重试。');
  return new ApiError(
    message,
    code,
    body?.error?.details ?? {},
    response.status,
  );
}

export type UploadProgressHandler = (progress: number) => void;

const ATTACHMENT_CHUNK_SIZE = 256 * 1024;

type ResumableUpload = { upload_id: string; chunk_size: number; uploaded_parts: number[] };

const resumableUploadSessions = new Map<string, ResumableUpload>();
const resumableUploadStorageKey = (key: string) => `talos:attachment-upload:${key}`;

function savedResumableUpload(key: string): ResumableUpload | undefined {
  try {
    const value = localStorage.getItem(resumableUploadStorageKey(key));
    if (!value) return undefined;
    const parsed = JSON.parse(value) as Partial<ResumableUpload>;
    return typeof parsed.upload_id === 'string' && typeof parsed.chunk_size === 'number' && Array.isArray(parsed.uploaded_parts)
      ? parsed as ResumableUpload
      : undefined;
  } catch {
    return undefined;
  }
}

function saveResumableUpload(key: string, upload: ResumableUpload | undefined): void {
  try {
    if (upload) localStorage.setItem(resumableUploadStorageKey(key), JSON.stringify(upload));
    else localStorage.removeItem(resumableUploadStorageKey(key));
  } catch {
    // Upload continuation remains available for this page through the in-memory map.
  }
}

async function uploadAttachmentPart(url: string, file: Blob, filename: string, uploadedBytes: number, totalBytes: number, onProgress?: UploadProgressHandler): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open('PUT', url);
    request.withCredentials = true;
    request.upload.onprogress = event => {
      if (event.lengthComputable) onProgress?.(Math.round((uploadedBytes + event.loaded) / totalBytes * 100));
    };
    request.onerror = () => reject(new ApiError('无法上传附件，请检查网络后重试。', 'NETWORK_ERROR', {}, 0));
    request.onload = () => {
      const response = new Response(request.responseText, { status: request.status, statusText: request.statusText, headers: { 'content-type': request.getResponseHeader('content-type') ?? 'application/json' } });
      if (!response.ok) { void responseError(response).then(reject); return; }
      resolve();
    };
    const body = new FormData();
    body.append('file', file, filename);
    request.send(body);
  });
}

async function uploadAttachmentPartWithRetry(url: string, file: Blob, filename: string, uploadedBytes: number, totalBytes: number, onProgress?: UploadProgressHandler): Promise<void> {
  for (let attempt = 0; ; attempt += 1) {
    try {
      await uploadAttachmentPart(url, file, filename, uploadedBytes, totalBytes, onProgress);
      return;
    } catch (error) {
      if (attempt >= 2 || error instanceof ApiError && error.status >= 400 && error.status < 500) throw error;
      await new Promise(resolve => window.setTimeout(resolve, 400 * 2 ** attempt));
    }
  }
}

async function uploadFormData<T = AgentAttachment>(createPath: string, operationPath: string, file: File, payload: Record<string, unknown>, onProgress?: UploadProgressHandler, bindingId?: string): Promise<T> {
  const sessionKey = `${operationPath}:${file.name}:${file.size}:${file.lastModified}:${String(payload.conversation_id ?? '')}:${String(payload.parent_path ?? '')}`;
  const bindingQuery = bindingId ? `?binding_id=${encodeURIComponent(bindingId)}` : '';
  let upload = resumableUploadSessions.get(sessionKey) ?? savedResumableUpload(sessionKey);
  if (upload) {
    const status = await fetch(`${API_BASE}${ROOT}${operationPath}/${encodeURIComponent(upload.upload_id)}${bindingQuery}`, { credentials: 'include' });
    if (status.ok) {
      upload = await status.json() as ResumableUpload;
      resumableUploadSessions.set(sessionKey, upload);
      saveResumableUpload(sessionKey, upload);
    } else {
      resumableUploadSessions.delete(sessionKey);
      saveResumableUpload(sessionKey, undefined);
      upload = undefined;
    }
  }
  if (!upload) {
    const create = await fetch(`${API_BASE}${ROOT}${createPath}`, { method: 'POST', credentials: 'include', headers: { 'content-type': 'application/json' }, body: JSON.stringify(payload) }).catch(() => { throw new ApiError('无法上传附件，请检查网络后重试。', 'NETWORK_ERROR', {}, 0); });
    if (!create.ok) throw await responseError(create);
    upload = await create.json() as ResumableUpload;
    resumableUploadSessions.set(sessionKey, upload);
    saveResumableUpload(sessionKey, upload);
  }
  const chunkSize = upload.chunk_size || ATTACHMENT_CHUNK_SIZE;
  const completed = new Set(upload.uploaded_parts);
  for (let partNumber = 0, offset = 0; offset < file.size; partNumber += 1, offset += chunkSize) {
    if (completed.has(partNumber)) continue;
    const chunk = file.slice(offset, Math.min(offset + chunkSize, file.size));
    await uploadAttachmentPartWithRetry(`${API_BASE}${ROOT}${operationPath}/${encodeURIComponent(upload.upload_id)}/parts/${partNumber}${bindingQuery}`, chunk, file.name, offset, file.size, onProgress);
  }
  const complete = await fetch(`${API_BASE}${ROOT}${operationPath}/${encodeURIComponent(upload.upload_id)}/complete${bindingQuery}`, { method: 'POST', credentials: 'include' }).catch(() => { throw new ApiError('无法上传附件，请检查网络后重试。', 'NETWORK_ERROR', {}, 0); });
  if (!complete.ok) throw await responseError(complete);
  resumableUploadSessions.delete(sessionKey);
  saveResumableUpload(sessionKey, undefined);
  onProgress?.(100);
  return complete.json() as Promise<T>;
}

/** Standalone ZIP of one Skill version, for local editing and re-upload. */
export const capabilityPackageUrl = (capabilityId: string) =>
  `${API_BASE}${ROOT}/capabilities/${encodeURIComponent(capabilityId)}/package`;
export const artifactContentUrl = (artifactId: string, download = false) =>
  `${API_BASE}${ROOT}/artifact-versions/${artifactId}/content${download ? '?download=true' : ''}`;

async function requestText(path: string, signal?: AbortSignal): Promise<string> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${ROOT}${path}`, { signal, credentials: 'include' });
  } catch {
    throw new ApiError('无法连接服务器，请检查网络连接后重试。', 'NETWORK_ERROR', {}, 0);
  }
  if (!response.ok) {
    throw await responseError(response);
  }
  return response.text();
}
type RequestOptions = RequestInit & { timeoutMs?: number };

async function request<T>(path: string, init: RequestOptions = {}): Promise<T> {
  const { timeoutMs, signal: callerSignal, ...requestInit } = init;
  const timeoutController = timeoutMs === undefined ? undefined : new AbortController();
  const signal = timeoutController
    ? callerSignal ? AbortSignal.any([callerSignal, timeoutController.signal]) : timeoutController.signal
    : callerSignal;
  let timeout: number | undefined;
  const timedOut = timeoutController
    ? new Promise<never>((_resolve, reject) => {
        timeout = window.setTimeout(() => {
          timeoutController.abort();
          reject(new ApiError('请求超时，请重试。', 'REQUEST_TIMEOUT', {}, 408));
        }, timeoutMs);
      })
    : undefined;
  try {
    // The deadline must cover both headers and body parsing. Some proxies can
    // send headers, then indefinitely stall JSON body delivery; abort alone is
    // not enough because a browser may leave response.text() pending.
    const performRequest = async (): Promise<T> => {
      const response = await fetch(`${API_BASE}${ROOT}${path}`, {
        ...requestInit,
        signal,
        credentials: 'include',
        // Runtime replacement and other control-plane state may recover without
        // changing the route. Never let the browser reuse a stale dynamic GET.
        cache: requestInit.method === undefined || requestInit.method === 'GET' ? 'no-store' : requestInit.cache,
        headers: { ...(requestInit.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }), ...requestInit.headers },
      });
      if (!response.ok) {
        const error = await responseError(response);
        if (response.status === 401 && path !== '/auth/me' && path !== '/auth/login') {
          notifyAuthenticationRequired();
        }
        throw error;
      }
      if (response.status === 204) return undefined as T;
      const responseText = await response.text();
      return responseText ? JSON.parse(responseText) as T : undefined as T;
    };
    return timedOut ? await Promise.race([performRequest(), timedOut]) : await performRequest();
  } catch (error) {
    if (callerSignal?.aborted) throw error;
    if (timeoutController?.signal.aborted) {
      throw new ApiError('请求超时，请重试。', 'REQUEST_TIMEOUT', {}, 408);
    }
    if (error instanceof ApiError) throw error;
    throw new ApiError('无法连接服务器，请检查网络连接后重试。', 'NETWORK_ERROR', {}, 0);
  } finally {
    if (timeout !== undefined) window.clearTimeout(timeout);
  }
}

const json = (method: string, body?: unknown, idempotencyKey?: string | true): RequestInit => ({
  method,
  body: body === undefined ? undefined : JSON.stringify(body),
  headers: idempotencyKey
    ? { 'Idempotency-Key': idempotencyKey === true ? randomId() : idempotencyKey }
    : undefined,
});

type AutomaticRunResponse = FlowRun & {
  parent_flow_run_id?: string | null;
  automation_plan?: {
    start_node_key?: string; reachable_node_keys?: string[];
    node_plans?: Record<string, FlowRunAutomaticRecord['node_plans'][string]>;
    readiness?: FlowRunAutomaticRecord['readiness'];
  } | null;
};

const automaticRecord = (run: AutomaticRunResponse): FlowRunAutomaticRecord => {
  const plan = run.automation_plan ?? {};
  return {
    ...run,
    flow_run_id: run.parent_flow_run_id ?? '',
    start_node_key: plan.start_node_key ?? '',
    reachable_node_keys: plan.reachable_node_keys ?? [],
    node_plans: plan.node_plans ?? {},
    readiness: plan.readiness ?? { ready: false, issues: [] },
  };
};

/** Automatic-run responses contain frozen, read-only audit fields (for
 * example agent_preset.capabilities). The strict write schema deliberately
 * rejects those fields, so project the editable record back to its command
 * shape instead of echoing the response object verbatim. */
const automaticNodePlansWrite = (nodePlans: FlowRunAutomaticRecordUpdate['node_plans']): FlowRunAutomaticRecordUpdate['node_plans'] =>
  Object.fromEntries(Object.entries(nodePlans).map(([nodeKey, plan]) => [nodeKey, {
    startup_prompt: plan.startup_prompt,
    agent_preset: writableAgentPreset(plan.agent_preset),
    gates: writableGates(plan.gates),
    artifact_ids: plan.artifact_ids,
    input_urls: plan.input_urls,
  }]));

/** The upload response includes display metadata which strict write schemas do
 * not accept. Only send the native attachment reference back to the API. */
const attachmentReferences = (attachments: AgentAttachment[]) => attachments.map(({ path, image_data_url, filename, mime_type, byte_size }) =>
  image_data_url ? { path, image_data_url, filename, mime_type, byte_size } : { path, filename, mime_type, byte_size },
);

async function messageAttachmentReferences(attachments: AgentAttachment[], fileUrl: (path: string) => string) {
  return Promise.all(attachmentReferences(attachments).map(async attachment => {
    if (attachment.image_data_url || !attachment.mime_type.startsWith('image/')) return attachment;
    // Draft and queue recovery retain only the authorized upload reference.
    // Recover the image from the same host-scoped file route used for preview.
    try {
      const response = await fetch(fileUrl(attachment.path), { credentials: 'include', cache: 'no-store', signal: AbortSignal.timeout(45_000) });
      if (response.status === 401) notifyAuthenticationRequired();
      if (!response.ok) throw new Error('Attachment unavailable');
      const file = await response.blob();
      if (file.size !== attachment.byte_size || file.size === 0) throw new Error('Attachment size changed');
      const image_data_url = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => typeof reader.result === 'string' ? resolve(reader.result) : reject(new Error('Image unavailable'));
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(new Blob([file], { type: attachment.mime_type }));
      });
      return { ...attachment, image_data_url };
    } catch {
      throw new ApiError(`无法读取图片附件「${attachment.filename}」，请重新上传后发送。`, 'AGENT_ATTACHMENT_INVALID', {}, 422);
    }
  }));
}
const workspaceReferencePayload = (references: AgentWorkspaceReference[]) => references.map(({ path, kind, display_name, selection }) => ({ path, kind, display_name, ...(selection ? { selection } : {}) }));
/** Reference text is display-only state. The API resolves the selected native
 * event again so a browser cannot substitute different material for an ID. */
const conversationReferencePayload = (references: AgentConversationReference[]) => references.map(({ event_id, source_binding_id, selection }) => {
  if (!source_binding_id) throw new Error('会话引用缺少来源会话');
  return {
    source_binding_id,
    ...(event_id ? { source_event_id: event_id } : {}),
    ...(selection ? { selection } : {}),
  };
});
export interface CaseCopyReport { copied: Array<{ item: string; reason: string }>; skipped: Array<{ item: string; reason: string }> }
export interface CaseBundle { format: 'talos.case-bundle' | 'flowweave.case-bundle'; version: 1; exported_at?: string; cases: Array<Record<string, unknown>> }

export const api = {
  responseListPage: (params: { resource: string; space_id?: string; issue_id?: string; query?: string; status?: string; offset?: number; limit?: number }) => request<{ items: Array<Record<string, unknown>>; total: number; next_offset: number | null }>(`/response-spaces/list-page?${new URLSearchParams(Object.entries(params).map(([key, value]) => [key, String(value)]))}`),
  responseListenerBot: () => request<{ configured: boolean; app_id: string; secret_configured: boolean; enabled: boolean; row_version: number; can_manage: boolean }>('/response-spaces/listener-bot'),
  saveResponseListenerBot: (value: { app_id: string; app_secret?: string; enabled: boolean; expected_row_version: number }) => request<{ configured: boolean; app_id: string; secret_configured: boolean; enabled: boolean; row_version: number; can_manage: boolean }>('/response-spaces/listener-bot', { method: 'PUT', body: JSON.stringify(value) }),
  responseSessionLocator: (spaceId: string, bindingId: string) => request<{ space_id: string; binding_id: string; workspace_id: string; work_directory_id: string; role: string }>(`/response-spaces/${encodeURIComponent(spaceId)}/sessions/${encodeURIComponent(bindingId)}`),
  responseAgentWorkspace: (signal?: AbortSignal) => request<AgentWorkspace>('/response-spaces/agent-workspace', { signal }),
  responseSpaces: () => request<Array<{ id: string; name: string; status: 'ACTIVE' | 'PAUSED' | 'ARCHIVED'; row_version: number }>>('/response-spaces'),
  responseSpace: (id: string) => request<{ id: string; name: string; status: 'ACTIVE' | 'PAUSED' | 'ARCHIVED'; row_version: number }>(`/response-spaces/${encodeURIComponent(id)}`),
  createResponseSpace: (name: string) => request<{ id: string; name: string; status: string; row_version: number }>('/response-spaces', json('POST', { name })),
  updateResponseSpace: (id: string, payload: { name: string; expected_row_version: number; status: 'ACTIVE' | 'PAUSED' | 'ARCHIVED' }) => request<{ id: string; name: string; status: 'ACTIVE' | 'PAUSED' | 'ARCHIVED'; row_version: number }>(`/response-spaces/${encodeURIComponent(id)}`, json('PUT', payload)),
  responseTriggers: (spaceId: string) => request<Array<{ id: string; name: string; feishu_chat_id: string; bot_webhook_secret_ref: string | null; message_pattern: string; enabled: boolean; rule_version: number }>>(`/response-spaces/${encodeURIComponent(spaceId)}/triggers`),
  createResponseWebhookSecret: (spaceId: string, value: string) => request<{ id: string; configured: boolean; row_version: number }>(`/response-spaces/${encodeURIComponent(spaceId)}/webhook-secrets`, json('POST', { value })),
  createResponseTrigger: (spaceId: string, payload: { name: string; feishu_chat_id: string; bot_webhook_secret_ref: string | null; message_pattern: string }) => request<Record<string, unknown>>(`/response-spaces/${encodeURIComponent(spaceId)}/triggers`, json('POST', payload)),
  updateResponseTrigger: (spaceId: string, triggerId: string, payload: { name: string; feishu_chat_id: string; bot_webhook_secret_ref: string | null; message_pattern: string }) => request<Record<string, unknown>>(`/response-spaces/${encodeURIComponent(spaceId)}/triggers/${encodeURIComponent(triggerId)}`, json('PUT', payload)),
  setResponseTriggerEnabled: (spaceId: string, triggerId: string, enabled: boolean) => request<Record<string, unknown>>(`/response-spaces/${encodeURIComponent(spaceId)}/triggers/${encodeURIComponent(triggerId)}/enabled`, json('PATCH', { enabled })),
  responseIssues: (spaceId: string, afterNumber = 0) => request<{ items: Array<Record<string, unknown>>; next_after_number: number | null }>(`/response-spaces/${encodeURIComponent(spaceId)}/issues?after_number=${afterNumber}`),
  responseEvents: (spaceId: string, state?: string, cursor?: string) => request<{ items: Array<Record<string, unknown>>; next_cursor: string | null }>(`/response-spaces/${encodeURIComponent(spaceId)}/events?${new URLSearchParams({ ...(state ? { state } : {}), ...(cursor ? { cursor } : {}) })}`),
  responseOriginalEvent: (spaceId: string, eventId: string) => request<Record<string, unknown>>(`/response-spaces/${encodeURIComponent(spaceId)}/events/${encodeURIComponent(eventId)}/original`),
  responseIssueEvents: (spaceId: string, issueId: string, offset = 0) => request<{ items: Array<Record<string, unknown>>; next_offset: number | null; total: number }>(`/response-spaces/${encodeURIComponent(spaceId)}/issues/${encodeURIComponent(issueId)}/events?offset=${offset}`),
  responseTriageSessions: (spaceId: string, offset = 0) => request<{ items: Array<Record<string, unknown>>; next_offset: number | null }>(`/response-spaces/${encodeURIComponent(spaceId)}/triage-sessions?offset=${offset}`),
  responseFeishuConnection: (spaceId: string) => request<{ configured: boolean; id?: string; app_id?: string; enabled?: boolean; row_version?: number; callback_path?: string; verification_configured?: boolean; encrypt_key_configured?: boolean }>(`/response-spaces/${encodeURIComponent(spaceId)}/feishu-connection`),
  saveResponseFeishuConnection: (spaceId: string, payload: { app_id: string; verification_token?: string; encrypt_key?: string; enabled: boolean; expected_row_version: number }) => request<{ configured: boolean; id: string; app_id: string; enabled: boolean; row_version: number; callback_path: string; verification_configured: boolean; encrypt_key_configured: boolean }>(`/response-spaces/${encodeURIComponent(spaceId)}/feishu-connection`, json('PUT', payload)),
  authMe: () => request<AuthUser>('/auth/me'),
  currentUserProfile: () => request<{ display_name: string | null; email: string | null }>('/auth/profile'),
  login: (username: string, password: string) =>
    request<AuthUser>('/auth/login', json('POST', { username, password })),
  logout: () => request<void>('/auth/logout', json('POST')),
  ldapDirectory: () => request<LdapDirectory>('/auth/ldap-users'),
  updatePlatformUserProfile: (id: string, profile: { display_name: string; email: string }) =>
    request<PlatformUser>(`/auth/platform-users/${encodeURIComponent(id)}/profile`, json('PUT', profile)),
  setLdapUserEnabled: (external_subject: string, enabled: boolean) =>
    request<LdapUser>('/auth/ldap-users/enabled', json('PUT', { external_subject, enabled })),
  setLdapUserAgentSessionAccess: (external_subject: string, enabled: boolean) =>
    request<LdapUser>('/auth/ldap-users/agent-session-access', json('PUT', { external_subject, enabled })),
  setLdapOrganizationAgentSessionAccess: (organization_id: string, enabled: boolean) =>
    request<void>('/auth/ldap-organizations/agent-session-access', json('PUT', { organization_id, enabled })),
  defaultAgentWorkspace: (signal?: AbortSignal) => request<AgentWorkspace>('/agent-workspaces/default', { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  agentWorkspace: (id: string) => request<AgentWorkspace>(`/agent-workspaces/${encodeURIComponent(id)}`),
  agentWorkspaceCapabilities: (id: string) =>
    request<AgentWorkspaceCapability[]>(`/agent-workspaces/${encodeURIComponent(id)}/capabilities`),
  replaceAgentWorkspaceCapabilities: (id: string, capability_version_ids: string[]) =>
    request<AgentWorkspaceCapability[]>(`/agent-workspaces/${encodeURIComponent(id)}/capabilities`, json('PUT', { capability_version_ids })),
  agentWorkspaceSessionConfiguration: (id: string, workDirectoryId?: string) => {
    const query = workDirectoryId ? `?work_directory_id=${encodeURIComponent(workDirectoryId)}` : '';
    return request<import('../types').AgentWorkspaceSessionConfiguration>(`/agent-workspaces/${encodeURIComponent(id)}/session-configuration${query}`);
  },
  replaceAgentWorkspaceSessionConfiguration: (id: string, configuration: import('../types').AgentWorkspaceSessionConfiguration, workDirectoryId?: string) => {
    const query = workDirectoryId ? `?work_directory_id=${encodeURIComponent(workDirectoryId)}` : '';
    return request<import('../types').AgentWorkspaceSessionConfiguration>(`/agent-workspaces/${encodeURIComponent(id)}/session-configuration${query}`, json('PUT', configuration));
  },
  agentWorkspaceMcpReadiness: (id: string, capabilityVersionId: string, signal?: AbortSignal, read_only_tool_call?: { name: string; arguments: Record<string, unknown> }) =>
    request<AgentWorkspaceMcpReadiness>(`/agent-workspaces/${encodeURIComponent(id)}/capabilities/${encodeURIComponent(capabilityVersionId)}/mcp-readiness`, { ...json('POST', read_only_tool_call ? { read_only_tool_call } : undefined), signal, timeoutMs: 25_000 }),
  agentWorkspaceRuntime: (id: string) => request<AgentWorkspaceRuntime>(`/agent-workspaces/${encodeURIComponent(id)}/runtime`),
  agentGitIdentity: (id: string) => request<AgentGitIdentity>(`/agent-workspaces/${encodeURIComponent(id)}/settings/git`),
  synchronizeAgentGitIdentity: (id: string) => request<AgentGitIdentity>(`/agent-workspaces/${encodeURIComponent(id)}/settings/git/synchronize`, json('POST')),
  agentGitCredentialBindings: (id: string) => request<import('../types').AgentWorkspaceGitCredentialBinding[]>(`/agent-workspaces/${encodeURIComponent(id)}/settings/git/credentials`),
  replaceAgentGitCredentialBindings: (id: string, bindings: Array<{ repository_url: string; token: string }>) =>
    request<import('../types').AgentWorkspaceGitCredentialBinding[]>(`/agent-workspaces/${encodeURIComponent(id)}/settings/git/credentials`, json('PUT', { bindings })),
  agentWorkDirectories: (id: string, includeArchived = false) =>
    request<AgentWorkDirectoryList>(`/agent-workspaces/${encodeURIComponent(id)}/work-directories${includeArchived ? '?include_archived=true' : ''}`),
  createAgentWorkDirectory: (id: string, display_name: string, selected_paths: string[]) =>
    request<AgentWorkDirectory>(`/agent-workspaces/${encodeURIComponent(id)}/work-directories`, json('POST', { display_name, selected_paths })),
  updateAgentWorkDirectory: (id: string, directoryId: string, display_name: string) =>
    request<AgentWorkDirectory>(`/agent-workspaces/${encodeURIComponent(id)}/work-directories/${encodeURIComponent(directoryId)}`, json('PATCH', { display_name })),
  deleteAgentWorkDirectory: (id: string, directoryId: string, options: { keepFiles?: boolean } = {}) =>
    request<void>(`/agent-workspaces/${encodeURIComponent(id)}/work-directories/${encodeURIComponent(directoryId)}${options.keepFiles ? '?delete_files=false' : ''}`, json('DELETE')),
  archiveAgentWorkDirectory: (id: string, directoryId: string) =>
    request<AgentWorkDirectory>(`/agent-workspaces/${encodeURIComponent(id)}/work-directories/${encodeURIComponent(directoryId)}/archive`, json('POST')),
  restoreAgentWorkDirectory: (id: string, directoryId: string) =>
    request<AgentWorkDirectory>(`/agent-workspaces/${encodeURIComponent(id)}/work-directories/${encodeURIComponent(directoryId)}/restore`, json('POST')),
  agentWorkspaceDetails: (id: string, options: { bindingId?: string; workDirectoryId?: string; fullIndex?: boolean } = {}) => {
    const query = new URLSearchParams();
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    if (options.fullIndex) query.set('full_index', 'true');
    return request<AgentWorkspaceDetails>(`/agent-workspaces/${encodeURIComponent(id)}/workspace${query.size ? `?${query}` : ''}`);
  },
  agentWorkspaceDirectory: (id: string, options: { bindingId?: string; workDirectoryId?: string; parentPath?: string; cursor?: string; includeHidden?: boolean } = {}) => {
    const query = new URLSearchParams();
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    if (options.parentPath) query.set('parent_path', options.parentPath);
    if (options.cursor) query.set('cursor', options.cursor);
    if (options.includeHidden) query.set('include_hidden', 'true');
    return request<import('../types').AgentSessionWorkspaceDirectory>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/directory${query.size ? `?${query}` : ''}`);
  },
  agentWorkspaceGitRepositories: (id: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams();
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<import('../types').AgentSessionWorkspaceGitRepositories>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/repositories${query.size ? `?${query}` : ''}`);
  },
  syncAgentWorkspaceGitRepository: async (id: string, repositoryPath: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    await request<void>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/sync?${query}`, json('POST'));
  },
  agentWorkspaceGitBranches: (id: string, repositoryPath: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<import('../types').WorkspaceGitBranches>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/branches?${query}`);
  },
  switchAgentWorkspaceGitBranch: (id: string, repositoryPath: string, body: import('../types').WorkspaceGitSwitchWrite, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<import('../types').WorkspaceGitRepository>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/switch?${query}`, json('POST', body));
  },
  agentWorkspaceGitLog: (id: string, repositoryPath: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<import('../types').WorkspaceGitLog>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/log?${query}`);
  },
  agentWorkspaceGitChanges: (id: string, repositoryPath: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<import('../types').WorkspaceGitChanges>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/changes?${query}`);
  },
  agentWorkspaceGitWorkingDiff: (id: string, repositoryPath: string, kind: import('../types').WorkspaceGitChangeKind, path: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams({ repository_path: repositoryPath, kind, path });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<import('../types').WorkspaceGitFileDiff>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/working-diff?${query}`);
  },
  agentWorkspaceGitCommit: (id: string, repositoryPath: string, commit: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams({ repository_path: repositoryPath, commit });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<import('../types').WorkspaceGitCommitDetails>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/commit?${query}`);
  },
  agentWorkspaceGitDiff: (id: string, repositoryPath: string, commit: string, path: string, options: { bindingId?: string; workDirectoryId?: string; cursor?: string; signal?: AbortSignal } = {}) => {
    const query = new URLSearchParams({ repository_path: repositoryPath, commit, path });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    if (options.cursor) query.set('cursor', options.cursor);
    return request<import('../types').WorkspaceGitFileDiff>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/git/diff?${query}`, { signal: options.signal });
  },
  agentWorkspaceFilePreview: async (id: string, path: string, options: { bindingId?: string; workDirectoryId?: string; draftAttachmentOwnerId?: string; includeHidden?: boolean } = {}, offset = 0, signal?: AbortSignal) => {
    const query = new URLSearchParams({ path });
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    if (options.draftAttachmentOwnerId) query.set('draft_attachment_owner_id', options.draftAttachmentOwnerId);
    if (options.includeHidden) query.set('include_hidden', 'true');
    query.set('preview', 'true');
    query.set('offset', String(offset));
    let response: Response;
    try {
      response = await fetch(`${API_BASE}${ROOT}/agent-workspaces/${encodeURIComponent(id)}/workspace/file?${query}`, { signal, credentials: 'include' });
    } catch {
      throw new ApiError('无法连接服务器，请检查网络连接后重试。', 'NETWORK_ERROR', {}, 0);
    }
    if (!response.ok) throw await responseError(response);
    const nextOffset = response.headers.get('X-Preview-Next-Offset');
    return {
      content: await response.text(),
      totalBytes: Number(response.headers.get('X-Preview-Total-Bytes') ?? 0),
      nextOffset: nextOffset === null ? undefined : Number(nextOffset),
    };
  },
  deleteAgentWorkspaceFile: (id: string, path: string, options: { bindingId?: string; workDirectoryId?: string; recursive?: boolean } = {}) => {
    const query = new URLSearchParams();
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    // Workspace deletion is intentionally handled by the validated batch
    // endpoint. It recursively removes ordinary directories after checking
    // their complete subtree, so clients never need a separate unsafe route.
    return request<void>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/entries${query.size ? `?${query}` : ''}`, json('DELETE', { paths: [path] }));
  },
  createAgentWorkspaceEntry: (id: string, parent_path: string, name: string, kind: 'FILE' | 'DIRECTORY', options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams();
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<void>(`/agent-workspaces/${encodeURIComponent(id)}/workspace/entries${query.size ? `?${query}` : ''}`, json('POST', { parent_path, name, kind }));
  },
  closeAgentWorkspaceTerminal: (id: string, terminalInstanceId: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams();
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<void>(`/agent-workspaces/${encodeURIComponent(id)}/terminals/${encodeURIComponent(terminalInstanceId)}${query.size ? `?${query}` : ''}`, json('DELETE'));
  },
  agentConversationManagementWorkspaces: (workspaceId: string) =>
    request<import('../types').AgentConversationManagementWorkspaceList>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-management/workspaces`),
  agentConversationManagement: (workspaceId: string, workDirectoryId?: string, archived?: boolean) => {
    const query = new URLSearchParams();
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    if (archived !== undefined) query.set('archived', String(archived));
    return request<import('../types').AgentConversationManagementPage>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-management${query.size ? `?${query}` : ''}`);
  },
  archiveManagedAgentConversations: (workspaceId: string, binding_ids: string[], workDirectoryId?: string) => {
    const query = workDirectoryId ? `?work_directory_id=${encodeURIComponent(workDirectoryId)}` : '';
    return request<import('../types').AgentConversationManagementArchiveResult>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-management/archive${query}`, { ...json('POST', { binding_ids }), timeoutMs: 60_000 });
  },
  deleteManagedAgentConversations: (workspaceId: string, binding_ids: string[], workDirectoryId?: string) => {
    const query = workDirectoryId ? `?work_directory_id=${encodeURIComponent(workDirectoryId)}` : '';
    return request<import('../types').AgentConversationManagementDeleteResult>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-management/delete${query}`, json('POST', { binding_ids }, randomId()));
  },
  agentConversationDeletionJobs: (workspaceId: string, signal?: AbortSignal) =>
    request<{ items: import('../types').AgentConversationDeletionJob[] }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-management/deletion-jobs`, { signal }),
  startAgentConversationDeletion: (workspaceId: string, binding_ids: string[], workDirectoryId: string | undefined, idempotencyKey: string) => {
    const query = workDirectoryId ? `?work_directory_id=${encodeURIComponent(workDirectoryId)}` : '';
    return request<import('../types').AgentConversationDeletionJob>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-management/deletion-jobs${query}`, json('POST', { binding_ids }, idempotencyKey));
  },
  agentConversationSchedules: (workspaceId: string) =>
    request<AgentConversationSchedule[]>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules`),
  createAgentConversationSchedule: (workspaceId: string, body: { name: string; prompt: string; cron_expression: string; workspace_mode: 'AUTOMATION' | 'EXISTING'; work_directory_id?: string; conversation_mode: 'NEW' | 'CONTINUE'; model_provider_id: string; model_name: string; reasoning_effort?: string | null; capability_version_ids: string[]; credential_ids: string[] }) =>
    request<AgentConversationSchedule>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules`, json('POST', body)),
  updateAgentConversationSchedule: (workspaceId: string, scheduleId: string, body: { expected_row_version: number; name: string; prompt: string; cron_expression: string; conversation_mode: 'NEW' | 'CONTINUE'; model_provider_id: string; model_name: string; reasoning_effort?: string | null; capability_version_ids: string[]; credential_ids: string[] }) =>
    request<AgentConversationSchedule>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules/${encodeURIComponent(scheduleId)}`, json('PUT', body)),
  setAgentConversationScheduleState: (workspaceId: string, scheduleId: string, expected_row_version: number, status: 'ACTIVE' | 'PAUSED') =>
    request<AgentConversationSchedule>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules/${encodeURIComponent(scheduleId)}/state`, json('PUT', { expected_row_version, status })),
  triggerAgentConversationSchedule: (workspaceId: string, scheduleId: string) =>
    request<AgentConversationSchedule>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules/${encodeURIComponent(scheduleId)}/trigger`, json('POST')),
  deleteAgentConversationSchedule: (workspaceId: string, scheduleId: string) =>
    request<void>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules/${encodeURIComponent(scheduleId)}`, json('DELETE')),
  deleteFailedAgentConversationScheduleOccurrence: (workspaceId: string, scheduleId: string, occurrenceId: string) =>
    request<void>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules/${encodeURIComponent(scheduleId)}/occurrences/${encodeURIComponent(occurrenceId)}`, json('DELETE')),
  agentConversationScheduleOccurrences: (workspaceId: string, scheduleId: string) =>
    request<AgentConversationScheduleOccurrence[]>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules/${encodeURIComponent(scheduleId)}/occurrences`),
  agentScheduleRunConversations: (workspaceId: string, scheduleId: string, cursor: string | null, signal?: AbortSignal) => {
    const params = new URLSearchParams({ limit: '20' });
    if (cursor) params.set('cursor', cursor);
    return request<import('../types').AgentScheduleRunConversationPage>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-schedules/${encodeURIComponent(scheduleId)}/run-conversations?${params}`, { signal });
  },
  agentConversations: (workspaceId: string, cursor?: string, limit = 3, workDirectoryId?: string) => {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) query.set('cursor', cursor);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').AgentConversationPage>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations?${query}`);
  },
  personalAssistantConversations: () =>
    request<import('../types').AgentConversationPage>('/personal-assistant/session-conversations'),
  personalAssistantWorkspace: (signal?: AbortSignal) =>
    request<AgentWorkspace>('/personal-assistant/workspace', { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  createPersonalAssistantConversation: (body: { title?: string; model_provider_id?: string }, idempotencyKey: string) =>
    request<AgentConversation>('/personal-assistant/conversations', json('POST', body, idempotencyKey)),
  personalAssistantConversationGroups: () =>
    request<{ groups: Array<{ date: string; conversations: Array<{ id: string; display_title: string | null; lifecycle: string; unread: boolean; unread_origin: 'MANUAL' | 'SYSTEM' | null; origin: 'USER' | 'PROACTIVE'; conversation_kind: 'STANDARD' | 'DAILY_FOCUS'; created_at: string; last_message_at: string | null }> }> }>('/personal-assistant/conversations'),
  personalAssistantProfile: () => request<import('../types').PersonalAssistantProfile>('/personal-assistant/profile'),
  updatePersonalAssistantProfile: (body: Partial<import('../types').PersonalAssistantProfile>) =>
    request<import('../types').PersonalAssistantProfile>('/personal-assistant/profile', json('PUT', body)),
  backfillPersonalAssistantEvents: () =>
    request<{ queued: number }>('/personal-assistant/events/historical-backfill', json('POST')),
  personalAssistantMemories: (params: { query?: string; state?: 'valid' | 'invalidated'; fact_type?: 'world' | 'experience' | 'observation'; semantic?: boolean }) => {
    const query = new URLSearchParams();
    if (params.query) query.set('query', params.query);
    if (params.state) query.set('state', params.state);
    if (params.fact_type) query.set('fact_type', params.fact_type);
    if (params.semantic) query.set('semantic', 'true');
    return request<import('../types').PersonalAssistantMemoryPage>(`/personal-assistant/memories${query.size ? `?${query}` : ''}`);
  },
  attachPersonalAssistantConversation: (bindingId: string) =>
    request<AgentConversation>(
      `/personal-assistant/conversations/${encodeURIComponent(bindingId)}/attach`,
      json('POST', {}),
    ),
  pinnedAgentConversations: (workspaceId: string) =>
    request<import('../types').AgentConversation[]>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/pinned-conversations`),
  sendAgentChildMessage: (parentId: string, childId: string, submissionId: string, content: string, attachments: AgentAttachment[] = [], references: AgentConversationReference[] = [], workspaceReferences: AgentWorkspaceReference[] = [], annotations: AgentConversationAnnotation[] = []) =>
    request<{ accepted: boolean; cursor?: string }>(`${childSessionBase(parentId, childId)}/messages`, json('POST', { submission_id: submissionId, content, attachments: attachmentReferences(attachments), references: references.map(reference => ({ source_binding_id: reference.source_binding_id, source_event_id: reference.event_id, ...(reference.selection ? { selection: reference.selection } : {}) })), workspace_references: workspaceReferencePayload(workspaceReferences), annotations }, submissionId)),
  controlAgentChild: (parentId: string, childId: string, operation: 'interrupt' | 'resume' | 'condense') =>
    request<{ accepted: boolean; task_id?: string; cursor?: string }>(`${childSessionBase(parentId, childId)}/control`, json('POST', { operation }, true)),
  switchAgentChildModel: (parentId: string, childId: string, model_provider_id: string, model_name: string, reasoning_effort: string | null) =>
    request<{ model_provider_id: string; model_name: string; reasoning_effort: string | null }>(`${childSessionBase(parentId, childId)}/model`, json('POST', { model_provider_id, model_name, reasoning_effort })),
  uploadAgentChildAttachment: (parentId: string, childId: string, file: File) => {
    const body = new FormData();
    body.append('file', file);
    return request<AgentAttachment>(`${childSessionBase(parentId, childId)}/attachments`, { method: 'POST', body, timeoutMs: 60_000 });
  },
  deleteAgentChildAttachment: (parentId: string, childId: string, path: string) =>
    request<void>(`${childSessionBase(parentId, childId)}/attachments?path=${encodeURIComponent(path)}`, { method: 'DELETE' }),
  agentChildResultReference: (parentId: string, childId: string, eventId: string) =>
    request<{ source_binding_id: string; source_event_id: string; content: string }>(`${childSessionBase(parentId, childId)}/result-reference/${encodeURIComponent(eventId)}`),
  agentChildFilePreview: async (parentId: string, childId: string, path: string, signal?: AbortSignal) => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), INTERACTIVE_REQUEST_TIMEOUT_MS);
    try {
      const content = await requestText(`${childSessionBase(parentId, childId)}/file?path=${encodeURIComponent(path)}`, signal ? AbortSignal.any([signal, controller.signal]) : controller.signal);
      return { content, totalBytes: new TextEncoder().encode(content).length, nextOffset: undefined };
    } finally { window.clearTimeout(timer); }
  },
  agentChildPendingConfirmation: (parentId: string, childId: string) =>
    request<AgentPendingConfirmation>(`${childSessionBase(parentId, childId)}/pending-confirmation`),
  decideAgentChildConfirmation: (parentId: string, childId: string, expected_pending_digest: string, accept: boolean, reason: string) =>
    request<{ accepted: boolean }>(`${childSessionBase(parentId, childId)}/pending-confirmation/decision`, json('POST', { expected_pending_digest, accept, reason })),
  agentChildCredentials: (parentId: string, childId: string) =>
    request<import('../types').AgentConversationCredentialSyncState>(`${childSessionBase(parentId, childId)}/credentials`),
  registerAgentChildCapabilities: (parentId: string, childId: string, capability_version_ids: string[]) =>
    request<import('../types').AgentConversationCapabilityRegistration>(`${childSessionBase(parentId, childId)}/capabilities/batch`, json('POST', { capability_version_ids })),
  agentChildMcpReadiness: (parentId: string, childId: string, versionId: string) =>
    request<import('../types').AgentSessionMcpReadiness>(`${childSessionBase(parentId, childId)}/capabilities/${encodeURIComponent(versionId)}/mcp-readiness`, json('POST', {})),
  syncAgentChildCredentials: (parentId: string, childId: string, credential_ids: string[]) =>
    request<import('../types').AgentConversationCredentialSyncState>(`${childSessionBase(parentId, childId)}/credentials/sync`, json('POST', { credential_ids })),
  agentChildConversations: (parentId: string, signal?: AbortSignal) =>
    request<import('../types').AgentChildConversation[]>(`/agent-session-children/${encodeURIComponent(parentId)}`, { signal }),
  agentChildConversation: (parentId: string, childId: string, signal?: AbortSignal) =>
    request<AgentConversation>(`${childSessionBase(parentId, childId)}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  agentChildContext: (parentId: string, childId: string, signal?: AbortSignal) =>
    request<AgentConversationContext>(`${childSessionBase(parentId, childId)}/context`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  agentChildHydration: (parentId: string, childId: string, signal?: AbortSignal, cursor?: string) =>
    request<import('../types').AgentConversationHydration>(`${childSessionBase(parentId, childId)}/hydration${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  agentChildEvents: (parentId: string, childId: string, historyCursor: string, signal?: AbortSignal) =>
    request<OpenHandsConversationEventBatch>(`${childSessionBase(parentId, childId)}/events?history_cursor=${encodeURIComponent(historyCursor)}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  setAgentChildUnread: (parentId: string, childId: string, unread: boolean) =>
    request<{ id: string; unread: boolean; unread_origin?: 'MANUAL' | 'SYSTEM' | null }>(`${childSessionBase(parentId, childId)}/unread`, json('PUT', { unread })),
  agentConversationActivity: (workspaceId: string, activeBindingId?: string, activeChildId?: string) => {
    const params = new URLSearchParams();
    if (activeBindingId) params.set('active_binding_id', activeBindingId);
    if (activeChildId) params.set('active_child_id', activeChildId);
    const query = params.size ? `?${params}` : '';
    return request<import('../types').AgentConversationActivity>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-activity${query}`);
  },
  startAgentConversationSearch: (workspaceId: string, query: string, workDirectoryIds?: string[], includeRoot = true) =>
    request<import('../types').AgentConversationSearch>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-searches`, { ...json('POST', { query, work_directory_ids: workDirectoryIds, include_root: includeRoot }), timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  agentConversationSearch: (workspaceId: string, searchId: string, cursor?: string) => {
    const query = new URLSearchParams({ limit: '20' });
    if (cursor) query.set('cursor', cursor);
    return request<import('../types').AgentConversationSearch>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-searches/${encodeURIComponent(searchId)}?${query}`, { timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS });
  },
  addAgentConversationCapability: (workspaceId: string, bindingId: string, capability_version_id: string) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/capabilities`, json('POST', { capability_version_id })),
  registerAgentConversationCapabilities: (workspaceId: string, bindingId: string, capability_version_ids: string[]) =>
    request<import('../types').AgentConversationCapabilityRegistration>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/capabilities/batch`, json('POST', { capability_version_ids })),
  bootstrapAgentConversation: async (workspaceId: string, conversation_id: string, model_provider_id: string, model_name: string, reasoning_effort: string | null, content: string, attachments: AgentAttachment[] = [], references: AgentConversationReference[] = [], workspace_references: AgentWorkspaceReference[] = [], work_directory_id?: string, capability_version_ids?: string[], credential_ids?: string[], idempotencyKey = conversation_id, annotations: AgentConversationAnnotation[] = [], goal_objective?: string) =>
    request<{ conversation: AgentConversation; accepted: boolean; cursor?: string | null; event_id?: string | null }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations`, json('POST', { conversation_id, model_provider_id, model_name, reasoning_effort, content, attachments: await messageAttachmentReferences(attachments, path => agentWorkspaceFileUrl(workspaceId, path, { workDirectoryId: work_directory_id, draftAttachmentOwnerId: conversation_id, includeHidden: true, download: false })), references: conversationReferencePayload(references), workspace_references: workspaceReferencePayload(workspace_references), work_directory_id, capability_version_ids, credential_ids, annotations, goal_objective }, idempotencyKey)),
  createAgentSidebarConversation: (workspaceId: string, sourceBindingId: string, conversation_id: string, content: string, attachments: AgentAttachment[] = [], references: AgentConversationReference[] = [], annotations: AgentConversationAnnotation[] = []) =>
    request<{ conversation: AgentConversation; accepted: boolean; cursor?: string | null; expires_at: string }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(sourceBindingId)}/sidebar`, json('POST', { conversation_id, content, attachments: attachmentReferences(attachments), references: conversationReferencePayload(references), annotations }, conversation_id)),
  agentSidebarConversation: (workspaceId: string, bindingId: string) =>
    request<{ binding_id: string; source_binding_id?: string; expires_at: string; expired: boolean }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/sidebars/${encodeURIComponent(bindingId)}`),
  agentSidebarConversationForSource: (workspaceId: string, sourceBindingId: string) =>
    request<{ binding_id: string; source_binding_id: string; expires_at: string; expired: boolean }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(sourceBindingId)}/sidebar`),
  deleteAgentSidebarConversation: (workspaceId: string, bindingId: string) =>
    request<void>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/sidebars/${encodeURIComponent(bindingId)}`, json('DELETE', undefined, true)),
  agentConversation: (workspaceId: string, bindingId: string) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}`),
  updateAgentConversation: (workspaceId: string, bindingId: string, title: string) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}`, json('PATCH', { title })),
  setAgentConversationPinned: (workspaceId: string, bindingId: string, pinned: boolean) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/pinned`, json('PUT', { pinned })),
  setAgentConversationUnread: (workspaceId: string, bindingId: string, unread: boolean, unread_origin?: 'MANUAL' | 'SYSTEM') =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/unread`, json('PUT', { unread, unread_origin })),
  reorderAgentConversation: (workspaceId: string, bindingId: string, ordered_binding_ids: string[]) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/order`, json('POST', { ordered_binding_ids })),
  archiveAgentConversation: (workspaceId: string, bindingId: string) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/archive`, json('POST')),
  restoreAgentConversation: (workspaceId: string, bindingId: string) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/restore`, json('POST')),
  deleteAgentConversation: (workspaceId: string, bindingId: string) =>
    request<import('../types').AgentConversationDeleteResult>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}`, json('DELETE', undefined, true)),
  agentConversationEvents: (workspaceId: string, bindingId: string, cursor?: string, historyCursor?: string, diagnosticTrigger?: string, signal?: AbortSignal) => {
    const query = new URLSearchParams();
    if (cursor) query.set('cursor', cursor);
    if (historyCursor) query.set('history_cursor', historyCursor);
    if (diagnosticTrigger) query.set('diagnostic_trigger', diagnosticTrigger);
    return request<OpenHandsConversationEventBatch>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/events${query.size ? `?${query}` : ''}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS });
  },
  agentConversationMessageIndex: (workspaceId: string, bindingId: string, historyCursor: string, signal?: AbortSignal) =>
    request<import('../types').AgentConversationMessageIndex>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/message-index?history_cursor=${encodeURIComponent(historyCursor)}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  agentConversationHydration: (workspaceId: string, bindingId: string, signal?: AbortSignal, cursor?: string) =>
    request<import('../types').AgentConversationHydration>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/hydration${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  agentConversationHead: (workspaceId: string, bindingId: string) =>
    request<AgentConversationHead>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/head`),
  agentPendingConfirmation: (workspaceId: string, bindingId: string) =>
    request<AgentPendingConfirmation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/pending-confirmation`),
  agentPendingQuestion: (workspaceId: string, bindingId: string) =>
    request<import('../types').AgentPendingQuestion>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/pending-question`),
  decideAgentConfirmation: (workspaceId: string, bindingId: string, expected_pending_digest: string, accept: boolean, reason: string) =>
    request<{ accepted: boolean; cursor?: string | null }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/pending-confirmation/decision`, json('POST', { expected_pending_digest, accept, reason })),
  cancelAgentConversationBootstrap: (workspaceId: string, submissionId: string) =>
    request<{ cancelled: boolean }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversation-bootstraps/${encodeURIComponent(submissionId)}/cancel`, json('POST', {})),
  cancelAgentMessageSubmission: (workspaceId: string, bindingId: string, submissionId: string) =>
    request<{ cancelled: boolean }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/messages/${encodeURIComponent(submissionId)}/cancel`, json('POST', {})),
  agentMessageSubmissionStatus: (workspaceId: string, bindingId: string, submissionId: string) =>
    request<{ submission_id: string; phase: 'PREPARING' | 'DISPATCHING' | 'DELIVERED' | 'FAILED' | 'AMBIGUOUS' | 'CANCELLED'; event_id: string | null }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/messages/${encodeURIComponent(submissionId)}`),
  sendAgentMessage: async (workspaceId: string, bindingId: string, content: string, attachments: AgentAttachment[] = [], references: AgentConversationReference[] = [], workspace_references: AgentWorkspaceReference[] = [], annotations: AgentConversationAnnotation[] = [], idempotencyKey?: string, answered_question?: string) =>
    request<{ accepted: boolean; cursor?: string | null; event_id?: string | null; compacted?: boolean; queued_during_turn?: boolean }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/messages`, json('POST', { content, attachments: await messageAttachmentReferences(attachments, path => agentWorkspaceFileUrl(workspaceId, path, { bindingId, includeHidden: true, download: false })), references: conversationReferencePayload(references), workspace_references: workspaceReferencePayload(workspace_references), annotations, ...(answered_question ? { answered_question } : {}) }, idempotencyKey)),
  uploadAgentAttachment: (workspaceId: string, bindingId: string, file: File, onProgress?: UploadProgressHandler): Promise<AgentAttachment> =>
    uploadFormData(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/attachments/uploads`, `/agent-workspaces/${encodeURIComponent(workspaceId)}/attachments/uploads`, file, { filename: file.name, mime_type: file.type, total_size: file.size }, onProgress, bindingId),
  uploadAgentWorkspaceAttachment: (workspaceId: string, file: File, workDirectoryId?: string, conversationId?: string, onProgress?: UploadProgressHandler): Promise<AgentAttachment> =>
    uploadFormData(`/agent-workspaces/${encodeURIComponent(workspaceId)}/attachments/uploads`, `/agent-workspaces/${encodeURIComponent(workspaceId)}/attachments/uploads`, file, { filename: file.name, mime_type: file.type, total_size: file.size, work_directory_id: workDirectoryId, conversation_id: conversationId }, onProgress),
  uploadAgentWorkspaceFile: (workspaceId: string, file: File, options: { parentPath?: string; workDirectoryId?: string; conversationId?: string } = {}, onProgress?: UploadProgressHandler): Promise<AgentWorkspaceReference> =>
    uploadFormData<AgentAttachment>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/workspace/uploads`, `/agent-workspaces/${encodeURIComponent(workspaceId)}/workspace/uploads`, file, { filename: file.name, mime_type: file.type, total_size: file.size, parent_path: options.parentPath, work_directory_id: options.workDirectoryId, conversation_id: options.conversationId }, onProgress).then(item => ({ path: item.path, kind: 'file', display_name: item.filename })),
  deleteAgentPendingAttachment: (workspaceId: string, bindingId: string, path: string) =>
    request<void>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/attachments?${new URLSearchParams({ path })}`, json('DELETE', undefined, true)),
  deleteAgentWorkspaceDraftAttachments: (workspaceId: string, conversationId: string, path?: string) => {
    const query = new URLSearchParams();
    if (path) query.set('path', path);
    return request<void>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/draft-attachments/${encodeURIComponent(conversationId)}${query.size ? `?${query}` : ''}`, json('DELETE', undefined, true));
  },
  agentConversationContext: (workspaceId: string, bindingId: string) =>
    request<AgentConversationContext>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/context`),
  agentConversationCredentialSync: (workspaceId: string, bindingId: string) =>
    request<import('../types').AgentConversationCredentialSyncState>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/credential-sync`),
  synchronizeAgentConversationCredentials: (workspaceId: string, bindingId: string, credential_ids: string[]) =>
    request<import('../types').AgentConversationCredentialSyncState>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/credential-sync`, json('POST', { credential_ids })),
  switchAgentConversationModel: (workspaceId: string, bindingId: string, model_provider_id: string, model_name: string, reasoning_effort: string | null) =>
    request<{ model_provider_id: string; model_name?: string | null; reasoning_effort?: string | null }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/model`, json('POST', { model_provider_id, model_name, reasoning_effort })),
  migrateAgentStreamingConversation: (workspaceId: string, bindingId: string, model_provider_id: string, model_name?: string | null, reasoning_effort?: string | null) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/streaming-migration`, json('POST', { model_provider_id, model_name, reasoning_effort }, true)),
  condenseAgentConversation: (workspaceId: string, bindingId: string) =>
    request<{ accepted: boolean; task_id?: string | null }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/condense`, json('POST', undefined, true)),
  controlAgentConversationGoal: (workspaceId: string, bindingId: string, action: 'START' | 'STOP' | 'RESUME', objective?: string, max_iterations?: number) =>
    request<{ accepted: boolean }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/goal`, json('POST', { action, ...(action === 'START' ? { objective, max_iterations } : {}) })),
  forkAgentConversation: (workspaceId: string, bindingId: string, event_id: string) =>
    request<AgentConversation>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/fork`, json('POST', { event_id }, true)),
  rerunAgentMessage: async (workspaceId: string, bindingId: string, eventId: string, content: string, attachments: AgentAttachment[] = [], references: AgentConversationReference[] = [], workspace_references: AgentWorkspaceReference[] = [], annotations: AgentConversationAnnotation[] = []) =>
    request<{ accepted: boolean; cursor?: string | null; event_id?: string | null }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/messages/${encodeURIComponent(eventId)}/rerun`, json('POST', { content, attachments: await messageAttachmentReferences(attachments, path => agentWorkspaceFileUrl(workspaceId, path, { bindingId, includeHidden: true, download: false })), references: conversationReferencePayload(references), workspace_references: workspaceReferencePayload(workspace_references), annotations })),
  interruptAgentConversation: (workspaceId: string, bindingId: string) =>
    request<{ accepted: boolean }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/interrupt`, json('POST')),
  agentConversationInputReadiness: (workspaceId: string, bindingId: string) =>
    request<AgentConversationInputReadiness>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/input-readiness`),
  resumeAgentConversation: (workspaceId: string, bindingId: string) =>
    request<{ accepted: boolean; cursor?: string | null }>(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/resume`, json('POST')),
  directories: () => request<NodeDirectory[]>('/node-directories'),
  createDirectory: (body: { name: string; parent_id?: string | null; position?: number }) =>
    request<NodeDirectory>('/node-directories', json('POST', body)),
  deleteDirectory: (id: string) => request<void>(`/node-directories/${encodeURIComponent(id)}`, json('DELETE')),
  cases: () => request<Case[]>('/cases'),
  createCase: (body: import('../types').CaseBasics) => request<Case>('/cases', json('POST', body)),
  copyCase: (id: string) => request<Case & { copy_report?: CaseCopyReport }>(`/cases/${encodeURIComponent(id)}/copy`, json('POST')),
  exportCases: (caseIds: string[]) => request<CaseBundle>('/cases/export', json('POST', { case_ids: caseIds })),
  importCases: (bundle: CaseBundle) => request<Array<Case & { copy_report?: CaseCopyReport }>>('/cases/import', json('POST', bundle)),
  updateCase: (id: string, body: import('../types').CaseBasics & { expected_row_version: number }) =>
    request<Case>(`/cases/${encodeURIComponent(id)}`, json('PUT', body)),
  uploadCaseMaterial: async (id: string, expectedRowVersion: number, file: File): Promise<Case> => {
    const body = new FormData(); body.append('file', file);
    const response = await fetch(`${API_BASE}${ROOT}/cases/${encodeURIComponent(id)}/materials?expected_row_version=${expectedRowVersion}`, { method: 'POST', body, credentials: 'include' });
    if (!response.ok) throw await responseError(response);
    return response.json() as Promise<Case>;
  },
  caseMaterialPreview: (id: string, value: string) => requestText(`/cases/${encodeURIComponent(id)}/materials/file?${new URLSearchParams({ value })}`),
  saveCasePath: (id: string, expected_row_version: number, cards: Array<{ id: string } | { flow_run_id: string }>) =>
    request<Case>(`/cases/${encodeURIComponent(id)}/path`, json('PUT', { expected_row_version, cards })),
  saveCaseSessionConfig: (id: string, expected_row_version: number, config: import('../types').CaseSessionConfig) =>
    request<Case>(`/cases/${encodeURIComponent(id)}/session-config`, json('PUT', { expected_row_version, ...config })),
  deleteCase: (id: string) => request<{ deleted: boolean; stopping: boolean }>(`/cases/${encodeURIComponent(id)}`, json('DELETE', undefined, true)),
  deleteCaseControlConversation: (id: string, bindingId?: string) => request<void>(`/cases/${encodeURIComponent(id)}/control-conversation${bindingId ? `?binding_id=${encodeURIComponent(bindingId)}` : ''}`, json('DELETE', undefined, true)),
  case: (id: string) => request<Case>(`/cases/${encodeURIComponent(id)}`),
  caseArtifactMaterials: (id: string, offset = 0, limit = 50) =>
    request<{ items: import('../types').CaseArtifactMaterial[]; next_offset: number | null }>(`/cases/${encodeURIComponent(id)}/artifact-materials?${new URLSearchParams({ offset: String(offset), limit: String(limit) })}`),
  setCaseCoordinationState: (id: string, expected_row_version: number, state: 'ACTIVE' | 'PAUSED') =>
    request<Case>(`/cases/${encodeURIComponent(id)}/coordination-state`, json('PUT', { expected_row_version, state })),
  confirmCaseConclusion: (id: string, expected_row_version: number) =>
    request<Case>(`/cases/${encodeURIComponent(id)}/conclusion/confirm`, json('POST', { expected_row_version })),
  rejectCaseConclusion: (id: string, expected_row_version: number, note?: string) =>
    request<Case>(`/cases/${encodeURIComponent(id)}/conclusion/reject`, json('POST', { expected_row_version, ...(note?.trim() ? { note: note.trim() } : {}) })),
  caseStageTemplates: (caseId: string) => request<import('../types').CaseStageTemplate[]>(`/cases/${encodeURIComponent(caseId)}/stage-templates`),
  setCaseStageState: (caseId: string, stageId: string, expected_case_row_version: number, state: import('../types').CaseStage['state']) =>
    request<Case>(`/cases/${encodeURIComponent(caseId)}/stages/${encodeURIComponent(stageId)}/state`, json('PUT', { expected_case_row_version, state })),
  bindCaseStageFlowRun: (caseId: string, stageId: string, flow_run_id: string, execution_mode: 'STEPWISE' | 'CONTINUOUS') =>
    request<Case>(`/cases/${encodeURIComponent(caseId)}/stages/${encodeURIComponent(stageId)}/flow-run`, json('PUT', { flow_run_id, execution_mode })),
  startCase: (caseId: string, body: { session: 'CURRENT' | 'NEW'; note?: string; expected_row_version: number }, idempotencyKey: string) =>
    request<Case>(`/cases/${encodeURIComponent(caseId)}/start`, json('POST', body, idempotencyKey)),
  rerunCaseStage: (caseId: string, stageId: string) =>
    request<Case>(`/cases/${encodeURIComponent(caseId)}/stages/${encodeURIComponent(stageId)}/rerun`, json('POST')),
  executeCaseControlPlan: (caseId: string, planId: string) =>
    request<import('../types').CaseControlPlan>(`/cases/${encodeURIComponent(caseId)}/control-plans/${encodeURIComponent(planId)}/execute`, json('POST')),
  retryCaseControlPlan: (caseId: string, planId: string) =>
    request<import('../types').CaseControlPlan>(`/cases/${encodeURIComponent(caseId)}/control-plans/${encodeURIComponent(planId)}/retry`, json('POST')),
  createCaseControlConversation: (caseId: string, body: { model_provider_id: string; model_name: string; reasoning_effort?: string | null; capability_version_ids?: string[]; credential_ids?: string[] }, idempotencyKey = randomId()) =>
    request<Case>(`/cases/${encodeURIComponent(caseId)}/control-conversation`, json('POST', body, idempotencyKey)),
  retryCaseControlRound: (caseId: string, roundId: string) =>
    request<Case>(`/cases/${encodeURIComponent(caseId)}/control-rounds/${encodeURIComponent(roundId)}/retry`, json('POST')),

  nodes: (directoryId?: string) => request<NodeAsset[]>(`/node-assets${directoryId ? `?directory_id=${directoryId}` : ''}`),
  node: (id: string) => request<NodeAsset>(`/node-assets/${id}`),
  createNode: (body: NodeAssetWrite) => request<NodeAsset>('/node-assets', json('POST', body)),
  updateNode: (id: string, body: NodeAssetWrite) => request<NodeAsset>(`/node-assets/${id}`, json('PUT', body)),
  deleteNode: (id: string) => request<void>(`/node-assets/${id}`, json('DELETE')),
  deleteNodes: (ids: string[]) => request<BulkDeleteResult<BlockedNodeDelete>>('/node-assets', json('DELETE', { ids })),
  validateCapability: (body: { capability_type: string; filename: string; content_base64: string; context_title?: string; context_description?: string; context_bundle_manifest?: { entrypoint: string | null; documents: Array<{ path: string; title: string }>; conflict_policy: 'ORDERED_DOCUMENTS_LATER_WINS' }; mcp_scripts?: Array<{ server: string; filename: string; content_base64: string }>; hook_scripts?: Array<{ filename: string; content_base64: string }>; hook_name?: string; hook_description?: string; hook_event?: 'pre_tool_use' | 'post_tool_use' | 'user_prompt_submit' | 'session_start' | 'session_end' | 'stop'; hook_matcher?: string; hook_mode?: 'PROMPT' | 'SCRIPT' }) =>
    request<{
      import_token: string;
      preview: {
        capabilities?: Array<{ capability_key?: string; normalized_config?: Record<string, unknown> }>;
        file_count?: number;
        raw_entry_count?: number;
        effective_entry_count?: number;
        ignored_entry_count?: number;
      };
      content_hash: string;
    }>('/capability-imports/validate', json('POST', body)),
  commitCapability: (import_token: string, mcp_authentication?: import('../types').McpAuthenticationWrite) => request<CapabilityImportResult>('/capability-imports', json('POST', { import_token, ...(mcp_authentication ? { mcp_authentication } : {}) })),
  createPluginSourceResolution: (body: { source_url: string; commit: string; repo_path?: string | null }) =>
    request<PluginSourceResolution>('/plugin-source-resolutions', json('POST', body)),
  previewMarketplaceCatalog: (body: { marketplace_source_url: string; marketplace_commit: string; marketplace_repo_path?: string | null }) =>
    request<MarketplaceCatalog>('/plugin-marketplace-catalogs/preview', json('POST', body)),
  marketSources: (signal?: AbortSignal) => request<MarketSources>('/market-sources', { signal }),
  saveMarketSources: (body: MarketSources) => request<MarketSources>('/market-sources', json('PUT', body)),
  marketPluginCatalog: (sourceId: string, query: string, page: number, commit: string | undefined, signal?: AbortSignal) => request<MarketplaceCatalog>(`/market-sources/${encodeURIComponent(sourceId)}/plugins?${new URLSearchParams({ q: query, page: String(page), page_size: '10', ...(commit ? { commit } : {}) })}`, { signal, timeoutMs: 90_000 }),
  marketSkills: (sourceId: string, query: string, signal?: AbortSignal) => request<MarketSkillSearch>(`/market-sources/${encodeURIComponent(sourceId)}/skills?q=${encodeURIComponent(query)}`, { signal, timeoutMs: 90_000 }),
  validateMarketSkill: (sourceId: string, skill: MarketSkill) => request<{ import_token: string; content_hash: string; preview: Record<string, unknown> }>('/market-skill-imports/validate', { ...json('POST', { source_id: sourceId, repository: skill.repository, skill_id: skill.skill_id, commit: skill.commit ?? null, path: skill.path ?? null }), timeoutMs: 120_000 }),
  openhandsMarketplaceCatalog: (signal?: AbortSignal) =>
    request<MarketplaceCatalog>('/plugin-marketplace-catalogs/openhands', { signal, timeoutMs: 330_000 }),
  createMarketplacePluginResolution: (body: { marketplace_source_url: string; marketplace_commit: string; marketplace_repo_path?: string | null; plugin_name: string }) =>
    request<PluginSourceResolution>('/plugin-source-resolutions/marketplace', json('POST', body)),
  pluginSourceResolution: (id: string) =>
    request<PluginSourceResolution>(`/plugin-source-resolutions/${encodeURIComponent(id)}`),
  publishPluginSourceResolution: (id: string, expectedStateVersion: number) =>
    request<PluginSourceResolution>(`/plugin-source-resolutions/${encodeURIComponent(id)}/publish`, json('POST', { expected_state_version: expectedStateVersion })),
  capabilityDirectory: (params: { capability_type: CapabilityAssetType; q: string; page: number; page_size: number; sort: CapabilitySort; direction: 'asc' | 'desc'; include_builtin?: boolean }) =>
    request<CapabilityDirectoryPage>(`/capability-directory?${new URLSearchParams(Object.entries(params).map(([key, value]) => [key, String(value)]))}`),
  capabilityCollectionDirectory: (params: { q: string; page: number; page_size: number; sort: CapabilityCollectionSort; direction: 'asc' | 'desc' }) =>
    request<RepositoryPage<CapabilityCollection>>(`/capability-collection-directory?${new URLSearchParams(Object.entries(params).map(([key, value]) => [key, String(value)]))}`),
  capabilities: () => request<CapabilityAsset[]>('/capabilities'),
  userConfigurableCapabilities: () => request<CapabilityAsset[]>('/user-configurable-capabilities'),
  probeMcpCapability: (id: string, environment_version_id: string, timeout = 15) =>
    request<import('../types').CapabilityValidationResult>(`/capabilities/${encodeURIComponent(id)}/mcp-probes`, json('POST', { environment_version_id, timeout })),
  capabilityCollections: () => request<CapabilityCollection[]>('/capability-collections'),
  mcpAuthentication: (id: string, signal?: AbortSignal) => request<import('../types').McpAuthentication>(`/capabilities/${encodeURIComponent(id)}/mcp-authentication`, { signal }),
  saveMcpAuthentication: (id: string, value: import('../types').McpAuthenticationWrite) => request<import('../types').McpAuthentication>(`/capabilities/${encodeURIComponent(id)}/mcp-authentication`, json('PUT', value)),
  mcpSource: (id: string) => request<McpSource>(`/capabilities/${encodeURIComponent(id)}/mcp-source`),
  updateMcpSource: (id: string, content: string, mcp_scripts: Array<{ server: string; filename: string; content_base64: string }>, mcp_authentication?: import('../types').McpAuthenticationWrite) =>
    request<CapabilityAsset>(`/capabilities/${encodeURIComponent(id)}/mcp-source`, json('PUT', { content, mcp_scripts, ...(mcp_authentication ? { mcp_authentication } : {}) })),
  createCapabilityCollection: (body: CapabilityCollectionWrite) =>
    request<CapabilityCollection>('/capability-collections', json('POST', body)),
  updateCapabilityCollection: (id: string, body: CapabilityCollectionWrite) =>
    request<CapabilityCollection>(`/capability-collections/${id}`, json('PUT', body)),
  deleteCapabilityCollection: (id: string) =>
    request<void>(`/capability-collections/${id}`, json('DELETE')),
  capabilityFiles: (id: string, signal?: AbortSignal) => request<CapabilityPackageFiles>(`/capabilities/${encodeURIComponent(id)}/files`, { signal }),
  capabilityFile: (id: string, path: string, signal?: AbortSignal) => request<CapabilityPackageFile>(`/capabilities/${encodeURIComponent(id)}/file?${new URLSearchParams({ path })}`, { signal }),
  capabilityComparison: (id: string, signal?: AbortSignal) => request<CapabilityPackageComparison>(`/capabilities/${encodeURIComponent(id)}/version-comparison`, { signal }),
  capabilityFileDiff: (id: string, path: string, signal?: AbortSignal) => request<CapabilityPackageFileDiff>(`/capabilities/${encodeURIComponent(id)}/file-diff?${new URLSearchParams({ path })}`, { signal }),
  updateCapabilityFiles: (id: string, expected_digest: string, files: Record<string, string>) => request<CapabilityAsset>(`/capabilities/${encodeURIComponent(id)}/files`, json('PUT', { expected_digest, files })),
  capabilitySource: (id: string) => request<SkillSource>(`/capabilities/${encodeURIComponent(id)}/source`),
  skillVersionComparison: (id: string) => request<SkillVersionComparison>(`/capabilities/${encodeURIComponent(id)}/skill-version-comparison`),
  rollbackSkillVersion: (id: string) => request<CapabilityAsset>(`/capabilities/${encodeURIComponent(id)}/rollback`, json('POST')),
  contextSource: (id: string) => request<{ id: string; capability_key: string; filename: string; description: string; content_format: 'TEXT' | 'BUNDLE'; manifest: ContextBundleManifest | null; content: string }>(`/capabilities/${encodeURIComponent(id)}/context-source`),
  updateCapabilitySource: (id: string, content: string) =>
    request<CapabilityAsset>(`/capabilities/${encodeURIComponent(id)}/source`, json('PUT', { content })),
  deleteCapability: (id: string) => request<void>(`/capabilities/${encodeURIComponent(id)}`, json('DELETE')),
  deleteCapabilities: (ids: string[]) => request<CapabilityBulkDeleteResult>('/capabilities', json('DELETE', { ids })),
  agentProfileVersions: (packageId: string) =>
    request<AgentProfileVersion[]>(`/agent-profile-packages/${encodeURIComponent(packageId)}/versions`),
  terminalEnvironments: () => request<TerminalEnvironment[]>('/terminal-environments'),
  createTerminalEnvironment: (body: TerminalEnvironmentWrite) =>
    request<TerminalEnvironment>('/terminal-environments', json('POST', body)),
  updateTerminalEnvironment: (id: string, body: TerminalEnvironmentWrite) =>
    request<TerminalEnvironment>(`/terminal-environments/${id}`, json('PUT', body)),
  deleteTerminalEnvironment: (id: string) => request<void>(`/terminal-environments/${id}`, json('DELETE')),
  deleteEnvironmentVersion: (environmentId: string, versionId: string) =>
    request<void>(`/terminal-environments/${environmentId}/versions/${versionId}`, json('DELETE')),
  environmentVersionRuns: (environmentId: string, versionId: string, page: number, signal?: AbortSignal) =>
    request<import('../types').EnvironmentVersionRunPage>(`/terminal-environments/${encodeURIComponent(environmentId)}/versions/${encodeURIComponent(versionId)}/runs?page=${page}&page_size=20`, { signal }),
  createEnvironmentSetup: (id: string, base_version_id?: string) =>
    request<EnvironmentSetupSession>(`/terminal-environments/${id}/setup-sessions`, json('POST', { base_version_id: base_version_id || null })),
  publishEnvironmentSetup: (id: string, description = '', runtime_capabilities: string[] = []) =>
    request<EnvironmentSetupSession>(`/environment-setup-sessions/${id}/publish`, json('POST', { description, runtime_capabilities })),
  stopEnvironmentSetup: (id: string) => request<void>(`/environment-setup-sessions/${id}`, json('DELETE')),
  websiteCredentials: () => request<WebsiteCredential[]>('/website-credentials'),
  createWebsiteCredential: (body: WebsiteCredentialWrite) =>
    request<WebsiteCredential>('/website-credentials', json('POST', body)),
  updateWebsiteCredential: (id: string, body: WebsiteCredentialWrite) =>
    request<WebsiteCredential>(`/website-credentials/${encodeURIComponent(id)}`, json('PUT', body)),
  deleteWebsiteCredential: (id: string) =>
    request<void>(`/website-credentials/${encodeURIComponent(id)}`, json('DELETE')),
  deleteWebsiteCredentials: (ids: string[]) =>
    request<{ deleted_ids: string[] }>('/website-credentials', json('DELETE', { ids })),

  providers: () => request<ModelProvider[]>('/model-providers'),
  provider: (id: string) => request<ModelProvider>(`/model-providers/${encodeURIComponent(id)}`),
  modelCapabilities: () => request<ModelCapability[]>('/model-capabilities'),
  setModelVision: (model_name: string, supports_vision: boolean | null) => request<ModelCapability>('/model-capabilities/vision', json('PUT', { model_name, supports_vision })),
  createProvider: (body: ModelProviderWrite) => request<ModelProvider>('/model-providers', json('POST', body)),
  updateProvider: (id: string, body: ModelProviderWrite) => request<ModelProvider>(`/model-providers/${id}`, json('PUT', body)),
  setPrimaryProvider: (id: string, primary: boolean) => request<ModelProvider>(`/model-providers/${id}/primary`, json(primary ? 'POST' : 'DELETE')),
  deleteProvider: (id: string) => request<void>(`/model-providers/${id}`, json('DELETE')),
  deleteProviders: (ids: string[]) => request<ProviderBulkDeleteResult>('/model-providers', json('DELETE', { ids })),
  testProvider: (id: string) => request<{ connection_state: string; model_count: number }>(`/model-providers/${id}/test`, json('POST')),
  previewProviderUsage: (body: import('../types').ModelProviderUsagePreviewWrite, signal?: AbortSignal) => request<ModelProviderUsage>('/model-providers/preview-usage', { ...json('POST', body), signal }),
  providerUsage: (id: string) => request<ModelProviderUsage>(`/model-providers/${id}/usage`),
  discoverProviderModels: (id: string) => request<{ models: string[]; protocols?: Record<string, ModelProtocol>; provider?: ModelProvider }>(`/model-providers/${id}/discover-models`, json('POST')),
  previewProviderModels: (body: ModelProviderDiscoveryWrite) => request<{ models: string[]; protocols?: Record<string, ModelProtocol> }>('/model-providers/discover-models', json('POST', body)),
  startCodexOAuth: (id: string) => request<CodexDeviceAuthorization>(`/model-providers/${id}/oauth/device/start`, json('POST')),
  pollCodexOAuth: (id: string) => request<CodexOAuthStatus>(`/model-providers/${id}/oauth/device/poll`, json('POST')),
  codexOAuthStatus: (id: string) => request<CodexOAuthStatus>(`/model-providers/${id}/oauth/status`),
  disconnectCodexOAuth: (id: string) => request<ModelProvider>(`/model-providers/${id}/oauth`, json('DELETE')),
  flows: () => request<FlowDefinition[]>('/flows'),
  flow: (id: string) => request<FlowDefinition>(`/flows/${id}`),
  createFlow: (body: FlowWrite) => request<FlowDefinition>('/flows', json('POST', body)),
  updateFlow: (id: string, body: FlowWrite) => request<FlowDefinition>(`/flows/${id}`, json('PUT', body)),
  validateFlow: (id: string) => request<{ valid: boolean; errors: unknown[] }>(`/flows/${id}/validate`, json('POST')),
  deleteFlow: (id: string) => request<void>(`/flows/${id}`, json('DELETE')),

  runFlow: (flowId: string, body: { name?: string; environment_version_id: string }) =>
    request<FlowRun>(`/flows/${flowId}/runs`, json('POST', body)),
  runs: () => request<FlowRunSummary[]>('/flow-runs'),
  flowRunSchedules: () => request<FlowRunSchedule[]>('/flow-run-schedules'),
  flowRunScheduleOccurrences: (id: string, page: number, pageSize = 10) => request<FlowRunScheduleOccurrencePage>(`/flow-run-schedules/${encodeURIComponent(id)}/occurrences?page=${page}&page_size=${pageSize}`),
  flowRunScheduleTemplates: () => request<FlowRunScheduleTemplate[]>('/flow-run-schedule-templates'),
  createFlowRunSchedule: (body: FlowRunScheduleWrite) => request<FlowRunSchedule>('/flow-run-schedules', json('POST', body)),
  setFlowRunScheduleState: (id: string, expected_row_version: number, status: 'ACTIVE' | 'PAUSED') =>
    request<FlowRunSchedule>(`/flow-run-schedules/${encodeURIComponent(id)}/state`, json('PUT', { expected_row_version, status })),
  triggerFlowRunSchedule: (id: string) => request<FlowRunSchedule>(`/flow-run-schedules/${encodeURIComponent(id)}/trigger`, json('POST')),
  deleteFlowRunSchedule: (id: string) => request<void>(`/flow-run-schedules/${encodeURIComponent(id)}`, json('DELETE')),
  flowRun: (id: string) => request<FlowRun>(`/flow-runs/${id}`),
  recordDirectory: (runId: string, kind: 'ALL' | 'MANUAL' | 'AUTOMATIC', cursor: string | null, signal?: AbortSignal, search = '') => {
    const query = new URLSearchParams({ kind, limit: '30' });
    if (cursor) query.set('cursor', cursor);
    if (search.trim()) query.set('q', search.trim());
    return request<import('../types').FlowRunDirectoryPage>(`/flow-runs/${encodeURIComponent(runId)}/records?${query}`, { signal });
  },
  stepwiseRecords: (runId: string) => request<FlowRunStepwiseRecord[]>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-runs`),
  stepwiseRecord: (runId: string, recordId: string) => request<FlowRunStepwiseRecord>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-runs/${encodeURIComponent(recordId)}`),
  stepwiseTemplateReadiness: (runId: string) => request<import('../types').StepwiseTemplateReadiness>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-template-readiness`),
  createStepwiseRecord: (runId: string, body: FlowRunStepwiseRecordWrite) => request<FlowRunStepwiseRecord>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-runs`, json('POST', body)),
  copyStepwiseRecord: (runId: string, recordId: string, name: string) => request<FlowRunStepwiseRecord>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-runs/${encodeURIComponent(recordId)}/copy`, json('POST', { name })),
  exportStepwiseRecordConfigs: (runId: string, recordIds: string[]) =>
    request<StepwiseRecordConfigDocument>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-runs/config-exports`, json('POST', { record_ids: recordIds })),
  importStepwiseRecordConfigs: (runId: string, document: StepwiseRecordConfigDocument) =>
    request<FlowRunStepwiseRecord[]>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-runs/config-imports`, json('POST', document)),
  deleteStepwiseRecord: (runId: string, recordId: string) => request<void>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-runs/${encodeURIComponent(recordId)}`, json('DELETE')),
  saveStepwiseNodeDraft: (runId: string, nodeKey: string, body: { expected_row_version: number; startup_mode: 'PROMPT'; startup_prompt?: string; artifact_ids: Record<string, string>; input_urls: Record<string, string>; gates: GatePolicy[]; agent_preset: import('../types').AgentPreset }) =>
    request<StepwiseNodeDraft>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-node-drafts/${encodeURIComponent(nodeKey)}`, json('PUT', { ...body, agent_preset: writableAgentPreset(body.agent_preset), gates: writableGates(body.gates) })),
  saveStepwiseRuntimePorts: (runId: string, body: StepwiseRuntimePortsWrite) =>
    request<FlowRunStepwiseRecord>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-runtime-ports`, json('PUT', body)),
  startStepwiseNodeDraft: (runId: string, nodeKey: string, expected_row_version: number) =>
    request<NodeAttempt>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-node-drafts/${encodeURIComponent(nodeKey)}/start`, json('POST', { expected_row_version }, true)),
  reactivateStepwiseNodeForRerun: (runId: string, nodeKey: string, node_run_id: string) =>
    request<StepwiseNodeDraft>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-node-drafts/${encodeURIComponent(nodeKey)}/rerun-edit`, json('POST', { node_run_id })),
  cancelStepwiseNodeRerunEdit: (runId: string, nodeKey: string) =>
    request<FlowRunStepwiseRecord>(`/flow-runs/${encodeURIComponent(runId)}/stepwise-node-drafts/${encodeURIComponent(nodeKey)}/rerun-edit`, json('DELETE')),
  automaticRecords: async (runId: string) =>
    (await request<AutomaticRunResponse[]>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs`)).map(automaticRecord),
  automaticRecordSummaries: (runId: string) =>
    request<FlowRunAutomaticRecordSummary[]>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/summaries`),
  automaticRecord: async (runId: string, recordId: string) =>
    automaticRecord(await request<AutomaticRunResponse>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/${encodeURIComponent(recordId)}`)),
  automaticRecordArtifacts: (runId: string, recordId: string, page: number, attemptId?: string, artifactIds: string[] = []) => {
    const query = new URLSearchParams({ page: String(page), page_size: '20' });
    if (attemptId) query.set('attempt_id', attemptId);
    for (const artifactId of artifactIds) query.append('artifact_ids', artifactId);
    return request<ArtifactVersionPage>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/${encodeURIComponent(recordId)}/artifacts?${query}`);
  },
  automaticRecordArtifactAudit: (runId: string, recordId: string, page: number) =>
    request<RuntimeArtifactAuditPage>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/${encodeURIComponent(recordId)}/artifact-audit?page=${page}&page_size=20`),
  createAutomaticRecord: async (runId: string, body: FlowRunAutomaticRecordWrite) =>
    automaticRecord(await request<AutomaticRunResponse>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs`, json('POST', body))),
  updateAutomaticRecord: async (runId: string, recordId: string, body: FlowRunAutomaticRecordUpdate) =>
    automaticRecord(await request<AutomaticRunResponse>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/${encodeURIComponent(recordId)}`, json('PUT', {
      ...body,
      node_plans: automaticNodePlansWrite(body.node_plans),
    }))),
  copyAutomaticRecord: async (runId: string, recordId: string, name: string) =>
    automaticRecord(await request<AutomaticRunResponse>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/${encodeURIComponent(recordId)}/copy`, json('POST', { name }))),
  exportAutomaticRecordConfigs: (runId: string, recordIds: string[]) =>
    request<AutomaticRecordConfigDocument>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/config-exports`, json('POST', { record_ids: recordIds })),
  importAutomaticRecordConfigs: async (runId: string, document: AutomaticRecordConfigDocument) =>
    (await request<AutomaticRunResponse[]>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/config-imports`, json('POST', document))).map(automaticRecord),
  startAutomaticRecord: async (runId: string, recordId: string, expected_row_version: number) =>
    automaticRecord(await request<AutomaticRunResponse>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/${encodeURIComponent(recordId)}/start`, json('POST', { expected_row_version }, true))),
  upgradeAutomaticRecordLegacyPlan: async (runId: string, recordId: string, expected_row_version: number) =>
    automaticRecord(await request<AutomaticRunResponse>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/${encodeURIComponent(recordId)}/upgrade-legacy-plan`, json('POST', { expected_row_version }, true))),
  deleteAutomaticRecord: (runId: string, recordId: string) =>
    request<void>(`/flow-runs/${encodeURIComponent(runId)}/automatic-runs/${encodeURIComponent(recordId)}`, json('DELETE')),
  deleteRun: (id: string) => request<void>(`/flow-runs/${id}`, json('DELETE')),
  nodeRun: (runId: string, nodeRunId: string) => request<NodeRun>(`/flow-runs/${runId}/nodes/${nodeRunId}`),
  deleteNodeRun: (runId: string, nodeRunId: string) =>
    request<void>(`/flow-runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeRunId)}`, json('DELETE')),
  copyNodeRun: (runId: string, nodeRunId: string, name: string, source_version: 'TEMPLATE' | 'RUNTIME' = 'RUNTIME', artifact_mode: 'RULES_ONLY' | 'CANDIDATE_BINDINGS' | 'REUSE_BINDINGS' = 'CANDIDATE_BINDINGS') =>
    request<NodeRun>(`/flow-runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeRunId)}/copy`, json('POST', { name, source_version, artifact_mode })),
  addArtifact: (runId: string, body: ArtifactInput) => request<ArtifactVersion>(`/flow-runs/${runId}/artifacts`, json('POST', body)),
  addNodeInputArtifact: (runId: string, nodeKey: string, body: ArtifactInput) =>
    request<ArtifactVersion>(`/flow-runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeKey)}/input-artifacts`, json('POST', body)),
  uploadArtifact: async (runId: string, fieldKey: string, displayName: string, file: File): Promise<ArtifactVersion> => {
    const body = new FormData();
    body.append('field_key', fieldKey);
    body.append('display_name', displayName);
    body.append('file', file, file.name);
    let response: Response;
    try { response = await fetch(`${API_BASE}${ROOT}/flow-runs/${encodeURIComponent(runId)}/artifacts/upload`, { method: 'POST', body }); }
    catch { throw new ApiError('无法上传输入文件，请检查网络后重试。', 'NETWORK_ERROR', {}, 0); }
    if (!response.ok) throw await responseError(response);
    return response.json() as Promise<ArtifactVersion>;
  },
  uploadNodeInputArtifact: async (runId: string, nodeKey: string, fieldKey: string, displayName: string, file: File): Promise<ArtifactVersion> => {
    const body = new FormData();
    body.append('field_key', fieldKey);
    body.append('display_name', displayName);
    body.append('file', file, file.name);
    let response: Response;
    try { response = await fetch(`${API_BASE}${ROOT}/flow-runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeKey)}/input-artifacts/upload`, { method: 'POST', body }); }
    catch { throw new ApiError('无法上传节点输入文件，请检查网络后重试。', 'NETWORK_ERROR', {}, 0); }
    if (!response.ok) throw await responseError(response);
    return response.json() as Promise<ArtifactVersion>;
  },
  artifactContent: (artifactId: string) => requestText(`/artifact-versions/${artifactId}/content`),
  activateNode: (runId: string, key: string, artifact_ids: Record<string, string>, gates: GatePolicy[] = [], input_urls: Record<string, string> = {}, startup_mode: 'PROMPT' | 'CHAT' = 'PROMPT', agent_preset?: import('../types').AgentPreset, startup_prompt?: string) =>
    request<NodeRun>(`/flow-runs/${runId}/nodes/${key}/runs`, json('POST', { artifact_ids, gates, input_urls, startup_mode, agent_preset, startup_prompt })),
  confirmStart: (attemptId: string, version: number, startup: { startup_mode: 'SKILL' | 'PROMPT'; capability_key?: string; prompt?: string }) => request<NodeAttempt>(`/node-attempts/${attemptId}/confirm-start`, json('POST', { expected_state_version: version, ...startup }, true)),
  humanInput: (attemptId: string, content: string, version: number) => request<NodeAttempt>(`/node-attempts/${attemptId}/human-input`, json('POST', { content, expected_state_version: version }, true)),
  submitManualOutputs: (attemptId: string, version: number, outputs: Record<string, { artifact_type: 'URL'; uri?: string; artifact_id?: string } | { artifact_type: 'FILE'; path?: string; artifact_id?: string }>, forceAdvance = false) =>
    request<NodeAttempt>(`/node-attempts/${attemptId}/manual-outputs`, json('POST', { expected_state_version: version, outputs, force_advance: forceAdvance }, true)),
  decideRuntimeConfirmation: (batchId: string, accept: boolean, reason: string) =>
    request<RuntimeConfirmationBatch>(`/runtime-confirmation-batches/${batchId}/decision`, json('POST', { accept, reason }, true)),
  acceptAttempt: (attemptId: string, version: number) => request<FlowRun>(`/node-attempts/${attemptId}/accept`, json('POST', { expected_state_version: version }, true)),
  acceptGateRisk: (attemptId: string, version: number, reason: string) => request<FlowRun>(`/node-attempts/${attemptId}/accept-gate-risk`, json('POST', { expected_state_version: version, reason }, true)),
  remediateGateFailure: (attemptId: string, version: number) => request<GateRemediationResult>(`/node-attempts/${attemptId}/remediate-gate-failure`, json('POST', { expected_state_version: version }, true)),
  reconcileRuntimeCompletion: (attemptId: string, version: number) => request<NodeAttempt>(`/node-attempts/${attemptId}/reconcile-runtime-completion`, json('POST', { expected_state_version: version }, true)),
  gateEvaluationEvents: (attemptId: string, evaluationId: string, cursor?: string, historyCursor?: string) => {
    const query = new URLSearchParams();
    if (cursor) query.set('cursor', cursor);
    if (historyCursor) query.set('history_cursor', historyCursor);
    return request<OpenHandsConversationEventBatch>(`/node-attempts/${attemptId}/gate-evaluations/${evaluationId}/conversation/events${query.size ? `?${query}` : ''}`);
  },
  rejectAttempt: (attemptId: string, reason: string, version: number) => request<NodeAttempt>(`/node-attempts/${attemptId}/reject`, json('POST', { reason, copy_input_bindings: true, expected_state_version: version }, true)),
  retryGates: (attemptId: string, version: number) => request<NodeAttempt>(`/node-attempts/${attemptId}/retry-gates`, json('POST', { expected_state_version: version })),
  retryGateWithProvider: (attemptId: string, evaluationId: string, version: number, agent_preset: import('../types').GateAgentPreset, prompt: string, code?: string | null) => request<NodeAttempt>(`/node-attempts/${attemptId}/gate-evaluations/retry-with-provider`, json('POST', { evaluation_id: evaluationId, expected_state_version: version, agent_preset, prompt, code: code || null }, true)),
  cancelAttempt: (attemptId: string, version: number) => request<NodeAttempt>(`/node-attempts/${attemptId}/cancel`, json('POST', { expected_state_version: version }, true)),
  retryRuntimeCancel: (attemptId: string, version: number, mode: 'RECONCILE_PARENT' | 'DELETE_MANAGED_RUNTIME') => request<NodeAttempt>(`/node-attempts/${attemptId}/retry-runtime-cancel`, json('POST', { expected_state_version: version, mode }, true)),
  syncSnapshot: (runId: string, version: number) => request<FlowRun>(`/flow-runs/${runId}/sync-snapshot`, json('POST', { expected_active_version: version }, true)),
  completeRun: (runId: string) => request<FlowRun>(`/flow-runs/${runId}/complete`, json('POST', undefined, true)),
  cancelRun: (runId: string) => request<FlowRun>(`/flow-runs/${runId}/cancel`, json('POST', undefined, true)),
  conversations: (runId: string) => request<FlowRunConversation[]>(`/flow-runs/${runId}/conversations`),
  createConversation: (runId: string, nodeAttemptId: string, title?: string, runtime?: { model_name?: string; reasoning_effort?: string }) =>
    request<FlowRunConversation>(`/flow-runs/${runId}/conversations`, json('POST', { node_attempt_id: nodeAttemptId, title, ...runtime }, true)),
  conversation: (runId: string, conversationId: string) =>
    request<FlowRunConversation>(`/flow-runs/${runId}/conversations/${conversationId}`),
  conversationEvents: (runId: string, conversationId: string, cursor?: string, historyCursor?: string) => {
    const query = new URLSearchParams();
    if (cursor) query.set('cursor', cursor);
    if (historyCursor) query.set('history_cursor', historyCursor);
    return request<OpenHandsConversationEventBatch>(`/flow-runs/${runId}/conversations/${conversationId}/events${query.size ? `?${query}` : ''}`);
  },
  sendConversationQuestion: (runId: string, conversationId: string, content: string, attachments: MessageAttachmentInput[] = [], clientQuestionId = randomId()) =>
    request<{ accepted: boolean }>(`/flow-runs/${runId}/conversations/${conversationId}/questions`, json('POST', {
      client_question_id: clientQuestionId,
      content: [
        ...(content ? [{ type: 'text', text: content }] : []),
        ...attachments.map(item => ({ type: 'attachment', filename: item.filename, mime_type: item.mime_type, content_base64: item.content_base64 })),
      ],
    }, true)),
  stopConversation: (runId: string, conversationId: string) =>
    request<{ accepted: boolean }>(`/flow-runs/${runId}/conversations/${conversationId}/stop`, json('POST', undefined, true)),
  runtimeOverview: (runId: string) => request<FlowRunRuntimeOverview>(`/flow-runs/${runId}/runtime`),
  runtimeResource: (runId: string) => request<FlowRunRuntimeResource>(`/flow-runs/${runId}/runtime/resource`),
  replaceRuntime: (runId: string, generation: number, sessionRowVersion: number) =>
    request<FlowRunRuntimeOverview>(`/flow-runs/${runId}/runtime/replacements`, json('POST', {
      expected_generation: generation, expected_session_row_version: sessionRowVersion,
    }, true)),
  pauseRuntime: (runId: string, generation: number, sessionRowVersion: number) =>
    request<FlowRunRuntimeOverview>(`/flow-runs/${runId}/runtime/pause`, json('POST', {
      expected_generation: generation, expected_session_row_version: sessionRowVersion,
    }, true)),
  resumeRuntime: (runId: string, generation: number, sessionRowVersion: number) =>
    request<FlowRunRuntimeOverview>(`/flow-runs/${runId}/runtime/resume`, json('POST', {
      expected_generation: generation, expected_session_row_version: sessionRowVersion,
    }, true)),
  flowEvents: (runId: string, after = 0) => request<RunEvent[]>(`/flow-runs/${runId}/event-history?after=${after}`),
};

export function environmentTerminalUrl(sessionId: string, rows = 24, columns = 80): string {
  const url = absoluteApiUrl(`/environment-setup-sessions/${encodeURIComponent(sessionId)}/terminal`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('rows', String(rows));
  url.searchParams.set('columns', String(columns));
  return url.toString();
}

export function agentTerminalUrl(runId: string, conversationId: string, rows = 24, columns = 80): string {
  const url = absoluteApiUrl(`/flow-runs/${encodeURIComponent(runId)}/conversations/${encodeURIComponent(conversationId)}/terminal`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('rows', String(rows));
  url.searchParams.set('columns', String(columns));
  return url.toString();
}

export function flowRunTerminalUrl(runId: string, rows = 24, columns = 80): string {
  const url = absoluteApiUrl(`/flow-runs/${encodeURIComponent(runId)}/terminal`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('rows', String(rows));
  url.searchParams.set('columns', String(columns));
  return url.toString();
}

export interface AgentStreamEvent {
  type: 'delta' | 'event' | 'message_complete' | 'stream_reset' | 'stream_closed' | 'durable_cursor' | 'model_retry';
  content?: string;
  item_id?: string;
  event?: OpenHandsConversationEvent;
  seq?: number;
  attempt?: number;
  max_attempts?: number;
  failure_kind?: string;
  final?: boolean;
  model_role?: 'primary' | 'fallback';
}

function modelRetryEvent(event: Partial<AgentStreamEvent>): AgentStreamEvent | undefined {
  const allowedKinds = new Set([
    'timeout', 'connection', 'service_unavailable', 'empty_response', 'rate_limit',
    'auth', 'quota', 'config', 'context_limit', 'content_policy', 'internal', 'unknown',
  ]);
  if (
    event.type !== 'model_retry'
    || !Number.isSafeInteger(event.attempt) || (event.attempt ?? 0) < 1
    || !Number.isSafeInteger(event.max_attempts) || (event.max_attempts ?? 0) < (event.attempt ?? 0)
    || (event.max_attempts ?? 0) > 5
    || typeof event.failure_kind !== 'string' || !allowedKinds.has(event.failure_kind)
    || typeof event.final !== 'boolean'
    || (event.model_role !== 'primary' && event.model_role !== 'fallback')
  ) return undefined;
  return {
    type: 'model_retry', attempt: event.attempt, max_attempts: event.max_attempts,
    failure_kind: event.failure_kind, final: event.final, model_role: event.model_role,
  };
}

export function agentStreamUrl(runId: string, conversationId: string, afterSeq?: number): string {
  const url = absoluteApiUrl(`/flow-runs/${encodeURIComponent(runId)}/conversations/${encodeURIComponent(conversationId)}/stream`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  if (afterSeq !== undefined) url.searchParams.set('after_seq', String(afterSeq));
  return url.toString();
}

export function subscribeToConversationStream(
  runId: string,
  conversationId: string,
  onEvent: (event: AgentStreamEvent) => void,
  onStatus?: (status: 'connecting' | 'live' | 'recovering' | 'disabled') => void,
): () => void {
  let disposed = false;
  let socket: WebSocket | undefined;
  let reconnectTimer: number | undefined;
  let reconnectAttempt = 0;
  let afterSeq: number | undefined;

  const connect = () => {
    if (disposed) return;
    onStatus?.(reconnectAttempt ? 'recovering' : 'connecting');
    socket = new WebSocket(agentStreamUrl(runId, conversationId, afterSeq));
    socket.onopen = () => { reconnectAttempt = 0; onStatus?.('live'); };
    socket.onmessage = message => {
      try {
        const event = JSON.parse(String(message.data)) as Partial<AgentStreamEvent>;
        if (event.type === 'delta' && typeof event.content === 'string') {
          onEvent({ type: 'delta', content: event.content, item_id: event.item_id });
        } else if (event.type === 'event' && event.event && typeof event.event.id === 'string') {
          onEvent({ type: 'event', event: event.event });
        } else if (event.type === 'durable_cursor' && Number.isSafeInteger(event.seq) && (event.seq ?? -1) >= 0) {
          const seq = event.seq as number;
          afterSeq = afterSeq === undefined ? seq : Math.max(afterSeq, seq);
          onEvent({ type: 'durable_cursor', seq: afterSeq });
        } else if (event.type === 'message_complete') {
          onEvent({ type: 'message_complete' });
        } else {
          const retryEvent = modelRetryEvent(event);
          if (retryEvent) onEvent(retryEvent);
          if ((event.type === 'stream_reset' || event.type === 'stream_closed')
            && typeof event.item_id === 'string') {
            onEvent({ type: event.type, item_id: event.item_id });
          }
        }
      } catch {
        // A malformed transient frame must not disrupt durable message polling.
      }
    };
    socket.onclose = event => {
      socket = undefined;
      if (event.code === 4401) { notifyAuthenticationRequired(); onStatus?.('disabled'); return; }
      if (disposed || event.code === 4409) { onStatus?.('disabled'); return; }
      onStatus?.('recovering');
      const delay = Math.min(500 * (2 ** reconnectAttempt), 5000);
      reconnectAttempt += 1;
      reconnectTimer = window.setTimeout(connect, delay);
    };
  };

  connect();
  return () => {
    disposed = true;
    if (reconnectTimer !== undefined) window.clearTimeout(reconnectTimer);
    socket?.close(1000, 'Conversation changed');
    onStatus?.('disabled');
  };
}

export function agentWorkspaceTerminalUrl(workspaceId: string, rows = 24, columns = 80, options: { terminalInstanceId: string; bindingId?: string; workDirectoryId?: string }): string {
  const url = absoluteApiUrl(`/agent-workspaces/${encodeURIComponent(workspaceId)}/terminal`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('rows', String(rows));
  url.searchParams.set('columns', String(columns));
  url.searchParams.set('terminal_instance_id', options.terminalInstanceId);
  if (options.bindingId) url.searchParams.set('binding_id', options.bindingId);
  if (options.workDirectoryId) url.searchParams.set('work_directory_id', options.workDirectoryId);
  return url.toString();
}

export function agentWorkspaceFileUrl(workspaceId: string, path: string, options: { bindingId?: string; workDirectoryId?: string; draftAttachmentOwnerId?: string; includeHidden?: boolean; download?: boolean } = {}): string {
  const url = absoluteApiUrl(`/agent-workspaces/${encodeURIComponent(workspaceId)}/workspace/file`);
  url.searchParams.set('path', path);
  if (options.bindingId) url.searchParams.set('binding_id', options.bindingId);
  if (options.workDirectoryId) url.searchParams.set('work_directory_id', options.workDirectoryId);
  if (options.draftAttachmentOwnerId) url.searchParams.set('draft_attachment_owner_id', options.draftAttachmentOwnerId);
  if (options.includeHidden) url.searchParams.set('include_hidden', 'true');
  if (options.download ?? true) url.searchParams.set('download', 'true');
  return url.toString();
}

export function agentWorkspaceFileViewerUrl(workspaceId: string, path: string, options: { bindingId?: string; workDirectoryId?: string; draftAttachmentOwnerId?: string } = {}): string {
  const url = new URL(`${deploymentBasePath}/workspace-files/view`, window.location.origin);
  url.searchParams.set('workspace_id', workspaceId);
  url.searchParams.set('path', path);
  if (options.bindingId) url.searchParams.set('binding_id', options.bindingId);
  if (options.workDirectoryId) url.searchParams.set('work_directory_id', options.workDirectoryId);
  if (options.draftAttachmentOwnerId) url.searchParams.set('draft_attachment_owner_id', options.draftAttachmentOwnerId);
  return url.toString();
}

export function agentWorkspaceBrowserUrl(workspaceId: string, target: string, options: { bindingId?: string; workDirectoryId?: string } = {}): string {
  const parsed = new URL(target);
  const port = parsed.port || (parsed.protocol === 'https:' ? '443' : '80');
  const url = absoluteApiUrl(`/agent-workspaces/${encodeURIComponent(workspaceId)}/browser/${parsed.protocol.slice(0, -1)}/${port}${parsed.pathname}`);
  url.search = parsed.search;
  if (options.bindingId) url.searchParams.set('binding_id', options.bindingId);
  if (options.workDirectoryId) url.searchParams.set('work_directory_id', options.workDirectoryId);
  url.searchParams.set('deployment_base_path', deploymentBasePath);
  return url.toString();
}

export function agentWorkspaceStreamUrl(workspaceId: string, bindingId: string, afterSeq?: number): string {
  const url = absoluteApiUrl(`/agent-workspaces/${encodeURIComponent(workspaceId)}/conversations/${encodeURIComponent(bindingId)}/stream`);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  if (afterSeq !== undefined) url.searchParams.set('after_seq', String(afterSeq));
  return url.toString();
}

export function subscribeToAgentWorkspaceStream(
  workspaceId: string,
  bindingId: string,
  onEvent: (event: AgentStreamEvent) => void,
  onStatus?: (status: 'connecting' | 'live' | 'recovering' | 'disabled') => void,
): () => void {
  return subscribeToSessionStream(afterSeq => agentWorkspaceStreamUrl(workspaceId, bindingId, afterSeq), onEvent, onStatus);
}

export function childSessionFileUrl(parentId: string, childId: string, path: string): string {
  const url = absoluteApiUrl(`${childSessionBase(parentId, childId)}/file`);
  url.searchParams.set('path', path);
  return url.toString();
}

function childSessionBase(parentId: string, childId: string) {
  return `/agent-session-children/${encodeURIComponent(parentId)}/${encodeURIComponent(childId)}`;
}

export function subscribeToChildSessionStream(
  parentId: string, childId: string,
  onEvent: (event: AgentStreamEvent) => void,
  onStatus?: (status: 'connecting' | 'live' | 'recovering' | 'disabled') => void,
): () => void {
  return subscribeToSessionStream(afterSeq => {
    const url = absoluteApiUrl(`${childSessionBase(parentId, childId)}/stream`);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    if (afterSeq !== undefined) url.searchParams.set('after_seq', String(afterSeq));
    return url.toString();
  }, onEvent, onStatus);
}

function subscribeToSessionStream(
  streamUrl: (afterSeq?: number) => string,
  onEvent: (event: AgentStreamEvent) => void,
  onStatus?: (status: 'connecting' | 'live' | 'recovering' | 'disabled') => void,
): () => void {
  let disposed = false;
  let socket: WebSocket | undefined;
  let reconnectTimer: number | undefined;
  let reconnectAttempt = 0;
  let afterSeq: number | undefined;
  const reconnectDelays = [1000, 2000, 5000, 10_000, 30_000];

  const connect = () => {
    if (disposed) return;
    onStatus?.(reconnectAttempt ? 'recovering' : 'connecting');
    socket = new WebSocket(streamUrl(afterSeq));
    socket.onopen = () => { reconnectAttempt = 0; onStatus?.('live'); };
    socket.onmessage = message => {
      try {
        const event = JSON.parse(String(message.data)) as Partial<AgentStreamEvent>;
        if (event.type === 'delta' && typeof event.content === 'string') onEvent({ type: 'delta', content: event.content, item_id: event.item_id });
        else if (event.type === 'event' && event.event && typeof event.event.id === 'string') onEvent({ type: 'event', event: event.event });
        else if (event.type === 'durable_cursor' && Number.isSafeInteger(event.seq) && (event.seq ?? -1) >= 0) {
          const seq = event.seq as number;
          afterSeq = afterSeq === undefined ? seq : Math.max(afterSeq, seq);
          onEvent({ type: 'durable_cursor', seq: afterSeq });
        }
        else if (event.type === 'message_complete') onEvent({ type: 'message_complete' });
        else {
          const retryEvent = modelRetryEvent(event);
          if (retryEvent) onEvent(retryEvent);
          if ((event.type === 'stream_reset' || event.type === 'stream_closed') && typeof event.item_id === 'string') onEvent({ type: event.type, item_id: event.item_id });
        }
      } catch {
        // The REST event source is authoritative; ignore an invalid live frame.
      }
    };
    socket.onclose = event => {
      socket = undefined;
      if (event.code === 4401) { notifyAuthenticationRequired(); onStatus?.('disabled'); return; }
      if (disposed || event.code === 4409) { onStatus?.('disabled'); return; }
      onStatus?.('recovering');
      const delay = reconnectDelays[Math.min(reconnectAttempt, reconnectDelays.length - 1)];
      reconnectAttempt += 1;
      reconnectTimer = window.setTimeout(connect, delay);
    };
  };
  connect();
  return () => {
    disposed = true;
    if (reconnectTimer !== undefined) window.clearTimeout(reconnectTimer);
    socket?.close(1000, 'Conversation changed');
    onStatus?.('disabled');
  };
}

function nodeSessionBase(flowRunId: string, attemptId: string): string {
  return `/flow-runs/${encodeURIComponent(flowRunId)}/node-attempts/${encodeURIComponent(attemptId)}/agent-sessions`;
}

export const nodeSessionApi = {
  host: (flowRunId: string, attemptId: string, signal?: AbortSignal) => request<import('../types').AgentSessionHostDetails>(`${nodeSessionBase(flowRunId, attemptId)}/host`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  runtime: (flowRunId: string, attemptId: string) => request<import('../types').AgentSessionRuntime>(`${nodeSessionBase(flowRunId, attemptId)}/runtime`),
  conversations: (flowRunId: string, attemptId: string, cursor?: string, limit = 3, workDirectoryId?: string) => {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) query.set('cursor', cursor);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').AgentConversationPage>(`${nodeSessionBase(flowRunId, attemptId)}?${query}`);
  },
  activity: (flowRunId: string, attemptId: string, activeBindingId?: string, activeChildId?: string) => {
    const params = new URLSearchParams();
    if (activeBindingId) params.set('active_binding_id', activeBindingId);
    if (activeChildId) params.set('active_child_id', activeChildId);
    const query = params.size ? `?${params}` : '';
    return request<import('../types').AgentConversationActivity>(`${nodeSessionBase(flowRunId, attemptId)}/activity${query}`);
  },
  create: (flowRunId: string, attemptId: string, title: string | undefined, model_provider_id: string, model_name: string, reasoning_effort: string | null, idempotencyKey = randomId(), work_directory_id?: string) =>
    request<import('../types').AgentConversation>(nodeSessionBase(flowRunId, attemptId), json('POST', { title, model_provider_id, model_name, reasoning_effort, work_directory_id }, idempotencyKey)),
  bootstrap: async (flowRunId: string, attemptId: string, content: string, model_provider_id: string, model_name: string, reasoning_effort: string | null, attachments: AgentAttachment[] = [], references: AgentConversationReference[] = [], workspace_references: AgentWorkspaceReference[] = [], work_directory_id?: string, idempotencyKey = randomId(), annotations: AgentConversationAnnotation[] = [], goal_objective?: string) =>
    request<{ conversation: import('../types').AgentConversation; accepted: boolean; cursor?: string | null; event_id?: string | null }>(`${nodeSessionBase(flowRunId, attemptId)}/bootstrap`, json('POST', { conversation_id: idempotencyKey, content, attachments: await messageAttachmentReferences(attachments, path => nodeSessionApi.file(flowRunId, attemptId, path, undefined, work_directory_id, idempotencyKey, false, false, 0, true)), references: conversationReferencePayload(references), workspace_references: workspaceReferencePayload(workspace_references), model_provider_id, model_name, reasoning_effort, work_directory_id, annotations, goal_objective }, idempotencyKey)),
  get: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<import('../types').AgentConversation>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}`),
  update: (flowRunId: string, attemptId: string, bindingId: string, title: string) =>
    request<import('../types').AgentConversation>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}`, json('PATCH', { title })),
  setPinned: (flowRunId: string, attemptId: string, bindingId: string, pinned: boolean) =>
    request<import('../types').AgentConversation>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/pinned`, json('PUT', { pinned })),
  setUnread: (flowRunId: string, attemptId: string, bindingId: string, unread: boolean, unread_origin?: 'MANUAL' | 'SYSTEM') =>
    request<import('../types').AgentConversation>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/unread`, json('PUT', { unread, unread_origin })),
  events: (flowRunId: string, attemptId: string, bindingId: string, cursor?: string, historyCursor?: string, diagnosticTrigger?: string, signal?: AbortSignal) => {
    const query = new URLSearchParams();
    if (cursor) query.set('cursor', cursor);
    if (historyCursor) query.set('history_cursor', historyCursor);
    if (diagnosticTrigger) query.set('diagnostic_trigger', diagnosticTrigger);
    return request<import('../types').OpenHandsConversationEventBatch>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/events${query.size ? `?${query}` : ''}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS });
  },
  messageIndex: (flowRunId: string, attemptId: string, bindingId: string, historyCursor: string, signal?: AbortSignal) =>
    request<import('../types').AgentConversationMessageIndex>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/message-index?history_cursor=${encodeURIComponent(historyCursor)}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  hydration: (flowRunId: string, attemptId: string, bindingId: string, signal?: AbortSignal, cursor?: string) =>
    request<import('../types').AgentConversationHydration>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/hydration${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`, { signal, timeoutMs: INTERACTIVE_REQUEST_TIMEOUT_MS }),
  head: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<AgentConversationHead>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/head`),
  inputReadiness: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<AgentConversationInputReadiness>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/input-readiness`),
  context: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<import('../types').AgentConversationContext>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/context`),
  credentialSync: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<import('../types').AgentConversationCredentialSyncState>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/credential-sync`),
  synchronizeCredentials: (flowRunId: string, attemptId: string, bindingId: string, credential_ids: string[]) =>
    request<import('../types').AgentConversationCredentialSyncState>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/credential-sync`, json('POST', { credential_ids })),
  switchModel: (flowRunId: string, attemptId: string, bindingId: string, model_provider_id: string, model_name: string, reasoning_effort: string | null) =>
    request<{ model_provider_id: string; model_name?: string | null; reasoning_effort?: string | null }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/model`, json('POST', { model_provider_id, model_name, reasoning_effort })),
  remove: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<import('../types').AgentConversationDeleteResult>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}`, json('DELETE', undefined, true)),
  cancelMessageSubmission: (flowRunId: string, attemptId: string, bindingId: string, submissionId: string) =>
    request<{ cancelled: boolean }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/messages/${encodeURIComponent(submissionId)}/cancel`, json('POST', {})),
  messageSubmissionStatus: (flowRunId: string, attemptId: string, bindingId: string, submissionId: string) =>
    request<{ submission_id: string; phase: 'PREPARING' | 'DISPATCHING' | 'DELIVERED' | 'FAILED' | 'AMBIGUOUS' | 'CANCELLED'; event_id: string | null }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/messages/${encodeURIComponent(submissionId)}`),
  message: async (flowRunId: string, attemptId: string, bindingId: string, content: string, attachments: AgentAttachment[] = [], references: AgentConversationReference[] = [], workspace_references: AgentWorkspaceReference[] = [], idempotencyKey = randomId(), annotations: AgentConversationAnnotation[] = [], answered_question?: string) =>
    request<{ accepted: boolean; cursor?: string | null; event_id?: string | null; compacted?: boolean; queued_during_turn?: boolean }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/messages`, json('POST', { content, attachments: await messageAttachmentReferences(attachments, path => nodeSessionApi.file(flowRunId, attemptId, path, bindingId, undefined, undefined, false, false, 0, true)), references: conversationReferencePayload(references), workspace_references: workspaceReferencePayload(workspace_references), annotations, ...(answered_question ? { answered_question } : {}) }, idempotencyKey)),
  pendingConfirmation: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<import('../types').AgentPendingConfirmation>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/pending-confirmation`),
  decideConfirmation: (flowRunId: string, attemptId: string, bindingId: string, expected_pending_digest: string, accept: boolean, reason: string) =>
    request<{ accepted: boolean; cursor?: string | null }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/pending-confirmation/decision`, json('POST', { expected_pending_digest, accept, reason })),
  uploadAttachment: (flowRunId: string, attemptId: string, bindingId: string, file: File, onProgress?: UploadProgressHandler): Promise<AgentAttachment> =>
    uploadFormData(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/attachments/uploads`, `${nodeSessionBase(flowRunId, attemptId)}/attachments/uploads`, file, { filename: file.name, mime_type: file.type, total_size: file.size }, onProgress, bindingId),
  uploadDraftAttachment: (flowRunId: string, attemptId: string, file: File, _workDirectoryId?: string, conversationId?: string, onProgress?: UploadProgressHandler): Promise<AgentAttachment> =>
    uploadFormData(`${nodeSessionBase(flowRunId, attemptId)}/attachments/uploads`, `${nodeSessionBase(flowRunId, attemptId)}/attachments/uploads`, file, { filename: file.name, mime_type: file.type, total_size: file.size, conversation_id: conversationId }, onProgress),
  deletePendingAttachment: (flowRunId: string, attemptId: string, bindingId: string, path: string) =>
    request<void>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/attachments?${new URLSearchParams({ path })}`, json('DELETE', undefined, true)),
  deleteDraftAttachments: (flowRunId: string, attemptId: string, conversationId: string, path?: string) => {
    const query = new URLSearchParams();
    if (path) query.set('path', path);
    return request<void>(`${nodeSessionBase(flowRunId, attemptId)}/draft-attachments/${encodeURIComponent(conversationId)}${query.size ? `?${query}` : ''}`, json('DELETE', undefined, true));
  },
  condense: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<{ accepted: boolean; task_id?: string | null }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/condense`, json('POST', undefined, true)),
  controlGoal: (flowRunId: string, attemptId: string, bindingId: string, action: 'START' | 'STOP' | 'RESUME', objective?: string, max_iterations?: number) =>
    request<{ accepted: boolean }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/goal`, json('POST', { action, ...(action === 'START' ? { objective, max_iterations } : {}) })),
  interrupt: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<{ accepted: boolean }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/interrupt`, json('POST')),
  resume: (flowRunId: string, attemptId: string, bindingId: string) =>
    request<{ accepted: boolean; cursor?: string | null }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/resume`, json('POST')),
  fork: (flowRunId: string, attemptId: string, bindingId: string, event_id: string) =>
    request<import('../types').AgentConversation>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/fork`, json('POST', { event_id }, true)),
  migrate: (flowRunId: string, attemptId: string, bindingId: string, model_provider_id: string, model_name?: string | null, reasoning_effort?: string | null) =>
    request<import('../types').AgentConversation>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/streaming-migration`, json('POST', { model_provider_id, model_name, reasoning_effort }, true)),
  rerun: async (flowRunId: string, attemptId: string, bindingId: string, eventId: string, content: string, attachments: AgentAttachment[] = [], references: AgentConversationReference[] = [], workspace_references: AgentWorkspaceReference[] = [], annotations: AgentConversationAnnotation[] = []) =>
    request<{ accepted: boolean; cursor?: string | null; event_id?: string | null }>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/messages/${encodeURIComponent(eventId)}/rerun`, json('POST', { content, attachments: await messageAttachmentReferences(attachments, path => nodeSessionApi.file(flowRunId, attemptId, path, bindingId, undefined, undefined, false, false, 0, true)), references: conversationReferencePayload(references), workspace_references: workspaceReferencePayload(workspace_references), annotations })),
  mcpReadiness: (flowRunId: string, attemptId: string, capabilityVersionId: string) => request<import('../types').AgentSessionMcpReadiness>(`${nodeSessionBase(flowRunId, attemptId)}/capabilities/${encodeURIComponent(capabilityVersionId)}/mcp-readiness`, json('POST')),
  addCapability: (flowRunId: string, attemptId: string, bindingId: string, capability_version_id: string) => request<import('../types').AgentConversation>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/capabilities`, json('POST', { capability_version_id })),
  registerCapabilities: (flowRunId: string, attemptId: string, bindingId: string, capability_version_ids: string[]) => request<import('../types').AgentConversationCapabilityRegistration>(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/capabilities/batch`, json('POST', { capability_version_ids })),
  workDirectories: (flowRunId: string, attemptId: string) =>
    request<import('../types').AgentSessionWorkDirectoryList>(`${nodeSessionBase(flowRunId, attemptId)}/work-directories`),
  createWorkDirectory: (flowRunId: string, attemptId: string, display_name: string, selected_paths: string[]) =>
    request<import('../types').AgentSessionWorkDirectory>(`${nodeSessionBase(flowRunId, attemptId)}/work-directories`, json('POST', { display_name, selected_paths })),
  workspace: (flowRunId: string, attemptId: string, bindingId?: string, workDirectoryId?: string, fullIndex = false) => {
    const query = new URLSearchParams();
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    if (fullIndex) query.set('full_index', 'true');
    return request<import('../types').AgentSessionWorkspaceDetails>(`${nodeSessionBase(flowRunId, attemptId)}/workspace${query.size ? `?${query}` : ''}`);
  },
  workspaceDirectory: (flowRunId: string, attemptId: string, bindingId?: string, workDirectoryId?: string, parentPath?: string, cursor?: string, includeHidden = false) => {
    const query = new URLSearchParams();
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    if (parentPath) query.set('parent_path', parentPath);
    if (cursor) query.set('cursor', cursor);
    if (includeHidden) query.set('include_hidden', 'true');
    return request<import('../types').AgentSessionWorkspaceDirectory>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/directory${query.size ? `?${query}` : ''}`);
  },
  gitRepositories: (flowRunId: string, attemptId: string, bindingId?: string, workDirectoryId?: string) => {
    const query = new URLSearchParams();
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').AgentSessionWorkspaceGitRepositories>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/repositories${query.size ? `?${query}` : ''}`);
  },
  syncGitRepository: async (flowRunId: string, attemptId: string, repositoryPath: string, bindingId?: string, workDirectoryId?: string) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    await request<void>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/sync?${query}`, json('POST'));
  },
  gitBranches: (flowRunId: string, attemptId: string, repositoryPath: string, bindingId?: string, workDirectoryId?: string) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').WorkspaceGitBranches>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/branches?${query}`);
  },
  switchGitBranch: (flowRunId: string, attemptId: string, repositoryPath: string, body: import('../types').WorkspaceGitSwitchWrite, bindingId?: string, workDirectoryId?: string) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').WorkspaceGitRepository>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/switch?${query}`, json('POST', body));
  },
  gitLog: (flowRunId: string, attemptId: string, repositoryPath: string, bindingId?: string, workDirectoryId?: string) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').WorkspaceGitLog>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/log?${query}`);
  },
  gitChanges: (flowRunId: string, attemptId: string, repositoryPath: string, bindingId?: string, workDirectoryId?: string) => {
    const query = new URLSearchParams({ repository_path: repositoryPath });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').WorkspaceGitChanges>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/changes?${query}`);
  },
  gitWorkingDiff: (flowRunId: string, attemptId: string, repositoryPath: string, kind: import('../types').WorkspaceGitChangeKind, path: string, bindingId?: string, workDirectoryId?: string) => {
    const query = new URLSearchParams({ repository_path: repositoryPath, kind, path });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').WorkspaceGitFileDiff>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/working-diff?${query}`);
  },
  gitCommit: (flowRunId: string, attemptId: string, repositoryPath: string, commit: string, bindingId?: string, workDirectoryId?: string) => {
    const query = new URLSearchParams({ repository_path: repositoryPath, commit });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    return request<import('../types').WorkspaceGitCommitDetails>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/commit?${query}`);
  },
  gitDiff: (flowRunId: string, attemptId: string, repositoryPath: string, commit: string, path: string, bindingId?: string, workDirectoryId?: string, cursor?: string, signal?: AbortSignal) => {
    const query = new URLSearchParams({ repository_path: repositoryPath, commit, path });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    if (cursor) query.set('cursor', cursor);
    return request<import('../types').WorkspaceGitFileDiff>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/git/diff?${query}`, { signal });
  },
  deleteWorkspaceFile: (flowRunId: string, attemptId: string, path: string, options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams();
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<void>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/entries${query.size ? `?${query}` : ''}`, json('DELETE', { paths: [path] }));
  },
  createWorkspaceEntry: (flowRunId: string, attemptId: string, parent_path: string, name: string, kind: 'FILE' | 'DIRECTORY', options: { bindingId?: string; workDirectoryId?: string } = {}) => {
    const query = new URLSearchParams();
    if (options.bindingId) query.set('binding_id', options.bindingId);
    if (options.workDirectoryId) query.set('work_directory_id', options.workDirectoryId);
    return request<void>(`${nodeSessionBase(flowRunId, attemptId)}/workspace/entries${query.size ? `?${query}` : ''}`, json('POST', { parent_path, name, kind }));
  },
  file: (flowRunId: string, attemptId: string, path: string, bindingId?: string, workDirectoryId?: string, draftAttachmentOwnerId?: string, download = false, preview = false, offset = 0, includeHidden = false) => {
    const query = new URLSearchParams({ path });
    if (bindingId) query.set('binding_id', bindingId);
    if (workDirectoryId) query.set('work_directory_id', workDirectoryId);
    if (draftAttachmentOwnerId) query.set('draft_attachment_owner_id', draftAttachmentOwnerId);
    if (includeHidden) query.set('include_hidden', 'true');
    if (download) query.set('download', 'true');
    if (preview) {
      query.set('preview', 'true');
      query.set('offset', String(offset));
    }
    return `${API_BASE}${ROOT}${nodeSessionBase(flowRunId, attemptId)}/workspace/file?${query}`;
  },
  candidateOutputFile: (flowRunId: string, attemptId: string, fieldKey: string, path: string) => {
    const query = new URLSearchParams({ field_key: fieldKey, path });
    return `${API_BASE}${ROOT}${nodeSessionBase(flowRunId, attemptId)}/candidate-output/file?${query}`;
  },
  terminal: (flowRunId: string, attemptId: string, bindingId: string | undefined, rows = 24, columns = 80) => {
    const suffix = bindingId ? `/${encodeURIComponent(bindingId)}/terminal` : '/terminal';
    const url = absoluteApiUrl(`${nodeSessionBase(flowRunId, attemptId)}${suffix}`);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    url.searchParams.set('rows', String(rows));
    url.searchParams.set('columns', String(columns));
    return url.toString();
  },
  stream: (flowRunId: string, attemptId: string, bindingId: string, afterSeq?: number) => {
    const url = absoluteApiUrl(`${nodeSessionBase(flowRunId, attemptId)}/${encodeURIComponent(bindingId)}/stream`);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    if (afterSeq !== undefined) url.searchParams.set('after_seq', String(afterSeq));
    return url.toString();
  },
};

export function subscribeToNodeSessionStream(
  flowRunId: string, attemptId: string, bindingId: string, onEvent: (event: AgentStreamEvent) => void,
  onStatus?: (status: 'connecting' | 'live' | 'recovering' | 'disabled') => void,
): () => void {
  let disposed = false; let socket: WebSocket | undefined; let retry: number | undefined; let attempts = 0; let afterSeq: number | undefined;
  const connect = () => {
    if (disposed) return;
    onStatus?.(attempts ? 'recovering' : 'connecting');
    socket = new WebSocket(nodeSessionApi.stream(flowRunId, attemptId, bindingId, afterSeq));
    socket.onopen = () => { attempts = 0; onStatus?.('live'); };
    socket.onmessage = message => { try {
      const event = JSON.parse(String(message.data)) as Partial<AgentStreamEvent>;
      if (event.type === 'delta' && typeof event.content === 'string') onEvent({ type: 'delta', content: event.content, item_id: event.item_id });
      else if (event.type === 'event' && event.event && typeof event.event.id === 'string') onEvent({ type: 'event', event: event.event });
      else if (event.type === 'durable_cursor' && Number.isSafeInteger(event.seq) && (event.seq ?? -1) >= 0) {
        const seq = event.seq as number;
        afterSeq = afterSeq === undefined ? seq : Math.max(afterSeq, seq);
        onEvent({ type: 'durable_cursor', seq: afterSeq });
      }
      else if (event.type === 'message_complete') onEvent({ type: 'message_complete' });
      else {
        const retryEvent = modelRetryEvent(event);
        if (retryEvent) onEvent(retryEvent);
        if ((event.type === 'stream_reset' || event.type === 'stream_closed') && typeof event.item_id === 'string') onEvent({ type: event.type, item_id: event.item_id });
      }
    } catch { /* REST remains authoritative. */ } };
    socket.onclose = event => { socket = undefined; if (event.code === 4401) { notifyAuthenticationRequired(); onStatus?.('disabled'); return; } if (disposed || event.code === 4409) { onStatus?.('disabled'); return; } onStatus?.('recovering'); retry = window.setTimeout(connect, Math.min(1000 * 2 ** attempts++, 10_000)); };
  };
  connect();
  return () => { disposed = true; if (retry !== undefined) window.clearTimeout(retry); socket?.close(1000, 'Conversation changed'); onStatus?.('disabled'); };
}

export function subscribeToRun(runId: string, onEvent: () => void): () => void {
  const source = new EventSource(`${API_BASE}${ROOT}/flow-runs/${runId}/events`, {
    withCredentials: true,
  });
  source.onmessage = onEvent;
  ['ATTEMPT_CREATED', 'HUMAN_CONFIRM_REQUIRED', 'ARTIFACT_VERSION_CREATED', 'NODE_RUN_ACCEPTED', 'SNAPSHOT_SYNCED', 'FLOW_RUN_COMPLETED'].forEach(type => source.addEventListener(type, onEvent));
  return () => source.close();
}

export function caseMaterialFileUrl(caseId: string, value: string, download = false): string {
  const url = absoluteApiUrl(`/cases/${encodeURIComponent(caseId)}/materials/file`);
  url.searchParams.set('value', value);
  if (download) url.searchParams.set('download', 'true');
  return url.toString();
}

export interface ResponseAgentConfig {
  model_provider_id: string; model_name: string; reasoning_effort: string | null;
  instructions: string; capability_version_ids: string[]; credential_ids: string[];
}
export const responseConfigurationApi = {
  read: (spaceId: string, role: 'triage' | 'handler') => request<{ configuration: Partial<ResponseAgentConfig>; row_version: number }>(`/response-spaces/${encodeURIComponent(spaceId)}/configuration/${role}`),
  save: (spaceId: string, role: 'triage' | 'handler', expected_row_version: number, configuration: ResponseAgentConfig) => request<{ row_version: number }>(`/response-spaces/${encodeURIComponent(spaceId)}/configuration/${role}`, json('PUT', { expected_row_version, configuration })),
};

export const responseEvidenceApi = {
  list: (spaceId: string, issueId: string, afterVersion: number) => request<{
    items: Array<{ id: string; version: number; title: string; change_kind: string; source_event_id: string | null; requires_attention: boolean; attention_version: number | null; detail_json: Record<string, unknown>; created_at: string }>;
    next_after_version: number | null;
  }>(`/response-spaces/${encodeURIComponent(spaceId)}/issues/${encodeURIComponent(issueId)}/evidence?after_version=${afterVersion}`),
};
