/**
 * The browser-only identity of a session host. It deliberately owns only
 * navigation and recovery namespaces; API transport belongs to the gateway
 * and all conversation state remains in AgentSessionWorkbench.
 */
export interface AgentSessionHost {
  /** Stable host adapter identity, never a Runtime/container identity. */
  readonly id: string;
  readonly displayName: string;
  readonly rootPath: string;
  readonly bootstrapRecoveryStorageKey: string;
  /** Current-tab recovery for a new, not-yet-created conversation draft. */
  readonly draftStorageKey: string;
  /** Device-local recovery for queued or unresolved message delivery intent. */
  queuedMessagesStorageKey(hostId: string, bindingId: string): string;
  /** Device-local preference controlling whether queued messages may dispatch. */
  queueModeStorageKey(hostId: string, bindingId: string): string;
  /** Namespace every query and browser-only tool layout by host identity. */
  queryKey(resource: string, ...identifiers: Array<string | undefined>): readonly string[];
  workspaceToolsStorageKey(hostId: string): string;
  conversationPath(bindingId: string): string;
  bindingIdFromPathname(pathname: string): string | undefined;
}

export const agentWorkspaceSessionHost: AgentSessionHost = {
  id: 'agent-workspace',
  displayName: 'Agent 工作区',
  rootPath: '/agent',
  bootstrapRecoveryStorageKey: 'flowweave.agent.bootstrap-recovery.v1',
  draftStorageKey: 'flowweave.agent.conversation-draft.v1',
  queuedMessagesStorageKey: (hostId, bindingId) => `flowweave.agent.message-queue.v1:${hostId}:${bindingId}`,
  queueModeStorageKey: (hostId, bindingId) => `flowweave.agent.queue-mode.v1:${hostId}:${bindingId}`,
  queryKey: (resource, ...identifiers) => [
    'agent-session',
    'agent-workspace',
    resource,
    ...identifiers.filter((value): value is string => Boolean(value)),
  ],
  workspaceToolsStorageKey: hostId => `flowweave:agent-session-tools:agent-workspace:${hostId}`,
  conversationPath: bindingId => `/agent/conversations/${encodeURIComponent(bindingId)}`,
  bindingIdFromPathname: pathname => {
    const match = pathname.match(/^\/agent\/(?:conversations|schedules\/conversations)\/([^/]+)$/);
    return match ? decodeURIComponent(match[1]) : undefined;
  },
};

export const personalAssistantSessionHost: AgentSessionHost = scopedSessionHost(
  'personal-assistant',
  '个人助手',
  '/agent/assistant/conversations',
  'flowweave.personal-assistant',
);

export function responseSpaceSessionHost(spaceId: string): AgentSessionHost {
  return scopedSessionHost(
    `response-space:${spaceId}`,
    '事件中心',
    `/response-spaces/${encodeURIComponent(spaceId)}/conversations`,
    `flowweave.response-space:${spaceId}`,
  );
}

function scopedSessionHost(
  identity: string,
  displayName: string,
  rootPath: string,
  storagePrefix: string,
  storageSuffix = '',
): AgentSessionHost {
  return {
    id: identity,
    displayName,
    rootPath,
    bootstrapRecoveryStorageKey: `${storagePrefix}.bootstrap-recovery.v1${storageSuffix}`,
    draftStorageKey: `${storagePrefix}.conversation-draft.v1${storageSuffix}`,
    queuedMessagesStorageKey: (hostId, bindingId) => `${storagePrefix}.message-queue.v1${storageSuffix}:${hostId}:${bindingId}`,
    queueModeStorageKey: (hostId, bindingId) => `${storagePrefix}.queue-mode.v1${storageSuffix}:${hostId}:${bindingId}`,
    queryKey: (resource, ...identifiers) => [
      'agent-session', identity, resource,
      ...identifiers.filter((value): value is string => Boolean(value)),
    ],
    workspaceToolsStorageKey: hostId => `flowweave:agent-session-tools:${identity}:${hostId}`,
    conversationPath: bindingId => `${rootPath}/${encodeURIComponent(bindingId)}`,
    bindingIdFromPathname: pathname => {
      const expression = new RegExp(`^${rootPath.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}/([^/]+)$`);
      const match = pathname.match(expression);
      return match ? decodeURIComponent(match[1]) : undefined;
    },
  };
}

export function flowNodeSessionHost(
  flowRunId: string,
  nodeRunId: string,
  attemptId: string,
): AgentSessionHost {
  return scopedSessionHost(
    `flow-node:${flowRunId}:${attemptId}`,
    '节点会话',
    `/flow-runs/${encodeURIComponent(flowRunId)}/nodes/${encodeURIComponent(nodeRunId)}/attempts/${encodeURIComponent(attemptId)}/agent-sessions`,
    'flowweave.node-session',
    `:${flowRunId}:${attemptId}`,
  );
}

export function caseSessionHost(caseId: string): AgentSessionHost {
  return scopedSessionHost(
    `case:${caseId}`,
    '事项协调会话',
    `/cases/${encodeURIComponent(caseId)}/conversations`,
    `flowweave.case-session:${caseId}`,
  );
}
