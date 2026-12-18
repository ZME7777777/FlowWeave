import {
  type AgentStreamEvent,
  type UploadProgressHandler,
  agentWorkspaceBrowserUrl,
  agentWorkspaceFileUrl,
  agentWorkspaceTerminalUrl,
  api,
  nodeSessionApi,
  subscribeToNodeSessionStream,
  subscribeToAgentWorkspaceStream,
} from './client';
import type {
  AgentAttachment,
  AgentConversationAnnotation,
  AgentConversation,
  AgentConversationActivity,
  AgentConversationCapabilityRegistration,
  AgentConversationHead,
  AgentConversationHydration,
  AgentConversationPage,
  AgentConversationContext,
  AgentConversationCredentialSyncState,
  AgentConversationInputReadiness,
  AgentConversationReference,
  AgentPendingConfirmation,
  AgentPendingQuestion,
  AgentSessionCapability,
  AgentSessionHostDetails,
  AgentSessionMcpReadiness,
  AgentSessionRuntime,
  AgentWorkspaceReference,
  AgentSessionWorkDirectory,
  AgentSessionWorkDirectoryList,
  AgentSessionWorkspaceDetails,
  AgentSessionWorkspaceDirectory,
  AgentSessionWorkspaceGitRepositories,
  AgentConversationSearch,
  CapabilityAsset,
  CapabilityCollection,
  ModelProvider,
  OpenHandsConversationEventBatch,
  WorkspaceGitChangeKind,
  WorkspaceGitChanges,
  WorkspaceGitCommitDetails,
  WorkspaceGitFileDiff,
  WorkspaceGitLog,
} from '../types';

export type AgentSessionHostId = string;
export type AgentSessionBindingId = string;
export type AgentSessionWorkDirectoryId = string;
export type AgentSessionFileOptions = {
  bindingId?: AgentSessionBindingId;
  workDirectoryId?: AgentSessionWorkDirectoryId;
  /** UUID of an uncreated draft that owns a private attachment. */
  draftAttachmentOwnerId?: string;
  includeHidden?: boolean;
  download?: boolean;
};
export type AgentSessionFilePreview = {
  content: string;
  totalBytes: number;
  nextOffset?: number;
};
export type AgentSessionWorkspaceOptions = Omit<AgentSessionFileOptions, 'download'> & {
  fullIndex?: boolean;
};
export type AgentSessionDirectoryOptions = Omit<AgentSessionFileOptions, 'download'> & {
  parentPath?: string;
  cursor?: string;
  includeHidden?: boolean;
};
export type AgentSessionTerminalOptions = Omit<AgentSessionFileOptions, 'download'> & {
  terminalInstanceId: string;
};
export type AgentSessionBrowserOptions = Omit<AgentSessionFileOptions, 'download'>;
export type AgentMessageSubmissionPhase = 'PREPARING' | 'DISPATCHING' | 'DELIVERED' | 'FAILED' | 'AMBIGUOUS' | 'CANCELLED';
export interface AgentMessageSubmissionStatus { submission_id: string; phase: AgentMessageSubmissionPhase; event_id: string | null }
export type AgentSessionStreamStatus = 'connecting' | 'live' | 'recovering' | 'disabled';

/** Product capabilities deliberately supplied by each session host. */
export interface AgentSessionFeatures {
  readonly workDirectories: boolean;
  readonly capabilities: boolean;
  /** Whether an unbound draft may choose capabilities for its first session. */
  readonly draftCapabilitySelection: boolean;
  readonly attachments: boolean;
  readonly modelSelection: boolean;
  readonly conversationDeletion: boolean;
  readonly fork: boolean;
  readonly rewrite: boolean;
  readonly confirmations: boolean;
  readonly terminalRequiresConversation: boolean;
}

const fullSessionFeatures: AgentSessionFeatures = {
  workDirectories: true, capabilities: true, draftCapabilitySelection: true, attachments: true, modelSelection: true,
  conversationDeletion: true, fork: true, rewrite: true, confirmations: true,
  terminalRequiresConversation: false,
};

/**
 * The complete, host-neutral browser transport contract for the shared
 * session workbench. Host adapters may use different routes, but must return
 * these DTOs and preserve the same OpenHands session semantics.
 */
