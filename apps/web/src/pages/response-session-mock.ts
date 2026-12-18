import { agentWorkspaceSessionGateway, type AgentSessionApi, type AgentSessionGateway } from '../api/agent-session-gateway';
import { agentWorkspaceSessionHost, type AgentSessionHost } from '../components/agent-session/session-host';
import type { AgentConversation, AgentConversationContext, OpenHandsConversationEvent } from '../types';

/** A local transport adapter; the production workbench remains the sole session UI. */
export function responseSessionMock(spaceId: string, issueId: string, title: string, sessions: string[], selected: string, mode: 'issue' | 'triage' = 'issue') {
  const namespace = `response-preview:${spaceId}:${issueId}`;
  const now = new Date().toISOString();
  const conversations: AgentConversation[] = sessions.map((name, index) => ({
    id: `preview-${index}`, display_title: name, lifecycle: 'ACTIVE', execution_status: 'idle',
    streaming_callback_ready: false, write_available: true, model_name: 'GPT-5.2',
    capabilities: [], created_at: now, updated_at: now,
  }));
  const initialId = conversations.find(c => c.display_title === selected)?.id ?? conversations[0]?.id;
  const events = new Map<string, OpenHandsConversationEvent[]>();
  for (const conversation of conversations) events.set(conversation.id, [
    { id: `${conversation.id}-user`, event_type: 'MESSAGE', payload: { source: 'user', content: mode === 'triage' ? '请读取本空间待分诊批次，判断事件类型，关联已有问题或创建问题记录。' : `请处理问题 ${issueId}，通过任务工具读取问题详情与最新证据。`, parent_id: '__root__', timestamp: now } },
    { id: `${conversation.id}-reply`, event_type: 'MESSAGE', payload: { source: 'agent', content: mode === 'triage' ? '本批事件已分诊：重复告警关联已有问题，普通提示已忽略，新异常已归集到问题库。\n\n本空间只有一个分诊 Agent，后续批次串行处理。当前为前端 Mock，不执行实际工具。' : `已读取问题 ${issueId}：${title}。\n\n关联告警已归并。下一步将核对服务日志与近期变更，再验证修复方案。\n\n当前为前端交互预览，不执行实际工具或代码操作。`, parent_id: `${conversation.id}-user`, final_reply: true, timestamp: now } },
  ]);
  const batch = (id: string) => ({ events: events.get(id) ?? [], next_cursor: events.get(id)?.at(-1)?.id, history_cursor: null, result: { status: 'COMPLETED' } });
  const context: AgentConversationContext = { model_name: 'GPT-5.2', used_tokens: 1840, window_tokens: 128000, usage_current: true };
  const host: AgentSessionHost = {
    ...agentWorkspaceSessionHost, id: namespace, displayName: title, rootPath: '/response-preview',
    bootstrapRecoveryStorageKey: `${namespace}:bootstrap`, draftStorageKey: `${namespace}:draft`,
    queryKey: (resource, ...ids) => [namespace, resource, ...ids.filter((id): id is string => Boolean(id))],
    queuedMessagesStorageKey: (_, id) => `${namespace}:queue:${id}`,
    queueModeStorageKey: (_, id) => `${namespace}:queue-mode:${id}`,
    workspaceToolsStorageKey: () => `${namespace}:tools`,
    bindingIdFromPathname: () => initialId,
    conversationPath: id => `/response-preview/${id}`,
  };
  const implemented: Partial<AgentSessionApi> = {
    defaultHost: async () => ({ id: namespace, display_name: title, desired_state: 'RUNNING', updated_at: now }),
    runtime: async () => ({ state: 'ACTIVE', write_available: true, terminal_available: false, updated_at: now }),
    conversations: async () => ({ items: conversations, next_cursor: null }),
    pinnedConversations: async () => [],
    conversation: async (_, id) => conversations.find(c => c.id === id) ?? conversations[0],
    conversationActivity: async () => ({ running_binding_ids: [] }),
    workDirectories: async () => ({ root: { kind: 'ROOT', display_name: title, working_directory: `/issues/${issueId}/project` }, items: [] }),
    providers: async () => [], capabilities: async () => [], capabilityCollections: async () => [], hostCapabilities: async () => [],
    conversationHydration: async (_, id) => ({ events: batch(id), context, readiness: { ready: true, execution_status: 'idle' } }),
    conversationHead: async (_, id) => ({ cursor: batch(id).next_cursor }),
    conversationEvents: async (_, id) => batch(id),
    conversationContext: async () => context,
    inputReadiness: async () => ({ ready: true, execution_status: 'idle' }),
    pendingConfirmation: async () => ({ pending: false }), pendingQuestion: async () => ({ pending: false }),
    sendMessage: async (_, id, content) => {
      const history = events.get(id)!;
      const eventId = crypto.randomUUID();
      history.push({ id: eventId, event_type: 'MESSAGE', payload: { source: 'user', content, parent_id: history.at(-1)?.id, timestamp: new Date().toISOString() } });
      history.push({ id: crypto.randomUUID(), event_type: 'MESSAGE', payload: { source: 'agent', content: '已记录这条补充信息（Mock）。实际调查和工具执行将在后台接入后启用。', parent_id: eventId, final_reply: true, timestamp: new Date().toISOString() } });
      return { accepted: true, cursor: eventId, event_id: eventId };
    },
    setConversationUnread: async (_, id) => conversations.find(c => c.id === id)!,
  };
  // Unsupported operations fail locally: never fall through to a real workspace API.
  const api = new Proxy(implemented, { get(target, key) { return Reflect.get(target, key) ?? (async () => { throw new Error('此操作尚未接入，当前为响应空间交互预览。'); }); } }) as AgentSessionApi;
  const gateway: AgentSessionGateway = {
    id: namespace, api, features: { ...agentWorkspaceSessionGateway.features, workDirectories: false, modelSelection: false, attachments: false, capabilities: false, draftCapabilitySelection: false, conversationDeletion: false, fork: false, rewrite: false },
    subscribe: () => () => undefined,
    terminalUrl: () => '', browserUrl: () => '', fileUrl: () => '',
  };
  return { host, gateway };
}