export interface AgentSessionApi {
  readonly defaultHost: (signal?: AbortSignal) => Promise<AgentSessionHostDetails>;
  readonly runtime: (hostId: AgentSessionHostId) => Promise<AgentSessionRuntime>;
  readonly conversations: (hostId: AgentSessionHostId, cursor?: string, limit?: number, workDirectoryId?: string) => Promise<AgentConversationPage>;
  /** Workspace-wide pinned summaries independent of each group's cursor pages. */
  readonly pinnedConversations?: (hostId: AgentSessionHostId) => Promise<AgentConversation[]>;
  readonly conversationActivity: (hostId: AgentSessionHostId, activeBindingId?: AgentSessionBindingId, activeChildId?: AgentSessionBindingId) => Promise<AgentConversationActivity>;
  readonly startConversationSearch?: (hostId: AgentSessionHostId, query: string, workDirectoryIds?: string[], includeRoot?: boolean) => Promise<AgentConversationSearch>;
  readonly conversationSearch?: (hostId: AgentSessionHostId, searchId: string, cursor?: string) => Promise<AgentConversationSearch>;
  readonly conversation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<AgentConversation>;
  readonly workDirectories: (hostId: AgentSessionHostId) => Promise<AgentSessionWorkDirectoryList>;
  readonly providers: () => Promise<ModelProvider[]>;
  readonly capabilities: () => Promise<CapabilityAsset[]>;
  readonly capabilityCollections: () => Promise<CapabilityCollection[]>;
  readonly hostCapabilities: (hostId: AgentSessionHostId) => Promise<AgentSessionCapability[]>;
  readonly mcpReadiness: (hostId: AgentSessionHostId, capabilityVersionId: string) => Promise<AgentSessionMcpReadiness>;
  readonly replaceHostCapabilities: (hostId: AgentSessionHostId, capabilityVersionIds: string[]) => Promise<AgentSessionCapability[]>;
  readonly addConversationCapability: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, capabilityVersionId: string) => Promise<AgentConversation>;
  readonly registerConversationCapabilities: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, capabilityVersionIds: string[]) => Promise<AgentConversationCapabilityRegistration>;
  readonly workspaceDetails: (hostId: AgentSessionHostId, options?: AgentSessionWorkspaceOptions) => Promise<AgentSessionWorkspaceDetails>;
  readonly workspaceDirectory: (hostId: AgentSessionHostId, options?: AgentSessionDirectoryOptions) => Promise<AgentSessionWorkspaceDirectory>;
  readonly gitRepositories: (hostId: AgentSessionHostId, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<AgentSessionWorkspaceGitRepositories>;
  readonly syncGitRepository: (hostId: AgentSessionHostId, repositoryPath: string, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<void>;
  readonly gitBranches: (hostId: AgentSessionHostId, repositoryPath: string, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<import('../types').WorkspaceGitBranches>;
  readonly switchGitBranch: (hostId: AgentSessionHostId, repositoryPath: string, body: import('../types').WorkspaceGitSwitchWrite, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<import('../types').WorkspaceGitRepository>;
  readonly gitLog: (hostId: AgentSessionHostId, repositoryPath: string, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<WorkspaceGitLog>;
  readonly gitChanges: (hostId: AgentSessionHostId, repositoryPath: string, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<WorkspaceGitChanges>;
  readonly gitWorkingDiff: (hostId: AgentSessionHostId, repositoryPath: string, kind: WorkspaceGitChangeKind, path: string, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<WorkspaceGitFileDiff>;
  readonly gitCommit: (hostId: AgentSessionHostId, repositoryPath: string, commit: string, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<WorkspaceGitCommitDetails>;
  readonly gitDiff: (hostId: AgentSessionHostId, repositoryPath: string, commit: string, path: string, options?: Omit<AgentSessionFileOptions, 'download'> & { cursor?: string; signal?: AbortSignal }) => Promise<WorkspaceGitFileDiff>;
  readonly createWorkDirectory: (hostId: AgentSessionHostId, displayName: string, selectedPaths: string[]) => Promise<AgentSessionWorkDirectory>;
  readonly updateWorkDirectory?: (hostId: AgentSessionHostId, workDirectoryId: AgentSessionWorkDirectoryId, displayName: string) => Promise<AgentSessionWorkDirectory>;
  readonly archiveWorkDirectory?: (hostId: AgentSessionHostId, workDirectoryId: AgentSessionWorkDirectoryId) => Promise<AgentSessionWorkDirectory>;
  readonly deleteWorkDirectory?: (hostId: AgentSessionHostId, workDirectoryId: AgentSessionWorkDirectoryId, options?: { keepFiles?: boolean }) => Promise<void>;
  readonly filePreview: (hostId: AgentSessionHostId, path: string, options?: Omit<AgentSessionFileOptions, 'download'>, offset?: number, signal?: AbortSignal) => Promise<AgentSessionFilePreview>;
  readonly deleteFile?: (hostId: AgentSessionHostId, path: string, options?: Omit<AgentSessionFileOptions, 'download'> & { recursive?: boolean }) => Promise<void>;
  readonly createFile?: (hostId: AgentSessionHostId, parentPath: string, name: string, kind: 'FILE' | 'DIRECTORY', options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<void>;
  readonly closeTerminal: (hostId: AgentSessionHostId, terminalInstanceId: string, options?: Omit<AgentSessionFileOptions, 'download'>) => Promise<void>;
  readonly bootstrapConversation: (hostId: AgentSessionHostId, conversationId: string, modelProviderId: string, modelName: string, reasoningEffort: string | null, content: string, attachments?: AgentAttachment[], references?: AgentConversationReference[], workspaceReferences?: AgentWorkspaceReference[], workDirectoryId?: AgentSessionWorkDirectoryId, capabilityVersionIds?: string[], credentialIds?: string[], idempotencyKey?: string, annotations?: AgentConversationAnnotation[], goalObjective?: string) => Promise<{ conversation: AgentConversation; accepted: boolean; cursor?: string | null; event_id?: string | null }>;
  readonly cancelConversationBootstrap?: (hostId: AgentSessionHostId, submissionId: string) => Promise<{ cancelled: boolean }>;
  readonly updateConversation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, title: string) => Promise<AgentConversation>;
  readonly setConversationPinned: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, pinned: boolean) => Promise<AgentConversation>;
  readonly setConversationUnread: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, unread: boolean, unreadOrigin?: 'MANUAL' | 'SYSTEM') => Promise<AgentConversation>;
  /** Node-session hosts intentionally omit this workspace-local presentation control. */
  readonly reorderConversation?: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, orderedBindingIds: AgentSessionBindingId[]) => Promise<AgentConversation>;
  readonly archiveConversation?: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<AgentConversation>;
  readonly deleteConversation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<import('../types').AgentConversationDeleteResult>;
  readonly conversationEvents: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, cursor?: string, historyCursor?: string, diagnosticTrigger?: string, signal?: AbortSignal) => Promise<OpenHandsConversationEventBatch>;
  readonly conversationMessageIndex: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, historyCursor: string, signal?: AbortSignal) => Promise<import('../types').AgentConversationMessageIndex>;
  readonly conversationHydration: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, signal?: AbortSignal, cursor?: string) => Promise<AgentConversationHydration>;
  /** Bounded native HEAD check before reusing an in-memory complete branch. */
  readonly conversationHead: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<AgentConversationHead>;
  readonly inputReadiness: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<AgentConversationInputReadiness>;
  readonly conversationContext: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<AgentConversationContext>;
  readonly credentialSync: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<AgentConversationCredentialSyncState>;
  readonly synchronizeCredentials: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, credentialIds: string[]) => Promise<AgentConversationCredentialSyncState>;
  readonly pendingConfirmation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<AgentPendingConfirmation>;
  /** Formal ask_user question; hosts without the capability omit it. */
  readonly pendingQuestion?: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<AgentPendingQuestion>;
  /**
   * `clientMessageId` keeps one browser dispatch attempt stable at the HTTP
   * edge. It is not an exactly-once promise: OpenHands 1.47 has no formal
   * event idempotency field, so callers must not retry ambiguous delivery.
   */
  readonly cancelMessageSubmission: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, submissionId: string) => Promise<{ cancelled: boolean }>;
  /** Reads the durable server outcome of one browser submission identity. */
  readonly messageSubmissionStatus: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, submissionId: string) => Promise<AgentMessageSubmissionStatus>;
  readonly sendMessage: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, content: string, attachments?: AgentAttachment[], references?: AgentConversationReference[], workspaceReferences?: AgentWorkspaceReference[], annotations?: AgentConversationAnnotation[], clientMessageId?: string, answeredQuestion?: string) => Promise<{ accepted: boolean; cursor?: string | null; event_id?: string | null; compacted?: boolean; queued_during_turn?: boolean }>;
  readonly migrateStreamingConversation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, modelProviderId: string, modelName?: string | null, reasoningEffort?: string | null) => Promise<AgentConversation>;
  readonly uploadConversationAttachment: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, file: File, onProgress?: UploadProgressHandler) => Promise<AgentAttachment>;
  readonly uploadDraftAttachment: (hostId: AgentSessionHostId, file: File, workDirectoryId?: AgentSessionWorkDirectoryId, conversationId?: string, onProgress?: UploadProgressHandler) => Promise<AgentAttachment>;
  readonly uploadWorkspaceFile?: (hostId: AgentSessionHostId, file: File, options?: { parentPath?: string; workDirectoryId?: AgentSessionWorkDirectoryId; conversationId?: string }, onProgress?: UploadProgressHandler) => Promise<AgentWorkspaceReference>;
  readonly deletePendingAttachment: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, path: string) => Promise<void>;
  readonly deleteDraftAttachments: (hostId: AgentSessionHostId, conversationId: string, path?: string) => Promise<void>;
  readonly forkConversation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, eventId: string) => Promise<AgentConversation>;
  /** Requests native context condensation without appending a user message. */
  readonly condenseConversation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<{ accepted: boolean; task_id?: string | null }>;
  /** Controls the OpenHands-owned Goal Loop for one existing Conversation. */
  readonly controlGoal: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, action: 'START' | 'STOP' | 'RESUME', objective?: string, maxIterations?: number) => Promise<{ accepted: boolean }>;
  readonly interruptConversation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<{ accepted: boolean }>;
  readonly resumeConversation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId) => Promise<{ accepted: boolean; cursor?: string | null }>;
  readonly decideConfirmation: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, expectedPendingDigest: string, accept: boolean, reason: string) => Promise<{ accepted: boolean; cursor?: string | null }>;
  /** Replays the edited user turn with its authorized non-text context intact. */
  readonly rerunMessage: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, eventId: string, content: string, attachments?: AgentAttachment[], references?: AgentConversationReference[], workspaceReferences?: AgentWorkspaceReference[], annotations?: AgentConversationAnnotation[]) => Promise<{ accepted: boolean; cursor?: string | null; event_id?: string | null }>;
  readonly switchConversationModel: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, modelProviderId: string, modelName: string, reasoningEffort: string | null) => Promise<{ model_provider_id: string; model_name?: string | null; reasoning_effort?: string | null }>;
}

/**
 * A host adapter for the complete Agent-session UI. The workbench owns all
 * state and rendering; a host may only supply its existing transport.
 */
export interface AgentSessionGateway {
  readonly id: string;
  readonly features: AgentSessionFeatures;
  readonly api: AgentSessionApi;
  readonly terminalUrl: (hostId: AgentSessionHostId, rows: number | undefined, columns: number | undefined, options: AgentSessionTerminalOptions) => string;
  readonly browserUrl: (hostId: AgentSessionHostId, target: string, options?: AgentSessionBrowserOptions) => string;
  readonly fileUrl: (hostId: AgentSessionHostId, path: string, options?: AgentSessionFileOptions) => string;
  /** A host-authorized inline URL for one unaccepted execution FILE output. */
  readonly candidateOutputUrl?: (hostId: AgentSessionHostId, fieldKey: string, relativePath: string) => string;
  readonly subscribe: (hostId: AgentSessionHostId, bindingId: AgentSessionBindingId, onEvent: (event: AgentStreamEvent) => void, onStatus?: (status: AgentSessionStreamStatus) => void) => () => void;
}

export const agentWorkspaceSessionGateway: AgentSessionGateway = {
  id: 'agent-workspace',
  features: fullSessionFeatures,
  api: {
    defaultHost: api.defaultAgentWorkspace,
    runtime: api.agentWorkspaceRuntime,
    conversations: api.agentConversations,
    pinnedConversations: api.pinnedAgentConversations,
    conversationActivity: api.agentConversationActivity,
    startConversationSearch: api.startAgentConversationSearch,
    conversationSearch: (_hostId, searchId, cursor) =>
      api.agentConversationSearch(_hostId, searchId, cursor),
    conversation: api.agentConversation,
    setConversationPinned: (_hostId, bindingId, pinned) =>
      api.setAgentConversationPinned(_hostId, bindingId, pinned),
    setConversationUnread: (_hostId, bindingId, unread, unreadOrigin) =>
      api.setAgentConversationUnread(_hostId, bindingId, unread, unreadOrigin),
    workDirectories: api.agentWorkDirectories,
    providers: api.providers,
    capabilities: api.userConfigurableCapabilities,
    capabilityCollections: api.capabilityCollections,
    hostCapabilities: api.agentWorkspaceCapabilities,
    mcpReadiness: api.agentWorkspaceMcpReadiness,
    replaceHostCapabilities: api.replaceAgentWorkspaceCapabilities,
    addConversationCapability: api.addAgentConversationCapability,
    registerConversationCapabilities: api.registerAgentConversationCapabilities,
    workspaceDetails: api.agentWorkspaceDetails,
    workspaceDirectory: api.agentWorkspaceDirectory,
    gitRepositories: api.agentWorkspaceGitRepositories,
    syncGitRepository: api.syncAgentWorkspaceGitRepository,
    gitBranches: api.agentWorkspaceGitBranches,
    switchGitBranch: api.switchAgentWorkspaceGitBranch,
    gitLog: api.agentWorkspaceGitLog,
    gitChanges: api.agentWorkspaceGitChanges,
    gitWorkingDiff: api.agentWorkspaceGitWorkingDiff,
    gitCommit: api.agentWorkspaceGitCommit,
    gitDiff: api.agentWorkspaceGitDiff,
    createWorkDirectory: api.createAgentWorkDirectory,
    updateWorkDirectory: api.updateAgentWorkDirectory,
    archiveWorkDirectory: api.archiveAgentWorkDirectory,
    deleteWorkDirectory: api.deleteAgentWorkDirectory,
    filePreview: api.agentWorkspaceFilePreview,
    deleteFile: api.deleteAgentWorkspaceFile,
    createFile: api.createAgentWorkspaceEntry,
    closeTerminal: api.closeAgentWorkspaceTerminal,
    bootstrapConversation: api.bootstrapAgentConversation,
    cancelConversationBootstrap: api.cancelAgentConversationBootstrap,
    updateConversation: api.updateAgentConversation,
    reorderConversation: api.reorderAgentConversation,
    archiveConversation: api.archiveAgentConversation,
    deleteConversation: api.deleteAgentConversation,
    conversationEvents: (workspaceId, bindingId, cursor, historyCursor, diagnosticTrigger, signal) =>
      api.agentConversationEvents(workspaceId, bindingId, cursor, historyCursor, diagnosticTrigger, signal),
    conversationMessageIndex: api.agentConversationMessageIndex,
    conversationHydration: api.agentConversationHydration,
    conversationHead: api.agentConversationHead,
    inputReadiness: api.agentConversationInputReadiness,
    conversationContext: api.agentConversationContext,
    credentialSync: api.agentConversationCredentialSync,
    synchronizeCredentials: api.synchronizeAgentConversationCredentials,
    pendingConfirmation: api.agentPendingConfirmation,
    pendingQuestion: api.agentPendingQuestion,
    sendMessage: api.sendAgentMessage,
    cancelMessageSubmission: api.cancelAgentMessageSubmission,
    messageSubmissionStatus: api.agentMessageSubmissionStatus,
    migrateStreamingConversation: api.migrateAgentStreamingConversation,
    uploadConversationAttachment: api.uploadAgentAttachment,
    uploadDraftAttachment: api.uploadAgentWorkspaceAttachment,
    uploadWorkspaceFile: api.uploadAgentWorkspaceFile,
    deletePendingAttachment: api.deleteAgentPendingAttachment,
    deleteDraftAttachments: api.deleteAgentWorkspaceDraftAttachments,
    forkConversation: api.forkAgentConversation,
    condenseConversation: api.condenseAgentConversation,
    controlGoal: api.controlAgentConversationGoal,
    interruptConversation: api.interruptAgentConversation,
    resumeConversation: api.resumeAgentConversation,
    decideConfirmation: api.decideAgentConfirmation,
    rerunMessage: api.rerunAgentMessage,
    switchConversationModel: api.switchAgentConversationModel,
  },
  terminalUrl: agentWorkspaceTerminalUrl,
  browserUrl: agentWorkspaceBrowserUrl,
  fileUrl: agentWorkspaceFileUrl,
  subscribe: subscribeToAgentWorkspaceStream,
};

/**
 * Personal assistant uses the same formal Workspace Runtime and conversation
 * surface, but its rail is limited to bindings explicitly classified by the
 * personal-assistant product API.
 */
export const personalAssistantSessionGateway: AgentSessionGateway = {
  ...agentWorkspaceSessionGateway,
  id: 'personal-assistant',
  api: {
    ...agentWorkspaceSessionGateway.api,
    defaultHost: api.personalAssistantWorkspace,
    conversations: async () => api.personalAssistantConversations(),
    pinnedConversations: async () => [],
    bootstrapConversation: async (workspaceId, draftId, providerId, _modelName, _reasoningEffort, content, attachments = [], references = [], workspaceReferences = [], _workDirectoryId, _capabilityVersionIds, _credentialIds, idempotencyKey, annotations = []) => {
      // A personal session must be classified and have its internal memory
      // MCP frozen before the native Conversation is created.  The former
      // generic-bootstrap-then-attach flow was too late and placed it in root.
      const conversation = await api.createPersonalAssistantConversation(
        { model_provider_id: providerId }, idempotencyKey ?? draftId,
      );
      const delivered = await api.sendAgentMessage(
        workspaceId, conversation.id, content, attachments, references, workspaceReferences,
        annotations, idempotencyKey ?? draftId,
      );
      return { conversation, ...delivered };
    },
  },
};

/**
 * Transport for one immutable FlowRun node-Attempt scope. Every browser
 * request carries the same server-authorized Run/Attempt lineage; binding IDs
 * never become globally addressable through this adapter.
 */
export function flowNodeSessionGateway(
  flowRunId: string,
  attemptId: string,
): AgentSessionGateway {
  return {
    id: `flow-node:${flowRunId}:${attemptId}`,
    // A FlowRun node is a host scope, not a reduced Agent product. Logical
    // work directories are owned by the FlowRun and can be selected by every
    // node entry that belongs to it.
    api: {
      defaultHost: signal => nodeSessionApi.host(flowRunId, attemptId, signal),
      runtime: () => nodeSessionApi.runtime(flowRunId, attemptId),
      conversations: (_hostId, cursor, limit, workDirectoryId) => nodeSessionApi.conversations(flowRunId, attemptId, cursor, limit, workDirectoryId),
      conversationActivity: (_hostId, activeBindingId, activeChildId) => nodeSessionApi.activity(flowRunId, attemptId, activeBindingId, activeChildId),
      conversation: (_hostId, bindingId) => nodeSessionApi.get(flowRunId, attemptId, bindingId),
      workDirectories: () => nodeSessionApi.workDirectories(flowRunId, attemptId),
      providers: api.providers,
      capabilities: api.userConfigurableCapabilities,
      capabilityCollections: api.capabilityCollections,
      // A node is only a route scope. It has no capability configuration of
      // its own: new conversations inherit the ordinary Agent default, and
      // capabilities can be added only after a native Conversation exists.
      hostCapabilities: () => Promise.resolve([]),
      mcpReadiness: (_hostId, capabilityVersionId) => nodeSessionApi.mcpReadiness(flowRunId, attemptId, capabilityVersionId),
      replaceHostCapabilities: () => Promise.resolve([]),
      addConversationCapability: (_hostId, bindingId, capabilityVersionId) => nodeSessionApi.addCapability(flowRunId, attemptId, bindingId, capabilityVersionId),
      registerConversationCapabilities: (_hostId, bindingId, capabilityVersionIds) => nodeSessionApi.registerCapabilities(flowRunId, attemptId, bindingId, capabilityVersionIds),
      workspaceDetails: (_hostId, options) =>
        nodeSessionApi.workspace(flowRunId, attemptId, options?.bindingId, options?.workDirectoryId, options?.fullIndex),
      workspaceDirectory: (_hostId, options) =>
        nodeSessionApi.workspaceDirectory(
          flowRunId,
          attemptId,
          options?.bindingId,
          options?.workDirectoryId,
          options?.parentPath,
          options?.cursor,
          options?.includeHidden,
        ),
      gitRepositories: (_hostId, options) =>
        nodeSessionApi.gitRepositories(flowRunId, attemptId, options?.bindingId, options?.workDirectoryId),
      syncGitRepository: async (_hostId, repositoryPath, options) => {
        await nodeSessionApi.syncGitRepository(
          flowRunId, attemptId, repositoryPath, options?.bindingId, options?.workDirectoryId,
        );
      },
      gitBranches: (_hostId, repositoryPath, options) =>
        nodeSessionApi.gitBranches(flowRunId, attemptId, repositoryPath, options?.bindingId, options?.workDirectoryId),
      switchGitBranch: (_hostId, repositoryPath, body, options) =>
        nodeSessionApi.switchGitBranch(flowRunId, attemptId, repositoryPath, body, options?.bindingId, options?.workDirectoryId),
      gitLog: (_hostId, repositoryPath, options) =>
        nodeSessionApi.gitLog(flowRunId, attemptId, repositoryPath, options?.bindingId, options?.workDirectoryId),
      gitChanges: (_hostId, repositoryPath, options) =>
        nodeSessionApi.gitChanges(flowRunId, attemptId, repositoryPath, options?.bindingId, options?.workDirectoryId),
      gitWorkingDiff: (_hostId, repositoryPath, kind, path, options) =>
        nodeSessionApi.gitWorkingDiff(flowRunId, attemptId, repositoryPath, kind, path, options?.bindingId, options?.workDirectoryId),
      gitCommit: (_hostId, repositoryPath, commit, options) =>
        nodeSessionApi.gitCommit(flowRunId, attemptId, repositoryPath, commit, options?.bindingId, options?.workDirectoryId),
      gitDiff: (_hostId, repositoryPath, commit, path, options) =>
        nodeSessionApi.gitDiff(flowRunId, attemptId, repositoryPath, commit, path, options?.bindingId, options?.workDirectoryId, options?.cursor, options?.signal),
      deleteFile: (_hostId, path, options) =>
        nodeSessionApi.deleteWorkspaceFile(flowRunId, attemptId, path, options),
      createFile: (_hostId, parentPath, name, kind, options) =>
        nodeSessionApi.createWorkspaceEntry(flowRunId, attemptId, parentPath, name, kind, options),
      createWorkDirectory: async (_hostId, displayName, selectedPaths) =>
        nodeSessionApi.createWorkDirectory(flowRunId, attemptId, displayName, selectedPaths),
      filePreview: async (_hostId, path, options, offset = 0, signal) => {
        const response = await fetch(nodeSessionApi.file(
          flowRunId,
          attemptId,
          path,
          options?.bindingId,
          options?.workDirectoryId,
          options?.draftAttachmentOwnerId,
          false,
          true,
          offset,
          options?.includeHidden,
        ), { signal });
        if (!response.ok) throw new Error('Node workspace file preview is unavailable');
        const nextOffset = response.headers.get('X-Preview-Next-Offset');
        return {
          content: await response.text(),
          totalBytes: Number(response.headers.get('X-Preview-Total-Bytes') ?? 0),
          nextOffset: nextOffset === null ? undefined : Number(nextOffset),
        };
      },
      // Node terminals are browser-owned websocket instances. Closing a tab
      // closes its socket; there is no persistent Workspace terminal record.
      closeTerminal: async () => undefined,
      bootstrapConversation: (_hostId, conversationId, providerId, modelName, reasoningEffort, content, attachments, references, workspaceReferences, workDirectoryId, _capabilityVersionIds, _credentialIds, idempotencyKey, annotations, goalObjective) =>
        nodeSessionApi.bootstrap(
          flowRunId, attemptId, content, providerId, modelName, reasoningEffort, attachments, references, workspaceReferences, workDirectoryId, idempotencyKey ?? conversationId, annotations, goalObjective,
        ),
      updateConversation: (_hostId, bindingId, title) =>
        nodeSessionApi.update(flowRunId, attemptId, bindingId, title),
      setConversationPinned: (_hostId, bindingId, pinned) =>
        nodeSessionApi.setPinned(flowRunId, attemptId, bindingId, pinned),
      setConversationUnread: (_hostId, bindingId, unread, unreadOrigin) =>
        nodeSessionApi.setUnread(flowRunId, attemptId, bindingId, unread, unreadOrigin),
      deleteConversation: (_hostId, bindingId) => nodeSessionApi.remove(flowRunId, attemptId, bindingId),
      conversationEvents: (_hostId, bindingId, cursor, historyCursor, diagnosticTrigger, signal) =>
        nodeSessionApi.events(flowRunId, attemptId, bindingId, cursor, historyCursor, diagnosticTrigger, signal),
      conversationMessageIndex: (_hostId, bindingId, historyCursor, signal) =>
        nodeSessionApi.messageIndex(flowRunId, attemptId, bindingId, historyCursor, signal),
      conversationHydration: (_hostId, bindingId, signal, cursor) =>
        nodeSessionApi.hydration(flowRunId, attemptId, bindingId, signal, cursor),
      conversationHead: (_hostId, bindingId) =>
        nodeSessionApi.head(flowRunId, attemptId, bindingId),
      inputReadiness: (_hostId, bindingId) =>
        nodeSessionApi.inputReadiness(flowRunId, attemptId, bindingId),
      conversationContext: (_hostId, bindingId) =>
        nodeSessionApi.context(flowRunId, attemptId, bindingId),
      credentialSync: (_hostId, bindingId) =>
        nodeSessionApi.credentialSync(flowRunId, attemptId, bindingId),
      synchronizeCredentials: (_hostId, bindingId, credentialIds) =>
        nodeSessionApi.synchronizeCredentials(flowRunId, attemptId, bindingId, credentialIds),
      pendingConfirmation: (_hostId, bindingId) => nodeSessionApi.pendingConfirmation(flowRunId, attemptId, bindingId),
      cancelMessageSubmission: (_hostId, bindingId, submissionId) =>
        nodeSessionApi.cancelMessageSubmission(flowRunId, attemptId, bindingId, submissionId),
      messageSubmissionStatus: (_hostId, bindingId, submissionId) =>
        nodeSessionApi.messageSubmissionStatus(flowRunId, attemptId, bindingId, submissionId),
      sendMessage: (_hostId, bindingId, content, attachments = [], references = [], workspaceReferences = [], annotations = [], clientMessageId, answeredQuestion) =>
        nodeSessionApi.message(flowRunId, attemptId, bindingId, content, attachments, references, workspaceReferences, clientMessageId, annotations, answeredQuestion),
      migrateStreamingConversation: (_hostId, bindingId, providerId, modelName, reasoningEffort) =>
        nodeSessionApi.migrate(flowRunId, attemptId, bindingId, providerId, modelName, reasoningEffort),
      uploadConversationAttachment: (_hostId, bindingId, file, onProgress) =>
        nodeSessionApi.uploadAttachment(flowRunId, attemptId, bindingId, file, onProgress),
      uploadDraftAttachment: (_hostId, file, workDirectoryId, conversationId, onProgress) =>
        nodeSessionApi.uploadDraftAttachment(flowRunId, attemptId, file, workDirectoryId, conversationId, onProgress),
      deletePendingAttachment: (_hostId, bindingId, path) =>
        nodeSessionApi.deletePendingAttachment(flowRunId, attemptId, bindingId, path),
      deleteDraftAttachments: (_hostId, conversationId, path) =>
        nodeSessionApi.deleteDraftAttachments(flowRunId, attemptId, conversationId, path),
      forkConversation: (_hostId, bindingId, eventId) => nodeSessionApi.fork(flowRunId, attemptId, bindingId, eventId),
      condenseConversation: (_hostId, bindingId) =>
        nodeSessionApi.condense(flowRunId, attemptId, bindingId),
      controlGoal: (_hostId, bindingId, action, objective, maxIterations) =>
        nodeSessionApi.controlGoal(flowRunId, attemptId, bindingId, action, objective, maxIterations),
      interruptConversation: (_hostId, bindingId) =>
        nodeSessionApi.interrupt(flowRunId, attemptId, bindingId),
      resumeConversation: (_hostId, bindingId) =>
        nodeSessionApi.resume(flowRunId, attemptId, bindingId),
      decideConfirmation: (_hostId, bindingId, digest, accept, reason) =>
        nodeSessionApi.decideConfirmation(flowRunId, attemptId, bindingId, digest, accept, reason),
      rerunMessage: (_hostId, bindingId, eventId, content, attachments, references, workspaceReferences, annotations) =>
        nodeSessionApi.rerun(flowRunId, attemptId, bindingId, eventId, content, attachments, references, workspaceReferences, annotations),
      switchConversationModel: (_hostId, bindingId, providerId, modelName, reasoningEffort) =>
        nodeSessionApi.switchModel(flowRunId, attemptId, bindingId, providerId, modelName, reasoningEffort),
    },
    features: { ...fullSessionFeatures, draftCapabilitySelection: false },
    terminalUrl: (_hostId, rows, columns, options) => {
      return nodeSessionApi.terminal(flowRunId, attemptId, options.bindingId, rows, columns);
    },
    browserUrl: (_hostId, target) => target,
    fileUrl: (_hostId, path, options) =>
      nodeSessionApi.file(
        flowRunId,
        attemptId,
        path,
        options?.bindingId,
        options?.workDirectoryId,
        options?.draftAttachmentOwnerId,
        options?.download,
        false,
        0,
        options?.includeHidden,
      ),
    candidateOutputUrl: (_hostId, fieldKey, relativePath) =>
      nodeSessionApi.candidateOutputFile(flowRunId, attemptId, fieldKey, relativePath),
    subscribe: (_hostId, bindingId, onEvent, onStatus) =>
      subscribeToNodeSessionStream(flowRunId, attemptId, bindingId, onEvent, onStatus),
  };
}

/** Response-space conversations share their dedicated native Agent Workspace Runtime. */
export const responseSpaceSessionGateway: AgentSessionGateway = {
  ...agentWorkspaceSessionGateway,
  id: 'response-space',
  api: {
    ...agentWorkspaceSessionGateway.api,
    defaultHost: api.responseAgentWorkspace,
  },
};
