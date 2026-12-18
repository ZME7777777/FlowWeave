import { CapabilityManager } from './CapabilityManager';
export { CapabilityManager } from './CapabilityManager';
import { AgentSessionGatewayContext, AgentSessionHostContext, useAgentSessionGateway, useAgentSessionHost } from './agent-session-context';
import './session-configuration-layout.css';
import { ViewportPopover } from '../ViewportPopover';
import { HighlightedDiffCode, SharedSplitDiff, DiffChangeNavigation, VirtualUnifiedDiff } from '../FileDiff';
import { filePreviewLanguage, highlightedCode, splitDiffRows, diffChangeStartIndexes, gitDiffLines, gitDiffIsLineEndingOnly, type GitDiffLine, type SplitDiffRow, diffInlineRanges, splitDiffMarks } from '../fileDiffModel';
import { FitAddon } from '@xterm/addon-fit';
import { Terminal as XTerm } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import { type InfiniteData, skipToken, useQueries, useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronsDownUp, ChevronsUpDown, Archive, ArchiveRestore, Unlink, Pause, ArrowLeft, ChevronLeft, Minus, ArrowRight, ArrowUp, Bell, Bot, Boxes, CalendarClock, Check, ChevronDown, ChevronRight, CircleAlert, CircleDot, Copy, CornerDownRight, Download, Ellipsis, Eye, EyeOff, FileCode2, FileInput, FileOutput, FileText, Folder, FolderOpen, FolderPlus, Gauge, GitBranch, Globe2, GripVertical, Home, ImageIcon, Link2, ListRestart, LoaderCircle, LocateFixed, Maximize, Maximize2, Minimize, Minimize2, MessageCirclePlus, MessagesSquare, MessageSquareText, MonitorCog, MonitorOff, Orbit, PanelRight, PanelRightOpen, Pencil, Pin, PinOff, Play, Plus, Quote, RefreshCw, Search, Send, Settings, ShieldAlert, Square, SquarePlus, SquareTerminal, Trash2, X, Target } from 'lucide-react';
import { isValidElement, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type ComponentPropsWithoutRef, type CSSProperties, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent, type ReactNode, type WheelEvent as ReactWheelEvent } from 'react';
import { createPortal, flushSync } from 'react-dom';
import ReactMarkdown from 'react-markdown';
import { ComposerModelMenu } from './ComposerModelMenu';
import { ConversationContextUsage } from './ConversationContextUsage';
import { ConversationErrorNotice } from './ConversationErrorNotice';
import { InConversationSearch, type InConversationSearchHit } from './InConversationSearch';
import { SearchPullIndicator } from './SearchPullIndicator';
import { SEARCH_PULL_DISTANCE, SEARCH_PULL_THRESHOLD, searchPullDelta } from './searchPullMotion';
import { AgentComposerInput, type ComposerSuggestion } from './AgentComposerInput';
import { AgentWorkspaceSettings } from './AgentWorkspaceSettings';
import { WorkspaceGitBranchMenu } from './WorkspaceGitBranchMenu';
import { RuntimeBrowserFrame } from './RuntimeBrowserFrame';
import { AgentConversationSchedulesPanel } from './AgentConversationSchedulesPanel';
import { ConversationManagementPage } from '../../pages/ConversationManagementPage';
import { CONVERSATION_REFERENCE_TRANSFER_TYPE, WORKSPACE_FILE_TRANSFER_TYPE, transferredConversationReference, transferredFiles, transferredWorkspacePaths, type ComposerHandle } from './agentComposerInputUtils';
import remarkGfm from 'remark-gfm';
import { api as agentWorkspaceApi, childSessionFileUrl, agentWorkspaceFileViewerUrl, ApiError, randomId, type AgentStreamEvent } from '../../api/client';
import { agentWorkspaceSessionGateway, type AgentSessionGateway } from '../../api/agent-session-gateway';
import { deploymentBasePath, withoutDeploymentBase } from '../../deploymentPath';
import { agentWorkspaceSessionHost, type AgentSessionHost } from './session-host';
import { clearSidebarDraft, SidebarConversationPane, type SidebarConversationDraft } from './SidebarConversationPane';
import { clearConversationSnapshots, getAgentSessionCacheIdentity, readConversationContextSnapshot, writeConversationContextSnapshot } from './conversation-cache';
import { ConversationSurface, ConversationReferencePreview, OpenQuestionContext, ConversationTaskPlan, goalRoundDurations, type ConversationHistoryPrepend, type ConversationReference, type ConversationScrollSnapshot, type ConversationSearchLocation, type ModelRetryStatus } from '../ConversationSurface';
import { isOpenHandsAgentReply, isOpenHandsConversationInterrupt, isOpenHandsConversationTerminalError, isOpenHandsEmptyResponseRecovery, orderOpenHandsConversationEvents, projectFlowWeaveMessageContext, projectHistoricalAgentReplies, userMessagePreviewContent } from '../conversationEvents';
import { workspaceMarkdownFileHref, workspaceMarkdownLinkPath, workspaceMarkdownImagePath, workspaceFileApiPath } from './workspace-file-links';
import { ConversationDeletionPanel } from './ConversationDeletionPanel';
import { ChildConversationPane } from './ChildConversationPane';
import { ChildConversationIndicator, ChildConversationList, ChildConversationSummary } from './ChildConversationSummary';
import { latestHistoryCursor, mergeConversationBatch, mergeConversationEvent, mergeConversationEvents, retainConversationPresentation } from './conversation-event-cache';
import { useProductDialog } from '../ProductDialogContext';
import { useEscapeClose } from '../useEscapeClose';
import { UserQuestionCard } from './UserQuestionCard';
import { useRetainedPageActive } from '../RetainedPages';
import { MermaidDiagram } from '../MermaidDiagram';
import { isMermaidDiagram, markdownCodeText } from '../markdownCodeBlock';
import { SubagentAvatar } from '../SubagentAvatar';
import { FileTypeIcon } from '../FileTypeIcon';
import { WebsiteIcon } from '../WebsiteIcon';
import { sandboxedWorkspaceHtmlDocument as sandboxedHtmlPreviewDocument } from '../workspace-file-preview';
import { subagentAvatarSlots, type SubagentAvatarSlot } from '../../utils/subagentAvatar';
import { workspaceFileChanges, workspaceRelativePath, type WorkspaceFileChange } from './fileChanges';
import type { WorkspaceGitRepository, AgentChildActivity, AgentChildConversation, AgentAttachment, AgentConversation, AgentConversationActivity, AgentConversationScheduleOccurrence, AgentConversationAnnotation, AgentConversationContext, AgentConversationHydration, AgentConversationInputReadiness, AgentConversationPage, AgentConversationReference, AgentConversationSearch, AgentPendingConfirmationAction, AgentSessionCapability, AgentSessionWorkDirectory, AgentSessionWorkDirectoryList, AgentSessionWorkspaceDetails, AgentWorkspaceReference, CapabilityAsset, ModelProvider, OpenHandsConversationEvent, OpenHandsConversationEventBatch, RuntimeTaskControlSnapshot, RuntimeTaskUsageSnapshot, WorkspaceGitChangeKind, WorkspaceGitChangedFile, WorkspaceGitChanges, WorkspaceGitCommitDetails, WorkspaceGitFileDiff } from '../../types';
import '../../pages/agent-workbench.css';
import '../../pages/agent-workbench-layout.css';

const ACTIVE_EVENT_RECOVERY_INTERVAL_MS = 4_000;
const ACTIVE_EVENT_LATEST_RECHECK_INTERVAL_MS = 30_000;
const FLOWWEAVE_RECONNECT_MAX_ATTEMPTS = 3;
const FLOWWEAVE_RECONNECT_OBSERVATION_MS = 5_000;
const INPUT_READINESS_MIN_REQUEST_INTERVAL_MS = 2_000;
const PAUSE_CONFIRMATION_RETRY_INTERVAL_MS = 500;
const SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS = 60_000;
const SUBMISSION_EVENT_CONFIRMATION_RETRY_WINDOW_MS = 5_000;
const SUBMISSION_EVENT_CONFIRMATION_RETRY_INTERVAL_MS = 250;
const SUBMISSION_STATUS_POLL_INTERVAL_MS = 3_000;
const SUBMISSION_STATUS_MAX_POLLS = 20;
const CONVERSATION_HYDRATION_SELECTION_DELAY_MS = 120;
const HYDRATION_UI_DEADLINE_MS = 12_000;
const MAX_UNAVAILABLE_HYDRATION_RETRIES = 2;
const BACKGROUND_HYDRATION_PREFETCH_DELAY_MS = 250;
const BACKGROUND_HYDRATION_PREFETCH_LIMIT = 1;
const EMPTY_TASK_CONTROL: RuntimeTaskControlSnapshot[] = [];
const DISMISSED_QUESTIONS_KEY = 'flowweave.dismissedQuestions';
let dismissedQuestionIds: string[] = [];
try { dismissedQuestionIds = JSON.parse(localStorage.getItem(DISMISSED_QUESTIONS_KEY) ?? '[]') as string[]; } catch { dismissedQuestionIds = []; }
const dismissedQuestionListeners = new Set<() => void>();
/** Closing a question card is remembered per ask_user action on this device, so refreshes keep it closed. */
function dismissQuestionActionId(actionId: string) {
  if (dismissedQuestionIds.includes(actionId)) return;
  dismissedQuestionIds = [...dismissedQuestionIds, actionId].slice(-200);
  try { localStorage.setItem(DISMISSED_QUESTIONS_KEY, JSON.stringify(dismissedQuestionIds)); } catch { /* storage is optional */ }
  dismissedQuestionListeners.forEach(listener => listener());
}
/** Reopens a closed question card from the conversation ("回答问题"). */
function reopenQuestionActionId(actionId: string) {
  if (!dismissedQuestionIds.includes(actionId)) return;
  dismissedQuestionIds = dismissedQuestionIds.filter(id => id !== actionId);
  try { localStorage.setItem(DISMISSED_QUESTIONS_KEY, JSON.stringify(dismissedQuestionIds)); } catch { /* storage is optional */ }
  dismissedQuestionListeners.forEach(listener => listener());
}
function useDismissedQuestionIds(): string[] {
  return useSyncExternalStore(
    listener => { dismissedQuestionListeners.add(listener); return () => { dismissedQuestionListeners.delete(listener); }; },
    () => dismissedQuestionIds,
  );
}
const TERMINAL_CONVERSATION_CACHE_TTL_MS = 5 * 60 * 1000;
const ACTIVE_CONVERSATION_CACHE_TTL_MS = 30_000;
// A hydration response seeds the coherent event and readiness projections.
// Keep those snapshots fresh long enough to avoid repeating their Runtime
// reads immediately after the first screen has painted; Context refreshes
// independently because its exact metrics are intentionally deferred.
const INITIAL_HYDRATION_STALE_TIME_MS = 30_000;
// Older history is background-only. Limit each prefetch turn so it cannot
// monopolize the dedicated backend history lane after a session is selected.
const HISTORY_MEMORY_CACHE_TTL_MS = 5 * 60 * 1000;
const HISTORY_PREFETCH_DELAY_MS = 1_500;
const HISTORY_RETRY_MAX_ATTEMPTS = 3;
const HISTORY_RETRY_BASE_DELAY_MS = 1_500;
// Exact Context metrics are deferred from hydration. Merge bursts of event
// reconciliation into one bounded refresh instead of invalidating per frame.
const CONTEXT_REFRESH_MIN_INTERVAL_MS = 60_000;
const WORKSPACE_PATH_COPIED_DURATION_MS = 1_500;
const ESC_PAUSE_CONFIRMATION_DURATION_MS = 1_500;
const SESSION_PERFORMANCE_MARK_PREFIX = 'flowweave.agent-session.';
// These are the frozen OpenHands/LiteLLM request settings applied by the
// Runtime payload. They govern each model request made while a Task runs;
// they are not a wall-clock deadline for the whole child task.
const MODEL_REQUEST_TIMEOUT_SECONDS = 120;
const MODEL_REQUEST_MAX_RETRIES = 3;
type StreamStatus = 'connecting' | 'live' | 'recovering' | 'disabled';
type TurnState = 'idle' | 'running' | 'pausing' | 'paused' | 'resuming' | 'reconnecting';
type ComposerControlMode = 'idle' | 'running' | 'pausing' | 'paused' | 'resuming' | 'reconnecting' | 'rewriting' | 'reconciling' | 'read-only' | 'condensing';
type FlowWeaveReconnect = {
  bindingId: string;
  errorEventId: string;
  attempt: number;
  baselineEventIds: Set<string>;
  resumeIssued: boolean;
};
type QueueDeliveryState = 'queued';
type ConversationOrderSync = { state: 'syncing' | 'failed'; orderedBindingIds: string[] };
type ConversationPagesByScope = Record<string, AgentConversationPage>;
type TrustedHydration = { hydratedAt: number; running: boolean; needsRefresh?: boolean };

interface RewriteRequest {
  bindingId: string;
  eventId: string;
  content: string;
  attachments?: AgentAttachment[];
  references?: AgentConversationReference[];
  workspaceReferences?: AgentWorkspaceReference[];
  annotations?: AgentConversationAnnotation[];
}
interface PendingComposerAttachment {
  id: string;
  scope: string;
  file: File;
  filename: string;
  mimeType: string;
  previewUrl?: string;
  progress: number;
  state: 'uploading' | 'failed';
}

interface QueuedMessage {
  id: string;
  scope: string;
  content: string;
  items: AgentAttachment[];
  references: ConversationReference[];
  workspaceReferences?: AgentWorkspaceReference[];
  annotations: AgentConversationAnnotation[];
  /** The ask_user question this reply answers; shown as a quote above the reply. */
  answeredQuestion?: string;
  /** The initial bootstrap starts OpenHands' native Goal Loop with this objective. */
  goalObjective?: string;
  /** Browser-local intent only; OpenHands events remain the delivery fact. */
  deliveryState?: QueueDeliveryState;
  /** A formal user event may be appended while the current turn is running. */
  nativeGuidance?: boolean;
  requiresRetry?: boolean;
  createdAt?: number;
}

function queuedMessageContextSummary(message: QueuedMessage): string {
  const conversationAnnotations = message.annotations.filter(annotation => annotation.anchor_kind === 'CONVERSATION_TEXT').length;
  const conversationReferences = message.references.length + conversationAnnotations;
  const workspaceReferences = message.workspaceReferences?.length ?? 0;
  const fileAnnotations = message.annotations.length - conversationAnnotations;
  const images = message.items.filter(item => item.mime_type.startsWith('image/')).length;
  const files = message.items.length - images;
  return [
    conversationReferences ? `会话引用 ${conversationReferences} 条` : '',
    workspaceReferences ? `工作区引用 ${workspaceReferences} 条` : '',
    fileAnnotations ? `文件片段引用 ${fileAnnotations} 条` : '',
    images ? `图片附件 ${images} 个` : '',
    files ? `文件附件 ${files} 个` : '',
  ].filter(Boolean).join(' · ');
}

type FileSelection = NonNullable<AgentWorkspaceReference['selection']>;

function annotationFileSelection(annotation: AgentConversationAnnotation): { path: string; selection: FileSelection } | undefined {
  if (annotation.anchor_kind !== 'WORKSPACE_FILE_RANGE') return undefined;
  const { path, selection } = annotation.anchor;
  if (typeof path !== 'string' || !selection || typeof selection !== 'object') return undefined;
  const value = selection as Record<string, unknown>;
  if (!['start_line', 'start_column', 'end_line', 'end_column'].every(name => typeof value[name] === 'number')) return undefined;
  return { path, selection: value as FileSelection };
}

function annotationFileDisplay(annotation: AgentConversationAnnotation): { filename: string; path: string; range: string } | undefined {
  const file = annotationFileSelection(annotation);
  if (!file) return undefined;
  const filename = file.path.split('/').filter(Boolean).at(-1) || file.path;
  const { start_line, start_column, end_line, end_column } = file.selection;
  return {
    filename,
    path: file.path,
    range: `${start_line}:${start_column}–${end_line}:${end_column}`,
  };
}

function annotationReferenceName(annotation: AgentConversationAnnotation, index: number, currentBindingId?: string): string {
  if (annotation.anchor_kind === 'CONVERSATION_TEXT'
    && annotation.anchor.source_binding_id !== currentBindingId
    && typeof annotation.anchor.conversation_title === 'string') return annotation.anchor.conversation_title;
  return annotationFileDisplay(annotation)?.filename ?? `会话引用 ${index + 1}`;
}

function conversationReferenceAnnotations(references: ConversationReference[]): AgentConversationAnnotation[] {
  return references.flatMap(reference => reference.comment?.trim() && reference.commentId ? [{
    id: reference.commentId,
    anchor_kind: 'CONVERSATION_TEXT' as const,
    anchor: {
      event_id: reference.eventId,
      source_binding_id: reference.sourceBindingId,
      conversation_title: reference.title ?? reference.content,
      quote: reference.content,
    },
    comment: reference.comment.trim(),
  }] : []);
}

function messageAnnotations(
  annotations: AgentConversationAnnotation[],
  references: ConversationReference[],
): AgentConversationAnnotation[] {
  const merged = [...annotations, ...conversationReferenceAnnotations(references)];
  return [...new Map(merged.map(annotation => [annotation.id, annotation])).values()];
}

function ComposerConversationReferenceList({ references, onOpen, onRemove }: {
  references: ConversationReference[];
  onOpen: (reference: ConversationReference) => void;
  onRemove: (reference: ConversationReference) => void;
}) {
  if (!references.length) return null;
  return <>{references.map(reference => <span key={`${reference.sourceBindingId}:${reference.eventId}`} className="agent-conversation-reference"><button type="button" className="agent-attachment-open" title={`打开会话：${reference.title ?? reference.content}`} onClick={() => onOpen(reference)}><Quote size={14}/><em>{reference.title ?? reference.content}</em></button><button type="button" className="agent-attachment-remove" aria-label={`移除会话 ${reference.title ?? reference.content}`} onClick={() => onRemove(reference)}>×</button></span>)}</>;
}

function ComposerAnnotationList({ annotations, currentBindingId, onLocate, onRemove, onUpdate }: {
  annotations: AgentConversationAnnotation[];
  currentBindingId?: string;
  onLocate: (annotation: AgentConversationAnnotation) => void;
  onRemove: (annotation: AgentConversationAnnotation) => void;
  onUpdate: (annotation: AgentConversationAnnotation, comment: string) => void;
}) {
  const rootRef = useRef<HTMLDivElement>(null);
  const [openedId, setOpenedId] = useState<string>();
  const [editingId, setEditingId] = useState<string>();
  const [comment, setComment] = useState('');
  const latestAnnotationId = annotations.at(-1)?.id;
  const latestAnnotationRef = useRef<AgentConversationAnnotation | undefined>(undefined);
  latestAnnotationRef.current = annotations.at(-1);
  useEffect(() => {
    const latest = latestAnnotationRef.current;
    if (!latestAnnotationId || !latest) return;
    setOpenedId(latestAnnotationId);
    setEditingId(latestAnnotationId);
    setComment(latest.comment);
  }, [latestAnnotationId]);
  const opened = annotations.find(annotation => annotation.id === openedId);
  const openedIndex = opened ? annotations.findIndex(annotation => annotation.id === opened.id) : -1;
  const openedFile = opened ? annotationFileDisplay(opened) : undefined;
  const closeOpened = useCallback(() => {
    if (opened && editingId === opened.id) onUpdate(opened, comment);
    setEditingId(undefined);
    setOpenedId(undefined);
  }, [comment, editingId, onUpdate, opened]);
  const cancelOpened = useCallback(() => {
    setEditingId(undefined);
    setOpenedId(undefined);
  }, []);
  useEscapeClose(cancelOpened, Boolean(opened));
  useEffect(() => {
    if (!opened) return;
    const closeWhenPointerLeavesCard = (event: PointerEvent) => {
      if (event.target instanceof Node && !rootRef.current?.contains(event.target)) closeOpened();
    };
    document.addEventListener('pointerdown', closeWhenPointerLeavesCard, true);
    return () => document.removeEventListener('pointerdown', closeWhenPointerLeavesCard, true);
  }, [closeOpened, opened]);
  if (!annotations.length) return null;
  return <div ref={rootRef} className="agent-composer-annotations" aria-label={`已添加的引用 ${annotations.length} 条`}>
    {annotations.map((annotation, index) => {
      const file = annotationFileDisplay(annotation);
      const referenceName = annotationReferenceName(annotation, index, currentBindingId);
      return <span key={annotation.id} className="agent-conversation-reference">
        <button type="button" className="agent-attachment-open" title={file ? `${file.path} · ${file.range}` : '查看、定位或编辑评论'} aria-expanded={openedId === annotation.id} onClick={() => {
          if (openedId === annotation.id) { closeOpened(); return; }
          setComment(annotation.comment);
          setEditingId(undefined);
          setOpenedId(annotation.id);
        }}>{file ? <FileText size={14}/> : <Quote size={14}/>}<em>{file ? `${file.filename} · ${file.range}` : referenceName}</em></button>
        <button type="button" className="agent-attachment-remove" aria-label={`移除${referenceName}`} onClick={() => { setOpenedId(current => current === annotation.id ? undefined : current); setEditingId(current => current === annotation.id ? undefined : current); onRemove(annotation); }}>×</button>
      </span>;
    })}
    {opened && <article className="agent-composer-annotation-card" role="dialog" aria-label={`${annotationReferenceName(opened, openedIndex, currentBindingId)} 详情`}>
      <header><span>{openedFile ? <FileText size={13}/> : <Quote size={13}/>}{annotationReferenceName(opened, openedIndex, currentBindingId)}</span><button type="button" aria-label="关闭引用并保存评论" onClick={closeOpened}>×</button></header>
      <small title={openedFile?.path}>{openedFile ? `文件内容 · ${openedFile.filename} · ${openedFile.range}` : '会话文本'}</small>
      {typeof opened.anchor.quote === 'string' && opened.anchor.quote && <blockquote>{opened.anchor.quote}</blockquote>}
      {editingId === opened.id ? <textarea className="agent-composer-annotation-comment" aria-label="编辑注释评论" placeholder="可选：写下你的评论…" value={comment} onChange={event => setComment(event.target.value)} onKeyDown={event => {
        if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
        event.preventDefault();
        closeOpened();
      }}/> : <button type="button" className="agent-composer-annotation-comment-display" title="双击编辑评论" onDoubleClick={() => { setComment(opened.comment); setEditingId(opened.id); }}>{opened.comment || '双击添加评论'}</button>}
      <footer><button type="button" onClick={() => { if (editingId === opened.id) onUpdate(opened, comment); onLocate(opened); }}>定位原文</button></footer>
    </article>}
  </div>;
}
interface BoundQueuedMessage extends QueuedMessage {
  bindingId: string;
}
interface ConversationDraft { id: string; workDirectoryId?: string; displayName: string; capabilityVersionIds?: string[]; credentialIds?: string[]; }
interface BootstrapRecovery {
  draft: ConversationDraft;
  message: QueuedMessage;
  providerId: string;
  modelName: string;
  reasoningEffort: string | null;
  attempts: number;
}
interface ConversationDraftRecovery {
  draft: ConversationDraft;
  content: string;
  attachments: AgentAttachment[];
  references: ConversationReference[];
  workspaceReferences?: AgentWorkspaceReference[];
  annotations: AgentConversationAnnotation[];
  providerId: string;
  modelName: string;
  reasoningEffort: string | null;
}
interface ComposerDraftRecovery {
  content: string;
  attachments: AgentAttachment[];
  references: ConversationReference[];
  workspaceReferences: AgentWorkspaceReference[];
  annotations: AgentConversationAnnotation[];
}
interface ComposerSubmissionRecovery {
  message: QueuedMessage;
  restored: boolean;
}
interface ConversationDraftPersistence {
  draft: ConversationDraft;
  storageKey: string;
  providerId: string;
  modelName: string;
  reasoningEffort: string | null;
}

function conversationDraftHasContent(recovery: ConversationDraftRecovery): boolean {
  return Boolean(recovery.content.trim() || recovery.attachments.length || recovery.references.length
    || recovery.workspaceReferences?.length || recovery.annotations.length);
}

type LocalMessageProjectionState = 'queued' | 'submitting' | 'accepted' | 'ambiguous';
interface LocalMessageProjection {
  submissionId: string;
  scope: string;
  renderKey: string;
  canonicalEventId?: string;
  confirmationExpiresAt?: number;
  formalEventObserved?: boolean;
  /** The user event whose branch this projection replaces, if any. */
  replacedEventId?: string;
  state: LocalMessageProjectionState;
  event: OpenHandsConversationEvent;
  formalEventIdsAtSubmission: Set<string>;
}
interface PendingSubmissionConfirmation {
  submissionId: string;
  bindingId: string;
  cursor: string;
  expiresAt: number;
}
interface ForegroundTurn {
  submittedAt: number;
  submissionId: string;
  bindingId: string;
  cursor?: string;
}
interface ScopedConversationEvent {
  scope: string;
  event: OpenHandsConversationEvent;
}
interface ConversationSource {
  id: string;
  kind: 'url' | 'file' | 'image';
  origin: 'input' | 'output';
  label: string;
  url?: string;
  workspacePath?: string;
  attachment?: AgentAttachment;
  pending?: boolean;
}

function markSessionPerformance(phase: 'selected' | 'events-ready' | 'workspace-ready'): void {
  // Browser Performance Timeline is a local diagnostic only. It intentionally
  // contains no workspace, conversation, user, path, or message identifier.
  if (typeof performance !== 'undefined' && typeof performance.mark === 'function') {
    performance.mark(`${SESSION_PERFORMANCE_MARK_PREFIX}${phase}`);
  }
}

async function copyTextToClipboard(value: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return;
    } catch {
      // Embedded or permission-restricted browsers can still permit the
      // user-gesture fallback below.
    }
  }
  const textarea = document.createElement('textarea');
  textarea.value = value;
  textarea.setAttribute('readonly', '');
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  document.body.append(textarea);
  textarea.select();
  const copied = document.execCommand('copy');
  textarea.remove();
  if (!copied) throw new Error('Clipboard is unavailable');
}

type RuntimeTaskStatus = 'RUNNING' | 'COMPLETED' | 'ERROR';
interface RuntimeTaskProjection {
  id: string;
  actionEventId: string;
  toolCallId?: string;
  taskId?: string;
  subagentType: string;
  description?: string;
  startedAt?: string;
  finishedAt?: string;
  status: RuntimeTaskStatus;
  avatarSlot: SubagentAvatarSlot;
  outcome?: unknown;
  lastEventType?: string;
  lastEventAt?: string;
  lastEventSummary?: string;
  usage?: RuntimeTaskUsageSnapshot;
  control?: RuntimeTaskControlSnapshot;
  /** Parent failed before this Task returned; native readiness may have no terminal event. */
  parentTerminal?: { eventId?: string; at?: string };
}

function parentUserEventId(event: OpenHandsConversationEvent, byId: ReadonlyMap<string, OpenHandsConversationEvent>): string | undefined {
  const visited = new Set<string>();
  let current: OpenHandsConversationEvent | undefined = event;
  while (current && !visited.has(current.id)) {
    visited.add(current.id);
    if (current.event_type === 'MESSAGE' && ['user', 'human'].includes(String(current.payload.source ?? '').toLowerCase())) return current.id;
    const parentId: string | null | undefined = current.payload.parent_id;
    current = parentId ? byId.get(parentId) : undefined;
  }
  return undefined;
}

function isTaskSpecificAgentError(event: OpenHandsConversationEvent): boolean {
  if (event.event_type !== 'ERROR') return false;
  const isAgentError = event.payload.event_name === 'AgentErrorEvent'
    || event.payload.source_type === 'AgentErrorEvent';
  return isAgentError;
}

/**
 * Build a UI-only projection from the formal OpenHands Task lifecycle.
 * The action/observation relationship is always the formal action_id or
 * tool_call_id; event order and text are deliberately never used as a join.
 */
function runtimeTasksFromEvents(events: OpenHandsConversationEvent[], usageSnapshots: RuntimeTaskUsageSnapshot[] = [], controlSnapshots: RuntimeTaskControlSnapshot[] = []): RuntimeTaskProjection[] {
  const avatarSlots = subagentAvatarSlots(events);
  const byEventId = new Map(events.map(event => [event.id, event]));
  const tasks = new Map<string, RuntimeTaskProjection>();
  const byTaskAction = new Map<string, RuntimeTaskProjection>();
  const byToolCall = new Map<string, RuntimeTaskProjection>();
  for (const event of events) {
    const task = event.payload.runtime_task;
    if (!task || task.phase !== 'REQUESTED') continue;
    const actionEventId = task.action_event_id || event.id;
    if (!actionEventId || tasks.has(actionEventId)) continue;
    const item: RuntimeTaskProjection = {
      id: actionEventId, actionEventId, toolCallId: task.tool_call_id || undefined,
      subagentType: task.subagent_type || 'general-purpose',
      description: typeof task.description === 'string' ? task.description : undefined,
      startedAt: typeof event.payload.timestamp === 'string' ? event.payload.timestamp : undefined,
      status: 'RUNNING',
      avatarSlot: avatarSlots.get(actionEventId) ?? 'orbit',
      lastEventType: 'TaskAction',
      lastEventAt: typeof event.payload.timestamp === 'string' ? event.payload.timestamp : undefined,
      lastEventSummary: task.description || `调用 ${task.subagent_type || 'general-purpose'} 子智能体`,
    };
    tasks.set(actionEventId, item);
    byTaskAction.set(actionEventId, item);
    byTaskAction.set(event.id, item);
    if (typeof event.payload.action_id === 'string' && event.payload.action_id) {
      byTaskAction.set(event.payload.action_id, item);
    }
    if (item.toolCallId) byToolCall.set(item.toolCallId, item);
  }
  for (const event of events) {
    const task = event.payload.runtime_task;
    if (!task || (task.phase !== 'COMPLETED' && task.phase !== 'ERROR')) continue;
    const item = tasks.get(task.action_event_id)
      ?? (task.tool_call_id ? byToolCall.get(task.tool_call_id) : undefined);
    if (!item) continue;
    item.status = task.phase === 'COMPLETED' ? 'COMPLETED' : 'ERROR';
    item.taskId = task.task_id || item.taskId;
    item.subagentType = task.subagent_type || item.subagentType;
    item.finishedAt = typeof event.payload.timestamp === 'string' ? event.payload.timestamp : item.finishedAt;
    item.outcome = task.outcome;
    item.lastEventType = 'TaskObservation';
    item.lastEventAt = item.finishedAt;
    const observationSummary = taskOutcomeText(task.outcome);
    item.lastEventSummary = observationSummary
      ? observationSummary.slice(0, 240)
      : task.status ? `Task ${task.status}` : '子智能体已返回结果';
  }
  for (const event of events) {
    if (!isTaskSpecificAgentError(event)) continue;
    const toolCallId = typeof event.payload.tool_call_id === 'string' ? event.payload.tool_call_id : '';
    const parentId = typeof event.payload.parent_id === 'string' ? event.payload.parent_id : '';
    const actionId = typeof event.payload.action_id === 'string' ? event.payload.action_id : '';
    const item = (parentId ? byTaskAction.get(parentId) : undefined)
      ?? (actionId ? byTaskAction.get(actionId) : undefined)
      ?? (toolCallId ? byToolCall.get(toolCallId) : undefined);
    if (!item) continue;
    item.status = 'ERROR';
    item.finishedAt = typeof event.payload.timestamp === 'string' ? event.payload.timestamp : item.finishedAt;
    item.outcome = { is_error: true, content: event.payload.content };
    item.lastEventType = 'AgentErrorEvent';
    item.lastEventAt = item.finishedAt;
    item.lastEventSummary = '子任务调用失败，Agent 正在重试';
  }
  const usageByTaskId = new Map(usageSnapshots.map(snapshot => [snapshot.task_id, snapshot]));
  const controlByAction = new Map(controlSnapshots.map(snapshot => [snapshot.action_event_id, snapshot]));
  const controlByTool = new Map(controlSnapshots.map(snapshot => [snapshot.tool_call_id, snapshot]));
  for (const item of tasks.values()) {
    if (item.taskId) item.usage = usageByTaskId.get(item.taskId);
    item.control = controlByAction.get(item.actionEventId)
      ?? (item.toolCallId ? controlByTool.get(item.toolCallId) : undefined);
    if (item.status !== 'RUNNING') continue;
    const action = byEventId.get(item.actionEventId);
    if (!action) continue;
    const userEventId = parentUserEventId(action, byEventId);
    if (!userEventId) continue;
    const terminal = events.find(event => event.event_type === 'ERROR'
      && !isTaskSpecificAgentError(event)
      && parentUserEventId(event, byEventId) === userEventId);
    if (terminal) item.parentTerminal = {
      eventId: terminal.id,
      at: typeof terminal.payload.timestamp === 'string' ? terminal.payload.timestamp : undefined,
    };
  }
  return [...tasks.values()].sort((left, right) => (right.startedAt || '').localeCompare(left.startedAt || ''));
}

function runtimeTaskStatus(task: RuntimeTaskProjection, sessionStopped = false): string {
  if (sessionStopped && task.status === 'RUNNING') return '会话已停止，结果未返回';
  if (task.parentTerminal && task.status === 'RUNNING') return '主会话异常结束，结果未返回';
  if (task.status === 'COMPLETED') return '已完成';
  if (task.status === 'ERROR') return '失败';
  const control = task.control?.control_state;
  if (control === 'INTERRUPT_CONFIRMING') return '正在确认中断';
  if (control === 'INTERRUPT_CONFIRMED') return '中断已确认，结果未返回';
  if (control === 'RUNTIME_REPLACING') return 'Runtime 恢复中';
  if (control === 'RECOVERED') return 'Runtime 已恢复，结果未确认';
  if (control === 'TIMEOUT_CHECKED') return '超时已处理，等待结果';
  if (control === 'RECOVERY_FAILED' || control === 'WATCHDOG_FAILED' || control === 'INTERRUPT_CONFIRMATION_FAILED') return '处理失败';
  if (task.control?.deadline_at && Date.parse(task.control.deadline_at) <= Date.now()) return '长时间无新事件';
  return '运行中';
}

function runtimeTaskIsActive(task: RuntimeTaskProjection, sessionStopped = false): boolean {
  if (task.status !== 'RUNNING') return false;
  if (sessionStopped) return false;
  if (task.parentTerminal) return false;
  return !['INTERRUPT_CONFIRMED', 'RECOVERED', 'RECOVERY_FAILED', 'WATCHDOG_FAILED', 'INTERRUPT_CONFIRMATION_FAILED'].includes(
    task.control?.control_state ?? '',
  );
}

function RuntimeTaskGlyph({ task, size = 15, sessionStopped = false }: { task: RuntimeTaskProjection; size?: number; sessionStopped?: boolean }) {
  const status = task.status === 'COMPLETED'
    ? 'completed'
    : runtimeTaskIsActive(task, sessionStopped) ? 'running' : 'error';
  return <SubagentAvatar slot={task.avatarSlot} status={status} size={size}/>;
}

function definitionStrings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string' && item.trim().length > 0)
    : [];
}

function taskOutcomeText(value: unknown): string | undefined {
  if (!value || typeof value !== 'object') return undefined;
  const outcome = value as { content?: unknown };
  const content = outcome.content;
  if (typeof content === 'string') return content.trim().slice(0, 1_000) || undefined;
  if (!Array.isArray(content)) return undefined;
  return content.map(item => {
    if (!item || typeof item !== 'object') return '';
    const record = item as { text?: unknown };
    return typeof record.text === 'string' ? record.text : '';
  }).filter(Boolean).join('\n').slice(0, 1_000) || undefined;
}

function RuntimeTaskRecord({ task, definitions, sessionStopped }: {
  task: RuntimeTaskProjection; definitions: CapabilityAsset[]; sessionStopped?: boolean;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (task.status !== 'RUNNING' || task.parentTerminal) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [task.parentTerminal, task.status]);
  const definition = definitions.find(item => item.capability_type === 'AGENT_DEFINITION' && item.capability_key === task.subagentType);
  const document = definition?.document && typeof definition.document === 'object' ? definition.document : {};
  const record = document as Record<string, unknown>;
  const tools = definitionStrings(record.tools);
  const skills = definitionStrings(record.skills);
  const outcome = taskOutcomeText(task.outcome);
  const nativeDefinition = !definition;
  const startedAt = task.startedAt ? Date.parse(task.startedAt) : NaN;
  const controlStopsClock = sessionStopped || Boolean(task.parentTerminal) || ['INTERRUPT_CONFIRMED', 'RECOVERED', 'RECOVERY_FAILED', 'WATCHDOG_FAILED', 'INTERRUPT_CONFIRMATION_FAILED'].includes(task.control?.control_state ?? '');
  const finishedAt = task.finishedAt
    ? Date.parse(task.finishedAt)
    : task.parentTerminal?.at
      ? Date.parse(task.parentTerminal.at)
      : controlStopsClock && task.control?.updated_at
        ? Date.parse(task.control.updated_at)
        : now;
  const elapsedSeconds = Number.isFinite(startedAt) && Number.isFinite(finishedAt)
    ? Math.max(0, Math.floor((finishedAt - startedAt) / 1000))
    : undefined;
  const elapsedLabel = elapsedSeconds === undefined
    ? '未知'
    : `${Math.floor(elapsedSeconds / 60)}分 ${String(elapsedSeconds % 60).padStart(2, '0')}秒`;
  const usage = task.usage;
  return <section className="agent-subagent-record" aria-label={`${task.subagentType} 任务详情`}>
      <header><div><span className="eyebrow">SUBAGENT</span><h2>{task.subagentType}</h2><p>{runtimeTaskStatus(task, sessionStopped)}{task.taskId ? ` · ${task.taskId}` : ''}</p></div></header>
      <section><h3>本次任务</h3><dl><dt>状态</dt><dd className={`agent-subagent-status ${runtimeTaskIsActive(task, sessionStopped) ? 'running' : task.status === 'COMPLETED' ? 'completed' : 'error'}`}>{runtimeTaskStatus(task, sessionStopped)}</dd><dt>任务说明</dt><dd>{task.description || 'OpenHands 未提供任务摘要。'}</dd><dt>子智能体类型</dt><dd><code>{task.subagentType}</code></dd><dt>模型请求策略</dt><dd>单次最长 {MODEL_REQUEST_TIMEOUT_SECONDS} 秒；单次调用最多 {MODEL_REQUEST_MAX_RETRIES} 次总尝试</dd><dt>子任务墙钟耗时</dt><dd title="从正式 TaskAction 到当前时间或正式 TaskObservation（或所属主会话的正式错误）的经过时间；包含模型调用、重试等待和工具执行。">{elapsedLabel}</dd>{task.startedAt && <><dt>开始时间</dt><dd>{new Date(task.startedAt).toLocaleString('zh-CN')}</dd></>}{task.finishedAt && <><dt>结束时间</dt><dd>{new Date(task.finishedAt).toLocaleString('zh-CN')}</dd></>}{task.parentTerminal?.at && <><dt>主会话异常时间</dt><dd>{new Date(task.parentTerminal.at).toLocaleString('zh-CN')}</dd></>}{task.lastEventType && <><dt>最近事件</dt><dd>{task.lastEventType}{task.lastEventAt ? ` · ${new Date(task.lastEventAt).toLocaleString('zh-CN')}` : ''}</dd></>}{task.lastEventSummary && <><dt>最近事件摘要</dt><dd>{task.lastEventSummary}</dd></>}{task.control && <><dt>平台处理</dt><dd>{task.control.control_state}{task.control.updated_at ? ` · ${new Date(task.control.updated_at).toLocaleString('zh-CN')}` : ''}</dd>{task.control.deadline_at && <><dt>观察截止</dt><dd>{new Date(task.control.deadline_at).toLocaleString('zh-CN')}</dd></>}{task.control.last_error && <><dt>处理错误</dt><dd>{task.control.last_error}</dd></>}</>}</dl><p className="agent-subagent-note">OpenHands 当前只发布 Task 的开始、结果和终态错误；模型重试由同一次调用内部真实上报，不追加用户消息，也不会由前端计时猜测次数。{task.parentTerminal && ' 主会话已正式异常结束，但 OpenHands 未发布这个子任务的结果，因此不会把它伪装成子任务失败。'}</p></section>
      {usage && <section><h3>用量</h3><dl><dt>模型</dt><dd><code>{usage.model_name}</code></dd><dt>累计 Token</dt><dd>{(usage.prompt_tokens + usage.completion_tokens + usage.cache_read_tokens + usage.cache_write_tokens + usage.reasoning_tokens).toLocaleString('zh-CN')}</dd><dt>输入 / 输出</dt><dd>{usage.prompt_tokens.toLocaleString('zh-CN')} / {usage.completion_tokens.toLocaleString('zh-CN')}</dd><dt>推理 Token</dt><dd>{usage.reasoning_tokens.toLocaleString('zh-CN')}</dd><dt>缓存读 / 写</dt><dd>{usage.cache_read_tokens.toLocaleString('zh-CN')} / {usage.cache_write_tokens.toLocaleString('zh-CN')}</dd><dt>当前轮 Token</dt><dd>{usage.per_turn_tokens.toLocaleString('zh-CN')}</dd><dt>上下文窗口</dt><dd>{usage.context_window.toLocaleString('zh-CN')}</dd><dt>累计费用</dt><dd>${usage.accumulated_cost.toFixed(6)}</dd></dl></section>}
      <section><h3>子智能体定义</h3>{nativeDefinition ? <p className="agent-subagent-note">这是 OpenHands 原生 <code>{task.subagentType}</code> 类型。当前正式事件未携带可版本化的 FlowWeave Agent Definition，因此不会把它伪装成自定义定义。</p> : <><p>{definition.description || '已发布的 FlowWeave Agent Definition。'}</p><dl><dt>已发布版本</dt><dd>{definition.version}</dd><dt>内容摘要</dt><dd><code>{definition.content_hash.slice(0, 16)}</code></dd>{tools.length > 0 && <><dt>允许工具</dt><dd>{tools.join('、')}</dd></>}{skills.length > 0 && <><dt>技能</dt><dd>{skills.join('、')}</dd></>}</dl><p className="agent-subagent-note">此处展示当前可读取的已发布定义。会话运行时使用的定义版本由 OpenHands 创建请求冻结，事件未提供版本 ID 时不据此声称两者相同。</p></>}</section>
      {outcome && <section><h3>执行结果</h3><pre>{outcome}</pre></section>}
    </section>
}

function RuntimeTaskTab({ tasks, definitions, selectedTaskId, onSelect, sessionStopped = false }: {
  tasks: RuntimeTaskProjection[]; definitions: CapabilityAsset[]; selectedTaskId?: string; onSelect: (taskId: string) => void; sessionStopped?: boolean;
}) {
  const running = tasks.filter(task => runtimeTaskIsActive(task, sessionStopped)).length;
  const selectedTask = tasks.find(task => task.id === selectedTaskId) ?? tasks[0];
  if (!selectedTask) return <div className="agent-drawer-empty"><b>暂无子智能体记录</b><span>本会话出现 OpenHands TaskAction 后，记录会显示在这里。</span></div>;
  return <section className="agent-subagent-tab" aria-label="子智能体记录">
    {sessionStopped && <div className="agent-subagent-session-notice" role="status"><Check size={15}/><span><b>会话已暂停</b><small>本次会话中的子智能体均已停止等待，尚未返回的结果不会继续生成。</small></span></div>}
    {!sessionStopped && tasks.some(task => task.parentTerminal && task.status === 'RUNNING') && <div className="agent-subagent-session-notice" role="status"><CircleDot size={15}/><span><b>主会话已异常结束</b><small>未返回结果的子智能体不再显示为运行中；该状态不表示子任务已完成或自身失败。</small></span></div>}
    <aside className="agent-subagent-task-list"><header><div><span className="eyebrow">SUBAGENTS</span><b>子智能体记录</b></div><span className={running ? 'running' : ''}>{running ? `${running} 个运行中` : `${tasks.length} 个任务`}</span></header><div>{tasks.map(task => <button type="button" key={task.id} className={task.id === selectedTask.id ? 'active' : ''} aria-current={task.id === selectedTask.id ? 'true' : undefined} onClick={() => onSelect(task.id)}><RuntimeTaskGlyph task={task} size={13} sessionStopped={sessionStopped}/><span><b>{task.description || task.subagentType}</b><small>{task.subagentType} · {runtimeTaskStatus(task, sessionStopped)}</small></span><ChevronRight size={14}/></button>)}</div></aside>
    <RuntimeTaskRecord task={selectedTask} definitions={definitions} sessionStopped={sessionStopped}/>
  </section>;
}

interface WorkspaceConversationGroupProps {
  groupId: string;
  label: string;
  children: (visibleCount: number) => ReactNode;
  conversationCount: number;
  hasMore?: boolean;
  loadingMore?: boolean;
  onLoadMore?: () => Promise<void>;
  draggable?: boolean;
  dragging?: boolean;
  dropPosition?: 'before' | 'after';
  onPointerDragStart?: (event: React.PointerEvent<HTMLElement>) => void;
  collapsed?: boolean;
  onCollapsedChange?: (collapsed: boolean) => void;
  canCreateConversation?: boolean;
  onCreateConversation?: () => void;
  onConfigureSession?: () => void;
  onEdit?: () => void;
  onArchive?: () => void;
  onDetach?: () => void;
  onDelete?: () => void;
  restoredConversationCount?: number;
  onRestoredConversationsVisible?: () => void;
  onOpenWorkspaceTools?: () => void;
}

function sessionQueryKey(host: AgentSessionHost, resource: string, ...identifiers: Array<string | undefined>) {
  return host.queryKey(resource, ...identifiers);
}

function childConversationsQueryKey(host: AgentSessionHost, workspaceId: string, parentId?: string, userId = getAgentSessionCacheIdentity()) {
  return sessionQueryKey(host, 'children', workspaceId, parentId, userId);
}

function isMissingConversationError(error: unknown): error is ApiError {
  return error instanceof ApiError
    && error.status === 404
    && error.code === 'AGENT_CONVERSATION_NOT_FOUND';
}

function isChildMainRouteError(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 409 && error.code === 'AGENT_CHILD_REQUIRES_PARENT';
}

function conversationIsRunning(executionStatus: string | null | undefined): boolean {
  return [
    'starting', 'running', 'executing', 'stopping',
    'waiting_for_confirmation', 'pausing', 'resuming',
  ].includes(executionStatus?.trim().toLowerCase() ?? '');
}

function conversationHasReachedTerminalState(executionStatus: string | null | undefined): boolean {
  // OpenHands writes a formal ConversationErrorEvent before ending a failed
  // run as `error`. Since that native state is ready for a later explicit
  // message, it must clear any earlier local sending transition too.
  return ['idle', 'completed', 'stopped', 'finished', 'error', 'stuck', 'waiting_for_user_input'].includes(
    executionStatus?.trim().toLowerCase() ?? '',
  );
}

function isRecoverableGatewayFailure(event: OpenHandsConversationEvent): boolean {
  if (!isOpenHandsConversationTerminalError(event)) return false;
  const classification = event.payload.classification;
  if (typeof classification !== 'object' || classification === null || Array.isArray(classification)) {
    return false;
  }
  const values = classification as Record<string, unknown>;
  // OpenHands reserves `transient` for short-lived transport/provider faults:
  // timeouts, connection loss, 502/503/504-style gateway failures and empty
  // responses. Quota, rate-limit, auth, config and context errors are separate
  // kinds, even when their own retryable flag is true.
  return values.kind === 'transient' && values.retryable === true;
}

const MAX_BOOTSTRAP_RECONCILIATION_ATTEMPTS = 3;
const TERMINAL_EVENT_RECONCILIATION_MS = 8_000;
const TERMINAL_EVENT_RETRY_INTERVAL_MS = 250;


interface SidebarCollapsePreferences {
  groups: string[];
  pinned: boolean;
}

function readSidebarCollapsePreferences(storageKey: string | undefined): SidebarCollapsePreferences {
  try {
    const stored = storageKey ? JSON.parse(localStorage.getItem(storageKey) ?? 'null') : null;
    return {
      groups: Array.isArray(stored?.groups) ? stored.groups.filter((id: unknown): id is string => typeof id === 'string') : [],
      pinned: stored?.pinned === true,
    };
  } catch {
    return { groups: [], pinned: false };
  }
}

function WorkspaceConversationGroup({ groupId, label, children, conversationCount, hasMore = false, loadingMore = false, onLoadMore, draggable = false, dragging = false, dropPosition, onPointerDragStart, collapsed = false, onCollapsedChange, canCreateConversation = false, onCreateConversation, onConfigureSession, onEdit, onArchive, onDetach, onDelete, restoredConversationCount = 0, onRestoredConversationsVisible, revealConversationIndex, selectedConversationIndex, onRevealConversation, onOpenWorkspaceTools }: WorkspaceConversationGroupProps & { revealConversationIndex?: number; selectedConversationIndex?: number; onRevealConversation?: () => void }) {
  const [visibleCount, setVisibleCount] = useState(3);
  const collapseClickTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(collapseClickTimer.current), []);
  const [actionsOpen, setActionsOpen] = useState(false);
  const actionsRef = useRef<HTMLDivElement>(null);
  const actionsMenuRef = useRef<HTMLDivElement>(null);
  const actionsTriggerRef = useRef<HTMLButtonElement>(null);
  const initializedItemCount = useRef(false);
  const previousConversationCount = useRef(conversationCount);
  const contentId = `agent-workspace-group-${groupId}`;
  useEscapeClose(() => setActionsOpen(false), actionsOpen);
  useEffect(() => {
    if (!initializedItemCount.current) {
      if (conversationCount > 0) initializedItemCount.current = true;
      previousConversationCount.current = conversationCount;
      return;
    }
    const added = conversationCount - previousConversationCount.current;
    previousConversationCount.current = conversationCount;
    // A restore may arrive in the first refreshed page without changing its
    // size. Count it once below, while retaining normal creation pagination.
    const nonRestoredAdded = Math.max(0, added - restoredConversationCount);
    // A newly created conversation must extend the current visible list rather
    // than displacing the old third row. Manual pagination naturally does the
    // same when its page arrives.
    if (nonRestoredAdded > 0 && !collapsed) setVisibleCount(current => current + nonRestoredAdded);
  }, [collapsed, conversationCount, restoredConversationCount]);
  useEffect(() => {
    if (!restoredConversationCount || collapsed) return;
    setVisibleCount(current => current + restoredConversationCount);
    onRestoredConversationsVisible?.();
    if (hasMore && !loadingMore) void onLoadMore?.();
  }, [collapsed, hasMore, loadingMore, onLoadMore, onRestoredConversationsVisible, restoredConversationCount]);
  useEffect(() => {
    if (revealConversationIndex === undefined) return;
    if (collapsed) onCollapsedChange?.(false);
    setVisibleCount(current => Math.max(current, revealConversationIndex + 1));
  }, [collapsed, onCollapsedChange, revealConversationIndex]);
  useEffect(() => {
    if (collapsed || selectedConversationIndex === undefined) return;
    setVisibleCount(current => Math.max(current, selectedConversationIndex + 1));
  }, [collapsed, selectedConversationIndex]);
  useLayoutEffect(() => {
    if (revealConversationIndex === undefined || collapsed || visibleCount <= revealConversationIndex) return;
    onRevealConversation?.();
  }, [collapsed, onRevealConversation, revealConversationIndex, visibleCount]);
  useEffect(() => {
    if (!actionsOpen) return;
    const close = (event: PointerEvent) => {
      if (event.target instanceof Node && !actionsRef.current?.contains(event.target) && !actionsMenuRef.current?.contains(event.target)) setActionsOpen(false);
    };
    window.addEventListener('pointerdown', close);
    return () => {
      window.removeEventListener('pointerdown', close);
    };
  }, [actionsOpen]);

  const toggleCollapsed = () => {
    if (!collapsed) setVisibleCount(3);
    else if (selectedConversationIndex !== undefined) setVisibleCount(current => Math.max(current, selectedConversationIndex + 1));
    onCollapsedChange?.(!collapsed);
  };
  const toggleLabel = `${collapsed ? '展开' : '收起'}工作区 ${label}`;
  const hasOverflowActions = Boolean(onConfigureSession || onEdit || onArchive || onDetach || onDelete);
  const menu = actionsOpen && <ViewportPopover anchor={() => actionsTriggerRef.current} gap={3} ref={actionsMenuRef} role="menu" className="agent-workspace-group-actions-menu" aria-label={`工作区操作菜单：${label}`} onPointerDown={event => event.stopPropagation()}>
    {onConfigureSession && <button type="button" role="menuitem" onClick={() => { onConfigureSession(); setActionsOpen(false); }}><Boxes size={13}/>会话配置</button>}
    {onArchive && <button type="button" role="menuitem" onClick={() => { onArchive(); setActionsOpen(false); }}><Archive size={13}/>归档</button>}
    {onEdit && <button type="button" role="menuitem" onClick={() => { onEdit(); setActionsOpen(false); }}><Settings size={13}/>编辑</button>}
    {onDetach && <button type="button" role="menuitem" onClick={() => { onDetach(); setActionsOpen(false); }}><Unlink size={13}/>移除</button>}
    {onDelete && <button type="button" className="danger" role="menuitem" onClick={() => { onDelete(); setActionsOpen(false); }}><Trash2 size={13}/>删除</button>}
  </ViewportPopover>;
  return <section data-workspace-group-id={groupId} data-work-directory-id={draggable ? groupId : undefined} className={`agent-workspace-group${collapsed ? ' collapsed' : ''}${dragging ? ' dragging' : ''}${dropPosition ? ` drop-${dropPosition}` : ''}`}>
    <header onPointerDown={draggable ? onPointerDragStart : undefined}>
      <button type="button" className="agent-workspace-group-toggle" aria-label={toggleLabel} aria-expanded={!collapsed} aria-controls={contentId} onClick={event => {
        clearTimeout(collapseClickTimer.current);
        if (!onOpenWorkspaceTools || event.detail === 0) { toggleCollapsed(); return; }
        if (event.detail === 1) collapseClickTimer.current = setTimeout(toggleCollapsed, 350);
      }} onDoubleClick={() => { clearTimeout(collapseClickTimer.current); onOpenWorkspaceTools?.(); }} title={onOpenWorkspaceTools ? `双击打开 ${label} 的文件和终端` : undefined}>
        <Folder size={14}/><span>{label}</span>
      </button>
      {(hasOverflowActions || onCreateConversation) && <div ref={actionsRef} className="agent-workspace-group-actions" onPointerDown={event => event.stopPropagation()}>
        {hasOverflowActions && <button ref={actionsTriggerRef} type="button" className="agent-workspace-group-actions-trigger" aria-label={`工作区操作 ${label}`} title="工作区操作" aria-expanded={actionsOpen} onClick={() => setActionsOpen(current => !current)}><Ellipsis size={15}/></button>}
        {onCreateConversation && <button type="button" className="agent-workspace-group-create" aria-label={`在${label}中新建会话`} title="新建会话" disabled={!canCreateConversation} onClick={onCreateConversation}><Pencil size={15}/></button>}
      </div>}
    </header>
    {menu}
    <div id={contentId} className="agent-workspace-group-content" hidden={collapsed}>
      {children(visibleCount)}
      {hasMore && <button type="button" className="agent-workspace-group-more" disabled={loadingMore} onClick={() => void onLoadMore?.()}>{loadingMore ? '正在加载…' : '展开显示'}</button>}
    </div>
  </section>;
}

function conversationSearchSnippet(content: string, query: string): string {
  const text = content.replace(/\s+/g, ' ').trim();
  const index = text.toLocaleLowerCase().indexOf(query.toLocaleLowerCase());
  if (index < 0) return text.slice(0, 180);
  const start = Math.max(0, index - 56);
  const end = Math.min(text.length, index + query.length + 124);
  return (start ? '…' : '') + text.slice(start, end) + (end < text.length ? '…' : '');
}

function ConversationSearchDialog({ search, hits, hasMore, workDirectories, rootLabel, onClose, onSubmit, onLoadMore, submitting, loadingMore, error, onOpenHit }: {
  error?: string;
  search?: AgentConversationSearch;
  hits: AgentConversationSearch['hits'];
  hasMore: boolean;
  workDirectories: AgentSessionWorkDirectory[];
  rootLabel: string;
  onClose: () => void;
  onSubmit: (query: string, scope: { workDirectoryIds?: string[]; includeRoot: boolean }) => void;
  onLoadMore: () => void;
  submitting: boolean;
  loadingMore: boolean;
  onOpenHit: (bindingId: string, eventId: string) => void;
}) {
  const [query, setQuery] = useState(search?.query ?? '');
  const [pullProgress, setPullProgress] = useState(0);
  const pullAmount = useRef(0);
  const lastPullInput = useRef<number | undefined>(undefined);
  const pullTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const touchPosition = useRef<number | undefined>(undefined);
  const pointerPosition = useRef<number | undefined>(undefined);
  const loadMoreRef = useRef(onLoadMore);
  const pullLocked = useRef(false);
  const resultsElement = useRef<HTMLDivElement>(null);
  const pageAnchor = useRef<{ top: number; count: number } | undefined>(undefined);
  const requestNextPage = () => {
    const element = resultsElement.current;
    if (!element || pullLocked.current) return;
    const region = element.querySelector<HTMLElement>('.search-pull-more');
    pageAnchor.current = {
      top: Math.max(0, element.scrollHeight - (region?.offsetHeight ?? 0) - element.clientHeight),
      count: hits?.length ?? 0,
    };
    pullLocked.current = true;
    pullAmount.current = 0;
    animatedPullRef.current = 0;
    setPullProgress(0);
    setAnimatedPull(0);
    loadMoreRef.current();
  };
  const mouseHeld = useRef(false);
  const finishPullRef = useRef<() => void>(() => undefined);
  const pullInputRef = useRef<(element: HTMLElement, delta: number) => void>(() => undefined);
  useEffect(() => {
    const element = resultsElement.current;
    if (!element) return;
    // React delegates wheel/touchmove as passive listeners. Cancellation must
    // happen here before native scrolling competes with the pull's bottom pin.
    const wheel = (event: WheelEvent) => {
      const atBottom = element.scrollHeight - element.clientHeight - element.scrollTop <= 2;
      if (pullAmount.current > 0 || animatedPullRef.current > 0.001 || (event.deltaY > 0 && atBottom)) event.preventDefault();
      pullInputRef.current(element, event.deltaY);
    };
    const move = (event: TouchEvent) => {
      const position = event.touches[0]?.clientY;
      if (position === undefined || touchPosition.current === undefined) return;
      const delta = touchPosition.current - position;
      const atBottom = element.scrollHeight - element.clientHeight - element.scrollTop <= 2;
      if (pullAmount.current > 0 || animatedPullRef.current > 0.001 || (delta > 0 && atBottom)) event.preventDefault();
      pullInputRef.current(element, delta);
      touchPosition.current = position;
    };
    element.addEventListener('wheel', wheel, { passive: false });
    element.addEventListener('touchmove', move, { passive: false });
    return () => { element.removeEventListener('wheel', wheel); element.removeEventListener('touchmove', move); };
  }, []);
  useEffect(() => {
    const down = () => { mouseHeld.current = true; if (pullTimer.current) clearTimeout(pullTimer.current); };
    const up = () => { mouseHeld.current = false; pointerPosition.current = undefined; finishPullRef.current(); };
    const cancel = () => { mouseHeld.current = false; pointerPosition.current = undefined; pullAmount.current = 0; setPullProgress(0); if (pullTimer.current) clearTimeout(pullTimer.current); };
    window.addEventListener('pointerdown', down);
    window.addEventListener('pointerup', up);
    window.addEventListener('blur', cancel);
    return () => { window.removeEventListener('pointerdown', down); window.removeEventListener('pointerup', up); window.removeEventListener('blur', cancel); };
  }, []);
  const [animatedPull, setAnimatedPull] = useState(0);
  const animatedPullRef = useRef(0);
  useEffect(() => {
    let frame = 0;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    let previous = performance.now();
    const animate = (now: number) => {
      const tracking = touchPosition.current !== undefined || pointerPosition.current !== undefined;
      const step = reduced || tracking ? 1 : 1 - Math.exp(-Math.min(64, now - previous) / 45);
      previous = now;
      const next = animatedPullRef.current + (pullProgress - animatedPullRef.current) * step;
      animatedPullRef.current = Math.abs(next - pullProgress) < 0.001 ? pullProgress : next;
      setAnimatedPull(animatedPullRef.current);
      if (animatedPullRef.current !== pullProgress) frame = requestAnimationFrame(animate);
    };
    frame = requestAnimationFrame(animate);
    return () => cancelAnimationFrame(frame);
  }, [pullProgress]);
  useLayoutEffect(() => {
    const element = resultsElement.current;
    if (!element) return;
    if (pageAnchor.current) {
      const anchor = pageAnchor.current;
      if (element.scrollTop !== anchor.top) element.scrollTop = anchor.top;
      if (!loadingMore && ((hits?.length ?? 0) !== anchor.count || error || !hasMore)) pageAnchor.current = undefined;
      return;
    }
    if (loadingMore || pullLocked.current) return;
    const target = Math.max(0, element.scrollHeight - element.clientHeight);
    if (element.scrollTop !== target && (pullAmount.current > 0 || animatedPull > 0)) element.scrollTop = target;
  }, [animatedPull, loadingMore, hits?.length, error, hasMore]);
  loadMoreRef.current = onLoadMore;
  useEffect(() => {
    if (!loadingMore) {
      pullLocked.current = false;
      pullAmount.current = 0;
      setPullProgress(0);
    }
  }, [loadingMore]);
  useEffect(() => () => { if (pullTimer.current) clearTimeout(pullTimer.current); }, []);
  const pullResults = (element: HTMLElement, delta: number) => {
    if (!hasMore || loadingMore || pullLocked.current || delta === 0) return;
    if (delta > 0 && pullAmount.current === 0 && element.scrollHeight - element.clientHeight - element.scrollTop > 2) return;
    const now = performance.now();
    const elapsed = lastPullInput.current === undefined ? 16 : Math.min(80, now - lastPullInput.current);
    lastPullInput.current = now;
    pullAmount.current = Math.max(0, Math.min(SEARCH_PULL_DISTANCE, pullAmount.current + searchPullDelta(delta, elapsed)));
    setPullProgress(pullAmount.current / SEARCH_PULL_DISTANCE);
    if (pullTimer.current) clearTimeout(pullTimer.current);
    if (touchPosition.current !== undefined || pointerPosition.current !== undefined || mouseHeld.current) return;
    pullTimer.current = setTimeout(() => finishPull(), 420);
  };
  const finishPull = () => {
    lastPullInput.current = undefined;
    if (pullTimer.current) clearTimeout(pullTimer.current);
    if (pullAmount.current >= SEARCH_PULL_THRESHOLD && !pullLocked.current && !loadingMore) {
      requestNextPage();
      return;
    }
    pullAmount.current = 0;
    setPullProgress(0);
  };
  pullInputRef.current = pullResults;
  finishPullRef.current = finishPull;
  const [includeRoot, setIncludeRoot] = useState(true);
  const [selectedWorkDirectoryIds, setSelectedWorkDirectoryIds] = useState<string[]>([]);
  useEscapeClose(onClose);
  useEffect(() => { setQuery(search?.query ?? ''); }, [search?.id, search?.query]);
  useEffect(() => {
    if (search?.work_directory_ids == null) {
      setIncludeRoot(true);
      setSelectedWorkDirectoryIds(workDirectories.map(item => item.id));
      return;
    }
    setIncludeRoot(search.include_root ?? false);
    setSelectedWorkDirectoryIds(search.work_directory_ids);
  }, [search?.id, search?.include_root, search?.work_directory_ids, workDirectories]);
  const state = search?.state;
  const running = state === 'PENDING' || state === 'RUNNING';
  const selectedCount = Number(includeRoot) + selectedWorkDirectoryIds.length;
  const selectableCount = workDirectories.length + 1;
  const allSelected = selectedCount === selectableCount;
  const scopeLabel = allSelected
    ? '全部工作区'
    : selectedCount ? `已选择 ${selectedCount} 个工作区` : '未选择工作区';
  const selectAll = () => {
    setIncludeRoot(true);
    setSelectedWorkDirectoryIds(workDirectories.map(item => item.id));
  };
  const clearAll = () => {
    setIncludeRoot(false);
    setSelectedWorkDirectoryIds([]);
  };
  const toggleDirectory = (id: string) => {
    setSelectedWorkDirectoryIds(current => current.includes(id)
      ? current.filter(item => item !== id)
      : [...new Set([...current, id])]);
  };
  return <div className="agent-conversation-search-backdrop" onPointerDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="agent-conversation-search-dialog" role="dialog" aria-modal="true" aria-labelledby="agent-conversation-search-title">
      <form onSubmit={event => {
        event.preventDefault();
        if (!query.trim() || submitting || running || !selectedCount) return;
        onSubmit(query.trim(), {
          workDirectoryIds: allSelected ? undefined : selectedWorkDirectoryIds,
          includeRoot,
        });
      }}>
        <Search size={21}/><input autoFocus aria-label="搜索会话内容" value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索会话内容…"/><kbd>↵</kbd>
        <button type="button" aria-label="关闭搜索" onClick={onClose}><X size={17}/></button>
      </form>
      <fieldset className="agent-conversation-search-scope" disabled={running || submitting}>
        <legend>选择搜索工作区</legend>
        <div className="agent-conversation-search-scope-header">
          <div><b>搜索范围</b><small>默认全部选择；可点击单个工作区切换。</small></div>
          <div className="agent-conversation-search-scope-actions"><button type="button" onClick={selectAll} disabled={allSelected}>全部选择</button><button type="button" onClick={clearAll} disabled={!selectedCount}>全部取消</button></div>
        </div>
        <div className="agent-conversation-search-scope-cards" role="group" aria-label="搜索工作区范围">
          <button type="button" aria-pressed={includeRoot} className={`agent-conversation-search-scope-card${includeRoot ? ' selected' : ''}`} onClick={() => setIncludeRoot(current => !current)}><Check size={14}/><span><b>{rootLabel}</b></span></button>
          {workDirectories.map(directory => {
            const selectedDirectory = selectedWorkDirectoryIds.includes(directory.id);
            return <button type="button" key={directory.id} aria-pressed={selectedDirectory} className={`agent-conversation-search-scope-card${selectedDirectory ? ' selected' : ''}`} onClick={() => toggleDirectory(directory.id)}><Check size={14}/><span><b>{directory.display_name}</b></span></button>;
          })}
        </div>
        <small className="agent-conversation-search-scope-summary">当前：{scopeLabel}</small>
      </fieldset>
      <header><div><span className="eyebrow">CONVERSATION SEARCH</span><h2 id="agent-conversation-search-title">{search ? '“' + search.query + '”' : '搜索会话'}</h2></div>{running && <span className="agent-conversation-search-state running"><LoaderCircle size={13}/>后台搜索中</span>}{state === 'SUCCEEDED' && <span className="agent-conversation-search-state done"><Check size={13}/>{search?.is_partial ? '已返回最近结果' : '已完成'}</span>}{state === 'FAILED' && <span className="agent-conversation-search-state failed">搜索失败</span>}</header>
      <div ref={resultsElement} className="agent-conversation-search-results" onPointerDown={event => {
        if (event.pointerType !== 'mouse' || event.button !== 0 || (event.target as HTMLElement).closest('button,a,input')) return;
        pointerPosition.current = event.clientY;
        event.currentTarget.setPointerCapture(event.pointerId);
      }} onPointerMove={event => {
        if (pointerPosition.current === undefined) return;
        pullResults(event.currentTarget, pointerPosition.current - event.clientY);
        pointerPosition.current = event.clientY;
      }} onPointerUp={() => { if (pointerPosition.current !== undefined) { pointerPosition.current = undefined; finishPull(); } }} onPointerCancel={() => {
        pointerPosition.current = undefined;
        if (pullTimer.current) clearTimeout(pullTimer.current);
        pullAmount.current = 0;
        setPullProgress(0);
      }} onTouchStart={event => { touchPosition.current = event.touches[0]?.clientY; }} onTouchEnd={() => {
        touchPosition.current = undefined;
        finishPull();
      }} onTouchCancel={() => {
        if (pullTimer.current) clearTimeout(pullTimer.current);
        touchPosition.current = undefined;
        pullAmount.current = 0;
        setPullProgress(0);
      }}>
        {error && !error.includes('超时') && <p role="alert">{error}</p>}
        {!search && <p>输入关键词并按回车。关闭窗口不会取消后台搜索。</p>}
        {running && <p>正在逐个搜索所选工作区会话的原生消息记录。你可以关闭窗口，完成后从左上角按钮重新打开结果。</p>}
        {state === 'FAILED' && <p>{search?.failure_summary || '搜索无法完成，请重新搜索。'}</p>}
        {state === 'SUCCEEDED' && search?.is_partial && <p>{search.partial_summary || '已按最新消息展示可扫描的结果；较早记录尚未扫描。'}</p>}
        {state === 'SUCCEEDED' && !hits?.length && <p>{search?.is_partial ? '搜索结果尚不完整，暂时没有可读取的匹配消息。' : '没有找到包含该内容的会话消息。'}</p>}
        {hits?.map(hit => <button type="button" className="agent-conversation-search-hit" key={hit.binding_id + ':' + hit.event_id} onClick={() => onOpenHit(hit.binding_id, hit.event_id)}>
          <span><b>{hit.title}{hit.archived_at ? ' · 已归档' : ''}</b><small>{hit.source === 'user' || hit.source === 'human' ? '你的消息' : 'Agent 回复'}{hit.timestamp ? ' · ' + new Date(hit.timestamp).toLocaleString() : ''}</small></span><p>{conversationSearchSnippet(hit.content, search?.query ?? '')}</p><ChevronRight size={16}/>
        </button>)}
        {state === 'SUCCEEDED' && (hasMore || loadingMore) && <div className={`search-pull-more${loadingMore ? ' is-loading' : ''}`} style={{ height: loadingMore ? 64 : 150 * (1 - Math.exp(-animatedPull * 2)), flexShrink: 0 }} role="status" aria-label={loadingMore ? '正在加载更多结果' : '继续滚动加载更多结果'}>
          <SearchPullIndicator progress={animatedPull} loading={loadingMore}/>
          <button type="button" className="search-load-keyboard" disabled={loadingMore} onClick={requestNextPage}>{loadingMore ? '正在加载…' : '加载更多结果'}</button>
        </div>}
      </div>
    </section>
  </div>;
}

function ConversationStreamObserver({
  workspaceId, bindingId, enabled, onEvent, onStatus, onReconnect,
}: {
  workspaceId: string;
  bindingId: string;
  enabled: boolean;
  onEvent: (bindingId: string, event: AgentStreamEvent) => void;
  onStatus: (bindingId: string, status: StreamStatus) => void;
  onReconnect?: (bindingId: string) => void;
}) {
  const { subscribe } = useAgentSessionGateway();
  const onEventRef = useRef(onEvent);
  const onStatusRef = useRef(onStatus);
  const onReconnectRef = useRef(onReconnect);
  const connectedRef = useRef(false);
  onEventRef.current = onEvent;
  onStatusRef.current = onStatus;
  onReconnectRef.current = onReconnect;
  useEffect(() => {
    if (!enabled) return;
    connectedRef.current = false;
    return subscribe(
      workspaceId,
      bindingId,
      event => onEventRef.current(bindingId, event),
      status => {
        if (status === 'live') {
          if (connectedRef.current) onReconnectRef.current?.(bindingId);
          connectedRef.current = true;
        }
        onStatusRef.current(bindingId, status);
      },
    );
  }, [bindingId, enabled, subscribe, workspaceId]);
  return null;
}

function WorkspaceConversationChildStatus({ workspaceId, item, activity, activityUpdatedAt, readingChildren }: {
  workspaceId: string;
  item: AgentConversation;
  activity?: AgentChildActivity[];
  activityUpdatedAt: number;
  readingChildren: ReadonlySet<string>;
}) {
  const host = useAgentSessionHost();
  const childrenQuery = useQuery<AgentChildConversation[]>({
    queryKey: childConversationsQueryKey(host, workspaceId, item.id),
    queryFn: skipToken,
  });
  const children = childrenQuery.data && (!activity || childrenQuery.dataUpdatedAt >= activityUpdatedAt)
    ? childrenQuery.data : activity;
  // The workspace pages are cached independently and can outlive an activity
  // entry, including when reading the last unread child removes that entry.
  const unread = children?.filter(child => child.unread && !readingChildren.has(child.id)).length ?? item.child_summary?.unread ?? 0;
  const running = activity?.filter(child => conversationIsRunning(child.execution_status)).length ?? item.child_summary?.running ?? 0;
  if (!running && !unread) return null;
  return <small className="agent-conversation-child-summary"><MessageSquareText size={11}/><span>{running ? `子会话 · ${running} 个运行中` : `子会话 · ${unread} 条未读`}</span></small>;
}

function WorkspaceConversationRow({
  item, childStatus, selectedBindingId, workspaceName, running, possiblyStuck, failed, waitingUserInput, unread, unreadOrigin, pinned, conversationWritable, removing, deleteDisabled, dragging, dropPosition, orderSyncState, onDragStart, onDragOver, onDrop, onDragEnd, onRetryOrder, onSelect, onDoubleClick, onTogglePin, onExport, onMarkUnread, onMarkRead, onAcknowledgeAlert, onArchive, onDelete,
}: {
  item: AgentConversation;
  childStatus?: ReactNode;
  selectedBindingId?: string;
  workspaceName?: string;
  running: boolean;
  possiblyStuck: boolean;
  failed: boolean;
  waitingUserInput?: boolean;
  unread: boolean;
  unreadOrigin?: AgentConversation['unread_origin'];
  pinned: boolean;
  conversationWritable: boolean;
  removing: boolean;
  deleteDisabled: boolean;
  dragging?: boolean;
  dropPosition?: 'before' | 'after';
  orderSyncState?: ConversationOrderSync['state'];
  onDragStart?: (event: React.DragEvent<HTMLButtonElement>) => void;
  onDragOver?: (event: React.DragEvent<HTMLDivElement>) => void;
  onDrop?: (event: React.DragEvent<HTMLDivElement>) => void;
  onDragEnd?: (event: React.DragEvent<HTMLButtonElement>) => void;
  onRetryOrder?: () => void;
  onSelect: () => void;
  onDoubleClick?: () => void;
  onTogglePin: () => void;
  onExport: () => void;
  onMarkUnread: () => void;
  onMarkRead?: () => void;
  onAcknowledgeAlert?: () => void;
  onArchive?: () => void;
  onDelete?: () => void;
}) {
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number }>();
  const showRunningAlert = unread && unreadOrigin === 'SYSTEM' && possiblyStuck && running && !failed;
  const showFailedUnreadAlert = unread && unreadOrigin === 'SYSTEM' && failed;
  const showAlert = showRunningAlert || showFailedUnreadAlert;
  useEscapeClose(() => setContextMenu(undefined), Boolean(contextMenu));
  useEffect(() => {
    if (!contextMenu) return;
    const close = () => setContextMenu(undefined);
    window.addEventListener('pointerdown', close);
    return () => { window.removeEventListener('pointerdown', close); };
  }, [contextMenu]);
  const selected = item.id === selectedBindingId;
  return <div data-conversation-binding-id={item.id} className={`agent-workspace-conversation${selected ? ' active' : ''}${dragging ? ' dragging' : ''}${dropPosition ? ` drop-${dropPosition}` : ''}`} onDragOver={onDragOver} onDrop={onDrop} onContextMenu={event => {
    event.preventDefault();
    setContextMenu({ x: event.clientX, y: event.clientY });
  }}>
    <button type="button" draggable={Boolean(onDragStart)} className={`agent-workspace-conversation-select${selected ? ' active' : ''}`} aria-label={conversationName(item)} title={onDragStart ? '拖入发送框以引用此会话，或拖到其他会话以调整顺序' : undefined} onDragStart={onDragStart} onDragEnd={onDragEnd} onClick={onSelect} onDoubleClick={onDoubleClick}>
      <span><b>{conversationName(item)}</b>{waitingUserInput && <i className="agent-workspace-conversation-needs-input">需要用户输入</i>}{workspaceName && <small title={workspaceName}><Folder size={11}/><span>{workspaceName}</span></small>}{item.lifecycle === 'DELETE_PENDING' && <small className="agent-conversation-deletion-status">{item.deletion?.state === 'DEAD' ? '删除失败 · 可重试' : '正在删除父子会话'}</small>}{childStatus}</span>
    </button>
    {orderSyncState === 'syncing' && <span className="agent-workspace-conversation-sync" role="status" aria-label="排序正在后台同步" title="排序正在后台同步"><LoaderCircle size={14}/></span>}
    {orderSyncState === 'failed' && <button type="button" className="agent-workspace-conversation-sync failed" aria-label="排序暂未保存，点击重试" title="排序暂未保存，点击重试" onClick={event => { event.stopPropagation(); onRetryOrder?.(); }}>!</button>}
    {showRunningAlert && <span className="agent-workspace-conversation-alert running" role="img" aria-label="会话正在运行但后台长时间未产生可确认进展" title="会话可能需要暂停后继续，但后续仍可能自行恢复"><CircleAlert aria-hidden="true" size={14}/></span>}
    {showFailedUnreadAlert && <button type="button" className="agent-workspace-conversation-alert" aria-label="确认会话异常已读" title="标记为已读" onClick={event => { event.stopPropagation(); onAcknowledgeAlert?.(); }}><CircleAlert aria-hidden="true" size={14}/></button>}
    {unread && !showAlert && !running && <span className="agent-workspace-conversation-unread" role="img" aria-label="会话已完成，有未读回复" title="会话有未读回复"/>}
    {running && !showRunningAlert && <LoaderCircle className="agent-workspace-conversation-running" role="img" aria-label="会话正在运行" size={14}/>}
    {onArchive && !running && !showAlert && <button type="button" className="agent-workspace-conversation-archive" aria-label={`归档会话 ${conversationName(item)}`} title={deleteDisabled ? '会话运行中，请先停止' : '归档会话'} disabled={!conversationWritable || deleteDisabled || removing} onClick={onArchive}><Archive size={13}/></button>}
    {contextMenu && <ViewportPopover anchor={contextMenu} gap={0} className="agent-conversation-context-menu" role="menu" aria-label={`会话操作菜单：${conversationName(item)}`} onPointerDown={event => event.stopPropagation()} onContextMenu={event => event.preventDefault()}>
      {pinned
        ? <button type="button" role="menuitem" onClick={() => { onTogglePin(); setContextMenu(undefined); }}><PinOff size={13}/>取消置顶</button>
        : <button type="button" role="menuitem" onClick={() => { onTogglePin(); setContextMenu(undefined); }}><Pin size={13}/>置顶</button>}
      <button type="button" role="menuitem" onClick={() => { onExport(); setContextMenu(undefined); }}><Download size={13}/>导出</button>
      {onMarkRead
        ? unread && <button type="button" role="menuitem" onClick={() => { onMarkRead(); setContextMenu(undefined); }}><CircleDot size={13}/>标记为已读</button>
        : <button type="button" role="menuitem" onClick={() => { onMarkUnread(); setContextMenu(undefined); }}><CircleDot size={13}/>标记为未读</button>}
      {onDelete && <button type="button" className="danger" role="menuitem" disabled={!conversationWritable || deleteDisabled || removing} onClick={() => { onDelete(); setContextMenu(undefined); }}><Trash2 size={13}/>删除</button>}
    </ViewportPopover>}
  </div>;
}

function readBootstrapRecovery(storageKey: string): BootstrapRecovery | undefined {
  try {
    const stored = window.sessionStorage.getItem(storageKey);
    if (!stored) return undefined;
    const value = JSON.parse(stored) as Partial<BootstrapRecovery>;
    if (!value.draft?.id || !value.message?.scope || value.message.scope !== value.draft.id
      || typeof value.message.content !== 'string' || typeof value.providerId !== 'string'
      || typeof value.modelName !== 'string' || typeof value.attempts !== 'number') return undefined;
    const recovery = value as BootstrapRecovery;
    recovery.message.references = Array.isArray(recovery.message.references)
      ? recovery.message.references.filter((item): item is ConversationReference => Boolean(item)
        && typeof item.eventId === 'string' && typeof item.content === 'string'
        && typeof item.sourceBindingId === 'string')
      : [];
    recovery.message.workspaceReferences = workspaceReferencesFromStorage(
      recovery.message.workspaceReferences,
    );
    // Old clients could persist a terminal recovery forever. Give such a
    // record one final server reconciliation, then the normal error path
    // restores the draft and removes it.
    return recovery.attempts >= MAX_BOOTSTRAP_RECONCILIATION_ATTEMPTS
      ? { ...recovery, attempts: MAX_BOOTSTRAP_RECONCILIATION_ATTEMPTS - 1 }
      : recovery;
  } catch {
    return undefined;
  }
}

function writeBootstrapRecovery(storageKey: string, recovery: BootstrapRecovery | undefined) {
  try {
    if (recovery) window.sessionStorage.setItem(storageKey, JSON.stringify(recovery));
    else window.sessionStorage.removeItem(storageKey);
    return true;
  } catch {
    // Browser storage is only a recovery aid. The server-side command remains
    // the source of truth and retries still use the stable draft UUID.
    return false;
  }
}

function workspaceReferencesFromStorage(value: unknown): AgentWorkspaceReference[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  return value.filter((item): item is AgentWorkspaceReference => {
    if (!item || typeof item !== 'object') return false;
    const candidate = item as Partial<AgentWorkspaceReference>;
    if (typeof candidate.path !== 'string' || !candidate.path.trim()
      || (candidate.kind !== 'file' && candidate.kind !== 'directory')
      || typeof candidate.display_name !== 'string' || !candidate.display_name.trim()
      || seen.has(workspaceReferenceKey(candidate as AgentWorkspaceReference))) return false;
    seen.add(workspaceReferenceKey(candidate as AgentWorkspaceReference));
    return true;
  }).slice(0, 20);
}

const MAX_BROWSER_QUEUED_MESSAGES = 20;
const MAX_BROWSER_QUEUED_MESSAGE_CHARS = 100_000;

function queuedMessageFromStorage(value: unknown, maxChars = MAX_BROWSER_QUEUED_MESSAGE_CHARS): QueuedMessage | undefined {
  if (!value || typeof value !== 'object') return undefined;
  const candidate = value as Partial<QueuedMessage>;
  if (typeof candidate.id !== 'string' || !candidate.id
    || typeof candidate.scope !== 'string' || !candidate.scope
    || typeof candidate.content !== 'string' || candidate.content.length > maxChars
    || !Array.isArray(candidate.items) || !Array.isArray(candidate.references)) return undefined;
  if (candidate.items.some(item => !item || typeof item.filename !== 'string'
    || typeof item.mime_type !== 'string' || typeof item.byte_size !== 'number'
    || typeof item.path !== 'string')) return undefined;
  const references = candidate.references.filter((item): item is ConversationReference => Boolean(item)
    && typeof item.eventId === 'string' && typeof item.content === 'string'
    && typeof item.sourceBindingId === 'string').slice(0, 20);
  if (candidate.deliveryState && candidate.deliveryState !== 'queued') return undefined;
  const deliveryState: QueueDeliveryState = 'queued';
  return {
    id: candidate.id,
    scope: candidate.scope,
    content: candidate.content,
    // Image previews may be large and should not be copied into browser
    // recovery state. The server-authorized attachment metadata is enough to
    // reconstruct the later formal OpenHands event.
    items: candidate.items.slice(0, 20).map(item => ({ filename: item.filename, mime_type: item.mime_type, byte_size: item.byte_size, path: item.path })),
    references,
    workspaceReferences: workspaceReferencesFromStorage(candidate.workspaceReferences),
    annotations: annotationsFromStorage(candidate.annotations),
    deliveryState,
    nativeGuidance: candidate.nativeGuidance === true,
    answeredQuestion: typeof candidate.answeredQuestion === 'string' ? candidate.answeredQuestion : undefined,
    requiresRetry: candidate.requiresRetry === true,
    createdAt: typeof candidate.createdAt === 'number' ? candidate.createdAt : Date.now(),
  };
}

function queuedMessagesFromSerializedStorage(value: string | null): QueuedMessage[] {
  try {
    const parsed: unknown = value ? JSON.parse(value) : [];
    if (!Array.isArray(parsed)) return [];
    const ids = new Set<string>();
    return parsed.flatMap(item => {
      const message = queuedMessageFromStorage(item);
      if (!message || ids.has(message.id)) return [];
      ids.add(message.id);
      return [message];
    }).slice(0, MAX_BROWSER_QUEUED_MESSAGES);
  } catch {
    return [];
  }
}

function readQueuedMessages(storageKey: string | undefined): QueuedMessage[] {
  if (!storageKey) return [];
  try {
    const local = window.localStorage.getItem(storageKey);
    if (local !== null) return queuedMessagesFromSerializedStorage(local);
    const legacy = window.sessionStorage.getItem(storageKey);
    if (legacy === null) return [];
    const messages = queuedMessagesFromSerializedStorage(legacy);
    if (messages.length) window.localStorage.setItem(storageKey, JSON.stringify(messages));
    window.sessionStorage.removeItem(storageKey);
    return messages;
  } catch {
    return [];
  }
}

function writeQueuedMessages(storageKey: string | undefined, messages: QueuedMessage[]) {
  if (!storageKey) return;
  try {
    if (messages.length) window.localStorage.setItem(storageKey, JSON.stringify(messages));
    else window.localStorage.removeItem(storageKey);
  } catch {
    // This is a browser-only recovery aid. A storage quota failure must not
    // block an otherwise valid explicit user submission.
  }
}

function queuedMessageBindings(host: AgentSessionHost, workspaceId: string): string[] {
  const marker = '__flowweave_queue_binding__';
  const prefix = host.queuedMessagesStorageKey(workspaceId, marker).slice(0, -marker.length);
  const bindings = new Set<string>();
  try {
    for (const storage of [window.localStorage, window.sessionStorage]) {
      for (let index = 0; index < storage.length; index += 1) {
        const key = storage.key(index);
        if (!key?.startsWith(prefix)) continue;
        for (const message of readQueuedMessages(key)) bindings.add(message.scope);
      }
    }
  } catch {
    // The current conversation remains usable when browser storage is blocked.
  }
  return [...bindings];
}

function readQueueMode(storageKey: string | undefined): boolean {
  if (!storageKey) return true;
  try {
    const local = window.localStorage.getItem(storageKey);
    if (local !== null) return local !== 'disabled';
    const legacy = window.sessionStorage.getItem(storageKey);
    if (legacy === null) return true;
    window.localStorage.setItem(storageKey, legacy);
    window.sessionStorage.removeItem(storageKey);
    return legacy !== 'disabled';
  } catch {
    return true;
  }
}

function writeQueueMode(storageKey: string | undefined, enabled: boolean) {
  if (!storageKey) return;
  try {
    if (enabled) window.localStorage.removeItem(storageKey);
    else window.localStorage.setItem(storageKey, 'disabled');
  } catch {
    // Queue mode is a browser-only interaction preference.
  }
}


function annotationsFromStorage(value: unknown): AgentConversationAnnotation[] {
  if (!Array.isArray(value)) return [];
  const ids = new Set<string>();
  return value.filter((item): item is AgentConversationAnnotation => {
    if (!item || typeof item !== 'object') return false;
    const candidate = item as Partial<AgentConversationAnnotation>;
    if (typeof candidate.id !== 'string' || !candidate.id
      || (candidate.anchor_kind !== 'CONVERSATION_TEXT' && candidate.anchor_kind !== 'WORKSPACE_FILE_RANGE')
      || !candidate.anchor || typeof candidate.anchor !== 'object'
      || typeof candidate.comment !== 'string' || ids.has(candidate.id)) return false;
    ids.add(candidate.id);
    return true;
  }).slice(0, 20);
}

function readConversationDraft(storageKey: string): ConversationDraftRecovery | undefined {
  try {
    const stored = window.localStorage.getItem(storageKey) ?? window.sessionStorage.getItem(storageKey);
    if (!stored) return undefined;
    const value = JSON.parse(stored) as Partial<ConversationDraftRecovery>;
    if (!value.draft?.id || typeof value.draft.displayName !== 'string'
      || typeof value.content !== 'string' || !Array.isArray(value.attachments)
      || typeof value.providerId !== 'string' || typeof value.modelName !== 'string'
      || (value.reasoningEffort !== null && typeof value.reasoningEffort !== 'string')) return undefined;
    if (value.content.length > 200_000 || value.attachments.some(item => !item || typeof item.filename !== 'string'
      || typeof item.mime_type !== 'string' || typeof item.byte_size !== 'number'
      || typeof item.path !== 'string')) return undefined;
    const references = Array.isArray(value.references)
      ? value.references.filter((item): item is ConversationReference => Boolean(item)
        && typeof item.eventId === 'string' && typeof item.content === 'string'
        && typeof item.sourceBindingId === 'string')
      : [];
    return {
      ...value,
      attachments: value.attachments.slice(0, 20).map(item => ({
        filename: item.filename, mime_type: item.mime_type, byte_size: item.byte_size, path: item.path,
      })),
      references,
      workspaceReferences: workspaceReferencesFromStorage(value.workspaceReferences),
      annotations: annotationsFromStorage(value.annotations),
    } as ConversationDraftRecovery;
  } catch {
    return undefined;
  }
}

function writeConversationDraft(storageKey: string, recovery: ConversationDraftRecovery | undefined) {
  try {
    if (recovery) window.localStorage.setItem(storageKey, JSON.stringify(recovery));
    else window.localStorage.removeItem(storageKey);
    // v1 was current-tab-only. Remove it after the v2 durable write succeeds.
    window.sessionStorage.removeItem(storageKey);
  } catch {
    // This recovery aid deliberately remains browser-only. A first message is
    // still the only action that creates a server-side Conversation.
  }
}

function conversationComposerDraftStorageKey(hostId: string, workspaceId: string, bindingId: string): string {
  return `flowweave:agent-conversation-composer-draft:v2:${hostId}:${workspaceId}:${bindingId}`;
}

function clearConversationComposerDraft(hostId: string, workspaceId: string, bindingId: string): void {
  writeConversationComposerDraft(conversationComposerDraftStorageKey(hostId, workspaceId, bindingId), undefined);
}

function conversationDraftStorageKey(hostId: string, workspaceId: string, workDirectoryId?: string): string {
  return `flowweave:agent-conversation-draft:v2:${hostId}:${workspaceId}:${workDirectoryId ?? 'root'}`;
}

function readConversationComposerDraft(storageKey: string): ComposerDraftRecovery {
  try {
    const stored = window.localStorage.getItem(storageKey);
    if (stored) {
      const value = JSON.parse(stored) as Partial<ComposerDraftRecovery>;
      if (typeof value.content === 'string' && value.content.length <= 200_000
        && Array.isArray(value.attachments) && Array.isArray(value.references)) {
        return {
          content: value.content,
          attachments: value.attachments.filter((item): item is AgentAttachment => Boolean(item)
            && typeof item.filename === 'string' && typeof item.mime_type === 'string'
            && typeof item.byte_size === 'number' && typeof item.path === 'string').slice(0, 20).map(item => ({
              filename: item.filename, mime_type: item.mime_type, byte_size: item.byte_size, path: item.path,
            })),
          references: value.references.filter((item): item is ConversationReference => Boolean(item)
            && typeof item.eventId === 'string' && typeof item.content === 'string'
            && typeof item.sourceBindingId === 'string').slice(0, 20),
          workspaceReferences: workspaceReferencesFromStorage(value.workspaceReferences),
          annotations: annotationsFromStorage(value.annotations),
        };
      }
    }
    // Preserve text-only drafts created by the previous current-tab store.
    const legacy = window.sessionStorage.getItem(storageKey.replace(':v2:', ':v1:'));
    return { content: legacy && legacy.length <= 200_000 ? legacy : '', attachments: [], references: [], workspaceReferences: [], annotations: [] };
  } catch {
    return { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] };
  }
}

function writeConversationComposerDraft(storageKey: string | undefined, value: ComposerDraftRecovery | undefined) {
  if (!storageKey) return;
  try {
    const submissions = readComposerSubmissions(storageKey);
    if (submissions.length || value && (value.content || value.attachments.length || value.references.length || value.workspaceReferences.length || value.annotations.length)) {
      window.localStorage.setItem(storageKey, JSON.stringify({
        content: '', references: [], workspaceReferences: [], annotations: [], ...value,
        attachments: (value?.attachments ?? []).slice(0, 20).map(item => ({ filename: item.filename, mime_type: item.mime_type, byte_size: item.byte_size, path: item.path })),
        submissions,
      }));
    } else window.localStorage.removeItem(storageKey);
  } catch {
    // Composer recovery is opportunistic and must never block sending.
  }
}

function readComposerSubmissions(storageKey: string): ComposerSubmissionRecovery[] {
  try {
    const value = JSON.parse(window.localStorage.getItem(storageKey) ?? '{}');
    if (!Array.isArray(value.submissions)) return [];
    return value.submissions.flatMap((item: Partial<ComposerSubmissionRecovery>) => {
      const message = queuedMessageFromStorage(item?.message, 200_000);
      return message ? [{ message, restored: item.restored === true }] : [];
    });
  } catch {
    return [];
  }
}

function submissionContent(message: QueuedMessage): string {
  return JSON.stringify([
    message.content.trim(),
    message.items.map(({ filename, mime_type, byte_size, path }) => ({ filename, mime_type, byte_size, path })),
    message.references, message.workspaceReferences ?? [], message.annotations,
  ]);
}

function retainComposerSubmission(storageKey: string, message: QueuedMessage): QueuedMessage {
  const submissions = readComposerSubmissions(storageKey);
  const previous = submissions.find(item => item.restored
    && (!message.answeredQuestion || item.message.answeredQuestion === message.answeredQuestion)
    && submissionContent(item.message) === submissionContent(message));
  const retained = {
    ...message, id: previous?.message.id ?? message.id,
    answeredQuestion: message.answeredQuestion ?? previous?.message.answeredQuestion,
  };
  const snapshot = readConversationComposerDraft(storageKey);
  // Write before clearing the editor or starting HTTP. A failed durable write
  // must leave the user's input intact instead of opening another loss window.
  window.localStorage.setItem(storageKey, JSON.stringify({
    ...snapshot,
    submissions: [...submissions.filter(item => item.message.id !== retained.id), {
      message: { ...retained, items: retained.items.map(({ filename, mime_type, byte_size, path }) => ({ filename, mime_type, byte_size, path })) },
      restored: false,
    }],
  }));
  return retained;
}

function acknowledgeComposerSubmission(storageKey: string, submissionId: string) {
  try {
    const snapshot = readConversationComposerDraft(storageKey);
    const submissions = readComposerSubmissions(storageKey).filter(item => item.message.id !== submissionId);
    window.localStorage.setItem(storageKey, JSON.stringify({ ...snapshot, submissions }));
    writeConversationComposerDraft(storageKey, snapshot);
  } catch { /* Keep the recovery copy if browser storage is temporarily unavailable. */ }
}

function recoverComposerSubmissions(storageKey: string, submissionId?: string): { snapshot: ComposerDraftRecovery; recovered: boolean } {
  const snapshot = readConversationComposerDraft(storageKey);
  const submissions = readComposerSubmissions(storageKey);
  const pending = submissions.filter(item => !item.restored && (!submissionId || item.message.id === submissionId));
  if (!pending.length) return { snapshot, recovered: false };
  const recovered: ComposerDraftRecovery = {
    content: [...pending.map(item => item.message.content), snapshot.content].filter(Boolean).join('\n\n'),
    attachments: [...pending.flatMap(item => item.message.items), ...snapshot.attachments].filter((item, index, all) => all.findIndex(other => other.path === item.path) === index),
    references: [...pending.flatMap(item => item.message.references), ...snapshot.references],
    workspaceReferences: [...pending.flatMap(item => item.message.workspaceReferences ?? []), ...snapshot.workspaceReferences],
    annotations: [...pending.flatMap(item => item.message.annotations), ...snapshot.annotations],
  };
  // Content and restoration markers share one atomic storage write, so another
  // refresh cannot append the same recovery a second time.
  try {
    window.localStorage.setItem(storageKey, JSON.stringify({
      ...recovered, submissions: submissions.map(item => pending.includes(item) ? { ...item, restored: true } : item),
    }));
  } catch { /* The recovered input remains usable even when durable storage is full. */ }
  return { snapshot: recovered, recovered: true };
}

function isBootstrapAmbiguous(error: Error): boolean {
  if (error instanceof ApiError && (error.status === 0 || error.status >= 500 || error.code === 'REQUEST_TIMEOUT')) return true;
  return [
    'AGENT_BOOTSTRAP_CREATION_AMBIGUOUS',
    'AGENT_BOOTSTRAP_DELIVERY_AMBIGUOUS',
  ].includes((error as ApiError).code);
}

function isRuntimeReadUnavailable(error: unknown): boolean {
  return error instanceof ApiError
    && error.status === 503
    && error.code === 'AGENT_RUNTIME_UNAVAILABLE';
}

function isHydrationRequestTimeout(error: unknown): boolean {
  return error instanceof ApiError && error.code === 'REQUEST_TIMEOUT';
}

function stringValues(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string' && item.trim().length > 0) : [];
}


function configuredModelName(provider: ModelProvider | undefined, runtimeModel: string | null | undefined): string | undefined {
  if (!provider || !runtimeModel) return undefined;
  return provider.models.find(model => model.enabled && (
    model.model_name === runtimeModel || `openai/${model.model_name}` === runtimeModel
  ))?.model_name;
}

function conversationName(conversation: AgentConversation) {
  return conversation.display_title || '新会话';
}

function conversationScopeKey(conversation: AgentConversation): string {
  return conversation.work_directory_id ?? '__root__';
}

interface ConversationForkRequest {
  key: string;
  workspaceId: string;
  bindingId: string;
  eventId: string;
  title: string;
  workDirectoryId?: string | null;
  scope: string;
}

interface ConversationForkCreation {
  request: ConversationForkRequest;
  result?: AgentConversation;
  error?: Error;
}

function conversationForkLockKey(request: Pick<ConversationForkRequest, 'scope' | 'bindingId'>): string {
  return JSON.stringify([request.scope, request.bindingId]);
}

function readPinnedConversationOrder(storageKey: string | undefined): string[] {
  if (!storageKey) return [];
  try {
    const value: unknown = JSON.parse(localStorage.getItem(storageKey) ?? '[]');
    return Array.isArray(value) ? [...new Set(value.filter((id): id is string => typeof id === 'string'))] : [];
  } catch {
    return [];
  }
}

function moveConversationInGroup(items: AgentConversation[], sourceId: string, targetId: string, after: boolean): AgentConversation[] {
  const source = items.find(item => item.id === sourceId);
  if (!source || sourceId === targetId) return items;
  const withoutSource = items.filter(item => item.id !== sourceId);
  const targetIndex = withoutSource.findIndex(item => item.id === targetId);
  if (targetIndex < 0) return items;
  const next = [...withoutSource];
  next.splice(targetIndex + (after ? 1 : 0), 0, source);
  return next;
}

function pendingConversationName(message: QueuedMessage | undefined) {
  const firstLine = message?.content.trim().split(/\r?\n/, 1)[0]?.trim();
  if (!firstLine) return message?.items.length ? '附件会话' : '新会话';
  return firstLine.length > 36 ? `${firstLine.slice(0, 36)}…` : firstLine;
}

function conversationMarkdownFilename(conversation: AgentConversation): string {
  const safeTitle = conversationName(conversation)
    .replace(/[<>:"/\\|?*\p{Cc}]/gu, '-')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 80) || '会话记录';
  return `${safeTitle}-${new Date().toISOString().slice(0, 10)}.md`;
}

function conversationMarkdownDocument(conversation: AgentConversation, events: OpenHandsConversationEvent[]): string {
  const messages = orderOpenHandsConversationEvents(events)
    .map(projectFlowWeaveMessageContext)
    .flatMap(event => {
      if (event.event_type !== 'MESSAGE' || typeof event.payload.content !== 'string') return [];
      const source = String(event.payload.source ?? '').toLowerCase();
      const author = ['user', 'human'].includes(source) ? '用户' : ['agent', 'assistant'].includes(source) ? '助手' : undefined;
      if (!author) return [];
      const content = (typeof event.payload.display_content === 'string' ? event.payload.display_content : event.payload.content).trim();
      return content ? [`## ${author}\n\n${content}`] : [];
    });
  return [`# ${conversationName(conversation)}`, ...messages].join('\n\n').concat('\n');
}

function downloadConversationMarkdown(conversation: AgentConversation, events: OpenHandsConversationEvent[]): void {
  const url = URL.createObjectURL(new Blob([conversationMarkdownDocument(conversation, events)], { type: 'text/markdown;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = conversationMarkdownFilename(conversation);
  link.click();
  URL.revokeObjectURL(url);
}

function deferredUserBranchIds(
  formalEvents: OpenHandsConversationEvent[],
  projections: LocalMessageProjection[],
): Set<string> {
  const pendingProjections = projections.filter(item => item.state === 'submitting' && !item.canonicalEventId);
  const claimedUserEventIds = new Set(projections.flatMap(item => item.canonicalEventId ? [item.canonicalEventId] : []));
  // REST can expose a formal user event and its process descendants before the
  // POST acknowledgement supplies the exact cursor. Keep that whole branch
  // hidden until it can replace its own local bubble; otherwise a descendant
  // without its parent is rendered as an orphan beside the preceding turn.
  const deferredUserEventIds = new Set(formalEvents.flatMap(event => (
    event.event_type === 'MESSAGE'
      && ['user', 'human'].includes(String(event.payload.source ?? '').toLowerCase())
      && !claimedUserEventIds.has(event.id)
      && pendingProjections.some(item => !item.formalEventIdsAtSubmission.has(event.id))
      ? [event.id]
      : []
  )));
  if (!deferredUserEventIds.size) return new Set();
  const formalEventsById = new Map(formalEvents.map(event => [event.id, event]));
  const actionEventsByReference = new Map<string, OpenHandsConversationEvent>();
  for (const event of formalEvents) {
    if (event.event_type !== 'TOOL_CALL') continue;
    actionEventsByReference.set(event.id, event);
    if (typeof event.payload.action_id === 'string') actionEventsByReference.set(event.payload.action_id, event);
    if (typeof event.payload.tool_call_id === 'string') actionEventsByReference.set(event.payload.tool_call_id, event);
  }
  const belongsToDeferredUserBranch = (event: OpenHandsConversationEvent): boolean => {
    const visited = new Set<string>();
    let current: OpenHandsConversationEvent | undefined = event;
    while (current && !visited.has(current.id)) {
      if (deferredUserEventIds.has(current.id)) return true;
      // A known or acknowledged user event owns its own turn, even when its
      // native parent belongs to an earlier submission still awaiting its ACK.
      if (current.event_type === 'MESSAGE'
        && ['user', 'human'].includes(String(current.payload.source ?? '').toLowerCase())) return false;
      visited.add(current.id);
      const parentId: unknown = current.payload.parent_id;
      current = (typeof parentId === 'string' ? formalEventsById.get(parentId) : undefined)
        ?? (typeof current.payload.action_id === 'string' ? actionEventsByReference.get(current.payload.action_id) : undefined)
        ?? (typeof current.payload.tool_call_id === 'string' ? actionEventsByReference.get(current.payload.tool_call_id) : undefined);
    }
    return false;
  };
  return new Set(formalEvents.filter(belongsToDeferredUserBranch).map(event => event.id));
}

function projectLocalMessages(
  formalEvents: OpenHandsConversationEvent[],
  projections: LocalMessageProjection[],
): OpenHandsConversationEvent[] {
  const deferredIds = deferredUserBranchIds(formalEvents, projections);
  const projected = formalEvents.filter(event => !deferredIds.has(event.id));

  for (const local of projections) {
    const formalIndex = !local.canonicalEventId
      ? -1
      : projected.findIndex(event => event.id === local.canonicalEventId);
    const formalEvent = formalIndex >= 0 ? projected[formalIndex] : undefined;
    const mergedEvent = formalEvent ? mergeConversationEvent(local.event, formalEvent) : local.event;
    const localEvent: OpenHandsConversationEvent = {
      ...mergedEvent,
      id: local.canonicalEventId ?? local.event.id,
      payload: {
        ...mergedEvent.payload,
        ...(formalEvent && typeof local.event.payload.content === 'string'
          ? { display_content: local.event.payload.content }
          : {}),
        ...(typeof local.event.payload.answered_question === 'string' ? { answered_question: local.event.payload.answered_question } : {}),
        _flowweave_render_key: local.renderKey,
        _flowweave_submission_id: local.submissionId,
        _flowweave_projection_state: local.state,
      },
    };
    if (formalIndex >= 0) {
      projected[formalIndex] = localEvent;
      continue;
    }
    const formalAnchorId = local.canonicalEventId;
    const childIndex = formalAnchorId
      ? projected.findIndex(event => event.payload.parent_id === formalAnchorId)
      : -1;
    if (childIndex >= 0) projected.splice(childIndex, 0, localEvent);
    else projected.push(localEvent);
  }

  return projected;
}

const USER_SOURCE_URL_PATTERN = /\b(?:https?:\/\/|www\.)[^\s<>"'`()[\]{}]+/gi;

function sourceUrl(value: string): string | undefined {
  const trimmed = value.replace(/[.,;:!?]+$/, '');
  const href = /^www\./i.test(trimmed) ? `http://${trimmed}` : trimmed;
  try {
    const parsed = new URL(href);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : undefined;
  } catch {
    return undefined;
  }
}

function userProvidedSources(events: OpenHandsConversationEvent[]): ConversationSource[] {
  const sources = new Map<string, ConversationSource>();
  for (const event of orderOpenHandsConversationEvents(events)) {
    const isUserMessage = event.event_type === 'MESSAGE' && ['user', 'human'].includes(String(event.payload.source ?? '').toLowerCase());
    if (!isUserMessage) continue;
    for (const attachment of event.payload.attachments ?? []) {
      const kind = attachment.mime_type.startsWith('image/') ? 'image' : 'file';
      sources.set(`attachment:${attachment.path}`, { id: `attachment:${attachment.path}`, kind, origin: 'input', label: attachment.filename, attachment });
    }
    for (const match of String(event.payload.content ?? '').matchAll(USER_SOURCE_URL_PATTERN)) {
      const url = sourceUrl(match[0]);
      if (!url || sources.has(`url:${url}`)) continue;
      sources.set(`url:${url}`, { id: `url:${url}`, kind: 'url', origin: 'input', label: url.replace(/^https?:\/\//i, ''), url });
    }
  }
  return [...sources.values()];
}

const MARKDOWN_RESOURCE_PATTERN = /(!?)\[([^\]]*)\]\(([^\s)]+)(?:\s+['"][^'"]*['"])?\)/g;

function agentOutputSources(events: OpenHandsConversationEvent[], workspaceRoot?: string): ConversationSource[] {
  const outputs = new Map<string, ConversationSource>();
  const add = (value: string, label: string, image: boolean) => {
    const externalUrl = sourceUrl(value);
    const workspacePath = externalUrl ? undefined : workspaceMarkdownLinkPath(value, workspaceRoot);
    if (!externalUrl && !workspacePath) return;
    const id = externalUrl ? `output:url:${externalUrl}` : `output:file:${workspacePath}`;
    if (outputs.has(id)) return;
    outputs.set(id, {
      id,
      kind: image ? 'image' : externalUrl ? 'url' : 'file',
      origin: 'output',
      label: label || (externalUrl ?? workspacePath ?? value).split('/').filter(Boolean).at(-1) || value,
      ...(externalUrl ? { url: externalUrl } : { workspacePath }),
    });
  };
  for (const event of orderOpenHandsConversationEvents(events)) {
    if (!isOpenHandsAgentReply(event)) continue;
    const content = String(event.payload.content ?? '');
    for (const match of content.matchAll(MARKDOWN_RESOURCE_PATTERN)) add(match[3], match[2], match[1] === '!');
    for (const match of content.matchAll(USER_SOURCE_URL_PATTERN)) {
      const url = sourceUrl(match[0]);
      if (url) add(url, url.replace(/^https?:\/\//i, ''), /\.(?:apng|avif|gif|jpe?g|png|svg|webp)(?:$|[?#])/i.test(url));
    }
  }
  return [...outputs.values()];
}

function hasFinishedTurn(events: OpenHandsConversationEvent[], userEventId: string): boolean {
  const byId = new Map(events.map(event => [event.id, event]));
  if (!byId.has(userEventId)) return false;
  const descendsFromActiveUser = (event: OpenHandsConversationEvent): boolean => {
    const visited = new Set<string>();
    let parentId = event.payload.parent_id;
    while (parentId && parentId !== '__root__' && !visited.has(parentId)) {
      if (parentId === userEventId) return true;
      visited.add(parentId);
      parentId = byId.get(parentId)?.payload.parent_id;
    }
    return false;
  };
  return events.some(event => {
    const isTerminal = isOpenHandsConversationTerminalError(event)
      || (event.event_type === 'COMPLETED' && event.payload.event_name === 'FinishAction')
      || isOpenHandsAgentReply(event);
    return isTerminal && descendsFromActiveUser(event);
  });
}

function hasInterruptedTurn(events: OpenHandsConversationEvent[], userEventId: string): boolean {
  const byId = new Map(events.map(event => [event.id, event]));
  return events.some(event => {
    if (!isOpenHandsConversationInterrupt(event)) return false;
    const visited = new Set<string>();
    let parentId = event.payload.parent_id;
    while (parentId && parentId !== '__root__' && !visited.has(parentId)) {
      if (parentId === userEventId) return true;
      visited.add(parentId);
      parentId = byId.get(parentId)?.payload.parent_id;
    }
    return false;
  });
}

function hasAssistantReplyForTurn(events: OpenHandsConversationEvent[], userEventId: string): boolean {
  const byId = new Map(events.map(event => [event.id, event]));
  return events.some(event => {
    if (!isOpenHandsAgentReply(event)) return false;
    const visited = new Set<string>();
    let parentId = event.payload.parent_id;
    while (parentId && parentId !== '__root__' && !visited.has(parentId)) {
      if (parentId === userEventId) return true;
      visited.add(parentId);
      parentId = byId.get(parentId)?.payload.parent_id;
    }
    return false;
  });
}

function hasNonTerminalRuntimeActivityForTurn(events: OpenHandsConversationEvent[], userEventId: string): boolean {
  const byId = new Map(events.map(event => [event.id, event]));
  return events.some(event => {
    if (event.id === userEventId || isOpenHandsAgentReply(event) || isOpenHandsConversationTerminalError(event)
      || (event.event_type === 'COMPLETED' && event.payload.event_name === 'FinishAction')) return false;
    const visited = new Set<string>();
    let parentId = event.payload.parent_id;
    while (parentId && parentId !== '__root__' && !visited.has(parentId)) {
      if (parentId === userEventId) return true;
      visited.add(parentId);
      parentId = byId.get(parentId)?.payload.parent_id;
    }
    return false;
  });
}

function latestUnfinishedUserEventId(events: OpenHandsConversationEvent[]): string | undefined {
  const latestUserEvent = [...events].reverse().find(event => event.event_type === 'MESSAGE'
    && ['user', 'human'].includes(String(event.payload.source ?? '').toLowerCase()));
  // Recovery belongs to the latest user turn. An older unfinished branch must
  // not reopen the conversation after the latest turn has formally completed.
  return latestUserEvent && !hasFinishedTurn(events, latestUserEvent.id) ? latestUserEvent.id : undefined;
}

function eventBranchIdsFromRoots(events: OpenHandsConversationEvent[], rootEventIds: Iterable<string>): Set<string> {
  const children = new Map<string, string[]>();
  for (const event of events) {
    const parentId = event.payload.parent_id;
    if (!parentId) continue;
    const siblings = children.get(parentId) ?? [];
    siblings.push(event.id);
    children.set(parentId, siblings);
  }
  const branch = new Set<string>();
  const visit = (eventId: string) => {
    if (branch.has(eventId)) return;
    branch.add(eventId);
    for (const childId of children.get(eventId) ?? []) visit(childId);
  };
  for (const rootEventId of rootEventIds) visit(rootEventId);
  return branch;
}

function eventBranchIds(events: OpenHandsConversationEvent[], rootEventId: string): Set<string> {
  return eventBranchIdsFromRoots(events, [rootEventId]);
}

type TerminalContextMenu = { x: number; y: number; text: string; line: string };

function WorkspaceTerminal({ workspaceId, terminalInstanceId, bindingId, workDirectoryId, workingDirectory }: { workspaceId: string; terminalInstanceId: string; bindingId?: string; workDirectoryId?: string; workingDirectory: string }) {
  const { terminalUrl } = useAgentSessionGateway();
  const host = useRef<HTMLDivElement>(null);
  const sendTerminalInput = useRef<(data: string) => void>(() => undefined);
  const closeTerminalPane = useRef<() => void>(() => undefined);
  const [state, setState] = useState<'connecting' | 'connected' | 'unavailable'>('connecting');
  const [detail, setDetail] = useState('正在连接工作区终端…');
  const [contextMenu, setContextMenu] = useState<TerminalContextMenu>();

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    const terminal = new XTerm({ cursorBlink: true, scrollback: 3000, fontSize: 13, lineHeight: 1.25, fontFamily: "'DM Mono', ui-monospace, SFMono-Regular, Menlo, monospace", theme: { background: '#07110b', foreground: '#c8f7d8', cursor: '#75e99d', selectionBackground: '#315d42' } });
    const fit = new FitAddon();
    terminal.loadAddon(fit);
    terminal.open(element);
    let removeForcedSelectionListeners: (() => void) | undefined;
    const terminalCellForMouseEvent = (event: MouseEvent) => {
      const screen = element.querySelector<HTMLElement>('.xterm-screen');
      if (!screen) return undefined;
      const bounds = screen.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return undefined;
      const column = Math.max(0, Math.min(terminal.cols - 1, Math.floor((event.clientX - bounds.left) * terminal.cols / bounds.width)));
      const viewportRow = Math.max(0, Math.min(terminal.rows - 1, Math.floor((event.clientY - bounds.top) * terminal.rows / bounds.height)));
      return { column, row: terminal.buffer.active.viewportY + viewportRow };
    };
    const forceTextSelection = (event: MouseEvent) => {
      // tmux enables xterm mouse reporting for its native scroll/copy mode.
      // xterm then disables its selection service and forwards mouseup to the
      // PTY, which clears a just-dragged selection. Own a plain left-drag
      // through xterm's public Buffer/selection APIs so the PTY never sees it.
      if (event.button !== 0 || event.shiftKey || terminal.modes.mouseTrackingMode === 'none') return;
      const start = terminalCellForMouseEvent(event);
      if (!start) return;
      // The xterm listener is attached after this capture listener. Mark this
      // pointer sequence as handled before its mouse transport can forward a
      // press/release into tmux and clear the completed selection.
      event.preventDefault();
      event.stopImmediatePropagation();
      const document = element.ownerDocument;
      let selecting = false;
      const updateSelection = (current: MouseEvent) => {
        const end = terminalCellForMouseEvent(current);
        if (!end) return;
        const startOffset = start.row * terminal.cols + start.column;
        const endOffset = end.row * terminal.cols + end.column;
        const first = startOffset <= endOffset ? start : end;
        terminal.select(first.column, first.row, Math.abs(endOffset - startOffset));
      };
      const removeListeners = () => {
        document.removeEventListener('mousemove', moveSelection, true);
        document.removeEventListener('mouseup', finishSelection, true);
        removeForcedSelectionListeners = undefined;
      };
      const moveSelection = (current: MouseEvent) => {
        current.preventDefault();
        current.stopImmediatePropagation();
        if (!selecting && Math.hypot(current.clientX - event.clientX, current.clientY - event.clientY) > 2) selecting = true;
        if (selecting) updateSelection(current);
      };
      const finishSelection = (current: MouseEvent) => {
        current.preventDefault();
        current.stopImmediatePropagation();
        if (selecting) updateSelection(current);
        else terminal.focus();
        removeListeners();
      };
      removeForcedSelectionListeners?.();
      removeForcedSelectionListeners = removeListeners;
      document.addEventListener('mousemove', moveSelection, true);
      document.addEventListener('mouseup', finishSelection, true);
    };
    const terminalScreen = element.querySelector<HTMLElement>('.xterm-screen');
    terminalScreen?.addEventListener('mousedown', forceTextSelection, { capture: true });
    // tmux's native terminal menu shares the mouse protocol with xterm. A
    // pointer move is therefore interpreted as another terminal mouse event
    // and dismisses that menu. Own the right click before xterm sees it and
    // render a persistent DOM menu whose commands are forwarded to tmux.
    const document = element.ownerDocument;
    const terminalTextAt = (event: MouseEvent) => {
      const cell = terminalCellForMouseEvent(event);
      const line = cell ? terminal.buffer.active.getLine(cell.row)?.translateToString(true) ?? '' : '';
      const selected = terminal.getSelection().trim();
      if (selected) return { text: selected, line };
      const index = cell ? Math.min(Math.max(cell.column, 0), Math.max(0, line.length - 1)) : 0;
      const before = line.slice(0, index + 1).match(/[^\s]+$/)?.[0] ?? '';
      const after = line.slice(index + 1).match(/^[^\s]+/)?.[0] ?? '';
      return { text: `${before}${after}`, line };
    };
    const openTerminalContextMenu = (event: MouseEvent) => {
      if (event.button !== 2 || !element.contains(event.target as Node)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const { text, line } = terminalTextAt(event);
      setContextMenu({ x: event.clientX, y: event.clientY, text, line });
      terminal.focus();
    };
    const closeTerminalContextMenu = (event: MouseEvent) => {
      const target = event.target instanceof Element ? event.target : undefined;
      if (event.button !== 2 && !target?.closest('.agent-terminal-context-menu')) setContextMenu(undefined);
    };
    const suppressTerminalRightMouseUp = (event: MouseEvent) => {
      if (event.button === 2 && element.contains(event.target as Node)) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    };
    const suppressBrowserContextMenu = (event: MouseEvent) => {
      if (!element.contains(event.target as Node)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    };
    const dismissTerminalContextMenu = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setContextMenu(undefined);
    };
    document.addEventListener('mousedown', openTerminalContextMenu, true);
    document.addEventListener('mousedown', closeTerminalContextMenu, true);
    document.addEventListener('mouseup', suppressTerminalRightMouseUp, true);
    document.addEventListener('contextmenu', suppressBrowserContextMenu, true);
    document.addEventListener('keydown', dismissTerminalContextMenu, true);
    let socket: WebSocket | null = null;
    let disposed = false;
    let reconnectTimer: number | undefined;
    let resizeFrame: number | undefined;
    let remoteResizeTimer: number | undefined;
    let pendingDimensions: { cols: number; rows: number } | undefined;
    let lastSentDimensions: { cols: number; rows: number } | undefined;
    let attempts = 0;
    let connectionStarted = false;
    const reconnectDelays = [1000, 2000, 5000, 10_000, 30_000];
    const sendPendingResize = () => {
      remoteResizeTimer = undefined;
      const dimensions = pendingDimensions;
      if (!dimensions || socket?.readyState !== WebSocket.OPEN) return;
      if (lastSentDimensions?.cols === dimensions.cols && lastSentDimensions.rows === dimensions.rows) return;
      socket.send(JSON.stringify({ type: 'resize', rows: dimensions.rows, columns: dimensions.cols }));
      lastSentDimensions = dimensions;
    };
    const scheduleRemoteResize = (dimensions: { cols: number; rows: number }, delay = 80) => {
      pendingDimensions = dimensions;
      if (remoteResizeTimer !== undefined) window.clearTimeout(remoteResizeTimer);
      remoteResizeTimer = window.setTimeout(sendPendingResize, delay);
    };
    const resize = () => {
      if (resizeFrame !== undefined) window.cancelAnimationFrame(resizeFrame);
      resizeFrame = window.requestAnimationFrame(() => {
        resizeFrame = undefined;
        if (disposed || element.clientWidth < 160 || element.clientHeight < 100) return;
        let dimensions: { cols: number; rows: number } | undefined;
        try { dimensions = fit.proposeDimensions(); } catch { return; }
        // The drawer can report a transient zero-width layout while its grid
        // transition is opening. Never create or resize the PTY from that size.
        if (!dimensions || dimensions.cols < 20 || dimensions.rows < 2) return;
        const wasAtBottom = terminal.buffer.active.viewportY >= terminal.buffer.active.baseY;
        if (terminal.cols !== dimensions.cols || terminal.rows !== dimensions.rows) {
          terminal.resize(dimensions.cols, dimensions.rows);
          terminal.refresh(0, terminal.rows - 1);
          if (wasAtBottom) terminal.scrollToBottom();
        }
        if (!connectionStarted) {
          connectionStarted = true;
          connect();
          return;
        }
        if (socket?.readyState === WebSocket.OPEN) scheduleRemoteResize(dimensions);
      });
    };
    const connect = () => {
      if (disposed) return;
      setState('connecting');
      setDetail(attempts ? '终端已断开，正在重新连接…' : '正在连接工作区终端…');
      const current = new WebSocket(terminalUrl(workspaceId, terminal.rows, terminal.cols, { terminalInstanceId, bindingId, workDirectoryId }));
      socket = current;
      current.binaryType = 'arraybuffer';
      current.onopen = () => {
        attempts = 0;
        lastSentDimensions = undefined;
        setState('connected');
        setDetail(`已连接 ${workingDirectory}`);
        scheduleRemoteResize({ cols: terminal.cols, rows: terminal.rows }, 0);
        resize();
        terminal.focus();
      };
      current.onmessage = event => {
        const wasAtBottom = terminal.buffer.active.viewportY >= terminal.buffer.active.baseY;
        terminal.write(typeof event.data === 'string' ? event.data : new Uint8Array(event.data), () => {
          if (wasAtBottom) terminal.scrollToBottom();
        });
      };
      current.onclose = event => {
        if (socket === current) socket = null;
        if (disposed || event.code === 1000) return;
        if (event.code === 4401) {
          window.dispatchEvent(new Event('flowweave:auth-required'));
          return;
        }
        if (event.code === 4409 || attempts >= reconnectDelays.length) { setState('unavailable'); setDetail(event.reason || '终端暂时不可用'); return; }
        const delay = reconnectDelays[attempts];
        attempts += 1;
        reconnectTimer = window.setTimeout(connect, delay);
      };
    };
    const input = terminal.onData(data => { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'input', data })); });
    sendTerminalInput.current = data => { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'input', data })); };
    closeTerminalPane.current = () => { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'close-pane' })); };
    const observer = new ResizeObserver(resize);
    observer.observe(element);
    resize();
    void document.fonts?.ready.then(resize);
    return () => { disposed = true; sendTerminalInput.current = () => undefined; closeTerminalPane.current = () => undefined; if (reconnectTimer !== undefined) window.clearTimeout(reconnectTimer); if (resizeFrame !== undefined) window.cancelAnimationFrame(resizeFrame); if (remoteResizeTimer !== undefined) window.clearTimeout(remoteResizeTimer); observer.disconnect(); removeForcedSelectionListeners?.(); terminalScreen?.removeEventListener('mousedown', forceTextSelection, true); document.removeEventListener('mousedown', openTerminalContextMenu, true); document.removeEventListener('mousedown', closeTerminalContextMenu, true); document.removeEventListener('mouseup', suppressTerminalRightMouseUp, true); document.removeEventListener('contextmenu', suppressBrowserContextMenu, true); document.removeEventListener('keydown', dismissTerminalContextMenu, true); input.dispose(); socket?.close(1000); terminal.dispose(); };
  }, [bindingId, terminalInstanceId, terminalUrl, workDirectoryId, workspaceId]);

  const closeMenu = () => setContextMenu(undefined);
  const runTmux = (command: string) => { sendTerminalInput.current(command); closeMenu(); };
  const killCurrentPane = () => { closeMenu(); closeTerminalPane.current(); };
  const copy = (value: string) => {
    closeMenu();
    if (value) void navigator.clipboard.writeText(value).catch(() => undefined);
  };
  const selectedText = contextMenu?.text || '选中内容';
  return <section className="agent-workspace-terminal"><header><span className={`terminal-dot ${state}`}/><span>{detail}</span></header><div ref={host} aria-label="Agent 工作区终端"/>{contextMenu && <ViewportPopover anchor={contextMenu} gap={0} className="agent-terminal-context-menu" role="menu" aria-label="终端操作菜单" onMouseDown={event => event.stopPropagation()} onContextMenu={event => event.preventDefault()}><button type="button" role="menuitem" disabled={!contextMenu.text} onClick={() => copy(contextMenu.text)}>复制 “{selectedText}”</button><button type="button" role="menuitem" disabled={!contextMenu.line} onClick={() => copy(contextMenu.line)}>复制当前行</button><button type="button" role="menuitem" disabled={!contextMenu.text} onClick={() => runTmux(contextMenu.text)}>输入 “{selectedText}”</button><hr/><button type="button" role="menuitem" onClick={() => runTmux('\u0002%')}>左右分屏</button><button type="button" role="menuitem" onClick={() => runTmux('\u0002"')}>上下分屏</button><button type="button" role="menuitem" onClick={() => runTmux('\u0002m')}>标记窗格</button><button type="button" role="menuitem" className="danger" onClick={killCurrentPane}>关闭当前窗格</button></ViewportPopover>}</section>;
}

function isTextPreviewable(path: string, mimeType = ''): boolean {
  return mimeType.startsWith('text/')
    || /^(?:application\/(?:json|xml|javascript|sql|x-java-properties)|text\/(?:markdown|x-[^/]+))$/i.test(mimeType)
    || /\.(?:md|mdx|txt|json|ya?ml|toml|ini|conf|properties|xml|html?|css|scss|less|tsx?|jsx?|py|java|kt|go|rs|rb|php|sh|zsh|sql|graphql|vue|svelte)$/i.test(path);
}

function isHtmlPreviewable(path: string, mimeType = ''): boolean {
  return mimeType.toLowerCase().split(';', 1)[0] === 'text/html' || /\.html?$/i.test(path);
}

function WorkspaceMarkdownCode({ className, children, ...props }: ComponentPropsWithoutRef<'code'>) {
  const language = /language-([\w+-]+)/.exec(className ?? '')?.[1];
  if (!language) return <code className={className} {...props}>{children}</code>;
  const value = String(children).replace(/\n$/, '');
  return <code className={className} {...props} dangerouslySetInnerHTML={{ __html: highlightedCode(value, language) }}/>;
}

function WorkspaceMarkdownPre({ children, node: _node, ...props }: ComponentPropsWithoutRef<'pre'> & { node?: unknown }) {
  void _node;
  if (isValidElement(children)) {
    const code = children.props as { className?: string; children?: ReactNode };
    const source = markdownCodeText(code.children).replace(/\n$/, '');
    if (source && isMermaidDiagram(code.className, source)) return <MermaidDiagram source={source}/>;
  }
  return <pre {...props}>{children}</pre>;
}

function WorkspaceMarkdownLink({ href, onOpenWorkspaceFile, onClick, node: _node, ...props }: ComponentPropsWithoutRef<'a'> & { onOpenWorkspaceFile?: (href: string) => boolean; node?: unknown }) {
  void _node;
  return <a {...props} href={href} onClick={event => {
    onClick?.(event);
    if (event.defaultPrevented || !href) return;
    if (onOpenWorkspaceFile?.(href)) event.preventDefault();
  }}/>;
}

function textPosition(content: string, offset: number): { line: number; column: number } {
  const before = content.slice(0, offset);
  const line = before.split('\n').length;
  return { line, column: before.length - before.lastIndexOf('\n') };
}

function selectionFromPreview(root: HTMLElement, content: string): FileSelection | undefined {
  const selection = window.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return undefined;
  const range = selection.getRangeAt(0);
  if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return undefined;
  const before = document.createRange();
  before.selectNodeContents(root);
  before.setEnd(range.startContainer, range.startOffset);
  const start = before.toString().length;
  const end = start + range.toString().length;
  if (!range.toString().trim() || end <= start) return undefined;
  const startPosition = textPosition(content, start);
  const endPosition = textPosition(content, end);
  return { start_line: startPosition.line, start_column: startPosition.column, end_line: endPosition.line, end_column: endPosition.column };
}

function previewOffset(content: string, line: number, column: number): number {
  const lines = content.split('\n');
  return lines.slice(0, line - 1).reduce((total, value) => total + value.length + 1, 0) + column - 1;
}

function previewTextRange(root: HTMLElement, content: string, selection: FileSelection): Range | undefined {
  const start = previewOffset(content, selection.start_line, selection.start_column);
  const end = previewOffset(content, selection.end_line, selection.end_column);
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let consumed = 0;
  let startNode: Text | undefined; let startOffset = 0; let endNode: Text | undefined; let endOffset = 0;
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    const next = consumed + node.data.length;
    if (!startNode && start >= consumed && start <= next) { startNode = node; startOffset = start - consumed; }
    if (end >= consumed && end <= next) { endNode = node; endOffset = end - consumed; break; }
    consumed = next;
  }
  if (!startNode || !endNode) return undefined;
  const range = document.createRange();
  range.setStart(startNode, startOffset); range.setEnd(endNode, endOffset);
  return range;
}

function revealPreviewText(root: HTMLElement, scrollContainer: HTMLElement, content: string, selection: FileSelection): Range | undefined {
  const range = previewTextRange(root, content, selection);
  if (!range) return undefined;
  // File annotation navigation is an intentional jump, so keep the first
  // selected line near the upper third of the viewport. This leaves enough
  // following context to read the selected block without pinning it at the
  // bottom edge of the file preview.
  const previewRect = scrollContainer.getBoundingClientRect();
  const rangeRect = Array.from(range.getClientRects()).at(0) ?? range.getBoundingClientRect();
  const rangeTop = scrollContainer.scrollTop + rangeRect.top - previewRect.top;
  const top = Math.max(0, rangeTop - scrollContainer.clientHeight / 3);
  const rangeLeft = scrollContainer.scrollLeft + rangeRect.left - previewRect.left;
  const rangeRight = rangeLeft + Math.max(rangeRect.width, 1);
  const horizontalPadding = Math.min(28, Math.max(12, scrollContainer.clientWidth * 0.05));
  let left = scrollContainer.scrollLeft;
  if (rangeLeft < scrollContainer.scrollLeft + horizontalPadding) left = Math.max(0, rangeLeft - horizontalPadding);
  else if (rangeRight > scrollContainer.scrollLeft + scrollContainer.clientWidth - horizontalPadding) left = Math.max(0, rangeRight - scrollContainer.clientWidth + horizontalPadding);
  if (top !== scrollContainer.scrollTop || left !== scrollContainer.scrollLeft) {
    scrollContainer.scrollTo({ top, left, behavior: 'auto' });
  }
  return range;
}

function selectPreviewText(root: HTMLElement, scrollContainer: HTMLElement, content: string, selection: FileSelection): Range | undefined {
  const range = revealPreviewText(root, scrollContainer, content, selection);
  if (!range) return undefined;
  const browserSelection = window.getSelection();
  browserSelection?.removeAllRanges(); browserSelection?.addRange(range);
  return range;
}

function workspaceReferenceKey(reference: AgentWorkspaceReference): string {
  return `${reference.path}:${JSON.stringify(reference.selection ?? {})}`;
}

interface WorkspaceSelectionRect { left: number; top: number; width: number; height: number; }

function previewSelectionRects(range: Range, preview: HTMLElement): WorkspaceSelectionRect[] {
  const previewRect = preview.getBoundingClientRect();
  const rects = Array.from(range.getClientRects())
    .filter(rect => rect.width > 0 && rect.height > 0)
    .map(rect => ({
      left: rect.left - previewRect.left + preview.scrollLeft,
      top: rect.top - previewRect.top + preview.scrollTop,
      width: rect.width,
      height: rect.height,
    }));
  // Syntax highlighting splits one visual source line into many spans. Merge
  // those fragments so programmatic navigation looks like one normal text
  // selection rather than a collection of small green boxes.
  return rects.reduce<WorkspaceSelectionRect[]>((merged, rect) => {
    const previous = merged.at(-1);
    if (previous && Math.abs(previous.top - rect.top) < 2 && Math.abs(previous.height - rect.height) < 2 && rect.left <= previous.left + previous.width + 3) {
      previous.width = Math.max(previous.width, rect.left + rect.width - previous.left);
    } else {
      merged.push(rect);
    }
    return merged;
  }, []);
}

function WorkspaceTextPreview({ path, content, highlight, highlightLine, onAnnotate, onOpenWorkspaceFile, lightweight = false }: { path: string; content: string; highlight?: FileSelection; highlightLine?: number; onAnnotate?: (selection: FileSelection, quote: string) => void; onOpenWorkspaceFile?: (href: string) => boolean; lightweight?: boolean }) {
  const previewRef = useRef<HTMLDivElement>(null);
  const previewContentRef = useRef<HTMLElement>(null);
  const selectionActionRef = useRef<HTMLDivElement>(null);
  const [selectionAction, setSelectionAction] = useState<{ selection: FileSelection; quote: string; range: Range }>();
  const [pinnedSelectionHighlights, setPinnedSelectionHighlights] = useState<WorkspaceSelectionRect[]>();
  const [lineHighlight, setLineHighlight] = useState<number>();
  const markdownPreview = !lightweight && /\.(?:md|mdx|markdown)$/i.test(path);
  const codeLines = useMemo(() => content.split('\n'), [content]);
  // Keep the source DOM stable while its parent changes tabs, polls or resizes.
  // Highlighting and reconciling the full file belongs to content changes.
  const language = filePreviewLanguage(path);
  const sourcePreview = useMemo(() => lightweight || markdownPreview ? null : <>
    <ol className="agent-file-line-numbers" aria-hidden="true">{codeLines.map((_, index) => <li key={index}>{index + 1}</li>)}</ol>
    <code ref={previewContentRef} dangerouslySetInnerHTML={{ __html: highlightedCode(content, language) }}/>
  </>, [codeLines, content, language, lightweight, markdownPreview]);
  const markdownContent = useMemo(() => markdownPreview
    ? <article ref={previewContentRef} className="agent-file-markdown-preview"><ReactMarkdown remarkPlugins={[remarkGfm]} components={{ pre: WorkspaceMarkdownPre, code: WorkspaceMarkdownCode, a: props => <WorkspaceMarkdownLink {...props} onOpenWorkspaceFile={onOpenWorkspaceFile}/> }}>{content}</ReactMarkdown></article>
    : null, [content, markdownPreview, onOpenWorkspaceFile]);
  useEscapeClose(() => setSelectionAction(undefined), Boolean(selectionAction));
  useEffect(() => {
    if (!selectionAction) return;
    const dismissOnOutsidePointer = (event: PointerEvent) => {
      if (event.target instanceof Node && !selectionActionRef.current?.contains(event.target)) setSelectionAction(undefined);
    };
    const dismissOnSelectionChange = () => {
      const selection = window.getSelection();
      if (!selection?.rangeCount || selection.isCollapsed || selection.getRangeAt(0) !== selectionAction.range) {
        setSelectionAction(undefined);
      }
    };
    document.addEventListener('pointerdown', dismissOnOutsidePointer, true);
    document.addEventListener('selectionchange', dismissOnSelectionChange);
    return () => {
      document.removeEventListener('pointerdown', dismissOnOutsidePointer, true);
      document.removeEventListener('selectionchange', dismissOnSelectionChange);
    };
  }, [selectionAction]);
  const highlightRange = useCallback((range: Range) => {
    const preview = previewRef.current;
    if (!preview) return;
    setPinnedSelectionHighlights(previewSelectionRects(range, preview));
  }, []);
  useEffect(() => {
    const line = highlightLine && highlightLine > 0
      ? Math.min(highlightLine, Math.max(1, content.split('\n').length))
      : undefined;
    const lineSelection = line
      ? { start_line: line, start_column: 1, end_line: line, end_column: (content.split('\n')[line - 1]?.length ?? 0) + 1 }
      : undefined;
    const preview = previewRef.current;
    const source = previewContentRef.current;
    const selection = highlight ?? lineSelection;
    if (!selection || !preview || !source) return;
    setSelectionAction(undefined);
    setPinnedSelectionHighlights(undefined);
    let navigationRange: Range | undefined;
    if (highlight || markdownPreview) {
      navigationRange = selectPreviewText(source, preview, content, selection);
      if (!navigationRange) return;
      if (highlight) highlightRange(navigationRange);
    } else {
      revealPreviewText(source, preview, content, selection);
      setLineHighlight(line);
    }
    const timer = window.setTimeout(() => {
      const browserSelection = window.getSelection();
      if (browserSelection?.rangeCount && browserSelection.getRangeAt(0) === navigationRange) browserSelection.removeAllRanges();
      preview.classList.remove('workspace-selection-flash');
      setLineHighlight(current => current === line ? undefined : current);
      setPinnedSelectionHighlights(undefined);
    }, highlight ? 1_500 : 1_600);
    preview.classList.add('workspace-selection-flash');
    return () => window.clearTimeout(timer);
  }, [content, highlight, highlightLine, highlightRange, markdownPreview]);
  const captureSelection = () => {
    const source = previewContentRef.current;
    if (!source) return;
    setPinnedSelectionHighlights(undefined);
    previewRef.current?.classList.remove('workspace-selection-flash');
    if (!onAnnotate) return;
    const selection = selectionFromPreview(source, content);
    const browserSelection = window.getSelection();
    if (!selection || !browserSelection?.rangeCount) {
      setSelectionAction(undefined);
      return;
    }
    const range = browserSelection.getRangeAt(0);
    setSelectionAction({ selection, quote: range.toString(), range });
  };
  const action = selectionAction && <ViewportPopover ref={selectionActionRef} className="conversation-add-reference" anchor={() => selectionAction.range.getBoundingClientRect()} boundary={() => previewRef.current} gap={8}>
    <button type="button" onPointerDown={event => event.preventDefault()} onMouseUp={event => event.stopPropagation()} onClick={event => {
      event.stopPropagation();
      onAnnotate?.(selectionAction.selection, selectionAction.quote);
      setSelectionAction(undefined);
      window.getSelection()?.removeAllRanges();
    }}><Quote size={14}/>添加到会话</button>
  </ViewportPopover>;
  const pinnedHighlight = pinnedSelectionHighlights?.length ? <div className="agent-file-selection-highlights" aria-hidden="true">{pinnedSelectionHighlights.map((rect, index) => <i key={`${rect.left}:${rect.top}:${index}`} style={rect}/>)}</div> : undefined;
  // A large Markdown table can produce tens of thousands of table-cell DOM
  // nodes. Keep the first paged window responsive by showing it as raw text;
  // users can still load the next page or download the complete file.
  if (lightweight) return <pre className="agent-file-large-text-preview">{content}</pre>;
  return <div ref={previewRef} className="agent-file-preview-selection" onMouseUp={captureSelection}>
    {pinnedHighlight}{action}
    {markdownPreview ? markdownContent : <div className={`agent-file-code-preview${language ? ' highlighted' : ''}`}>{sourcePreview}{lineHighlight && <i className="agent-file-line-highlight" style={{ '--source-line': lineHighlight } as CSSProperties}/>}</div>}
  </div>;
}

function sourceLineForDiffLine(lines: WorkspaceFileChange['lines'], selectedIndex: number): number {
  const selected = lines[selectedIndex];
  if (selected?.newLine) return selected.newLine;
  // A removed line no longer has a source coordinate. Land on the following
  // surviving/new line, or the preceding one when deletion reaches EOF.
  for (let index = selectedIndex + 1; index < lines.length; index += 1) {
    if (lines[index].newLine) return lines[index].newLine!;
  }
  for (let index = selectedIndex - 1; index >= 0; index -= 1) {
    if (lines[index].newLine) return lines[index].newLine!;
  }
  return 1;
}

function sourceLineForGitDiffLine(lines: GitDiffLine[], selectedIndex: number): number {
  const selected = lines[selectedIndex];
  if (selected?.newLine) return selected.newLine;
  // Git deletion rows have no coordinate in the working tree.  Keep source
  // navigation useful by landing on the nearest surviving current line.
  for (let index = selectedIndex + 1; index < lines.length; index += 1) {
    if (lines[index].newLine) return lines[index].newLine!;
  }
  for (let index = selectedIndex - 1; index >= 0; index -= 1) {
    if (lines[index].newLine) return lines[index].newLine!;
  }
  return 1;
}

function WorkspaceChangesReview({ changes, selectedId, onSelect, onOpenSource, workspaceRoot }: { changes: WorkspaceFileChange[]; selectedId?: string; onSelect: (id: string) => void; onOpenSource: (change: WorkspaceFileChange, line: number) => void; workspaceRoot?: string }) {
  const [mode, setMode] = useState<'unified' | 'split'>('split');
  const diffRootRef = useRef<HTMLElement>(null);
  const selected = changes.find(change => change.id === selectedId) ?? changes[0];
  const splitLines = useMemo(() => splitDiffRows(selected?.lines ?? []), [selected?.lines]);
  const marks = useMemo(() => splitDiffMarks(splitLines), [splitLines]);
  const inlineRanges = useMemo(() => diffInlineRanges(splitLines), [splitLines]);
  useEffect(() => { if (selected && selected.id !== selectedId) onSelect(selected.id); }, [onSelect, selected, selectedId]);
  const stopDiffOverscroll = (event: ReactWheelEvent<HTMLElement>) => {
    const pane = event.currentTarget;
    const maxTop = Math.max(0, pane.scrollHeight - pane.clientHeight);
    const maxLeft = Math.max(0, pane.scrollWidth - pane.clientWidth);
    const reachesVerticalBoundary = (event.deltaY < 0 && pane.scrollTop <= 0)
      || (event.deltaY > 0 && pane.scrollTop >= maxTop - 1);
    const reachesHorizontalBoundary = (event.deltaX < 0 && pane.scrollLeft <= 0)
      || (event.deltaX > 0 && pane.scrollLeft >= maxLeft - 1);
    // Never let a wheel gesture bubble out of the review pane.  In
    // particular, this prevents the remaining inertial delta at the bottom
    // of a diff from reaching the page and producing an elastic refresh.
    event.stopPropagation();
    if (reachesVerticalBoundary || reachesHorizontalBoundary) {
      event.preventDefault();
      pane.scrollTop = Math.min(maxTop, Math.max(0, pane.scrollTop + event.deltaY));
      pane.scrollLeft = Math.min(maxLeft, Math.max(0, pane.scrollLeft + event.deltaX));
    }
  };
  if (!selected) return <div className="agent-changes-empty"><b>没有可审查的文件改动</b><span>仅显示 OpenHands 已确认的文件写入操作。</span></div>;
  const changeIndexes = diffChangeStartIndexes(selected.lines);
  const renderSplitLine = (entry: SplitDiffRow<WorkspaceFileChange['lines'][number]>['before'], side: 'before' | 'after', rowIndex: number) => {
    if (!entry) return <div key={`${side}:${rowIndex}`} className="agent-diff-line empty" aria-hidden="true"/>;
    const { line, index } = entry;
    const number = side === 'before' ? line.oldLine : line.newLine;
    return <div className={`agent-diff-line ${line.kind}`} data-diff-change-index={changeIndexes.includes(index) ? index : undefined} key={`${side}:${rowIndex}:${line.oldLine ?? ''}:${line.newLine ?? ''}:${line.text}`} title={`双击打开源文件第 ${sourceLineForDiffLine(selected.lines, index)} 行`} onDoubleClick={() => onOpenSource(selected, sourceLineForDiffLine(selected.lines, index))}><i>{number ?? ''}</i><HighlightedDiffCode path={selected.path} value={line.text || ' '} ranges={inlineRanges.get(index)}/></div>;
  };
  return <section className="agent-changes-review">
    <ChangedFilesTree
      title="改动文件"
      empty="没有可审查的文件改动。"
      items={changes.map(change => ({ path: workspaceRelativePath(change.path, workspaceRoot), value: change }))}
      selectedPath={workspaceRelativePath(selected.path, workspaceRoot)}
      onSelect={change => onSelect(change.id)}
      renderMeta={change => change.contentUnavailable ? <em>已确认</em> : <em><ins>{`+${change.additions}`}</ins><del>{`-${change.deletions}`}</del></em>}
    />
    <article ref={diffRootRef} className="agent-changes-diff">
      <header><div><b title={workspaceRelativePath(selected.path, workspaceRoot)}>{workspaceRelativePath(selected.path, workspaceRoot)}</b>{selected.contentUnavailable ? <small>已确认文件操作；未捕获行级差异</small> : <small><ins>{`+${selected.additions}`}</ins><del>{`-${selected.deletions}`}</del></small>}</div><div className="agent-changes-diff-actions">{!selected.contentUnavailable && <DiffChangeNavigation rootRef={diffRootRef} resetKey={selected.id} changeIndexes={changeIndexes}/>}<button type="button" className="agent-open-source-file" onClick={() => onOpenSource(selected, sourceLineForDiffLine(selected.lines, selected.lines.findIndex(line => line.kind !== 'deletion')))}><FileCode2 size={12}/>查看源文件</button>{!selected.contentUnavailable && <div className="agent-diff-mode"><button type="button" className={mode === 'unified' ? 'active' : ''} onClick={() => setMode('unified')}>统一</button><button type="button" className={mode === 'split' ? 'active' : ''} onClick={() => setMode('split')}>并排</button></div>}</div></header>
      {selected.contentUnavailable
        ? <div className="agent-changes-empty"><b>未捕获行级差异</b><span>该文件由已成功的终端命令明确指定；为避免猜测，未根据工作区状态补全内容。</span></div>
        : mode === 'unified'
          ? <VirtualUnifiedDiff lines={selected.lines} path={selected.path} inlineRanges={inlineRanges} changeIndexes={changeIndexes} resetKey={selected.id} rootRef={diffRootRef} onWheelCapture={stopDiffOverscroll} onDoubleClick={line => onOpenSource(selected, sourceLineForDiffLine(selected.lines, line))}/>
          : <SharedSplitDiff rootRef={diffRootRef} resetKey={selected.id} marks={marks} before={splitLines.map((row, index) => renderSplitLine(row.before, 'before', index))} after={splitLines.map((row, index) => renderSplitLine(row.after, 'after', index))}/>
      }
    </article>
  </section>;
}

function conversationSourceKind(source: ConversationSource): string {
  if (source.kind === 'url') return '链接';
  if (source.pending) return '待发送文件';
  return source.kind === 'image' ? '图片' : '文件';
}

function ConversationSourceGlyph({ source, size = 18 }: { source: ConversationSource; size?: number }) {
  if (source.kind === 'image' && source.attachment?.image_data_url) return <img src={source.attachment.image_data_url} alt=""/>;
  if (source.kind === 'url' && source.url) return <WebsiteIcon url={source.url} size={size} className="agent-source-website-icon"/>;
  return source.kind === 'image' ? <ImageIcon size={size}/> : <FileText size={size}/>;
}

function ConversationSourcesReview({ origin, sources, onOpenAttachment, onOpenWorkspaceOutput }: { origin: ConversationSource['origin']; sources: ConversationSource[]; onOpenAttachment: (attachment: AgentAttachment) => void; onOpenWorkspaceOutput: (source: ConversationSource) => void }) {
  const isOutput = origin === 'output';
  if (!sources.length) return <div className="agent-changes-empty"><b>{`暂无${isOutput ? '输出' : '输入'}`}</b><span>{isOutput ? 'Agent 回复中的图片、链接和工作区文件会显示在这里。' : '用户输入的链接、文件和图片会显示在这里。'}</span></div>;
  return <section className="agent-sources-review" aria-label={`全部会话${isOutput ? '输出' : '输入'}`}>
    {sources.map(source => {
      const location = source.url ?? source.workspacePath ?? source.attachment?.path;
      const content = <><span className="agent-source-icon"><ConversationSourceGlyph source={source}/></span><span><b title={source.label}>{source.label}</b><code title={location}>{location ?? '未提供资源路径'}</code><em>{source.pending ? '待随下一条消息发送' : `${isOutput ? 'Agent 输出' : '用户输入'} · ${conversationSourceKind(source)}`}</em></span></>;
      return source.url
        ? <a key={source.id} href={source.url} target="_blank" rel="noopener noreferrer" title={`打开链接：${source.label}`}>{content}<ChevronRight size={15}/></a>
        : <button type="button" key={source.id} title={`在工作区查看：${source.label}`} disabled={!source.attachment && !source.workspacePath} onClick={() => { if (source.attachment) onOpenAttachment(source.attachment); else onOpenWorkspaceOutput(source); }}>{content}<ChevronRight size={15}/></button>;
    })}
  </section>;
}

function relativeWorkspacePath(path: string, root: string): string {
  return path === root ? '.' : path.startsWith(`${root}/`) ? path.slice(root.length + 1) : path;
}

function workspaceSourcePath(path: string, workingDirectory?: string): string {
  let source = path.trim().replace(/\\/g, '/').replace(/\/+$|^\.\//g, '');
  const root = workingDirectory?.replace(/\/+$|^\.\//g, '');
  // Some FileEditor observations incorrectly preserve a worktree label before
  // the Runtime path.  The Runtime root is the only authoritative absolute
  // anchor; discard that display-only prefix before resolving the file.
  const runtimeMarker = 'runtime/workspace/project/';
  const runtimeOffset = source.indexOf(runtimeMarker);
  if (runtimeOffset >= 0) source = `/${source.slice(runtimeOffset)}`;
  if (!source || !root) return source;
  if (source === root || source.startsWith(`${root}/`)) return source;
  if (source.startsWith('/runtime/workspace/project/')) return source;
  // Git reports can use the work-directory display label as though it were a
  // path prefix (for example `slow-interface-fix/repos/service/...`).  That
  // label is already the last component of `root`; retaining it would point
  // outside the selected workspace as `${root}/slow-interface-fix/...`.
  const rootLabel = root.split('/').filter(Boolean).at(-1);
  let relative = source.replace(/^\/+/, '');
  if (rootLabel && relative === rootLabel) return root;
  if (rootLabel && relative.startsWith(`${rootLabel}/`)) relative = relative.slice(rootLabel.length + 1);
  return `${root}/${relative}`;
}



function sourceParentDirectories(path: string, root: string): string[] {
  if (path === root || !path.startsWith(`${root}/`)) return [];
  const parts = path.slice(root.length + 1).split('/').filter(Boolean);
  return parts.slice(0, -1).map((_, index) => `${root}/${parts.slice(0, index + 1).join('/')}`);
}

type WorkspaceEntry = { path: string; kind: 'file' | 'directory'; size: number; displayName?: string };
type WorkspaceDirectoryPage = { entries: WorkspaceEntry[]; nextCursor?: string };
type WorkspaceTreeNode = WorkspaceEntry & { name: string; children: WorkspaceTreeNode[] };

function WorkspaceReferencePicker({ entries, root, query, onQueryChange, selectedReferences, onApply, onClose }: {
  entries: WorkspaceEntry[];
  root: string;
  query: string;
  onQueryChange: (value: string) => void;
  selectedReferences: AgentWorkspaceReference[];
  onApply: (entries: WorkspaceEntry[]) => void;
  onClose: () => void;
}) {
  useEscapeClose(onClose);
  const nodes = useMemo(() => workspaceTree(entries, root), [entries, root]);
  const [selectedPaths, setSelectedPaths] = useState<Set<string>>(() => new Set(selectedReferences.map(item => item.path)));
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const needle = query.trim().toLocaleLowerCase();
  const matches = useCallback((node: WorkspaceTreeNode): boolean => {
    if (!needle) return true;
    const label = `${node.name} ${node.path}`.toLocaleLowerCase();
    return label.includes(needle) || node.children.some(matches);
  }, [needle]);
  useEffect(() => {
    if (!needle) return;
    const next = new Set<string>();
    const collect = (items: WorkspaceTreeNode[]) => items.forEach(node => {
      if (node.children.some(matches)) next.add(node.path);
      collect(node.children);
    });
    collect(nodes);
    setExpanded(current => new Set([...current, ...next]));
  }, [matches, needle, nodes]);
  const toggleExpanded = (path: string) => setExpanded(current => {
    const next = new Set(current);
    if (next.has(path)) next.delete(path); else next.add(path);
    return next;
  });
  const toggleSelected = (path: string) => setSelectedPaths(current => {
    const next = new Set(current);
    if (next.has(path)) next.delete(path); else next.add(path);
    return next;
  });
  const renderNodes = (items: WorkspaceTreeNode[], depth = 0): ReactNode => items.filter(matches).map(node => {
    const open = expanded.has(node.path) || Boolean(needle);
    const hasChildren = node.children.length > 0;
    return <div key={node.path} role="treeitem" aria-expanded={node.kind === 'directory' && hasChildren ? open : undefined}>
      <div className="agent-workspace-reference-tree-row" style={{ '--reference-depth': depth } as CSSProperties}>
        {node.kind === 'directory' && hasChildren
          ? <button type="button" className="agent-workspace-reference-disclosure" aria-label={`${open ? '收起' : '展开'}目录 ${node.name}`} onClick={() => toggleExpanded(node.path)}>{open ? <ChevronDown size={14}/> : <ChevronRight size={14}/>}</button>
          : <span className="agent-workspace-reference-spacer" aria-hidden="true"/>}
        <input type="checkbox" aria-label={`引用 ${node.kind === 'directory' ? '目录' : '文件'} ${node.path}`} checked={selectedPaths.has(node.path)} disabled={!selectedPaths.has(node.path) && selectedPaths.size >= 20} onChange={() => toggleSelected(node.path)}/>
        {node.kind === 'directory' ? open ? <FolderOpen size={16}/> : <Folder size={16}/> : <FileCode2 size={16}/>}
        <span title={node.path}>{node.name}</span>
        <small>{node.kind === 'directory' ? '目录' : '文件'}</small>
      </div>
      {node.kind === 'directory' && hasChildren && open && <div role="group">{renderNodes(node.children, depth + 1)}</div>}
    </div>;
  });
  const selectedEntries = entries.filter(entry => selectedPaths.has(entry.path));
  return <div className="agent-workspace-reference-picker-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="agent-workspace-reference-picker" role="dialog" aria-modal="true" aria-label="引用当前工作区文件或目录">
      <header><div><b>引用当前工作区</b><small>仅引用容器内路径，不上传或复制文件内容</small></div><button type="button" aria-label="关闭工作区引用" onClick={onClose}><X size={15}/></button></header>
      <input autoFocus aria-label="筛选工作区文件或目录" value={query} onChange={event => onQueryChange(event.target.value)} placeholder="筛选文件或目录…"/>
      <section className="agent-workspace-reference-tree" aria-label="当前工作区文件树">
        <header><div><b>选择文件或目录</b><span>展开目录后可选择任意子目录或子文件</span></div><em>{selectedEntries.length}/20</em></header>
        <div role="tree">{nodes.length ? renderNodes(nodes) : <p>当前工作区没有可引用的文件或目录。</p>}</div>
      </section>
      <footer><button type="button" onClick={onClose}>取消</button><button type="button" className="primary" disabled={!selectedEntries.length} onClick={() => onApply(selectedEntries)}>添加 {selectedEntries.length ? `${selectedEntries.length} 个引用` : '引用'}</button></footer>
    </section>
  </div>;
}

function workspaceTree(entries: WorkspaceEntry[], root: string): WorkspaceTreeNode[] {
  const nodes = new Map<string, WorkspaceTreeNode>();
  const ensureDirectory = (path: string): WorkspaceTreeNode => {
    const existing = nodes.get(path);
    if (existing) return existing;
    const node: WorkspaceTreeNode = { path, kind: 'directory', size: 0, name: path.split('/').pop() || path, children: [] };
    nodes.set(path, node);
    return node;
  };
  for (const entry of entries) {
    const relative = relativeWorkspacePath(entry.path, root);
    if (relative === '.' || relative.startsWith('../') || relative.startsWith('/')) continue;
    const parts = relative.split('/').filter(Boolean);
    let parentPath = root;
    for (let index = 0; index < parts.length; index += 1) {
      const path = `${parentPath}/${parts[index]}`;
      const isLeaf = index === parts.length - 1;
      const node = isLeaf && entry.kind === 'file'
        ? { ...entry, name: entry.displayName ?? parts[index], children: [] }
        : ensureDirectory(path);
      nodes.set(path, node);
      const siblings = parentPath === root ? undefined : ensureDirectory(parentPath).children;
      if (siblings && !siblings.some(candidate => candidate.path === path)) siblings.push(node);
      parentPath = path;
    }
  }
  const roots = [...nodes.values()].filter(node => {
    const parent = node.path.slice(0, node.path.lastIndexOf('/'));
    return parent === root;
  });
  const sort = (items: WorkspaceTreeNode[]) => {
    items.sort((a, b) => a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === 'directory' ? -1 : 1);
    items.forEach(item => sort(item.children));
  };
  sort(roots);
  return roots;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.ceil(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} MB`;
}

// The file tree is virtualized: only rows near the viewport are mounted and
// "expand all" loads just the directories whose rows are in view.
const FILE_TREE_ROW_HEIGHT = 28;
const FILE_TREE_OVERSCAN = 12;
const DIRECTORY_LOAD_CONCURRENCY = 4;
const EXPAND_ALL_SKIPPED_DIRECTORIES = new Set(['node_modules', '.git', '.venv', 'venv', '__pycache__', 'dist', 'build', 'target', '.gradle', '.idea', '.next', 'coverage', 'vendor']);

function WorkspaceFileTree({ entries, root, selectedFile, selectedPaths, expanded, pagination, loadingDirectories, onExpandedChange, onLoadMore, onSelect, onSelectionChange, onActivateDirectory, onContextMenu, fileDownloadUrl, repositoryBranches, expandAll, loadedDirectories }: { expandAll?: boolean; loadedDirectories?: Set<string>; repositoryBranches?: Map<string, WorkspaceGitRepository>; entries: WorkspaceEntry[]; root: string; selectedFile?: string; selectedPaths: Set<string>; expanded: Set<string>; pagination: Map<string, string | undefined>; loadingDirectories: Set<string>; onExpandedChange: (updater: (current: Set<string>) => Set<string>) => void; onLoadMore: (parentPath?: string) => void; onSelect: (path?: string) => void; onSelectionChange: (paths: Set<string>) => void; onActivateDirectory: (path?: string) => void; onContextMenu: (path: string, kind: 'file' | 'directory', event: ReactMouseEvent<HTMLButtonElement>) => void; fileDownloadUrl: (path: string) => string }) {
  const nodes = useMemo(() => workspaceTree(entries, root), [entries, root]);
  const selectionAnchor = useRef<string | undefined>(undefined);
  const rowRefs = useRef(new Map<string, HTMLDivElement>());
  const selectedNodes = useMemo(() => {
    const entriesByPath = new Map<string, WorkspaceTreeNode>();
    const collect = (items: WorkspaceTreeNode[]) => items.forEach(item => {
      entriesByPath.set(item.path, item);
      collect(item.children);
    });
    collect(nodes);
    return [...selectedPaths].map(path => entriesByPath.get(path)).filter((node): node is WorkspaceTreeNode => Boolean(node));
  }, [nodes, selectedPaths]);
  useEffect(() => {
    const copySelectedEntries = (event: KeyboardEvent) => {
      // Cmd/Ctrl+C copies names; Cmd/Ctrl+Shift+C copies workspace-relative paths.
      const isCopyKey = event.code === 'KeyC' || event.key.toLowerCase() === 'c';
      if (!isCopyKey || !(event.metaKey || event.ctrlKey) || event.altKey || !selectedNodes.length) return;
      const target = event.target as HTMLElement | null;
      if (target?.isContentEditable || target?.closest('input, textarea, select, [contenteditable=true]')) return;
      // A page text selection (e.g. inside a diff) keeps the native copy behaviour.
      const selection = window.getSelection();
      if (!event.shiftKey && selection && !selection.isCollapsed && selection.toString().trim()) return;
      event.preventDefault();
      const values = selectedNodes.map(node => event.shiftKey ? relativeWorkspacePath(node.path, root) : node.name);
      void copyTextToClipboard(values.join('\n')).catch(() => undefined);
    };
    document.addEventListener('keydown', copySelectedEntries);
    return () => document.removeEventListener('keydown', copySelectedEntries);
  }, [root, selectedNodes]);
  // In expand-all mode every directory is open except well-known generated
  // ones; manual toggles are kept as overrides so the parent set never grows.
  const [openOverrides, setOpenOverrides] = useState<Map<string, boolean>>(() => new Map());
  useEffect(() => { if (!expandAll) setOpenOverrides(new Map()); }, [expandAll]);
  const isOpen = useCallback((node: WorkspaceTreeNode) => node.kind === 'directory' && (
    expandAll ? (openOverrides.get(node.path) ?? (expanded.has(node.path) || !EXPAND_ALL_SKIPPED_DIRECTORIES.has(node.name))) : expanded.has(node.path)
  ), [expandAll, expanded, openOverrides]);
  const toggleDirectory = (node: WorkspaceTreeNode) => {
    if (expandAll) setOpenOverrides(current => new Map(current).set(node.path, !isOpen(node)));
    else onExpandedChange(current => { const next = new Set(current); if (next.has(node.path)) next.delete(node.path); else next.add(node.path); return next; });
  };
  type TreeRow = { kind: 'node'; node: WorkspaceTreeNode; depth: number } | { kind: 'more'; path: string; depth: number };
  const rows = useMemo(() => {
    const flat: TreeRow[] = [];
    const collect = (items: WorkspaceTreeNode[], depth = 0) => items.forEach(node => {
      flat.push({ kind: 'node', node, depth });
      if (node.kind === 'directory' && isOpen(node)) {
        collect(node.children, depth + 1);
        if (pagination.get(node.path)) flat.push({ kind: 'more', path: node.path, depth: depth + 1 });
      }
    });
    collect(nodes);
    return flat;
  }, [isOpen, nodes, pagination]);
  const visibleNodes = useMemo(() => rows.flatMap(row => row.kind === 'node' ? [{ node: row.node, depth: row.depth }] : []), [rows]);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const [viewport, setViewport] = useState({ top: 0, height: 480 });
  useEffect(() => {
    const element = scrollerRef.current;
    if (!element) return;
    const measure = () => setViewport(current => current.top === element.scrollTop && current.height === element.clientHeight ? current : { top: element.scrollTop, height: element.clientHeight });
    measure();
    element.addEventListener('scroll', measure, { passive: true });
    const observer = typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(measure);
    observer?.observe(element);
    return () => { element.removeEventListener('scroll', measure); observer?.disconnect(); };
  }, []);
  const startIndex = Math.max(0, Math.floor(viewport.top / FILE_TREE_ROW_HEIGHT) - FILE_TREE_OVERSCAN);
  const endIndex = Math.min(rows.length, Math.ceil((viewport.top + viewport.height) / FILE_TREE_ROW_HEIGHT) + FILE_TREE_OVERSCAN);
  // Load only directories that are open AND scrolled into the window.
  useEffect(() => {
    if (!expandAll) return;
    let budget = DIRECTORY_LOAD_CONCURRENCY - loadingDirectories.size;
    for (let index = startIndex; index < endIndex && budget > 0; index += 1) {
      const row = rows[index];
      if (row?.kind !== 'node' || row.node.kind !== 'directory' || !isOpen(row.node)) continue;
      if (loadedDirectories?.has(row.node.path) || loadingDirectories.has(row.node.path)) continue;
      onLoadMore(row.node.path);
      budget -= 1;
    }
  }, [endIndex, expandAll, isOpen, loadedDirectories, loadingDirectories, onLoadMore, rows, startIndex]);
  const selectedRowIndex = useMemo(() => selectedFile ? rows.findIndex(row => row.kind === 'node' && row.node.path === selectedFile) : -1, [rows, selectedFile]);
  useEffect(() => {
    // Source navigation can expand lazy directory pages before the target row
    // exists. Once it does, bring the selected row into view (rows are virtual).
    const element = scrollerRef.current;
    if (!element || selectedRowIndex < 0) return;
    const top = selectedRowIndex * FILE_TREE_ROW_HEIGHT;
    if (top < element.scrollTop || top + FILE_TREE_ROW_HEIGHT > element.scrollTop + element.clientHeight) {
      element.scrollTop = Math.max(0, top - element.clientHeight / 2);
    }
  }, [selectedFile, selectedRowIndex]);
  const selectEntry = (node: WorkspaceTreeNode, event: ReactMouseEvent<HTMLButtonElement>) => {
    const toggling = event.metaKey || event.ctrlKey;
    const anchorIndex = selectionAnchor.current ? visibleNodes.findIndex(item => item.node.path === selectionAnchor.current) : -1;
    const targetIndex = visibleNodes.findIndex(item => item.node.path === node.path);
    const deselectingOnlyEntry = node.kind === 'file'
      && !event.shiftKey
      && !toggling
      && selectedPaths.size === 1
      && selectedPaths.has(node.path);
    if (deselectingOnlyEntry) {
      onSelectionChange(new Set());
      selectionAnchor.current = undefined;
      if (node.kind === 'file') onSelect(undefined);
      else onActivateDirectory(undefined);
      return;
    }
    if (event.shiftKey && anchorIndex >= 0 && targetIndex >= 0) {
      const range = visibleNodes.slice(Math.min(anchorIndex, targetIndex), Math.max(anchorIndex, targetIndex) + 1).map(item => item.node.path);
      onSelectionChange(new Set(toggling ? [...selectedPaths, ...range] : range));
    } else if (toggling) {
      const next = new Set(selectedPaths);
      if (next.has(node.path)) next.delete(node.path); else next.add(node.path);
      onSelectionChange(next);
      selectionAnchor.current = node.path;
    } else {
      onSelectionChange(new Set([node.path]));
      selectionAnchor.current = node.path;
    }
    if (node.kind === 'file') onSelect(node.path);
    else {
      onActivateDirectory(node.path);
      toggleDirectory(node);
    }
  };
  const renderRow = (row: TreeRow) => {
    if (row.kind === 'more') {
      const loading = loadingDirectories.has(row.path);
      return <div key={`${row.path}\0more`} className="agent-file-tree-virtual-row"><button type="button" className="agent-file-tree-load-more" style={{ '--tree-depth': row.depth } as CSSProperties} disabled={loading} onClick={() => onLoadMore(row.path)}>{loading ? '正在加载…' : '加载更多'}</button></div>;
    }
    const { node, depth } = row;
    const open = isOpen(node);
    return <div key={node.path} className={`agent-file-tree-node agent-file-tree-virtual-row${node.kind === 'directory' && open ? ' open-directory' : ''}`}>
      <div ref={element => { if (element) rowRefs.current.set(node.path, element); else rowRefs.current.delete(node.path); }} className={`agent-file-tree-row${selectedPaths.has(node.path) ? ' selected' : ''}`} role="treeitem" aria-expanded={node.kind === 'directory' ? open : undefined} aria-level={depth + 1} aria-selected={selectedPaths.has(node.path)} style={{ '--tree-depth': depth } as CSSProperties}>
      {node.kind === 'directory' ? <button type="button" className="agent-file-tree-disclosure" aria-label={`${open ? '收起' : '展开'}目录 ${node.name}`} onClick={() => toggleDirectory(node)}>{open ? <ChevronDown size={13}/> : <ChevronRight size={13}/>}</button> : <span className="agent-tree-spacer" aria-hidden="true"/>}
      <button type="button" draggable={node.kind === 'file'} className={`agent-file-tree-item ${node.kind}${selectedFile === node.path ? ' active' : ''}`} onDragStart={event => {
        if (node.kind !== 'file') return;
        event.dataTransfer.effectAllowed = 'copy';
        event.dataTransfer.setData(WORKSPACE_FILE_TRANSFER_TYPE, node.path);
      }} onClick={event => selectEntry(node, event)} onContextMenu={event => { event.preventDefault(); if (node.kind === 'directory') onActivateDirectory(node.path); onContextMenu(node.path, node.kind, event); }}>
        {node.kind === 'directory' ? open ? <FolderOpen size={14}/> : <Folder size={14}/> : <FileCode2 size={14}/>}
        <span>{node.name}</span>
        {node.kind === 'directory' && (() => {
          const repo = repositoryBranches?.get(node.path.replace(/\/+$/, ''));
          if (!repo) return null;
          // ahead/behind compare HEAD with the locally cached upstream ref.
          // They remain useful when a live remote refresh is unavailable; the
          // remote_status flag describes freshness, not whether the counts exist.
          const hasSync = Boolean(repo.upstream) && repo.ahead !== undefined && repo.behind !== undefined;
          return <>
            <em className={`agent-file-tree-branch${repo.dirty ? ' dirty' : ''}`} title={`当前分支：${repo.branch}${repo.dirty ? '（有未提交改动）' : ''}`}><GitBranch size={10}/><span>{repo.branch}</span></em>
            {hasSync && (repo.ahead || repo.behind) ? <em className={`agent-file-tree-sync${repo.remote_status === 'verified' ? '' : ' unverified'}`} title={`${repo.ahead ? `本地跟踪分支显示本地领先 ${repo.ahead} 个提交（待推送）` : ''}${repo.ahead && repo.behind ? '；' : ''}${repo.behind ? `本地跟踪分支显示远端领先 ${repo.behind} 个提交（待拉取）` : ''}${repo.remote_status === 'verified' ? '；最近已核验远端' : '；按本地缓存的远端跟踪分支计算，尚未核验最新远端状态'}`}>{repo.behind ? <b className="behind">↙{repo.behind}</b> : null}{repo.ahead ? <b className="ahead">↗{repo.ahead}</b> : null}</em> : null}
          </>;
        })()}
      </button>
      {node.kind === 'file' && <span className="agent-file-tree-file-meta"><em className="agent-file-tree-size">{formatFileSize(node.size)}</em><a className="agent-file-tree-download" href={fileDownloadUrl(node.path)} aria-label={`下载 ${node.name}`} title={`下载 ${node.name}`}><Download size={12}/></a></span>}
      </div>
    </div>;
  };
  return <div ref={scrollerRef} className="agent-file-tree" role="tree" aria-label="工作区目录树">
    {rows.length ? <>
      <div aria-hidden="true" style={{ height: startIndex * FILE_TREE_ROW_HEIGHT }}/>
      {rows.slice(startIndex, endIndex).map(renderRow)}
      <div aria-hidden="true" style={{ height: (rows.length - endIndex) * FILE_TREE_ROW_HEIGHT }}/>
    </> : <p>当前目录没有可展示的文件。</p>}
    {pagination.get('') && <button type="button" className="agent-file-tree-load-more" disabled={loadingDirectories.has('')} onClick={() => onLoadMore()}>{loadingDirectories.has('') ? '正在加载…' : '加载更多'}</button>}
  </div>;
}

function WorkDirectoryCreator({ workspaceId, onClose, onCreated }: {
  workspaceId: string;
  onClose: () => void;
  onCreated: (directory: AgentSessionWorkDirectory) => void;
}) {
  const { api } = useAgentSessionGateway();
  const host = useAgentSessionHost();
  const [displayName, setDisplayName] = useState('');
  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);
  const [directorySearch, setDirectorySearch] = useState('');
  useEscapeClose(() => { if (!create.isPending) onClose(); });
  const detailsQuery = useQuery({
    queryKey: sessionQueryKey(host, 'work-directory-creation', workspaceId),
    queryFn: () => api.workspaceDetails(workspaceId),
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
  });
  const create = useMutation({
    mutationFn: () => api.createWorkDirectory(workspaceId, displayName.trim(), selectedPaths),
    onSuccess: directory => {
      onCreated(directory);
      setDisplayName('');
      setSelectedPaths([]);
      onClose();
    },
  });
  const details = detailsQuery.data;
  const searchParts = directorySearch.trim().split('/');
  const directoryNameFilter = searchParts.pop()!.toLocaleLowerCase();
  const validSearchPath = searchParts.every(segment => segment && segment !== '.' && segment !== '..' && !segment.includes('\\'));
  const parentPaths = details && validSearchPath
    ? [details.root, ...searchParts.map((_, index) => `${details.root}/${searchParts.slice(0, index + 1).join('/')}`)]
    : [];
  const directoryQueries = useQueries({
    queries: parentPaths.map(parentPath => ({
      queryKey: sessionQueryKey(host, 'work-directory-creation-level', workspaceId, parentPath),
      queryFn: async () => {
        const entries: WorkspaceEntry[] = [];
        let cursor: string | undefined;
        const seenCursors = new Set<string>();
        do {
          const page = await api.workspaceDirectory(workspaceId, { parentPath, cursor });
          entries.push(...page.entries.filter(entry => entry.kind === 'directory'));
          cursor = page.next_cursor ?? undefined;
          if (cursor && seenCursors.has(cursor)) throw new Error('目录分页未能继续，请稍后重试。');
          if (cursor) seenCursors.add(cursor);
        } while (cursor);
        return entries;
      },
      staleTime: 30_000,
      retry: (count: number, error: Error) => !(error instanceof ApiError && error.status < 500) && count < 2,
    })),
  });
  const ancestors: WorkspaceEntry[] = [];
  for (let index = 0; index < searchParts.length; index += 1) {
    const entry = directoryQueries[index]?.data?.find(item => item.path === parentPaths[index + 1]);
    if (!entry) break;
    ancestors.push(entry);
  }
  const directoryLoading = detailsQuery.isLoading || directoryQueries.some(query => query.isLoading);
  const directoryError = detailsQuery.error ?? directoryQueries.find(query => query.error)?.error;
  const validAncestors = ancestors.length === searchParts.length;
  const visibleDirectories = validAncestors
    ? (directoryQueries.at(-1)?.data ?? []).filter(entry => entry.path.split('/').pop()!.toLocaleLowerCase().includes(directoryNameFilter))
    : [];
  const browseDirectory = (path: string, open: boolean) => {
    const relativePath = relativeWorkspacePath(path, details!.root);
    const parent = relativePath.includes('/') ? relativePath.slice(0, relativePath.lastIndexOf('/')) : '';
    setDirectorySearch(open ? parent ? `${parent}/` : '' : `${relativePath}/`);
  };
  const togglePath = (path: string) => {
    setSelectedPaths(current => {
      if (current.includes(path)) return current.filter(item => item !== path);
      const next = [...current.filter(item => !item.startsWith(`${path}/`) && !path.startsWith(`${item}/`)), path];
      return next.sort();
    });
    if (!displayName.trim()) setDisplayName(path.split('/').pop() || path);
  };
  const renderDirectories = (nodes: WorkspaceEntry[], depth = 0): ReactNode => nodes.map(node => {
    const relativePath = relativeWorkspacePath(node.path, details!.root);
    const open = ancestors[depth]?.path === node.path;
    const checked = selectedPaths.includes(relativePath);
    const children = ancestors[depth + 1] ? [ancestors[depth + 1]] : visibleDirectories;
    return <div key={node.path} role="treeitem" aria-expanded={open} aria-level={depth + 1}>
      <div className="agent-work-directory-row" style={{ '--directory-depth': depth } as CSSProperties}>
        <button type="button" aria-label={(open ? '收起目录 ' : '展开目录 ') + relativePath} onClick={() => browseDirectory(node.path, open)}>{open ? <ChevronDown size={13}/> : <ChevronRight size={13}/>}</button>
        <input type="checkbox" aria-label={relativePath} checked={checked} disabled={!checked && selectedPaths.length >= 20} onChange={() => togglePath(relativePath)}/>
        <button type="button" className="agent-work-directory-browse" aria-label={`浏览目录 ${relativePath}`} title={relativePath} onClick={() => browseDirectory(node.path, open)}>{open ? <FolderOpen size={14}/> : <Folder size={14}/>}<span>{node.path.split('/').pop()}</span></button>
      </div>
      {open && <div role="group">{renderDirectories(children, depth + 1)}</div>}
    </div>;
  });
  const canSubmit = Boolean(displayName.trim() && selectedPaths.length && !create.isPending);
  return <div className="agent-work-directory-backdrop" onPointerDown={event => { if (event.target === event.currentTarget && !create.isPending) onClose(); }}>
    <section role="dialog" aria-modal="true" aria-labelledby="agent-work-directory-title" className="agent-work-directory-dialog agent-work-directory-create-dialog">
      <header><h2 id="agent-work-directory-title">新增工作区</h2><button type="button" aria-label="关闭新增工作区" disabled={create.isPending} onClick={onClose}><X size={16}/></button></header>
      <label className="agent-work-directory-name"><span>工作区名称</span><input autoFocus value={displayName} maxLength={160} placeholder="例如：后端服务" onChange={event => setDisplayName(event.target.value)}/></label>
      <section className="agent-work-directory-picker" aria-label="选择工作区目录">
        <header><b title={`从 ${details?.root ?? '当前用户工作区'} 中选择一个或多个子目录`}>选择目录</b><label className="agent-work-directory-search"><Search size={13}/><input type="search" aria-label="搜索目录" value={directorySearch} placeholder="按路径搜索，例如 adjust/aaa" onChange={event => setDirectorySearch(event.target.value)}/></label><em aria-label={`已选择 ${selectedPaths.length} 个目录，最多 20 个`}>{selectedPaths.length}/20</em></header>
        <div>
          {directoryLoading && <p>正在读取项目目录…</p>}
          {directoryError && <p className="error">{directoryError.message || '项目目录读取失败，请稍后重试。'}</p>}
          {!directoryLoading && !directoryError && !visibleDirectories.length && <p>{!directorySearch ? '项目根目录中还没有可选择的子目录。' : directorySearch.endsWith('/') && validAncestors ? '此目录没有子目录。' : '没有匹配的目录。'}</p>}
          {details && (ancestors.length > 0 || visibleDirectories.length > 0) && <div role="tree" aria-label="项目目录树">{renderDirectories(ancestors.length ? [ancestors[0]] : visibleDirectories)}</div>}
        </div>
      </section>
      {create.error && <p className="agent-work-directory-error">{create.error.message}</p>}
      <footer><span className="agent-work-directory-note">可多选，所选目录归入同一工作区</span><button type="button" className="secondary" disabled={create.isPending} onClick={onClose}>取消</button><button type="button" className="primary" disabled={!canSubmit} onClick={() => create.mutate()}>{create.isPending ? '正在创建…' : '创建工作区'}</button></footer>
    </section>
  </div>;
}

function WorkDirectoryEditor({ directory, workspaceId, onClose, onUpdated }: {
  directory: AgentSessionWorkDirectory;
  workspaceId: string;
  onClose: () => void;
  onUpdated: (directory: AgentSessionWorkDirectory) => void;
}) {
  const { api } = useAgentSessionGateway();
  const [displayName, setDisplayName] = useState(directory.display_name);
  const update = useMutation({
    mutationFn: () => api.updateWorkDirectory!(workspaceId, directory.id, displayName.trim()),
    onSuccess: updated => { onUpdated(updated); onClose(); },
  });
  useEscapeClose(() => { if (!update.isPending) onClose(); });
  const canSubmit = Boolean(displayName.trim() && displayName.trim() !== directory.display_name && !update.isPending);
  return <div className="agent-work-directory-backdrop" onPointerDown={event => { if (event.target === event.currentTarget && !update.isPending) onClose(); }}>
    <section role="dialog" aria-modal="true" aria-labelledby="agent-work-directory-edit-title" className="agent-work-directory-dialog agent-work-directory-edit-dialog">
      <header><div><span className="eyebrow">AGENT WORKSPACE</span><h2 id="agent-work-directory-edit-title">编辑工作区</h2></div><button type="button" aria-label="关闭编辑工作区" disabled={update.isPending} onClick={onClose}><X size={16}/></button></header>
      <label className="agent-work-directory-name"><span>工作区名称</span><input autoFocus value={displayName} maxLength={160} onChange={event => setDisplayName(event.target.value)} onKeyDown={event => { if (event.nativeEvent.isComposing || event.keyCode === 229) return; if (event.key === 'Enter' && canSubmit) update.mutate(); }}/></label>
      {update.error && <p className="agent-work-directory-error">{update.error instanceof Error ? update.error.message : '工作区更新失败，请稍后重试。'}</p>}
      <footer><button type="button" className="secondary" disabled={update.isPending} onClick={onClose}>取消</button><button type="button" className="primary" disabled={!canSubmit} onClick={() => update.mutate()}>{update.isPending ? '正在保存…' : '保存'}</button></footer>
    </section>
  </div>;
}

function selectedGitRepository(repositories: AgentSessionWorkspaceDetails['repositories'], selectedPath?: string) {
  return repositories
    // A repository may be exactly the selected work-directory root.  It is a
    // valid Git repository, not merely a workspace container: filtering it
    // out hides the complete Git sidebar for root workspaces such as
    // `hq-interface`, while an identically structured nested workspace works.
    .filter(item => selectedPath === item.path || Boolean(selectedPath?.startsWith(`${item.path}/`)))
    .sort((left, right) => right.path.length - left.path.length)[0];
}

function workspaceRootGitRepository(repositories: AgentSessionWorkspaceDetails['repositories'], workingDirectory?: string) {
  const root = workingDirectory?.replace(/\/+$/, '');
  return root ? repositories.find(repository => repository.path.replace(/\/+$/, '') === root) : undefined;
}

function gitChangeCounts(changes?: WorkspaceGitChanges) {
  return {
    staged: new Set((changes?.staged ?? []).map(file => file.path)).size,
    unstaged: new Set((changes?.unstaged ?? []).map(file => file.path)).size,
  };
}

function WorkspaceGitSidebar({ queryScope, loadBranches, switchBranch, onBranchSwitched, onRepositoryRead, branchSwitchDisabled, details, repository, mode, onModeChange, selectedCommit, onSelectCommit, syncRepository, loadLog, loadCommit, loadDiff, loadChanges, onOpenFileDiff, onOpenWorkingDiff, closedDiffEpoch }: {
  details: AgentSessionWorkspaceDetails;
  repository: AgentSessionWorkspaceDetails['repositories'][number];
  mode: 'history' | 'changes';
  onModeChange: (mode: 'history' | 'changes') => void;
  selectedCommit?: string;
  onSelectCommit: (commit?: string) => void;
  queryScope: readonly unknown[];
  loadBranches: () => Promise<import('../../types').WorkspaceGitBranches>;
  switchBranch: (body: import('../../types').WorkspaceGitSwitchWrite) => Promise<import('../../types').WorkspaceGitRepository>;
  onBranchSwitched: () => Promise<void>;
  onRepositoryRead: (repository: import('../../types').WorkspaceGitRepository) => void;
  branchSwitchDisabled: boolean;
  syncRepository: (repositoryPath: string) => Promise<void>;
  loadLog: (repositoryPath: string) => Promise<import('../../types').WorkspaceGitLog>;
  loadCommit: (repositoryPath: string, commit: string) => Promise<WorkspaceGitCommitDetails>;
  loadDiff: (repositoryPath: string, commit: string, path: string) => Promise<WorkspaceGitFileDiff>;
  loadChanges: (repositoryPath: string) => Promise<WorkspaceGitChanges>;
  onOpenFileDiff: (details: WorkspaceGitCommitDetails, diff: WorkspaceGitFileDiff) => void;
  onOpenWorkingDiff: (repository: WorkspaceGitChanges['repository'], kind: WorkspaceGitChangeKind, file: WorkspaceGitChangedFile, changes: WorkspaceGitChanges) => void;
  closedDiffEpoch: number;
}) {
  const [selectedCommitFile, setSelectedCommitFile] = useState<string>();
  const openedDiffRef = useRef<string | undefined>(undefined);
  const [workingDiffError, setWorkingDiffError] = useState('');
  const [syncError, setSyncError] = useState('');
  const [syncing, setSyncing] = useState(false);
  const [localOnly, setLocalOnly] = useState(false);
  const gitQueryClient = useQueryClient();
  useEffect(() => {
    openedDiffRef.current = undefined;
    setSelectedCommitFile(undefined);
    setWorkingDiffError('');
    setSyncError('');
    setSyncing(false);
    setLocalOnly(false);
  }, [repository.path]);
  useEffect(() => {
    if (!closedDiffEpoch) return;
    openedDiffRef.current = undefined;
    setSelectedCommitFile(undefined);
  }, [closedDiffEpoch]);
  const logQuery = useQuery({
    queryKey: [...queryScope, 'log'],
    queryFn: () => loadLog(repository.path),
    enabled: mode === 'history',
    staleTime: 15_000,
  });
  const lastPublishedHistory = useRef<import('../../types').WorkspaceGitLog | undefined>(undefined);
  useEffect(() => {
    if (!logQuery.data || lastPublishedHistory.current === logQuery.data) return;
    lastPublishedHistory.current = logQuery.data;
    onRepositoryRead(logQuery.data.repository);
  }, [logQuery.data, onRepositoryRead]);
  const changesQuery = useQuery({
    queryKey: [...queryScope, 'changes'],
    queryFn: () => loadChanges(repository.path),
    enabled: mode === 'changes',
    staleTime: 5_000,
  });
  const commitQuery = useQuery({
    queryKey: [...queryScope, 'commit', selectedCommit],
    queryFn: () => loadCommit(repository.path, selectedCommit!),
    enabled: Boolean(mode === 'history' && selectedCommit),
  });
  const diffQuery = useQuery({
    queryKey: [...queryScope, 'diff', selectedCommit, selectedCommitFile],
    queryFn: () => loadDiff(repository.path, selectedCommit!, selectedCommitFile!),
    enabled: Boolean(mode === 'history' && selectedCommit && selectedCommitFile),
  });
  useEffect(() => {
    if (!commitQuery.data || !diffQuery.data || !selectedCommitFile) return;
    const key = `${commitQuery.data.commit.id}:${selectedCommitFile}`;
    if (openedDiffRef.current === key) return;
    openedDiffRef.current = key;
    onOpenFileDiff(commitQuery.data, diffQuery.data);
  }, [commitQuery.data, diffQuery.data, onOpenFileDiff, selectedCommitFile]);
  const openWorkingFile = (kind: WorkspaceGitChangeKind, file: WorkspaceGitChangedFile) => {
    if (openedDiffRef.current === `${kind}:${file.path}` || !changesQuery.data) return;
    openedDiffRef.current = `${kind}:${file.path}`;
    setWorkingDiffError('');
    onOpenWorkingDiff(changesQuery.data.repository, kind, file, changesQuery.data);
  };
  const selectMode = (next: 'history' | 'changes') => {
    onModeChange(next);
    onSelectCommit(undefined);
    setSelectedCommitFile(undefined);
    setWorkingDiffError('');
    openedDiffRef.current = undefined;
  };
  const historyRepository = logQuery.data?.repository;
  const remoteVerified = historyRepository?.remote_status === 'verified' && !logQuery.isFetching;
  const ahead = remoteVerified ? historyRepository?.ahead : undefined;
  const behind = remoteVerified ? historyRepository?.behind : undefined;
  const upstream = historyRepository?.upstream;
  const commits = logQuery.data?.commits ?? [];
  const visibleCommits = localOnly && remoteVerified ? commits.filter(commit => commit.local_only) : commits;
  const refreshCurrentView = async () => {
    setSyncError('');
    setSyncing(true);
    try {
      await syncRepository(repository.path);
      await gitQueryClient.invalidateQueries({ queryKey: [...queryScope, 'branches'] });
      if (mode === 'history') await logQuery.refetch();
      else await changesQuery.refetch();
    } catch (error) {
      setSyncError(error instanceof Error ? error.message : '无法同步远端 Git 状态，请重试。');
      await logQuery.refetch();
    } finally {
      setSyncing(false);
    }
  };
  const refreshing = syncing || (mode === 'history' ? logQuery.isFetching : changesQuery.isFetching);
  return <aside className="agent-workspace-git-sidebar" aria-label="Git">
    <header><div><span><GitBranch size={15}/>Git</span><b title={workspaceRelativePath(repository.path, details.root)}>{workspaceRelativePath(repository.path, details.root)}</b></div><div className="agent-git-header-actions"><WorkspaceGitBranchMenu repository={repository} queryScope={queryScope} disabled={branchSwitchDisabled || refreshing}
      loadBranches={loadBranches} switchBranch={switchBranch} onSwitched={async () => {
        onSelectCommit(undefined);
        setSelectedCommitFile(undefined);
        setLocalOnly(false);
        openedDiffRef.current = undefined;
        await Promise.all([logQuery.refetch(), changesQuery.refetch(), onBranchSwitched()]);
      }}/><button type="button" aria-label="同步远端 Git 状态" title="同步远端 Git 状态" disabled={refreshing} onClick={() => void refreshCurrentView()}><RefreshCw className={refreshing ? 'spin' : undefined} size={13}/></button></div></header>
    <nav className="agent-git-view-tabs" aria-label="Git 视图"><button type="button" className={mode === 'history' ? 'active' : ''} aria-pressed={mode === 'history'} onClick={() => selectMode('history')}>提交记录</button><button type="button" className={mode === 'changes' ? 'active' : ''} aria-pressed={mode === 'changes'} onClick={() => selectMode('changes')}>本地改动</button></nav>
    {syncError && <p className="agent-git-error" role="alert">远端 Git 同步失败：{syncError}</p>}
    {mode === 'history' ? logQuery.isLoading ? <p className="agent-git-loading">正在读取提交历史…</p> : logQuery.isError ? <p className="agent-git-error">Git 历史读取失败。<button type="button" onClick={() => void logQuery.refetch()}>重试</button></p> : <div className="agent-git-history">
      <section className={`agent-git-sync-status${ahead ? ' has-local' : ''}`} aria-label="分支同步状态">
        <div><span>{ahead ? <ArrowUp size={13}/> : <Check size={13}/>}<b>{ahead ? `${ahead} 个提交待推送` : !remoteVerified ? '远端状态待确认' : behind ? `落后远端 ${behind} 个提交` : upstream ? '已与远端同步' : '未设置上游分支'}</b></span>{upstream && <small title={upstream}>跟踪 {upstream}{behind ? ` · 落后 ${behind}` : ''}</small>}{!remoteVerified && <small>刷新远端成功后确认推送状态</small>}{remoteVerified && !upstream && <small>设置 upstream 后可识别未推送提交</small>}</div>
        {Boolean(ahead) && <button type="button" className={localOnly ? 'active' : ''} aria-pressed={localOnly} onClick={() => { setLocalOnly(current => !current); onSelectCommit(undefined); setSelectedCommitFile(undefined); }}>{localOnly ? '查看全部' : '仅看待推送'}</button>}
      </section>
      <div className="agent-git-log">{visibleCommits.map(commit => <button key={commit.id} type="button" className={selectedCommit === commit.id ? 'active' : ''} onClick={() => { onSelectCommit(commit.id); setSelectedCommitFile(undefined); }}><span className="agent-git-commit-title"><b>{commit.subject || '（无提交说明）'}</b>{remoteVerified && commit.local_only && <i>待推送</i>}</span><span><code>{commit.short_id}</code><em>{commit.author}</em><time>{commit.date}</time></span></button>)}{!visibleCommits.length && <p>{localOnly ? '没有待推送的本地提交。' : '该仓库没有可展示的提交。'}</p>}</div>
      {selectedCommit && <WorkspaceGitCommitSidebarDetail
        details={commitQuery.data}
        loading={commitQuery.isLoading}
        error={commitQuery.isError}
        selectedPath={selectedCommitFile}
        onSelectFile={path => { openedDiffRef.current = undefined; setSelectedCommitFile(path); }}
        onClose={() => { onSelectCommit(undefined); setSelectedCommitFile(undefined); }}
      />}
    </div> : changesQuery.isLoading ? <p className="agent-git-loading">正在读取本地改动…</p> : changesQuery.isError ? <p className="agent-git-error">本地改动读取失败。<button type="button" onClick={() => void changesQuery.refetch()}>重试</button></p> : <div className="agent-git-local-changes">
      {workingDiffError && <p className="agent-git-error" role="alert">{workingDiffError}</p>}
      <GitChangedFilesSplit
        staged={changesQuery.data?.staged ?? []}
        unstaged={changesQuery.data?.unstaged ?? []}
        onSelect={(kind, file) => void openWorkingFile(kind, file)}
      />
    </div>}
  </aside>;
}

type WorkspaceToolTab =
  | { id: string; kind: 'launcher'; url?: string; title?: string }
  | { id: string; kind: 'browser'; url?: string; address?: string; title?: string; document?: string }
  | { id: 'files'; kind: 'files' }
  | { id: 'changes'; kind: 'changes' }
  | { id: 'inputs'; kind: 'inputs' }
  | { id: 'outputs'; kind: 'outputs' }
  | { id: 'children'; kind: 'children' }
  | { id: 'git'; kind: 'git'; details: WorkspaceGitCommitDetails; diff: WorkspaceGitFileDiff }
  | { id: 'git-working'; kind: 'git-working'; repository: WorkspaceGitChanges['repository']; changes: WorkspaceGitChanges; changeKind: WorkspaceGitChangeKind; file: WorkspaceGitChangedFile; diff?: WorkspaceGitFileDiff; loading: boolean; error?: string }
  | { id: 'subagents'; kind: 'subagents' }
  | { id: 'sidebar-chat'; kind: 'sidebar-chat' }
  | { id: string; kind: 'child'; childId: string; title: string }
  | { id: string; kind: 'terminal'; terminalInstanceId: string; bindingId?: string; workDirectoryId?: string; workingDirectory?: string };
type WorkspaceToolScopeState = { tabs: WorkspaceToolTab[]; tabOrder?: string[]; activeTabId?: string; selectedFile?: string; selectedChangeId?: string; selectedGitFile?: string; selectedGitCommit?: string; selectedGitRepositoryPath?: string; gitMode?: 'history' | 'changes'; selectedRuntimeTaskId?: string };
type MarkdownFileRequest = { key: string; path: string; line?: number };

type ChangedFileTreeNode<T> = { name: string; path: string; value?: T; children: ChangedFileTreeNode<T>[] };
type CollapsibleTreeNode = { name: string; path: string; children: CollapsibleTreeNode[] };

function collapseDirectoryChain<T extends CollapsibleTreeNode>(node: T): { node: T; label: string } {
  let terminal = node;
  const names = [node.name];
  // Keep the first directory which contains a changed file or multiple
  // branches visible. Everything before that is navigation-only context.
  while (terminal.children.length === 1 && terminal.children[0].children.length > 0) {
    terminal = terminal.children[0] as T;
    names.push(terminal.name);
  }
  return { node: terminal, label: names.join('/') };
}

function changedFileTree<T>(items: Array<{ path: string; value: T }>): ChangedFileTreeNode<T>[] {
  const roots: ChangedFileTreeNode<T>[] = [];
  for (const item of items) {
    const parts = item.path.split('/').filter(Boolean);
    let children = roots;
    let parentPath = '';
    parts.forEach((name, index) => {
      const path = parentPath ? `${parentPath}/${name}` : name;
      const leaf = index === parts.length - 1;
      let node = children.find(candidate => candidate.path === path);
      if (!node) {
        node = { name, path, value: leaf ? item.value : undefined, children: [] };
        children.push(node);
      }
      children = node.children;
      parentPath = path;
    });
  }
  const sort = (nodes: ChangedFileTreeNode<T>[]) => {
    nodes.sort((left, right) => Number(Boolean(right.children.length)) - Number(Boolean(left.children.length)) || left.name.localeCompare(right.name));
    nodes.forEach(node => sort(node.children));
  };
  sort(roots);
  return roots;
}

function ChangedFilesTree<T>({ items, selectedPath, title, empty, onSelect, renderMeta, collapsed: panelCollapsed = false, onToggleCollapsed }: {
  items: Array<{ path: string; value: T }>;
  selectedPath?: string;
  title: string;
  empty: string;
  onSelect: (value: T) => void;
  renderMeta?: (value: T) => ReactNode;
  collapsed?: boolean;
  onToggleCollapsed?: () => void;
}) {
  const tree = changedFileTree(items);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const renderTree = (nodes: ChangedFileTreeNode<T>[], depth = 0): ReactNode => nodes.map(node => {
    const collapsedDirectory = node.children.length ? collapseDirectoryChain(node) : undefined;
    const displayed = collapsedDirectory?.node ?? node;
    const directory = displayed.children.length > 0;
    const label = collapsedDirectory?.label ?? node.name;
    const open = !collapsed.has(displayed.path);
    const toggle = () => setCollapsed(current => {
      const next = new Set(current);
      if (next.has(displayed.path)) next.delete(displayed.path); else next.add(displayed.path);
      return next;
    });
    return <div key={node.path} className="agent-git-tree-node" role="treeitem" aria-expanded={directory ? open : undefined} aria-level={depth + 1}>
      <div className={`agent-git-tree-row${selectedPath === node.path ? ' active' : ''}`} style={{ '--git-tree-depth': depth } as CSSProperties}>
        {directory ? <button type="button" className="agent-git-tree-disclosure" aria-label={`${open ? '收起' : '展开'}目录 ${label}`} onClick={toggle}>{open ? <ChevronDown size={13}/> : <ChevronRight size={13}/>}</button> : <span className="agent-git-tree-spacer" aria-hidden="true"/>}
        <button type="button" className="agent-git-tree-item" title={displayed.path} onClick={() => { if (directory) toggle(); else if (node.value !== undefined) onSelect(node.value); }}><span>{directory ? open ? <FolderOpen size={14}/> : <Folder size={14}/> : <FileCode2 size={14}/>}</span><b>{directory ? `${label}/` : label}</b>{!directory && node.value !== undefined && renderMeta?.(node.value)}</button>
      </div>
      {directory && open && <div role="group">{renderTree(displayed.children as ChangedFileTreeNode<T>[], depth + 1)}</div>}
    </div>;
  });
  return <nav className={`agent-changes-file-tree${panelCollapsed ? ' collapsed' : ''}`} aria-label={title}>
    <header>
      {onToggleCollapsed
        ? <button type="button" aria-label={`${panelCollapsed ? '展开' : '收起'}${title}`} aria-expanded={!panelCollapsed} onClick={event => { event.preventDefault(); event.stopPropagation(); onToggleCollapsed(); }}>{panelCollapsed ? <ChevronRight size={13}/> : <ChevronDown size={13}/>}<b>{title}</b><span>{items.length}</span></button>
        : <><b>{title}</b><span>{items.length}</span></>}
    </header>
    {!panelCollapsed && (tree.length ? <div className="agent-git-file-tree" role="tree">{renderTree(tree)}</div> : <p>{empty}</p>)}
  </nav>;
}

function GitChangedFilesSplit({ staged, unstaged, selectedKind, selectedPath, onSelect }: {
  staged: WorkspaceGitChangedFile[];
  unstaged: WorkspaceGitChangedFile[];
  selectedKind?: WorkspaceGitChangeKind;
  selectedPath?: string;
  onSelect: (kind: WorkspaceGitChangeKind, file: WorkspaceGitChangedFile) => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [collapsed, setCollapsed] = useState<Record<'staged' | 'unstaged', boolean>>({ staged: false, unstaged: false });
  const [splitRatio, setSplitRatio] = useState(.5);
  const bothExpanded = !collapsed.staged && !collapsed.unstaged;
  const toggle = (panel: 'staged' | 'unstaged') => setCollapsed(current => ({ ...current, [panel]: !current[panel] }));
  const preventHorizontalNavigation = (event: ReactWheelEvent<HTMLDivElement>) => {
    if (Math.abs(event.deltaX) <= Math.abs(event.deltaY)) return;
    event.preventDefault();
    event.stopPropagation();
  };
  const startResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!bothExpanded || !containerRef.current) return;
    event.preventDefault();
    const container = containerRef.current;
    const update = (pointer: PointerEvent) => {
      const bounds = container.getBoundingClientRect();
      const ratio = (pointer.clientY - bounds.top) / bounds.height;
      setSplitRatio(Math.min(.8, Math.max(.2, ratio)));
    };
    const finish = () => {
      window.removeEventListener('pointermove', update);
      window.removeEventListener('pointerup', finish);
      window.removeEventListener('pointercancel', finish);
    };
    window.addEventListener('pointermove', update);
    window.addEventListener('pointerup', finish);
    window.addEventListener('pointercancel', finish);
  };
  const rows = collapsed.staged && collapsed.unstaged
    ? 'auto auto minmax(0,1fr)'
    : collapsed.staged
      ? 'auto minmax(0,1fr)'
      : collapsed.unstaged
        ? 'minmax(0,1fr) auto minmax(0,1fr)'
        : `minmax(0,${splitRatio}fr) 7px minmax(0,${1 - splitRatio}fr)`;
  return <div ref={containerRef} className={`agent-git-change-split${collapsed.staged && collapsed.unstaged ? ' both-collapsed' : ''}`} style={{ gridTemplateRows: rows }} onWheelCapture={preventHorizontalNavigation}>
    <ChangedFilesTree title="暂存区" empty="暂存区没有文件。" items={staged.map(file => ({ path: file.path, value: file }))} selectedPath={selectedKind === 'STAGED' ? selectedPath : undefined} onSelect={file => onSelect('STAGED', file)} renderMeta={file => <em>{file.status}</em>} collapsed={collapsed.staged} onToggleCollapsed={() => toggle('staged')}/>
    {bothExpanded && <div className="agent-git-change-resizer" role="separator" aria-label="调整暂存区和未暂存区高度" aria-orientation="horizontal" aria-valuemin={20} aria-valuemax={80} aria-valuenow={Math.round(splitRatio * 100)} onPointerDown={startResize}/>}
    <ChangedFilesTree title="未暂存" empty="没有未暂存文件。" items={unstaged.map(file => ({ path: file.path, value: file }))} selectedPath={selectedKind === 'UNSTAGED' ? selectedPath : undefined} onSelect={file => onSelect('UNSTAGED', file)} renderMeta={file => <em>{file.status}</em>} collapsed={collapsed.unstaged} onToggleCollapsed={() => toggle('unstaged')}/>
  </div>;
}

type WorkspaceGitTreeNode = { name: string; path: string; status?: string; children: WorkspaceGitTreeNode[] };

function gitCommitTree(files: WorkspaceGitCommitDetails['files']): WorkspaceGitTreeNode[] {
  const roots: WorkspaceGitTreeNode[] = [];
  for (const file of files) {
    const parts = file.path.split('/').filter(Boolean);
    let children = roots;
    let parentPath = '';
    parts.forEach((name, index) => {
      const path = parentPath ? `${parentPath}/${name}` : name;
      const leaf = index === parts.length - 1;
      let node = children.find(item => item.path === path);
      if (!node) {
        node = { name, path, status: leaf ? file.status : undefined, children: [] };
        children.push(node);
      }
      children = node.children;
      parentPath = path;
    });
  }
  const sort = (nodes: WorkspaceGitTreeNode[]) => {
    nodes.sort((left, right) => {
      const typeOrder = Number(Boolean(right.children.length)) - Number(Boolean(left.children.length));
      return typeOrder || left.name.localeCompare(right.name);
    });
    nodes.forEach(node => sort(node.children));
  };
  sort(roots);
  return roots;
}

function gitCommitTimestamp(value?: string): string {
  if (!value) return '未提供';
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime()) ? value : timestamp.toLocaleString('zh-CN', { hour12: false });
}

function WorkspaceGitCommitSidebarDetail({ details, loading, error, selectedPath, onSelectFile, onClose }: {
  details?: WorkspaceGitCommitDetails;
  loading: boolean;
  error: boolean;
  selectedPath?: string;
  onSelectFile: (path: string) => void;
  onClose: () => void;
}) {
  const tree = useMemo(() => gitCommitTree(details?.files ?? []), [details?.files]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [filesHeight, setFilesHeight] = useState(260);
  useEffect(() => {
    // A commit tree is a focused, finite list.  Show all changed leaves
    // immediately; long or deeply nested paths scroll in the tree pane.
    const directories: string[] = [];
    const collect = (nodes: WorkspaceGitTreeNode[]) => nodes.forEach(node => {
      if (!node.children.length) return;
      directories.push(node.path);
      collect(node.children);
    });
    collect(tree);
    setExpanded(new Set(directories));
  }, [tree]);
  const resizeFiles = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const container = event.currentTarget.parentElement;
    if (!container) return;
    const startY = event.clientY;
    const startHeight = filesHeight;
    const move = (moveEvent: PointerEvent) => {
      const maximum = Math.max(180, container.clientHeight - 190);
      setFilesHeight(Math.max(140, Math.min(maximum, startHeight + moveEvent.clientY - startY)));
    };
    const stop = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', stop);
      document.body.style.removeProperty('cursor');
      document.body.style.removeProperty('user-select');
    };
    document.body.style.cursor = 'row-resize';
    document.body.style.userSelect = 'none';
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', stop, { once: true });
  };
  const renderTree = (nodes: WorkspaceGitTreeNode[], depth = 0): ReactNode => nodes.map(node => {
    const collapsedDirectory = node.children.length ? collapseDirectoryChain(node) : undefined;
    const displayed = collapsedDirectory?.node ?? node;
    const directory = displayed.children.length > 0;
    const label = collapsedDirectory?.label ?? node.name;
    const open = expanded.has(displayed.path);
    const toggleDirectory = () => setExpanded(current => {
      const next = new Set(current);
      if (next.has(displayed.path)) next.delete(displayed.path);
      else next.add(displayed.path);
      return next;
    });
    return <div key={node.path} className="agent-git-tree-node" role="treeitem" aria-expanded={directory ? open : undefined} aria-level={depth + 1}>
      <div className={`agent-git-tree-row${selectedPath === node.path ? ' active' : ''}`} style={{ '--git-tree-depth': depth } as CSSProperties}>
        {directory ? <button type="button" className="agent-git-tree-disclosure" aria-label={`${open ? '收起' : '展开'}目录 ${label}`} onClick={toggleDirectory}>{open ? <ChevronDown size={13}/> : <ChevronRight size={13}/>}</button> : <span className="agent-git-tree-spacer" aria-hidden="true"/>}
        <button type="button" className="agent-git-tree-item" title={displayed.path} onClick={() => { if (directory) toggleDirectory(); else onSelectFile(node.path); }}><span>{directory ? open ? <FolderOpen size={14}/> : <Folder size={14}/> : <FileCode2 size={14}/>}</span><b>{directory ? `${label}/` : label}</b>{node.status && <em>{node.status}</em>}</button>
      </div>
      {directory && open && <div role="group">{renderTree(displayed.children as WorkspaceGitTreeNode[], depth + 1)}</div>}
    </div>;
  });
  if (loading) return <section className="agent-git-commit-detail"><p>正在读取提交详情…</p></section>;
  if (error) return <section className="agent-git-commit-detail"><p className="agent-git-error">提交详情读取失败。</p></section>;
  if (!details) return null;
  return <section className="agent-git-commit-detail agent-git-commit-sidebar" style={{ '--git-files-height': `${filesHeight}px` } as CSSProperties}>
    <header><button type="button" className="agent-git-commit-back" aria-label="返回提交历史" title="返回提交历史" onClick={onClose}><ArrowLeft size={14}/></button><div><b title={details.commit.subject}>{details.commit.subject || '（无提交说明）'}</b><span>{details.commit.short_id}</span></div></header>
    <section className="agent-git-commit-files">
      <header><div><b>提交文件</b><span><em>{details.files.length} 个文件</em></span></div></header>
      {tree.length ? <div className="agent-git-file-tree" role="tree" aria-label="提交文件树">{renderTree(tree)}</div> : <p>这个提交没有可展示的文件。</p>}
    </section>
    <div className="agent-git-review-resizer" role="separator" aria-label="调整文件与提交信息区域高度" aria-orientation="horizontal" onPointerDown={resizeFiles}/>
    <article className="agent-git-commit-info">
      <pre className="agent-git-commit-message">{details.commit.message || details.commit.subject || '（无提交说明）'}</pre>
      <dl><dt>Hash</dt><dd><code title={details.commit.id}>{details.commit.short_id}</code></dd><dt>作者</dt><dd>{details.commit.author || '未提供'}{details.commit.author_email && <> &lt;{details.commit.author_email}&gt;</>}</dd><dt>作者时间</dt><dd>{gitCommitTimestamp(details.commit.authored_at ?? details.commit.date)}</dd></dl>
    </article>
  </section>;
}

function WorkspaceGitFileDiffReview({ details, diff, diffPages, onOpenSource, onLoadMore }: { details: WorkspaceGitCommitDetails; diff: WorkspaceGitFileDiff; diffPages?: WorkspaceGitFileDiff[]; onOpenSource: (path: string, line: number) => void; onLoadMore?: () => void }) {
  const [mode, setMode] = useState<'unified' | 'split'>('split');
  const diffRootRef = useRef<HTMLElement>(null);
  const lines = useMemo(() => {
    let hunkOffset = 0;
    return (diffPages ?? [diff]).flatMap((page, pageIndex) => {
      const parsed = gitDiffLines(page.diff);
      const continued = pageIndex > 0 && diffPages?.[pageIndex - 1]?.continued_hunk;
      const linesInPage = parsed.map(line => ({ ...line, hunk: line.hunk + hunkOffset }));
      if (pageIndex > 0 && !continued && linesInPage.length) {
        linesInPage.unshift({ kind: 'context' as const, text: '⋯', hunk: hunkOffset + 1 });
      }
      hunkOffset += Math.max(1, parsed.at(-1)?.hunk ?? 0);
      return linesInPage;
    });
  }, [diff, diffPages]);
  const splitLines = useMemo(() => splitDiffRows(lines, (previous, next) => previous.hunk !== next.hunk), [lines]);
  const lineEndingOnly = useMemo(() => gitDiffIsLineEndingOnly(lines), [lines]);
  const marks = useMemo(() => splitDiffMarks(splitLines, diff.conflicted), [splitLines, diff.conflicted]);
  const inlineRanges = useMemo(() => diffInlineRanges(splitLines), [splitLines]);
  const changeIndexes = diffChangeStartIndexes(lines);
  // Git diff paths are always relative to the repository root, whereas the
  // shared workspace navigator expects a path in the current work-directory
  // coordinate system. Keep the Git root here so every navigation affordance
  // (including rows in split mode) uses the same absolute source path.
  const sourcePath = `${details.repository.path.replace(/\/+$/, '')}/${diff.path}`;
  const stopDiffOverscroll = (event: ReactWheelEvent<HTMLElement>) => {
    const pane = event.currentTarget;
    const maxTop = Math.max(0, pane.scrollHeight - pane.clientHeight);
    const maxLeft = Math.max(0, pane.scrollWidth - pane.clientWidth);
    const reachesVerticalBoundary = (event.deltaY < 0 && pane.scrollTop <= 0)
      || (event.deltaY > 0 && pane.scrollTop >= maxTop - 1);
    const reachesHorizontalBoundary = (event.deltaX < 0 && pane.scrollLeft <= 0)
      || (event.deltaX > 0 && pane.scrollLeft >= maxLeft - 1);
    event.stopPropagation();
    if (reachesVerticalBoundary || reachesHorizontalBoundary) {
      event.preventDefault();
      pane.scrollTop = Math.min(maxTop, Math.max(0, pane.scrollTop + event.deltaY));
      pane.scrollLeft = Math.min(maxLeft, Math.max(0, pane.scrollLeft + event.deltaX));
    }
  };
  const renderSplitLine = (entry: SplitDiffRow<GitDiffLine>['before'], side: 'before' | 'after', rowIndex: number) => {
    if (!entry) return <div key={`${side}:${rowIndex}`} className="agent-diff-line empty" aria-hidden="true"/>;
    const { line, index } = entry;
    const number = side === 'before' ? line.oldLine : line.newLine;
    return <div className={`agent-diff-line ${line.kind}`} data-diff-change-index={changeIndexes.includes(index) ? index : undefined} key={`${side}:${rowIndex}:${line.oldLine ?? ''}:${line.newLine ?? ''}:${line.text}`} title={`双击打开源文件第 ${sourceLineForGitDiffLine(lines, index)} 行`} onDoubleClick={() => onOpenSource(sourcePath, sourceLineForGitDiffLine(lines, index))}><i>{number ?? ''}</i><HighlightedDiffCode path={diff.path} value={line.text || ' '} ranges={inlineRanges.get(index)}/></div>;
  };
  return <section ref={diffRootRef} className="agent-git-file-diff-review">
    <header><div><b title={diff.path}>{diff.path}</b><small><code>{details.commit.short_id}</code><span title={details.commit.subject}>{details.commit.subject || '（无提交说明）'}</span>{lineEndingOnly && <em>仅行尾格式变化（CRLF/LF）</em>}{diff.truncated && <em>还有后续内容</em>}</small></div><div className="agent-changes-diff-actions"><DiffChangeNavigation rootRef={diffRootRef} resetKey={`${details.commit.id}:${diff.path}`} changeIndexes={changeIndexes}/><button type="button" className="agent-open-source-file" onClick={() => onOpenSource(sourcePath, sourceLineForGitDiffLine(lines, lines.findIndex(line => line.kind !== 'deletion')))}><FileCode2 size={12}/>查看源文件</button>{lines.length > 0 && <div className="agent-diff-mode"><button type="button" className={mode === 'unified' ? 'active' : ''} onClick={() => setMode('unified')}>统一</button><button type="button" className={mode === 'split' ? 'active' : ''} onClick={() => setMode('split')}>并排</button></div>}</div></header>
    {!lines.length ? <p className="agent-git-file-diff-empty">{diff.diff ? '该文件没有可展示的文本行级 Diff。' : '该文件没有可显示的文本 Diff。'}</p> : mode === 'unified'
      ? <VirtualUnifiedDiff lines={lines} path={diff.path} inlineRanges={inlineRanges} changeIndexes={changeIndexes} resetKey={`${details.commit.id}:${diff.path}`} rootRef={diffRootRef} onWheelCapture={stopDiffOverscroll} onDoubleClick={line => onOpenSource(sourcePath, sourceLineForGitDiffLine(lines, line))} onReachEnd={onLoadMore}/>
      : <SharedSplitDiff rootRef={diffRootRef} resetKey={`${details.commit.id}:${diff.path}`} marks={marks} before={splitLines.map((row, index) => renderSplitLine(row.before, 'before', index))} after={splitLines.map((row, index) => renderSplitLine(row.after, 'after', index))} onReachEnd={onLoadMore}/>
    }
  </section>;
}

function WorkspaceGitCommitReview({ details, initialDiff, loadDiff, onOpenSource }: {
  details: WorkspaceGitCommitDetails;
  initialDiff: WorkspaceGitFileDiff;
  loadDiff: (path: string, cursor?: string) => Promise<WorkspaceGitFileDiff>;
  onOpenSource: (path: string, line: number) => void;
}) {
  const [selectedPath, setSelectedPath] = useState(initialDiff.path);
  const diffQuery = useQuery({
    queryKey: ['workspace-git-commit-review-diff', details.repository.path, details.commit.id, selectedPath],
    queryFn: () => selectedPath === initialDiff.path ? Promise.resolve(initialDiff) : loadDiff(selectedPath),
  });
  const [pages, setPages] = useState<Array<WorkspaceGitFileDiff & { request_cursor?: string }>>([initialDiff]);
  const [loadingPage, setLoadingPage] = useState(false);
  const [pageError, setPageError] = useState<string | undefined>();
  const loadedCursors = useRef(new Set<string>());
  const activeDiff = diffQuery.data;
  useEffect(() => {
    setPages(current => activeDiff ? [activeDiff, ...current.filter(page => page.request_cursor)] : []);
    setPageError(undefined);
    loadedCursors.current = new Set();
  }, [activeDiff]);
  const nextPage = pages.at(-1)?.next_cursor;
  const loadNextPage = useCallback(async () => {
    if (!nextPage || loadingPage || !activeDiff || loadedCursors.current.has(nextPage)) return;
    const requestedCursor = nextPage;
    loadedCursors.current.add(requestedCursor);
    setLoadingPage(true);
    setPageError(undefined);
    try {
      const page = await loadDiff(selectedPath, requestedCursor);
      setPages(current => current.some(item => item.request_cursor === requestedCursor) ? current : [...current, { ...page, request_cursor: requestedCursor }]);
    } catch {
      loadedCursors.current.delete(requestedCursor);
      setPageError('后续 Diff 加载失败，可重试。');
    } finally {
      setLoadingPage(false);
    }
  }, [activeDiff, loadDiff, loadingPage, nextPage, selectedPath]);
  return <section className="agent-git-commit-review">
    <ChangedFilesTree
      title="提交文件"
      empty="这个提交没有可展示的文件。"
      items={details.files.map(file => ({ path: file.path, value: file }))}
      selectedPath={selectedPath}
      onSelect={file => { setSelectedPath(file.path); setPages([]); loadedCursors.current = new Set(); }}
      renderMeta={file => <em>{file.status}</em>}
    />
    {diffQuery.isLoading ? <div className="agent-changes-empty"><span>正在读取文件 Diff…</span></div> : diffQuery.isError || !activeDiff ? <div className="agent-changes-empty"><b>文件 Diff 读取失败</b><span>请重新选择文件后重试。</span></div> : <div className="agent-git-paged-diff"><WorkspaceGitFileDiffReview details={details} diff={{ ...activeDiff, truncated: Boolean(nextPage), next_cursor: nextPage }} diffPages={pages} onLoadMore={nextPage && !loadingPage ? () => void loadNextPage() : undefined} onOpenSource={onOpenSource}/>{pageError && <p role="alert">{pageError}<button type="button" onClick={() => void loadNextPage()}>重试</button></p>}{nextPage && <button type="button" className="agent-git-load-more-diff" disabled={loadingPage} onClick={() => void loadNextPage()}>{loadingPage ? '正在加载后续 Diff…' : '加载后续 Diff'}</button>}</div>}
  </section>;
}
function WorkspaceGitWorkingDiffReview({ tab, onOpenSource, onSelectFile }: {
  tab: Extract<WorkspaceToolTab, { kind: 'git-working' }>;
  onOpenSource: (path: string, line: number) => void;
  onSelectFile: (kind: WorkspaceGitChangeKind, file: WorkspaceGitChangedFile) => void;
}) {
  const details: WorkspaceGitCommitDetails = {
    repository: tab.repository,
    commit: {
      id: tab.changeKind,
      short_id: tab.changeKind === 'STAGED' ? '暂存区' : '未暂存',
      author: '',
      date: '',
      subject: tab.diff?.conflicted ? '合并冲突 · 当前分支与工作区' : tab.changeKind === 'STAGED' ? '已加入暂存区' : '尚未加入暂存区',
    },
    files: [tab.file],
  };
  return <section className="agent-git-commit-review agent-git-working-review">
    <aside className="agent-git-working-file-trees" aria-label="本地改动文件">
      <GitChangedFilesSplit staged={tab.changes.staged} unstaged={tab.changes.unstaged} selectedKind={tab.changeKind} selectedPath={tab.file.path} onSelect={onSelectFile}/>
    </aside>
    {tab.loading ? <div className="agent-changes-empty"><span>正在读取文件 Diff…</span></div> : tab.error ? <div className="agent-changes-empty"><b>文件 Diff 读取失败</b><span>{tab.error}</span></div> : tab.diff ? <WorkspaceGitFileDiffReview details={details} diff={tab.diff} onOpenSource={onOpenSource}/> : <div className="agent-changes-empty"><span>选择一个文件查看 Diff。</span></div>}
  </section>;
}
type CandidateFilePreviewRequest = { key: string; filename: string; url: string };
type WorkspaceUpload = { id: string; file: File; progress: number; state: 'uploading' | 'failed' };

function SshAccessGuide({
  host, port, path, onClose,
}: { host: string; port: number; path: string; onClose: () => void }) {
  const [copied, setCopied] = useState<string>();
  useEscapeClose(onClose);
  const copy = (field: string, value: string) => {
    void navigator.clipboard.writeText(value).then(() => {
      setCopied(field);
      window.setTimeout(() => setCopied(current => current === field ? undefined : current), 1500);
    });
  };
  const fields = [
    ['host', '主机 / IP', host],
    ['port', '端口', String(port)],
    ['path', '当前会话工作目录', path],
  ] as const;

  return <div className="agent-ssh-access-backdrop" onPointerDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="agent-ssh-access-guide" role="dialog" aria-modal="true" aria-labelledby="agent-ssh-access-title">
      <header><div><span className="eyebrow">SSH ACCESS</span><h2 id="agent-ssh-access-title">SSH 接入说明</h2><p>以下信息只对应当前会话的持久工作目录。</p></div><button type="button" aria-label="关闭 SSH 接入说明" onClick={onClose}><X size={18}/></button></header>
      <div className="agent-ssh-access-fields">{fields.map(([field, label, value]) => <div key={field}><span>{label}</span><code title={value}>{value}</code><button type="button" aria-label={`复制${label}`} onClick={() => copy(field, value)}><Copy size={12}/>{copied === field ? '已复制' : '复制'}</button></div>)}</div>
      <ol>
        <li>在你的设备上生成并保管自己的 SSH 私钥；只向 SSH 管理员提交对应的 <code>.pub</code> 公钥。</li>
        <li>在 JetBrains Gateway 或 SSH 客户端中填写上方主机和端口，使用已授权的个人 SSH 用户名与私钥认证。</li>
        <li>认证成功后，只打开上方“当前会话工作目录”。FlowWeave 不接收、保存或展示私钥。</li>
      </ol>
      <aside className="agent-ssh-access-warning"><ShieldAlert size={17}/><div><b>当前尚未具备会话级 SSH 隔离</b><p>现在的 <code>flowweave</code> 是共享的宿主机 SSH 账户；它能访问 Unix 文件权限允许的目录，而不只是此会话目录。因此它只能用于本机开发或可信单用户环境，不能作为多用户生产访问方案。</p></div></aside>
      <footer><button type="button" className="primary" onClick={onClose}>我已了解</button></footer>
    </section>
  </div>;
}

function workspaceToolBounds(available: number) {
  return { minimum: available * .25, maximum: available * .75, activation: available * .045 };
}

function clampWorkspaceToolWidth(value: number, available = window.innerWidth): number {
  const { minimum, maximum } = workspaceToolBounds(available);
  return Math.max(minimum, Math.min(maximum, value));
}

function clampConversationRailWidth(value: number): number {
  const minimum = 240;
  const maximum = 560;
  if (window.innerWidth <= 1100) return Math.max(minimum, Math.min(maximum, value));
  return Math.max(minimum, Math.min(maximum, window.innerWidth - 700, value));
}


type ConversationFilePreviewRequest =
  | { key: string; kind: 'workspace'; path: string; filename: string; mimeType?: string; imageDataUrl?: string | null; attachment?: AgentAttachment; previewBindingId?: string; childParentId?: string; previewWorkingDirectory?: string; draftAttachmentOwnerId?: string }
  | { key: string; kind: 'directory'; path: string; filename: string }
  | { key: string; kind: 'candidate'; filename: string; url: string; fieldKey: string; relativePath: string }
  | { key: string; kind: 'image'; filename: string; url: string };

function ConversationFilePreviewDialog({ request, gallery = [], onNavigate, workspaceId, bindingId, workDirectoryId, onClose, onOpenInTab, onOpenWorkspaceFile }: {
  request: ConversationFilePreviewRequest;
  /** Images of the same conversation in display order; enables previous/next navigation. */
  gallery?: ConversationFilePreviewRequest[];
  onNavigate?: (request: ConversationFilePreviewRequest) => void;
  workspaceId: string;
  bindingId?: string;
  workDirectoryId?: string;
  onClose: () => void;
  onOpenInTab: (request: ConversationFilePreviewRequest, htmlDocument?: string, sourceUrl?: string) => void;
  onOpenWorkspaceFile: (href: string, sourcePath: string) => boolean;
}) {
  const { api, fileUrl } = useAgentSessionGateway();
  const host = useAgentSessionHost();
  const [fullScreen, setFullScreen] = useState(false);
  const [imageScale, setImageScale] = useState(1);
  const [imageOffset, setImageOffset] = useState({ x: 0, y: 0 });
  const [previewState, setPreviewState] = useState<{ path: string; content: string; totalBytes: number; nextOffset?: number }>();
  const [previewMoreLoading, setPreviewMoreLoading] = useState(false);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const imageDragRef = useRef<{ pointerId: number; x: number; y: number; offsetX: number; offsetY: number } | undefined>(undefined);
  const resetImageViewport = () => {
    setImageScale(1);
    setImageOffset({ x: 0, y: 0 });
  };
  useEscapeClose(onClose);
  useEffect(() => {
    setFullScreen(false);
    resetImageViewport();
    titleRef.current?.focus();
  }, [request.key]);

  const workspaceRequest = request.kind === 'workspace' ? request : undefined;
  const previewBindingId = workspaceRequest?.previewBindingId ?? bindingId;
  const draftAttachmentOwnerId = workspaceRequest?.draftAttachmentOwnerId;
  const fileOptions = useMemo(
    () => ({
      bindingId: previewBindingId,
      workDirectoryId,
      draftAttachmentOwnerId,
      includeHidden: Boolean(workspaceRequest?.attachment),
    }),
    [previewBindingId, workDirectoryId, draftAttachmentOwnerId, workspaceRequest?.attachment],
  );
  const childParentId = workspaceRequest?.childParentId;
  const previewFileUrl = useCallback((path: string, download = false) => childParentId && previewBindingId
    ? childSessionFileUrl(childParentId, previewBindingId, path)
    : fileUrl(workspaceId, path, { ...fileOptions, download }),
  [childParentId, fileOptions, fileUrl, previewBindingId, workspaceId]);
  const readPreview = useCallback((offset?: number, signal?: AbortSignal) => childParentId && previewBindingId
    ? agentWorkspaceApi.agentChildFilePreview(childParentId, previewBindingId, workspaceRequest!.path, signal)
    : api.filePreview(workspaceId, workspaceRequest!.path, fileOptions, offset, signal),
  [api, childParentId, fileOptions, previewBindingId, workspaceId, workspaceRequest]);
  const textPreviewable = Boolean(workspaceRequest && isTextPreviewable(workspaceRequest.path, workspaceRequest.mimeType));
  const htmlPreviewable = Boolean(workspaceRequest && isHtmlPreviewable(workspaceRequest.path, workspaceRequest.mimeType));
  const previewQuery = useQuery({
    queryKey: sessionQueryKey(host, 'conversation-file-preview', workspaceId, previewBindingId, childParentId, draftAttachmentOwnerId, workspaceRequest?.path, fileOptions.includeHidden ? 'include-hidden' : undefined),
    queryFn: async ({ signal }) => {
      let preview = await readPreview(undefined, signal);
      while (htmlPreviewable && preview.nextOffset !== undefined) {
        const next = await readPreview(preview.nextOffset, signal);
        preview = {
          content: preview.content + next.content,
          totalBytes: next.totalBytes || preview.totalBytes,
          nextOffset: next.nextOffset,
        };
      }
      return preview;
    },
    enabled: textPreviewable,
    retry: false,
  });
  useEffect(() => {
    if (!workspaceRequest || !previewQuery.data) {
      setPreviewState(undefined);
      return;
    }
    setPreviewState({ path: workspaceRequest.path, ...previewQuery.data });
  }, [previewQuery.data, workspaceRequest]);
  const loadMorePreview = useCallback(async () => {
    if (!workspaceRequest || previewState?.nextOffset === undefined || previewMoreLoading) return;
    setPreviewMoreLoading(true);
    try {
      const next = await readPreview(previewState.nextOffset);
      setPreviewState(current => current?.path === workspaceRequest.path ? {
        path: workspaceRequest.path,
        content: current.content + next.content,
        totalBytes: next.totalBytes || current.totalBytes,
        nextOffset: next.nextOffset,
      } : current);
    } finally {
      setPreviewMoreLoading(false);
    }
  }, [previewMoreLoading, previewState, readPreview, workspaceRequest]);

  const path = request.kind === 'workspace' || request.kind === 'directory' ? request.path : request.kind === 'candidate' ? request.relativePath : request.url;
  const sourceUrl = request.kind === 'workspace'
    ? request.imageDataUrl || previewFileUrl(request.path)
    : request.kind === 'directory' ? '' : request.url;
  const viewerUrl = workspaceRequest && !childParentId && host.id === 'agent-workspace'
    ? agentWorkspaceFileViewerUrl(workspaceId, workspaceRequest.path, fileOptions)
    : undefined;
  const downloadUrl = workspaceRequest ? previewFileUrl(workspaceRequest.path, true) : undefined;
  const canPreviewImage = Boolean(workspaceRequest && (workspaceRequest.mimeType?.startsWith('image/') || /\.(?:avif|gif|jpe?g|png|svg|webp)$/i.test(workspaceRequest.path)));
  const canPreviewPdf = Boolean(workspaceRequest && (workspaceRequest.mimeType === 'application/pdf' || /\.pdf$/i.test(workspaceRequest.path)));
  const canPreviewHtml = Boolean(workspaceRequest && isHtmlPreviewable(workspaceRequest.path, workspaceRequest.mimeType));
  const htmlPreviewDocument = useMemo(() => previewState && canPreviewHtml && workspaceRequest
    ? sandboxedHtmlPreviewDocument(
      previewState.content,
      workspaceRequest.path,
      path => previewFileUrl(path),
    )
    : undefined, [canPreviewHtml, previewFileUrl, previewState, workspaceRequest]);
  const lightweightPreview = Boolean(previewState && (previewState.totalBytes > 128 * 1024 || previewState.content.length > 128 * 1024));
  const imagePreviewable = request.kind === 'image' || canPreviewImage;
  const MAX_SCALE = 8;
  const zoomTo = (next: number) => {
    const clamped = Math.min(MAX_SCALE, Math.max(1, next));
    setImageScale(clamped);
    if (clamped === 1) setImageOffset({ x: 0, y: 0 });
  };
  const imageScaleRef = useRef(1);
  imageScaleRef.current = imageScale;
  const dialogRef = useRef<HTMLElement>(null);
  const imageMode = request.kind === 'image' || Boolean(request.kind === 'workspace' && (request.mimeType?.startsWith('image/') || /\.(?:avif|gif|jpe?g|png|svg|webp)$/i.test(request.path)));
  useEffect(() => {
    const element = dialogRef.current;
    if (!element || !imageMode) return;
    // React registers wheel handlers as passive, where preventDefault is ignored and the browser
    // zooms the whole page together with the image. A native non-passive listener is required.
    const onWheel = (event: WheelEvent) => {
      if (event.ctrlKey || event.metaKey) {
        // Trackpad pinch arrives as ctrl+wheel; Cmd/Ctrl+wheel is the mouse equivalent.
        event.preventDefault();
        const speed = event.ctrlKey && !event.metaKey ? 0.01 : 0.0016;
        zoomTo(imageScaleRef.current * Math.exp(-event.deltaY * speed * (event.deltaMode === 1 ? 16 : 1)));
        return;
      }
      if (imageScaleRef.current > 1) {
        // Two-finger scrolling pans a zoomed image; containing it also stops the browser's
        // swipe-back gesture from firing.
        event.preventDefault();
        setImageOffset(current => ({ x: current.x - event.deltaX, y: current.y - event.deltaY }));
      }
    };
    element.addEventListener('wheel', onWheel, { passive: false });
    return () => element.removeEventListener('wheel', onWheel);
  }, [imageMode]);
  const galleryIndex = gallery.findIndex(item => item.key === request.key || ('url' in item && 'url' in request && item.url === request.url) || ('path' in item && 'path' in request && item.path === request.path));
  const stepGallery = (direction: -1 | 1) => {
    if (gallery.length < 2 || !onNavigate) return;
    const next = gallery[(Math.max(galleryIndex, 0) + direction + gallery.length) % gallery.length];
    if (next) onNavigate(next);
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target && (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))) return;
      const zoomed = imageScale > 1;
      if ((event.metaKey || event.ctrlKey) && !['+', '=', '-', '_', '0'].includes(event.key)) return;
      if (event.key === '+' || event.key === '=') { event.preventDefault(); zoomTo(imageScale * 1.25); }
      else if (event.key === '-' || event.key === '_') { event.preventDefault(); zoomTo(imageScale / 1.25); }
      else if (event.key === '0') { event.preventDefault(); resetImageViewport(); }
      else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight' || event.key === 'ArrowUp' || event.key === 'ArrowDown') {
        const left = event.key === 'ArrowLeft', right = event.key === 'ArrowRight';
        if (zoomed) {
          event.preventDefault();
          const step = event.shiftKey ? 160 : 60;
          setImageOffset(current => ({ x: current.x + (left ? step : right ? -step : 0), y: current.y + (event.key === 'ArrowUp' ? step : event.key === 'ArrowDown' ? -step : 0) }));
        } else if (left || right || event.key === 'ArrowUp' || event.key === 'ArrowDown') {
          if (gallery.length > 1) { event.preventDefault(); stepGallery(left || event.key === 'ArrowUp' ? -1 : 1); }
        }
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  });
  const startImageDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (imageScale === 1 || event.button !== 0) return;
    imageDragRef.current = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, offsetX: imageOffset.x, offsetY: imageOffset.y };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const moveImageDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = imageDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    setImageOffset({ x: drag.offsetX + event.clientX - drag.x, y: drag.offsetY + event.clientY - drag.y });
  };
  const endImageDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (imageDragRef.current?.pointerId !== event.pointerId) return;
    imageDragRef.current = undefined;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  };
  const imagePreview = imagePreviewable && <div className="agent-image-preview-stage">
    <div
      className={`agent-image-preview-viewport${imageScale > 1 ? ' zoomed' : ''}`}
      onDoubleClick={resetImageViewport}
      onPointerDown={startImageDrag}
      onPointerMove={moveImageDrag}
      onPointerUp={endImageDrag}
      onPointerCancel={endImageDrag}
    ><img
      className="agent-file-media-preview"
      src={sourceUrl}
      alt={request.filename}
      draggable={false}
      style={{ transform: `translate(${imageOffset.x}px, ${imageOffset.y}px) scale(${imageScale})` }}
    /></div>
    {gallery.length > 1 && <>
      <button type="button" className="agent-image-nav prev" aria-label="上一张图片" title="上一张（←）" onClick={() => stepGallery(-1)}><ChevronLeft size={20}/></button>
      <button type="button" className="agent-image-nav next" aria-label="下一张图片" title="下一张（→）" onClick={() => stepGallery(1)}><ChevronRight size={20}/></button>
    </>}
    <div className="agent-image-toolbar" role="toolbar" aria-label="图片查看">
      <button type="button" aria-label="缩小" title="缩小（-）" disabled={imageScale <= 1} onClick={() => zoomTo(imageScale / 1.25)}><Minus size={14}/></button>
      <button type="button" className="scale" aria-label="还原大小" title="还原（0 或双击）" onClick={resetImageViewport}>{Math.round(imageScale * 100)}%</button>
      <button type="button" aria-label="放大" title="放大（+）" disabled={imageScale >= MAX_SCALE} onClick={() => zoomTo(imageScale * 1.25)}><Plus size={14}/></button>
      {gallery.length > 1 && <span className="count" aria-live="polite">{Math.max(galleryIndex, 0) + 1} / {gallery.length}</span>}
    </div>
  </div>;

  return createPortal(<div className="agent-file-preview-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section ref={dialogRef} className={`agent-file-preview-dialog${fullScreen ? ' fullscreen' : ''}`} role="dialog" aria-modal="true" aria-label="文件预览">
      <header>
        <div><span className="eyebrow">FILE PREVIEW</span><h2 ref={titleRef} tabIndex={-1} title={path}>{request.filename}</h2><small title={path}>{path}</small></div>
        <div className="agent-file-preview-dialog-actions">
          {downloadUrl && <a href={downloadUrl} download={childParentId ? request.filename : undefined}><Download size={14}/>下载</a>}
          <button type="button" aria-label={fullScreen ? '退出全屏预览' : '全屏预览'} title={fullScreen ? '退出全屏' : '全屏'} onClick={() => setFullScreen(current => !current)}>{fullScreen ? <Minimize2 size={16}/> : <Maximize2 size={16}/>}</button>
          <button type="button" aria-label="关闭文件预览" title="关闭" onClick={onClose}><X size={17}/></button>
        </div>
      </header>
      <div className="agent-file-preview-dialog-content">
        {request.kind === 'directory'
          ? <p>此链接指向工作目录，不是文件，因此无法预览。请在文件标签页中选择具体文件查看。</p>
          : request.kind === 'candidate'
          ? <iframe className="agent-file-media-preview" sandbox="" title={`${request.filename} 候选文件预览`} src={sourceUrl}/>
          : imagePreview
            ? imagePreview
            : canPreviewPdf
              ? <iframe className="agent-file-media-preview" title={`${request.filename} PDF 预览`} src={sourceUrl}/>
              : canPreviewHtml
                ? previewQuery.isLoading
                  ? <p>正在加载 HTML 页面…</p>
                  : previewQuery.isError
                    ? <p>HTML 页面无法读取，请在新标签页中打开或下载。</p>
                    : htmlPreviewDocument
                      ? <iframe className="agent-file-html-preview" sandbox="allow-popups allow-popups-to-escape-sandbox" title={`${request.filename} HTML 预览`} srcDoc={htmlPreviewDocument}/>
                      : null
                : textPreviewable
                  ? previewQuery.isLoading
                    ? <p>正在读取文件…</p>
                    : previewQuery.isError
                      ? <p>文件预览不可用，请在文件标签页中查看或下载。</p>
                      : previewState
                        ? <div className="agent-file-preview-paged"><WorkspaceTextPreview path={previewState.path} content={previewState.content} lightweight={lightweightPreview} onOpenWorkspaceFile={href => onOpenWorkspaceFile(href, previewState.path)}/>{previewState.nextOffset !== undefined && <footer><span>已加载 {formatFileSize(previewState.nextOffset)} / {formatFileSize(previewState.totalBytes)}</span><button type="button" onClick={() => void loadMorePreview()} disabled={previewMoreLoading}>{previewMoreLoading ? '正在加载…' : '加载更多'}</button></footer>}</div>
                        : null
                  : <p>此文件不提供浏览器预览，请在文件标签页中查看或下载。</p>}
      </div>
      <footer><button type="button" className="secondary" onClick={onClose}>关闭</button>{request.kind !== 'image' && !(childParentId && workspaceRequest?.path.includes('/uploads/')) && <button type="button" className="primary" disabled={canPreviewHtml && !htmlPreviewDocument} onClick={() => onOpenInTab(request, htmlPreviewDocument, viewerUrl ?? sourceUrl)}>{canPreviewHtml ? <Globe2 size={14}/> : <PanelRightOpen size={14}/>}{canPreviewHtml ? '在新标签页打开' : request.kind === 'directory' ? '在文件标签页查看目录' : '在文件标签页打开'}</button>}</footer>
    </section>
  </div>, document.body);
}

function persistentWorkspaceToolState(states: Record<string, WorkspaceToolScopeState>): Record<string, WorkspaceToolScopeState> {
  return Object.fromEntries(Object.entries(states).map(([key, value]) => {
    const tabs = value.tabs.filter(tab => tab.kind !== 'child');
    return [key, { ...value, tabs, activeTabId: tabs.some(tab => tab.id === value.activeTabId) ? value.activeTabId : tabs.at(-1)?.id }];
  }));
}

function readWorkspaceToolState(storageKey: string): Record<string, WorkspaceToolScopeState> {
  try {
    const parsed = JSON.parse(sessionStorage.getItem(storageKey) ?? '{}') as Record<string, WorkspaceToolScopeState>;
    return parsed && typeof parsed === 'object' ? persistentWorkspaceToolState(parsed) : {};
  } catch {
    return {};
  }
}

function normalizeBrowserUrl(value: string): string | undefined {
  const source = value.trim();
  if (!source) return undefined;
  try {
    const url = new URL(/^[a-z][a-z\d+.-]*:/i.test(source) ? source : `http://${source}`);
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) return undefined;
    return url.toString();
  } catch {
    return undefined;
  }
}

function isWorkspaceFileViewerUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.origin === window.location.origin && url.pathname === `${deploymentBasePath}/workspace-files/view`;
  } catch {
    return false;
  }
}

function isWorkspaceBrowserUrl(value: string): boolean {
  if (isWorkspaceFileViewerUrl(value)) return true;
  const { hostname } = new URL(value);
  // The workspace proxy serves Runtime loopback ports; a private-network
  // website is still an external website, not a service in this workspace.
  return hostname === 'localhost' || hostname === '0.0.0.0' || hostname === '[::1]'
    || /^127\.\d+\.\d+\.\d+$/.test(hostname);
}

function WorkspaceBrowser({ tab, workspaceId, bindingId, workDirectoryId, browserUrl, onUrlChange, startPage }: {
  tab: { url?: string; address?: string; title?: string; document?: string };
  workspaceId: string;
  bindingId?: string;
  workDirectoryId?: string;
  browserUrl: (hostId: string, target: string, options?: { bindingId?: string; workDirectoryId?: string }) => string;
  onUrlChange: (url: string, title?: string) => void;
  startPage?: ReactNode;
}) {
  const [address, setAddress] = useState(tab.address ?? tab.url ?? '');
  const [refreshKey, setRefreshKey] = useState(0);
  const normalized = normalizeBrowserUrl(tab.url ?? '');
  const platformFileViewer = Boolean(normalized && isWorkspaceFileViewerUrl(normalized));
  const source = normalized
    ? platformFileViewer
      ? normalized
      : browserUrl(workspaceId, normalized, { bindingId, workDirectoryId })
    : undefined;
  const navigate = () => {
    const next = normalizeBrowserUrl(address);
    if (!next) return;
    if (!isWorkspaceBrowserUrl(next)) {
      window.open(next, '_blank', 'noopener,noreferrer');
      setAddress(tab.address ?? tab.url ?? '');
      return;
    }
    setAddress(next);
    onUrlChange(next, new URL(next).hostname);
  };
  useEffect(() => { setAddress(tab.address ?? tab.url ?? ''); }, [tab.address, tab.url]);
  return <section className="agent-workspace-browser" aria-label="内置浏览器">
    <form className="agent-workspace-browser-toolbar" onSubmit={event => { event.preventDefault(); navigate(); }}>
      <div className="agent-workspace-browser-navigation" aria-label="浏览器导航"><button type="button" aria-label="后退" title="后退" disabled><ArrowLeft size={14}/></button><button type="button" aria-label="前进" title="前进" disabled><ArrowRight size={14}/></button><i aria-hidden="true"/><button type="button" aria-label="刷新当前页面" title="刷新" disabled={!source && !tab.document} onClick={() => setRefreshKey(current => current + 1)}><RefreshCw size={14}/></button></div>
      <label><input aria-label="网页地址" value={address} placeholder="搜索或输入网址" onChange={event => setAddress(event.target.value)} onBlur={navigate}/></label>
    </form>
    {tab.document ? <iframe key={`document:${refreshKey}`} className="agent-workspace-browser-frame" sandbox="allow-popups allow-popups-to-escape-sandbox" title={tab.title || 'HTML 页面'} srcDoc={tab.document}/> : source ? platformFileViewer ? <iframe key={`${source}:${refreshKey}`} className="agent-workspace-browser-frame" title={tab.title || '内置浏览器页面'} src={source}/> : <RuntimeBrowserFrame key={`${source}:${refreshKey}`} source={source} title={tab.title || '内置浏览器页面'}/> : startPage ?? <div className="agent-workspace-browser-empty"><Globe2 size={28}/><b>安全内置浏览器</b><span>输入 HTTP 或 HTTPS 地址以在隔离页面中打开。</span></div>}
  </section>;
}


type GoalStatus = NonNullable<OpenHandsConversationEvent['payload']['goal_status']>;

function formatGoalRoundDuration(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  const minutes = Math.floor(seconds / 60);
  return minutes ? `${minutes}分${seconds % 60 ? `${seconds % 60}秒` : ''}` : `${seconds}秒`;
}

function ConversationGoalMode({ goalStatus, enabled, canEnable, pending, rounds, firstRoundSeconds, onToggle, onControl, onLocate, onLocateRound }: {
  goalStatus?: GoalStatus;
  enabled: boolean;
  canEnable: boolean;
  pending: boolean;
  /** Where each round starts, for jumping to it from the status bar. */
  rounds: Array<{ eventId: string; label: string; number: number; text?: string; seconds?: number; current?: boolean }>;
  /** How long the goal's own first round took; it is the goal message, so it has no row. */
  firstRoundSeconds?: number;
  onToggle: () => void;
  onControl: (action: 'STOP' | 'RESUME' | 'RESTART' | 'DISMISS') => void;
  onLocate: () => void;
  onLocateRound: (eventId: string) => void;
}) {
  const active = goalStatus?.active === true;
  // A paused goal resumes with its rounds kept; a goal that hit the round cap cannot be
  // resumed natively, so "continue" starts the same objective again.
  const continuable = goalStatus?.status === 'interrupted' || goalStatus?.status === 'capped';
  const [detailDismissed, setDetailDismissed] = useState(false);
  if (!goalStatus) return <button type="button" className={`conversation-goal-mode-toggle${enabled ? ' active' : ''}`} aria-pressed={enabled} disabled={!canEnable} title={enabled ? '已开启目标模式：发送消息将启动目标循环' : '开启目标模式'} onClick={onToggle}>
    <Target size={14}/><span>目标模式</span>
  </button>;
  const label = active
    ? `目标运行中 · 第 ${Math.max(goalStatus.iteration, 1)} / ${goalStatus.max_iterations} 轮`
    : goalStatus.status === 'complete'
      ? '目标已验收通过'
      : goalStatus.status === 'capped'
        ? `目标达到 ${goalStatus.max_iterations} 轮上限`
        : '目标已暂停';
  return <section className={`conversation-goal-status ${goalStatus.status}`} tabIndex={0} role="group" aria-label={label}
    data-dismissed={detailDismissed || undefined} onMouseLeave={() => setDetailDismissed(false)}
    onClickCapture={event => {
      // A jump closes the card at once: drop focus too, since focus alone keeps it open.
      if (event.target instanceof Element && event.target.closest('.conversation-goal-status-preview button, .conversation-goal-status-summary')) {
        setDetailDismissed(true);
        (document.activeElement as HTMLElement | null)?.blur();
      }
    }}>
    <button type="button" className="conversation-goal-status-summary" onClick={onLocate} aria-describedby="conversation-goal-status-detail">
      <Target size={14}/><span><b>{label}</b></span>
    </button>
    {active && <button type="button" className="conversation-goal-status-control" disabled={pending} aria-label="暂停目标" title="暂停目标，之后可继续" onClick={() => onControl('STOP')}><Pause size={11} fill="currentColor"/></button>}
    {continuable && <button type="button" className="conversation-goal-status-control" disabled={pending} aria-label="继续目标" title={goalStatus.status === 'capped' ? '以同一目标重新开始，轮次重新计数' : '继续目标'} onClick={() => onControl(goalStatus.status === 'capped' ? 'RESTART' : 'RESUME')}><Play size={12} fill="currentColor"/></button>}
    {!active && <button type="button" className="conversation-goal-status-control dismiss" disabled={pending} aria-label="移除目标" title="移除目标，之后可以设定新目标" onClick={() => onControl('DISMISS')}><X size={11}/></button>}
    <aside id="conversation-goal-status-detail" className="conversation-goal-status-preview" role="group" aria-label="目标详情">
      <button type="button" className="conversation-goal-detail-objective" onClick={onLocate} aria-label="定位目标消息" title="定位目标消息">
        <header><Target size={13}/><b>{label}</b>{firstRoundSeconds !== undefined && <em>{`首轮 ${formatGoalRoundDuration(firstRoundSeconds)}`}</em>}</header>
        <p>{goalStatus.objective}</p>
      </button>
      {rounds.length > 0 && <ol className="conversation-goal-detail-rounds" aria-label="目标轮次">
        {rounds.map(round => <li key={round.eventId}>
          <button type="button" onClick={() => onLocateRound(round.eventId)} aria-label={`定位${round.label}`} title={`定位${round.label}`}>
            <i className={`conversation-goal-round-number${round.current && active ? ' running' : ''}`} aria-hidden="true">{round.number}</i>
            <span className="conversation-goal-round-text" title={round.text}>{round.text ?? round.label}</span>
            <em>{round.seconds !== undefined ? formatGoalRoundDuration(round.seconds) : round.current && active ? '进行中' : ''}</em>
          </button>
        </li>)}
      </ol>}
      {goalStatus.verdict?.missing && !goalStatus.verdict.complete && <small>{`尚未满足：${goalStatus.verdict.missing}`}</small>}
    </aside>
  </section>;
}


function WorkspaceDrawer({
  open, onOpen, onClose, onFullScreenConversationActiveChange, onAnnotateFileSelection, highlightedFileSelection, workspaceId, scopeKey, migrateFromScopeKey, bindingId, workDirectoryId, conversation, conversationCumulativeTokens, conversationSearch, attachments, sources, attachmentRequest, candidatePreviewRequest, markdownFileRequest, browserRequest, onBrowserRequestHandled, htmlPreviewRequest, reviewChanges = [], reviewRequestId, sessionChanges = [], onReviewChanges, runtimeAvailable, gitSwitchAvailable, runtimeTasks, agentDefinitions, sessionStopped, childActivity, readingChildren, onReadChild, onActiveChildChange, sidebarQuestion, onSidebarDraftChange, onSidebarBindingCreated, onOpenSidebarQuestion, onCloseSidebarQuestion, onOpenConversationReference, onPreviewAttachment, onQuoteChildResult,
}: {
  readingChildren: ReadonlySet<string>;
  onReadChild: (parentId: string, childId: string) => Promise<void>;
  open: boolean; onOpen: () => void; onClose: () => void; onFullScreenConversationActiveChange: (active: boolean) => void; onAnnotateFileSelection?: (path: string, selection: FileSelection, quote: string) => void; highlightedFileSelection?: { path: string; selection: FileSelection }; workspaceId: string; scopeKey: string; migrateFromScopeKey?: string; bindingId?: string; workDirectoryId?: string; conversation?: AgentConversation; conversationCumulativeTokens?: number | null; conversationSearch?: ReactNode; attachments: AgentAttachment[]; sources: ConversationSource[]; attachmentRequest?: { key: string; attachment?: AgentAttachment; showHiddenFiles?: boolean }; candidatePreviewRequest?: CandidateFilePreviewRequest; markdownFileRequest?: MarkdownFileRequest; browserRequest?: { key: string; scopeKey: string; url: string }; onBrowserRequestHandled: (key: string) => void; htmlPreviewRequest?: { key: string; filename: string; document?: string; sourceUrl?: string }; reviewChanges?: WorkspaceFileChange[]; reviewRequestId?: string; sessionChanges?: WorkspaceFileChange[]; onReviewChanges?: (changes: WorkspaceFileChange[]) => void; runtimeAvailable: boolean; gitSwitchAvailable: boolean; runtimeTasks: RuntimeTaskProjection[]; agentDefinitions: CapabilityAsset[]; sessionStopped: boolean; childActivity: AgentChildActivity[]; onActiveChildChange: (value: { parentId: string; childId: string } | undefined) => void; sidebarQuestion?: { requestKey: string; sourceBindingId: string; sidebarBindingId?: string; reference?: AgentConversationReference; draft?: SidebarConversationDraft }; onSidebarDraftChange: (sourceBindingId: string, draft: SidebarConversationDraft) => void; onSidebarBindingCreated: (sourceBindingId: string, sidebarBindingId: string) => void; onOpenSidebarQuestion?: () => void; onCloseSidebarQuestion: () => void; onOpenConversationReference: (reference: AgentConversationReference) => void; onPreviewAttachment: (attachment: AgentAttachment, previewBindingId?: string, childParentId?: string, previewWorkingDirectory?: string) => void; onQuoteChildResult: (parentId: string, reference: { source_binding_id: string; source_event_id: string; content: string }) => void;
}) {
  const { api, browserUrl, fileUrl } = useAgentSessionGateway();
  const host = useAgentSessionHost();
  const dialog = useProductDialog();
  const queryClient = useQueryClient();
  const toolsStorageKey = host.workspaceToolsStorageKey(workspaceId);
  const drawerRef = useRef<HTMLElement>(null);
  const availableToolWidth = useCallback(() => {
    const parent = drawerRef.current?.parentElement;
    if (!parent) return window.innerWidth;
    const rail = parent.querySelector<HTMLElement>(':scope > .agent-workbench-rail');
    return Math.max(1, parent.getBoundingClientRect().right - (rail?.getBoundingClientRect().right ?? parent.getBoundingClientRect().left));
  }, []);
  const clampPanelWidth = useCallback((value: number) => clampWorkspaceToolWidth(value, availableToolWidth()), [availableToolWidth]);
  const [scopeStates, setScopeStates] = useState<Record<string, WorkspaceToolScopeState>>(() => readWorkspaceToolState(toolsStorageKey));
  const [panelWidth, setPanelWidth] = useState(() => {
    const stored = Number(localStorage.getItem('flowweave:workspace-tool-width'));
    return clampWorkspaceToolWidth(Number.isFinite(stored) ? stored : 400);
  });
  const fileTreeMinimumWidth = 180;
  const [fileTreeWidth, setFileTreeWidth] = useState(() => {
    const stored = Number(localStorage.getItem('flowweave:workspace-file-tree-width'));
    return Math.min(520, Math.max(fileTreeMinimumWidth, Number.isFinite(stored) ? stored : 300));
  });
  const [fileTreeCollapsed, setFileTreeCollapsed] = useState(false);
  const [panelError, setPanelError] = useState('');
  const [closingTerminalId, setClosingTerminalId] = useState<string>();
  const [pendingTerminalClose, setPendingTerminalClose] = useState<Extract<WorkspaceToolTab, { kind: 'terminal' }>>();
  // Terminals belong to the workspace, not to one conversation. They keep
  // running across conversation switches, so they are stored outside the
  // per-conversation scope states.
  const [workspaceTerminalTabs, setWorkspaceTerminalTabs] = useState<Array<Extract<WorkspaceToolTab, { kind: 'terminal' }>>>(() => {
    const states = readWorkspaceToolState(toolsStorageKey);
    const tabs = Object.values(states).flatMap(state => state.tabs).filter((tab): tab is Extract<WorkspaceToolTab, { kind: 'terminal' }> => tab.kind === 'terminal');
    return [...new Map(tabs.map(tab => [tab.terminalInstanceId, tab])).values()];
  });
  const [fullScreen, setFullScreen] = useState(false);
  const [fullScreenView, setFullScreenView] = useState<'conversation' | 'tool'>('conversation');
  const [environmentPreferredOpen, setEnvironmentPreferredOpen] = useState(() => localStorage.getItem('flowweave:environment-card-open') !== 'false');
  const [environmentToolOverride, setEnvironmentToolOverride] = useState<{ scopeKey: string; open: boolean }>();
  const resizeCollapsed = useRef(false);
  const drawerFullScreen = fullScreen;
  const drawerToolsOpen = open;
  // While tools are open, card toggles only affect this scope. Keep the shared
  // preference for the conversation-only layout unchanged.
  const environmentOpen = drawerToolsOpen
    ? environmentToolOverride?.scopeKey === scopeKey && environmentToolOverride.open
    : environmentPreferredOpen;
  const toggleEnvironment = () => {
    const next = !environmentOpen;
    if (drawerToolsOpen) {
      setEnvironmentToolOverride({ scopeKey, open: next });
      return;
    }
    setEnvironmentPreferredOpen(next);
    localStorage.setItem('flowweave:environment-card-open', String(next));
  };
  const workspaceResizeCleanup = useRef<(() => void) | undefined>(undefined);
  useEffect(() => () => workspaceResizeCleanup.current?.(), [open, fullScreen, scopeKey]);
  const [sshAccessOpen, setSshAccessOpen] = useState(false);
  useEscapeClose(() => {
    if (pendingTerminalClose && !closingTerminalId) setPendingTerminalClose(undefined);
  }, Boolean(pendingTerminalClose) && !closingTerminalId);
  const handledAttachmentRequestKey = useRef<string | undefined>(undefined);
  const handledCandidatePreviewRequestKey = useRef<string | undefined>(undefined);
  const handledMarkdownFileRequestKey = useRef<string | undefined>(undefined);
  const handledBrowserRequestKey = useRef<string | undefined>(undefined);
  const handledHtmlPreviewRequestKey = useRef<string | undefined>(undefined);
  const handledReviewRequestId = useRef<string | undefined>(undefined);
  const handledSidebarRequests = useRef(new Map<string, string>());
  const [candidatePreview, setCandidatePreview] = useState<CandidateFilePreviewRequest>();
  const [sourceFileNavigation, setSourceFileNavigation] = useState<{ path: string; line: number }>();
  const [pendingSourceNavigation, setPendingSourceNavigation] = useState<{ path: string; line: number; directories: string[] }>();
  const [selectedEntryPaths, setSelectedEntryPaths] = useState<Set<string>>(new Set());
  const [activeDirectory, setActiveDirectory] = useState<string>();
  const [workspaceUploads, setWorkspaceUploads] = useState<WorkspaceUpload[]>([]);
  const workspaceUploadInput = useRef<HTMLInputElement>(null);
  const [gitContextPath, setGitContextPath] = useState<string>();
  const [gitSidebarRequested, setGitSidebarRequested] = useState(false);
  const [closedGitDiffEpoch, setClosedGitDiffEpoch] = useState(0);
  const [expandedFilePaths, setExpandedFilePaths] = useState<Set<string>>(new Set());
  const [expandAllFileDirectories, setExpandAllFileDirectories] = useState(false);
  const [showHiddenFiles, setShowHiddenFiles] = useState(false);
  const [entryMenu, setEntryMenu] = useState<{ path: string; kind: 'file' | 'directory'; x: number; y: number }>();
  const deletedEntryPaths = useRef(new Set<string>());
  useEscapeClose(() => setEntryMenu(undefined), Boolean(entryMenu));
  const isDeletedEntryPath = useCallback((path?: string) => Boolean(path && [...deletedEntryPaths.current].some(deleted => path === deleted || path.startsWith(`${deleted}/`))), []);
  const scopeState = scopeStates[scopeKey] ?? { tabs: [] };
  // Workspace-owned terminals join the current scope's tabs in the tab bar and
  // stay visible across conversation switches. `tabOrder` records their place
  // among scope-owned tabs, so a tab created from an active terminal follows it.
  const visibleTabs = useMemo(() => {
    const tabs = [...scopeState.tabs.filter(tab => tab.kind !== 'terminal'), ...workspaceTerminalTabs];
    const tabById = new Map(tabs.map(tab => [tab.id, tab]));
    const orderedIds = Array.isArray(scopeState.tabOrder) ? scopeState.tabOrder : tabs.map(tab => tab.id);
    const ordered = orderedIds.flatMap(id => {
      const tab = tabById.get(id);
      return tab ? [tab] : [];
    });
    const orderedSet = new Set(ordered.map(tab => tab.id));
    return [...ordered, ...tabs.filter(tab => !orderedSet.has(tab.id))];
  }, [scopeState.tabOrder, scopeState.tabs, workspaceTerminalTabs]);
  const activeChildTab = scopeState.tabs.find((tab): tab is Extract<WorkspaceToolTab, { kind: 'child' }> => tab.kind === 'child' && tab.id === scopeState.activeTabId);
  const childPaneVisible = drawerToolsOpen && (!fullScreen || fullScreenView === 'tool') && Boolean(activeChildTab);
  const childrenQuery = useQuery({ queryKey: childConversationsQueryKey(host, workspaceId, bindingId),
    queryFn: ({ signal }) => agentWorkspaceApi.agentChildConversations(bindingId!, signal),
    enabled: Boolean(bindingId), retry: false, refetchOnWindowFocus: false, refetchInterval: 15_000 });
  const children = useMemo(() => (childrenQuery.data ?? []).map(child => ({
    ...child,
    ...(conversation?.lifecycle === 'DELETE_PENDING' ? { lifecycle: 'DELETE_PENDING' as const } : {}),
    ...(readingChildren.has(child.id) ? { unread: false, unread_origin: null, final_reply_preview: null } : {}),
  })), [childrenQuery.data, conversation?.lifecycle, readingChildren]);
  const [childVisualCompletion, setChildVisualCompletion] = useState<{ parentId: string; childId: string }>();
  const visibleChildSelection = useRef<{ parentId?: string; childId?: string }>({});
  visibleChildSelection.current = childPaneVisible ? { parentId: bindingId, childId: activeChildTab?.childId } : {};
  const onChildVisualComplete = useCallback((childId: string, complete: boolean) => {
    if (!bindingId || visibleChildSelection.current.parentId !== bindingId || visibleChildSelection.current.childId !== childId) return;
    setChildVisualCompletion(complete ? { parentId: bindingId, childId } : undefined);
  }, [bindingId]);
  useEffect(() => { setChildVisualCompletion(undefined); }, [activeChildTab?.childId, bindingId, drawerToolsOpen]);
  const visibleChildActivity = childActivity.map(item => conversation?.lifecycle === 'DELETE_PENDING' && item.parent_binding_id === bindingId
    ? { ...item, execution_status: 'unknown', failed: false, possibly_stuck: false }
    : drawerToolsOpen && item.parent_binding_id === bindingId
    && item.id === activeChildTab?.childId && item.id === childVisualCompletion?.childId
    && bindingId === childVisualCompletion.parentId ? { ...item, execution_status: 'finished' } : item);
  const activeChild = children.find(child => child.id === activeChildTab?.childId);
  const markChildRead = useCallback((childId: string) => {
    if (!bindingId) return;
    void onReadChild(bindingId, childId).catch(reason => {
      const visible = visibleChildSelection.current;
      if (visible.parentId !== bindingId || visible.childId !== childId) return;
      setPanelError(reason instanceof Error ? reason.message : '确认子会话已读失败');
    });
  }, [bindingId, onReadChild]);
  useEffect(() => {
    onActiveChildChange(childPaneVisible && activeChildTab && bindingId
      ? { parentId: bindingId, childId: activeChildTab.childId } : undefined);
    return () => onActiveChildChange(undefined);
  }, [activeChildTab, bindingId, childPaneVisible, onActiveChildChange]);
  const updateScope = useCallback((updater: (current: WorkspaceToolScopeState) => WorkspaceToolScopeState) => {
    setScopeStates(current => ({ ...current, [scopeKey]: updater(current[scopeKey] ?? { tabs: [] }) }));
  }, [scopeKey]);
  const ensureLauncherTab = useCallback(() => {
    updateScope(current => {
      if (current.tabs.length) return current;
      const launcherId = `launcher:${randomId()}`;
      return { ...current, tabs: [{ id: launcherId, kind: 'launcher' }], activeTabId: launcherId };
    });
  }, [updateScope]);
  useEffect(() => {
    const states = Object.fromEntries(Object.entries(scopeStates).map(([key, state]) => [key, { ...state, tabs: state.tabs.filter(tab => tab.kind !== 'terminal') }]));
    sessionStorage.setItem(toolsStorageKey, JSON.stringify(persistentWorkspaceToolState({ ...states, 'workspace-terminals': { tabs: workspaceTerminalTabs } })));
  }, [scopeStates, toolsStorageKey, workspaceTerminalTabs]);
  useEffect(() => {
    if (!migrateFromScopeKey || migrateFromScopeKey === scopeKey) return;
    setScopeStates(current => {
      const source = current[migrateFromScopeKey];
      if (!source || current[scopeKey]) return current;
      const next = { ...current, [scopeKey]: source };
      delete next[migrateFromScopeKey];
      return next;
    });
  }, [migrateFromScopeKey, scopeKey]);
  useEffect(() => {
    localStorage.setItem('flowweave:workspace-tool-width', String(panelWidth));
  }, [panelWidth]);
  useEffect(() => {
    localStorage.setItem('flowweave:workspace-file-tree-width', String(fileTreeWidth));
  }, [fileTreeWidth]);
  useEffect(() => {
    const clamp = () => setPanelWidth(current => clampPanelWidth(current));
    const observer = new ResizeObserver(clamp);
    const parent = drawerRef.current?.parentElement;
    if (parent) {
      observer.observe(parent);
      const rail = parent.querySelector(':scope > .agent-workbench-rail');
      if (rail) observer.observe(rail);
    }
    clamp();
    window.addEventListener('resize', clamp);
    return () => { observer.disconnect(); window.removeEventListener('resize', clamp); };
  }, [clampPanelWidth]);
  useEffect(() => {
    if (!fullScreen) return;
    const exitOnEscape = (event: KeyboardEvent) => { if (event.key === 'Escape' && !event.defaultPrevented) setFullScreen(false); };
    window.addEventListener('keydown', exitOnEscape);
    return () => window.removeEventListener('keydown', exitOnEscape);
  }, [fullScreen]);
  const fullScreenConversationActive = fullScreen && fullScreenView === 'conversation';
  useEffect(() => {
    onFullScreenConversationActiveChange(fullScreenConversationActive);
    return () => onFullScreenConversationActiveChange(false);
  }, [fullScreenConversationActive, onFullScreenConversationActiveChange]);
  useEffect(() => {
    setEnvironmentToolOverride(undefined);
    if (open) {
      resizeCollapsed.current = false;
    } else {
      resizeCollapsed.current = false;
      setFullScreen(false);
      setFullScreenView('conversation');
    }
  }, [open, scopeKey]);
  // Without a conversation there is nothing to keep beside the tools, so a
  // workspace-only drawer always opens expanded.
  useEffect(() => {
    if (!open || !scopeKey.startsWith('workspace:')) return;
    ensureLauncherTab();
    setFullScreenView('tool');
    setFullScreen(true);
  }, [ensureLauncherTab, open, scopeKey]);
  useEffect(() => {
    if (!entryMenu) return;
    const close = () => setEntryMenu(undefined);
    window.addEventListener('pointerdown', close);
    return () => { window.removeEventListener('pointerdown', close); };
  }, [entryMenu]);
  const detailsQuery = useQuery({
    queryKey: sessionQueryKey(host, 'workspace-details', workspaceId, bindingId, workDirectoryId),
    queryFn: () => api.workspaceDetails(workspaceId, { bindingId, workDirectoryId }),
    enabled: true,
    retry: (count, error) => !(error instanceof ApiError && (error.status < 500 || error.status === 503)) && count < 2,
  });
  const details = detailsQuery.data;
  const directoryQueryKey = sessionQueryKey(host, 'workspace-directory', workspaceId, bindingId, workDirectoryId, showHiddenFiles ? 'hidden' : 'visible');
  const rootDirectoryQuery = useQuery({
    queryKey: [...directoryQueryKey, 'root'],
    queryFn: () => api.workspaceDirectory(workspaceId, { bindingId, workDirectoryId, includeHidden: showHiddenFiles }),
    enabled: Boolean(open && scopeState.activeTabId === 'files'),
    retry: (count, error) => !(error instanceof ApiError && (error.status < 500 || error.status === 503)) && count < 2,
  });
  const [directoryPages, setDirectoryPages] = useState<Map<string, WorkspaceDirectoryPage>>(() => new Map());
  const loadingDirectories = useRef(new Set<string>());
  const directoryListingEpoch = useRef(0);
  const [loadingDirectoryPaths, setLoadingDirectoryPaths] = useState<Set<string>>(() => new Set());
  const loadDirectory = useCallback(async (parentPath?: string) => {
    const key = parentPath ?? '';
    const epoch = directoryListingEpoch.current;
    const requestKey = `${epoch}:${key}`;
    if (loadingDirectories.current.has(requestKey)) return;
    const current = directoryPages.get(key);
    if (current && !current.nextCursor) return;
    loadingDirectories.current.add(requestKey);
    setLoadingDirectoryPaths(paths => new Set(paths).add(key));
    try {
      const page = await api.workspaceDirectory(workspaceId, {
        bindingId,
        workDirectoryId,
        parentPath,
        cursor: current?.nextCursor,
        includeHidden: showHiddenFiles,
      });
      if (directoryListingEpoch.current !== epoch) return;
      setDirectoryPages(pages => {
        const next = new Map(pages);
        const previous = next.get(key);
        next.set(key, { entries: [...(previous?.entries ?? []), ...page.entries], nextCursor: page.next_cursor ?? undefined });
        return next;
      });
    } catch (reason) {
      if (directoryListingEpoch.current === epoch && !isDeletedEntryPath(parentPath)) setPanelError(reason instanceof Error ? reason.message : '读取目录失败');
    } finally {
      loadingDirectories.current.delete(requestKey);
      if (directoryListingEpoch.current === epoch) {
        setLoadingDirectoryPaths(paths => { const next = new Set(paths); next.delete(key); return next; });
      }
    }
  }, [api, bindingId, directoryPages, isDeletedEntryPath, showHiddenFiles, workDirectoryId, workspaceId]);
  useEffect(() => {
    // A directory belongs to the currently authorized session scope. Never
    // reuse a selection after switching conversations or work directories.
    directoryListingEpoch.current += 1;
    deletedEntryPaths.current.clear();
    setActiveDirectory(undefined);
    setSelectedEntryPaths(new Set());
    setGitContextPath(undefined);
    setGitSidebarRequested(false);
    setExpandedFilePaths(new Set());
    setExpandAllFileDirectories(false);
    setDirectoryPages(new Map());
    loadingDirectories.current.clear();
    setLoadingDirectoryPaths(new Set());
  }, [bindingId, details?.working_directory, showHiddenFiles, workDirectoryId]);
  useEffect(() => {
    if (!rootDirectoryQuery.data) return;
    setDirectoryPages(pages => {
      const next = new Map(pages);
      next.set('', { entries: rootDirectoryQuery.data.entries, nextCursor: rootDirectoryQuery.data.next_cursor ?? undefined });
      return next;
    });
  }, [rootDirectoryQuery.data, rootDirectoryQuery.dataUpdatedAt]);
  useEffect(() => {
    if (!details || !open || scopeState.activeTabId !== 'files') return;
    const missing = [...expandedFilePaths]
      .filter(path => !directoryPages.has(path) && !loadingDirectoryPaths.has(path))
      .slice(0, Math.max(0, DIRECTORY_LOAD_CONCURRENCY - loadingDirectoryPaths.size));
    if (!missing.length) return;
    let cancelled = false;
    void Promise.all(missing.map(async parentPath => {
      if (!cancelled) await loadDirectory(parentPath);
    }));
    return () => { cancelled = true; };
  }, [details, directoryPages, expandedFilePaths, loadDirectory, loadingDirectoryPaths, open, scopeState.activeTabId]);
  useEffect(() => {
    if (!pendingSourceNavigation || !details || !open || scopeState.activeTabId !== 'files') return;
    const { directories, line, path } = pendingSourceNavigation;
    const root = details.working_directory.replace(/\/+$/, '');
    if (path !== root && !path.startsWith(`${root}/`)) {
      setPendingSourceNavigation(undefined);
      setPanelError('源文件不在当前工作目录中。');
      return;
    }
    const verifyEntry = (parentKey: string, childPath: string, kind: WorkspaceEntry['kind']) => {
      const page = directoryPages.get(parentKey);
      if (!page) return 'waiting' as const;
      const entry = page.entries.find(candidate => candidate.path === childPath && candidate.kind === kind);
      if (entry) return entry;
      if (page.nextCursor) {
        void loadDirectory(parentKey || undefined);
        return 'loading-more' as const;
      }
      return undefined;
    };
    for (let index = 0; index < directories.length; index += 1) {
      const directory = directories[index];
      const parentKey = index === 0 ? '' : directories[index - 1];
      const entry = verifyEntry(parentKey, directory, 'directory');
      if (entry === 'waiting' || entry === 'loading-more') return;
      if (!entry) {
        setPendingSourceNavigation(undefined);
        setExpandedFilePaths(current => new Set([...current].filter(candidate => !directories.includes(candidate))));
        setPanelError('未能在当前工作目录中找到源文件。');
        return;
      }
      if (!expandedFilePaths.has(directory)) {
        setExpandedFilePaths(current => new Set([...current, directory]));
        return;
      }
      if (!directoryPages.has(directory)) {
        void loadDirectory(directory);
        return;
      }
    }
    const parentKey = directories.at(-1) ?? '';
    const file = verifyEntry(parentKey, path, 'file');
    if (file === 'waiting' || file === 'loading-more') return;
    if (!file) {
      setPendingSourceNavigation(undefined);
      setPanelError('未能在当前工作目录中找到源文件。');
      return;
    }
    setSourceFileNavigation({ path: file.path, line });
    updateScope(current => ({ ...current, selectedFile: file.path }));
    setSelectedEntryPaths(new Set([file.path]));
    setPendingSourceNavigation(undefined);
  }, [details, directoryPages, expandedFilePaths, loadDirectory, open, pendingSourceNavigation, scopeState.activeTabId, updateScope]);
  const selectedFile = scopeState.selectedFile;
  const selectedAttachment = attachments.find(item => item.path === selectedFile);
  const selectedMimeType = selectedAttachment?.mime_type ?? '';
  const textPreviewable = Boolean(selectedFile && isTextPreviewable(selectedFile, selectedMimeType));
  const previewQuery = useQuery({
    queryKey: sessionQueryKey(host, 'file-preview', workspaceId, bindingId, selectedFile, showHiddenFiles ? 'hidden' : 'visible'),
    queryFn: ({ signal }) => api.filePreview(workspaceId, selectedFile!, { bindingId, workDirectoryId, includeHidden: showHiddenFiles }, undefined, signal),
    enabled: Boolean(open && scopeState.activeTabId === 'files' && textPreviewable),
    retry: false,
  });
  const [previewState, setPreviewState] = useState<{ path: string; content: string; totalBytes: number; nextOffset?: number }>();
  const [previewMoreLoading, setPreviewMoreLoading] = useState(false);
  useEffect(() => {
    if (!selectedFile || !previewQuery.data) {
      setPreviewState(undefined);
      return;
    }
    setPreviewState({ path: selectedFile, ...previewQuery.data });
  }, [previewQuery.data, selectedFile]);
  const loadMorePreview = useCallback(async () => {
    if (!selectedFile || previewState?.nextOffset === undefined || previewMoreLoading) return;
    setPreviewMoreLoading(true);
    try {
      const next = await api.filePreview(
        workspaceId,
        selectedFile,
        { bindingId, workDirectoryId, includeHidden: showHiddenFiles },
        previewState.nextOffset,
      );
      setPreviewState(current => current?.path === selectedFile ? {
        path: selectedFile,
        content: current.content + next.content,
        totalBytes: next.totalBytes || current.totalBytes,
        nextOffset: next.nextOffset,
      } : current);
    } catch (reason) {
      if (!isDeletedEntryPath(selectedFile)) setPanelError(reason instanceof Error ? reason.message : '继续读取文件失败');
    } finally {
      setPreviewMoreLoading(false);
    }
  }, [api, bindingId, isDeletedEntryPath, previewMoreLoading, previewState, selectedFile, showHiddenFiles, workDirectoryId, workspaceId]);
  const lightweightPreview = Boolean(
    previewState && (previewState.totalBytes > 128 * 1024 || previewState.content.length > 128 * 1024),
  );
  const visibleFiles = useMemo(() => {
    const files = new Map<string, WorkspaceEntry>();
    for (const page of directoryPages.values()) {
      for (const entry of page.entries) files.set(entry.path, entry);
    }
    for (const attachment of attachments) {
      files.set(attachment.path, { path: attachment.path, kind: 'file', size: attachment.byte_size, displayName: attachment.filename });
    }
    return [...files.values()].filter(entry => showHiddenFiles || !relativeWorkspacePath(entry.path, details?.working_directory ?? '').split('/').some(segment => segment.startsWith('.') && segment !== '.' && segment !== '..'));
  }, [attachments, details?.working_directory, directoryPages, showHiddenFiles]);
  const loadedDirectorySet = useMemo(() => new Set(directoryPages.keys()), [directoryPages]);
  const collapseAllFileDirectories = () => {
    setExpandAllFileDirectories(false);
    setExpandedFilePaths(new Set());
  };
  const toggleAllFileDirectories = () => {
    // Virtualized and lazy: the tree opens directories as rows scroll into view.
    setExpandAllFileDirectories(true);
  };
  const updateExpandedFilePaths = (updater: (current: Set<string>) => Set<string>) => {
    setExpandedFilePaths(current => {
      const next = updater(current);
      if (next.size < current.size) setExpandAllFileDirectories(false);
      return next;
    });
  };
  const openLauncher = useCallback(() => {
    const launcherId = `launcher:${randomId()}`;
    updateScope(current => ({
      ...current,
      tabs: [...current.tabs, { id: launcherId, kind: 'launcher' }],
      tabOrder: (() => {
        const availableIds = [...current.tabs.filter(tab => tab.kind !== 'terminal'), ...workspaceTerminalTabs].map(tab => tab.id);
        const order = [...(Array.isArray(current.tabOrder) ? current.tabOrder : availableIds)];
        for (const id of availableIds) if (!order.includes(id)) order.push(id);
        const activeIndex = current.activeTabId ? order.indexOf(current.activeTabId) : -1;
        order.splice(activeIndex < 0 ? order.length : activeIndex + 1, 0, launcherId);
        return order;
      })(),
      activeTabId: launcherId,
    }));
    setFullScreenView('tool');
    onOpen();
  }, [onOpen, updateScope, workspaceTerminalTabs]);
  const chooseLauncherTool = useCallback((launcherId: string, openTool: () => void) => {
    updateScope(current => ({
      ...current,
      tabs: current.tabs.filter(tab => tab.id !== launcherId),
      activeTabId: undefined,
    }));
    openTool();
  }, [updateScope]);
  const navigateLauncherBrowser = useCallback((launcherId: string, url: string, title?: string) => {
    updateScope(current => ({
      ...current,
      tabs: current.tabs.map(tab => tab.id === launcherId && tab.kind === 'launcher' ? { ...tab, url, title } : tab),
      activeTabId: launcherId,
    }));
  }, [updateScope]);

  const openFiles = useCallback((path?: string) => {
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'files') ? current.tabs : [...current.tabs, { id: 'files', kind: 'files' }],
      activeTabId: 'files',
      selectedFile: path ?? current.selectedFile,
    }));
    onOpen();
  }, [onOpen, updateScope]);
  const openBrowser = useCallback((url = '') => {
    const normalized = url ? normalizeBrowserUrl(url) : undefined;
    updateScope(current => {
      const activeLauncher = current.tabs.find(tab => tab.id === current.activeTabId && tab.kind === 'launcher');
      if (activeLauncher) {
        return {
          ...current,
          tabs: current.tabs.map(tab => tab.id === activeLauncher.id && tab.kind === 'launcher' ? { ...tab, url: normalized ?? url, title: normalized ? new URL(normalized).hostname : undefined } : tab),
        };
      }
      const tab = { id: `browser:${randomId()}`, kind: 'browser' as const, url: normalized ?? url };
      return { ...current, tabs: [...current.tabs, tab], activeTabId: tab.id };
    });
    setFullScreenView('tool');
    onOpen();
  }, [onOpen, updateScope]);
  useEffect(() => {
    if (!browserRequest || handledBrowserRequestKey.current === browserRequest.key) return;
    handledBrowserRequestKey.current = browserRequest.key;
    onBrowserRequestHandled(browserRequest.key);
    if (browserRequest.scopeKey !== scopeKey) return;
    openBrowser(browserRequest.url);
  }, [browserRequest, onBrowserRequestHandled, openBrowser, scopeKey]);
  useEffect(() => {
    if (!htmlPreviewRequest || handledHtmlPreviewRequestKey.current === htmlPreviewRequest.key) return;
    handledHtmlPreviewRequestKey.current = htmlPreviewRequest.key;
    const viewerUrl = htmlPreviewRequest.sourceUrl && isWorkspaceFileViewerUrl(htmlPreviewRequest.sourceUrl)
      ? htmlPreviewRequest.sourceUrl
      : undefined;
    const tab = { id: `browser:${randomId()}`, kind: 'browser' as const, title: htmlPreviewRequest.filename, url: viewerUrl, address: htmlPreviewRequest.sourceUrl, document: viewerUrl ? undefined : htmlPreviewRequest.document };
    updateScope(current => ({ ...current, tabs: [...current.tabs, tab], activeTabId: tab.id }));
    setFullScreenView('tool');
    onOpen();
  }, [htmlPreviewRequest, onOpen, updateScope]);
  useEffect(() => {
    if (!highlightedFileSelection) return;
    openFiles(highlightedFileSelection.path);
    if (!details) return;
    const root = details.working_directory.replace(/\/+$/, '');
    const path = highlightedFileSelection.path;
    if (path !== root && !path.startsWith(`${root}/`)) return;
    const parts = path.slice(root.length).split('/').filter(Boolean);
    const directories = parts.slice(0, -1).map((_, index) => `${root}/${parts.slice(0, index + 1).join('/')}`);
    // Reuse source navigation so a file annotation expands each lazy parent
    // directory before selecting its leaf in the visible tree.
    setPendingSourceNavigation({ path, line: highlightedFileSelection.selection.start_line, directories });
  }, [details, highlightedFileSelection, openFiles]);
  const openRuntimeTasks = useCallback((taskId?: string) => {
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'subagents') ? current.tabs : [...current.tabs, { id: 'subagents', kind: 'subagents' }],
      activeTabId: 'subagents',
      selectedRuntimeTaskId: taskId ?? current.selectedRuntimeTaskId ?? runtimeTasks[0]?.id,
    }));
    onOpen();
  }, [onOpen, runtimeTasks, updateScope]);
  const openChanges = useCallback((selectedChangeId?: string) => {
    if (!reviewChanges.length) return;
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'changes') ? current.tabs : [...current.tabs, { id: 'changes', kind: 'changes' }],
      activeTabId: 'changes',
      selectedChangeId: selectedChangeId ?? current.selectedChangeId ?? reviewChanges[0]?.id,
    }));
    onOpen();
  }, [onOpen, reviewChanges, updateScope]);
  const openResources = useCallback((origin: ConversationSource['origin']) => {
    const tab: Extract<WorkspaceToolTab, { kind: 'inputs' | 'outputs' }> = origin === 'input'
      ? { id: 'inputs', kind: 'inputs' }
      : { id: 'outputs', kind: 'outputs' };
    if (!sources.some(source => source.origin === origin)) return;
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(candidate => candidate.kind === tab.kind) ? current.tabs : [...current.tabs, tab],
      activeTabId: tab.id,
    }));
    onOpen();
  }, [onOpen, sources, updateScope]);
  const openInputs = useCallback(() => openResources('input'), [openResources]);
  const openOutputs = useCallback(() => openResources('output'), [openResources]);
  const openChildren = () => {
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'children') ? current.tabs : [...current.tabs, { id: 'children', kind: 'children' }],
      activeTabId: 'children',
    }));
    setFullScreenView('tool');
    onOpen();
  };
  const openGitFileDiff = useCallback((commitDetails: WorkspaceGitCommitDetails, diff: WorkspaceGitFileDiff) => {
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'git')
        ? current.tabs.map(tab => tab.kind === 'git' ? { id: 'git', kind: 'git', details: commitDetails, diff } : tab)
        : [...current.tabs, { id: 'git', kind: 'git', details: commitDetails, diff }],
      activeTabId: 'git',
      selectedGitFile: diff.path,
    }));
    onOpen();
  }, [onOpen, updateScope]);
  const openGitWorkingDiff = useCallback((repository: WorkspaceGitChanges['repository'], changeKind: WorkspaceGitChangeKind, file: WorkspaceGitChangedFile, changes: WorkspaceGitChanges) => {
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'git-working')
        ? current.tabs.map(tab => tab.kind === 'git-working' ? { id: 'git-working', kind: 'git-working', repository, changes, changeKind, file, diff: undefined, loading: true, error: undefined } : tab)
        : [...current.tabs, { id: 'git-working', kind: 'git-working', repository, changes, changeKind, file, diff: undefined, loading: true }],
      activeTabId: 'git-working',
    }));
    onOpen();
    void api.gitWorkingDiff(workspaceId, repository.path, changeKind, file.path, { bindingId, workDirectoryId }).then(diff => {
      updateScope(current => ({
        ...current,
        tabs: current.tabs.map(tab => tab.kind === 'git-working' && tab.changeKind === changeKind && tab.file.path === file.path ? { ...tab, diff, loading: false, error: undefined } : tab),
      }));
    }).catch(() => {
      updateScope(current => ({
        ...current,
        tabs: current.tabs.map(tab => tab.kind === 'git-working' && tab.changeKind === changeKind && tab.file.path === file.path ? { ...tab, diff: undefined, loading: false, error: '请重新选择文件后重试。' } : tab),
      }));
    });
  }, [api, bindingId, onOpen, updateScope, workDirectoryId, workspaceId]);
  const openGitHistory = useCallback(() => {
    if (!details?.working_directory) return;
    setGitContextPath(details.working_directory);
    setGitSidebarRequested(true);
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'files') ? current.tabs : [...current.tabs, { id: 'files', kind: 'files' }],
      activeTabId: 'files',
      gitMode: 'history',
    }));
    setFullScreen(true);
    setFullScreenView('tool');
    onOpen();
  }, [details?.working_directory, onOpen, updateScope]);
  const openGitSummary = useCallback(() => {
    if (!details?.working_directory) return;
    setGitContextPath(details.working_directory);
    setGitSidebarRequested(true);
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'files') ? current.tabs : [...current.tabs, { id: 'files', kind: 'files' }],
      activeTabId: 'files',
      gitMode: 'changes',
    }));
    setFullScreen(true);
    setFullScreenView('tool');
    onOpen();
  }, [details?.working_directory, onOpen, updateScope]);
  useEffect(() => {
    // A review request is a one-shot navigation command.  Its data remains
    // available for the user to reopen review manually, but an unrelated
    // parent render must never reopen a tab the user has just closed.
    if (!reviewRequestId || !reviewChanges.length || handledReviewRequestId.current === reviewRequestId) return;
    handledReviewRequestId.current = reviewRequestId;
    openChanges(reviewChanges[0]?.id);
  }, [openChanges, reviewChanges, reviewRequestId]);
  useEffect(() => {
    // `onOpen` is supplied by the page and may change identity on a render.
    // Consume each request once so closing the file tab cannot immediately
    // reopen it from this effect.
    if (!attachmentRequest || handledAttachmentRequestKey.current === attachmentRequest.key) return;
    handledAttachmentRequestKey.current = attachmentRequest.key;
    setCandidatePreview(undefined);
    if (attachmentRequest.showHiddenFiles) setShowHiddenFiles(true);
    openFiles(attachmentRequest.attachment?.path);
  }, [attachmentRequest, openFiles]);
  useEffect(() => {
    if (!candidatePreviewRequest || handledCandidatePreviewRequestKey.current === candidatePreviewRequest.key) return;
    handledCandidatePreviewRequestKey.current = candidatePreviewRequest.key;
    setCandidatePreview(candidatePreviewRequest);
    openFiles();
  }, [candidatePreviewRequest, openFiles]);
  const openTerminal = useCallback(() => {
    if (!runtimeAvailable) return;
    const terminalInstanceId = randomId();
    setWorkspaceTerminalTabs(current => [...current, { id: `terminal:${terminalInstanceId}`, kind: 'terminal', terminalInstanceId, workDirectoryId: workDirectoryId ?? conversation?.work_directory_id ?? undefined, workingDirectory: details?.working_directory }]);
    updateScope(current => ({ ...current, activeTabId: `terminal:${terminalInstanceId}` }));
    onOpen();
  }, [conversation?.work_directory_id, details?.working_directory, onOpen, runtimeAvailable, updateScope, workDirectoryId]);
  useEffect(() => {
    if (!sidebarQuestion) {
      updateScope(current => {
        const tabs = current.tabs.filter(tab => tab.kind !== 'sidebar-chat');
        if (tabs.length === current.tabs.length) return current;
        return {
          ...current,
          tabs,
          activeTabId: current.activeTabId === 'sidebar-chat' ? tabs.at(-1)?.id : current.activeTabId,
        };
      });
      return;
    }
    if (handledSidebarRequests.current.get(scopeKey) === sidebarQuestion.requestKey) return;
    handledSidebarRequests.current.set(scopeKey, sidebarQuestion.requestKey);
    updateScope(current => {
      const hasTab = current.tabs.some(tab => tab.kind === 'sidebar-chat');
      if (hasTab && current.activeTabId === 'sidebar-chat') return current;
      return {
        ...current,
        tabs: hasTab ? current.tabs : [...current.tabs, { id: 'sidebar-chat', kind: 'sidebar-chat' }],
        activeTabId: 'sidebar-chat',
      };
    });
    onOpen();
  }, [onOpen, scopeKey, sidebarQuestion, updateScope]);
  const selectFile = (path?: string) => {
    setCandidatePreview(undefined);
    setGitContextPath(path);
    setGitSidebarRequested(false);
    if (path) {
      openFiles(path);
      return;
    }
    updateScope(current => ({ ...current, selectedFile: undefined }));
  };
  const openSourcePath = useCallback((path: string, line: number) => {
    const sourcePath = workspaceSourcePath(path, details?.working_directory);
    if (!sourcePath) return;
    setCandidatePreview(undefined);
    setSourceFileNavigation(undefined);
    setPanelError('');
    setPendingSourceNavigation({
      path: sourcePath,
      line,
      directories: sourceParentDirectories(sourcePath, details?.working_directory ?? ''),
    });
    updateScope(current => ({
      ...current,
      tabs: current.tabs.some(tab => tab.kind === 'files') ? current.tabs : [...current.tabs, { id: 'files', kind: 'files' }],
      activeTabId: 'files',
      selectedFile: undefined,
    }));
    onOpen();
  }, [details?.working_directory, onOpen, updateScope]);
  const openMarkdownPreviewLink = useCallback((href: string) => {
    if (!workspaceMarkdownFileHref(href)) return false;
    const path = workspaceMarkdownLinkPath(href, details?.working_directory, selectedFile);
    if (!path) {
      setPanelError('链接目标不在当前工作目录中。');
      return true;
    }
    openSourcePath(path, 1);
    return true;
  }, [details?.working_directory, openSourcePath, selectedFile]);
  const openSourceFile = useCallback((change: WorkspaceFileChange, line: number) => {
    openSourcePath(change.path, line);
  }, [openSourcePath]);
  useEffect(() => {
    if (!markdownFileRequest || handledMarkdownFileRequestKey.current === markdownFileRequest.key) return;
    handledMarkdownFileRequestKey.current = markdownFileRequest.key;
    openSourcePath(markdownFileRequest.path, markdownFileRequest.line ?? 1);
  }, [markdownFileRequest, openSourcePath]);
  const selectedEntryRoots = useMemo(() => [...selectedEntryPaths].filter(path => ![...selectedEntryPaths].some(other => other !== path && path.startsWith(`${other}/`))), [selectedEntryPaths]);
  const removeEntries = async (items: Array<{ path: string; kind: 'file' | 'directory' }>) => {
    if (!api.deleteFile || !items.length) return;
    const directories = items.filter(item => item.kind === 'directory');
    if (!await dialog.confirm({ title: `删除 ${items.length} 项？`, message: directories.length ? '目录将递归删除其内容；此操作无法撤销。会话附件和不安全路径会受到保护。' : '所选文件会被永久删除，且无法撤销。', confirmLabel: '确认删除', tone: 'danger' })) return;
    const isDeleted = (path?: string) => Boolean(path && items.some(item => path === item.path || path.startsWith(`${item.path}/`)));
    items.forEach(item => deletedEntryPaths.current.add(item.path));
    setPanelError('');
    setSourceFileNavigation(current => current && isDeleted(current.path) ? undefined : current);
    setPendingSourceNavigation(current => current && isDeleted(current.path) ? undefined : current);
    setSelectedEntryPaths(current => new Set([...current].filter(path => !isDeleted(path))));
    setExpandedFilePaths(current => new Set([...current].filter(path => !isDeleted(path))));
    setActiveDirectory(current => isDeleted(current) ? undefined : current);
    setGitContextPath(current => isDeleted(current) ? undefined : current);
    updateScope(current => isDeleted(current.selectedFile) ? { ...current, selectedFile: undefined } : current);
    try {
      await Promise.all(items.map(item => api.deleteFile!(workspaceId, item.path, { bindingId, workDirectoryId, recursive: item.kind === 'directory' })));
      await queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'workspace-details', workspaceId, bindingId, workDirectoryId) });
      setDirectoryPages(new Map());
      await queryClient.invalidateQueries({ queryKey: directoryQueryKey });
    } catch (reason) {
      items.forEach(item => deletedEntryPaths.current.delete(item.path));
      setPanelError(reason instanceof Error ? reason.message : '删除文件失败');
    }
  };
  const createEntry = async (parentPath: string, kind: 'FILE' | 'DIRECTORY') => {
    if (!api.createFile) return;
    const name = await dialog.prompt({ title: `新建${kind === 'DIRECTORY' ? '目录' : '文件'}`, message: '名称不能包含路径分隔符、隐藏前缀或上级目录。', inputLabel: '名称', placeholder: kind === 'DIRECTORY' ? '例如：assets' : '例如：notes.md', confirmLabel: '创建' });
    if (!name) return;
    setPanelError('');
    try {
      await api.createFile(workspaceId, parentPath, name, kind, { bindingId, workDirectoryId });
      await queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'workspace-details', workspaceId, bindingId, workDirectoryId) });
      setDirectoryPages(new Map());
      await queryClient.invalidateQueries({ queryKey: directoryQueryKey });
    } catch (reason) { setPanelError(reason instanceof Error ? reason.message : '创建失败'); }
  };
  const createAtActiveDirectory = (kind: 'FILE' | 'DIRECTORY') => {
    if (!details) return;
    const parentPath = details.scope.kind === 'ROOT' ? details.working_directory : activeDirectory;
    if (!parentPath) {
      setPanelError('请先在文件树中选择要新建内容的目录。');
      return;
    }
    void createEntry(parentPath, kind);
  };
  const startWorkspaceUpload = useCallback((file: File, retryId?: string) => {
    if (!api.uploadWorkspaceFile || !details) return;
    const id = retryId ?? randomId();
    const parentPath = activeDirectory ?? details.working_directory;
    setWorkspaceUploads(current => retryId
      ? current.map(item => item.id === id ? { ...item, state: 'uploading', progress: 0 } : item)
      : [...current, { id, file, progress: 0, state: 'uploading' }]);
    void api.uploadWorkspaceFile(workspaceId, file, { parentPath, workDirectoryId, conversationId: bindingId }, progress => {
      setWorkspaceUploads(current => current.map(item => item.id === id ? { ...item, progress } : item));
    }).then(() => {
      setWorkspaceUploads(current => current.filter(item => item.id !== id));
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'workspace-details', workspaceId, bindingId, workDirectoryId) });
      setDirectoryPages(new Map());
      void queryClient.invalidateQueries({ queryKey: directoryQueryKey });
    }, () => {
      setWorkspaceUploads(current => current.map(item => item.id === id ? { ...item, state: 'failed', progress: 100 } : item));
    });
  }, [activeDirectory, api, bindingId, details, directoryQueryKey, host, queryClient, workDirectoryId, workspaceId]);
  const retryWorkspaceUpload = useCallback((id: string) => {
    const upload = workspaceUploads.find(item => item.id === id);
    if (upload) startWorkspaceUpload(upload.file, id);
  }, [startWorkspaceUpload, workspaceUploads]);
  const closeTab = async (tab: WorkspaceToolTab) => {
    if (tab.kind === 'sidebar-chat' && sidebarQuestion?.sidebarBindingId) {
      setPanelError('');
      try {
        await agentWorkspaceApi.deleteAgentSidebarConversation(workspaceId, sidebarQuestion.sidebarBindingId);
      } catch (error) {
        setPanelError(error instanceof Error ? error.message : '侧边聊天关闭失败，请稍后重试。');
        return;
      }
    }
    if (tab.kind === 'terminal') {
      setPanelError('');
      setClosingTerminalId(tab.terminalInstanceId);
      try {
        await api.closeTerminal(workspaceId, tab.terminalInstanceId, { bindingId: tab.bindingId, workDirectoryId: tab.workDirectoryId });
      } catch (error) {
        setPanelError(error instanceof Error ? error.message : '终端关闭失败，请稍后重试。');
        setClosingTerminalId(undefined);
        return;
      }
      setClosingTerminalId(undefined);
      setWorkspaceTerminalTabs(current => current.filter(candidate => candidate.id !== tab.id));
    }
    updateScope(current => {
      const tabs = current.tabs.filter(candidate => candidate.id !== tab.id);
      const neighbor = tab.kind === 'child'
        ? tabs[Math.min(current.tabs.findIndex(candidate => candidate.id === tab.id), tabs.length - 1)]
        : tabs.at(-1);
      return {
        ...current,
        tabs,
        activeTabId: current.activeTabId === tab.id
          ? neighbor?.id ?? workspaceTerminalTabs.filter(candidate => candidate.id !== tab.id).at(-1)?.id
          : current.activeTabId,
        selectedGitFile: tab.kind === 'git' ? undefined : current.selectedGitFile,
      };
    });
    if (tab.kind === 'sidebar-chat') onCloseSidebarQuestion();
    if (tab.kind === 'git' || tab.kind === 'git-working') setClosedGitDiffEpoch(current => current + 1);
    if (!scopeState.tabs.some(candidate => candidate.id !== tab.id) && !workspaceTerminalTabs.some(candidate => candidate.id !== tab.id)) {
      setFullScreen(false);
      onClose();
    }
  };
  const requestCloseTab = (tab: WorkspaceToolTab) => {
    if (tab.kind === 'terminal') {
      setPendingTerminalClose(tab);
      return;
    }
    void closeTab(tab);
  };
  const hideWorkspaceTools = () => {
    // Hiding the tool pane preserves every tab and its native resource.
    // Explicit tab-close actions own terminal/sidebar conversation deletion.
    setFullScreen(false);
    onClose();
  };
  const startResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (window.innerWidth <= 960 || event.button !== 0 || !event.isPrimary || workspaceResizeCleanup.current) return;
    event.preventDefault();
    const handle = event.currentTarget;
    const drawer = drawerRef.current;
    const pointerId = event.pointerId;
    const startX = event.clientX;
    const startWidth = drawer?.getBoundingClientRect().width ?? panelWidth;
    const available = availableToolWidth();
    const { minimum, maximum, activation } = workspaceToolBounds(available);
    // The panel follows the pointer continuously (from 0 to the full area);
    // whether it snaps to full screen, hides or settles inside its normal
    // range is decided once, on release. No mid-drag layout jump.
    let moved = false;
    let rawWidth = startWidth;
    let snap: 'fullscreen' | 'hidden' | undefined;
    let frame: number | undefined;
    const applyWidth = () => {
      frame = undefined;
      drawer?.style.setProperty('--agent-workspace-tool-width', `${rawWidth}px`);
      const next = rawWidth >= maximum + activation ? 'fullscreen' : rawWidth <= minimum - activation ? 'hidden' : undefined;
      if (next !== snap) {
        snap = next;
        document.body.dataset.agentWorkspaceSnap = next ?? '';
      }
    };
    const move = (moveEvent: PointerEvent) => {
      if (moveEvent.pointerId !== pointerId) return;
      rawWidth = Math.max(0, Math.min(available, startWidth + startX - moveEvent.clientX));
      moved ||= Math.abs(moveEvent.clientX - startX) >= available * .005;
      if (frame === undefined) frame = window.requestAnimationFrame(applyWidth);
    };
    const cleanup = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', stop);
      window.removeEventListener('pointercancel', stop);
      window.removeEventListener('blur', stop);
      window.removeEventListener('resize', stop);
      handle.removeEventListener('lostpointercapture', stop);
      if (frame !== undefined) window.cancelAnimationFrame(frame);
      if (handle.hasPointerCapture(pointerId)) handle.releasePointerCapture(pointerId);
      workspaceResizeCleanup.current = undefined;
      delete document.body.dataset.agentWorkspaceSnap;
      handle.style.removeProperty('--agent-workspace-resize-left');
      document.body.classList.remove('agent-workspace-resizing');
      document.body.style.removeProperty('cursor');
      document.body.style.removeProperty('user-select');
    };
    const stop = (stopEvent: Event) => {
      if (stopEvent instanceof PointerEvent && stopEvent.pointerId !== pointerId) return;
      const decision = moved && stopEvent.type !== 'resize' ? snap : undefined;
      cleanup();
      const width = decision ? clampPanelWidth(startWidth) : clampPanelWidth(rawWidth);
      drawer?.style.setProperty('--agent-workspace-tool-width', `${width}px`);
      setPanelWidth(width);
      if (decision === 'fullscreen') {
        setFullScreen(true);
        setFullScreenView('tool');
      } else if (decision === 'hidden') {
        resizeCollapsed.current = true;
        onClose();
      }
    };
    workspaceResizeCleanup.current = cleanup;
    handle.style.setProperty('--agent-workspace-resize-left', `${handle.getBoundingClientRect().left}px`);
    handle.setPointerCapture(pointerId);
    document.body.classList.add('agent-workspace-resizing');
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', stop);
    window.addEventListener('pointercancel', stop);
    window.addEventListener('blur', stop);
    window.addEventListener('resize', stop);
    handle.addEventListener('lostpointercapture', stop);
  };
  const expandFileTree = useCallback(() => {
    setFileTreeCollapsed(false);
    setFileTreeWidth(width => Math.max(fileTreeMinimumWidth, width));
  }, [fileTreeMinimumWidth]);
  const startFileTreeResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (window.innerWidth <= 680) return;
    event.preventDefault();
    const startX = event.clientX;
    const startCollapsed = fileTreeCollapsed;
    const startWidth = startCollapsed ? 0 : fileTreeWidth;
    const maximum = () => Math.min(520, Math.max(fileTreeMinimumWidth, window.innerWidth * 0.55));
    const section = (event.currentTarget as HTMLElement).closest<HTMLElement>('.agent-workspace-files');
    section?.classList.add('file-tree-resizing');
    let frame = 0;
    let latest: PointerEvent | undefined;
    const move = (moveEvent: PointerEvent) => {
      latest = moveEvent;
      if (frame) return;
      frame = requestAnimationFrame(() => { frame = 0; if (latest) apply(latest); });
    };
    // Follow the pointer freely while dragging (down to 0) and only decide
    // between snapping to the minimum width and collapsing on release, as
    // VS Code and react-resizable-panels do. No abrupt mid-drag collapse.
    const snapBelow = fileTreeMinimumWidth / 2;
    let liveWidth = startWidth;
    let liveExpanded = !startCollapsed;
    const apply = (moveEvent: PointerEvent) => {
      liveWidth = Math.max(0, Math.min(maximum(), startWidth + moveEvent.clientX - startX));
      if (!liveExpanded && liveWidth > 0) { liveExpanded = true; setFileTreeCollapsed(false); }
      section?.style.setProperty('--file-tree-width', `${liveWidth}px`);
    };
    const stop = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', stop);
      window.removeEventListener('pointercancel', stop);
      if (frame) cancelAnimationFrame(frame);
      if (latest) apply(latest);
      const collapse = liveWidth < snapBelow;
      const finalWidth = collapse ? fileTreeWidth : Math.max(fileTreeMinimumWidth, liveWidth);
      section?.style.setProperty('--file-tree-width', `${finalWidth}px`);
      setFileTreeWidth(finalWidth);
      setFileTreeCollapsed(collapse);
      section?.classList.remove('file-tree-resizing');
      document.body.style.removeProperty('cursor');
      document.body.style.removeProperty('user-select');
    };
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', stop, { once: true });
    window.addEventListener('pointercancel', stop, { once: true });
  };
  const loadingOrError = detailsQuery.isError
    ? <div className="agent-drawer-empty"><b>工作区读取失败</b><span>{detailsQuery.error instanceof Error ? detailsQuery.error.message : '暂时无法读取工作区，请稍后重试。'}</span><button type="button" className="secondary" onClick={() => void detailsQuery.refetch()}>重试</button></div>
    : null;
  const workspaceDetailsLoaded = Boolean(details);
  const selectedFileUrl = selectedFile
    ? fileUrl(workspaceId, selectedFile, { bindingId, workDirectoryId, includeHidden: showHiddenFiles, download: false })
    : '';
  const canPreviewImage = Boolean(selectedFile && (selectedMimeType.startsWith('image/') || /\.(?:avif|gif|jpe?g|png|svg|webp)$/i.test(selectedFile)));
  const canPreviewPdf = Boolean(selectedFile && (selectedMimeType === 'application/pdf' || /\.pdf$/i.test(selectedFile)));
  const filesTabIsActive = scopeState.activeTabId === 'files';
  const browserTabIsActive = scopeState.tabs.some(tab => (tab.kind === 'launcher' || tab.kind === 'browser') && tab.id === scopeState.activeTabId);
  useEffect(() => {
    if (!fullScreen || !filesTabIsActive || !details?.working_directory || gitSidebarRequested || gitContextPath) return;
    setGitContextPath(details.working_directory);
    setGitSidebarRequested(true);
  }, [details?.working_directory, filesTabIsActive, fullScreen, gitContextPath, gitSidebarRequested]);
  const gitRepositoriesQuery = useQuery({
    queryKey: sessionQueryKey(host, 'workspace-git-repositories', workspaceId, bindingId, workDirectoryId, gitContextPath),
    queryFn: () => api.gitRepositories(workspaceId, { bindingId, workDirectoryId }),
    enabled: Boolean(fullScreen && filesTabIsActive && gitSidebarRequested && gitContextPath),
    staleTime: 15_000,
    retry: (count, error) => !(error instanceof ApiError && (error.status < 500 || error.status === 503)) && count < 2,
  });
  const gitRepository = useMemo(() => selectedGitRepository(gitRepositoriesQuery.data?.repositories ?? [], gitContextPath), [gitContextPath, gitRepositoriesQuery.data?.repositories]);
  const gitSidebarVisible = fullScreen && filesTabIsActive && gitSidebarRequested && Boolean(gitRepository);
  const gitOptions = { bindingId, workDirectoryId };
  const recordGitRepositoryStatus = useCallback((repository: import('../../types').WorkspaceGitRepository) => {
    for (const resource of ['workspace-git-repositories', 'workspace-git-summary-repositories', 'workspace-git-branch-repositories']) {
      queryClient.setQueriesData<import('../../types').AgentSessionWorkspaceGitRepositories>(
        { queryKey: sessionQueryKey(host, resource, workspaceId, bindingId, workDirectoryId) },
        current => current && ({ repositories: current.repositories.map(item => (
          item.path === repository.path && item.head === repository.head && item.branch === repository.branch
            ? { ...item, ...repository } : item
        )) }),
      );
    }
  }, [bindingId, host, queryClient, workDirectoryId, workspaceId]);

  const workspaceGitSummaryRepositoriesQuery = useQuery({
    queryKey: sessionQueryKey(host, 'workspace-git-summary-repositories', workspaceId, bindingId, workDirectoryId),
    queryFn: () => api.gitRepositories(workspaceId, gitOptions),
    enabled: Boolean(details?.working_directory),
    staleTime: 15_000,
    refetchOnWindowFocus: 'always',
    retry: (count, error) => !(error instanceof ApiError && (error.status < 500 || error.status === 503)) && count < 2,
  });
  const workspaceGitBranchesQuery = useQuery({
    queryKey: sessionQueryKey(host, 'workspace-git-branch-repositories', workspaceId, bindingId, workDirectoryId),
    queryFn: () => api.gitRepositories(workspaceId, gitOptions),
    enabled: Boolean(open && filesTabIsActive && details?.working_directory),
    staleTime: 15_000,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: 'always',
    retry: (count, error) => !(error instanceof ApiError && (error.status < 500 || error.status === 503)) && count < 2,
  });
  const workspaceRepositoryBranches = useMemo(() => {
    // The lightweight branch poll reports local metadata only and therefore
    // resets remote_status to "unverified". Keep the latest verified
    // ahead/behind projection from the summary query for matching repositories.
    const verifiedByPath = new Map((workspaceGitSummaryRepositoriesQuery.data?.repositories ?? [])
      .filter(item => item.remote_status === 'verified')
      .map(item => [item.path.replace(/\/+$/, ''), item] as const));
    return new Map((workspaceGitBranchesQuery.data?.repositories ?? []).filter(item => item.branch).map(item => {
      const path = item.path.replace(/\/+$/, '');
      const verified = verifiedByPath.get(path);
      return [path, verified && verified.head === item.head && verified.branch === item.branch
        ? { ...item, ...verified }
        : item] as const;
    }));
  }, [workspaceGitBranchesQuery.data?.repositories, workspaceGitSummaryRepositoriesQuery.data?.repositories]);
  const workspaceGitRepository = useMemo(
    () => workspaceRootGitRepository(workspaceGitSummaryRepositoriesQuery.data?.repositories ?? [], details?.working_directory),
    [details?.working_directory, workspaceGitSummaryRepositoriesQuery.data?.repositories],
  );
  const workspaceGitChangesQuery = useQuery({
    queryKey: sessionQueryKey(host, 'workspace-git-summary-changes', workspaceId, bindingId, workDirectoryId, workspaceGitRepository?.path),
    queryFn: () => api.gitChanges(workspaceId, workspaceGitRepository!.path, gitOptions),
    enabled: Boolean(workspaceGitRepository),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    retry: (count, error) => !(error instanceof ApiError && (error.status < 500 || error.status === 503)) && count < 2,
  });
  const [gitSummaryRefreshError, setGitSummaryRefreshError] = useState('');
  const [gitSummaryRefreshing, setGitSummaryRefreshing] = useState(false);
  const [gitBranchRefreshing, setGitBranchRefreshing] = useState(false);
  const refreshGitBranches = async () => {
    if (gitBranchRefreshing) return;
    setGitBranchRefreshing(true);
    try {
      await Promise.all([
        workspaceGitBranchesQuery.refetch(),
        ...(gitSidebarVisible ? [gitRepositoriesQuery.refetch()] : []),
      ]);
    } finally {
      setGitBranchRefreshing(false);
    }
  };
  const refreshGitSummary = async () => {
    if (!workspaceGitRepository || gitSummaryRefreshing) return;
    setGitSummaryRefreshError('');
    setGitSummaryRefreshing(true);
    try {
      await api.syncGitRepository(workspaceId, workspaceGitRepository.path, gitOptions);
      await Promise.all([
        workspaceGitSummaryRepositoriesQuery.refetch(),
        workspaceGitChangesQuery.refetch(),
      ]);
      const history = await api.gitLog(workspaceId, workspaceGitRepository.path, gitOptions);
      recordGitRepositoryStatus(history.repository);
    } catch (error) {
      setGitSummaryRefreshError(error instanceof Error ? error.message : 'Git 状态刷新失败，请重试。');
    } finally {
      setGitSummaryRefreshing(false);
    }
  };
  const sshRemoteReady = Boolean(
    details?.ide.gateway.supported
    && details.ide.gateway.host
    && details.ide.gateway.port
    && details.ide.gateway.path,
  );
  const conversationUsage = conversation?.usage;
  const conversationTotalTokens = typeof conversationCumulativeTokens === 'number' && conversationCumulativeTokens > 0
    ? conversationCumulativeTokens
    : conversationUsage?.total_tokens ?? 0;
  const sessionChangeAdditions = sessionChanges.reduce((total, change) => total + change.additions, 0);
  const sessionChangeDeletions = sessionChanges.reduce((total, change) => total + change.deletions, 0);
  const workspaceGitChangeCounts = gitChangeCounts(workspaceGitChangesQuery.data);
  const inputSources = sources.filter(source => source.origin === 'input');
  const outputSources = sources.filter(source => source.origin === 'output');
  const visibleSources = inputSources.slice(0, 2);
  const visibleOutputs = outputSources.slice(0, 2);
  const workspaceTabLabel = (tab: WorkspaceToolTab) => tab.kind === 'launcher' ? tab.title || '新标签页' : tab.kind === 'browser' ? tab.title || (() => { try { return tab.url ? new URL(tab.url).hostname : 'HTML 页面'; } catch { return '浏览器'; } })() : tab.kind === 'files' ? '文件' : tab.kind === 'changes' ? `审查${reviewChanges.length ? ` · ${reviewChanges.length}` : ''}` : tab.kind === 'inputs' ? `输入${inputSources.length ? ` · ${inputSources.length}` : ''}` : tab.kind === 'outputs' ? `输出${outputSources.length ? ` · ${outputSources.length}` : ''}` : tab.kind === 'children' ? '子会话' : tab.kind === 'git' ? `提交 · ${tab.details.commit.short_id}` : tab.kind === 'git-working' ? `${tab.changeKind === 'STAGED' ? '暂存' : '本地'} · ${tab.file.path.split('/').at(-1)}` : tab.kind === 'subagents' ? '子智能体' : tab.kind === 'sidebar-chat' ? '侧边聊天' : tab.kind === 'child' ? children.find(child => child.id === tab.childId)?.display_title || tab.title : details?.runtime.container_id || (details?.runtime.write_available ? '终端' : '连接中…');
  const workspaceTabIcon = (tab: WorkspaceToolTab) => tab.kind === 'files' ? <FileCode2 size={13}/> : tab.kind === 'browser' || tab.kind === 'launcher' ? <Globe2 size={13}/> : tab.kind === 'terminal' ? <SquareTerminal size={13}/> : tab.kind === 'sidebar-chat' ? <MessageCirclePlus size={13}/> : tab.kind === 'child' ? <ChildConversationIndicator child={children.find(child => child.id === tab.childId) ?? { id: tab.childId, parent_binding_id: bindingId!, lifecycle: 'ACTIVE', unread: false, created_at: '' }} activity={visibleChildActivity.find(child => child.id === tab.childId)}/> : tab.kind === 'inputs' ? <FileInput size={13}/> : tab.kind === 'outputs' ? <FileOutput size={13}/> : tab.kind === 'children' ? <MessagesSquare size={13}/> : tab.kind === 'changes' ? <FileText size={13}/> : tab.kind === 'git' || tab.kind === 'git-working' ? <GitBranch size={13}/> : tab.kind === 'subagents' ? <Bot size={13}/> : <Plus size={13}/>;
  const conversationTabLabel = conversation ? conversationName(conversation) : '新会话';
  const openChild = (child: AgentChildConversation) => {
    const id = `child:${child.id}`;
    updateScope(current => ({ ...current,
      tabs: current.tabs.some(tab => tab.id === id) ? current.tabs : [...current.tabs, { id, kind: 'child', childId: child.id, title: child.display_title || '未命名子会话' }],
      activeTabId: id,
    }));
    setFullScreenView('tool');
    onOpen();
  };
  const summary = details && <section className="agent-workspace-overview">
    {conversation && <article className="agent-workspace-conversation-config"><Gauge size={16}/><div><small>会话用量</small><p className="agent-workspace-usage-line"><span>{`累计 ${conversationTotalTokens.toLocaleString('zh-CN')} Token`}</span><span>{`$${(conversationUsage?.accumulated_cost ?? 0).toFixed(6)}`}</span></p></div></article>}
    {workspaceGitRepository && <article className="agent-workspace-git-summary">
      <GitBranch size={16}/>
      <div>
        <div className="agent-workspace-git-summary-heading">
          <button type="button" className="agent-workspace-git-summary-refresh" aria-label="刷新 Git 信息" title="刷新本地改动、提交和远端状态" disabled={gitSummaryRefreshing} onClick={() => void refreshGitSummary()}><small>Git 信息</small></button>
          <button type="button" className="agent-workspace-git-summary-branch" onClick={openGitSummary} title="在全屏文件栏中查看 Git 信息"><b>{workspaceGitRepository.branch || '未命名分支'}</b></button>
        </div>
        <button type="button" className="agent-workspace-git-summary-status" aria-label="查看 Git 改动" onClick={openGitSummary}>
          {workspaceGitChangesQuery.isLoading ? <em>正在加载本地改动…</em> : <span className="agent-workspace-git-change-counts"><span data-empty={workspaceGitChangeCounts.staged === 0}>{`已暂存 +${workspaceGitChangeCounts.staged}`}</span><span data-empty={workspaceGitChangeCounts.unstaged === 0}>{`未暂存 +${workspaceGitChangeCounts.unstaged}`}</span></span>}
          <span className="agent-workspace-git-sync-status">{workspaceGitRepository.remote_status === 'verified' ? <><span>{`本地 +${workspaceGitRepository.ahead ?? 0}`}</span><span>{`远端 +${workspaceGitRepository.behind ?? 0}`}</span></> : workspaceGitRepository.upstream ? '远端状态待确认' : '未设置远程跟踪分支'}</span>
        </button>
        {gitSummaryRefreshError && <p className="agent-workspace-git-summary-error" role="alert">{gitSummaryRefreshError}</p>}
      </div>
    </article>}
    {!workspaceGitRepository && conversation && <article className="agent-workspace-changes"><FileText size={16}/><div><small>变更</small><button type="button" disabled={!sessionChanges.length} onClick={() => onReviewChanges?.(sessionChanges)}><span><b>{sessionChanges.length ? `${sessionChanges.length} 个文件已更改` : '暂无变更'}</b>{sessionChanges.length > 0 && <em><ins>{`+${sessionChangeAdditions}`}</ins><del>{`-${sessionChangeDeletions}`}</del></em>}</span></button></div></article>}
    {runtimeTasks.length > 0 && <article className="agent-workspace-subagents"><Bot size={16}/><div><small>子智能体</small><button type="button" onClick={() => openRuntimeTasks()} aria-label={`查看全部 ${runtimeTasks.length} 个子智能体任务`}><span className="agent-workspace-subagent-summary"><span className="agent-workspace-subagent-avatars">{runtimeTasks.map(task => <RuntimeTaskGlyph key={task.id} task={task} size={18} sessionStopped={sessionStopped}/>)}</span><b>查看全部 ({runtimeTasks.length})</b></span></button></div></article>}
    {children.length > 0 && <ChildConversationSummary key={bindingId} children={children} activity={visibleChildActivity.filter(child => child.parent_binding_id === bindingId)} onSelect={openChild} onViewAll={openChildren}/>}
    {/*
      Git 仓库概览暂时隐藏：当前仅罗列工作区中的仓库路径、分支、提交与远端地址，
      对用户的下一步操作帮助有限。保留原始实现，待补充状态、差异和常用 Git 操作后再恢复。
      <article><GitBranch size={16}/><div><small>Git 仓库</small>{details.repositories.length ? details.repositories.map(repository => <p key={repository.path}><b>{relativeWorkspacePath(repository.path, details.root)}</b>{repository.branch && <span>{repository.branch}</span>}{repository.head && <em>{repository.head.slice(0, 12)}</em>}{repository.remote && <code>{repository.remote}</code>}</p>) : <p>当前目录未检测到 Git 仓库。</p>}</div></article>
    */}
    {/*
      暂不展示 IDEA / Gateway：当前 SSH 接入入口使用率低，保留实现以便
      后续直接恢复。相关 SSH 状态和说明弹窗仍可复用，不影响工作区功能。
      <article className="agent-workspace-ide"><MonitorCog size={16}/><div><small>IDEA / Gateway</small><button type="button" className="agent-ssh-access-trigger" disabled={!sshRemoteReady} onClick={() => setSshAccessOpen(true)}>SSH 接入说明<ChevronRight size={13}/></button></div></article>
    */}
    <article className="agent-workspace-resources"><FileInput size={16}/><div><small>输入</small>{inputSources.length ? <><div className="agent-workspace-source-list">{visibleSources.map(source => <button type="button" key={source.id} title={`查看输入详情：${source.label}`} onClick={openInputs}><span className="agent-workspace-source-glyph"><ConversationSourceGlyph source={source} size={12}/></span><span><b>{source.label}</b><em>{conversationSourceKind(source)}</em></span></button>)}</div>{inputSources.length > visibleSources.length && <button type="button" className="agent-workspace-view-all-sources" onClick={openInputs}><Link2 size={12}/><span>查看全部</span></button>}</> : <p>用户输入的链接、文件和图片会集中显示在这里。</p>}</div></article>
    <article className="agent-workspace-resources"><FileOutput size={16}/><div><small>输出</small>{outputSources.length ? <><div className="agent-workspace-source-list">{visibleOutputs.map(source => <button type="button" key={source.id} title={`查看输出详情：${source.label}`} onClick={openOutputs}><span className="agent-workspace-source-glyph"><ConversationSourceGlyph source={source} size={12}/></span><span><b>{source.label}</b><em>{conversationSourceKind(source)}</em></span></button>)}</div>{outputSources.length > visibleOutputs.length && <button type="button" className="agent-workspace-view-all-sources" onClick={openOutputs}><Link2 size={12}/><span>查看全部</span></button>}</> : <p>回复中的图片、链接和工作区文件会显示在这里。</p>}</div></article>
  </section>;
      return <><aside ref={drawerRef} className={`agent-workspace-drawer ${drawerToolsOpen ? 'tools-open' : 'summary-open'}${drawerFullScreen ? ' fullscreen' : ''}${fullScreenConversationActive ? ' conversation-active' : ''}${environmentOpen ? ' environment-open' : ' environment-hidden'}`} style={{ width: drawerFullScreen ? undefined : panelWidth, '--agent-workspace-tool-width': `${panelWidth}px` } as CSSProperties} aria-label={drawerFullScreen ? '全屏工作区工具' : undefined}>
    {open && !fullScreen && <div className="agent-workspace-resizer" role="separator" aria-label="调整工作区工具宽度" aria-orientation="vertical" onPointerDown={startResize}/>}
    {workspaceDetailsLoaded && <section className="agent-workspace-summary" aria-hidden={!environmentOpen} inert={!environmentOpen}>
      {conversationSearch}
      <div className="agent-workspace-summary-card">{loadingOrError || summary}</div>
    </section>}
    {workspaceDetailsLoaded && (!drawerFullScreen || fullScreenConversationActive) && <div className="agent-workbench-top-actions" aria-label="工作台操作">
      <button type="button" aria-label={environmentOpen ? '隐藏悬浮信息卡' : '显示悬浮信息卡'} title={environmentOpen ? '隐藏悬浮信息卡' : '显示悬浮信息卡'} aria-pressed={environmentOpen} onClick={toggleEnvironment}>{environmentOpen ? <MonitorOff size={15}/> : <MonitorCog size={15}/>}</button>
      {!open && (() => {
        // One entry point: "+" opens a new launcher tab; once tabs exist the same
        // button shows their count and restores the previous tabs.
        const tabCount = visibleTabs.length;
        const label = tabCount ? `打开工作区工具（${tabCount} 个页签）` : '新建工作区页签';
        return <button type="button" className={`agent-workspace-new-tab-trigger${tabCount ? ' has-tabs' : ''}`} aria-label={label} title={label} onClick={() => { if (!tabCount) ensureLauncherTab(); else setFullScreenView('tool'); onOpen(); }}>{tabCount ? <b aria-hidden="true">{tabCount > 9 ? '9+' : tabCount}</b> : <SquarePlus size={16}/>}</button>;
      })()}
      {fullScreenConversationActive && <button type="button" aria-label="退出全屏" title="退出全屏（Esc）" onClick={() => setFullScreen(false)}><Minimize size={16} strokeWidth={1.7}/></button>}
    </div>}
    <section className={`agent-workspace-tool-shell ${drawerToolsOpen ? '' : 'panel-hidden'}`}>
              <header><nav className="agent-workspace-tabs" aria-label="工作区页签">{fullScreen && conversation && <div className={fullScreenView === 'conversation' ? 'active fixed' : 'fixed'}><button type="button" className="agent-workspace-tab-select" title={conversationTabLabel} onClick={() => setFullScreenView('conversation')} onDoubleClick={() => setFullScreen(false)}><span>{conversationTabLabel}</span></button></div>}{visibleTabs.map(tab => <div key={tab.id} className={scopeState.activeTabId === tab.id && (!fullScreen || fullScreenView === 'tool') ? 'active' : ''}><button type="button" className="agent-workspace-tab-select" aria-label={workspaceTabLabel(tab)} onClick={() => { setFullScreenView('tool'); updateScope(current => ({ ...current, activeTabId: tab.id })); }} onDoubleClick={() => setFullScreen(current => !current)}><i className="agent-workspace-tab-icon">{workspaceTabIcon(tab)}</i><span>{workspaceTabLabel(tab)}</span></button><button type="button" className="agent-workspace-tab-close" aria-label={`关闭${workspaceTabLabel(tab)}页签`} disabled={tab.kind === 'terminal' && closingTerminalId === tab.terminalInstanceId} onClick={() => { if (tab.kind !== 'terminal' || closingTerminalId !== tab.terminalInstanceId) requestCloseTab(tab); }}><X size={12}/></button></div>)}<button type="button" className="agent-workspace-new-tab" aria-label="新建工作区页签" title="新建页签" onClick={openLauncher}><Plus size={15}/></button></nav><div className="agent-workspace-tool-actions">{fullScreen ? <><button type="button" aria-label={environmentOpen ? '隐藏悬浮信息卡' : '显示悬浮信息卡'} title={environmentOpen ? '隐藏悬浮信息卡' : '显示悬浮信息卡'} aria-pressed={environmentOpen} onClick={toggleEnvironment}>{environmentOpen ? <MonitorOff size={15}/> : <MonitorCog size={15}/>}</button><button type="button" aria-label="退出全屏" title="退出全屏（Esc）" onClick={() => setFullScreen(false)}><Minimize size={16} strokeWidth={1.7}/></button><button type="button" aria-label="隐藏工作区工具" title="隐藏工作区工具并返回会话，保留所有页签" onClick={hideWorkspaceTools}><PanelRight size={16} strokeWidth={1.7}/></button></> : <><button type="button" aria-label="全屏查看工作区工具" title="全屏查看" onClick={() => { setFullScreenView('tool'); setFullScreen(true); }}><Maximize size={16} strokeWidth={1.7}/></button><button type="button" aria-label="隐藏工作区工具" title="隐藏工作区工具，保留所有页签" onClick={hideWorkspaceTools}><PanelRight size={16} strokeWidth={1.7}/></button></>}</div></header>
      <div className="agent-workspace-tool-body">
        <ChildConversationPane hostId={host.id} parentId={bindingId} child={activeChild} active={childPaneVisible} onRead={markChildRead} onQuoteParent={onQuoteChildResult} onVisualComplete={onChildVisualComplete} onPreviewAttachment={onPreviewAttachment} onOpenConversationReference={onOpenConversationReference}/>

        {panelError && <p className="agent-workspace-panel-error" role="alert"><span>{panelError}</span><button type="button" aria-label="关闭错误提示" onClick={() => setPanelError('')}><X size={13}/></button></p>}
        {scopeState.tabs.filter((tab): tab is Extract<WorkspaceToolTab, { kind: 'launcher' }> => tab.kind === 'launcher').map(tab => <section key={tab.id} className={`agent-workspace-tab-launcher ${scopeState.activeTabId === tab.id ? 'active' : ''}`}><WorkspaceBrowser tab={{ url: tab.url ?? '', title: tab.title }} workspaceId={workspaceId} bindingId={bindingId} workDirectoryId={workDirectoryId} browserUrl={browserUrl} onUrlChange={(url, title) => navigateLauncherBrowser(tab.id, url, title)} startPage={<div className="agent-workspace-tab-launcher-cards"><p>工具</p><button type="button" onClick={() => chooseLauncherTool(tab.id, () => openFiles())}><FileCode2 size={16}/>文件</button><button type="button" disabled={!runtimeAvailable} onClick={() => chooseLauncherTool(tab.id, openTerminal)}><SquareTerminal size={16}/>终端</button>{onOpenSidebarQuestion && <button type="button" onClick={() => chooseLauncherTool(tab.id, onOpenSidebarQuestion)}><MessageCirclePlus size={16}/>侧边聊天</button>}{conversation && <><button type="button" onClick={() => chooseLauncherTool(tab.id, openGitHistory)}><GitBranch size={16}/>Git 历史</button>{reviewChanges.length > 0 && <button type="button" onClick={() => chooseLauncherTool(tab.id, () => openChanges())}><FileText size={16}/>审查改动</button>}{inputSources.length > 0 && <button type="button" onClick={() => chooseLauncherTool(tab.id, openInputs)}><Link2 size={16}/>输入</button>}{outputSources.length > 0 && <button type="button" onClick={() => chooseLauncherTool(tab.id, openOutputs)}><Link2 size={16}/>输出</button>}{runtimeTasks.length > 0 && <button type="button" onClick={() => chooseLauncherTool(tab.id, () => openRuntimeTasks())}><Bot size={16}/>子智能体</button>}</>}</div>}/></section>)}
        {scopeState.tabs.filter((tab): tab is Extract<WorkspaceToolTab, { kind: 'browser' }> => tab.kind === 'browser').map(tab => <div key={tab.id} className={`agent-workspace-browser-tab-panel ${scopeState.activeTabId === tab.id ? 'active' : ''}`}><WorkspaceBrowser tab={tab} workspaceId={workspaceId} bindingId={bindingId} workDirectoryId={workDirectoryId} browserUrl={browserUrl} onUrlChange={(url, title) => updateScope(current => ({ ...current, tabs: current.tabs.map(candidate => candidate.id === tab.id && candidate.kind === 'browser' ? { ...candidate, url, address: url, title, document: undefined } : candidate) }))}/></div>)}
        {loadingOrError || (!visibleTabs.filter(tab => tab.kind !== 'launcher').length ? !browserTabIsActive && <div className="agent-drawer-empty"><b>选择工作区工具</b><span>点击顶部“新建页签”，再选择文件、终端或其他工具。</span></div> : details && <div className={`agent-workspace-tool-content${gitSidebarVisible ? ' fullscreen-git-layout' : ''}`} style={browserTabIsActive ? { display: 'none' } : undefined}>
          {scopeState.tabs.some(tab => tab.kind === 'files') && <section className={`agent-workspace-files ${scopeState.activeTabId === 'files' ? 'active' : ''}${gitSidebarVisible ? ' fullscreen-git' : ''}${fileTreeCollapsed ? ' file-tree-collapsed' : ''}`} style={{ '--file-tree-width': `${fileTreeWidth}px` } as CSSProperties}>
            <div className="agent-file-tree-pane" onClick={event => {
              if ((event.target as HTMLElement).closest('button, a, input, [role=treeitem], .agent-workspace-upload-list')) return;
              setSelectedEntryPaths(new Set());
              setActiveDirectory(undefined);
              setGitContextPath(details.working_directory);
              setGitSidebarRequested(fullScreen);
            }}>
              <header className="agent-file-tree-toolbar"><span>{selectedEntryPaths.size ? `已选 ${selectedEntryPaths.size} 项` : '文件'}</span><div className="agent-file-tree-actions"><button type="button" title="在文件栏中定位当前文件" aria-label="在文件栏中定位当前文件" disabled={!selectedFile} onClick={() => { if (selectedFile) openSourcePath(selectedFile, sourceFileNavigation?.path === selectedFile ? sourceFileNavigation.line : 1); }}><LocateFixed size={13}/></button><input ref={workspaceUploadInput} type="file" multiple hidden onChange={event => { Array.from(event.target.files ?? []).forEach(file => startWorkspaceUpload(file)); event.currentTarget.value = ''; }}/><button type="button" title="上传文件" aria-label="上传文件" disabled={!api.uploadWorkspaceFile} onClick={() => workspaceUploadInput.current?.click()}><ArrowUp size={13}/></button><button type="button" title="新建文件" aria-label="新建文件" onClick={() => createAtActiveDirectory('FILE')}><FileCode2 size={13}/></button><button type="button" title="新建目录" aria-label="新建目录" onClick={() => createAtActiveDirectory('DIRECTORY')}><FolderPlus size={13}/></button><button type="button" className={`agent-file-tree-hidden-toggle${showHiddenFiles ? ' active' : ''}`} title={showHiddenFiles ? '隐藏以 . 开头的文件和目录' : '显示以 . 开头的文件和目录'} aria-label={showHiddenFiles ? '隐藏隐藏文件和目录' : '显示隐藏文件和目录'} aria-pressed={showHiddenFiles} onClick={() => setShowHiddenFiles(current => !current)}>{showHiddenFiles ? <Eye size={13}/> : <EyeOff size={13}/>}</button><button type="button" className="agent-file-tree-expand-toggle" title="全部展开" aria-label="全部展开目录" aria-pressed={expandAllFileDirectories} disabled={expandAllFileDirectories || !visibleFiles.some(entry => entry.kind === 'directory')} onClick={toggleAllFileDirectories}><ChevronsUpDown size={13}/></button><button type="button" className="agent-file-tree-expand-toggle" title="全部收起" aria-label="全部收起目录" disabled={!expandAllFileDirectories && !expandedFilePaths.size} onClick={collapseAllFileDirectories}><ChevronsDownUp size={13}/></button><button type="button" title="刷新 Git 分支信息" aria-label="刷新 Git 分支信息" disabled={gitBranchRefreshing} onClick={() => void refreshGitBranches()}><RefreshCw className={gitBranchRefreshing ? 'spin' : undefined} size={13}/></button><button type="button" className="danger" title="删除选中项" aria-label="删除选中项" disabled={!selectedEntryRoots.length} onClick={() => void removeEntries(selectedEntryRoots.map(path => ({ path, kind: visibleFiles.find(item => item.path === path)?.kind ?? 'directory' })))}><Trash2 size={13}/></button></div></header>
              {workspaceUploads.length > 0 && <div className="agent-workspace-upload-list" aria-label="工作区上传">{workspaceUploads.map(item => <article key={item.id} className={item.state}><span>{item.file.name}</span><small>{item.state === 'uploading' ? `${item.progress}%` : '上传失败'}</small>{item.state === 'uploading' ? <i style={{ '--upload-progress': `${item.progress}%` } as CSSProperties}/> : <button type="button" onClick={() => retryWorkspaceUpload(item.id)}>重试</button>}</article>)}</div>}
              <WorkspaceFileTree expandAll={expandAllFileDirectories} loadedDirectories={loadedDirectorySet} repositoryBranches={workspaceRepositoryBranches} entries={visibleFiles} root={details.working_directory} selectedFile={selectedFile} selectedPaths={selectedEntryPaths} expanded={expandedFilePaths} pagination={new Map([...directoryPages].map(([path, page]) => [path, page.nextCursor]))} loadingDirectories={loadingDirectoryPaths} onExpandedChange={updateExpandedFilePaths} onLoadMore={parentPath => { void loadDirectory(parentPath); }} onSelect={path => { setActiveDirectory(undefined); selectFile(path); }} onSelectionChange={setSelectedEntryPaths} onActivateDirectory={path => { setActiveDirectory(path); setGitContextPath(path); setGitSidebarRequested(Boolean(path)); }} onContextMenu={(path, kind, event) => { setEntryMenu({ path, kind, x: event.clientX, y: event.clientY }); }} fileDownloadUrl={path => fileUrl(workspaceId, path, { bindingId, workDirectoryId, includeHidden: showHiddenFiles, download: true })}/>
            </div>
            <div className="agent-file-tree-resizer" role="separator" tabIndex={0} aria-label={fileTreeCollapsed ? '展开文件目录' : '调整文件目录宽度'} aria-orientation="vertical" title={fileTreeCollapsed ? '双击展开文件目录' : '拖动调整文件目录宽度'} onPointerDown={startFileTreeResize} onDoubleClick={expandFileTree} onKeyDown={event => { if (fileTreeCollapsed && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); expandFileTree(); } }}/>
            <div className="agent-file-preview">{candidatePreview ? <>
              <header><span title={candidatePreview.filename}>{candidatePreview.filename} · 候选输出</span></header>
              <iframe className="agent-file-media-preview" sandbox="" title={`${candidatePreview.filename} 候选文件预览`} src={candidatePreview.url}/>
            </> : selectedFile ? <>
              <header><span title={selectedFile}>{selectedAttachment?.filename || relativeWorkspacePath(selectedFile, details.root)}</span><a href={fileUrl(workspaceId, selectedFile, { bindingId, workDirectoryId, includeHidden: showHiddenFiles, download: true })}><Download size={13}/>下载</a></header>
              {canPreviewImage ? <img className="agent-file-media-preview" src={selectedAttachment?.image_data_url || selectedFileUrl} alt={selectedAttachment?.filename || '附件预览'}/> : canPreviewPdf ? <iframe className="agent-file-media-preview" title={selectedAttachment?.filename || 'PDF 预览'} src={selectedFileUrl}/> : textPreviewable ? previewQuery.isLoading ? <p>正在读取文件…</p> : previewQuery.isError ? <p>文件预览不可用，请下载后查看。</p> : previewState ? <div className="agent-file-preview-paged"><WorkspaceTextPreview path={selectedFile} content={previewState.content} lightweight={lightweightPreview} highlight={lightweightPreview ? undefined : highlightedFileSelection?.path === selectedFile ? highlightedFileSelection.selection : undefined} highlightLine={lightweightPreview ? undefined : sourceFileNavigation?.path === selectedFile ? sourceFileNavigation.line : undefined} onAnnotate={!lightweightPreview && onAnnotateFileSelection ? (selection, quote) => onAnnotateFileSelection(selectedFile, selection, quote) : undefined} onOpenWorkspaceFile={openMarkdownPreviewLink}/>{previewState.nextOffset !== undefined && <footer><span>已加载 {formatFileSize(previewState.nextOffset)} / {formatFileSize(previewState.totalBytes)}</span><button type="button" onClick={() => void loadMorePreview()} disabled={previewMoreLoading}>{previewMoreLoading ? '正在加载…' : '加载更多'}</button></footer>}</div> : null : <p>此文件不提供浏览器预览，请下载后查看。</p>}
            </> : <p>选择一个文件以预览或下载。</p>}</div>
          </section>}
          {scopeState.tabs.some(tab => tab.kind === 'changes') && <div className={`agent-changes-tab-panel ${scopeState.activeTabId === 'changes' ? 'active' : ''}`}><WorkspaceChangesReview changes={reviewChanges} selectedId={scopeState.selectedChangeId} onSelect={selectedChangeId => updateScope(current => ({ ...current, selectedChangeId }))} onOpenSource={openSourceFile} workspaceRoot={details.working_directory}/></div>}
          {scopeState.tabs.some(tab => tab.kind === 'children') && <div className={`agent-changes-tab-panel ${scopeState.activeTabId === 'children' ? 'active' : ''}`}><section className="agent-child-details-panel" aria-label="全部子会话"><ChildConversationList children={children} activity={visibleChildActivity.filter(child => child.parent_binding_id === bindingId)} onSelect={openChild}/></section></div>}
          {scopeState.tabs.some(tab => tab.kind === 'inputs') && <div className={`agent-changes-tab-panel ${scopeState.activeTabId === 'inputs' ? 'active' : ''}`}><ConversationSourcesReview origin="input" sources={inputSources} onOpenAttachment={attachment => { setCandidatePreview(undefined); selectFile(attachment.path); }} onOpenWorkspaceOutput={source => { if (!source.workspacePath) return; setCandidatePreview(undefined); selectFile(source.workspacePath); }}/></div>}
          {scopeState.tabs.some(tab => tab.kind === 'outputs') && <div className={`agent-changes-tab-panel ${scopeState.activeTabId === 'outputs' ? 'active' : ''}`}><ConversationSourcesReview origin="output" sources={outputSources} onOpenAttachment={attachment => { setCandidatePreview(undefined); selectFile(attachment.path); }} onOpenWorkspaceOutput={source => { if (!source.workspacePath) return; setCandidatePreview(undefined); selectFile(source.workspacePath); }}/></div>}
          {scopeState.tabs.filter((tab): tab is Extract<WorkspaceToolTab, { kind: 'git' }> => tab.kind === 'git').map(tab => <div key={tab.id} className={`agent-changes-tab-panel agent-git-commit-tab ${scopeState.activeTabId === tab.id ? 'active' : ''}`}><WorkspaceGitCommitReview key={`${tab.details.commit.id}:${tab.diff.path}`} details={tab.details} initialDiff={tab.diff} loadDiff={(path, cursor) => api.gitDiff(workspaceId, tab.details.repository.path, tab.details.commit.id, path, { ...gitOptions, cursor })} onOpenSource={openSourcePath}/></div>)}
          {scopeState.tabs.filter((tab): tab is Extract<WorkspaceToolTab, { kind: 'git-working' }> => tab.kind === 'git-working').map(tab => <div key={tab.id} className={`agent-changes-tab-panel agent-git-commit-tab ${scopeState.activeTabId === tab.id ? 'active' : ''}`}><WorkspaceGitWorkingDiffReview tab={tab} onOpenSource={openSourcePath} onSelectFile={(kind, file) => openGitWorkingDiff(tab.repository, kind, file, tab.changes)}/></div>)}
          {scopeState.tabs.some(tab => tab.kind === 'subagents') && <div className={`agent-subagent-tab-panel ${scopeState.activeTabId === 'subagents' ? 'active' : ''}`}><RuntimeTaskTab tasks={runtimeTasks} definitions={agentDefinitions} selectedTaskId={scopeState.selectedRuntimeTaskId} onSelect={taskId => updateScope(current => ({ ...current, selectedRuntimeTaskId: taskId }))} sessionStopped={sessionStopped}/></div>}
          {sidebarQuestion && scopeState.tabs.some(tab => tab.kind === 'sidebar-chat') && <div className={`agent-sidebar-chat-tab-panel ${scopeState.activeTabId === 'sidebar-chat' ? 'active' : ''}`}><SidebarConversationPane key={sidebarQuestion.sourceBindingId} workspaceId={workspaceId} sourceBindingId={sidebarQuestion.sourceBindingId} sidebarBindingId={sidebarQuestion.sidebarBindingId} initialReference={sidebarQuestion.reference} draft={sidebarQuestion.draft} onDraftChange={draft => onSidebarDraftChange(sidebarQuestion.sourceBindingId, draft)} onOpenConversationReference={reference => { setFullScreen(false); setFullScreenView('conversation'); onOpenConversationReference({ ...reference, source_binding_id: reference.source_binding_id ?? sidebarQuestion.sourceBindingId }); }} onBindingCreated={sidebarBindingId => onSidebarBindingCreated(sidebarQuestion.sourceBindingId, sidebarBindingId)} onPreviewAttachment={onPreviewAttachment}/></div>}
          {workspaceTerminalTabs.map(tab => <div key={tab.id} className={`agent-terminal-tab-panel ${scopeState.activeTabId === tab.id ? 'active' : ''}`}>{runtimeAvailable ? <WorkspaceTerminal workspaceId={workspaceId} terminalInstanceId={tab.terminalInstanceId} bindingId={tab.bindingId} workDirectoryId={tab.workDirectoryId} workingDirectory={details.working_directory}/> : <div className="agent-drawer-empty"><LoaderCircle className="agent-drawer-spinner" size={20}/><b>终端正在恢复</b><span>文件仍可使用；运行环境恢复后终端会自动可用。</span></div>}</div>)}
          {gitSidebarVisible && gitRepository && <WorkspaceGitSidebar key={`${scopeKey}:${gitRepository.path}`} queryScope={sessionQueryKey(host, 'workspace-git-sidebar', workspaceId, bindingId, workDirectoryId, gitRepository.path)}
            onRepositoryRead={recordGitRepositoryStatus}
            loadBranches={() => api.gitBranches(workspaceId, gitRepository.path, gitOptions)}
            switchBranch={body => api.switchGitBranch(workspaceId, gitRepository.path, body, gitOptions)}
            branchSwitchDisabled={!runtimeAvailable || !gitSwitchAvailable}
            onBranchSwitched={async () => {
              updateScope(current => ({ ...current, selectedFile: undefined, selectedGitCommit: undefined, tabs: current.tabs.filter(tab => tab.kind !== 'git-working') }));
              directoryListingEpoch.current += 1;
              loadingDirectories.current.clear();
              setLoadingDirectoryPaths(new Set());
              setSelectedEntryPaths(new Set());
              setActiveDirectory(undefined);
              setDirectoryPages(new Map());
              await Promise.all([
                detailsQuery.refetch(), gitRepositoriesQuery.refetch(), workspaceGitSummaryRepositoriesQuery.refetch(),
                workspaceGitBranchesQuery.refetch(), workspaceGitChangesQuery.refetch(),
                queryClient.invalidateQueries({ queryKey: directoryQueryKey }),
              ]);
              await queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'file-preview', workspaceId, bindingId), exact: false });
            }} details={details} repository={gitRepository} mode={scopeState.gitMode ?? 'history'} onModeChange={mode => updateScope(current => ({ ...current, gitMode: mode }))} selectedCommit={scopeState.selectedGitRepositoryPath === gitRepository.path ? scopeState.selectedGitCommit : undefined} onSelectCommit={commit => updateScope(current => ({
            ...current,
            selectedGitRepositoryPath: commit ? gitRepository.path : undefined,
            selectedGitCommit: commit,
          }))} syncRepository={repositoryPath => api.syncGitRepository(workspaceId, repositoryPath, gitOptions)} loadLog={repositoryPath => api.gitLog(workspaceId, repositoryPath, gitOptions)} loadCommit={(repositoryPath, commit) => api.gitCommit(workspaceId, repositoryPath, commit, gitOptions)} loadDiff={(repositoryPath, commit, path) => api.gitDiff(workspaceId, repositoryPath, commit, path, gitOptions)} loadChanges={repositoryPath => api.gitChanges(workspaceId, repositoryPath, gitOptions)} onOpenFileDiff={openGitFileDiff} onOpenWorkingDiff={openGitWorkingDiff} closedDiffEpoch={closedGitDiffEpoch}/>}
        </div>)}
      </div>
    </section>{entryMenu && <ViewportPopover anchor={entryMenu} gap={0} className="agent-file-context-menu" role="menu" aria-label="文件操作菜单" onPointerDown={event => event.stopPropagation()}>{entryMenu.kind === 'directory' && <><button type="button" role="menuitem" onClick={() => { void createEntry(entryMenu.path, 'FILE'); setEntryMenu(undefined); }}><FileCode2 size={14}/>新建文件</button><button type="button" role="menuitem" onClick={() => { void createEntry(entryMenu.path, 'DIRECTORY'); setEntryMenu(undefined); }}><FolderPlus size={14}/>新建目录</button></>}<button type="button" className="danger" role="menuitem" onClick={() => { void removeEntries([{ path: entryMenu.path, kind: entryMenu.kind }]); setEntryMenu(undefined); }}><Trash2 size={14}/>{entryMenu.kind === 'directory' ? '删除目录' : '删除文件'}</button></ViewportPopover>}
  </aside>{sshAccessOpen && sshRemoteReady && <SshAccessGuide host={details!.ide.gateway.host!} port={details!.ide.gateway.port!} path={details!.ide.gateway.path!} onClose={() => setSshAccessOpen(false)}/>} {pendingTerminalClose && <div className="agent-terminal-close-backdrop" onPointerDown={event => { if (event.target === event.currentTarget && !closingTerminalId) setPendingTerminalClose(undefined); }}><section role="dialog" aria-modal="true" aria-labelledby="agent-terminal-close-title" className="agent-terminal-close-dialog"><header><span className="eyebrow">TERMINAL</span><h2 id="agent-terminal-close-title">关闭此终端？</h2></header><p>关闭后会停止该终端中正在执行的命令，并清除这一个终端会话；其他终端和当前会话不会受影响。</p><footer><button type="button" className="secondary" disabled={Boolean(closingTerminalId)} onClick={() => setPendingTerminalClose(undefined)}>取消</button><button type="button" className="danger" autoFocus disabled={Boolean(closingTerminalId)} onClick={() => { const tab = pendingTerminalClose; setPendingTerminalClose(undefined); void closeTab(tab); }}>{closingTerminalId ? '正在关闭…' : '关闭终端'}</button></footer></section></div>}</>;
}

export interface AgentSessionWorkbenchProps {
  /** Optional product heading for a scoped host. */
  hostHeading?: string;
  onNavigate: (path: string, replace?: boolean, options?: { standaloneAgentReturnTarget?: 'root' }) => void;
  /** Provided by scoped hosts whose conversation page has a product parent. */
  onReturnToSource?: () => void;
  /** Refresh the parent product projection after a native session state change. */
  onHostStateChanged?: () => void;
  autoOpenDraft?: boolean;
  /** Scroll to and highlight the tool call whose result carries this Case control plan id. */
  locatePlanId?: string;
  hideDraftTitle?: boolean;
  /** Restrict the workbench to one server-authorized logical work directory. */
  scopeWorkDirectoryId?: string;
  /**
   * Render only the conversation surface inside a product page that already owns
   * the conversation list (for example the Case workspace). The page, state and
   * transport are the same as the standalone workbench.
   */
  embedded?: boolean;
  gateway?: AgentSessionGateway;
  host?: AgentSessionHost;
}

/**
 * The sole complete Agent-session surface. Hosts provide navigation and an
 * existing transport gateway; conversation UI and state live here.
 */
export function AgentSessionWorkbench({
  gateway = agentWorkspaceSessionGateway,
  host = agentWorkspaceSessionHost,
  ...props
}: AgentSessionWorkbenchProps) {
  return <AgentSessionGatewayContext.Provider value={gateway}>
    <AgentSessionHostContext.Provider value={host}>
      <AgentSessionWorkbenchContent {...props}/>
    </AgentSessionHostContext.Provider>
  </AgentSessionGatewayContext.Provider>;
}

function AgentSessionWorkbenchContent({ hostHeading, onNavigate, onReturnToSource, onHostStateChanged, autoOpenDraft = false, locatePlanId, scopeWorkDirectoryId, embedded = false }: Omit<AgentSessionWorkbenchProps, 'gateway' | 'host'>) {
  const { api, features, candidateOutputUrl, fileUrl } = useAgentSessionGateway();
  const pageActive = useRetainedPageActive();
  const pageActiveRef = useRef(pageActive);
  pageActiveRef.current = pageActive;
  const dialog = useProductDialog();
  const host = useAgentSessionHost();
  const queryClient = useQueryClient();
  const initialBootstrapRecovery = useRef<BootstrapRecovery | undefined>(readBootstrapRecovery(host.bootstrapRecoveryStorageKey));
  // New-conversation recovery is loaded only after the authorized workspace
  // identity is known. The former host-wide key had no workspace boundary.
  const initialConversationDraft = useRef<ConversationDraftRecovery | undefined>(undefined);
  const initialComposerDraft = initialConversationDraft.current?.content ?? '';
  const composerDraftRef = useRef(initialComposerDraft);
  const composerDraftsByScope = useRef(new Map<string, ComposerDraftRecovery>());
  const conversationDraftsByScope = useRef(new Map<string, ConversationDraftPersistence>());
  const composerRef = useRef<ComposerHandle>(null);
  const [composerHasText, setComposerHasText] = useState(() => Boolean(initialComposerDraft.trim()));
  const [streamStatus, setStreamStatus] = useState<StreamStatus>('disabled');
  const [modelRetryStatus, setModelRetryStatus] = useState<ModelRetryStatus>();
  const [scopedLiveEvents, setScopedLiveEvents] = useState<ScopedConversationEvent[]>([]);
  const [localMessageProjectionRevision, setLocalMessageProjectionRevision] = useState(0);
  const [pendingBootstrap, setPendingBootstrap] = useState<{ draft: ConversationDraft; message: QueuedMessage } | undefined>(() => {
    const recovery = initialBootstrapRecovery.current;
    return recovery ? { draft: recovery.draft, message: recovery.message } : undefined;
  });
  const pendingBootstrapSelectionScope = useRef<string | undefined>(initialBootstrapRecovery.current?.draft.id);
  const [escPauseConfirmation, setEscPauseConfirmation] = useState(false);
  const escPauseConfirmationTimer = useRef<number | undefined>(undefined);
  const confirmPauseOnEscapeRef = useRef<((event: KeyboardEvent) => void) | undefined>(undefined);
  const [flowWeaveReconnect, setFlowWeaveReconnect] = useState<FlowWeaveReconnect>();
  const [suppressedRecoveryErrorIds, setSuppressedRecoveryErrorIds] = useState<Set<string>>(() => new Set());
  const [exhaustedRecoveryErrorIds, setExhaustedRecoveryErrorIds] = useState<Set<string>>(() => new Set());
  const [turnState, setTurnState] = useState<TurnState>('idle');
  const [activeTurnEventId, setActiveTurnEventId] = useState<string>();
  const [goalModeEnabled, setGoalModeEnabled] = useState(false);
  const [readinessRefreshRequested, setReadinessRefreshRequested] = useState(false);
  const [streamCompletedBindingId, setStreamCompletedBindingId] = useState<string>();
  const [expiredTerminalSyncTurnKey, setExpiredTerminalSyncTurnKey] = useState<string>();
  const [requestStartedAt, setRequestStartedAt] = useState<number>();
  const [pendingSubmissionConfirmation, setPendingSubmissionConfirmation] = useState<PendingSubmissionConfirmation>();
  const [foregroundTurn, setForegroundTurn] = useState<ForegroundTurn>();
  const [confirmationReason, setConfirmationReason] = useState('');
  const [queuedMessages, setQueuedMessages] = useState<QueuedMessage[]>([]);
  const [queueMode, setQueueMode] = useState<{ storageKey?: string; enabled: boolean }>({ enabled: true });
  const autoDispatchedQueueTerminal = useRef<string | undefined>(undefined);
  const [draggedQueuedMessageId, setDraggedQueuedMessageId] = useState<string>();
  const [queuedMessageMenuId, setQueuedMessageMenuId] = useState<string>();
  const queuedMessageMenuRef = useRef<HTMLDivElement>(null);
  const queuedMessagePopoverRef = useRef<HTMLDivElement>(null);
  useEscapeClose(() => setQueuedMessageMenuId(undefined), Boolean(queuedMessageMenuId));
  const [pendingRewrite, setPendingRewrite] = useState<RewriteRequest>();
  useEffect(() => {
    if (!queuedMessageMenuId) return;
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (event.target instanceof Node && !queuedMessageMenuRef.current?.contains(event.target) && !queuedMessagePopoverRef.current?.contains(event.target)) setQueuedMessageMenuId(undefined);
    };
    document.addEventListener('pointerdown', closeOnOutsidePointer, true);
    return () => document.removeEventListener('pointerdown', closeOnOutsidePointer, true);
  }, [queuedMessageMenuId]);

  const [drawerOpenByScope, setDrawerOpenByScope] = useState<Record<string, boolean>>({});
  // Double-clicking a workspace opens its files and terminal without any
  // conversation. The scope stays until a conversation is opened again.
  const [workspaceToolsScope, setWorkspaceToolsScope] = useState<{ scopeKey: string; workDirectoryId?: string }>();
  const [focusedChild, setFocusedChild] = useState<{ parentId: string; childId: string }>();
  const [fullScreenConversationActive, setFullScreenConversationActive] = useState(false);
  const [reviewChanges, setReviewChanges] = useState<WorkspaceFileChange[]>([]);
  const [reviewRequestId, setReviewRequestId] = useState<string>();
  const [editing, setEditing] = useState(false);
  const [draggedBindingId, setDraggedBindingId] = useState<string>();
  const [dragTarget, setDragTarget] = useState<{ bindingId: string; after: boolean }>();
  const [conversationOrder, setConversationOrder] = useState<Record<string, string[]>>({});
  const [pinnedOrderState, setPinnedOrderState] = useState<{ key?: string; ids: string[] }>({ ids: [] });
  const [conversationOrderSync, setConversationOrderSync] = useState<Record<string, ConversationOrderSync>>({});
  const [sidebarScrollTop, setSidebarScrollTop] = useState<number>();
  const [agentWorkspaceView, setAgentWorkspaceView] = useState<'home' | 'schedules' | 'management' | 'settings'>(() => withoutDeploymentBase(window.location.pathname).startsWith('/agent/schedules') ? 'schedules' : 'home');
  const [conversationRailCollapsed, setConversationRailCollapsed] = useState(false);
  const homeRailCollapsed = agentWorkspaceView === 'home' && conversationRailCollapsed;
  const viewBeforeSettings = useRef<'home' | 'schedules' | 'management'>('home');
  const workspaceSidebarScrollTop = useRef<number | undefined>(undefined);
  const workspaceSidebarScrollTopBeforeActivity = useRef<number | undefined>(undefined);
  const restoringWorkspaceSidebarScrollTop = useRef<number | undefined>(undefined);
  const [sidebarCollapseState, setSidebarCollapseState] = useState<{ key?: string; value: SidebarCollapsePreferences }>({ value: { groups: [], pinned: false } });
  const [workDirectoryOrder, setWorkDirectoryOrder] = useState<string[]>([]);
  const [draggedWorkDirectoryId, setDraggedWorkDirectoryId] = useState<string>();
  const [workDirectoryDropTarget, setWorkDirectoryDropTarget] = useState<{ id: string; after: boolean }>();
  const draggedWorkDirectoryRef = useRef<string | undefined>(undefined);
  const workDirectoryDropTargetRef = useRef<{ id: string; after: boolean } | undefined>(undefined);
  const [archivedDirectoryIds, setArchivedDirectoryIds] = useState<Set<string>>(() => new Set());
  const [optimisticallyRemovedConversationIds, setOptimisticallyRemovedConversationIds] = useState<Set<string>>(() => new Set());
  const [confirmedMissingConversationIds, setConfirmedMissingConversationIds] = useState<Set<string>>(() => new Set());
  const [title, setTitle] = useState('');
  const [newConversationProviderId, setNewConversationProviderId] = useState(() => initialBootstrapRecovery.current?.providerId ?? initialConversationDraft.current?.providerId ?? '');
  const [newConversationModelName, setNewConversationModelName] = useState(() => initialBootstrapRecovery.current?.modelName ?? initialConversationDraft.current?.modelName ?? '');
  const [newConversationReasoningEffort, setNewConversationReasoningEffort] = useState<string | null>(() => initialBootstrapRecovery.current?.reasoningEffort ?? initialConversationDraft.current?.reasoningEffort ?? null);
  const [conversationProviderId, setConversationProviderId] = useState('');
  const [conversationModelName, setConversationModelName] = useState('');
  const [reasoningEffort, setReasoningEffort] = useState<string | null>(null);
  const [attachments, setAttachments] = useState<AgentAttachment[]>(() => initialBootstrapRecovery.current?.message.items ?? initialConversationDraft.current?.attachments ?? []);
  const [pendingAttachments, setPendingAttachments] = useState<PendingComposerAttachment[]>([]);
  const [conversationDropActive, setConversationDropActive] = useState(false);
  const [references, setReferences] = useState<ConversationReference[]>(() => initialBootstrapRecovery.current?.message.references ?? initialConversationDraft.current?.references ?? []);
  const [workspaceReferences, setWorkspaceReferences] = useState<AgentWorkspaceReference[]>(() => initialBootstrapRecovery.current?.message.workspaceReferences ?? initialConversationDraft.current?.workspaceReferences ?? []);
  const [composerAnnotations, setComposerAnnotations] = useState<AgentConversationAnnotation[]>(
    () => initialBootstrapRecovery.current?.message.annotations ?? initialConversationDraft.current?.annotations ?? [],
  );
  const [workspaceReferencePickerOpen, setWorkspaceReferencePickerOpen] = useState(false);
  const [workspaceReferenceQuery, setWorkspaceReferenceQuery] = useState('');
  const [childResultPreview, setChildResultPreview] = useState<AgentConversationReference>();
  const [filePreviewRequest, setFilePreviewRequest] = useState<ConversationFilePreviewRequest>();
  const [browserRequest, setBrowserRequest] = useState<{ key: string; scopeKey: string; url: string }>();
  const [htmlPreviewRequest, setHtmlPreviewRequest] = useState<{ key: string; filename: string; document?: string; sourceUrl?: string }>();
  const [attachmentRequest, setAttachmentRequest] = useState<{ key: string; attachment?: AgentAttachment; showHiddenFiles?: boolean }>();
  const [fileSelectionReference, setFileSelectionReference] = useState<{ path: string; selection: FileSelection }>();
  const [candidatePreviewRequest, setCandidatePreviewRequest] = useState<CandidateFilePreviewRequest>();
  const [sourceLocationRequest, setSourceLocationRequest] = useState<MarkdownFileRequest>();
  const [sidebarQuestions, setSidebarQuestions] = useState<Record<string, { requestKey: string; sourceBindingId: string; sidebarBindingId?: string; reference?: AgentConversationReference; draft?: SidebarConversationDraft }>>({});
  const [conversationRailWidth, setConversationRailWidth] = useState(() => {
    const stored = Number(localStorage.getItem('flowweave:conversation-rail-width'));
    return clampConversationRailWidth(Number.isFinite(stored) ? stored : 240);
  });
  const [operationError, setOperationError] = useState<Error>();
  const [submissionRecoveryNotice, setSubmissionRecoveryNotice] = useState<{ scope: string; error: Error }>();
  const [historyLoadingBindingId, setHistoryLoadingBindingId] = useState<string>();
  const [historyPrepend, setHistoryPrepend] = useState<ConversationHistoryPrepend>();
  const [condensationStatus, setCondensationStatus] = useState<{
    bindingId: string;
    startedAt: number;
    existingEventIds: Set<string>;
    taskId?: string;
  }>();
  const [pageVisible, setPageVisible] = useState(() => document.visibilityState === 'visible');
  const [foregroundRecoverySignal, setForegroundRecoverySignal] = useState(0);
  const foregroundRecoveryFrame = useRef<number | undefined>(undefined);
  const handledForegroundRecoverySignal = useRef(0);
  const [pendingCreatedId, setPendingCreatedId] = useState<string>();
  const [forkCreations, setForkCreations] = useState<ConversationForkCreation[]>([]);
  const forkRequestLocks = useRef(new Set<string>());
  const pendingForkRevealKey = useRef<string | undefined>(undefined);
  const [pendingMigratedSend, setPendingMigratedSend] = useState<BoundQueuedMessage>();
  const [conversationDraft, setConversationDraft] = useState<ConversationDraft | undefined>(() => initialBootstrapRecovery.current?.draft ?? initialConversationDraft.current?.draft);
  const [recoverableConversationDrafts, setRecoverableConversationDrafts] = useState<Record<string, ConversationDraftRecovery>>({});
  const [bootstrapRecovery, setBootstrapRecovery] = useState<BootstrapRecovery | undefined>(() => initialBootstrapRecovery.current);
  const [workspaceScopeMigration, setWorkspaceScopeMigration] = useState<string>();
  const [workDirectoryCreatorOpen, setWorkDirectoryCreatorOpen] = useState(false);
  const [workDirectoryEditor, setWorkDirectoryEditor] = useState<AgentSessionWorkDirectory>();
  const [capabilityManagerOpen, setCapabilityManagerOpen] = useState(false);
  const [workspaceSessionConfigurationOpen, setWorkspaceSessionConfigurationOpen] = useState(false);
  const [workspaceSessionConfigurationScope, setWorkspaceSessionConfigurationScope] = useState<string | null | undefined>(undefined);
  const [workspacePathCopied, setWorkspacePathCopied] = useState(false);
  const [conversationSearchOpen, setConversationSearchOpen] = useState(false);
  const [conversationSearchSubmitting, setConversationSearchSubmitting] = useState(false);
  const conversationSearchSubmission = useRef(false);
  const conversationSearchOwner = useRef('');
  const [conversationSearchId, setConversationSearchId] = useState<string>();
  const [conversationSearchCursor, setConversationSearchCursor] = useState<string>();
  const [conversationSearchHits, setConversationSearchHits] = useState<NonNullable<AgentConversationSearch['hits']>>([]);
  const [conversationSearchTargetEventId, setConversationSearchTargetEventId] = useState<string>();
  const conversationSearchTargetBindingId = useRef<string | undefined>(undefined);
  const [searchTargetRetry, setSearchTargetRetry] = useState(0);
  const [inConversationSearchLocation, setInConversationSearchLocation] = useState<ConversationSearchLocation>();
  const [conversationReferenceTarget, setConversationReferenceTarget] = useState<AgentConversationReference>();
  const [sidebarListMode, setSidebarListMode] = useState<'workspaces' | 'activity'>('workspaces');
  const [activityPreviewBindingId, setActivityPreviewBindingId] = useState<string>();
  const attachmentInput = useRef<HTMLInputElement>(null);
  const discardedDraftScopes = useRef(new Set<string>());
  const removedPendingAttachmentIds = useRef(new Set<string>());
  const pendingAttachmentIdsByScope = useRef(new Map<string, Set<string>>());
  const titleInput = useRef<HTMLInputElement>(null);
  const workspacePathCopyTimer = useRef<number | undefined>(undefined);
  const pendingLiveEvents = useRef<ScopedConversationEvent[]>([]);
  const liveEventsFrame = useRef<number | undefined>(undefined);
  const deferredFormalUserEvents = useRef(new Map<string, ScopedConversationEvent>());
  const historyLoadingScopes = useRef(new Set<string>());
  const historyAbortControllers = useRef(new Map<string, AbortController>());
  const historyFailedCursors = useRef(new Map<string, { rootCursor: string; attempts: number; retryAt: number }>());
  const historyCacheByScope = useRef(new Map<string, { rootCursor: string; expiresAt: number; pages: OpenHandsConversationEventBatch[]; complete: boolean }>());
  const pendingHistoryIndexJump = useRef<{ scope: string; rootCursor: string; eventId: string; resolve: (found: boolean) => void } | undefined>(undefined);
  const conversationScrollSnapshots = useRef(new Map<string, ConversationScrollSnapshot>());
  const updateConversationScrollSnapshot = useCallback((scope: string, snapshot: ConversationScrollSnapshot) => {
    conversationScrollSnapshots.current.set(scope, snapshot);
  }, []);
  const revealedHistoryPageCounts = useRef(new Map<string, number>());
  const [historyCacheRevision, setHistoryCacheRevision] = useState(0);
  const contextRefreshTimers = useRef(new Map<string, number>());
  const lastContextRefreshAt = useRef(new Map<string, number>());
  const eventSynchronization = useRef<{
    scope?: string;
    inFlight?: Promise<void>;
    pendingLatest: boolean;
    lastLatestReadAt: number;
  }>({ pendingLatest: false, lastLatestReadAt: 0 });
  const eventReadAbortController = useRef(new AbortController());
  useEffect(() => {
    const controller = new AbortController();
    eventReadAbortController.current = controller;
    return () => controller.abort();
  }, [host]);
  const reconciledMissingConversationIds = useRef(new Set<string>());
  const reconcileMissingConversationRef = useRef<(bindingId: string) => void>(() => undefined);
  const readinessSynchronization = useRef<{
    scope?: string;
    inFlight?: Promise<AgentConversationInputReadiness>;
    lastRequestAt: number;
    lastObservedRequestAt?: number;
  }>({ lastRequestAt: 0 });
  const forceReadinessRefresh = useRef(false);
  const hotReentryHydrationKey = useRef<string | undefined>(undefined);
  const historyPrependWaiters = useRef(new Map<number, {
    scope: string;
    capture?: (accepted: boolean) => void;
    restore?: (accepted: boolean) => void;
  }>());
  const nextHistoryPrependId = useRef(0);
  const draggedConversationRef = useRef<string | undefined>(undefined);
  const dragTargetRef = useRef<{ bindingId: string; after: boolean } | undefined>(undefined);
  const pointerDragGroupRef = useRef<AgentConversation[] | undefined>(undefined);
  const conversationDragPointerYRef = useRef<number | undefined>(undefined);
  const conversationDragScrollFrameRef = useRef<number | undefined>(undefined);
  const conversationOrderRequestRef = useRef(new Map<string, string>());
  useEffect(() => () => {
    if (conversationDragScrollFrameRef.current !== undefined) window.cancelAnimationFrame(conversationDragScrollFrameRef.current);
  }, []);
  const queuedMessagesStorageKeyRef = useRef<string | undefined>(undefined);
  const queuedMessagesRef = useRef<QueuedMessage[]>([]);
  const sendingMessageIds = useRef(new Set<string>());
  const outgoingSubmissions = useRef(new Map<string, BoundQueuedMessage>());
  const restoredSubmissionIds = useRef(new Set<string>());
  const activeStatusPolls = useRef(new Map<string, { count: number; timeoutId: number }>());
  const checkedRecoverySubmissionIds = useRef(new Set<string>());
  const [cancellingSubmission, setCancellingSubmission] = useState<{ bindingId: string; submissionId: string }>();
  const backgroundQueueDispatches = useRef(new Set<string>());
  const localMessageProjections = useRef(new Map<string, LocalMessageProjection>());
  useEffect(() => () => {
    for (const controller of historyAbortControllers.current.values()) controller.abort();
    historyAbortControllers.current.clear();
    for (const controller of backgroundHydrationPrefetchControllers.current.values()) controller.abort();
    backgroundHydrationPrefetchControllers.current.clear();
    for (const timer of contextRefreshTimers.current.values()) window.clearTimeout(timer);
    contextRefreshTimers.current.clear();
    for (const resource of [
      'conversation-hydration-request',
      'conversation-activity',
    ]) {
      queryClient.removeQueries({ queryKey: sessionQueryKey(host, resource) });
    }
  }, [host, queryClient]);
  useEffect(() => () => {
    if (workspacePathCopyTimer.current !== undefined) window.clearTimeout(workspacePathCopyTimer.current);
  }, []);
  useEffect(() => {
    localStorage.setItem('flowweave:conversation-rail-width', String(conversationRailWidth));
  }, [conversationRailWidth]);
  useEffect(() => {
    const clamp = () => setConversationRailWidth(current => clampConversationRailWidth(current));
    window.addEventListener('resize', clamp);
    return () => window.removeEventListener('resize', clamp);
  }, []);
  const bootstrapTransitionScope = useRef<string | undefined>(undefined);
  const bootstrapPresentationScopes = useRef(new Map<string, string>());
  const pathname = withoutDeploymentBase(window.location.pathname);
  const routeSearch = new URLSearchParams(window.location.search);
  const draftWorkDirectoryId = routeSearch.get('draft_work_directory_id') ?? undefined;
  const scheduleRoute = pathname === '/agent/schedules' || pathname.startsWith('/agent/schedules/conversations/');
  const routeBindingId = host.bindingIdFromPathname(pathname);
  // Refresh respects saved collapse preferences; explicit navigation may expand
  // the target group. Both requests are consumed by completion or manual collapse.
  const previousSidebarRoute = useRef(routeBindingId);
  const automaticSidebarRoute = useRef<string | undefined>(undefined);
  const manualSidebarRoute = useRef<string | undefined>(undefined);
  const [sidebarReveal, setSidebarReveal] = useState<{ bindingId?: string; expandCollapsed: boolean; conversation?: AgentConversation }>({ bindingId: routeBindingId, expandCollapsed: false });
  const [restoredConversationCounts, setRestoredConversationCounts] = useState<Record<string, number>>({});
  const setSidebarRevealBindingId = useCallback((bindingId: string | undefined) => {
    setSidebarReveal({ bindingId, expandCollapsed: true });
  }, []);
  const revealRestoredConversation = useCallback((conversation: AgentConversation) => {
    setSidebarReveal({ bindingId: conversation.id, expandCollapsed: true, conversation });
    if (conversation.pinned) return;
    const groupId = conversation.work_directory_id ?? 'root';
    setRestoredConversationCounts(current => ({ ...current, [groupId]: (current[groupId] ?? 0) + 1 }));
  }, []);
  const markRestoredConversationsVisible = useCallback((groupId: string) => {
    setRestoredConversationCounts(current => {
      if (!current[groupId]) return current;
      const next = { ...current };
      delete next[groupId];
      return next;
    });
  }, []);
  useEffect(() => {
    if (previousSidebarRoute.current === routeBindingId) return;
    previousSidebarRoute.current = routeBindingId;
    const preserveSidebarPosition = manualSidebarRoute.current === routeBindingId;
    manualSidebarRoute.current = undefined;
    setSidebarReveal(preserveSidebarPosition
      ? { bindingId: undefined, expandCollapsed: false }
      : { bindingId: routeBindingId, expandCollapsed: automaticSidebarRoute.current !== routeBindingId });
    automaticSidebarRoute.current = undefined;
  }, [routeBindingId]);
  const pendingSidebarRevealBindingId = sidebarReveal.conversation || sidebarReveal.bindingId === routeBindingId ? sidebarReveal.bindingId : undefined;
  const selectedBindingId = activityPreviewBindingId ?? routeBindingId;
  const conversationPath = useCallback((bindingId: string) => scheduleRoute
    ? `/agent/schedules/conversations/${encodeURIComponent(bindingId)}`
    : host.conversationPath(bindingId), [host, scheduleRoute]);
  useEffect(() => {
    if (scheduleRoute) setAgentWorkspaceView('schedules');
    // A scoped host, such as Personal Assistant, has a different route prefix
    // from the default Agent Workspace. Use its parsed binding identity rather
    // than the global `/agent/conversations` prefix so a retained workbench
    // cannot keep showing the schedules panel after a conversation switch.
    else if (routeBindingId || pathname === host.rootPath) setAgentWorkspaceView('home');
  }, [host.rootPath, pageActive, pathname, routeBindingId, scheduleRoute]);
  // Retained pages intentionally keep the workspace alive while the personal
  // assistant is open. The root route is nevertheless authoritative: it must
  // never render a retained schedule panel before the route-sync effect runs.
  // Personal Assistant embeds this shared workbench but owns its own rail and
  // date-organized conversation surface. Its host must never inherit a
  // schedule, management or settings panel retained by the root workspace.
  // Derive that invariant during render instead of waiting for route-sync.
  const visibleAgentWorkspaceView = host.id === 'personal-assistant'
    ? 'home'
    : !scheduleRoute && pathname === host.rootPath && agentWorkspaceView === 'schedules'
      ? 'home'
      : agentWorkspaceView;
  const homeRouteBeforeInternalNavigation = useRef<string | undefined>(undefined);
  const draftHomeRoute = conversationDraft?.workDirectoryId
    ? `${host.rootPath}?draft_work_directory_id=${encodeURIComponent(conversationDraft.workDirectoryId)}`
    : undefined;
  const rememberHomeRoute = useCallback(() => {
    if (visibleAgentWorkspaceView === 'home') homeRouteBeforeInternalNavigation.current = draftHomeRoute ?? pathname;
  }, [draftHomeRoute, pathname, visibleAgentWorkspaceView]);
  const returnToHome = useCallback(() => {
    if (visibleAgentWorkspaceView === 'home') {
      setConversationRailCollapsed(collapsed => !collapsed);
      return;
    }
    setConversationRailCollapsed(false);
    setAgentWorkspaceView('home');
    onNavigate(homeRouteBeforeInternalNavigation.current ?? host.rootPath);
  }, [host.rootPath, onNavigate, visibleAgentWorkspaceView]);
  const toggleSettings = () => {
    if (agentWorkspaceView === 'settings') {
      setAgentWorkspaceView(viewBeforeSettings.current);
    } else {
      rememberHomeRoute();
      viewBeforeSettings.current = agentWorkspaceView;
      setAgentWorkspaceView('settings');
    }
  };
  const previousComposerScope = useRef<string | undefined>(undefined);
  const pendingUnreadUpdates = useRef(new Map<string, { id: number; unread: boolean; unreadOrigin?: AgentConversation['unread_origin'] }>());
  const nextUnreadUpdateId = useRef(0);
  const [unreadConversationIds, setUnreadConversationIds] = useState<Set<string>>(() => new Set());
  const [immediateFinalReplyPreview, setImmediateFinalReplyPreview] = useState<{
    bindingId: string;
    event: OpenHandsConversationEvent;
    selectedAt: number;
  }>();
  const trustedHydrations = useRef(new Map<string, TrustedHydration>());
  const backgroundHydrationPrefetches = useRef(new Map<string, Promise<AgentConversationHydration>>());
  const invalidateTrustedHydration = useCallback((workspaceId: string, bindingId: string) => {
    // Keep the immutable events for merging; only their authority as the
    // current terminal snapshot has expired.
    const key = sessionQueryKey(host, 'conversation-trusted-hydration', workspaceId, bindingId);
    const current = trustedHydrations.current.get(bindingId) ?? queryClient.getQueryData<TrustedHydration>(key);
    if (!current || current.needsRefresh) return;
    const stale = { ...current, needsRefresh: true };
    trustedHydrations.current.set(bindingId, stale);
    queryClient.setQueryData(key, stale);
  }, [host, queryClient]);
  const [backgroundHydrationPrefetchCandidates, setBackgroundHydrationPrefetchCandidates] = useState<string[]>([]);
  const [backgroundHydrationPrefetchRevision, setBackgroundHydrationPrefetchRevision] = useState(0);
  const backgroundHydrationPrefetchControllers = useRef(new Map<string, AbortController>());
  const previousRunningConversationIds = useRef<Set<string>>(new Set());
  const pendingPinnedUpdates = useRef(new Map<string, { id: number; pinned: boolean }>());
  const nextPinnedUpdateId = useRef(0);
  // A FlowRun may briefly report a recoverable 409 while its Attempt and
  // Runtime records are being published.  Do not leave the node workbench
  // permanently stuck on the first transient response.
  const workspaceQuery = useQuery({
    queryKey: sessionQueryKey(host, 'default-host'),
    queryFn: ({ signal }) => api.defaultHost(signal),
    retry: (count, error) => !(error instanceof ApiError && error.status < 500 && error.status !== 409) && count < 3,
    retryDelay: attempt => Math.min(1000 * 2 ** attempt, 5000),
    refetchOnWindowFocus: true,
  });
  const workspace = workspaceQuery.data;
  const workspaceSessionConfigurationQuery = useQuery({
    queryKey: sessionQueryKey(host, 'session-configuration', workspace?.id, workspaceSessionConfigurationScope ?? 'root'),
    queryFn: () => agentWorkspaceApi.agentWorkspaceSessionConfiguration(
      workspace!.id,
      workspaceSessionConfigurationScope ?? undefined,
    ),
    enabled: host.id === 'agent-workspace' && Boolean(workspace) && workspaceSessionConfigurationScope !== undefined,
    staleTime: 30_000,
  });
  // The HTTP mutation can outlive this workbench when a top-level tab opens.
  // Keep only the browser's submitted-bubble identities in Query memory so its
  // ACK updates the same projection observed by a newly mounted workbench.
  const projectionIdentity = getAgentSessionCacheIdentity();
  const localProjectionQueryKey = useMemo(
    () => sessionQueryKey(host, 'local-message-projections', projectionIdentity, workspace?.id),
    [host, projectionIdentity, workspace?.id],
  );
  const localProjectionQuery = useQuery<Map<string, LocalMessageProjection>>({
    queryKey: localProjectionQueryKey,
    enabled: false,
    initialData: () => new Map(),
    staleTime: Infinity,
    gcTime: TERMINAL_CONVERSATION_CACHE_TTL_MS,
  });
  localMessageProjections.current = localProjectionQuery.data!;
  const updateLocalMessageProjections = useCallback((update: (current: Map<string, LocalMessageProjection>) => void) => {
    // A late ACK after logout must not recreate another user's presentation.
    if (getAgentSessionCacheIdentity() !== projectionIdentity) return;
    queryClient.setQueryData<Map<string, LocalMessageProjection>>(localProjectionQueryKey, current => {
      const next = new Map(current);
      update(next);
      localMessageProjections.current = next;
      return next;
    });
    setLocalMessageProjectionRevision(current => current + 1);
  }, [localProjectionQueryKey, projectionIdentity, queryClient]);
  useEffect(() => () => {
    if (getAgentSessionCacheIdentity() !== projectionIdentity) return;
    queryClient.setQueryData<Map<string, LocalMessageProjection>>(localProjectionQueryKey, current => (
      current ? new Map([...current].filter(([, projection]) => !projection.formalEventObserved)) : undefined
    ));
  }, [localProjectionQueryKey, projectionIdentity, queryClient]);
  const conversationSearchSupported = Boolean(api.startConversationSearch && api.conversationSearch);
  conversationSearchOwner.current = `${projectionIdentity}:${host.id}:${workspace?.id ?? ''}`;
  const conversationSearchQuery = useQuery<AgentConversationSearch>({
    queryKey: sessionQueryKey(host, 'conversation-search', workspace?.id, conversationSearchId, conversationSearchCursor),
    queryFn: () => api.conversationSearch!(workspace!.id, conversationSearchId!, conversationSearchCursor),
    enabled: Boolean(workspace && conversationSearchId && api.conversationSearch),
    // Running search polls metadata only; its native hit identities are read
    // after completion in bounded pages below.
    refetchInterval: query => {
      const state = query.state.data?.state;
      return conversationSearchCursor === undefined && (state === 'PENDING' || state === 'RUNNING') ? 1_000 : false;
    },
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
    // Keep the visible results page while an explicit cursor fetches the next
    // page, so loading more never clears the existing search result list.
    placeholderData: previous => previous,
  });
  useEffect(() => {
    const page = conversationSearchQuery.data;
    if (!page || conversationSearchCursor !== undefined) return;
    setConversationSearchHits(page.hits ?? []);
  }, [conversationSearchCursor, conversationSearchQuery.data]);
  useEffect(() => {
    const page = conversationSearchQuery.data;
    if (!page || conversationSearchCursor === undefined) return;
    setConversationSearchHits(current => {
      const seen = new Set(current.map(hit => `${hit.binding_id}:${hit.event_id}`));
      return [...current, ...(page.hits ?? []).filter(hit => !seen.has(`${hit.binding_id}:${hit.event_id}`))];
    });
  }, [conversationSearchCursor, conversationSearchQuery.data]);
  const draftRecoveryStorageKey = workspace && conversationDraft
    ? conversationDraftStorageKey(host.id, workspace.id, conversationDraft.workDirectoryId)
    : undefined;
  const runtimeQuery = useQuery({ queryKey: sessionQueryKey(host, 'runtime', workspace?.id), queryFn: () => api.runtime(workspace!.id), enabled: Boolean(workspace), refetchInterval: query => query.state.data?.state === 'RECOVERING' ? 5000 : false });
  const workDirectoriesQuery = useQuery({ queryKey: sessionQueryKey(host, 'work-directories', workspace?.id), queryFn: () => api.workDirectories(workspace!.id), enabled: Boolean(workspace && features.workDirectories) });
  const sidebarUserId = getAgentSessionCacheIdentity();
  const childReadKey = useMemo(() => sessionQueryKey(host, 'child-read', workspace?.id, sidebarUserId), [host, sidebarUserId, workspace?.id]);
  const { mutateAsync: acknowledgeChild } = useMutation({
    mutationKey: childReadKey,
    mutationFn: async ({ parentId, childId }: { parentId: string; childId: string }) => {
      if (!workspace) return;
      const childrenKey = childConversationsQueryKey(host, workspace.id, parentId, sidebarUserId);
      const activityKey = sessionQueryKey(host, 'conversation-activity', workspace.id);
      const value = await agentWorkspaceApi.setAgentChildUnread(parentId, childId, false);
      if (getAgentSessionCacheIdentity() !== sidebarUserId) return;
      await Promise.all([
        queryClient.cancelQueries({ queryKey: childrenKey, exact: true }),
        queryClient.cancelQueries({ queryKey: activityKey }),
      ]);
      queryClient.setQueryData<AgentChildConversation[]>(childrenKey, current => current?.map(child => child.id === childId
        ? { ...child, ...value, final_reply_preview: null } : child));
      void queryClient.invalidateQueries({ queryKey: activityKey });
    },
  });
  const pendingChildReadIds = useMutationState({
    filters: { mutationKey: childReadKey, exact: true, status: 'pending' },
    select: mutation => (mutation.state.variables as { childId: string }).childId,
  });
  const readingChildren = useMemo(() => new Set(pendingChildReadIds), [pendingChildReadIds]);
  const readChild = useCallback(async (parentId: string, childId: string) => {
    if (queryClient.isMutating({ mutationKey: childReadKey, exact: true,
      predicate: mutation => (mutation.state.variables as { childId: string } | undefined)?.childId === childId,
    })) return;
    await acknowledgeChild({ parentId, childId });
  }, [acknowledgeChild, childReadKey, queryClient]);
  const pinnedOrderStorageKey = workspace && sidebarUserId
    ? `flowweave:pinned-conversation-order:v1:${encodeURIComponent(sidebarUserId)}:${encodeURIComponent(host.id)}:${encodeURIComponent(workspace.id)}`
    : undefined;
  const pinnedOrder = useMemo(() => pinnedOrderState.key === pinnedOrderStorageKey
    ? pinnedOrderState.ids
    : readPinnedConversationOrder(pinnedOrderStorageKey), [pinnedOrderState, pinnedOrderStorageKey]);
  const persistPinnedOrder = useCallback((ids: string[]) => {
    setPinnedOrderState({ key: pinnedOrderStorageKey, ids });
    if (!pinnedOrderStorageKey) return;
    try { localStorage.setItem(pinnedOrderStorageKey, JSON.stringify(ids)); } catch { /* browser preference only */ }
  }, [pinnedOrderStorageKey]);
  const sidebarCollapseStorageKey = workspace && sidebarUserId
    ? `flowweave:sidebar-collapse:v1:${encodeURIComponent(sidebarUserId)}:${encodeURIComponent(host.id)}:${encodeURIComponent(workspace.id)}`
    : undefined;
  const sidebarCollapse = useMemo(() => sidebarCollapseState.key === sidebarCollapseStorageKey
    ? sidebarCollapseState.value
    : readSidebarCollapsePreferences(sidebarCollapseStorageKey), [sidebarCollapseState, sidebarCollapseStorageKey]);
  const collapsedConversationGroups = useMemo(() => new Set(sidebarCollapse.groups), [sidebarCollapse.groups]);
  const pinnedConversationsCollapsed = sidebarCollapse.pinned;
  const updateSidebarCollapse = useCallback((update: (current: SidebarCollapsePreferences) => SidebarCollapsePreferences) => {
    setSidebarCollapseState(current => ({
      key: sidebarCollapseStorageKey,
      value: update(current.key === sidebarCollapseStorageKey ? current.value : readSidebarCollapsePreferences(sidebarCollapseStorageKey)),
    }));
  }, [sidebarCollapseStorageKey]);
  const setPinnedConversationsCollapsed = useCallback((pinned: boolean) => {
    updateSidebarCollapse(current => ({ ...current, pinned }));
  }, [updateSidebarCollapse]);
  useEffect(() => {
    // Only write changes made in this scope, never a previous host/user's state
    // or the default state while the authorized workspace is still loading.
    if (!sidebarCollapseStorageKey || sidebarCollapseState.key !== sidebarCollapseStorageKey) return;
    try { localStorage.setItem(sidebarCollapseStorageKey, JSON.stringify(sidebarCollapseState.value)); } catch { /* browser preference only */ }
  }, [sidebarCollapseState, sidebarCollapseStorageKey]);
  const sidebarScrollStorageKey = workspace ? `flowweave:sidebar-scroll:${host.id}:${workspace.id}` : undefined;
  const sidebarListRef = useRef<HTMLDivElement>(null);
  const sidebarScrollbarTimer = useRef<number | undefined>(undefined);
  const showSidebarScrollbar = (element: HTMLDivElement) => {
    element.classList.add('scrollbar-visible');
    if (sidebarScrollbarTimer.current !== undefined) window.clearTimeout(sidebarScrollbarTimer.current);
    sidebarScrollbarTimer.current = window.setTimeout(() => {
      element.classList.remove('scrollbar-visible');
      sidebarScrollbarTimer.current = undefined;
    }, 1000);
  };
  useEffect(() => () => {
    if (sidebarScrollbarTimer.current !== undefined) window.clearTimeout(sidebarScrollbarTimer.current);
  }, []);
  const pendingWorkspaceGroupAnchor = useRef<{ groupId: string; top: number } | undefined>(undefined);
  const workspaceGroupAnchorSpacer = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!sidebarScrollStorageKey) {
      workspaceSidebarScrollTop.current = undefined;
      workspaceSidebarScrollTopBeforeActivity.current = undefined;
      restoringWorkspaceSidebarScrollTop.current = undefined;
      pendingWorkspaceGroupAnchor.current = undefined;
      setSidebarScrollTop(undefined);
      return;
    }
    try {
      const stored = Number(sessionStorage.getItem(sidebarScrollStorageKey));
      const scrollTop = Number.isFinite(stored) && stored > 0 ? stored : undefined;
      workspaceSidebarScrollTop.current = scrollTop;
      setSidebarScrollTop(scrollTop);
    } catch {
      workspaceSidebarScrollTop.current = undefined;
      workspaceSidebarScrollTopBeforeActivity.current = undefined;
      restoringWorkspaceSidebarScrollTop.current = undefined;
      setSidebarScrollTop(undefined);
    }
  }, [sidebarScrollStorageKey]);
  const workDirectoryOrderStorageKey = workspace ? `flowweave:work-directory-order:${host.id}:${workspace.id}` : undefined;
  useEffect(() => {
    if (!workDirectoryOrderStorageKey) {
      setWorkDirectoryOrder([]);
      return;
    }
    try {
      const parsed = JSON.parse(localStorage.getItem(workDirectoryOrderStorageKey) ?? '[]');
      setWorkDirectoryOrder(Array.isArray(parsed) && parsed.every(value => typeof value === 'string') ? parsed : []);
    } catch {
      setWorkDirectoryOrder([]);
    }
  }, [workDirectoryOrderStorageKey]);
  const workDirectories = useMemo(() => {
    const items = (workDirectoriesQuery.data?.items ?? []).filter(item => (
      !archivedDirectoryIds.has(item.id) && (scopeWorkDirectoryId === undefined || item.id === scopeWorkDirectoryId)
    ));
    const byId = new Map(items.map(item => [item.id, item]));
    const ordered = workDirectoryOrder.flatMap(id => {
      const item = byId.get(id);
      return item ? [item] : [];
    });
    const known = new Set(ordered.map(item => item.id));
    return [...ordered, ...items.filter(item => !known.has(item.id))];
  }, [archivedDirectoryIds, scopeWorkDirectoryId, workDirectoriesQuery.data?.items, workDirectoryOrder]);
  const persistWorkDirectoryOrder = useCallback((orderedIds: string[]) => {
    setWorkDirectoryOrder(orderedIds);
    if (!workDirectoryOrderStorageKey) return;
    try { localStorage.setItem(workDirectoryOrderStorageKey, JSON.stringify(orderedIds)); } catch { /* browser preference only */ }
  }, [workDirectoryOrderStorageKey]);
  const conversationScopes = useMemo(() => scopeWorkDirectoryId
    ? [{ key: scopeWorkDirectoryId, workDirectoryId: scopeWorkDirectoryId }]
    : [
      { key: '__root__', workDirectoryId: undefined as string | undefined },
      ...(features.workDirectories ? workDirectories.map(directory => ({ key: directory.id, workDirectoryId: directory.id })) : []),
    ],
  [features.workDirectories, scopeWorkDirectoryId, workDirectories]);
  const initialConversationQueries = useQueries({
    queries: conversationScopes.map(scope => ({
      queryKey: sessionQueryKey(host, 'conversations', workspace?.id, scope.key),
      queryFn: () => api.conversations(workspace!.id, undefined, 3, scope.workDirectoryId),
      enabled: Boolean(workspace),
      staleTime: Infinity,
      refetchOnWindowFocus: false,
      refetchInterval: (query: { state: { data?: AgentConversationPage } }) => pageVisible && query.state.data?.items.some(item => item.title_state === 'PENDING') ? 1_000 : false,
      retry: false,
    })),
  });
  const [conversationPagesByScope, setConversationPagesByScope] = useState<ConversationPagesByScope>({});
  const [loadingConversationScope, setLoadingConversationScope] = useState<string>();
  useEffect(() => {
    setConversationPagesByScope({});
    setLoadingConversationScope(undefined);
    reconciledMissingConversationIds.current.clear();
    setConfirmedMissingConversationIds(new Set());
  }, [workspace?.id]);
  useEffect(() => {
    setConversationPagesByScope(current => {
      let changed = false;
      const next = { ...current };
      for (let index = 0; index < conversationScopes.length; index += 1) {
        const scope = conversationScopes[index];
        const page = initialConversationQueries[index]?.data;
        if (!page) continue;
        const existing = next[scope.key];
        if (!existing) {
          next[scope.key] = page;
          changed = true;
          continue;
        }
        const existingById = new Map(existing.items.map(item => [item.id, item]));
        const refreshedIds = new Set(page.items.map(item => item.id));
        const refreshedItems = [
          ...page.items.map(item => {
            const previous = existingById.get(item.id);
            if (!previous) return item;
            const merged = { ...previous, ...item };
            return JSON.stringify(previous) === JSON.stringify(merged) ? previous : merged;
          }),
          ...existing.items.filter(item => !refreshedIds.has(item.id)),
        ];
        if (
          refreshedItems.length !== existing.items.length
          || refreshedItems.some((item, index) => item !== existing.items[index])
        ) {
          // `existing.next_cursor` is the tail of the cursor chain after every
          // page the user has already revealed. The initial query only refreshes
          // the first page; replacing that tail with its first-page cursor would
          // request an already-rendered page again on the next “展开显示”.
          next[scope.key] = { ...existing, items: refreshedItems };
          changed = true;
        }
      }
      return changed ? next : current;
    });
  }, [conversationScopes, initialConversationQueries]);
  const loadMoreConversations = useCallback(async (scopeKey: string) => {
    if (!workspace || loadingConversationScope) return;
    const page = conversationPagesByScope[scopeKey];
    const scope = conversationScopes.find(candidate => candidate.key === scopeKey);
    if (!page?.next_cursor || !scope) return;
    setLoadingConversationScope(scopeKey);
    try {
      const nextPage = await api.conversations(workspace.id, page.next_cursor, 3, scope.workDirectoryId);
      setConversationPagesByScope(current => {
        const existing = current[scopeKey];
        if (!existing) return current;
        const known = new Set(existing.items.map(item => item.id));
        return {
          ...current,
          [scopeKey]: {
            ...nextPage,
            items: [...existing.items, ...nextPage.items.filter(item => !known.has(item.id))],
          },
        };
      });
    } finally {
      setLoadingConversationScope(current => current === scopeKey ? undefined : current);
    }
  }, [api, conversationPagesByScope, conversationScopes, loadingConversationScope, workspace]);
  useEffect(() => {
    if (loadingConversationScope) return;
    for (const scope of conversationScopes) {
      const page = conversationPagesByScope[scope.key];
      if (!page?.next_cursor) continue;
      const unpinnedCount = page.items.filter(
        item => !(pendingPinnedUpdates.current.get(item.id)?.pinned ?? item.pinned),
      ).length;
      if (unpinnedCount < 3) {
        void loadMoreConversations(scope.key);
        return;
      }
    }
  }, [conversationPagesByScope, conversationScopes, loadMoreConversations, loadingConversationScope]);
  const pinnedConversationsQueryKey = sessionQueryKey(host, 'pinned-conversations', workspace?.id);
  const pinnedConversationsQuery = useQuery({
    queryKey: pinnedConversationsQueryKey,
    queryFn: () => api.pinnedConversations!(workspace!.id),
    enabled: Boolean(workspace && api.pinnedConversations && scopeWorkDirectoryId === undefined),
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    retry: false,
  });

  const activityScope = JSON.stringify([sidebarUserId, host.id, workspace?.id, runtimeQuery.data?.state, runtimeQuery.data?.updated_at]);
  const lastSuccessfulActivity = useRef<{ scope: string; data: AgentConversationActivity; updatedAt: number } | undefined>(undefined);
  const conversationActivityQuery = useQuery({
    // A sidebar preview is not a formal route entry. Only the route binding may
    // suppress the server-owned "completed in background" unread transition.
    queryKey: sessionQueryKey(host, 'conversation-activity', workspace?.id, activityScope, routeBindingId, focusedChild?.parentId === routeBindingId ? focusedChild?.childId : undefined),
    queryFn: () => api.conversationActivity(workspace!.id, routeBindingId, focusedChild?.parentId === routeBindingId ? focusedChild?.childId : undefined),
    // Activity is a workspace-wide native catalog read. It must not poll at a
    // rate that competes with the selected conversation's event recovery.
    enabled: Boolean(workspace && pageVisible),
    refetchOnWindowFocus: false,
    refetchInterval: pageVisible ? 15_000 : false,
    placeholderData: () => lastSuccessfulActivity.current?.scope === activityScope ? lastSuccessfulActivity.current.data : undefined,
    retry: (count, error) => error instanceof ApiError && [0, 502, 503, 504].includes(error.status) && count < 2,
    retryDelay: count => (count + 1) * 1_000,
  });
  useEffect(() => {
    if (conversationActivityQuery.isSuccess && !conversationActivityQuery.isPlaceholderData && conversationActivityQuery.data) {
      if (lastSuccessfulActivity.current?.scope !== activityScope
        || lastSuccessfulActivity.current.updatedAt <= conversationActivityQuery.dataUpdatedAt) {
        lastSuccessfulActivity.current = { scope: activityScope, data: conversationActivityQuery.data, updatedAt: conversationActivityQuery.dataUpdatedAt };
      }
    } else if (conversationActivityQuery.isError && !(conversationActivityQuery.error instanceof ApiError
      && [0, 502, 503, 504].includes(conversationActivityQuery.error.status))) {
      lastSuccessfulActivity.current = undefined;
    }
  }, [activityScope, conversationActivityQuery.data, conversationActivityQuery.dataUpdatedAt, conversationActivityQuery.error, conversationActivityQuery.isError, conversationActivityQuery.isPlaceholderData, conversationActivityQuery.isSuccess]);
  // placeholderData disappears when a new route's first request fails. Retain
  // the last successful display snapshot only within this user/host/Runtime
  // scope. Controls and queue delivery must still require a fresh response.
  const activityFailureIsTransient = conversationActivityQuery.error instanceof ApiError
    && [0, 502, 503, 504].includes(conversationActivityQuery.error.status);
  const retainedActivity = lastSuccessfulActivity.current?.scope === activityScope ? lastSuccessfulActivity.current.data : undefined;
  const activitySnapshot = conversationActivityQuery.isError
    ? activityFailureIsTransient ? retainedActivity : undefined
    : retainedActivity && conversationActivityQuery.dataUpdatedAt < lastSuccessfulActivity.current!.updatedAt
      ? retainedActivity
      : conversationActivityQuery.data ?? retainedActivity;
  const childActivityByParent = useMemo(() => {
    const parents = new Map<string, AgentChildActivity[]>();
    for (const child of activitySnapshot?.child_activity ?? []) {
      const children = parents.get(child.parent_binding_id);
      if (children) children.push(child);
      else parents.set(child.parent_binding_id, [child]);
    }
    return parents;
  }, [activitySnapshot?.child_activity]);
  const childActivityUpdatedAt = retainedActivity && activitySnapshot === retainedActivity
    ? lastSuccessfulActivity.current!.updatedAt : conversationActivityQuery.dataUpdatedAt;
  const runningConversationIds = useMemo(
    () => new Set(activitySnapshot?.running_binding_ids ?? []),
    [activitySnapshot],
  );
  useEffect(() => {
    if (!conversationActivityQuery.isSuccess || !conversationActivityQuery.data || conversationActivityQuery.isPlaceholderData
      || activitySnapshot !== conversationActivityQuery.data) return;
    const previous = previousRunningConversationIds.current;
    const completedInBackground = [...previous].filter(
      bindingId => !runningConversationIds.has(bindingId) && bindingId !== routeBindingId,
    );
    previousRunningConversationIds.current = runningConversationIds;
    if (!workspace) return;
    const activityById = new Map((conversationActivityQuery.data.conversations ?? []).map(item => [item.id, item]));
    // Completion can become visible after the catalog has already stopped
    // reporting running. Its formal reply identity still invalidates an older
    // terminal snapshot, even if this tab missed the running transition.
    for (const item of activityById.values()) {
      const completionId = item.unread && item.unread_origin === 'MANUAL'
        ? item.final_reply_preview?.event_id
        : undefined;
      if (!completionId || conversationIsRunning(item.execution_status)) continue;
      const cached = queryClient.getQueryData<OpenHandsConversationEventBatch>(
        sessionQueryKey(host, 'conversation-events', workspace.id, item.id),
      );
      if (!cached?.events.some(event => event.id === completionId && isOpenHandsAgentReply(event))) {
        invalidateTrustedHydration(workspace.id, item.id);
      }
    }
    if (!completedInBackground.length) return;
    const completedUnread = completedInBackground.filter(bindingId => {
      const item = activityById.get(bindingId);
      return item?.unread === true && item.unread_origin === 'MANUAL'
        && Boolean(item.final_reply_preview)
        && ['idle', 'finished', 'completed', 'stopped'].includes(item.execution_status?.trim().toLowerCase() ?? '');
    });
    if (completedUnread.length) {
      setBackgroundHydrationPrefetchCandidates(current => [...new Set([...current, ...completedUnread])]);
    }
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', workspace.id) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspace.id) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'pinned-conversations', workspace.id) });
  }, [activitySnapshot, conversationActivityQuery.data, conversationActivityQuery.isPlaceholderData, conversationActivityQuery.isSuccess, host, invalidateTrustedHydration, queryClient, routeBindingId, runningConversationIds, workspace]);
  const condensingConversationIds = useMemo(
    () => new Set(activitySnapshot?.condensing_binding_ids ?? []),
    [activitySnapshot],
  );
  const condensationTasks = useMemo(
    () => new Map((activitySnapshot?.condensation_tasks ?? []).map(task => [task.binding_id, task])),
    [activitySnapshot],
  );
  const possiblyStuckConversationIds = useMemo(
    () => new Set(activitySnapshot?.possibly_stuck_binding_ids ?? []),
    [activitySnapshot],
  );
  const dismissedQuestionSnapshot = useDismissedQuestionIds();
  const waitingUserInputConversationIds = useMemo(() => {
    const actions = activitySnapshot?.waiting_user_input_actions;
    const ids = activitySnapshot?.waiting_user_input_binding_ids ?? [];
    return new Set(ids.filter(id => !actions?.[id] || !dismissedQuestionSnapshot.includes(actions[id]!)));
  }, [activitySnapshot, dismissedQuestionSnapshot]);
  const failedConversationIds = useMemo(
    () => new Set(activitySnapshot?.failed_binding_ids ?? []),
    [activitySnapshot],
  );
  const providersQuery = useQuery({ queryKey: ['model-providers'], queryFn: api.providers, enabled: Boolean(workspace && features.modelSelection) });
  const capabilityCatalogQuery = useQuery({ queryKey: sessionQueryKey(host, 'capability-catalog'), queryFn: api.capabilities, enabled: Boolean(workspace && features.capabilities) });
  const familyDeletionScope = JSON.stringify([sidebarUserId, host.id, workspace?.id]);
  const forkCreationScope = useRef(familyDeletionScope);
  forkCreationScope.current = familyDeletionScope;
  const visibleForkCreations = useMemo(
    () => forkCreations.filter(item => item.request.scope === familyDeletionScope),
    [familyDeletionScope, forkCreations],
  );
  useLayoutEffect(() => {
    const key = pendingForkRevealKey.current;
    if (!key || sidebarListMode !== 'workspaces' || conversationRailCollapsed) return;
    const row = sidebarListRef.current?.querySelector<HTMLElement>(`[data-fork-request-id="${CSS.escape(key)}"]`);
    if (!row || row.closest('[hidden]')) return;
    row.scrollIntoView({ block: 'nearest' });
    pendingForkRevealKey.current = undefined;
  }, [collapsedConversationGroups, conversationRailCollapsed, sidebarListMode, visibleForkCreations]);
  const [familyDeletionsByScope, setFamilyDeletionsByScope] = useState<Record<string, Record<string, AgentConversation>>>({});
  const familyDeletions = useMemo(() => familyDeletionsByScope[familyDeletionScope] ?? {}, [familyDeletionScope, familyDeletionsByScope]);
  const setFamilyDeletions = useCallback((change: (current: Record<string, AgentConversation>) => Record<string, AgentConversation>) => {
    setFamilyDeletionsByScope(scopes => {
      const prior = scopes[familyDeletionScope] ?? {};
      const next = change(prior);
      return next === prior ? scopes : { ...scopes, [familyDeletionScope]: next };
    });
  }, [familyDeletionScope]);
  const listedConversations = useMemo(() => {
    const uniqueConversations = new Map<string, AgentConversation>();
    for (const item of Object.values(conversationPagesByScope).flatMap(page => page.items)) {
      if (!optimisticallyRemovedConversationIds.has(item.id) && !archivedDirectoryIds.has(item.work_directory_id ?? '')) uniqueConversations.set(item.id, item);
    }
    const serverOrder = [...uniqueConversations.values()]
      .sort(
      (left, right) => (Number(right.sort_key) || Date.parse(right.created_at))
        - (Number(left.sort_key) || Date.parse(left.created_at))
        || right.id.localeCompare(left.id),
      );
    const groups = new Map<string, AgentConversation[]>();
    for (const item of serverOrder) {
      const scope = conversationScopeKey(item);
      const group = groups.get(scope);
      if (group) group.push(item);
      else groups.set(scope, [item]);
    }
    return [...groups.values()].flatMap(group => {
      const local = conversationOrder[conversationScopeKey(group[0])];
      if (!local) return group;
      const groupById = new Map(group.map(item => [item.id, item]));
      const locallyOrdered = local.flatMap(id => {
        const item = groupById.get(id);
        return item ? [item] : [];
      });
      const locallyOrderedIds = new Set(locallyOrdered.map(item => item.id));
      let localIndex = 0;
      return group.map(item => locallyOrderedIds.has(item.id) ? locallyOrdered[localIndex++] : item);
    });
  }, [archivedDirectoryIds, conversationOrder, conversationPagesByScope, optimisticallyRemovedConversationIds]);
  useEffect(() => {
    const deleting = [...listedConversations, ...(activitySnapshot?.conversations ?? [])].filter(item => item.lifecycle === 'DELETE_PENDING' && !optimisticallyRemovedConversationIds.has(item.id));
    if (!deleting.length) return;
    setFamilyDeletions(current => {
      const next = { ...current };
      let changed = false;
      for (const item of deleting) if (!next[item.id]) { next[item.id] = item; changed = true; }
      return changed ? next : current;
    });
  }, [activitySnapshot?.conversations, listedConversations, optimisticallyRemovedConversationIds, setFamilyDeletions]);
  const deletingBindings = Object.values(familyDeletions);
  const deletionReads = useQueries({ queries: deletingBindings.map(item => ({
    queryKey: sessionQueryKey(host, 'conversation', workspace?.id, item.id),
    queryFn: () => api.conversation(workspace!.id, item.id),
    enabled: Boolean(workspace && pageVisible), refetchInterval: 2_000, refetchOnWindowFocus: true, retry: false,
  })) });
  useEffect(() => {
    deletionReads.forEach((result, index) => {
      const bindingId = deletingBindings[index].id;
      if (isMissingConversationError(result.error)) {
        setFamilyDeletions(current => { const next = { ...current }; delete next[bindingId]; return next; });
        reconcileMissingConversationRef.current?.(bindingId);
      } else if (result.data?.lifecycle === 'DELETE_PENDING') {
        const value = result.data;
        setFamilyDeletions(current => JSON.stringify(current[bindingId]) === JSON.stringify(value) ? current : { ...current, [bindingId]: value });
      }
    });
  }, [deletingBindings, deletionReads, setFamilyDeletions]);
  const conversations = useMemo(() => {
    // Keep the confirmed fork visible while a stale first page catches up.
    // Pending UI records never enter the server conversation projection.
    const values = new Map(visibleForkCreations.flatMap(item => item.result
      && !optimisticallyRemovedConversationIds.has(item.result.id)
      && !archivedDirectoryIds.has(item.result.work_directory_id ?? '')
      ? [[item.result.id, item.result] as const] : []));
    for (const item of listedConversations) values.set(item.id, item);
    for (const item of Object.values(familyDeletions)) {
      if (!optimisticallyRemovedConversationIds.has(item.id)) values.set(item.id, item);
    }
    return [...values.values()];
  }, [archivedDirectoryIds, familyDeletions, listedConversations, optimisticallyRemovedConversationIds, visibleForkCreations]);
  useEffect(() => {
    const listedIds = new Set(listedConversations.map(item => item.id));
    setForkCreations(current => {
      const next = current.filter(item => item.request.scope !== familyDeletionScope || !item.result || !listedIds.has(item.result.id));
      return next.length === current.length ? current : next;
    });
  }, [familyDeletionScope, listedConversations]);
  const conversationsById = useMemo(
    () => new Map(conversations.map(item => [item.id, item])),
    [conversations],
  );
  useLayoutEffect(() => {
    const sidebar = sidebarListRef.current;
    const anchor = pendingWorkspaceGroupAnchor.current;
    if (!sidebar || !anchor) return;
    pendingWorkspaceGroupAnchor.current = undefined;
    const group = sidebar.querySelector<HTMLElement>(`[data-workspace-group-id="${CSS.escape(anchor.groupId)}"]`);
    if (!group) return;
    // Keep the clicked header in place even if collapsing leaves too little
    // content below it for the previous scroll offset. Release this space as
    // the user scrolls upward or another group is toggled.
    const spacer = workspaceGroupAnchorSpacer.current;
    if (spacer) spacer.style.height = '0px';
    const delta = group.getBoundingClientRect().top - anchor.top;
    const target = Math.max(0, sidebar.scrollTop + delta);
    const extra = Math.max(0, target - (sidebar.scrollHeight - sidebar.clientHeight));
    if (spacer) spacer.style.height = `${extra}px`;
    workspaceSidebarScrollTop.current = target;
    workspaceSidebarScrollTopBeforeActivity.current = undefined;
    if (sidebar.scrollTop !== target) {
      restoringWorkspaceSidebarScrollTop.current = target;
      sidebar.scrollTop = target;
    }
  }, [collapsedConversationGroups]);
  useLayoutEffect(() => {
    const sidebar = sidebarListRef.current;
    const scrollTop = workspaceSidebarScrollTopBeforeActivity.current ?? workspaceSidebarScrollTop.current;
    if (!sidebar || sidebarListMode !== 'workspaces' || scrollTop === undefined) return;
    const target = Math.min(sidebar.scrollHeight - sidebar.clientHeight, scrollTop);
    if (sidebar.scrollTop !== target) {
      restoringWorkspaceSidebarScrollTop.current = target;
      sidebar.scrollTop = target;
    }
  }, [conversations, sidebarListMode, sidebarScrollTop]);
  const completeSidebarReveal = useCallback(() => {
    const sidebar = sidebarListRef.current;
    if (scheduleRoute || sidebarListMode !== 'workspaces' || !pendingSidebarRevealBindingId || !sidebar || pendingWorkspaceGroupAnchor.current) return;
    const row = sidebar.querySelector<HTMLElement>(`[data-conversation-binding-id="${CSS.escape(pendingSidebarRevealBindingId)}"]`);
    if (!row || row.closest('[hidden]')) return;
    row.scrollIntoView({ block: 'center' });
    if (sidebarReveal.conversation && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      row.animate([{ boxShadow: 'inset 0 0 0 2px #83aa92' }, { boxShadow: 'inset 0 0 0 2px transparent' }], { duration: 1600 });
    }
    workspaceSidebarScrollTop.current = sidebar.scrollTop;
    setSidebarReveal(current => current.bindingId === pendingSidebarRevealBindingId ? { bindingId: undefined, expandCollapsed: false } : current);
  }, [pendingSidebarRevealBindingId, scheduleRoute, sidebarListMode, sidebarReveal.conversation]);
  useLayoutEffect(() => {
    completeSidebarReveal();
  }, [collapsedConversationGroups, completeSidebarReveal, conversationPagesByScope, pinnedConversationsCollapsed]);
  const pinnedConversations = useMemo(() => {
    const paged = [...conversationsById.values()].filter(item => pendingPinnedUpdates.current.get(item.id)?.pinned ?? item.pinned);
    const items = (scopeWorkDirectoryId === undefined && api.pinnedConversations ? pinnedConversationsQuery.data ?? paged : paged)
      .filter(item => !optimisticallyRemovedConversationIds.has(item.id) && !archivedDirectoryIds.has(item.work_directory_id ?? '')).map(item => familyDeletions[item.id] ?? item);
    const byId = new Map(items.map(item => [item.id, item]));
    const orderedIds = new Set(pinnedOrder);
    return [
      ...pinnedOrder.flatMap(id => byId.has(id) ? [byId.get(id)!] : []),
      ...items.filter(item => !orderedIds.has(item.id)),
    ];
  }, [api.pinnedConversations, archivedDirectoryIds, conversationsById, familyDeletions, optimisticallyRemovedConversationIds, pinnedConversationsQuery.data, pinnedOrder, scopeWorkDirectoryId]);
  const unpinnedConversations = conversations.filter(
    item => !(pendingPinnedUpdates.current.get(item.id)?.pinned ?? item.pinned),
  );
  const activityLimitedToCatalog = scopeWorkDirectoryId === undefined && features.workDirectories && Boolean(workDirectoriesQuery.data);
  const activityCatalogDirectoryIds = useMemo(() => new Set(workDirectories.map(item => item.id)), [workDirectories]);
  const activityConversations = useMemo(() => {
    const byId = new Map<string, AgentConversation>();
    for (const item of conversations) byId.set(item.id, item);
    for (const item of activitySnapshot?.conversations ?? []) byId.set(item.id, item);
    for (const item of Object.values(familyDeletions)) byId.set(item.id, item);
    return [...byId.values()]
      .filter(item => !optimisticallyRemovedConversationIds.has(item.id) && !archivedDirectoryIds.has(item.work_directory_id ?? ''))
      .filter(item => scopeWorkDirectoryId === undefined || item.work_directory_id === scopeWorkDirectoryId)
      // Activity lists only this Agent workspace's own sessions; schedule/Case/other-host
      // directories are absent from the work-directory catalog and must not leak in.
      .filter(item => !activityLimitedToCatalog || !item.work_directory_id || activityCatalogDirectoryIds.has(item.work_directory_id))
      .filter(item => !optimisticallyRemovedConversationIds.has(item.id))
      .filter(item => item.lifecycle === 'DELETE_PENDING' || activitySnapshot?.deleting_binding_ids?.includes(item.id) || activitySnapshot?.child_activity_parent_binding_ids?.includes(item.id) || runningConversationIds.has(item.id) || condensingConversationIds.has(item.id) || conversationIsRunning(item.execution_status) || unreadConversationIds.has(item.id) || Boolean(item.unread))
      .sort((left, right) => {
        const leftUpdatedAt = Date.parse(left.updated_at) || Date.parse(left.created_at) || 0;
        const rightUpdatedAt = Date.parse(right.updated_at) || Date.parse(right.created_at) || 0;
        return rightUpdatedAt - leftUpdatedAt || right.id.localeCompare(left.id);
      });
  }, [activityCatalogDirectoryIds, activityLimitedToCatalog, archivedDirectoryIds, activitySnapshot?.conversations, activitySnapshot?.child_activity_parent_binding_ids, activitySnapshot?.deleting_binding_ids, condensingConversationIds, conversations, familyDeletions, optimisticallyRemovedConversationIds, runningConversationIds, scopeWorkDirectoryId, unreadConversationIds]);
  const selectedConversationQuery = useQuery({
    queryKey: sessionQueryKey(host, 'conversation', workspace?.id, selectedBindingId),
    queryFn: () => api.conversation(workspace!.id, selectedBindingId!),
    enabled: Boolean(workspace && selectedBindingId),
    refetchOnWindowFocus: false,
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
  });
  useEffect(() => {
    const error = selectedConversationQuery.error;
    if (selectedBindingId !== routeBindingId || !routeBindingId || !isChildMainRouteError(error)
      || error.details.binding_id !== routeBindingId) return;
    const parentId = error.details.parent_binding_id;
    if (typeof parentId === 'string' && parentId && parentId !== routeBindingId) {
      onNavigate(conversationPath(parentId), true);
    }
  }, [conversationPath, onNavigate, routeBindingId, selectedBindingId, selectedConversationQuery.error]);
  const selected = useMemo(() => {
    // A binding that an authoritative host read confirmed missing must never
    // remain a source for child queries while route navigation settles.
    if (isChildMainRouteError(selectedConversationQuery.error)
      || (selectedBindingId && confirmedMissingConversationIds.has(selectedBindingId))) return undefined;
    return familyDeletions[selectedBindingId ?? ''] ?? selectedConversationQuery.data ?? conversations.find(item => item.id === selectedBindingId);
  }, [confirmedMissingConversationIds, conversations, familyDeletions, selectedBindingId, selectedConversationQuery.data, selectedConversationQuery.error]);
  const familyDeletionPending = selected?.lifecycle === 'DELETE_PENDING';
  useEffect(() => {
    if (selected?.lifecycle === 'DELETE_PENDING') setFamilyDeletions(current => current[selected.id] ? current : { ...current, [selected.id]: selected });
  }, [selected, setFamilyDeletions]);
  const sidebarRevealConversation = sidebarReveal.conversation ?? selected;
  useEffect(() => {
    if (!scheduleRoute && pendingSidebarRevealBindingId && sidebarReveal.expandCollapsed && sidebarRevealConversation?.pinned && pinnedConversationsCollapsed) {
      setPinnedConversationsCollapsed(false);
    }
    if (!scheduleRoute && pendingSidebarRevealBindingId && sidebarReveal.expandCollapsed && sidebarRevealConversation && !sidebarRevealConversation.pinned) {
      const groupId = sidebarRevealConversation.work_directory_id ?? 'root';
      if (collapsedConversationGroups.has(groupId)) updateSidebarCollapse(current => ({ ...current, groups: current.groups.filter(id => id !== groupId) }));
    }
  }, [collapsedConversationGroups, pendingSidebarRevealBindingId, pinnedConversationsCollapsed, scheduleRoute, sidebarRevealConversation, setPinnedConversationsCollapsed, sidebarReveal.expandCollapsed, updateSidebarCollapse]);
  useEffect(() => {
    if (!workspace || !selectedBindingId) return;
    const listedConversation = conversations.find(item => item.id === selectedBindingId);
    if (!listedConversation) return;
    const queryKey = sessionQueryKey(host, 'conversation', workspace.id, selectedBindingId);
    queryClient.setQueryData<AgentConversation>(queryKey, current => {
      if (!current || (
        current.display_title === listedConversation.display_title
        && current.title_state === listedConversation.title_state
        && current.updated_at === listedConversation.updated_at
      )) return current;
      return {
        ...current,
        display_title: listedConversation.display_title,
        title_state: listedConversation.title_state,
        updated_at: listedConversation.updated_at,
      };
    });
  }, [conversations, host, queryClient, selectedBindingId, workspace]);
  useEffect(() => {
    if (scheduleRoute || !pendingSidebarRevealBindingId || !sidebarRevealConversation || sidebarRevealConversation.pinned) return;
    if (!sidebarReveal.expandCollapsed && collapsedConversationGroups.has(sidebarRevealConversation.work_directory_id ?? 'root')) return;
    const scopeKey = sidebarRevealConversation.work_directory_id ?? '__root__';
    const page = conversationPagesByScope[scopeKey];
    if (!page || page.items.some(item => item.id === pendingSidebarRevealBindingId) || !page.next_cursor) return;
    void loadMoreConversations(scopeKey);
  }, [collapsedConversationGroups, conversationPagesByScope, loadMoreConversations, pendingSidebarRevealBindingId, scheduleRoute, sidebarRevealConversation, sidebarReveal.expandCollapsed]);
  useEffect(() => {
    if (scheduleRoute || sidebarListMode !== 'workspaces' || !selected || selected.pinned) return;
    const groupId = selected.work_directory_id ?? 'root';
    if (collapsedConversationGroups.has(groupId)) return;
    const scopeKey = selected.work_directory_id ?? '__root__';
    const page = conversationPagesByScope[scopeKey];
    if (!page || page.items.some(item => item.id === selected.id) || !page.next_cursor) return;
    void loadMoreConversations(scopeKey);
  }, [collapsedConversationGroups, conversationPagesByScope, loadMoreConversations, scheduleRoute, selected, sidebarListMode]);
  const workspaceToolScopeKey = selected?.id ?? pendingCreatedId ?? conversationDraft?.id ?? workspaceToolsScope?.scopeKey ?? 'workspace-root';
  const sidebarSourceWorkspaceId = host.id === 'agent-workspace' ? workspace?.id : undefined;
  const selectedSidebarBindingId = selected?.id ? sidebarQuestions[selected.id]?.sidebarBindingId : undefined;
  useEffect(() => {
    // Temporary side chats belong to the Agent Workspace host. A FlowRun node
    // Binding has no workspace_id, so asking the workspace route for its side
    // chat can only answer 404 and would surface as a false session error.
    if (!sidebarSourceWorkspaceId || !selected?.id || selectedSidebarBindingId) return;
    const sourceBindingId = selected.id;
    let cancelled = false;
    void agentWorkspaceApi.agentSidebarConversationForSource(sidebarSourceWorkspaceId, sourceBindingId).then(link => {
      if (cancelled || link.expired || link.source_binding_id !== sourceBindingId) return;
      setSidebarQuestions(current => {
        const existing = current[sourceBindingId];
        if (existing?.sidebarBindingId) return current;
        return {
          ...current,
          [sourceBindingId]: {
            ...existing,
            requestKey: existing?.requestKey ?? randomId(),
            sourceBindingId,
            sidebarBindingId: link.binding_id,
          },
        };
      });
    }).catch(reason => {
      if (cancelled || (reason instanceof ApiError && reason.code === 'AGENT_SIDEBAR_NOT_FOUND')) return;
      setOperationError(reason instanceof Error ? reason : new Error('侧边聊天恢复失败'));
    });
    return () => { cancelled = true; };
  }, [selected?.id, selectedSidebarBindingId, sidebarSourceWorkspaceId]);
  // Opening a workspace from the rail clears any conversation selection so the
  // tool drawer renders the workspace-only launcher.
  // Selecting a conversation leaves workspace-only tools mode.
  useEffect(() => {
    if (selected?.id || conversationDraft) setWorkspaceToolsScope(undefined);
  }, [conversationDraft, selected?.id]);
  const drawerOpen = drawerOpenByScope[workspaceToolScopeKey] ?? false;
  const setDrawerOpen = useCallback((open: boolean) => {
    setDrawerOpenByScope(current => current[workspaceToolScopeKey] === open
      ? current
      : { ...current, [workspaceToolScopeKey]: open });
  }, [workspaceToolScopeKey]);
  useEffect(() => {
    if (!workspaceScopeMigration || workspaceScopeMigration === workspaceToolScopeKey) return;
    setDrawerOpenByScope(current => {
      if (!Object.prototype.hasOwnProperty.call(current, workspaceScopeMigration)
        || Object.prototype.hasOwnProperty.call(current, workspaceToolScopeKey)) return current;
      const next = { ...current, [workspaceToolScopeKey]: current[workspaceScopeMigration] };
      delete next[workspaceScopeMigration];
      return next;
    });
  }, [workspaceScopeMigration, workspaceToolScopeKey]);
  const activeHistoryScope = useRef<string | undefined>(selected?.id);
  activeHistoryScope.current = selected?.id;
  useEffect(() => {
    setFilePreviewRequest(undefined);
    setBrowserRequest(undefined);
  }, [conversationDraft?.id, selected?.id]);
  const resolveHistoryPrepend = useCallback((transaction: ConversationHistoryPrepend, accepted: boolean) => {
    const waiter = historyPrependWaiters.current.get(transaction.id);
    if (!waiter || waiter.scope !== transaction.scope || activeHistoryScope.current !== transaction.scope) return;
    const resolve = waiter[transaction.phase];
    if (!resolve) return;
    waiter[transaction.phase] = undefined;
    resolve(accepted);
    if (transaction.phase === 'restore') historyPrependWaiters.current.delete(transaction.id);
  }, []);
  const onHistoryAnchorCaptured = useCallback((transaction: ConversationHistoryPrepend) => {
    resolveHistoryPrepend(transaction, true);
  }, [resolveHistoryPrepend]);
  const onHistoryAnchorRestored = useCallback((transaction: ConversationHistoryPrepend) => {
    resolveHistoryPrepend(transaction, true);
  }, [resolveHistoryPrepend]);
  useEffect(() => {
    const scope = selected?.id;
    for (const [transactionId, waiter] of historyPrependWaiters.current) {
      if (waiter.scope === scope) continue;
      waiter.capture?.(false);
      waiter.restore?.(false);
      historyPrependWaiters.current.delete(transactionId);
    }
    setHistoryPrepend(current => current?.scope === scope ? current : undefined);
  }, [selected?.id]);
  useEffect(() => () => {
    for (const waiter of historyPrependWaiters.current.values()) {
      waiter.capture?.(false);
      waiter.restore?.(false);
    }
    historyPrependWaiters.current.clear();
  }, []);
  const queuedMessagesStorageKey = workspace && selected
    ? host.queuedMessagesStorageKey(workspace.id, selected.id)
    : undefined;
  const queueModeStorageKey = workspace && selected
    ? host.queueModeStorageKey(workspace.id, selected.id)
    : undefined;
  const queueModeEnabled = queueMode.storageKey === queueModeStorageKey ? queueMode.enabled : readQueueMode(queueModeStorageKey);
  const createAnnotation = useCallback((anchorKind: 'CONVERSATION_TEXT' | 'WORKSPACE_FILE_RANGE', anchor: Record<string, unknown>) => {
    if (!selected && !conversationDraft) return;
    setComposerAnnotations(current => [...current, {
      id: randomId(),
      anchor_kind: anchorKind,
      anchor: anchorKind === 'CONVERSATION_TEXT' && selected
        ? { ...anchor, source_binding_id: selected.id }
        : anchor,
      comment: '',
    }]);
  }, [conversationDraft, selected]);
  const updateAnnotation = useCallback((annotation: AgentConversationAnnotation, comment: string) => {
    setComposerAnnotations(current => current.map(item => item.id === annotation.id
      ? { ...item, comment: comment.trim() }
      : item));
  }, []);
  const locateAnnotation = useCallback((annotation: AgentConversationAnnotation) => {
    if (annotation.anchor_kind === 'CONVERSATION_TEXT') {
      const sourceBindingId = annotation.anchor.source_binding_id;
      if (typeof sourceBindingId === 'string' && sourceBindingId && sourceBindingId !== selected?.id) {
        onNavigate(conversationPath(sourceBindingId));
        return;
      }
      window.dispatchEvent(new CustomEvent('flowweave:locate-conversation-annotation', { detail: annotation }));
      return;
    }
    const file = annotationFileSelection(annotation);
    if (!file) return;
    // Always create a new selection identity: users may locate the same
    // annotation repeatedly, and each click must re-open/reveal its range.
    setFileSelectionReference({ path: file.path, selection: { ...file.selection } });
    setDrawerOpen(true);
  }, [conversationPath, onNavigate, selected?.id, setDrawerOpen]);
  useEffect(() => {
    const listener = (event: Event) => void createAnnotation('CONVERSATION_TEXT', (event as CustomEvent<Record<string, unknown>>).detail);
    window.addEventListener('flowweave:create-conversation-annotation', listener);
    return () => window.removeEventListener('flowweave:create-conversation-annotation', listener);
  }, [createAnnotation]);
  useEffect(() => {
    const listener = (event: Event) => void createAnnotation('WORKSPACE_FILE_RANGE', (event as CustomEvent<Record<string, unknown>>).detail);
    window.addEventListener('flowweave:create-file-annotation', listener);
    return () => window.removeEventListener('flowweave:create-file-annotation', listener);
  }, [createAnnotation]);
  useEffect(() => {
    if (selected?.id) markSessionPerformance('selected');
  }, [selected?.id]);
  // The workspace endpoint resolves the actual directory bound to this
  // conversation, including legacy conversations whose list projection only
  // reports the shared project root.  Keep transcript file paths scoped to
  // this authoritative directory.
  const activeWorkspaceOptions = selected
    ? { bindingId: selected.id }
    : { workDirectoryId: conversationDraft?.workDirectoryId };
  const activeWorkspaceDetailsQuery = useQuery({
    queryKey: sessionQueryKey(host, 'workspace-details', workspace?.id, activeWorkspaceOptions.bindingId, activeWorkspaceOptions.workDirectoryId),
    queryFn: () => api.workspaceDetails(workspace!.id, activeWorkspaceOptions),
    enabled: Boolean(workspace && !familyDeletionPending && (selected || conversationDraft)),
    refetchOnWindowFocus: false,
    retry: (count, error) => !(error instanceof ApiError && (error.status < 500 || error.status === 503)) && count < 2,
  });
  const workspaceReferenceIndexQuery = useQuery({
    queryKey: sessionQueryKey(host, 'workspace-reference-index', workspace?.id, activeWorkspaceOptions.bindingId, activeWorkspaceOptions.workDirectoryId),
    queryFn: () => api.workspaceDetails(workspace!.id, { ...activeWorkspaceOptions, fullIndex: true }),
    enabled: Boolean(workspace && workspaceReferencePickerOpen && (selected || conversationDraft)),
    retry: (count, error) => !(error instanceof ApiError && (error.status < 500 || error.status === 503)) && count < 2,
  });
  useEffect(() => {
    if (selected && activeWorkspaceDetailsQuery.data) {
      markSessionPerformance('workspace-ready');
    }
  }, [activeWorkspaceDetailsQuery.data, selected]);
  const setConversationUnread = useCallback((bindingId: string, unread: boolean, unreadOrigin?: 'MANUAL' | 'SYSTEM') => {
    if (!workspace) return;
    const queryKey = sessionQueryKey(host, 'conversations', workspace.id);
    const updateId = nextUnreadUpdateId.current += 1;
    const updateCachedConversation = (value: boolean, origin?: AgentConversation['unread_origin']) => {
      queryClient.setQueriesData<AgentConversationScheduleOccurrence[]>(
        { queryKey: ['agent-conversation-schedule-occurrences', workspace.id] },
        items => items?.map(item => item.binding_id === bindingId && item.conversation
          ? { ...item, conversation: { ...item.conversation, unread: value, unread_origin: value ? origin ?? item.conversation.unread_origin ?? 'MANUAL' : origin ?? null } }
          : item),
      );
      setConversationPagesByScope(current => Object.fromEntries(Object.entries(current).map(([scope, page]) => [scope, {
        ...page,
        items: page.items.map(item => item.id === bindingId
          ? { ...item, unread: value, unread_origin: origin ?? item.unread_origin }
          : item),
      }])));
      queryClient.setQueryData<InfiniteData<AgentConversationPage>>(
        queryKey,
        current => current ? {
          ...current,
          pages: current.pages.map(page => ({
            ...page,
            items: page.items.map(item => item.id === bindingId ? { ...item, unread: value, unread_origin: value ? origin ?? item.unread_origin ?? 'MANUAL' : origin ?? null } : item),
          })),
        } : current,
      );
    };
    const updateUnreadConversationIds = (value: boolean) => {
      setUnreadConversationIds(current => {
        const next = new Set(current);
        if (value) next.add(bindingId);
        else next.delete(bindingId);
        return next;
      });
    };
    pendingUnreadUpdates.current.set(bindingId, { id: updateId, unread, unreadOrigin });
    void queryClient.cancelQueries({ queryKey }).then(() => {
      if (pendingUnreadUpdates.current.get(bindingId)?.id !== updateId) return;
      updateCachedConversation(unread);
    });
    updateCachedConversation(unread, unreadOrigin);
    queryClient.setQueriesData<AgentConversationActivity>(
      { queryKey: sessionQueryKey(host, 'conversation-activity', workspace.id) },
      current => current ? {
        ...current,
        conversations: current.conversations?.map(item => item.id === bindingId
          ? { ...item, unread, unread_origin: unread ? unreadOrigin ?? item.unread_origin ?? 'MANUAL' : unreadOrigin ?? null }
          : item),
      } : current,
    );
    updateUnreadConversationIds(unread);
    void api.setConversationUnread(workspace.id, bindingId, unread, unreadOrigin).then(updated => {
      const pending = pendingUnreadUpdates.current.get(bindingId);
      if (pending?.id !== updateId) return;
      const persistedUnread = Boolean(updated.unread);
      updateCachedConversation(persistedUnread, updated.unread_origin);
      updateUnreadConversationIds(persistedUnread);
      void queryClient.invalidateQueries({ queryKey }).catch(() => undefined).then(() => {
        if (pendingUnreadUpdates.current.get(bindingId)?.id !== updateId) return;
        pendingUnreadUpdates.current.delete(bindingId);
        const latest = queryClient.getQueryData<InfiniteData<AgentConversationPage>>(queryKey)
          ?.pages.flatMap(page => page.items).find(item => item.id === bindingId)?.unread;
        updateUnreadConversationIds(latest === undefined ? persistedUnread : Boolean(latest));
      });
    }).catch(reason => {
      const pending = pendingUnreadUpdates.current.get(bindingId);
      if (pending?.id !== updateId) return;
      pendingUnreadUpdates.current.delete(bindingId);
      updateCachedConversation(!unread);
      updateUnreadConversationIds(!unread);
      const error = reason instanceof Error ? reason : new Error('未读状态保存失败');
      console.error('conversation-unread', error);
    });
  }, [api, host, queryClient, workspace]);
  const markConversationRead = useCallback((bindingId: string) => {
    const systemAlert = possiblyStuckConversationIds.has(bindingId) || failedConversationIds.has(bindingId);
    setConversationUnread(bindingId, false, systemAlert ? 'SYSTEM' : undefined);
  }, [failedConversationIds, possiblyStuckConversationIds, setConversationUnread]);
  const markConversationUnread = useCallback((bindingId: string) => {
    // An explicit user choice must override a system-origin alert even when
    // the binding was already unread, restoring the ordinary blue marker.
    setConversationUnread(bindingId, true, 'MANUAL');
  }, [setConversationUnread]);
  const toggleConversationPin = useCallback((bindingId: string) => {
    if (!workspace) return;
    const queryKey = sessionQueryKey(host, 'conversations', workspace.id);
    const pinnedQueryKey = sessionQueryKey(host, 'pinned-conversations', workspace.id);
    const knownConversation = pinnedConversations.find(item => item.id === bindingId)
      ?? conversations.find(item => item.id === bindingId);
    const currentPinned = Boolean(knownConversation?.pinned);
    const pinned = !currentPinned;
    const revealOriginScope = activeComposerScope.current;
    const updateId = nextPinnedUpdateId.current += 1;
    const updateCachedConversation = (value: boolean, updated?: AgentConversation) => {
      queryClient.setQueryData<AgentConversation>(sessionQueryKey(host, 'conversation', workspace.id, bindingId), current => current ? { ...current, pinned: value } : current);
      setConversationPagesByScope(current => Object.fromEntries(Object.entries(current).map(([scope, page]) => [scope, {
        ...page,
        items: page.items.map(item => item.id === bindingId ? { ...item, pinned: value } : item),
      }])));
      queryClient.setQueryData<InfiniteData<AgentConversationPage>>(
        queryKey,
        current => current ? {
          ...current,
          pages: current.pages.map(page => ({
            ...page,
            items: page.items.map(item => item.id === bindingId ? { ...item, pinned: value } : item),
          })),
        } : current,
      );
      queryClient.setQueryData<AgentConversation[]>(pinnedQueryKey, current => {
        const item = updated ?? knownConversation;
        if (!value) return (current ?? []).filter(candidate => candidate.id !== bindingId);
        if (!item) return current;
        const next = { ...item, pinned: true };
        return (current ?? []).some(candidate => candidate.id === bindingId)
          ? (current ?? []).map(candidate => candidate.id === bindingId ? next : candidate)
          : [...(current ?? []), next];
      });
    };
    pendingPinnedUpdates.current.set(bindingId, { id: updateId, pinned });
    void queryClient.cancelQueries({ queryKey }).then(() => {
      if (pendingPinnedUpdates.current.get(bindingId)?.id !== updateId) return;
      updateCachedConversation(pinned);
    });
    updateCachedConversation(pinned);
    void api.setConversationPinned(workspace.id, bindingId, pinned).then(updated => {
      if (pendingPinnedUpdates.current.get(bindingId)?.id !== updateId) return;
      const persistedPinned = Boolean(updated.pinned);
      updateCachedConversation(persistedPinned, updated);
      if (!persistedPinned && activeComposerScope.current === revealOriginScope) {
        setSidebarListMode('workspaces');
        setSidebarReveal({ bindingId, expandCollapsed: true, conversation: updated });
      }
      void Promise.all([
        queryClient.invalidateQueries({ queryKey }),
        queryClient.invalidateQueries({ queryKey: pinnedQueryKey }),
      ]).catch(() => undefined).then(() => {
        if (pendingPinnedUpdates.current.get(bindingId)?.id !== updateId) return;
        pendingPinnedUpdates.current.delete(bindingId);
      });
    }).catch(reason => {
      if (pendingPinnedUpdates.current.get(bindingId)?.id !== updateId) return;
      pendingPinnedUpdates.current.delete(bindingId);
      updateCachedConversation(currentPinned);
      void queryClient.invalidateQueries({ queryKey: pinnedQueryKey }).catch(() => undefined);
      const error = reason instanceof Error ? reason : new Error('置顶状态保存失败');
      console.error('conversation-pinned', error);
    });
  }, [api, conversations, host, pinnedConversations, queryClient, workspace]);
  useEffect(() => {
    setUnreadConversationIds(current => {
      const next = new Set<string>();
      for (const item of conversations) {
        const pendingUnread = pendingUnreadUpdates.current.get(item.id)?.unread;
        if (pendingUnread ?? item.unread) next.add(item.id);
        else if (current.has(item.id) && item.unread === undefined && pendingUnread === undefined) next.add(item.id);
      }
      return next;
    });
  }, [conversations]);
  useEffect(() => {
    const recoverOnForeground = () => {
      const visible = document.visibilityState === 'visible';
      setPageVisible(visible);
      if (!visible || foregroundRecoveryFrame.current !== undefined) return;
      foregroundRecoveryFrame.current = window.requestAnimationFrame(() => {
        foregroundRecoveryFrame.current = undefined;
        setForegroundRecoverySignal(current => current + 1);
      });
    };
    document.addEventListener('visibilitychange', recoverOnForeground);
    window.addEventListener('focus', recoverOnForeground);
    return () => {
      document.removeEventListener('visibilitychange', recoverOnForeground);
      window.removeEventListener('focus', recoverOnForeground);
      if (foregroundRecoveryFrame.current !== undefined) window.cancelAnimationFrame(foregroundRecoveryFrame.current);
    };
  }, []);
  const composerCapabilityReferences = useMemo(() => {
    if (selected?.capabilities) return selected.capabilities;
    if (!conversationDraft) return [];
    const catalog = new Map((capabilityCatalogQuery.data ?? []).map(item => [item.id, item]));
    return (conversationDraft.capabilityVersionIds ?? []).flatMap(id => {
      const item = catalog.get(id);
      return item ? [{ id: item.id, capability_type: item.capability_type as AgentSessionCapability['capability_type'], capability_key: item.capability_key, digest: item.content_hash }] : [];
    });
  }, [capabilityCatalogQuery.data, conversationDraft, selected?.capabilities]);
  const agentDefinitionAssets = useMemo(() => {
    // The public session-capability DTO intentionally exposes only the
    // capabilities selectable in the composer, and does not contain
    // AGENT_DEFINITION. A Task event also carries a type but no frozen
    // definition version. Keep the detail view honest: show a same-name
    // published definition when it is readable, and label it as such rather
    // than claiming it is the definition frozen into this Conversation.
    return (capabilityCatalogQuery.data ?? []).filter(
      item => item.capability_type === 'AGENT_DEFINITION',
    );
  }, [capabilityCatalogQuery.data]);
  const composerSuggestions = useMemo(() => {
    const catalog = new Map((capabilityCatalogQuery.data ?? []).map(item => [item.id, item]));
    const seen = new Set<string>();
    const add = (item: ComposerSuggestion) => {
      if (!seen.has(item.id)) { seen.add(item.id); return item; }
      return undefined;
    };
    const capabilities = composerCapabilityReferences.flatMap(reference => {
      const capability = catalog.get(reference.id);
      const description = capability?.description || reference.capability_key;
      if (reference.capability_type === 'SKILL') {
        const item = add({ id: `skill:${reference.id}`, kind: 'SKILL', token: `$${reference.capability_key}`, label: reference.capability_key, detail: description });
        return item ? [item] : [];
      }
      if (reference.capability_type === 'MCP') {
        const item = add({ id: `mcp:${reference.id}`, kind: 'MCP', token: `使用 MCP「${reference.capability_key}」：`, label: reference.capability_key, detail: `${description} · 以自然语言说明要执行的操作` });
        return item ? [item] : [];
      }
      const contributions = capability?.document.contributions;
      const commands = contributions && typeof contributions === 'object'
        ? stringValues((contributions as Record<string, unknown>).commands)
        : [];
      const skills = contributions && typeof contributions === 'object'
        ? stringValues((contributions as Record<string, unknown>).skills)
        : [];
      return [
        ...commands.map(command => add({ id: `command:${reference.id}:${command}`, kind: 'COMMAND', token: `/${reference.capability_key}:${command}`, label: command, detail: `${reference.capability_key} 命令 · ${description}` })).filter((item): item is ComposerSuggestion => Boolean(item)),
        ...skills.map(skill => add({ id: `plugin-skill:${reference.id}:${skill}`, kind: 'SKILL', token: `$${skill}`, label: skill, detail: `${reference.capability_key} 提供的技能 · ${description}` })).filter((item): item is ComposerSuggestion => Boolean(item)),
      ];
    });
    return capabilities;
  }, [capabilityCatalogQuery.data, composerCapabilityReferences]);
  const composerScope = selected?.id ?? conversationDraft?.id;
  const activeComposerScope = useRef<string | undefined>(undefined);
  activeComposerScope.current = composerScope;
  const updateComposerText = useCallback((scope: string | undefined, content: string): boolean => {
    if (!scope || scope !== activeComposerScope.current) return false;
    composerDraftRef.current = content;
    const current = composerDraftsByScope.current.get(scope);
    composerDraftsByScope.current.set(scope, current
      ? { ...current, content }
      : { content, attachments: [], references: [], workspaceReferences: [], annotations: [] });
    return true;
  }, []);
  const persistUncreatedDraftText = useCallback((scope: string | undefined, content: string) => {
    if (!workspace || !scope || conversationDraft?.id !== scope
      || pendingBootstrap?.draft.id === scope || bootstrapRecovery?.draft.id === scope) return;
    const recovery = {
      draft: conversationDraft,
      content,
      attachments,
      references,
      workspaceReferences,
      annotations: composerAnnotations,
      providerId: newConversationProviderId,
      modelName: newConversationModelName,
      reasoningEffort: newConversationReasoningEffort,
    };
    const storageKey = conversationDraftStorageKey(host.id, workspace.id, conversationDraft.workDirectoryId);
    const draftKey = conversationDraft.workDirectoryId ?? 'root';
    if (!conversationDraftHasContent(recovery)) {
      writeConversationDraft(storageKey, undefined);
      setRecoverableConversationDrafts(current => {
        if (!current[draftKey]) return current;
        const next = { ...current };
        delete next[draftKey];
        return next;
      });
      return;
    }
    writeConversationDraft(storageKey, recovery);
    setRecoverableConversationDrafts(current => ({ ...current, [draftKey]: recovery }));
  }, [attachments, bootstrapRecovery, composerAnnotations, conversationDraft, host.id, newConversationModelName, newConversationProviderId, newConversationReasoningEffort, pendingBootstrap, references, workspace, workspaceReferences]);
  const setComposerDraft = useCallback((scope: string | undefined, value: string) => {
    if (!updateComposerText(scope, value)) return;
    persistUncreatedDraftText(scope, value);
    const hasText = Boolean(value.trim());
    setComposerHasText(current => current === hasText ? current : hasText);
  }, [persistUncreatedDraftText, updateComposerText]);
  const replaceComposerDraft = useCallback((value: string, scope = activeComposerScope.current) => {
    composerDraftRef.current = value;
    composerRef.current?.replace(value);
    const snapshot = scope ? composerDraftsByScope.current.get(scope) : undefined;
    if (scope && snapshot) composerDraftsByScope.current.set(scope, { ...snapshot, content: value });
    const hasText = Boolean(value.trim());
    setComposerHasText(current => current === hasText ? current : hasText);
  }, []);
  const onComposerContentPresenceChange = useCallback((hasText: boolean) => {
    setComposerHasText(current => current === hasText ? current : hasText);
  }, []);
  const reportOperationError = useCallback((scope: string | undefined, error: Error) => {
    if (scope && activeComposerScope.current === scope) setOperationError(error);
  }, []);
  const dismissOperationError = useCallback((error: Error) => {
    setOperationError(current => current === error ? undefined : current);
  }, []);
  const clearBootstrapRecovery = useCallback(() => {
    setBootstrapRecovery(undefined);
    writeBootstrapRecovery(host.bootstrapRecoveryStorageKey, undefined);
  }, [host.bootstrapRecoveryStorageKey]);
  const clearConversationDraft = useCallback(() => {
    if (draftRecoveryStorageKey) writeConversationDraft(draftRecoveryStorageKey, undefined);
  }, [draftRecoveryStorageKey]);
  const persistComposerDraft = useCallback((scope: string | undefined) => {
    if (!workspace || !scope) return;
    const snapshot = composerDraftsByScope.current.get(scope);
    if (!snapshot) return;
    writeConversationComposerDraft(
      conversationComposerDraftStorageKey(host.id, workspace.id, scope),
      snapshot,
    );
    const draftPersistence = conversationDraftsByScope.current.get(scope);
    if (!draftPersistence) return;
    if (pendingBootstrap?.draft.id === scope || bootstrapRecovery?.draft.id === scope) {
      if (scope === activeComposerScope.current) clearConversationDraft();
      return;
    }
    const recovery = {
      draft: draftPersistence.draft,
      ...snapshot,
      providerId: draftPersistence.providerId,
      modelName: draftPersistence.modelName,
      reasoningEffort: draftPersistence.reasoningEffort,
    };
    const draftKey = draftPersistence.draft.workDirectoryId ?? 'root';
    if (!conversationDraftHasContent(recovery)) {
      writeConversationDraft(draftPersistence.storageKey, undefined);
      setRecoverableConversationDrafts(current => {
        if (!current[draftKey]) return current;
        const next = { ...current };
        delete next[draftKey];
        return next;
      });
      return;
    }
    writeConversationDraft(draftPersistence.storageKey, recovery);
    setRecoverableConversationDrafts(current => ({ ...current, [draftKey]: recovery }));
  }, [bootstrapRecovery, clearConversationDraft, host.id, pendingBootstrap, workspace]);
  const openWorkspaceTools = useCallback((workDirectoryId?: string) => {
    const scopeKey = workDirectoryId ? `workspace:${workDirectoryId}` : 'workspace:__root__';
    persistComposerDraft(activeComposerScope.current);
    setActivityPreviewBindingId(undefined);
    setConversationDraft(undefined);
    setPendingCreatedId(undefined);
    setWorkspaceToolsScope({ scopeKey, workDirectoryId });
    setDrawerOpenByScope(current => ({ ...current, [scopeKey]: true }));
    onNavigate(host.rootPath);
  }, [host.rootPath, onNavigate, persistComposerDraft]);
  const retainSubmission = useCallback((message: QueuedMessage): QueuedMessage | undefined => {
    if (!workspace) return undefined;
    try {
      return retainComposerSubmission(conversationComposerDraftStorageKey(host.id, workspace.id, message.scope), message);
    } catch {
      reportOperationError(message.scope, new Error('浏览器暂时无法保存消息，请释放本地存储空间后重试。'));
      return undefined;
    }
  }, [host.id, reportOperationError, workspace]);
  const acknowledgeSubmission = useCallback((message: QueuedMessage) => {
    persistComposerDraft(message.scope);
    if (workspace) acknowledgeComposerSubmission(conversationComposerDraftStorageKey(host.id, workspace.id, message.scope), message.id);
    setSubmissionRecoveryNotice(current => current?.scope === message.scope ? undefined : current);
  }, [host.id, persistComposerDraft, workspace]);
  const connectedProviders = (providersQuery.data ?? []).filter(item => item.connection_state === 'CONNECTED' && item.models.some(model => model.enabled && model.is_default)).sort((left, right) => Number(right.is_primary) - Number(left.is_primary));
  useLayoutEffect(() => {
    // During a scope change, activeComposerScope already points at the incoming
    // conversation while the controlled composer still contains the outgoing
    // conversation's values. Wait until the scope transition has restored state.
    if (!composerScope || previousComposerScope.current !== composerScope || composerScope !== activeComposerScope.current) return;
    composerDraftsByScope.current.set(composerScope, {
      content: composerDraftRef.current,
      attachments,
      references,
      workspaceReferences,
      annotations: composerAnnotations,
    });
  }, [attachments, composerAnnotations, composerScope, references, workspaceReferences]);
  useLayoutEffect(() => {
    if (!conversationDraft || !draftRecoveryStorageKey) return;
    conversationDraftsByScope.current.set(conversationDraft.id, {
      draft: conversationDraft,
      storageKey: draftRecoveryStorageKey,
      providerId: newConversationProviderId,
      modelName: newConversationModelName,
      reasoningEffort: newConversationReasoningEffort,
    });
  }, [conversationDraft, draftRecoveryStorageKey, newConversationModelName, newConversationProviderId, newConversationReasoningEffort]);
  useEffect(() => {
    if (composerScope) persistComposerDraft(composerScope);
  }, [attachments, composerAnnotations, composerScope, persistComposerDraft, references, workspaceReferences]);
  useEffect(() => {
    if (!conversationDraft || !draftRecoveryStorageKey) return;
    if (pendingBootstrap?.draft.id === conversationDraft.id || bootstrapRecovery?.draft.id === conversationDraft.id) return;
    const recovery = {
      draft: conversationDraft,
      content: composerDraftRef.current,
      attachments,
      references,
      workspaceReferences,
      annotations: composerAnnotations,
      providerId: newConversationProviderId,
      modelName: newConversationModelName,
      reasoningEffort: newConversationReasoningEffort,
    };
    const draftKey = conversationDraft.workDirectoryId ?? 'root';
    if (!conversationDraftHasContent(recovery)) {
      writeConversationDraft(draftRecoveryStorageKey, undefined);
      setRecoverableConversationDrafts(current => {
        if (!current[draftKey]) return current;
        const next = { ...current };
        delete next[draftKey];
        return next;
      });
      return;
    }
    writeConversationDraft(draftRecoveryStorageKey, recovery);
    setRecoverableConversationDrafts(current => ({ ...current, [draftKey]: recovery }));
  }, [attachments, bootstrapRecovery, composerAnnotations, conversationDraft, draftRecoveryStorageKey, newConversationModelName, newConversationProviderId, newConversationReasoningEffort, pendingBootstrap?.draft.id, references, workspaceReferences]);
  const runtime = runtimeQuery.data;
  const runtimeWritable = Boolean(workspace && runtime?.write_available);
  const canOpenConversation = Boolean(
    workspace && (runtime?.write_available || runtime?.fork_available),
  );
  const canBootstrap = Boolean(canOpenConversation && conversationDraft && (!features.modelSelection || (newConversationProviderId && newConversationModelName)));
  const eventQueryKey = sessionQueryKey(host, 'conversation-events', workspace?.id, selected?.id);
  // Event reads merge bounded windows into the cached transcript, so late reads
  // can still carry the old branch after navigating away from this binding.
  const { data: hiddenEventIds } = useQuery<Set<string>>({
    queryKey: sessionQueryKey(host, 'rewritten-event-ids', projectionIdentity, workspace?.id, selected?.id),
    enabled: false,
    initialData: () => new Set(),
    staleTime: Infinity,
    gcTime: TERMINAL_CONVERSATION_CACHE_TTL_MS,
  });
  const inputReadinessQueryKey = sessionQueryKey(host, 'conversation-input-readiness', workspace?.id, selected?.id);
  const contextQueryKey = sessionQueryKey(host, 'conversation-context', workspace?.id, selected?.id);
  const [hydrationPhase, setHydrationPhase] = useState<{
    bindingId: string;
    state: 'loading' | 'ready' | 'fallback' | 'unavailable';
    error?: Error;
  }>();
  const hydrationSelection = useRef<{
    workspaceId: string;
    bindingId: string;
  } | undefined>(undefined);
  const hydrationExecution = useRef<{
    workspaceId: string;
    bindingId: string;
  } | undefined>(undefined);
  const publishHydration = useCallback((workspaceId: string, bindingId: string, hydration: AgentConversationHydration) => {
    const eventKey = sessionQueryKey(host, 'conversation-events', workspaceId, bindingId);
    queryClient.setQueryData<OpenHandsConversationEventBatch>(
      eventKey,
      hydration.events,
    );
    queryClient.setQueryData<AgentConversationInputReadiness>(
      sessionQueryKey(host, 'conversation-input-readiness', workspaceId, bindingId), hydration.readiness,
    );
    queryClient.setQueryData<AgentConversationContext>(
      sessionQueryKey(host, 'conversation-context', workspaceId, bindingId), hydration.context,
    );
    const trusted = {
      hydratedAt: Date.now(),
      running: conversationIsRunning(hydration.readiness.execution_status),
    };
    trustedHydrations.current.set(bindingId, trusted);
    queryClient.setQueryData<TrustedHydration>(
      sessionQueryKey(host, 'conversation-trusted-hydration', workspaceId, bindingId),
      trusted,
    );
    const currentSelection = hydrationSelection.current;
    if (currentSelection?.workspaceId === workspaceId && currentSelection.bindingId === bindingId) {
      setHydrationPhase({ bindingId, state: 'ready' });
    }
    return hydration;
  }, [host, queryClient]);
  const loadConversationHydration = useCallback(async (workspaceId: string, bindingId: string, signal: AbortSignal) => {
    const key = sessionQueryKey(host, 'conversation-events', workspaceId, bindingId);
    const trusted = trustedHydrations.current.get(bindingId)
      ?? queryClient.getQueryData<TrustedHydration>(sessionQueryKey(host, 'conversation-trusted-hydration', workspaceId, bindingId));
    const cached = trusted ? queryClient.getQueryData<OpenHandsConversationEventBatch>(key) : undefined;
    let cursor = cached?.next_cursor ?? undefined;
    // Re-read an assistant anchor whose final classification was still pending.
    const anchor = cached?.events.find(event => event.id === cursor);
    if (anchor?.event_type === 'MESSAGE' && ['agent', 'assistant'].includes(String(anchor.payload.source))
      && anchor.payload.final_reply === false) {
      const parent = anchor.payload.parent_id;
      cursor = typeof parent === 'string' && cached?.events.some(event => event.id === parent) ? parent : undefined;
    }
    let hydration: AgentConversationHydration;
    try {
      hydration = await api.conversationHydration(workspaceId, bindingId, signal, cursor);
    } catch (error) {
      signal.throwIfAborted();
      if (!cursor || !(error instanceof ApiError)
        || !['RUNTIME_EVENT_IDENTITY_MISMATCH', 'RUNTIME_EVENT_HISTORY_BUDGET_EXHAUSTED'].includes(error.code)) throw error;
      hydration = await api.conversationHydration(workspaceId, bindingId, signal);
    }
    signal.throwIfAborted();
    const incremental = cursor && hydration.incremental_from === cursor ? cursor : undefined;
    if (hydration.incremental_from && !incremental) throw new Error('Conversation hydration cursor does not match its cached history');
    const historyCursor = hydration.events.history_cursor;
    const historyPages = historyCacheByScope.current.get(bindingId)?.pages;
    const knownParent = historyCursor && [...(cached?.events ?? []), ...(historyPages?.flatMap(page => page.events) ?? [])]
      .some(event => event.id === historyCursor);
    const bridge = !incremental && historyCursor && !knownParent
      ? await api.conversationEvents(workspaceId, bindingId, undefined, historyCursor, undefined, signal)
      : undefined;
    signal.throwIfAborted();
    const events = bridge ? {
      ...hydration.events,
      events: mergeConversationEvents(bridge.events, hydration.events.events),
      history_cursor: bridge.history_cursor,
    } : hydration.events;
    // Publish only once history, the native delta and same-batch state agree.
    return publishHydration(workspaceId, bindingId, {
      ...hydration,
      events: mergeConversationBatch(cached, events, historyPages, incremental),
    });
  }, [api, host, publishHydration, queryClient]);
  // Keep the observer mounted across binding changes: cancelling a browser
  // fetch does not release the backend's synchronous read worker.
  const hydrationQueryKey = sessionQueryKey(host, 'conversation-hydration-request');
  const hydrationQuery = useQuery({
    queryKey: hydrationQueryKey,
    queryFn: async ({ signal }) => {
      const request = hydrationExecution.current;
      if (!request) throw new Error('Conversation hydration selection is unavailable');
      const { workspaceId, bindingId } = request;
      return loadConversationHydration(workspaceId, bindingId, signal);
    },
    // Each selection explicitly refreshes below. Keeping this query disabled
    // prevents cached success data from becoming authoritative on re-entry.
    enabled: false,
    retry: (count, error) => !isRuntimeReadUnavailable(error)
      && !(error instanceof ApiError && error.status < 500)
      && count < 2,
  });
  const refreshConversationHydration = hydrationQuery.refetch;
  const hydrationRequestInFlight = useRef(false);
  const hydrationPendingSelection = useRef(false);
  const hydrationAttemptCount = useRef(0);
  const hydrationSelectionTimer = useRef<number | undefined>(undefined);
  const hydrationRetryTimer = useRef<number | undefined>(undefined);
  const hydrationRequestGeneration = useRef(0);
  const runSelectedHydration = useCallback(async () => {
    if (hydrationRequestInFlight.current) return;
    hydrationPendingSelection.current = false;
    const request = hydrationSelection.current;
    if (!request) return;
    hydrationRequestInFlight.current = true;
    hydrationExecution.current = request;
    const requestGeneration = hydrationRequestGeneration.current + 1;
    hydrationRequestGeneration.current = requestGeneration;
    let result: Awaited<ReturnType<typeof refreshConversationHydration>>;
    try {
      result = await refreshConversationHydration({ cancelRefetch: false });
    } finally {
      if (hydrationRequestGeneration.current === requestGeneration) {
        hydrationRequestInFlight.current = false;
      }
    }

    if (hydrationRequestGeneration.current !== requestGeneration) return;
    const current = hydrationSelection.current;
    if (!current || current.workspaceId !== request.workspaceId || current.bindingId !== request.bindingId) {
      // Chase only the last settled selection, after the previous read has
      // completed. A still-pending debounce retains ownership of that start.
      if (hydrationPendingSelection.current && hydrationSelectionTimer.current === undefined) {
        void runSelectedHydrationRef.current();
      }
      return;
    }
    hydrationPendingSelection.current = false;
    if (result.isSuccess) {
      setHydrationPhase({ bindingId: request.bindingId, state: 'ready' });
      return;
    }
    if (isHydrationRequestTimeout(result.error)) {
      // Retrying a browser-side deadline repeats the same stalled proxy/body
      // read and keeps the whole session surface blocked. Stop immediately;
      // the user can explicitly retry after the transport has recovered.
      setHydrationPhase({
        bindingId: request.bindingId,
        state: 'unavailable',
        error: result.error instanceof Error ? result.error : new Error('读取会话超时，请重试。'),
      });
      return;
    }
    if (isRuntimeReadUnavailable(result.error)) {
      hydrationAttemptCount.current += 1;
      if (hydrationAttemptCount.current <= MAX_UNAVAILABLE_HYDRATION_RETRIES) {
        hydrationRetryTimer.current = window.setTimeout(() => {
          hydrationRetryTimer.current = undefined;
          void runSelectedHydration();
        }, 5_000);
        return;
      }
      setHydrationPhase({
        bindingId: request.bindingId,
        state: 'unavailable',
        error: result.error instanceof Error ? result.error : new Error('Agent 会话暂时无法读取。'),
      });
      return;
    }
    if (trustedHydrations.current.has(request.bindingId)) {
      // Cached history does not become current merely because refreshing it
      // failed. Keep it for an explicit retry, behind the same display gate.
      setHydrationPhase({
        bindingId: request.bindingId,
        state: 'unavailable',
        error: result.error instanceof Error ? result.error : new Error('会话更新失败，请重试。'),
      });
      return;
    }
    setHydrationPhase({ bindingId: request.bindingId, state: 'fallback' });
  }, [refreshConversationHydration]);
  const runSelectedHydrationRef = useRef(runSelectedHydration);
  runSelectedHydrationRef.current = runSelectedHydration;
  useEffect(() => {
    const workspaceId = workspace?.id;
    const bindingId = selected?.id;
    if (!workspaceId || !bindingId || familyDeletionPending) {
      hydrationSelection.current = undefined;
      setHydrationPhase(undefined);
      return;
    }
    hydrationSelection.current = { workspaceId, bindingId };
    hotReentryHydrationKey.current = undefined;
    hydrationAttemptCount.current = 0;
    const trusted = trustedHydrations.current.get(bindingId)
      ?? queryClient.getQueryData<TrustedHydration>(sessionQueryKey(host, 'conversation-trusted-hydration', workspaceId, bindingId));
    if (trusted) trustedHydrations.current.set(bindingId, trusted);
    const ttl = trusted?.running
      ? ACTIVE_CONVERSATION_CACHE_TTL_MS
      : TERMINAL_CONVERSATION_CACHE_TTL_MS;
    const reusable = Boolean(
      trusted
      && !trusted.needsRefresh
      && !trusted.running
      && !previousRunningConversationIds.current.has(bindingId)
      && Date.now() - trusted.hydratedAt <= ttl
      && queryClient.getQueryData(sessionQueryKey(host, 'conversation-events', workspaceId, bindingId))
      && queryClient.getQueryData(sessionQueryKey(host, 'conversation-input-readiness', workspaceId, bindingId))
      && queryClient.getQueryData(sessionQueryKey(host, 'conversation-context', workspaceId, bindingId)),
    );
    const prefetchInFlight = backgroundHydrationPrefetches.current.has(bindingId);
    hydrationPendingSelection.current = !reusable && !prefetchInFlight;
    setHydrationPhase({ bindingId, state: reusable ? 'ready' : 'loading' });

    if (hydrationSelectionTimer.current !== undefined) {
      window.clearTimeout(hydrationSelectionTimer.current);
      hydrationSelectionTimer.current = undefined;
    }
    if (hydrationRetryTimer.current !== undefined) {
      window.clearTimeout(hydrationRetryTimer.current);
      hydrationRetryTimer.current = undefined;
    }
    if (reusable) return;
    if (!trusted) {
      for (const resource of ['conversation-events', 'conversation-input-readiness', 'conversation-context']) {
        queryClient.removeQueries({
          queryKey: sessionQueryKey(host, resource, workspaceId, bindingId),
          exact: true,
        });
      }
    }
    hydrationSelectionTimer.current = window.setTimeout(() => {
      hydrationSelectionTimer.current = undefined;
      if (hydrationPendingSelection.current) void runSelectedHydrationRef.current();
    }, CONVERSATION_HYDRATION_SELECTION_DELAY_MS);
  // Only an actual selection change schedules hydration. Query notifications
  // must not restart an intermediate binding during rapid navigation.
  }, [familyDeletionPending, host, queryClient, selected?.id, workspace?.id]);
  useEffect(() => () => {
    hydrationSelection.current = undefined;
    hydrationExecution.current = undefined;
    hydrationRequestGeneration.current += 1;
    if (hydrationSelectionTimer.current !== undefined) window.clearTimeout(hydrationSelectionTimer.current);
    if (hydrationRetryTimer.current !== undefined) window.clearTimeout(hydrationRetryTimer.current);
    void queryClient.cancelQueries({
      queryKey: sessionQueryKey(host, 'conversation-hydration-request'), exact: false,
    });
  }, [host, queryClient]);
  const selectedHydrationPhase = hydrationPhase && hydrationPhase.bindingId === selected?.id
    ? hydrationPhase.state
    : 'loading';
  useEffect(() => {
    if (
      !workspace
      || !pageVisible
      || hydrationRequestInFlight.current
      || backgroundHydrationPrefetches.current.size >= BACKGROUND_HYDRATION_PREFETCH_LIMIT
      || !backgroundHydrationPrefetchCandidates.length
    ) return;
    const bindingId = backgroundHydrationPrefetchCandidates.find(candidate => (
      candidate !== selected?.id
      && !backgroundHydrationPrefetches.current.has(candidate)
      && (!trustedHydrations.current.has(candidate) || trustedHydrations.current.get(candidate)?.needsRefresh)
    ));
    if (!bindingId) return;
    const timer = window.setTimeout(() => {
      if (
        hydrationRequestInFlight.current
        || hydrationSelection.current?.bindingId === bindingId
        || backgroundHydrationPrefetches.current.size >= BACKGROUND_HYDRATION_PREFETCH_LIMIT
      ) return;
      setBackgroundHydrationPrefetchCandidates(current => current.filter(candidate => candidate !== bindingId));
      const controller = new AbortController();
      backgroundHydrationPrefetchControllers.current.set(bindingId, controller);
      const request = loadConversationHydration(workspace.id, bindingId, controller.signal);
      backgroundHydrationPrefetches.current.set(bindingId, request);
      void request.then(
        () => {
          if (backgroundHydrationPrefetches.current.get(bindingId) !== request) return;
          backgroundHydrationPrefetches.current.delete(bindingId);
          backgroundHydrationPrefetchControllers.current.delete(bindingId);
          setBackgroundHydrationPrefetchRevision(current => current + 1);
        },
        () => {
          if (backgroundHydrationPrefetches.current.get(bindingId) !== request) return;
          backgroundHydrationPrefetches.current.delete(bindingId);
          backgroundHydrationPrefetchControllers.current.delete(bindingId);
          if (hydrationSelection.current?.workspaceId === workspace.id && hydrationSelection.current.bindingId === bindingId) {
            hydrationPendingSelection.current = true;
            void runSelectedHydrationRef.current();
          }
          setBackgroundHydrationPrefetchRevision(current => current + 1);
        },
      );
    }, BACKGROUND_HYDRATION_PREFETCH_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [backgroundHydrationPrefetchCandidates, backgroundHydrationPrefetchRevision, loadConversationHydration, pageVisible, selected?.id, workspace]);

  useEffect(() => {
    const workspaceId = workspace?.id;
    const bindingId = selected?.id;
    if (!workspaceId || !bindingId || selectedHydrationPhase !== 'loading') return;
    const timer = window.setTimeout(() => {
      const current = hydrationSelection.current;
      if (
        !current
        || current.workspaceId !== workspaceId
        || current.bindingId !== bindingId
      ) return;
      // Advance the generation before cancelling. A late query/fetch completion
      // is then stale and cannot replace this recoverable local error.
      hydrationRequestGeneration.current += 1;
      hydrationRequestInFlight.current = false;
      void queryClient.cancelQueries({
        queryKey: sessionQueryKey(host, 'conversation-hydration-request'),
        exact: true,
      });
      setHydrationPhase({
        bindingId,
        state: 'unavailable',
        error: new ApiError('读取会话超时，请重试。', 'REQUEST_TIMEOUT', {}, 408),
      });
    }, HYDRATION_UI_DEADLINE_MS);
    return () => window.clearTimeout(timer);
  }, [host, queryClient, selected?.id, selectedHydrationPhase, workspace?.id]);
  // Do not fan out fallback reads while hydration is still attempting. A
  // non-capacity failure restores the established independent paths, but they
  // remain behind the same first-screen gate until all snapshots are fresh.
  const hydrationFallbackAllowed = !familyDeletionPending && (selectedHydrationPhase === 'ready' || selectedHydrationPhase === 'fallback');
  const hydrationData = selectedHydrationPhase === 'ready'
    && hydrationExecution.current?.bindingId === selected?.id
    ? hydrationQuery.data
    : undefined;
  const hydrationDataUpdatedAt = hydrationData ? hydrationQuery.dataUpdatedAt : undefined;
  const retryConversationHydration = useCallback(() => {
    if (!hydrationSelection.current) return;
    hydrationAttemptCount.current = 0;
    setHydrationPhase({ bindingId: hydrationSelection.current.bindingId, state: 'loading' });
    void runSelectedHydration();
  }, [runSelectedHydration]);
  const trustedHydration = selected?.id ? trustedHydrations.current.get(selected.id) : undefined;
  const readInputReadiness = useCallback((): Promise<AgentConversationInputReadiness> => {
    const workspaceId = workspace?.id;
    const scope = selected?.id;
    if (!workspaceId || !scope) return Promise.reject(new Error('Conversation readiness selection is unavailable'));
    const now = Date.now();
    const synchronization = readinessSynchronization.current;
    if (synchronization.scope === scope && synchronization.inFlight) return synchronization.inFlight;
    const forceRefresh = forceReadinessRefresh.current;
    forceReadinessRefresh.current = false;
    if (!forceRefresh && synchronization.scope === scope && now - synchronization.lastRequestAt < INPUT_READINESS_MIN_REQUEST_INTERVAL_MS) {
      const cached = queryClient.getQueryData<AgentConversationInputReadiness>(inputReadinessQueryKey);
      if (cached) return Promise.resolve(cached);
    }
    const request = api.inputReadiness(workspaceId, scope).then(value => {
      if (readinessSynchronization.current.scope === scope && readinessSynchronization.current.inFlight === request) {
        readinessSynchronization.current.lastObservedRequestAt = now;
      }
      return value;
    }).finally(() => {
      if (readinessSynchronization.current.scope === scope && readinessSynchronization.current.inFlight === request) {
        readinessSynchronization.current.inFlight = undefined;
      }
    });
    readinessSynchronization.current = { scope, inFlight: request, lastRequestAt: now, lastObservedRequestAt: synchronization.scope === scope ? synchronization.lastObservedRequestAt : undefined };
    return request;
  }, [api, inputReadinessQueryKey, queryClient, selected?.id, workspace?.id]);
  const selectedSubmissionNeedsReadiness = Boolean(
    selected?.id && (
      pendingSubmissionConfirmation?.bindingId === selected.id
      || [...localMessageProjections.current.values()].some(projection => (
        projection.scope === selected.id && (projection.state === 'submitting'
          || (projection.state === 'accepted' && projection.canonicalEventId
            && !queryClient.getQueryData<OpenHandsConversationEventBatch>(eventQueryKey)?.events.some(event => event.id === projection.canonicalEventId)
            && (projection.confirmationExpiresAt ?? 0) > Date.now()))
      ))
    ),
  );
  const inputReadinessQuery = useQuery({
    queryKey: inputReadinessQueryKey,
    queryFn: readInputReadiness,
    // This is the formal OpenHands execution-state read used to restore an
    // in-flight turn after a browser reload. A terminal trusted snapshot does
    // not need another Runtime read merely because the user revisited it.
    enabled: Boolean(
      workspace
      && selected
      && hydrationFallbackAllowed
      && (trustedHydration?.running !== false || runningConversationIds.has(selected.id) || selectedSubmissionNeedsReadiness || readinessRefreshRequested),
    ),
    initialData: hydrationData?.readiness,
    initialDataUpdatedAt: hydrationData ? hydrationDataUpdatedAt : undefined,
    staleTime: INITIAL_HYDRATION_STALE_TIME_MS,
    refetchOnWindowFocus: false,
    // Do not poll a per-conversation Runtime endpoint while a turn is
    // running. The formal event coordinator and the batched activity snapshot
    // own running presentation; readiness is refreshed on hydration, explicit
    // controls, and a foreground recovery only.
    refetchInterval: false,
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
  });
  const nativeExecutionStatus = inputReadinessQuery.data?.execution_status;
  const nativeTurnRunning = conversationIsRunning(nativeExecutionStatus);
  const nativeTurnFailed = inputReadinessQuery.data?.ready === true
    && ['error', 'stuck'].includes(nativeExecutionStatus?.trim().toLowerCase() ?? '');
  const nativeTurnTerminal = inputReadinessQuery.data?.ready === true
    && conversationHasReachedTerminalState(nativeExecutionStatus);
  const eventsQuery = useQuery<OpenHandsConversationEventBatch>({
    queryKey: eventQueryKey,
    queryFn: async ({ signal }) => {
      const latest = await api.conversationEvents(workspace!.id, selected!.id, undefined, undefined, undefined, signal);
      signal.throwIfAborted();
      if (eventSynchronization.current.scope !== selected!.id) {
        eventSynchronization.current = { scope: selected!.id, pendingLatest: false, lastLatestReadAt: Date.now() };
      } else {
        eventSynchronization.current.lastLatestReadAt = Date.now();
      }
      const current = queryClient.getQueryData<OpenHandsConversationEventBatch>(eventQueryKey);
      // The OpenHands latest-page cursor is a bounded branch projection, not
      // an instruction to clear already-rendered activity. Keep identities we
      // have read during this turn and let the newest REST payload refresh the
      // matching events' persisted fields.
      if (!current) return latest;
      return retainConversationPresentation(current, {
        ...current,
        ...latest,
        events: mergeConversationEvents(current.events, latest.events),
        history_cursor: latestHistoryCursor(current, latest, historyCacheByScope.current.get(selected!.id)?.pages),
      });
    },
    // Native event reads begin at the current leaf. A trusted revisit keeps its
    // existing projection; running recovery below performs the latest-window
    // reconciliation without replacing the transcript with a loading screen.
    enabled: Boolean(workspace && selected && hydrationFallbackAllowed && !trustedHydration),
    initialData: hydrationData?.events,
    initialDataUpdatedAt: hydrationData ? hydrationDataUpdatedAt : undefined,
    staleTime: INITIAL_HYDRATION_STALE_TIME_MS,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
  });
  useEffect(() => {
    if (selected && eventsQuery.data) markSessionPerformance('events-ready');
  }, [eventsQuery.data, selected]);
  const scheduleContextRefresh = useCallback((workspaceId: string, bindingId: string) => {
    const key = `${workspaceId}:${bindingId}`;
    if (contextRefreshTimers.current.has(key)) return;
    const elapsed = Date.now() - (lastContextRefreshAt.current.get(key) ?? 0);
    const delay = Math.max(0, CONTEXT_REFRESH_MIN_INTERVAL_MS - elapsed);
    const timer = window.setTimeout(() => {
      contextRefreshTimers.current.delete(key);
      lastContextRefreshAt.current.set(key, Date.now());
      void queryClient.invalidateQueries({
        queryKey: sessionQueryKey(host, 'conversation-context', workspaceId, bindingId),
        exact: true,
      });
    }, delay);
    contextRefreshTimers.current.set(key, timer);
  }, [host, queryClient]);
  const scheduleContextRefreshRef = useRef(scheduleContextRefresh);
  scheduleContextRefreshRef.current = scheduleContextRefresh;
  const synchronizeConversationEvents = useCallback((preferLatest = false, diagnosticTrigger = 'scheduled'): Promise<void> => {
    if (!workspace || !selected || !hydrationFallbackAllowed) return Promise.resolve();
    const scope = selected.id;
    const signal = eventReadAbortController.current.signal;
    if (signal.aborted) return Promise.resolve();
    // Recovery callbacks can outlive the route that scheduled them. Once a
    // binding is authoritatively gone, never let an old closure restart REST
    // reconciliation for it after the visible session has already changed.
    if (reconciledMissingConversationIds.current.has(scope)) return Promise.resolve();
    if (eventSynchronization.current.scope !== scope) {
      eventSynchronization.current = { scope, pendingLatest: false, lastLatestReadAt: 0 };
    }
    if (eventSynchronization.current.inFlight) {
      if (preferLatest) eventSynchronization.current.pendingLatest = true;
      return eventSynchronization.current.inFlight;
    }

    const run = (forceLatest: boolean): Promise<void> => {
      const current = queryClient.getQueryData<OpenHandsConversationEventBatch>(eventQueryKey);
      const latestWindowDue = Date.now() - eventSynchronization.current.lastLatestReadAt
        >= ACTIVE_EVENT_LATEST_RECHECK_INTERVAL_MS;
      const cursor = forceLatest || latestWindowDue ? undefined : current?.next_cursor ?? undefined;
      if (!cursor) eventSynchronization.current.lastLatestReadAt = Date.now();

      return api.conversationEvents(workspace.id, scope, cursor, undefined, diagnosticTrigger, signal).then(incoming => {
        if (signal.aborted || eventSynchronization.current.scope !== scope) return;
        queryClient.setQueryData<OpenHandsConversationEventBatch>(eventQueryKey, existing => existing
          ? (() => {
              // A stream frame or another reconciliation may have advanced the
              // cursor while this read was in flight. Never move that progress
              // backwards merely because this older request completed later.
              const cursorUnchanged = existing.next_cursor === cursor;
              return retainConversationPresentation(existing, {
                ...existing,
                ...incoming,
                events: mergeConversationEvents(existing.events, incoming.events),
                next_cursor: cursor
                  ? (cursorUnchanged ? (incoming.next_cursor ?? cursor) : existing.next_cursor)
                  : (incoming.next_cursor ?? existing.next_cursor),
                history_cursor: cursor
                  ? existing.history_cursor ?? incoming.history_cursor
                  : latestHistoryCursor(existing, incoming, historyCacheByScope.current.get(scope)?.pages),
              });
            })()
          : incoming,
        );
        scheduleContextRefreshRef.current(workspace.id, scope);
      }).catch(error => {
        if (signal.aborted) return;
        if (isMissingConversationError(error)) {
          // This path bypasses React Query while a hot-reentry, stream-close,
          // or foreground reconciliation is in flight. It must still treat an
          // authoritative missing binding as terminal, otherwise the closure
          // can keep scheduling 404 event reads after the UI left the session.
          reconcileMissingConversationRef.current(scope);
          return;
        }
        // The next scheduled reconciliation is sufficient. A transient read
        // failure must not clear already-rendered native events.
      }).then(async () => {
        if (signal.aborted || eventSynchronization.current.scope !== scope || !eventSynchronization.current.pendingLatest) return;
        eventSynchronization.current.pendingLatest = false;
        await run(true);
      });
    };

    const synchronization = run(preferLatest).finally(() => {
      if (eventSynchronization.current.scope === scope
        && eventSynchronization.current.inFlight === synchronization) {
        eventSynchronization.current.inFlight = undefined;
      }
    });
    eventSynchronization.current.inFlight = synchronization;
    return synchronization;
  }, [api, eventQueryKey, hydrationFallbackAllowed, queryClient, selected, workspace]);
  const synchronizeConversationEventsRef = useRef(synchronizeConversationEvents);
  synchronizeConversationEventsRef.current = synchronizeConversationEvents;
  useEffect(() => {
    if (!selected?.id || (!trustedHydration?.running && !selectedSubmissionNeedsReadiness) || selectedHydrationPhase !== 'ready') return;
    // `synchronizeConversationEvents` is intentionally rebuilt as the event
    // projection changes. Run this recovery once per successful hydration,
    // rather than turning those normal renders into repeated latest-window
    // reads (and indirect readiness refetches).
    const hydrationKey = `${selected.id}:${trustedHydration?.hydratedAt}`;
    if (hotReentryHydrationKey.current === hydrationKey) return;
    hotReentryHydrationKey.current = hydrationKey;
    void synchronizeConversationEvents(true, 'hot_reentry');
  }, [selected?.id, selectedHydrationPhase, selectedSubmissionNeedsReadiness, synchronizeConversationEvents, trustedHydration?.hydratedAt, trustedHydration?.running]);
  useEffect(() => {
    if (!foregroundRecoverySignal || !pageVisible || !workspace || !selected || !hydrationFallbackAllowed
      || foregroundRecoverySignal === handledForegroundRecoverySignal.current) return;
    handledForegroundRecoverySignal.current = foregroundRecoverySignal;

    // Browsers can suspend both the event cache and the readiness request while
    // a tab is hidden. A stale terminal readiness plus an incomplete cache must
    // not suppress reconciliation: the current Runtime snapshot decides whether
    // the turn ended after the foreground transition.
    forceReadinessRefresh.current = true;
    void synchronizeConversationEvents(true, 'foreground');
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', workspace.id) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-input-readiness', workspace.id, selected.id) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-confirmation', workspace.id, selected.id) });
  }, [foregroundRecoverySignal, host, hydrationFallbackAllowed, pageVisible, queryClient, selected, synchronizeConversationEvents, workspace]);
  // Older native pages are loaded once into volatile browser memory. They do
  // not enter the rendered event projection until the reader reaches the top.
  const historyPrefetchDelayMs = HISTORY_PREFETCH_DELAY_MS;
  const historyRootCursor = eventsQuery.data?.history_cursor ?? undefined;
  const activeHistoryRoot = useRef(historyRootCursor);
  activeHistoryRoot.current = historyRootCursor;
  const messageIndexQuery = useQuery({
    queryKey: sessionQueryKey(host, 'conversation-message-index', workspace?.id, selected?.id, historyRootCursor),
    queryFn: ({ signal }) => api.conversationMessageIndex(workspace!.id, selected!.id, historyRootCursor!, signal),
    enabled: Boolean(pageVisible && hydrationFallbackAllowed && workspace && selected && historyRootCursor),
    // This key names immutable ancestry, not the live tail of the conversation.
    staleTime: Infinity,
    retry: false,
  });
  const indexedHistory = messageIndexQuery.data?.history_cursor === historyRootCursor
    && Array.isArray(messageIndexQuery.data?.messages) ? messageIndexQuery.data.messages : undefined;
  const loadAllHistory = useCallback(async () => {
    if (!workspace || !selected || !pageVisible || !eventsQuery.data?.history_cursor) return;
    const scope = selected.id;
    const historyRootCursor = eventsQuery.data.history_cursor;
    const now = Date.now();
    let cache = historyCacheByScope.current.get(scope);
    if (!cache || cache.rootCursor !== historyRootCursor || (!cache.complete && cache.expiresAt <= now)) {
      cache = {
        rootCursor: historyRootCursor,
        expiresAt: now + HISTORY_MEMORY_CACHE_TTL_MS,
        pages: [],
        complete: false,
      };
      historyCacheByScope.current.set(scope, cache);
      revealedHistoryPageCounts.current.delete(scope);
      historyFailedCursors.current.delete(scope);
      setHistoryCacheRevision(current => current + 1);
    }
    if (cache.complete || historyLoadingScopes.current.has(scope)) return;
    const scopeIsActive = () => activeHistoryScope.current === scope && activeHistoryRoot.current === historyRootCursor;
    const indexJump = () => {
      const pending = pendingHistoryIndexJump.current;
      return pending?.scope === scope && pending.rootCursor === historyRootCursor ? pending : undefined;
    };
    const settleIndexJump = (found: boolean) => {
      const pending = indexJump();
      if (!pending) return;
      pendingHistoryIndexJump.current = undefined;
      pending.resolve(found);
    };
    historyLoadingScopes.current.add(scope);
    const controller = new AbortController();
    historyAbortControllers.current.set(scope, controller);
    setHistoryLoadingBindingId(scope);
    let historyCursor: string | null | undefined = cache.pages.at(-1)?.history_cursor ?? historyRootCursor;
    const seenHistoryCursors = new Set<string>();
    let historyCursorLoop = false;
    try {
      // Keep one page request in flight. A click on an indexed message may
      // skip the background delay until its page is cached.
      while (historyCursor && Date.now() < cache.expiresAt) {
        if (!scopeIsActive() || controller.signal.aborted || document.visibilityState !== 'visible') return;
        // A low-priority page must wait for foreground event recovery; do not
        // launch more history reads while that formal request is stalled.
        while (eventSynchronization.current.inFlight) {
          await eventSynchronization.current.inFlight;
          if (!scopeIsActive() || controller.signal.aborted || document.visibilityState !== 'visible') return;
        }
        const cursor = historyCursor;
        if (seenHistoryCursors.has(cursor)) {
          historyCursorLoop = true;
          throw new Error('读取更早会话记录时，历史分页游标没有推进。');
        }
        seenHistoryCursors.add(cursor);
        const older = await api.conversationEvents(workspace.id, scope, undefined, cursor, undefined, controller.signal);
        if (!scopeIsActive() || controller.signal.aborted) return;
        cache.pages.push(older);
        cache.expiresAt = Date.now() + HISTORY_MEMORY_CACHE_TTL_MS;
        historyCursor = older.history_cursor;
        historyFailedCursors.current.delete(scope);
        setHistoryCacheRevision(current => current + 1);
        const target = indexJump();
        if (target && older.events.some(event => event.id === target.eventId)) settleIndexJump(true);
        if (historyCursor && !indexJump()) await new Promise<void>(resolve => window.setTimeout(resolve, historyPrefetchDelayMs));
      }
      if (!historyCursor) {
        cache.complete = true;
        setHistoryCacheRevision(current => current + 1);
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      if (historyCursorLoop) {
        cache.complete = true;
      } else {
        const previous = historyFailedCursors.current.get(scope);
        const attempts = previous?.rootCursor === historyRootCursor ? previous.attempts + 1 : 1;
        historyFailedCursors.current.set(scope, {
          rootCursor: historyRootCursor,
          attempts,
          retryAt: Date.now() + HISTORY_RETRY_BASE_DELAY_MS * 2 ** Math.min(attempts - 1, 2),
        });
      }
      reportOperationError(scope, error instanceof Error ? error : new Error('读取更早会话记录失败'));
    } finally {
      settleIndexJump(false);
      historyLoadingScopes.current.delete(scope);
      historyAbortControllers.current.delete(scope);
      setHistoryLoadingBindingId(current => current === scope ? undefined : current);
      // A hidden tab can become visible before an aborted request settles.
      // Wake the scheduler after actual completion so that it resumes once.
      setHistoryCacheRevision(current => current + 1);
    }
  }, [api, eventsQuery.data?.history_cursor, historyPrefetchDelayMs, pageVisible, reportOperationError, selected, workspace]);
  const revealNextHistoryPage = useCallback(async (): Promise<OpenHandsConversationEventBatch | undefined> => {
    if (!workspace || !selected || !eventsQuery.data?.history_cursor) return undefined;
    const scope = selected.id;
    const cache = historyCacheByScope.current.get(scope);
    if (!cache || cache.rootCursor !== eventsQuery.data.history_cursor || (!cache.complete && cache.expiresAt <= Date.now())) return undefined;
    const revealed = revealedHistoryPageCounts.current.get(scope) ?? 0;
    const older = cache.pages[revealed];
    if (!older) return undefined;
    const transaction: ConversationHistoryPrepend = {
      id: ++nextHistoryPrependId.current,
      scope,
      phase: 'capture',
    };
    const captured = new Promise<boolean>(resolve => {
      historyPrependWaiters.current.set(transaction.id, { scope, capture: resolve });
    });
    setHistoryPrepend(transaction);
    if (!await captured || activeHistoryScope.current !== scope || activeHistoryRoot.current !== cache.rootCursor) {
      historyPrependWaiters.current.delete(transaction.id);
      setHistoryPrepend(current => current?.id === transaction.id ? undefined : current);
      return undefined;
    }
    queryClient.setQueryData<OpenHandsConversationEventBatch>(eventQueryKey, current => current
      ? { ...current, events: mergeConversationEvents(older.events, current.events) }
      : older,
    );
    revealedHistoryPageCounts.current.set(scope, revealed + 1);
    setHistoryCacheRevision(current => current + 1);
    const restored = new Promise<boolean>(resolve => {
      const waiter = historyPrependWaiters.current.get(transaction.id);
      if (waiter) waiter.restore = resolve;
      else resolve(false);
    });
    setHistoryPrepend({ ...transaction, phase: 'restore' });
    const restoredSuccessfully = await restored;
    setHistoryPrepend(current => current?.id === transaction.id ? undefined : current);
    return restoredSuccessfully ? older : undefined;
  }, [eventQueryKey, eventsQuery.data?.history_cursor, queryClient, selected, workspace]);
  const revealHistoryThrough = useCallback(async (eventId: string): Promise<boolean> => {
    if (!workspace || !selected || !eventsQuery.data?.history_cursor) return false;
    const scope = selected.id;
    const cache = historyCacheByScope.current.get(scope);
    if (!cache || cache.rootCursor !== eventsQuery.data.history_cursor || (!cache.complete && cache.expiresAt <= Date.now())) return false;
    const existing = queryClient.getQueryData<OpenHandsConversationEventBatch>(eventQueryKey);
    if (existing?.events.some(event => event.id === eventId)) return true;
    const targetPage = cache.pages.findIndex(page => page.events.some(event => event.id === eventId));
    if (targetPage < 0) return false;
    while ((revealedHistoryPageCounts.current.get(scope) ?? 0) <= targetPage) {
      const revealed = await revealNextHistoryPage();
      if (!revealed || activeHistoryScope.current !== scope || activeHistoryRoot.current !== cache.rootCursor) return false;
    }
    return true;
  }, [eventQueryKey, eventsQuery.data?.history_cursor, queryClient, revealNextHistoryPage, selected, workspace]);
  const revealIndexedHistoryThrough = useCallback(async (eventId: string): Promise<boolean> => {
    const scope = selected?.id;
    if (!scope || !historyRootCursor || !pageVisible || activeHistoryScope.current !== scope
      || activeHistoryRoot.current !== historyRootCursor) return false;
    const cache = historyCacheByScope.current.get(scope);
    const matchingCache = cache?.rootCursor === historyRootCursor ? cache : undefined;
    if (!matchingCache?.complete && !matchingCache?.pages.some(page => page.events.some(event => event.id === eventId))
      && indexedHistory?.some(message => message.id === eventId)) {
      const found = new Promise<boolean>(resolve => {
        pendingHistoryIndexJump.current?.resolve(false);
        pendingHistoryIndexJump.current = { scope, rootCursor: historyRootCursor, eventId, resolve };
      });
      void loadAllHistory();
      if (!await found || activeHistoryScope.current !== scope || activeHistoryRoot.current !== historyRootCursor) return false;
    }
    return revealHistoryThrough(eventId);
  }, [historyRootCursor, indexedHistory, loadAllHistory, pageVisible, revealHistoryThrough, selected?.id]);
  const requestNextHistoryPage = useCallback(async (): Promise<void> => {
    await revealNextHistoryPage();
  }, [revealNextHistoryPage]);
  useEffect(() => {
    const activeBindingId = selected?.id;
    for (const [bindingId, controller] of historyAbortControllers.current) {
      if (bindingId !== activeBindingId || !pageVisible || historyCacheByScope.current.get(bindingId)?.rootCursor !== historyRootCursor) controller.abort();
    }
    for (const [key, timer] of contextRefreshTimers.current) {
      if (!activeBindingId || !key.endsWith(`:${activeBindingId}`)) {
        window.clearTimeout(timer);
        contextRefreshTimers.current.delete(key);
      }
    }
  }, [historyRootCursor, pageVisible, selected?.id]);
  useEffect(() => () => {
    const pending = pendingHistoryIndexJump.current;
    if (pending?.scope !== selected?.id || pending?.rootCursor !== historyRootCursor) return;
    pendingHistoryIndexJump.current = undefined;
    pending?.resolve(false);
  }, [historyRootCursor, pageVisible, selected?.id]);
  useEffect(() => {
    const bindingId = selected?.id;
    const historyCursor = eventsQuery.data?.history_cursor;
    if (!pageVisible || !bindingId || !historyCursor || historyLoadingScopes.current.has(bindingId)) return;
    const cache = historyCacheByScope.current.get(bindingId);
    const cacheExpired = !cache || cache.rootCursor !== historyCursor || (!cache.complete && cache.expiresAt <= Date.now());
    const failure = historyFailedCursors.current.get(bindingId);
    if (!cacheExpired && failure?.rootCursor === historyCursor && failure.attempts >= HISTORY_RETRY_MAX_ATTEMPTS) return;
    // Exhausted history stays exhausted for this entry cursor. A visibility
    // change or a latest-window refresh must not scan the same branch again.
    if (cache?.rootCursor === historyCursor && cache.complete) return;
    const delay = Math.max(
      historyPrefetchDelayMs,
      failure?.rootCursor === historyCursor ? failure.retryAt - Date.now() : 0,
    );
    const timer = window.setTimeout(() => { void loadAllHistory(); }, Math.max(0, delay));
    return () => window.clearTimeout(timer);
  }, [eventsQuery.data?.history_cursor, historyCacheRevision, historyPrefetchDelayMs, loadAllHistory, pageVisible, selected?.id]);
  const activeScope = selected?.id ?? conversationDraft?.id;
  useEffect(() => {
    if (!selected?.id || !eventsQuery.data) return;
    const formalIds = new Set(eventsQuery.data.events.map(event => event.id));
    const observed = [...localMessageProjections.current.values()].filter(projection => (
      projection.scope === selected.id && !projection.formalEventObserved
      && projection.canonicalEventId && formalIds.has(projection.canonicalEventId)
    ));
    if (!observed.length) return;
    updateLocalMessageProjections(current => {
      for (const projection of observed) current.set(projection.submissionId, { ...projection, formalEventObserved: true });
    });
  }, [eventsQuery.data, localProjectionQuery.data, selected?.id, updateLocalMessageProjections]);
  const activeLocalMessageProjections = useMemo(() => {
    void localMessageProjectionRevision;
    return activeScope
      ? [...(localProjectionQuery.data?.values() ?? [])]
        .filter(item => item.scope === activeScope)
        .map(item => ({ ...item, formalEventIdsAtSubmission: new Set(item.formalEventIdsAtSubmission) }))
      : [];
  }, [activeScope, localMessageProjectionRevision, localProjectionQuery.data]);
  const currentFormalEvents = useMemo(() => {
    const activeScope = selected?.id ?? conversationDraft?.id;
    const preview = immediateFinalReplyPreview;
    const immediatePreview = preview && preview.bindingId === activeScope
      ? [preview.event]
      : [];
    return projectHistoricalAgentReplies(mergeConversationEvents(
      eventsQuery.data?.events ?? [],
      [...scopedLiveEvents.filter(item => item.scope === activeScope).map(item => item.event), ...immediatePreview],
    ));
  }, [conversationDraft?.id, eventsQuery.data?.events, immediateFinalReplyPreview, scopedLiveEvents, selected?.id]);
  useEffect(() => {
    if (!selected?.id || pendingSubmissionConfirmation?.bindingId === selected.id) return;
    const projection = [...localMessageProjections.current.values()].reverse().find(item => (
      item.scope === selected.id && item.state === 'accepted' && item.canonicalEventId
      && (item.confirmationExpiresAt ?? 0) > Date.now()
      && !currentFormalEvents.some(event => event.id === item.canonicalEventId)
    ));
    if (!projection?.canonicalEventId || !projection.confirmationExpiresAt) return;
    setPendingSubmissionConfirmation({
      submissionId: projection.submissionId, bindingId: selected.id,
      cursor: projection.canonicalEventId, expiresAt: projection.confirmationExpiresAt,
    });
  }, [currentFormalEvents, localProjectionQuery.data, pendingSubmissionConfirmation?.bindingId, selected?.id]);
  useEffect(() => {
    if (!immediateFinalReplyPreview || immediateFinalReplyPreview.bindingId !== selected?.id) return;
    const replyRestored = eventsQuery.data?.events.some(event => (
      event.id === immediateFinalReplyPreview.event.id && isOpenHandsAgentReply(event)
    ));
    // An old ready cache must not erase a newly selected completion preview.
    // A fresh hydration remains authoritative even if its branch has changed.
    const freshlyHydrated = trustedHydration
      && trustedHydration.hydratedAt >= immediateFinalReplyPreview.selectedAt;
    if (selectedHydrationPhase === 'ready' && (replyRestored || freshlyHydrated)) setImmediateFinalReplyPreview(undefined);
  }, [eventsQuery.data, immediateFinalReplyPreview, selected?.id, selectedHydrationPhase, trustedHydration]);
  const latestRecoverableGatewayError = useMemo(() => {
    const events = orderOpenHandsConversationEvents(currentFormalEvents);
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const candidate = events[index];
      if (!isRecoverableGatewayFailure(candidate)) continue;
      return events.slice(index + 1).some(event => event.id !== candidate.id)
        ? undefined
        : candidate;
    }
    return undefined;
  }, [currentFormalEvents]);
  const recoverableGatewayErrorIds = useMemo(() => new Set(
    currentFormalEvents
      .filter(isRecoverableGatewayFailure)
      .map(event => event.id)
      .filter(id => !exhaustedRecoveryErrorIds.has(id)),
  ), [currentFormalEvents, exhaustedRecoveryErrorIds]);
  const displayedEvents = useMemo(() => {
    const hiddenBranchIds = eventBranchIdsFromRoots(currentFormalEvents, hiddenEventIds);
    const eventsById = new Map(currentFormalEvents.map(event => [event.id, event]));
    const belongsToHiddenBranch = (event: OpenHandsConversationEvent): boolean => {
      if (hiddenEventIds.size === 0) return false;
      if (hiddenEventIds.has(event.id) || hiddenBranchIds.has(event.id)) return true;
      const visited = new Set<string>();
      let parentId = event.payload.parent_id;
      while (parentId && parentId !== '__root__' && !visited.has(parentId)) {
        if (hiddenEventIds.has(parentId) || hiddenBranchIds.has(parentId)) return true;
        visited.add(parentId);
        parentId = eventsById.get(parentId)?.payload.parent_id;
      }
      return false;
    };
    // A recovered gateway error is hidden, but OpenHands parents the resumed
    // work on that event. Dropping it would cut the formal parent chain and
    // render the continuation as a second, unrelated process, so re-point its
    // children at the hidden event's own parent.
    const bridgedParentIds = new Map(currentFormalEvents
      .filter(event => recoverableGatewayErrorIds.has(event.id) || suppressedRecoveryErrorIds.has(event.id))
      .map(event => [event.id, event.payload.parent_id] as const));
    const resolveVisibleParent = (parentId: string | null | undefined): string | null | undefined => {
      const visited = new Set<string>();
      let current = parentId;
      while (current && bridgedParentIds.has(current) && !visited.has(current)) {
        visited.add(current);
        current = bridgedParentIds.get(current);
      }
      return current;
    };
    const filteredFormalEvents = currentFormalEvents.filter(event => (
      !belongsToHiddenBranch(event)
      && !recoverableGatewayErrorIds.has(event.id)
      && !suppressedRecoveryErrorIds.has(event.id)
    ));
    // Rewrite only the events that actually hang off a hidden error, so every
    // other event keeps its object identity.
    const visibleFormalEvents = bridgedParentIds.size === 0
      ? filteredFormalEvents
      : filteredFormalEvents.map(event => {
        const parentId = event.payload.parent_id;
        if (!parentId || !bridgedParentIds.has(parentId)) return event;
        return { ...event, payload: { ...event.payload, parent_id: resolveVisibleParent(parentId) ?? undefined } };
      });
    return projectLocalMessages(visibleFormalEvents, activeLocalMessageProjections);
  }, [activeLocalMessageProjections, currentFormalEvents, hiddenEventIds, recoverableGatewayErrorIds, suppressedRecoveryErrorIds]);
  const latestGoalEvent = useMemo(() => {
    for (const event of [...currentFormalEvents].reverse()) {
      if (event.payload.goal_status) return event;
    }
    return undefined;
  }, [currentFormalEvents]);
  // "Remove goal" only hides a finished/paused goal's status in this browser so a new
  // one can be set; OpenHands keeps its own goal events, so remember which one is hidden.
  const [dismissedGoalEvents, setDismissedGoalEvents] = useState<Record<string, string>>(() => {
    try { return JSON.parse(localStorage.getItem('flowweave.dismissedGoals') ?? '{}') as Record<string, string>; } catch { return {}; }
  });
  const dismissGoal = useCallback((bindingId: string, eventId: string) => {
    setDismissedGoalEvents(current => {
      const next = { ...current, [bindingId]: eventId };
      try { localStorage.setItem('flowweave.dismissedGoals', JSON.stringify(next)); } catch { /* per-viewer convenience only */ }
      return next;
    });
  }, []);
  const latestGoalStatus = selected && latestGoalEvent && dismissedGoalEvents[selected.id] === latestGoalEvent.id
    ? undefined
    : latestGoalEvent?.payload.goal_status;
  useEffect(() => {
    setGoalModeEnabled(false);
    setReadinessRefreshRequested(false);
  }, [selected?.id]);
  const rewriteAwaitingFormalEvent = activeLocalMessageProjections.some(projection => (
    Boolean(projection.replacedEventId)
    && (!projection.canonicalEventId || !currentFormalEvents.some(event => event.id === projection.canonicalEventId))
  ));
  const cachedHistoryUserMessages = useMemo(() => {
    void historyCacheRevision;
    if (indexedHistory) {
      const loadedIds = new Set(currentFormalEvents.map(event => event.id));
      return indexedHistory.filter(message => !loadedIds.has(message.id));
    }
    const messages = new Map<string, { id: string; content: string }>();
    const cache = selected ? historyCacheByScope.current.get(selected.id) : undefined;
    if (selected && cache && cache.rootCursor === historyRootCursor && (cache.complete || cache.expiresAt > Date.now())) {
      const revealed = revealedHistoryPageCounts.current.get(selected.id) ?? 0;
      // Pages are fetched newest first, and the revealed pages are the prefix.
      for (let i = cache.pages.length - 1; i >= revealed; i--) {
        for (const event of cache.pages[i].events) {
          const content = userMessagePreviewContent(event);
          if (content !== undefined) messages.set(event.id, { id: event.id, content });
        }
      }
    }
    return [...messages.values()];
  }, [currentFormalEvents, historyCacheRevision, historyRootCursor, indexedHistory, selected]);
  const cachedHistoryMarkerCount = cachedHistoryUserMessages.length;
  const inConversationSearchEvents = useMemo(() => {
    void historyCacheRevision;
    const events = new Map(displayedEvents.map(event => [event.id, event]));
    if (selected && eventsQuery.data?.history_cursor) {
      const cache = historyCacheByScope.current.get(selected.id);
      if (cache?.rootCursor === eventsQuery.data.history_cursor && (cache.complete || cache.expiresAt > Date.now())) {
        for (const page of cache.pages) {
          for (const event of page.events) events.set(event.id, event);
        }
      }
    }
    return orderOpenHandsConversationEvents([...events.values()]);
  }, [displayedEvents, eventsQuery.data?.history_cursor, historyCacheRevision, selected]);
  useEffect(() => {
    setInConversationSearchLocation(current => current?.bindingId === selected?.id ? current : undefined);
  }, [selected?.id]);
  const revealSearchHistory = useRef(revealHistoryThrough);
  revealSearchHistory.current = revealHistoryThrough;
  const locateInConversationSearch = useCallback((hit: InConversationSearchHit | undefined) => {
    const bindingId = selected?.id;
    if (!bindingId || activeHistoryScope.current !== bindingId) return;
    setInConversationSearchLocation(hit ? { bindingId, ...hit } : undefined);
    if (hit) void revealSearchHistory.current(hit.eventId);
  }, [selected?.id]);
  const hasCachedOlderHistory = useMemo(() => {
    void historyCacheRevision;
    if (!selected || !eventsQuery.data?.history_cursor) return false;
    const cache = historyCacheByScope.current.get(selected.id);
    if (!cache || cache.rootCursor !== eventsQuery.data.history_cursor || (!cache.complete && cache.expiresAt <= Date.now())) return false;
    return (revealedHistoryPageCounts.current.get(selected.id) ?? 0) < cache.pages.length;
  }, [eventsQuery.data?.history_cursor, historyCacheRevision, selected]);
  const latestFormalUserEventId = [...currentFormalEvents].reverse().find(event => event.event_type === 'MESSAGE'
    && ['user', 'human'].includes(String(event.payload.source ?? '').toLowerCase()))?.id;
  // The selected conversation has the authoritative formal event tree in the
  // browser. Once its latest user turn has a durable final reply / FinishAction
  // / ERROR descendant, close the foreground controls immediately; do not wait
  // for a later readiness poll or the sidebar's background activity sweep.
  const selectedFormalTurnFinished = Boolean(
    latestFormalUserEventId && hasFinishedTurn(currentFormalEvents, latestFormalUserEventId),
  );
  // The POST acknowledgement names the new formal user event before the next
  // bounded event window can contain it. Do not let the completed preceding
  // turn (or its cached idle readiness) close this foreground turn in that
  // handoff. The bridge is restricted to the current submission and ends as
  // soon as its formal event is visible or the bounded confirmation expires.
  const currentForegroundTurn = foregroundTurn?.bindingId === selected?.id ? foregroundTurn : undefined;
  const foregroundTurnPending = Boolean(
    currentForegroundTurn && (!currentForegroundTurn.cursor || !hasFinishedTurn(currentFormalEvents, currentForegroundTurn.cursor)),
  );
  const foregroundDeliveryPending = rewriteAwaitingFormalEvent || Boolean(
    activeLocalMessageProjections.some(projection => projection.state === 'submitting')
    || (
      pendingSubmissionConfirmation?.bindingId === selected?.id
      && !currentFormalEvents.some(event => event.id === pendingSubmissionConfirmation?.cursor)
    ),
  );
  // A failed native Conversation can have no final reply at all after a tool
  // failure/restart. Historical activity is not evidence that it still runs.
  // Preserve only the current POST-to-formal-event handoff and ignore a failed
  // readiness snapshot that predates this browser's new submission.
  const reconnectingCurrentConversation = flowWeaveReconnect?.bindingId === selected?.id;
  const readinessObservedAfterSubmission = !foregroundTurnPending || (readinessSynchronization.current.scope === selected?.id
    && (readinessSynchronization.current.lastObservedRequestAt ?? 0) > currentForegroundTurn!.submittedAt);
  const nativeFailureSettled = !reconnectingCurrentConversation && nativeTurnFailed && !foregroundDeliveryPending
    && readinessObservedAfterSubmission;
  // ask_user parks the native run in waiting_for_user_input without a final
  // reply, FinishAction or error, so the formal turn never "finishes". The
  // native state is the evidence the agent stopped: settle the foreground turn
  // the same way as a failure, once readiness postdates this tab's submission.
  const nativeAwaitingUserInputSettled = !reconnectingCurrentConversation && !foregroundDeliveryPending
    && inputReadinessQuery.data?.ready === true
    && nativeExecutionStatus?.trim().toLowerCase() === 'waiting_for_user_input'
    && readinessObservedAfterSubmission;
  const foregroundSubmissionAwaitingFormalEvent = !nativeFailureSettled && !nativeAwaitingUserInputSettled
    && (foregroundTurnPending || foregroundDeliveryPending);
  // A recovered local pointer may still name an older branch. Resolve formal
  // completion from the latest user turn; the submission bridge above owns
  // new messages until their acknowledged formal event becomes readable.
  const activeFormalTurnId = latestFormalUserEventId;
  const activeFormalTurnFinished = Boolean(
    activeFormalTurnId && hasFinishedTurn(currentFormalEvents, activeFormalTurnId),
  );
  const activeFormalTurnUnfinished = Boolean(
    activeFormalTurnId && !activeFormalTurnFinished,
  );
  const activeFormalTurnInterrupted = Boolean(
    activeFormalTurnId && hasInterruptedTurn(currentFormalEvents, activeFormalTurnId),
  );
  const currentFormalTurnFinished = !foregroundSubmissionAwaitingFormalEvent && (activeFormalTurnId
    ? activeFormalTurnFinished
    : selectedFormalTurnFinished);
  const bootstrapPresentationScope = selected?.id
    ? bootstrapPresentationScopes.current.get(selected.id)
    : undefined;
  const activeFormalTurnHasRuntimeActivity = Boolean(
    activeFormalTurnId && hasNonTerminalRuntimeActivityForTurn(currentFormalEvents, activeFormalTurnId),
  );
  const nativeTurnIdle = nativeExecutionStatus?.trim().toLowerCase() === 'idle';
  const terminalSyncTurnKey = selected && nativeTurnTerminal && activeFormalTurnUnfinished && activeFormalTurnId
    && !nativeAwaitingUserInputSettled
    && (!nativeTurnIdle || runningConversationIds.has(selected.id))
    ? `${selected.id}:${activeFormalTurnId}`
    : undefined;
  const terminalEventReconciliationActive = Boolean(terminalSyncTurnKey && terminalSyncTurnKey !== expiredTerminalSyncTurnKey);
  // A stale terminal readiness may arrive before the Runtime has exposed its
  // current branch. A formal process event or the server activity projection
  // is stronger evidence that this turn still runs, while the bounded
  // reconciliation window protects the no-event handoff without hiding a
  // genuine terminal state indefinitely. A newly forked native Conversation
  // starts idle, so its copied process events require catalog evidence before
  // they can reopen the copied turn.
  const foregroundTurnStillRunning = foregroundSubmissionAwaitingFormalEvent
    || (activeFormalTurnUnfinished && (
      (!nativeTurnTerminal && activeFormalTurnHasRuntimeActivity)
      || runningConversationIds.has(selected?.id ?? '')
      || terminalEventReconciliationActive
    ));
  // A paused snapshot can arrive from an older Runtime read while the batched
  // activity catalog or formal branch already proves this turn is still live.
  // A formal InterruptEvent is stronger evidence: it is emitted by OpenHands
  // only after it has transitioned the Conversation to PAUSED.
  const explicitPauseTransition = turnState === 'pausing' || turnState === 'paused';
  const pausedStateConflictsWithRunningEvidence = Boolean(
    !nativeFailureSettled
    && !activeFormalTurnInterrupted
    && !currentFormalTurnFinished
    && !explicitPauseTransition
    && nativeExecutionStatus?.trim().toLowerCase() === 'paused'
    && (activeFormalTurnHasRuntimeActivity || runningConversationIds.has(selected?.id ?? '')),
  );
  // A draft has no native Conversation until its first bootstrap request is
  // actually in flight. Route/query cleanup for the previously selected
  // binding can lag behind opening the draft, so this guard belongs at the
  // state source rather than only in later presentation components.
  const idleUncreatedConversationDraft = Boolean(
    conversationDraft
    && pendingBootstrap?.draft.id !== conversationDraft.id,
  );
  const streamCompletionAcknowledged = streamCompletedBindingId === selected?.id;
  const effectiveTurnState: TurnState = idleUncreatedConversationDraft || nativeFailureSettled || nativeAwaitingUserInputSettled || streamCompletionAcknowledged
    ? 'idle'
    : reconnectingCurrentConversation
      ? 'reconnecting'
      : turnState === 'pausing' || turnState === 'resuming'
        ? turnState
      : currentFormalTurnFinished
        ? 'idle'
        : pausedStateConflictsWithRunningEvidence
          ? 'running'
          : turnState === 'paused' || nativeExecutionStatus?.trim().toLowerCase() === 'paused'
            ? 'paused'
            : foregroundTurnStillRunning || nativeTurnRunning
              ? 'running'
              : nativeTurnTerminal
                ? 'idle'
                : turnState;
  useEffect(() => {
    if (!pausedStateConflictsWithRunningEvidence || !selected) return;
    forceReadinessRefresh.current = true;
    void queryClient.invalidateQueries({
      queryKey: sessionQueryKey(host, 'conversation-input-readiness', workspace?.id, selected.id),
      exact: true,
    });
  }, [host, pausedStateConflictsWithRunningEvidence, queryClient, selected, workspace?.id]);

  // The browser queue contains only messages that have not started delivery.
  // Once a request starts, the optimistic conversation event owns its display.
  const visibleQueuedMessages = queuedMessages.filter(message => message.scope === selected?.id);
  const isGenerating = effectiveTurnState === 'running' || effectiveTurnState === 'pausing' || effectiveTurnState === 'resuming' || effectiveTurnState === 'reconnecting';
  const streamEnabled = Boolean(
    selected
    && !familyDeletionPending
    && (runtime?.write_available || selected.write_available)
    && isGenerating,
  );
  useEffect(() => {
    if (!pendingSubmissionConfirmation) return;
    if (selected?.id !== pendingSubmissionConfirmation.bindingId
      || currentFormalEvents.some(event => event.id === pendingSubmissionConfirmation.cursor)) {
      setPendingSubmissionConfirmation(undefined);
      return;
    }
    const remaining = pendingSubmissionConfirmation.expiresAt - Date.now();
    if (remaining <= 0) {
      setPendingSubmissionConfirmation(undefined);
      return;
    }
    const timer = window.setTimeout(() => setPendingSubmissionConfirmation(current => (
      current?.submissionId === pendingSubmissionConfirmation.submissionId ? undefined : current
    )), remaining);
    return () => window.clearTimeout(timer);
  }, [currentFormalEvents, pendingSubmissionConfirmation, selected?.id]);
  useEffect(() => {
    const completedForegroundTurn = foregroundTurn;
    if (!completedForegroundTurn?.cursor) return;
    if (currentFormalEvents.some(event => event.id === completedForegroundTurn.cursor)
      && hasFinishedTurn(currentFormalEvents, completedForegroundTurn.cursor)) {
      setForegroundTurn(current => current?.submissionId === completedForegroundTurn.submissionId ? undefined : current);
    }
  }, [currentFormalEvents, foregroundTurn]);
  const submissionConfirmationPending = pendingSubmissionConfirmation?.bindingId === selected?.id;
  useEffect(() => {
    if (!submissionConfirmationPending || !selected?.id || !pendingSubmissionConfirmation) return;
    const retryDeadline = Math.min(
      pendingSubmissionConfirmation.expiresAt,
      Date.now() + SUBMISSION_EVENT_CONFIRMATION_RETRY_WINDOW_MS,
    );
    let cancelled = false;
    let timer: number | undefined;
    const reconcile = () => {
      if (cancelled || Date.now() >= retryDeadline) return;
      void synchronizeConversationEventsRef.current(true, 'submission_confirmation').finally(() => {
        if (!cancelled && Date.now() < retryDeadline) {
          timer = window.setTimeout(reconcile, SUBMISSION_EVENT_CONFIRMATION_RETRY_INTERVAL_MS);
        }
      });
    };
    reconcile();
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [pendingSubmissionConfirmation, selected?.id, submissionConfirmationPending]);
  const selectedCondensing = Boolean(selected && (
    condensationStatus?.bindingId === selected.id || condensingConversationIds.has(selected.id)
  ));
  const latestNativeCondensationEvent = useMemo(() => [...displayedEvents].reverse().find(event => (
    event.event_type === 'CONDENSATION_REQUESTED'
      || event.event_type === 'CONDENSATION_COMPLETED'
  )), [displayedEvents]);
  useEffect(() => {
    if (!condensationStatus || condensationStatus.bindingId !== selected?.id) return;
    // A native condensation is complete only after its formal Condensation
    // event arrives. Error events remain ordinary event history; a rejected
    // request is surfaced by the persisted task result below instead.
    const hasNewCompletionEvent = Boolean(latestNativeCondensationEvent
      && !condensationStatus.existingEventIds.has(latestNativeCondensationEvent.id)
      && latestNativeCondensationEvent.event_type === 'CONDENSATION_COMPLETED');
    const latestTask = condensationTasks.get(selected.id);
    const currentTaskFailed = Boolean(condensationStatus.taskId
      && latestTask?.task_id === condensationStatus.taskId
      && latestTask.state === 'DEAD');
    if (!hasNewCompletionEvent && !currentTaskFailed) return;
    setCondensationStatus(undefined);
    const condensationFailureMessage: Record<string, string> = {
      runtime_rate_limited: '上下文压缩请求被运行时限流，请稍后重试。',
      runtime_service_unavailable: '上下文压缩运行时暂不可用，请稍后重试。',
      runtime_auth_failed: '上下文压缩运行时认证失败，请检查运行时凭据后重试。',
      runtime_request_rejected: '上下文压缩请求被运行时拒绝，未执行摘要。',
      runtime_response_invalid: '上下文压缩运行时返回了无效响应，未执行摘要。',
      runtime_timeout_unknown: '上下文压缩请求超时，结果未知；系统已避免自动重试，请先刷新事件后再决定是否重试。',
      runtime_connection_unknown: '上下文压缩连接中断，结果未知；系统已避免自动重试，请先刷新事件后再决定是否重试。',
      runtime_unavailable_unknown: '上下文压缩运行时不可用，结果未知；系统已避免自动重试，请先刷新事件后再决定是否重试。',
      runtime_unknown: '上下文压缩运行时发生未知错误，请查看诊断日志后重试。',
    };
    const failureReason = latestTask?.failure_reason ?? '';
    // A native terminal event can be deliberately generic to avoid exposing
    // provider errors. Prefer the task's independently persisted safe reason
    // whenever it is available, including beside that generic event.
    const failureMessage = condensationFailureMessage[failureReason];
    if (failureMessage || !hasNewCompletionEvent) {
      reportOperationError(
        selected.id,
        new Error(failureMessage ?? 'OpenHands 未能完成上下文压缩，请稍后重试。'),
      );
    }
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', workspace?.id) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-context', workspace?.id, selected.id) });
  }, [condensationStatus, condensationTasks, host, latestNativeCondensationEvent, queryClient, reportOperationError, selected?.id, workspace?.id]);
  const searchTargetAttempts = useRef(0);
  useEffect(() => {
    if (!conversationSearchTargetEventId || !selected) { searchTargetAttempts.current = 0; return; }
    if (conversationSearchTargetBindingId.current && conversationSearchTargetBindingId.current !== selected.id) return;
    const targetEventId = conversationSearchTargetEventId;
    const target = Array.from(document.querySelectorAll<HTMLElement>('[data-conversation-event-id]')).find(
      item => item.dataset.conversationEventId === targetEventId,
    );
    const surface = target?.closest<HTMLElement>('.conversation-surface');
    if (!target || !surface) {
      void revealHistoryThrough(targetEventId);
      // The target can be inside a folded process that opens a render later, which changes
      // no event data, so nothing would call this effect again. Look again shortly, bounded.
      if (searchTargetAttempts.current >= 200) { searchTargetAttempts.current = 0; setConversationSearchTargetEventId(undefined); return; }
      searchTargetAttempts.current += 1;
      const retry = window.setTimeout(() => setSearchTargetRetry(count => count + 1), 50);
      return () => window.clearTimeout(retry);
    }
    searchTargetAttempts.current = 0;
    setConversationSearchTargetEventId(undefined);
    // Unfolding a process changes the page height, so the position measured now can be stale
    // a frame later. Measure after layout settles and correct once more if it moved.
    const scrollToTarget = (behavior: ScrollBehavior) => {
      const top = target.getBoundingClientRect().top - surface.getBoundingClientRect().top + surface.scrollTop - 28;
      surface.scrollTo({ top: Math.max(0, top), behavior });
    };
    // Restart the highlight even when the same element was highlighted a moment ago.
    target.classList.remove('conversation-search-target');
    void target.offsetWidth;
    target.classList.add('conversation-search-target');
    window.setTimeout(() => target.classList.remove('conversation-search-target'), 2_600);
    requestAnimationFrame(() => {
      scrollToTarget('auto');
      requestAnimationFrame(() => scrollToTarget('smooth'));
    });
  }, [conversationSearchTargetEventId, displayedEvents, historyCacheRevision, revealHistoryThrough, searchTargetRetry, selected]);
  const locatePlanAttempts = useRef(0);
  const [locatePlanTick, setLocatePlanTick] = useState(0);
  useEffect(() => {
    if (!locatePlanId || !selected) return;
    const result = displayedEvents.find(event => event.event_type === 'TOOL_RESULT' && typeof event.payload.tool_call_id === 'string' && String(event.payload.content ?? '').includes(locatePlanId));
    const callId = result?.payload.tool_call_id as string | undefined;
    const target = callId ? Array.from(document.querySelectorAll<HTMLElement>('[data-tool-call-id]')).find(item => item.dataset.toolCallId === callId) : undefined;
    const surface = target?.closest<HTMLElement>('.conversation-surface');
    if (!target || !surface) {
      if (locatePlanAttempts.current >= 40) return;
      locatePlanAttempts.current += 1;
      // Completed work is folded and its rows are not mounted; open them one at a time until found.
      if (result) document.querySelector<HTMLElement>('details.conversation-process-summary:not([open]) > summary')?.click();
      const retry = window.setTimeout(() => setLocatePlanTick(count => count + 1), 250);
      return () => window.clearTimeout(retry);
    }
    locatePlanAttempts.current = 0;
    for (let node: HTMLElement | null = target.parentElement; node; node = node.parentElement) if (node instanceof HTMLDetailsElement) node.open = true;
    target.classList.remove('conversation-search-target');
    void target.offsetWidth;
    target.classList.add('conversation-search-target');
    window.setTimeout(() => target.classList.remove('conversation-search-target'), 2_600);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const top = target.getBoundingClientRect().top - surface.getBoundingClientRect().top + surface.scrollTop - 28;
      surface.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
    }));
  }, [displayedEvents, locatePlanId, locatePlanTick, selected]);
  // A draft has no OpenHands Conversation or event branch yet. It must never
  // inherit execution/readiness state from the previously selected binding.
  // The sole exception is its own first-message bootstrap, which explicitly
  // owns the transition from draft to a created Conversation.
  const uncreatedConversationDraft = idleUncreatedConversationDraft;
  const activeNativeTurnId = activeTurnEventId ?? latestUnfinishedUserEventId(displayedEvents);
  const unfinishedFormalTurnId = latestUnfinishedUserEventId(displayedEvents);
  const hasUnfinishedFormalTurn = !uncreatedConversationDraft && Boolean(unfinishedFormalTurnId);
  // Keep the presentation aliases near the task-plan logic below. The
  // completed formal tree was already used above to close foreground controls.
  const latestFormalTurnFinished = currentFormalTurnFinished;
  const finalReplyAwaitingNativeCompletion = nativeTurnRunning
    && Boolean(activeNativeTurnId && hasAssistantReplyForTurn(displayedEvents, activeNativeTurnId));
  // Readiness owns interaction controls, but it may briefly report idle before
  // the formal terminal event is readable. Keep active turns visually stable;
  // initial native-state hydration is rendered separately as loading.
  const conversationActivity = useMemo(() => uncreatedConversationDraft
    ? { state: 'idle' as const, active: false }
    : {
        state: selectedCondensing ? 'running' as const : effectiveTurnState,
        active: selectedCondensing || effectiveTurnState === 'running' || effectiveTurnState === 'pausing' || effectiveTurnState === 'resuming' || effectiveTurnState === 'reconnecting',
      }, [effectiveTurnState, selectedCondensing, uncreatedConversationDraft]);
  // OpenHands writes the Judge's verdict (goal active, verdict incomplete) when a
  // round ends and before the next one starts, so the loop is known to continue
  // while the run itself already reads finished. Keep the conversation active
  // for that gap instead of settling into a final state and jumping back.
  const goalLoopContinues = latestGoalStatus?.active === true
    && effectiveTurnState !== 'paused'
    && effectiveTurnState !== 'pausing'
    && !activeFormalTurnInterrupted;
  const conversationVisuallyActive = !uncreatedConversationDraft && !nativeFailureSettled && (goalLoopContinues || !streamCompletionAcknowledged) && (
    goalLoopContinues
    || conversationActivity.active
    || (
      effectiveTurnState !== 'paused'
      && !nativeTurnTerminal
      && runningConversationIds.has(selected?.id ?? '')
      && !latestFormalTurnFinished
    )
    || (
      hydrationFallbackAllowed
      && effectiveTurnState !== 'paused'
      && hasUnfinishedFormalTurn
      && (!nativeTurnTerminal || terminalEventReconciliationActive)
    )
  );
  // Keep an unfinished task plan mounted through native terminal-event
  // reconciliation so the composer dock cannot collapse during that handoff.
  const taskPlanLayoutActive = !uncreatedConversationDraft && !nativeFailureSettled && !streamCompletionAcknowledged && (conversationVisuallyActive || (
    hasUnfinishedFormalTurn
    && (!nativeTurnTerminal || terminalEventReconciliationActive)
  ));
  const latestDisplayedEvent = displayedEvents.at(-1);
  useEffect(() => {
    setModelRetryStatus(undefined);
    setStreamCompletedBindingId(undefined);
  }, [selected?.id]);
  const emptyResponseRecoveryActive = conversationActivity.state === 'running'
    && Boolean(latestDisplayedEvent && isOpenHandsEmptyResponseRecovery(latestDisplayedEvent));
  useEffect(() => {
    // The OpenHands readiness read can briefly (or after a missed stream
    // transition, persistently) report idle before it has observed the
    // descendant TaskAction. A formal unfinished user turn and its native
    // cursor prove there is still an active branch to reconcile. Keep this
    // read-only recovery alive without changing the displayed execution state.
    const recoverUnfinishedTurn = hasUnfinishedFormalTurn
      && !latestFormalTurnFinished
      && (!nativeTurnTerminal || terminalEventReconciliationActive);
    if (!workspace || !selected || !(isGenerating || recoverUnfinishedTurn || selectedCondensing) || !pageVisible) return;
    let cancelled = false;
    let timer: number | undefined;
    const recover = async () => {
      if (cancelled) return;
      // A live WebSocket can be silently wedged. When no cursor is available,
      // read the bounded latest page instead of waiting for Pause/Resume to
      // accidentally force a full UI refresh.
      await synchronizeConversationEvents();
      if (!cancelled) timer = window.setTimeout(() => { void recover(); }, ACTIVE_EVENT_RECOVERY_INTERVAL_MS);
    };
    timer = window.setTimeout(() => { void recover(); }, ACTIVE_EVENT_RECOVERY_INTERVAL_MS);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [eventsQuery.data?.next_cursor, hasUnfinishedFormalTurn, isGenerating, latestFormalTurnFinished, nativeTurnTerminal, pageVisible, selected, selectedCondensing, synchronizeConversationEvents, terminalEventReconciliationActive, workspace]);
  const sessionFileChanges = useMemo(() => workspaceFileChanges(displayedEvents), [displayedEvents]);
  const openChangesReview = useCallback((changes: WorkspaceFileChange[]) => {
    if (!changes.length) return;
    setReviewChanges(changes);
    setReviewRequestId(randomId());
    setDrawerOpen(true);
  }, [setDrawerOpen]);
  const openSourceLocation = useCallback((path: string, line: number) => {
    setSourceLocationRequest({ key: randomId(), path, line });
    setDrawerOpen(true);
  }, [setDrawerOpen]);
  const runtimeTasks = useMemo(
    () => runtimeTasksFromEvents(displayedEvents, eventsQuery.data?.task_usage ?? [], eventsQuery.data?.task_control ?? [])
      .map(task => nativeFailureSettled && task.status === 'RUNNING'
        ? { ...task, parentTerminal: task.parentTerminal ?? {} }
        : task),
    [displayedEvents, eventsQuery.data?.task_control, eventsQuery.data?.task_usage, nativeFailureSettled],
  );
  const sessionAttachments = useMemo(() => {
    const byPath = new Map<string, AgentAttachment>();
    for (const event of displayedEvents) {
      if (event.event_type !== 'MESSAGE' || !Array.isArray(event.payload.attachments)) continue;
      for (const attachment of event.payload.attachments) byPath.set(attachment.path, attachment);
    }
    return [...byPath.values()];
  }, [displayedEvents]);
  const drawerAttachments = useMemo(() => {
    const byPath = new Map(sessionAttachments.map(attachment => [attachment.path, attachment]));
    for (const attachment of attachments) byPath.set(attachment.path, attachment);
    return [...byPath.values()];
  }, [attachments, sessionAttachments]);
  const drawerWorkspaceRoot = selected?.working_directory
    ?? (selected?.work_directory_id
      ? workDirectories.find(directory => directory.id === selected.work_directory_id)?.current_version.working_directory
      : undefined)
    ?? (conversationDraft?.workDirectoryId
      ? workDirectories.find(directory => directory.id === conversationDraft.workDirectoryId)?.current_version.working_directory
      : undefined)
    ?? workDirectoriesQuery.data?.root.working_directory;
  const drawerSources = useMemo(() => {
    const byId = new Map(userProvidedSources(displayedEvents).map(source => [source.id, source]));
    for (const source of agentOutputSources(displayedEvents, drawerWorkspaceRoot)) byId.set(source.id, source);
    for (const attachment of attachments) {
      const id = `attachment:${attachment.path}`;
      if (byId.has(id)) continue;
      byId.set(id, {
        id,
        kind: attachment.mime_type.startsWith('image/') ? 'image' : 'file',
        origin: 'input',
        label: attachment.filename,
        attachment,
        pending: true,
      });
    }
    return [...byId.values()];
  }, [attachments, displayedEvents, drawerWorkspaceRoot]);
  // Every image already shown in this conversation, in order, so the preview can step through them.
  const previewGallery = useMemo<ConversationFilePreviewRequest[]>(() => {
    const items: ConversationFilePreviewRequest[] = [];
    const seen = new Set<string>();
    for (const attachment of sessionAttachments) {
      if (!attachment.mime_type.startsWith('image/') || seen.has(attachment.path)) continue;
      seen.add(attachment.path);
      items.push({
        key: `gallery:${attachment.path}`, kind: 'workspace', path: attachment.path, filename: attachment.filename,
        mimeType: attachment.mime_type, imageDataUrl: attachment.image_data_url, attachment,
        previewBindingId: selected?.id,
      });
    }
    return items;
  }, [selected?.id, sessionAttachments]);
  const previewAttachment = useCallback((attachment: AgentAttachment, previewBindingId?: string, childParentId?: string, previewWorkingDirectory?: string) => {
    if (childParentId && attachment.image_data_url && /^https?:/i.test(attachment.path)) {
      setFilePreviewRequest({ key: randomId(), kind: 'image', filename: attachment.filename, url: attachment.image_data_url });
      return;
    }
    setFilePreviewRequest({
      key: randomId(),
      kind: 'workspace',
      path: attachment.path,
      filename: attachment.filename,
      mimeType: attachment.mime_type,
      imageDataUrl: attachment.image_data_url,
      attachment,
      previewBindingId,
      childParentId,
      previewWorkingDirectory,
      draftAttachmentOwnerId: previewBindingId ? undefined : conversationDraft?.id,
    });
  }, [conversationDraft?.id]);
  const quoteChildResult = useCallback((parentId: string, result: { source_binding_id: string; source_event_id: string; content: string }) => {
    if (!workspace) return;
    const snapshot = composerDraftsByScope.current.get(parentId)
      ?? readConversationComposerDraft(conversationComposerDraftStorageKey(host.id, workspace.id, parentId));
    const reference: ConversationReference = { eventId: result.source_event_id, sourceBindingId: result.source_binding_id, content: result.content };
    const next = { ...snapshot, references: [...snapshot.references.filter(item => item.eventId !== reference.eventId || item.sourceBindingId !== reference.sourceBindingId), reference] };
    composerDraftsByScope.current.set(parentId, next);
    persistComposerDraft(parentId);
    if (activeComposerScope.current === parentId) setReferences(next.references);
  }, [host.id, persistComposerDraft, workspace]);
  const composerAttachmentImageUrl = useCallback((attachment: AgentAttachment) => {
    if (attachment.image_data_url) return attachment.image_data_url;
    const isImage = attachment.mime_type.startsWith('image/') || /\.(?:avif|gif|jpe?g|png|svg|webp)$/i.test(attachment.filename);
    if (!workspace || !isImage) return undefined;
    return fileUrl(workspace.id, attachment.path, {
      bindingId: selected?.id,
      workDirectoryId: selected ? undefined : conversationDraft?.workDirectoryId,
      draftAttachmentOwnerId: selected ? undefined : conversationDraft?.id,
      includeHidden: true,
      download: false,
    });
  }, [conversationDraft?.id, conversationDraft?.workDirectoryId, fileUrl, selected, workspace]);
  const insertAttachmentAlias = useCallback((attachment: AgentAttachment) => {
    const index = attachments.findIndex(item => item.path === attachment.path);
    if (index < 0) return;
    composerRef.current?.insert(`@附件${index + 1}`);
  }, [attachments]);
  const insertWorkspaceReferenceAlias = useCallback((reference: AgentWorkspaceReference) => {
    const index = workspaceReferences.findIndex(item => workspaceReferenceKey(item) === workspaceReferenceKey(reference));
    if (index < 0) return;
    composerRef.current?.insert(`@本地文件${index + 1}`);
  }, [workspaceReferences]);
  const previewWorkspaceReference = useCallback((reference: AgentWorkspaceReference) => {
    setFilePreviewRequest({
      key: randomId(),
      kind: 'workspace',
      path: reference.path,
      filename: reference.display_name || reference.path.split('/').filter(Boolean).at(-1) || reference.path,
    });
  }, []);
  const previewCandidateFile = useCallback((fieldKey: string, relativePath: string) => {
    if (!workspace || !candidateOutputUrl) return;
    setFilePreviewRequest({
      key: randomId(),
      kind: 'candidate',
      filename: relativePath.split('/').at(-1) || relativePath,
      url: candidateOutputUrl(workspace.id, fieldKey, relativePath),
      fieldKey,
      relativePath,
    });
  }, [candidateOutputUrl, workspace]);
  const openPreviewInTab = useCallback((request: ConversationFilePreviewRequest, htmlDocument?: string, sourceUrl?: string) => {
    if (request.kind === 'image') return;
    setFilePreviewRequest(undefined);
    if (request.kind === 'workspace' && isHtmlPreviewable(request.path, request.mimeType) && htmlDocument) {
      setHtmlPreviewRequest({ key: randomId(), filename: request.filename, document: htmlDocument, sourceUrl });
    } else if (request.kind === 'candidate') {
      setCandidatePreviewRequest({ key: randomId(), filename: request.filename, url: request.url });
    } else if (request.kind === 'directory') {
      setAttachmentRequest({ key: randomId() });
    } else {
      setAttachmentRequest(request.attachment
        ? { key: randomId(), attachment: request.attachment, showHiddenFiles: true }
        : { key: randomId(), attachment: { filename: request.filename, mime_type: request.mimeType ?? '', byte_size: 0, path: request.path } });
    }
    setDrawerOpen(true);
  }, [setDrawerOpen]);
  const reconcileMissingConversation = useCallback((bindingId: string) => {
    if (!workspace || reconciledMissingConversationIds.current.has(bindingId)) return;
    reconciledMissingConversationIds.current.add(bindingId);
    setConfirmedMissingConversationIds(current => current.has(bindingId)
      ? current
      : new Set(current).add(bindingId));
    const nextConversation = conversations.find(item => item.id !== bindingId);
    const resources = [
      'conversation',
      'conversation-hydration-request',
      'conversation-trusted-hydration',
      'conversation-events',
      'conversation-input-readiness',
      'conversation-context',
      'conversation-confirmation',
      'workspace-details',
      'workspace-reference-index',
      'workspace-directory',
      'workspace-git-repositories',
      'workspace-git-summary-repositories',
      'workspace-git-branch-repositories',
      'workspace-git-log',
      'workspace-git-changes',
      'conversation-file-preview',
      'file-preview',
    ];
    for (const resource of resources) {
      const queryKey = sessionQueryKey(host, resource, workspace.id, bindingId);
      void queryClient.cancelQueries({ queryKey, exact: false });
      queryClient.removeQueries({ queryKey, exact: false });
    }
    if (eventSynchronization.current.scope === bindingId) {
      eventSynchronization.current = { pendingLatest: false, lastLatestReadAt: 0 };
    }
    if (readinessSynchronization.current.scope === bindingId) {
      readinessSynchronization.current = { lastRequestAt: 0 };
    }
    hotReentryHydrationKey.current = hotReentryHydrationKey.current?.startsWith(`${bindingId}:`)
      ? undefined
      : hotReentryHydrationKey.current;
    historyAbortControllers.current.get(bindingId)?.abort();
    historyAbortControllers.current.delete(bindingId);
    historyLoadingScopes.current.delete(bindingId);
    historyFailedCursors.current.delete(bindingId);
    historyCacheByScope.current.delete(bindingId);
    queryClient.removeQueries({ queryKey: sessionQueryKey(host, 'conversation-message-index', workspace.id, bindingId) });
    conversationScrollSnapshots.current.delete(bindingId);
    revealedHistoryPageCounts.current.delete(bindingId);
    trustedHydrations.current.delete(bindingId);
    composerDraftsByScope.current.delete(bindingId);
    conversationDraftsByScope.current.delete(bindingId);
    try {
      window.localStorage.removeItem(conversationComposerDraftStorageKey(host.id, workspace.id, bindingId));
    } catch { /* Explicit conversation deletion also discards its browser recovery. */ }
    clearConversationSnapshots(host.id, workspace.id, bindingId);
    deferredFormalUserEvents.current.forEach((event, eventId) => {
      if (event.scope === bindingId) deferredFormalUserEvents.current.delete(eventId);
    });
    updateLocalMessageProjections(current => {
      for (const [messageId, projection] of current) {
        if (projection.scope === bindingId) current.delete(messageId);
      }
    });
    setScopedLiveEvents(current => current.filter(item => item.scope !== bindingId));
    setConversationPagesByScope(current => Object.fromEntries(Object.entries(current).map(([scope, page]) => [scope, {
      ...page,
      items: page.items.filter(item => item.id !== bindingId),
    }])));
    setOptimisticallyRemovedConversationIds(current => new Set(current).add(bindingId));
    setUnreadConversationIds(current => {
      if (!current.has(bindingId)) return current;
      const next = new Set(current);
      next.delete(bindingId);
      return next;
    });
    setOperationError(undefined);
    if (activityPreviewBindingId === bindingId) setActivityPreviewBindingId(undefined);
    if (selectedBindingId === bindingId) {
      setDrawerOpen(false);
      onNavigate(nextConversation ? conversationPath(nextConversation.id) : (scheduleRoute ? '/agent/schedules' : host.rootPath), true);
    }
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspace.id) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', workspace.id) });
  }, [activityPreviewBindingId, conversationPath, conversations, host, onNavigate, queryClient, scheduleRoute, selectedBindingId, setDrawerOpen, updateLocalMessageProjections, workspace]);
  reconcileMissingConversationRef.current = reconcileMissingConversation;
  const missingConversationError = [
    selectedConversationQuery.error,
    activeWorkspaceDetailsQuery.error,
    workspaceReferenceIndexQuery.error,
    hydrationExecution.current?.bindingId === selectedBindingId ? hydrationQuery.error : null,
    inputReadinessQuery.error,
    eventsQuery.error,
  ].find(isMissingConversationError);
  useEffect(() => {
    if (!selectedBindingId || !isMissingConversationError(missingConversationError)) return;
    reconcileMissingConversation(selectedBindingId);
  }, [missingConversationError, reconcileMissingConversation, selectedBindingId]);

  const contextQuery = useQuery({
    queryKey: contextQueryKey,
    queryFn: () => api.conversationContext(workspace!.id, selected!.id),
    // Hydration seeds a coherent, inexpensive context snapshot. Exact View
    // metrics are auxiliary state: do not begin another Runtime request until
    // the selected session has painted and the page is visible.
    enabled: Boolean(workspace && selected && pageVisible && hydrationFallbackAllowed),
    initialData: hydrationData?.context,
    initialDataUpdatedAt: hydrationData ? hydrationDataUpdatedAt : undefined,
    // Hydration carries only the inexpensive event-batch context. Exact
    // current-View metrics come from the formal /context read, which starts
    // after first paint instead of holding events and readiness hostage.
    staleTime: CONTEXT_REFRESH_MIN_INTERVAL_MS,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const storedCurrentContext = useMemo(() => workspace && selected
    ? readConversationContextSnapshot(host.id, workspace.id, selected.id)
    : undefined, [host.id, selected, workspace]);
  useEffect(() => {
    if (!workspace || !selected || !contextQuery.data) return;
    writeConversationContextSnapshot(host.id, workspace.id, selected.id, contextQuery.data);
  }, [contextQuery.data, host.id, selected, workspace]);
  const lastCurrentContextByBinding = useRef(new Map<string, AgentConversationContext>());
  const currentContext = useMemo(() => {
    const bindingId = selected?.id;
    const incoming = contextQuery.data;
    if (!bindingId || !incoming) return incoming ?? storedCurrentContext;
    const previous = lastCurrentContextByBinding.current.get(bindingId) ?? storedCurrentContext;
    const hasCurrentTokens = typeof incoming.used_tokens === 'number' && incoming.used_tokens >= 0;
    const hasCurrentEventCount = typeof incoming.view_event_count === 'number' && incoming.view_event_count >= 0;
    if (hasCurrentTokens || hasCurrentEventCount) {
      const current = {
        ...incoming,
        used_tokens: hasCurrentTokens ? incoming.used_tokens : previous?.used_tokens,
        view_event_count: hasCurrentEventCount ? incoming.view_event_count : previous?.view_event_count,
      };
      lastCurrentContextByBinding.current.set(bindingId, current);
      return current;
    }
    return previous ? { ...incoming, used_tokens: previous.used_tokens, view_event_count: previous.view_event_count } : incoming;
  }, [contextQuery.data, selected?.id, storedCurrentContext]);
  const canWrite = Boolean(selected?.write_available) && !familyDeletionPending && !selected?.archived_at;
  // Interrupting an active native turn is separate from appending a message.
  // The Runtime validates the request again, so this never grants write access
  // to a read-only conversation.
  const canInterrupt = Boolean(selected && !selected.archived_at && runtime?.state === 'ACTIVE');
  // A completed FlowRun keeps its source node Conversation read-only, but it
  // may create the same native Fork available in an ordinary Agent session.
  // The host owns this narrow capability flag; it does not make the composer
  // or any other session mutation writable again.
  const canFork = Boolean(selected && features.fork && (canWrite || runtime?.fork_available));
  const canCompose = Boolean(canWrite || (canOpenConversation && conversationDraft));
  const canCondense = Boolean(selected && canWrite && !selectedCondensing
    && inputReadinessQuery.data?.ready === true
    && (effectiveTurnState === 'idle' || effectiveTurnState === 'paused'));
  const goalControl = useMutation({
    mutationFn: (request: { action: 'START' | 'STOP' | 'RESUME'; objective?: string }) => api.controlGoal(
      workspace!.id,
      selected!.id,
      request.action,
      request.objective,
      3,
    ),
    onSuccess: () => {
      if (selected?.id === activeComposerScope.current) void synchronizeConversationEvents(true, 'goal_control');
      void queryClient.invalidateQueries({ queryKey: inputReadinessQueryKey });
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', workspace?.id) });
    },
    onError: error => reportOperationError(selected?.id, error),
  });
  const handleGoalControl = useCallback((action: 'STOP' | 'RESUME' | 'RESTART' | 'DISMISS') => {
    if (!selected || !latestGoalStatus) return;
    if (action === 'DISMISS') {
      // Hide this goal so a new one can be set; a paused goal is stopped for good first.
      if (latestGoalEvent) dismissGoal(selected.id, latestGoalEvent.id);
      return;
    }
    // A goal that hit its round cap cannot be resumed natively: start the same objective again.
    if (action === 'RESTART') goalControl.mutate({ action: 'START', objective: latestGoalStatus.objective });
    else goalControl.mutate({ action });
  }, [dismissGoal, goalControl, latestGoalEvent, latestGoalStatus, selected]);
  // Round starts for the status bar: the goal the person typed, then each Judge follow-up.
  const goalRoundInfo = useMemo(() => {
    if (!latestGoalStatus) return { firstRoundSeconds: undefined, rounds: [] };
    const objective = latestGoalStatus.objective.trim();
    const goalMessage = displayedEvents.find(event => event.event_type === 'MESSAGE'
      && ['user', 'human'].includes(String(event.payload.source ?? '').toLowerCase())
      && String(event.payload.content ?? '').trim() === objective);
    const followups = displayedEvents.filter(event => event.payload.goal_followup);
    const at = (event?: OpenHandsConversationEvent) => {
      const time = event ? Date.parse(String(event.payload.timestamp ?? '')) : Number.NaN;
      return Number.isNaN(time) ? undefined : time;
    };
    const starts = [
      ...(goalMessage ? [{ id: goalMessage.id, label: '第 1 轮', at: at(goalMessage) }] : []),
      ...followups.map((event, index) => ({ id: event.id, label: `第 ${index + 2} 轮`, at: at(event) })),
    ];
    // Replies close rounds. While the loop runs the latest reply is only a round's closing message.
    const replies = displayedEvents.filter(event => event.event_type === 'MESSAGE'
      && ['agent', 'assistant'].includes(String(event.payload.source ?? '').toLowerCase()));
    const closes = replies.map(event => at(event)).filter((time): time is number => time !== undefined);
    const durations = goalRoundDurations(starts, closes);
    // The goal message is the first round and the goal text already jumps to it, so only the
    // follow-ups are listed, named as in the transcript ("第 N 轮追问").
    const followupStarts = starts.filter(start => start.id !== goalMessage?.id);
    return {
      firstRoundSeconds: goalMessage ? durations.get(goalMessage.id) : undefined,
      rounds: followupStarts.map((start, index) => ({
        eventId: start.id,
        label: `第 ${index + 1} 轮追问`,
        number: index + 1,
        // The Judge's Outstanding, never the fixed English template around it.
        text: String(displayedEvents.find(event => event.id === start.id)?.payload.goal_followup?.missing ?? '').replace(/\s+/g, ' ').trim() || undefined,
        seconds: durations.get(start.id),
        current: index === followupStarts.length - 1,
      })),
    };
  }, [displayedEvents, latestGoalStatus]);
  const locateGoalRound = useCallback((eventId: string) => {
    setConversationSearchTargetEventId(eventId);
    void revealHistoryThrough(eventId);
  }, [revealHistoryThrough]);
  const canStartGoal = Boolean(
    !goalControl.isPending
    && !latestGoalStatus?.active
    && (
      (selected
        && canWrite
        && inputReadinessQuery.data?.ready === true
        && (effectiveTurnState === 'idle' || effectiveTurnState === 'paused'))
      || (conversationDraft && canBootstrap)
    ),
  );
  const startGoalFromComposer = useCallback((content: string) => {
    const objective = content.trim();
    if (!objective || !canStartGoal) return;
    if (attachments.length || references.length || workspaceReferences.length || composerAnnotations.length) {
      setOperationError(new Error('目标模式暂不支持附件、引用或批注；请先移除这些内容后启动。'));
      return;
    }
    setOperationError(undefined);
    if (conversationDraft) {
      const message: QueuedMessage = {
        id: randomId(),
        scope: conversationDraft.id,
        content: objective,
        items: [],
        references: [],
        workspaceReferences: [],
        annotations: [],
        goalObjective: objective,
      };
      replaceComposerDraft('');
      composerDraftsByScope.current.set(conversationDraft.id, { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] });
      if (workspace) clearConversationComposerDraft(host.id, workspace.id, conversationDraft.id);
      pendingBootstrapSelectionScope.current = conversationDraft.id;
      setPendingBootstrap({ draft: conversationDraft, message });
      setRequestStartedAt(Date.now());
      setTurnState('running');
      bootstrap.mutate(message);
    } else goalControl.mutate({ action: 'START', objective });
    setGoalModeEnabled(false);
    replaceComposerDraft('');
    if (composerScope) composerDraftsByScope.current.set(composerScope, { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] });
    if (workspace && composerScope) clearConversationComposerDraft(host.id, workspace.id, composerScope);
  }, [attachments.length, canStartGoal, composerAnnotations.length, composerScope, conversationDraft, goalControl, host.id, references.length, replaceComposerDraft, selected, workspace, workspaceReferences.length]);
  const locateGoalMessage = useCallback(() => {
    if (!latestGoalStatus) return;
    const objective = latestGoalStatus.objective.trim();
    const goalMessage = currentFormalEvents.find(event => (
      event.event_type === 'MESSAGE'
      && ['user', 'human'].includes(String(event.payload.source ?? '').toLowerCase())
      && String(event.payload.content ?? '').trim() === objective
    ));
    const eventId = goalMessage?.id ?? latestGoalEvent?.id;
    if (!eventId) return;
    setConversationSearchTargetEventId(eventId);
    void revealHistoryThrough(eventId);
  }, [currentFormalEvents, latestGoalEvent?.id, latestGoalStatus, revealHistoryThrough]);
  const visibleComposerSuggestions = useMemo<ComposerSuggestion[]>(() => {
    if (!selected) return composerSuggestions;
    return [{
      id: 'native:condense',
      kind: 'NATIVE',
      token: '/condense',
      label: '压缩上下文',
      detail: canCondense
        ? '调用 OpenHands 原生 condenser，不会发送会话消息'
        : '当前会话处理完成后可调用',
      available: canCondense,
      nativeAction: 'CONDENSE',
    }, ...composerSuggestions];
  }, [canCondense, composerSuggestions, selected]);
  const sessionStopped = conversationActivity.state === 'pausing' || conversationActivity.state === 'paused'
    || nativeExecutionStatus?.toLowerCase() === 'paused';
  const confirmationQuery = useQuery({
    queryKey: sessionQueryKey(host, 'conversation-confirmation', workspace?.id, selected?.id),
    queryFn: () => api.pendingConfirmation(workspace!.id, selected!.id),
    // Confirmation is intentionally not part of hydration. Wait for the
    // snapshot to settle so a first paint cannot consume another Runtime read
    // slot in parallel; later invalidations continue to refresh it directly.
    // This route reads native state plus an event page. Only ask for it once
    // the selected conversation is formally known to be waiting for a user
    // decision; normal composer renders must not repeatedly probe it.
    enabled: Boolean(
      workspace
      && selected
      && pageVisible
      && hydrationFallbackAllowed
      && canWrite
      && features.confirmations
      && nativeExecutionStatus?.toLowerCase() === 'waiting_for_confirmation',
    ),
    refetchOnWindowFocus: false,
    retry: false,
  });
  const pendingConfirmation = confirmationQuery.data?.pending ? confirmationQuery.data : undefined;
  const questionTrigger = useMemo(() => {
    for (let index = currentFormalEvents.length - 1; index >= 0; index -= 1) {
      const event = currentFormalEvents[index];
      if (event.event_type === 'MESSAGE' && event.payload.source === 'user') return undefined;
      if (event.event_type === 'TOOL_CALL' && event.payload.tool_name === 'ask_user') return event.id;
    }
    return nativeExecutionStatus?.toLowerCase() === 'waiting_for_user_input' ? 'waiting-for-user-input' : undefined;
  }, [currentFormalEvents, nativeExecutionStatus]);
  const questionQuery = useQuery({
    queryKey: [...sessionQueryKey(host, 'conversation-question', workspace?.id, selected?.id), questionTrigger],
    queryFn: () => api.pendingQuestion!(workspace!.id, selected!.id),
    enabled: Boolean(
      workspace
      && selected
      && pageVisible
      && hydrationFallbackAllowed
      && canWrite
      && api.pendingQuestion
      && questionTrigger,
    ),
    // Ordinary event updates keep the same immutable question identity. A restored
    // waiting state can recover a question outside the browser's latest window.
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  const openQuestion = questionTrigger && questionQuery.data?.pending ? questionQuery.data : undefined;
  // Closing the card is remembered per ask_user action (device-local), so a refresh does not bring it back.
  const dismissedQuestionIds = useDismissedQuestionIds();
  const dismissQuestionAction = dismissQuestionActionId;
  const pendingQuestion = openQuestion && !dismissedQuestionIds.includes(openQuestion.action_id ?? '')
    ? openQuestion
    : undefined;
  const openQuestionValue = useMemo(
    () => ({ actionId: openQuestion?.action_id, reopen: reopenQuestionActionId }),
    [openQuestion],
  );
  const dismissPendingQuestion = useCallback(() => {
    if (pendingQuestion?.action_id) dismissQuestionAction(pendingQuestion.action_id);
  }, [dismissQuestionAction, pendingQuestion]);
  const refresh = useCallback((bindingId = selected?.id) => {
    if (!workspace) return;
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'runtime', workspace.id) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspace.id) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', workspace.id) });
    if (bindingId) {
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation', workspace.id, bindingId) });
      if (bindingId === selected?.id) void synchronizeConversationEvents(true);
      else void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-events', workspace.id, bindingId) });
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-confirmation', workspace.id, bindingId) });
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-context', workspace.id, bindingId) });
    }
  }, [host, queryClient, selected?.id, synchronizeConversationEvents, workspace]);
  const reconcileConversationProjection = useCallback((diagnosticTrigger?: string) => {
    void synchronizeConversationEvents(true, diagnosticTrigger);
    if (!workspace || !selected) return;
    // A control action is an explicit state transition, so it must not reuse
    // the pre-action readiness snapshot from the normal read throttle.
    forceReadinessRefresh.current = true;
    void queryClient.invalidateQueries({
      queryKey: sessionQueryKey(host, 'conversation-input-readiness', workspace.id, selected.id),
      exact: true,
    });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-confirmation', workspace.id, selected.id) });
  }, [host, queryClient, selected, synchronizeConversationEvents, workspace]);
  const appendLiveEvent = useCallback((scope: string, event: OpenHandsConversationEvent) => {
    const projections = [...localMessageProjections.current.values()].filter(item => item.scope === scope);
    const deferredEvents = [...deferredFormalUserEvents.current.values()]
      .filter(item => item.scope === scope)
      .map(item => item.event);
    if (deferredUserBranchIds([...deferredEvents, event], projections).has(event.id)) {
      deferredFormalUserEvents.current.set(event.id, { scope, event });
      return;
    }
    pendingLiveEvents.current.push({ scope, event });
    if (liveEventsFrame.current !== undefined) return;
    liveEventsFrame.current = window.requestAnimationFrame(() => {
      liveEventsFrame.current = undefined;
      const next = pendingLiveEvents.current;
      pendingLiveEvents.current = [];
      if (next.length) setScopedLiveEvents(current => {
        const byScope = new Map<string, OpenHandsConversationEvent[]>();
        for (const item of [...current, ...next]) {
          byScope.set(item.scope, [...(byScope.get(item.scope) ?? []), item.event]);
        }
        return [...byScope].flatMap(([eventScope, events]) => mergeConversationEvents([], events).map(item => ({ scope: eventScope, event: item })));
      });
    });
  }, []);
  const releaseDeferredFormalUserEvents = useCallback((scope: string, force = false) => {
    const events = [...deferredFormalUserEvents.current.entries()].filter(([, item]) => item.scope === scope);
    const projections = [...localMessageProjections.current.values()].filter(item => item.scope === scope);
    // Each acknowledgement releases its own formal branch. A newer in-flight
    // send must not hold an earlier, already-identified branch hostage.
    const deferredIds = force ? new Set<string>() : deferredUserBranchIds(events.map(([, item]) => item.event), projections);
    const released = events.filter(([eventId]) => !deferredIds.has(eventId));
    for (const [eventId] of released) deferredFormalUserEvents.current.delete(eventId);
    for (const [, item] of released) appendLiveEvent(scope, item.event);
  }, [appendLiveEvent]);
  const removeLocalMessageProjection = useCallback((submissionId: string, scope: string) => {
    updateLocalMessageProjections(current => { current.delete(submissionId); });
    const hasPendingSubmission = [...localMessageProjections.current.values()].some(item => (
      item.scope === scope && item.state === 'submitting' && !item.canonicalEventId
    ));
    releaseDeferredFormalUserEvents(scope, !hasPendingSubmission);
  }, [releaseDeferredFormalUserEvents, updateLocalMessageProjections]);

  useEffect(() => () => {
    if (liveEventsFrame.current !== undefined) window.cancelAnimationFrame(liveEventsFrame.current);
  }, []);
  const commitQueuedMessages = useCallback((update: (current: QueuedMessage[]) => QueuedMessage[]) => {
    const next = update(queuedMessagesRef.current);
    queuedMessagesRef.current = next;
    // Persist before a caller may start the corresponding HTTP request.
    writeQueuedMessages(queuedMessagesStorageKeyRef.current, next);
    setQueuedMessages(next);
  }, []);
  const onStreamEvent = useCallback((scope: string, event: AgentStreamEvent) => {
    if (scope !== activeComposerScope.current) return;
    // Final replies render only from their durable MESSAGE event. Transient text
    // deltas are deliberately ignored to avoid partial content being replaced.
    if (event.type === 'stream_closed') void synchronizeConversationEvents(true, 'stream_closed');
    if (event.type === 'message_complete') {
      setStreamCompletedBindingId(scope);
      setForegroundTurn(undefined);
      setPendingSubmissionConfirmation(undefined);
      setActiveTurnEventId(undefined);
      setRequestStartedAt(undefined);
      setTurnState(current => current === 'running' || current === 'resuming' ? 'idle' : current);
      void synchronizeConversationEvents(true, 'foreground');
      forceReadinessRefresh.current = true;
      setReadinessRefreshRequested(true);
      if (workspace) void queryClient.invalidateQueries({
        queryKey: sessionQueryKey(host, 'conversation-input-readiness', workspace.id, scope),
        exact: true,
      });
    }
    if (event.type === 'model_retry' && event.attempt && event.max_attempts && event.failure_kind && typeof event.final === 'boolean' && event.model_role) {
      setModelRetryStatus({
        attempt: event.attempt,
        maxAttempts: event.max_attempts,
        failureKind: event.failure_kind,
        final: event.final,
        modelRole: event.model_role,
      });
    }
    if (event.type === 'event' && event.event) {
      const formalEvent = event.event;
      if (formalEvent.event_type === 'MESSAGE' && ['user', 'human'].includes(String(formalEvent.payload.source ?? '').toLowerCase())) {
        setModelRetryStatus(undefined);
        setStreamCompletedBindingId(current => current === scope ? undefined : current);
      }
      appendLiveEvent(scope, formalEvent);
      const terminal = isOpenHandsConversationTerminalError(formalEvent)
        || (formalEvent.event_type === 'COMPLETED' && formalEvent.payload.event_name === 'FinishAction')
        || isOpenHandsAgentReply(formalEvent);
      if (terminal) {
        setForegroundTurn(undefined);
        setPendingSubmissionConfirmation(undefined);
        setActiveTurnEventId(undefined);
        setRequestStartedAt(undefined);
        setTurnState(current => current === 'running' || current === 'resuming' ? 'idle' : current);
        void synchronizeConversationEvents(true, 'foreground');
      }
    }
  }, [appendLiveEvent, host, queryClient, synchronizeConversationEvents, workspace]);
  const onStreamReconnect = useCallback((scope: string) => {
    // A WebSocket is a live projection only. Events written while the browser
    // was disconnected are recovered from the authoritative REST feed after
    // the socket is live again; only formal event projections are retained.
    if (scope === activeComposerScope.current) void synchronizeConversationEvents(true, 'stream_reconnect');
  }, [synchronizeConversationEvents]);
  const updateStreamStatus = useCallback((scope: string, status: StreamStatus) => {
    if (scope !== activeComposerScope.current) return;
    setStreamStatus(status);
    if (status === 'recovering') void synchronizeConversationEvents(true, 'stream_closed');
  }, [synchronizeConversationEvents]);
  useEffect(() => {
    if (!streamEnabled) setStreamStatus('disabled');
  }, [streamEnabled]);

  useEffect(() => {
    // Retained hosts observe the shared URL even while their tab is hidden.
    // Only the visible host may recover a missing conversation route.
    if (!pageActive) return;
    if (!autoOpenDraft && !scheduleRoute && !conversationDraft && !routeBindingId && conversations.length) {
      automaticSidebarRoute.current = conversations[0].id;
      onNavigate(conversationPath(conversations[0].id), true);
    }
    if (routeBindingId && conversations.length && !selected && pendingCreatedId !== routeBindingId && !initialConversationQueries.some(query => query.isFetching) && selectedConversationQuery.isError && !isChildMainRouteError(selectedConversationQuery.error)) onNavigate(scheduleRoute ? '/agent/schedules' : host.rootPath, true);
  }, [autoOpenDraft, conversationDraft, conversationPath, conversations, host.rootPath, initialConversationQueries, onNavigate, pageActive, pendingCreatedId, routeBindingId, scheduleRoute, selected, selectedConversationQuery.error, selectedConversationQuery.isError]);
  useEffect(() => { if (selected?.id === pendingCreatedId) setPendingCreatedId(undefined); }, [pendingCreatedId, selected?.id]);
  useLayoutEffect(() => {
    if (!composerScope || previousComposerScope.current === composerScope) return;
    const previousScope = previousComposerScope.current;
    if (previousScope) persistComposerDraft(previousScope);
    previousComposerScope.current = composerScope;
    const recovery = workspace && selected && !composerDraftsByScope.current.has(composerScope)
      ? recoverComposerSubmissions(conversationComposerDraftStorageKey(host.id, workspace.id, composerScope))
      : undefined;
    const recoveredComposer = workspace && composerScope
      ? composerDraftsByScope.current.get(composerScope)
        ?? recovery?.snapshot
      : undefined;
    if (bootstrapTransitionScope.current === composerScope) {
      bootstrapTransitionScope.current = undefined;
      return;
    }
    setEditing(false); setQueuedMessageMenuId(undefined); pendingLiveEvents.current = []; if (liveEventsFrame.current !== undefined) window.cancelAnimationFrame(liveEventsFrame.current); liveEventsFrame.current = undefined; setScopedLiveEvents(current => current.filter(item => item.scope === composerScope)); setLocalMessageProjectionRevision(current => current + 1); setSuppressedRecoveryErrorIds(new Set()); setExhaustedRecoveryErrorIds(new Set()); setFlowWeaveReconnect(undefined); setActiveTurnEventId(undefined); setForegroundTurn(undefined); setExpiredTerminalSyncTurnKey(undefined); setRequestStartedAt(undefined); setConfirmationReason(''); setTurnState('idle'); queuedMessagesRef.current = []; setQueuedMessages([]); setPendingRewrite(undefined);
    if (recoveredComposer && composerScope) {
      composerDraftsByScope.current.set(composerScope, recoveredComposer);
      replaceComposerDraft(recoveredComposer.content, composerScope);
      setAttachments(recoveredComposer.attachments);
      setReferences(recoveredComposer.references);
      setWorkspaceReferences(recoveredComposer.workspaceReferences);
      setComposerAnnotations(recoveredComposer.annotations);
    } else if (!conversationDraft) {
      if (composerScope) composerDraftsByScope.current.set(composerScope, { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] });
      replaceComposerDraft('', composerScope); setAttachments([]); setReferences([]); setWorkspaceReferences([]); setComposerAnnotations([]);
    }
    if (recovery?.recovered) {
      setSubmissionRecoveryNotice({ scope: composerScope, error: new Error('已恢复上次未确认发送的消息，请核对会话记录后再发送。') });
    }
    setOperationError(undefined);
  }, [composerScope, conversationDraft, host.id, persistComposerDraft, replaceComposerDraft, selected, workspace]);
  useEffect(() => {
    if (composerScope) persistComposerDraft(composerScope);
  }, [composerScope, persistComposerDraft]);
  useEffect(() => {
    if (!workspace) {
      setRecoverableConversationDrafts({});
      return;
    }
    const recoveries = [
      readConversationDraft(conversationDraftStorageKey(host.id, workspace.id)),
      ...(workDirectoriesQuery.data?.items ?? []).map(directory => (
        readConversationDraft(conversationDraftStorageKey(host.id, workspace.id, directory.id))
      )),
    ].filter((recovery): recovery is ConversationDraftRecovery => Boolean(recovery && (
      conversationDraftHasContent(recovery)
      || pendingAttachmentIdsByScope.current.get(recovery.draft.id)?.size
    )));
    setRecoverableConversationDrafts(Object.fromEntries(recoveries.map(recovery => [recovery.draft.workDirectoryId ?? 'root', recovery])));
  }, [composerScope, host.id, workspace, workDirectoriesQuery.data?.items]);
  useEffect(() => {
    if (!queuedMessagesStorageKey || queuedMessagesStorageKeyRef.current !== queuedMessagesStorageKey) return;
    writeQueuedMessages(queuedMessagesStorageKey, queuedMessages);
  }, [queuedMessages, queuedMessagesStorageKey]);
  useEffect(() => {
    if (!queuedMessagesStorageKey) return;
    queuedMessagesStorageKeyRef.current = queuedMessagesStorageKey;
    const restored = readQueuedMessages(queuedMessagesStorageKey);
    queuedMessagesRef.current = restored;
    writeQueuedMessages(queuedMessagesStorageKey, restored);
    setQueuedMessages(restored);
  }, [queuedMessagesStorageKey]);
  useEffect(() => {
    setQueueMode({ storageKey: queueModeStorageKey, enabled: readQueueMode(queueModeStorageKey) });
  }, [queueModeStorageKey]);
  useEffect(() => {
    if (!editing) setTitle(selected?.display_title ?? '');
  }, [editing, selected?.display_title]);
  useEffect(() => {
    if (!editing) return;
    titleInput.current?.focus();
    titleInput.current?.select();
  }, [editing]);
  useEffect(() => {
    setConversationProviderId(selected?.model_provider_id ?? '');
    setConversationModelName(selected?.model_name ?? '');
    setReasoningEffort(selected?.reasoning_effort ?? null);
    setNewConversationProviderId(current => current || selected?.model_provider_id || '');
  }, [selected?.id, selected?.model_name, selected?.model_provider_id, selected?.reasoning_effort]);
  useEffect(() => {
    const provider = connectedProviders.find(item => item.id === newConversationProviderId)
      ?? connectedProviders[0];
    if (!provider) return;
    const model = provider.models.find(item => item.enabled && item.model_name === newConversationModelName)
      ?? provider.models.find(item => item.enabled && item.is_default);
    if (!newConversationProviderId) setNewConversationProviderId(provider.id);
    if (model && model.model_name !== newConversationModelName) {
      setNewConversationModelName(model.model_name);
      setNewConversationReasoningEffort(model.default_reasoning_effort ?? null);
    }
  }, [connectedProviders, newConversationModelName, newConversationProviderId]);
  useEffect(() => {
    if (turnState !== 'pausing' || nativeExecutionStatus?.toLowerCase() === 'paused') return;
    const timer = window.setInterval(() => reconcileConversationProjection(), PAUSE_CONFIRMATION_RETRY_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [nativeExecutionStatus, reconcileConversationProjection, turnState]);
  useEffect(() => {
    if (!selected || inputReadinessQuery.data?.execution_status?.toLowerCase() !== 'paused') return;
    setTurnState(current => current === 'idle' || current === 'pausing' ? 'paused' : current);
  }, [inputReadinessQuery.data?.execution_status, selected]);
  useEffect(() => {
    if (!terminalSyncTurnKey) {
      setExpiredTerminalSyncTurnKey(undefined);
      return;
    }
    if (!terminalEventReconciliationActive) return;
    let cancelled = false;
    let retryTimer: number | undefined;
    const reconcile = async () => {
      await synchronizeConversationEvents(true);
      if (!cancelled) retryTimer = window.setTimeout(() => { void reconcile(); }, TERMINAL_EVENT_RETRY_INTERVAL_MS);
    };
    void reconcile();
    const expiryTimer = window.setTimeout(() => {
      setExpiredTerminalSyncTurnKey(terminalSyncTurnKey);
      setActiveTurnEventId(undefined);
      setRequestStartedAt(undefined);
      setTurnState(current => current === 'running' || current === 'resuming' ? 'idle' : current);
    }, TERMINAL_EVENT_RECONCILIATION_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(expiryTimer);
      if (retryTimer !== undefined) window.clearTimeout(retryTimer);
    };
  }, [synchronizeConversationEvents, terminalEventReconciliationActive, terminalSyncTurnKey]);
  useEffect(() => {
    if (!selected || !latestFormalTurnFinished || inputReadinessQuery.data?.ready === true) return;
    forceReadinessRefresh.current = true;
    void queryClient.invalidateQueries({ queryKey: inputReadinessQueryKey, exact: true });
  }, [inputReadinessQuery.data?.ready, inputReadinessQueryKey, latestFormalTurnFinished, queryClient, selected]);
  useEffect(() => {
    if (!selected || (!latestFormalTurnFinished && !nativeFailureSettled)) return;

    // A formal terminal event or native failure closes this turn even when
    // OpenHands could not emit a final reply after a tool/server failure.
    setActiveTurnEventId(undefined);
    setRequestStartedAt(undefined);
    setTurnState(current => nativeFailureSettled || current === 'running' || current === 'resuming' ? 'idle' : current);
    if (nativeFailureSettled) setForegroundTurn(current => current?.bindingId === selected.id ? undefined : current);
  }, [latestFormalTurnFinished, nativeFailureSettled, selected]);
  useEffect(() => {
    if (!selected || !nativeAwaitingUserInputSettled) return;
    // The question card owns the composer now; drop the local running bridge.
    setActiveTurnEventId(undefined);
    setRequestStartedAt(undefined);
    setTurnState(current => current === 'running' || current === 'resuming' ? 'idle' : current);
    setForegroundTurn(current => current?.bindingId === selected.id ? undefined : current);
  }, [nativeAwaitingUserInputSettled, selected]);
  useEffect(() => {
    // Do not infer "thinking" while the initial native state is still loading.
    // Once readiness has answered, an unfinished formal user event can bridge
    // a transient non-terminal status without mislabelling completed history.
    if (!selected || !inputReadinessQuery.data || inputReadinessQuery.data.ready === true
      || inputReadinessQuery.data.execution_status?.toLowerCase() === 'paused') return;
    const userEventId = latestUnfinishedUserEventId(displayedEvents);
    if (!userEventId) return;
    setActiveTurnEventId(current => current ?? userEventId);
    setTurnState(current => current === 'idle' ? 'running' : current);
  }, [displayedEvents, inputReadinessQuery.data, selected]);
  useEffect(() => {
    if (nativeTurnTerminal && (turnState === 'running' || turnState === 'resuming') && activeTurnEventId && hasFinishedTurn(displayedEvents, activeTurnEventId)) {
      // OpenHands may already have accepted a Command/Alt+Enter guidance
      // message while the previous turn finishes. Follow that formal user
      // event instead of briefly reporting idle and releasing the Enter queue.
      const nextUserEventId = latestUnfinishedUserEventId(displayedEvents);
      if (nextUserEventId && nextUserEventId !== activeTurnEventId) {
        setActiveTurnEventId(nextUserEventId);
        setRequestStartedAt(Date.now());
        setTurnState('running');
      } else {
        setActiveTurnEventId(undefined);
        setRequestStartedAt(undefined);
        setTurnState('idle');
      }
      refresh();
    }
  }, [activeTurnEventId, displayedEvents, nativeTurnTerminal, refresh, turnState]);

  const bootstrap = useMutation({ mutationFn: (message: QueuedMessage) => api.bootstrapConversation(
    workspace!.id,
    conversationDraft!.id,
    newConversationProviderId,
    newConversationModelName,
    newConversationReasoningEffort,
    message.content,
    message.items,
    message.references.map(item => ({ event_id: item.eventId, content: item.content, source_binding_id: item.sourceBindingId, ...(item.compactStart !== undefined && item.compactEnd !== undefined ? { selection: { compact_start: item.compactStart, compact_end: item.compactEnd } } : {}) })),
    message.workspaceReferences ?? [],
    conversationDraft?.workDirectoryId,
    conversationDraft?.capabilityVersionIds,
    conversationDraft?.credentialIds,
    conversationDraft!.id,
    messageAnnotations(message.annotations, message.references),
    message.goalObjective,
  ), onSuccess: (value, message) => {
    if (!workspace) return;
    const conversation = value.conversation;
    // A first-message bootstrap can finish after the user has deliberately
    // selected another conversation. Keep the new binding in the catalog, but
    // only transfer the composer and route when its draft is still current.
    // Otherwise a late success would steal focus from the conversation the
    // user explicitly chose.
    const bootstrapStillSelected = pendingBootstrapSelectionScope.current === message.scope;
    const sourceDraft = conversationDraft?.id === message.scope
      ? conversationDraft
      : pendingBootstrap?.draft.id === message.scope
        ? pendingBootstrap.draft
        : undefined;
    // Keep the freshly created binding in both projections before changing the
    // URL. Without this handoff, clearing the draft makes the workbench render
    // its empty state for one frame while the route-specific GET is still in
    // flight, which reads as a page flash immediately after the first send.
    queryClient.setQueryData<AgentConversation>(
      sessionQueryKey(host, 'conversation', workspace.id, conversation.id),
      conversation,
    );
    const conversationScope = conversation.work_directory_id ?? '__root__';
    setConversationPagesByScope(current => {
      const page = current[conversationScope];
      if (!page) return current;
      const exists = page.items.some(item => item.id === conversation.id);
      return {
        ...current,
        [conversationScope]: {
          ...page,
          items: exists
            ? page.items.map(item => item.id === conversation.id ? conversation : item)
            : [conversation, ...page.items],
        },
      };
    });
    queryClient.setQueryData<InfiniteData<AgentConversationPage>>(
      sessionQueryKey(host, 'conversations', workspace.id),
      current => {
        if (!current?.pages.length) return current;
        const [firstPage, ...remainingPages] = current.pages;
        const exists = current.pages.some(page => page.items.some(item => item.id === conversation.id));
        return {
          ...current,
          pages: [
            {
              ...firstPage,
              items: exists
                ? firstPage.items.map(item => item.id === conversation.id ? conversation : item)
                : [conversation, ...firstPage.items],
            },
            ...remainingPages,
          ],
        };
      },
    );
    setPendingCreatedId(conversation.id);
    bootstrapPresentationScopes.current.set(conversation.id, message.scope);
    composerDraftsByScope.current.delete(message.scope);
    conversationDraftsByScope.current.delete(message.scope);
    composerDraftsByScope.current.set(conversation.id, { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] });
    clearConversationComposerDraft(host.id, workspace.id, conversation.id);
    const eventId = value.event_id ?? undefined;
    updateLocalMessageProjections(current => {
      const projection = current.get(message.id);
      if (!projection) return;
      if (!eventId) {
        current.delete(message.id);
        return;
      }
      current.set(message.id, {
        ...projection,
        scope: conversation.id,
        canonicalEventId: eventId,
        confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
        state: 'accepted',
      });
    });
    if (eventId) releaseDeferredFormalUserEvents(conversation.id);
    setPendingBootstrap(current => current?.message.id === message.id ? undefined : current);
    if (pendingBootstrapSelectionScope.current === message.scope) pendingBootstrapSelectionScope.current = undefined;
    setConversationDraft(current => current?.id === message.scope ? undefined : current);
    const draftKey = sourceDraft?.workDirectoryId ?? 'root';
    if (sourceDraft) {
      setRecoverableConversationDrafts(current => {
        if (!current[draftKey]) return current;
        const updated = { ...current };
        delete updated[draftKey];
        return updated;
      });
    }
    if (sourceDraft) {
      writeConversationDraft(
        conversationDraftStorageKey(host.id, workspace.id, sourceDraft.workDirectoryId),
        undefined,
      );
    }
    clearBootstrapRecovery();
    setOperationError(undefined);
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspace.id) });
    if (!bootstrapStillSelected) return;
    setWorkspaceScopeMigration(message.scope);
    bootstrapTransitionScope.current = conversation.id;
    // The first message has now been accepted by the server. Clear the
    // in-memory composer before switching from the draft scope to the new
    // conversation scope, otherwise the keyed Composer mounts with the sent
    // message as its initial draft during the route handoff.
    replaceComposerDraft('');
    setAttachments([]);
    setReferences([]);
    setWorkspaceReferences([]);
    setComposerAnnotations([]);
    setActiveTurnEventId(eventId);
    onNavigate(conversationPath(conversation.id));
  }, onError: (error, message) => {
    if (isBootstrapAmbiguous(error)) {
      // React Query can retain a mutation observer from the render that
      // initiated the request. The command scope is the draft UUID, so it is
      // sufficient to reconstruct the retry handle even if that observer's
      // closure predates the draft state update.
      const draftForRecovery = conversationDraft ?? {
        id: message.scope,
        displayName: '根工作区',
      };
      const recovery = {
        draft: draftForRecovery,
        message,
        providerId: newConversationProviderId,
        modelName: newConversationModelName,
        reasoningEffort: newConversationReasoningEffort,
        attempts: (bootstrapRecovery?.message.scope === message.scope ? bootstrapRecovery.attempts : 0) + 1,
      };
      if (recovery.attempts < MAX_BOOTSTRAP_RECONCILIATION_ATTEMPTS) {
        setConversationDraft(current => current ?? draftForRecovery);
        setBootstrapRecovery(recovery);
        writeBootstrapRecovery(host.bootstrapRecoveryStorageKey, recovery);
        setOperationError(undefined);
        return;
      }
      updateLocalMessageProjections(current => { current.delete(message.id); });
      setPendingBootstrap(undefined);
      setActiveTurnEventId(undefined);
      setRequestStartedAt(undefined);
      setTurnState('idle');
      setConversationDraft(current => current ?? draftForRecovery);
      if (activeComposerScope.current === message.scope) {
        replaceComposerDraft(message.content);
        setAttachments(message.items);
        setReferences(message.references);
        setWorkspaceReferences(message.workspaceReferences ?? []);
        setComposerAnnotations(message.annotations);
      }
      clearBootstrapRecovery();
      reportOperationError(message.scope, new ApiError(
        '首条消息核对超时，已停止等待并恢复草稿。请稍后重新发送。',
        'AGENT_BOOTSTRAP_DELIVERY_AMBIGUOUS',
        {},
        504,
      ));
      return;
    }
    updateLocalMessageProjections(current => { current.delete(message.id); });
    setPendingBootstrap(undefined);
    setActiveTurnEventId(undefined);
    setRequestStartedAt(undefined);
    setTurnState('idle');
    if (activeComposerScope.current === message.scope) {
      replaceComposerDraft(message.content);
      setAttachments(message.items);
      setReferences(message.references);
      setWorkspaceReferences(message.workspaceReferences ?? []);
      setComposerAnnotations(message.annotations);
    }
    clearBootstrapRecovery();
    if (error instanceof ApiError && error.code === 'AGENT_MESSAGE_CANCELLED') {
      setOperationError(undefined);
      return;
    }
    reportOperationError(message.scope, error);
  } });
  useEffect(() => {
    if (!bootstrapRecovery || !workspace || bootstrap.isPending
      || bootstrapRecovery.attempts >= MAX_BOOTSTRAP_RECONCILIATION_ATTEMPTS) return;
    const delay = 750 * bootstrapRecovery.attempts;
    const timer = window.setTimeout(() => bootstrap.mutate(bootstrapRecovery.message), delay);
    return () => window.clearTimeout(timer);
  }, [bootstrap, bootstrapRecovery, workspace]);
  const rename = useMutation({ mutationFn: () => api.updateConversation(workspace!.id, selected!.id, title.trim()), onSuccess: conversation => {
    if (workspace) {
      queryClient.setQueryData<AgentConversation>(
        sessionQueryKey(host, 'conversation', workspace.id, conversation.id),
        conversation,
      );
      setConversationPagesByScope(current => Object.fromEntries(Object.entries(current).map(([scope, page]) => [scope, {
        ...page,
        items: page.items.map(item => item.id === conversation.id ? conversation : item),
      }])));
      queryClient.setQueriesData<AgentConversationActivity>(
        { queryKey: sessionQueryKey(host, 'conversation-activity', workspace.id) },
        current => current ? {
          ...current,
          conversations: current.conversations?.map(item => item.id === conversation.id ? conversation : item),
        } : current,
      );
      queryClient.setQueryData<AgentConversation[]>(
        sessionQueryKey(host, 'pinned-conversations', workspace.id),
        current => current?.map(item => item.id === conversation.id ? conversation : item),
      );
    }
    setTitle(conversationName(conversation));
    setEditing(false);
    refresh(conversation.id);
  }, onError: error => reportOperationError(selected?.id, error) });
  const confirmDeletion = async (kind: '会话' | '工作区', name: string, bindingId?: string): Promise<boolean> => {
    let children: AgentChildConversation[] = [];
    if (bindingId) {
      try { children = await agentWorkspaceApi.agentChildConversations(bindingId); }
      catch (reason) { setOperationError(reason instanceof Error ? reason : new Error('子会话清理范围暂时不可读取')); return false; }
    }
    return dialog.confirm({
      title: `删除${kind}“${name}”？`,
      message: kind === '会话'
        ? `会永久删除该会话及其附件和事件记录，无法恢复。${children.length ? `\n同时清理 ${children.length} 个关联子会话\n${children.map(child => `${child.display_title || '未命名子会话'} (${child.id})`).join('\n')}` : ''}`
        : '会永久删除该工作区所有版本目录中的文件、其中的会话和上传附件，无法恢复。',
      confirmLabel: '确认删除',
      tone: 'danger',
    });
  };
  const remove = useMutation({
    mutationFn: (bindingId: string) => api.deleteConversation(workspace!.id, bindingId),
    onSuccess: (result, bindingId) => {
      if (result) {
        const original = selected?.id === bindingId ? selected : conversations.find(item => item.id === bindingId);
        if (!original) { refresh(bindingId); return; }
        const pending: AgentConversation = { ...original, lifecycle: 'DELETE_PENDING', write_available: false, deletion: result };
        setFamilyDeletions(current => ({ ...current, [bindingId]: pending }));
        if (workspace) queryClient.setQueryData(sessionQueryKey(host, 'conversation', workspace.id, bindingId), pending);
        refresh(bindingId);
        return;
      }
      // Only an ordinary 204 confirms immediate removal. A family 202 keeps
      // its parent entry until the authorized metadata endpoint returns 404.
      reconcileMissingConversation(bindingId);
    },
    onError: (error, bindingId) => {
      if (isMissingConversationError(error)) reconcileMissingConversation(bindingId);
      else setOperationError(error);
    },
  });
  const archivedConversationDirectoryIds = useRef(new Map<string, string | undefined>());
  const archiveSelectionRef = useRef({ workspaceId: workspace?.id, bindingId: selectedBindingId, directoryId: selected?.work_directory_id, draftDirectoryId: conversationDraft?.workDirectoryId });
  archiveSelectionRef.current = { workspaceId: workspace?.id, bindingId: selectedBindingId, directoryId: selected?.work_directory_id, draftDirectoryId: conversationDraft?.workDirectoryId };
  const reconcileArchivedConversations = (workspaceId: string, bindingIds: Set<string>, directoryId?: string) => {
    const matches = (item: AgentConversation) => bindingIds.has(item.id) || Boolean(directoryId && item.work_directory_id === directoryId);
    // Update every loaded page, including pinned/activity projections. Keep the
    // exclusion while mounted so a late page response cannot resurrect a row.
    if (archiveSelectionRef.current.workspaceId === workspaceId) {
      if (directoryId) {
        setArchivedDirectoryIds(current => new Set(current).add(directoryId));
        if (archiveSelectionRef.current.directoryId === directoryId && archiveSelectionRef.current.bindingId) bindingIds.add(archiveSelectionRef.current.bindingId);
      }
      for (const bindingId of bindingIds) archivedConversationDirectoryIds.current.set(bindingId, directoryId);
      setOptimisticallyRemovedConversationIds(current => new Set([...current, ...bindingIds]));
      setConversationPagesByScope(current => Object.fromEntries(Object.entries(current)
        .filter(([scope]) => scope !== directoryId)
        .map(([scope, page]) => [scope, { ...page, items: page.items.filter(item => !matches(item)) }])));
      setUnreadConversationIds(current => new Set([...current].filter(id => !bindingIds.has(id))));
      if (archiveSelectionRef.current.bindingId && bindingIds.has(archiveSelectionRef.current.bindingId)) {
        const archivedConversationDirectoryId = directoryId ? undefined : archiveSelectionRef.current.directoryId;
        const newConversationPath = !scheduleRoute && host.id === 'agent-workspace' && archivedConversationDirectoryId
          ? `${host.rootPath}?draft_work_directory_id=${encodeURIComponent(archivedConversationDirectoryId)}`
          : scheduleRoute ? '/agent/schedules' : host.rootPath;
        homeRouteBeforeInternalNavigation.current = newConversationPath;
        setDrawerOpen(false);
        setActivityPreviewBindingId(undefined);
        onNavigate(newConversationPath, true);
      }
    }
    queryClient.setQueriesData<AgentConversationPage>({ queryKey: sessionQueryKey(host, 'conversations', workspaceId) }, page => page && ({ ...page, items: page.items.filter(item => !matches(item)) }));
    queryClient.setQueryData<AgentConversation[]>(sessionQueryKey(host, 'pinned-conversations', workspaceId), items => items?.filter(item => !matches(item)));
    for (const bindingId of bindingIds) queryClient.removeQueries({ queryKey: sessionQueryKey(host, 'conversation', workspaceId, bindingId), exact: true });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspaceId) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'pinned-conversations', workspaceId) });
    void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', workspaceId) });
    void queryClient.invalidateQueries({ queryKey: ['agent-conversation-management', workspaceId] });
  };
  const archive = useMutation<AgentConversation, Error, { workspaceId: string; bindingId: string; scope?: string }>({
    mutationFn: ({ workspaceId, bindingId }) => api.archiveConversation!(workspaceId, bindingId),
    onSuccess: (_conversation, { workspaceId, bindingId, scope }) => {
      reconcileArchivedConversations(workspaceId, new Set([bindingId]));
      if (archiveSelectionRef.current.workspaceId === workspaceId) {
        archivedConversationDirectoryIds.current.set(bindingId, _conversation.work_directory_id ?? undefined);
        if (activeComposerScope.current === scope) setOperationError(undefined);
      }
    },
    onError: (error, { workspaceId, scope }) => {
      if (archiveSelectionRef.current.workspaceId === workspaceId && activeComposerScope.current === scope) setOperationError(error);
    },
  });
  const restoreSearchConversation = useMutation({
    mutationFn: async ({ workspaceId, bindingId }: { workspaceId: string; bindingId: string }) => {
      return agentWorkspaceApi.restoreAgentConversation(workspaceId, bindingId);
    },
    onSuccess: (conversation, { workspaceId, bindingId }) => {
      const scope = conversation.work_directory_id ?? '__root__';
      queryClient.setQueryData(sessionQueryKey(host, 'conversation', workspaceId, bindingId), conversation);
      // The archived row was deliberately removed from loaded sidebar pages.
      // A query invalidation alone cannot put it back until a browser refresh,
      // because those pages use an infinite stale time. Restore the confirmed
      // record into both the local projection and its scoped query cache now.
      setOptimisticallyRemovedConversationIds(current => {
        if (!current.has(bindingId)) return current;
        const next = new Set(current);
        next.delete(bindingId);
        return next;
      });
      archivedConversationDirectoryIds.current.delete(bindingId);
      const restorePage = (page: AgentConversationPage | undefined) => {
        if (!page) return { items: [conversation], next_cursor: null };
        const exists = page.items.some(item => item.id === bindingId);
        return {
          ...page,
          items: exists
            ? page.items.map(item => item.id === bindingId ? conversation : item)
            : [conversation, ...page.items],
        };
      };
      setConversationPagesByScope(current => ({ ...current, [scope]: restorePage(current[scope]) }));
      queryClient.setQueryData<AgentConversationPage>(
        sessionQueryKey(host, 'conversations', workspaceId, scope),
        restorePage,
      );
      if (conversation.pinned) {
        queryClient.setQueryData<AgentConversation[]>(
          sessionQueryKey(host, 'pinned-conversations', workspaceId),
          current => current?.some(item => item.id === bindingId)
            ? current.map(item => item.id === bindingId ? conversation : item)
            : [conversation, ...(current ?? [])],
        );
      }
      revealRestoredConversation(conversation);
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspaceId) });
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-search', workspaceId) });
      void workDirectoriesQuery.refetch();
      void selectedConversationQuery.refetch();
    },
    onError: error => setOperationError(error instanceof Error ? error : new Error('取消归档失败')),
  });
  const synchronizeConversationOrder = useCallback((bindingId: string, orderedBindingIds: string[]) => {
    if (!workspace || !api.reorderConversation) return;
    const requestId = randomId();
    conversationOrderRequestRef.current.set(bindingId, requestId);
    setConversationOrderSync(current => ({
      ...current,
      [bindingId]: { state: 'syncing', orderedBindingIds },
    }));
    void api.reorderConversation(workspace.id, bindingId, orderedBindingIds).then(() => {
      if (conversationOrderRequestRef.current.get(bindingId) !== requestId) return;
      conversationOrderRequestRef.current.delete(bindingId);
      setConversationOrderSync(current => {
        const next = { ...current };
        delete next[bindingId];
        return next;
      });
      setOperationError(current => current?.message.startsWith('会话排序未保存') ? undefined : current);
    }).catch(() => {
      if (conversationOrderRequestRef.current.get(bindingId) !== requestId) return;
      setConversationOrderSync(current => ({
        ...current,
        [bindingId]: { state: 'failed', orderedBindingIds },
      }));
      setOperationError(new Error('会话排序未保存；当前顺序已保留，可点击会话右侧感叹号重试。'));
    });
  }, [api, workspace]);
  const persistModel = useMutation({
    mutationFn: ({ providerId, modelName, effort }: { providerId: string; modelName: string; effort: string | null }) => api.switchConversationModel(workspace!.id, selected!.id, providerId, modelName, effort),
    onSuccess: value => {
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspace!.id) });
      setConversationProviderId(value.model_provider_id);
      setConversationModelName(value.model_name ?? '');
      setReasoningEffort(value.reasoning_effort ?? null);
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-context', workspace!.id, selected!.id) });
    },
    onError: () => {
      setConversationProviderId(selected?.model_provider_id ?? '');
      setConversationModelName(selected?.model_name ?? '');
      setReasoningEffort(selected?.reasoning_effort ?? null);
      reportOperationError(selected?.id, persistModel.error as Error);
    },
  });
  const snapshotFormalEventIds = useCallback((scope: string) => new Set([
    // The REST window may trail the stream. A later send must recognize every
    // already-known formal identity, including frames awaiting the next paint
    // and earlier POST acknowledgements whose event has not arrived yet.
    ...(activeScope === scope ? currentFormalEvents.map(event => event.id) : []),
    ...pendingLiveEvents.current.filter(item => item.scope === scope).map(item => item.event.id),
    ...[...localMessageProjections.current.values()].flatMap(item => (
      item.scope === scope && item.canonicalEventId ? [item.canonicalEventId] : []
    )),
  ]), [activeScope, currentFormalEvents]);
  const showOptimisticUserBubble = useCallback((
    message: QueuedMessage,
    idPrefix = 'pending-user',
    state: LocalMessageProjectionState = 'submitting',
  ): string => {
    const existing = localMessageProjections.current.get(message.id);
    if (existing) {
      updateLocalMessageProjections(current => current.set(message.id, {
        ...existing,
        scope: message.scope,
        state,
        confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
        formalEventIdsAtSubmission: snapshotFormalEventIds(message.scope),
        event: {
          ...existing.event,
          payload: {
            ...existing.event.payload,
            content: message.content,
            attachments: message.items,
            conversation_references: message.references.map(item => ({ event_id: item.eventId, content: item.content, source_binding_id: item.sourceBindingId, ...(item.compactStart !== undefined && item.compactEnd !== undefined ? { selection: { compact_start: item.compactStart, compact_end: item.compactEnd } } : {}) })),
            workspace_references: message.workspaceReferences,
            collaboration_annotations: messageAnnotations(message.annotations, message.references),
            ...(message.answeredQuestion ? { answered_question: message.answeredQuestion } : {}),
          },
        },
      }));
      return existing.renderKey;
    }
    const renderKey = `${idPrefix}:${message.id}`;
    const event: OpenHandsConversationEvent = {
      id: renderKey,
      event_type: 'MESSAGE',
      payload: {
        source: 'user',
        content: message.content,
        attachments: message.items,
        conversation_references: message.references.map(item => ({ event_id: item.eventId, content: item.content, source_binding_id: item.sourceBindingId, ...(item.compactStart !== undefined && item.compactEnd !== undefined ? { selection: { compact_start: item.compactStart, compact_end: item.compactEnd } } : {}) })),
        workspace_references: message.workspaceReferences,
        collaboration_annotations: messageAnnotations(message.annotations, message.references),
        ...(message.answeredQuestion ? { answered_question: message.answeredQuestion } : {}),
        timestamp: new Date().toISOString(),
      },
    };
    updateLocalMessageProjections(current => current.set(message.id, {
      submissionId: message.id,
      scope: message.scope,
      renderKey,
      state,
      confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
      event,
      formalEventIdsAtSubmission: snapshotFormalEventIds(message.scope),
    }));
    return renderKey;
  }, [snapshotFormalEventIds, updateLocalMessageProjections]);
  const restoreCancelledSubmission = useCallback((message: BoundQueuedMessage) => {
    if (restoredSubmissionIds.current.has(message.id)) return;
    restoredSubmissionIds.current.add(message.id);
    outgoingSubmissions.current.delete(message.id);
    sendingMessageIds.current.delete(message.id);
    removeLocalMessageProjection(message.id, message.bindingId);
    const current = composerDraftsByScope.current.get(message.bindingId);
    const snapshot = {
      content: [message.content, current?.content].filter(Boolean).join('\n\n'),
      attachments: [...message.items, ...(current?.attachments ?? [])].filter((item, index, all) => all.findIndex(other => other.path === item.path) === index),
      references: [...message.references, ...(current?.references ?? [])],
      workspaceReferences: [...(message.workspaceReferences ?? []), ...(current?.workspaceReferences ?? [])],
      annotations: [...message.annotations, ...(current?.annotations ?? [])],
    };
    composerDraftsByScope.current.set(message.bindingId, snapshot);
    if (activeComposerScope.current === message.bindingId) {
      replaceComposerDraft(snapshot.content, message.bindingId);
      setAttachments(snapshot.attachments); setReferences(snapshot.references);
      setWorkspaceReferences(snapshot.workspaceReferences); setComposerAnnotations(snapshot.annotations);
      if (!message.nativeGuidance) {
        setForegroundTurn(current => current?.submissionId === message.id ? undefined : current);
        setPendingSubmissionConfirmation(current => current?.submissionId === message.id ? undefined : current);
        setActiveTurnEventId(undefined); setRequestStartedAt(undefined); setTurnState('idle');
      }
      setOperationError(undefined);
      requestAnimationFrame(() => {
        if (activeComposerScope.current === message.bindingId) composerRef.current?.focus();
      });
    }
    persistComposerDraft(message.bindingId);
    acknowledgeSubmission(message);
  }, [acknowledgeSubmission, persistComposerDraft, removeLocalMessageProjection, replaceComposerDraft]);
  const restoreUnconfirmedSubmission = useCallback((message: BoundQueuedMessage) => {
    if (!workspace) return;
    const key = conversationComposerDraftStorageKey(host.id, workspace.id, message.bindingId);
    persistComposerDraft(message.bindingId);
    const { snapshot } = recoverComposerSubmissions(key, message.id);
    composerDraftsByScope.current.set(message.bindingId, snapshot);
    if (activeComposerScope.current !== message.bindingId) return;
    replaceComposerDraft(snapshot.content, message.bindingId);
    setAttachments(snapshot.attachments); setReferences(snapshot.references);
    setWorkspaceReferences(snapshot.workspaceReferences); setComposerAnnotations(snapshot.annotations);
  }, [host.id, persistComposerDraft, replaceComposerDraft, workspace]);
  const resolveSubmissionStatusRef = useRef<(message: BoundQueuedMessage) => Promise<void>>(async () => undefined);
  const resolveSubmissionStatus = useCallback(async (message: BoundQueuedMessage) => {
    if (!workspace) return;
    const pollState = activeStatusPolls.current.get(message.id);
    if (!pollState) return;
    try {
      const status = await api.messageSubmissionStatus(workspace.id, message.bindingId, message.id);
      if (activeStatusPolls.current.get(message.id) !== pollState) return;
      if (status.phase === 'DELIVERED' && status.event_id) {
        activeStatusPolls.current.delete(message.id);
        acknowledgeSubmission(message);
        updateLocalMessageProjections(current => {
          const projection = current.get(message.id);
          if (!projection || projection.scope !== message.bindingId) return;
          current.set(message.id, {
            ...projection,
            canonicalEventId: status.event_id!,
            state: 'accepted',
            confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
          });
        });
        releaseDeferredFormalUserEvents(message.bindingId);
        if (!message.nativeGuidance && activeComposerScope.current === message.bindingId) {
          setPendingSubmissionConfirmation({
            submissionId: message.id,
            bindingId: message.bindingId,
            cursor: status.event_id,
            expiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
          });
          setActiveTurnEventId(status.event_id);
        }
        refresh(message.bindingId);
        return;
      }
      if (status.phase === 'FAILED') {
        activeStatusPolls.current.delete(message.id);
        removeLocalMessageProjection(message.id, message.bindingId);
        restoreUnconfirmedSubmission(message);
        return;
      }
      if (status.phase === 'AMBIGUOUS') {
        activeStatusPolls.current.delete(message.id);
        removeLocalMessageProjection(message.id, message.bindingId);
        restoreUnconfirmedSubmission(message);
        setSubmissionRecoveryNotice({
          scope: message.bindingId,
          error: new Error('已恢复上次未确认发送的消息，请核对会话记录后再发送。'),
        });
        return;
      }
      if (pollState.count < SUBMISSION_STATUS_MAX_POLLS) {
        pollState.count += 1;
        pollState.timeoutId = window.setTimeout(() => { void resolveSubmissionStatusRef.current(message); }, SUBMISSION_STATUS_POLL_INTERVAL_MS);
      } else {
        activeStatusPolls.current.delete(message.id);
        removeLocalMessageProjection(message.id, message.bindingId);
        restoreUnconfirmedSubmission(message);
        setSubmissionRecoveryNotice({
          scope: message.bindingId,
          error: new Error('已恢复上次未确认发送的消息，请核对会话记录后再发送。'),
        });
      }
    } catch (error) {
      if (error instanceof ApiError && error.code === 'AGENT_MESSAGE_SUBMISSION_NOT_FOUND') {
        activeStatusPolls.current.delete(message.id);
        removeLocalMessageProjection(message.id, message.bindingId);
        restoreUnconfirmedSubmission(message);
        return;
      }
      if (pollState.count < SUBMISSION_STATUS_MAX_POLLS) {
        pollState.count += 1;
        pollState.timeoutId = window.setTimeout(() => { void resolveSubmissionStatusRef.current(message); }, SUBMISSION_STATUS_POLL_INTERVAL_MS);
      } else {
        activeStatusPolls.current.delete(message.id);
        removeLocalMessageProjection(message.id, message.bindingId);
        restoreUnconfirmedSubmission(message);
      }
    }
  }, [acknowledgeSubmission, api, refresh, releaseDeferredFormalUserEvents, removeLocalMessageProjection, restoreUnconfirmedSubmission, updateLocalMessageProjections, workspace]);
  resolveSubmissionStatusRef.current = resolveSubmissionStatus;
  const startSubmissionStatusPolling = useCallback((message: BoundQueuedMessage) => {
    const existing = activeStatusPolls.current.get(message.id);
    if (existing) window.clearTimeout(existing.timeoutId);
    const pollState = { count: 1, timeoutId: 0 };
    activeStatusPolls.current.set(message.id, pollState);
    pollState.timeoutId = window.setTimeout(() => { void resolveSubmissionStatusRef.current(message); }, SUBMISSION_STATUS_POLL_INTERVAL_MS);
  }, []);
  useEffect(() => () => {
    for (const poll of activeStatusPolls.current.values()) window.clearTimeout(poll.timeoutId);
    activeStatusPolls.current.clear();
  }, []);
  useEffect(() => {
    // A restored submission may already be in flight (blocked behind the
    // current OpenHands step) or delivered. Ask the durable submission fence
    // before treating the restored composer content as unsent.
    if (!workspace || !composerScope || !selected) return;
    const scope = composerScope;
    const key = conversationComposerDraftStorageKey(host.id, workspace.id, scope);
    const restoredSubmissions = readComposerSubmissions(key)
      .filter(item => item.restored && !checkedRecoverySubmissionIds.current.has(item.message.id));
    if (!restoredSubmissions.length) return;
    for (const { message } of restoredSubmissions) checkedRecoverySubmissionIds.current.add(message.id);
    const withdrawRestoredSubmission = (message: QueuedMessage) => {
      const stored = readConversationComposerDraft(key);
      const current = composerDraftsByScope.current.get(scope) ?? stored;
      const sameItem = (left: unknown) => (right: unknown) => JSON.stringify(left) === JSON.stringify(right);
      const withoutAll = <T,>(items: T[], removed: T[]) => removed.reduce((remaining, item) => {
        const index = remaining.findIndex(sameItem(item));
        return index < 0 ? remaining : [...remaining.slice(0, index), ...remaining.slice(index + 1)];
      }, items);
      const content = message.content && current.content.startsWith(message.content)
        ? current.content.slice(message.content.length).replace(/^\n\n/, '')
        : current.content;
      const removedPaths = new Set(message.items.map(item => item.path));
      const next: ComposerDraftRecovery = {
        content,
        attachments: current.attachments.filter(item => !removedPaths.has(item.path)),
        references: withoutAll(current.references, message.references),
        workspaceReferences: withoutAll(current.workspaceReferences, message.workspaceReferences ?? []),
        annotations: withoutAll(current.annotations, message.annotations),
      };
      composerDraftsByScope.current.set(scope, next);
      try {
        const remaining = readComposerSubmissions(key).filter(item => item.message.id !== message.id);
        window.localStorage.setItem(key, JSON.stringify({ ...stored, ...next, submissions: remaining }));
      } catch { /* The composer state below remains authoritative for this tab. */ }
      if (activeComposerScope.current === scope) {
        replaceComposerDraft(next.content, scope);
        setAttachments(next.attachments);
        setReferences(next.references);
        setWorkspaceReferences(next.workspaceReferences);
        setComposerAnnotations(next.annotations);
        if (!readComposerSubmissions(key).some(item => item.restored)) {
          setSubmissionRecoveryNotice(notice => notice?.scope === scope ? undefined : notice);
        }
      }
      persistComposerDraft(scope);
    };
    const resolve = async () => {
      for (const { message } of restoredSubmissions) {
        const boundMessage: BoundQueuedMessage = { ...message, bindingId: message.scope };
        try {
          const status = await api.messageSubmissionStatus(workspace.id, boundMessage.bindingId, boundMessage.id);
          if (activeComposerScope.current !== boundMessage.bindingId) continue;
          if (status.phase === 'DELIVERED' && status.event_id) {
            withdrawRestoredSubmission(message);
            showOptimisticUserBubble(boundMessage, 'pending-user', 'submitting');
            updateLocalMessageProjections(current => {
              const projection = current.get(boundMessage.id);
              if (projection && projection.scope === boundMessage.bindingId) {
                current.set(boundMessage.id, {
                  ...projection,
                  canonicalEventId: status.event_id!,
                  state: 'accepted',
                  confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
                });
              }
            });
            releaseDeferredFormalUserEvents(boundMessage.bindingId);
            if (!message.nativeGuidance) {
              setPendingSubmissionConfirmation({
                submissionId: boundMessage.id,
                bindingId: boundMessage.bindingId,
                cursor: status.event_id,
                expiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
              });
              setActiveTurnEventId(status.event_id);
            }
            refresh(boundMessage.bindingId);
          } else if (status.phase === 'DISPATCHING' || status.phase === 'PREPARING') {
            withdrawRestoredSubmission(message);
            showOptimisticUserBubble(boundMessage, 'pending-user', 'submitting');
            startSubmissionStatusPolling(boundMessage);
          }
          // FAILED keeps the restored composer content for a direct resend;
          // AMBIGUOUS keeps the existing "please verify" notice.
        } catch {
          // NOT_FOUND means the request never reached the fence; transient
          // read errors keep the conservative restored state.
        }
      }
    };
    // Dependency churn must not drop an in-flight status read: the checked-id
    // guard prevents a second read, and the active-scope check above already
    // ignores results for a conversation the user has left.
    void resolve();
  }, [api, composerScope, host.id, persistComposerDraft, refresh, releaseDeferredFormalUserEvents, replaceComposerDraft, selected, showOptimisticUserBubble, startSubmissionStatusPolling, updateLocalMessageProjections, workspace]);
  const send = useMutation({
    mutationFn: (message: BoundQueuedMessage) => {
      if (restoredSubmissionIds.current.has(message.id)) throw new ApiError('消息已取消', 'AGENT_MESSAGE_CANCELLED', {}, 409);
      return api.sendMessage(workspace!.id, message.bindingId, message.content, message.items, message.references.map(item => ({ event_id: item.eventId, content: item.content, source_binding_id: item.sourceBindingId, ...(item.compactStart !== undefined && item.compactEnd !== undefined ? { selection: { compact_start: item.compactStart, compact_end: item.compactEnd } } : {}) })), message.workspaceReferences ?? [], messageAnnotations(message.annotations, message.references), message.id, message.answeredQuestion);
    },
    onMutate: message => {
      if (restoredSubmissionIds.current.has(message.id)) return { optimisticEventId: undefined, nativeGuidance: true };
      // The cached hydration describes the preceding turn. Preserve its screen
      // while ensuring a hot revisit reconciles this new turn, including after
      // the POST confirmation window expires or the workbench remounts.
      const key = sessionQueryKey(host, 'conversation-trusted-hydration', workspace!.id, message.bindingId);
      const trusted = queryClient.getQueryData<TrustedHydration>(key);
      if (trusted) {
        const running = { ...trusted, running: true, needsRefresh: true };
        trustedHydrations.current.set(message.bindingId, running);
        queryClient.setQueryData(key, running);
      }
      return {
        optimisticEventId: localMessageProjections.current.get(message.id)?.renderKey,
        nativeGuidance: message.nativeGuidance === true,
      };
    },
    onSuccess: (value, message, context) => {
      outgoingSubmissions.current.delete(message.id);
      sendingMessageIds.current.delete(message.id);
      if (restoredSubmissionIds.current.has(message.id)) return;
      const eventId = value.event_id ?? undefined;
      if (eventId) acknowledgeSubmission(message);
      if (!context?.nativeGuidance && activeComposerScope.current === message.bindingId) {
        setForegroundTurn(current => current?.submissionId === message.id
          ? { ...current, cursor: eventId }
          : current);
      }
      if (eventId && !context?.nativeGuidance) setConversationUnread(message.bindingId, false);
      if (eventId && !context?.nativeGuidance && activeComposerScope.current === message.bindingId) {
        setPendingSubmissionConfirmation({
          submissionId: message.id,
          bindingId: message.bindingId,
          cursor: eventId,
          expiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
        });
      }
      if (eventId && context?.optimisticEventId) {
        updateLocalMessageProjections(current => {
          const projection = current.get(message.id);
          if (!projection || projection.scope !== message.bindingId) return;
          current.set(message.id, { ...projection, canonicalEventId: eventId, state: 'accepted', confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS });
        });
        releaseDeferredFormalUserEvents(message.bindingId);
      }
      if (eventId && !context?.nativeGuidance && activeComposerScope.current === message.bindingId) {
        setActiveTurnEventId(eventId);
        // A message acknowledgement alone is not a terminal state. Refresh the
        // exact native projection once, while the formal-event bridge above
        // keeps a stale preceding idle snapshot from winning the render.
        forceReadinessRefresh.current = true;
        void queryClient.invalidateQueries({
          queryKey: sessionQueryKey(host, 'conversation-input-readiness', workspace!.id, message.bindingId),
          exact: true,
        });
      }
      refresh(message.bindingId);
    },
    onError: (error, message, context) => {
      outgoingSubmissions.current.delete(message.id);
      sendingMessageIds.current.delete(message.id);
      if (error instanceof ApiError && error.code === 'AGENT_MESSAGE_CANCELLED') {
        restoreCancelledSubmission(message);
        return;
      }
      if (restoredSubmissionIds.current.has(message.id)) return;
      setForegroundTurn(current => current?.submissionId === message.id ? undefined : current);
      if (error instanceof ApiError && error.code === 'AGENT_MESSAGE_DELIVERY_AMBIGUOUS') {
        // The native append may have succeeded, but this browser cannot prove
        // which formal event it created. Never render that uncertain local
        // projection beside the authoritative event branch.
        removeLocalMessageProjection(message.id, message.bindingId);
        restoreUnconfirmedSubmission(message);
        reportOperationError(message.bindingId, error);
        return;
      }
      const persistedCursor = error instanceof ApiError
        && error.code === 'AGENT_RUN_CAPACITY_EXCEEDED'
        && error.details.event_persisted === true
        && typeof error.details.cursor === 'string'
        ? error.details.cursor
        : undefined;
      if (persistedCursor) {
        acknowledgeSubmission(message);
        updateLocalMessageProjections(current => {
          const projection = current.get(message.id);
          if (!projection || projection.scope !== message.bindingId) return;
          current.set(message.id, {
            ...projection,
            canonicalEventId: persistedCursor,
            state: 'accepted',
            confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
          });
        });
        releaseDeferredFormalUserEvents(message.bindingId);
        if (!context?.nativeGuidance && activeComposerScope.current === message.bindingId) {
          setActiveTurnEventId(persistedCursor);
          setPendingSubmissionConfirmation({
            submissionId: message.id,
            bindingId: message.bindingId,
            cursor: persistedCursor,
            expiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
          });
          // The formal event is already durable. Present the existing native
          // resume action so the next request can only target `/run`.
          setTurnState('paused');
        }
        refresh(message.bindingId);
        reportOperationError(message.bindingId, error);
        return;
      }
      if (error instanceof ApiError && error.code.startsWith('AGENT_HISTORY_')) {
        acknowledgeSubmission(message);
        removeLocalMessageProjection(message.id, message.bindingId);
        const snapshot = composerDraftsByScope.current.get(message.bindingId);
        if (!snapshot?.content.trim() && !snapshot?.attachments.length && !snapshot?.references.length && !snapshot?.workspaceReferences.length && !snapshot?.annotations.length) {
          composerDraftsByScope.current.set(message.bindingId, {
            content: message.content, attachments: message.items, references: message.references,
            workspaceReferences: message.workspaceReferences ?? [], annotations: message.annotations,
          });
          if (activeComposerScope.current === message.bindingId) {
            replaceComposerDraft(message.content, message.bindingId);
            setAttachments(message.items); setReferences(message.references);
            setWorkspaceReferences(message.workspaceReferences ?? []); setComposerAnnotations(message.annotations);
          }
          persistComposerDraft(message.bindingId);
        } else {
          const restored = { ...message, deliveryState: 'queued' as const, requiresRetry: true };
          if (activeComposerScope.current === message.bindingId) {
            commitQueuedMessages(current => current.some(item => item.id === message.id) ? current : [restored, ...current]);
          } else if (workspace) {
            const key = host.queuedMessagesStorageKey(workspace.id, message.bindingId);
            const queue = readQueuedMessages(key);
            if (!queue.some(item => item.id === message.id)) writeQueuedMessages(key, [restored, ...queue]);
          }
        }
        if (activeComposerScope.current === message.bindingId) {
          setPendingSubmissionConfirmation(current => current?.submissionId === message.id ? undefined : current);
          if (!message.nativeGuidance) {
            setActiveTurnEventId(undefined); setRequestStartedAt(undefined); setTurnState('idle');
          }
        }
        reportOperationError(message.bindingId, error);
        return;
      }
      if (error instanceof ApiError && error.code === 'AGENT_MESSAGE_SUBMISSION_EXISTS') {
        const phase = error.details?.phase;
        const eventId = typeof error.details?.event_id === 'string' ? error.details.event_id : undefined;
        if (phase === 'DELIVERED' && eventId) {
          acknowledgeSubmission(message);
          updateLocalMessageProjections(current => {
            const projection = current.get(message.id);
            if (!projection || projection.scope !== message.bindingId) return;
            current.set(message.id, {
              ...projection,
              canonicalEventId: eventId,
              state: 'accepted',
              confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
            });
          });
          releaseDeferredFormalUserEvents(message.bindingId);
          if (!context?.nativeGuidance && activeComposerScope.current === message.bindingId) {
            setPendingSubmissionConfirmation({
              submissionId: message.id,
              bindingId: message.bindingId,
              cursor: eventId,
              expiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS,
            });
            setActiveTurnEventId(eventId);
          }
          refresh(message.bindingId);
          return;
        }
        if (phase === 'DISPATCHING' || phase === 'PREPARING') {
          // The original submission is still waiting for the native step
          // boundary. Keep the submitting bubble (formal user events stay
          // deferred) and resolve the durable outcome with bounded polling.
          showOptimisticUserBubble(message, 'pending-user', 'submitting');
          startSubmissionStatusPolling(message);
          return;
        }
      }
      restoreUnconfirmedSubmission(message);
      if (error instanceof ApiError && error.status >= 400 && error.status < 500
        && !['REQUEST_TIMEOUT', 'AGENT_MESSAGE_SUBMISSION_EXISTS'].includes(error.code)) acknowledgeSubmission(message);
      if (context?.nativeGuidance) {
        removeLocalMessageProjection(message.id, message.bindingId);
        reportOperationError(message.bindingId, error);
        return;
      }
      if (error instanceof ApiError && error.code === 'AGENT_CONVERSATION_BUSY') {
        removeLocalMessageProjection(message.id, message.bindingId);
        if (activeComposerScope.current === message.bindingId) {
          setActiveTurnEventId(undefined);
          setTurnState('running');
        }
        return;
      }
      removeLocalMessageProjection(message.id, message.bindingId);
      if (activeComposerScope.current === message.bindingId) {
        setPendingSubmissionConfirmation(current => current?.submissionId === message.id ? undefined : current);
        setActiveTurnEventId(undefined);
        setRequestStartedAt(undefined);
        setTurnState('idle');
      }
      reportOperationError(message.bindingId, error);
    },
  });
  const dispatchMessage = useCallback((message: BoundQueuedMessage, immediate = false) => {
    if (sendingMessageIds.current.has(message.id)) return;
    const retained = retainSubmission(message);
    if (!retained) return;
    message = { ...retained, bindingId: message.bindingId };
    if (sendingMessageIds.current.has(message.id)) return;
    sendingMessageIds.current.add(message.id);
    outgoingSubmissions.current.set(message.id, message);
    const showLocalMessage = () => {
      setStreamCompletedBindingId(current => current === message.bindingId ? undefined : current);
      if (!message.nativeGuidance) {
        setForegroundTurn({ submissionId: message.id, bindingId: message.bindingId, submittedAt: Date.now() });
      }
      // The current page owns its submitted user bubble. Its event relationship
      // is only known once the formal OpenHands event is available, so never
      // infer a parent from a potentially stale browser event window.
      showOptimisticUserBubble(message, 'pending-user', 'submitting');
      if (!message.nativeGuidance) {
        setActiveTurnEventId(undefined);
        setRequestStartedAt(current => current ?? Date.now());
        setTurnState('running');
      }
    };
    if (immediate) flushSync(showLocalMessage);
    else showLocalMessage();
    if (queuedMessagesRef.current.some(item => item.id === message.id)) {
      commitQueuedMessages(current => current.filter(item => item.id !== message.id));
    }
    if (immediate) window.setTimeout(() => send.mutate(message), 0);
    else send.mutate(message);
  }, [commitQueuedMessages, retainSubmission, send, showOptimisticUserBubble]);
  const dispatchBackgroundQueuedMessage = useCallback(async (bindingId: string) => {
    if (!workspace || bindingId === activeComposerScope.current) return;
    const storageKey = host.queuedMessagesStorageKey(workspace.id, bindingId);
    if (!readQueueMode(host.queueModeStorageKey(workspace.id, bindingId))) return;
    const queueHead = readQueuedMessages(storageKey).find(message => message.scope === bindingId);
    if (!queueHead || queueHead.requiresRetry || backgroundQueueDispatches.current.has(queueHead.id) || sendingMessageIds.current.has(queueHead.id)) return;
    backgroundQueueDispatches.current.add(queueHead.id);
    let accepted = false;
    try {
      const readiness = await api.inputReadiness(workspace.id, bindingId);
      if (!readiness.ready || !conversationHasReachedTerminalState(readiness.execution_status)) return;
      const currentQueue = readQueuedMessages(storageKey);
      if (currentQueue[0]?.id !== queueHead.id) return;
      if (!retainSubmission(queueHead)) return;
      writeQueuedMessages(storageKey, currentQueue.filter(message => message.id !== queueHead.id));
      sendingMessageIds.current.add(queueHead.id);
      const receipt = await api.sendMessage(
        workspace.id, bindingId, queueHead.content, queueHead.items,
        queueHead.references.map(item => ({
          event_id: item.eventId, content: item.content, source_binding_id: item.sourceBindingId,
          ...(item.compactStart !== undefined && item.compactEnd !== undefined
            ? { selection: { compact_start: item.compactStart, compact_end: item.compactEnd } }
            : {}),
        })),
        queueHead.workspaceReferences ?? [], messageAnnotations(queueHead.annotations, queueHead.references), queueHead.id, queueHead.answeredQuestion,
      );
      if (receipt.event_id) acknowledgeSubmission(queueHead);
      accepted = true;
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', workspace.id) });
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspace.id) });
    } catch (error) {
      // The durable recovery copy owns failures after dispatch. Never silently
      // auto-retry a POST whose acknowledgement may have been lost.
      accepted = true;
      reportOperationError(bindingId, error instanceof Error ? error : new Error('后台队列消息发送失败'));
    } finally {
      if (!accepted) {
        const currentQueue = readQueuedMessages(storageKey);
        if (!currentQueue.some(message => message.id === queueHead.id)) writeQueuedMessages(storageKey, [queueHead, ...currentQueue]);
      }
      sendingMessageIds.current.delete(queueHead.id);
      backgroundQueueDispatches.current.delete(queueHead.id);
    }
  }, [acknowledgeSubmission, api, host, queryClient, reportOperationError, retainSubmission, workspace]);
  const onBackgroundQueueStreamEvent = useCallback((bindingId: string, event: AgentStreamEvent) => {
    if (event.type !== 'event' || !event.event) return;
    const formalEvent = event.event;
    if (isOpenHandsConversationTerminalError(formalEvent)
      || (formalEvent.event_type === 'COMPLETED' && formalEvent.payload.event_name === 'FinishAction')
      || isOpenHandsAgentReply(formalEvent)) {
      void dispatchBackgroundQueuedMessage(bindingId);
    }
  }, [dispatchBackgroundQueuedMessage]);
  useEffect(() => {
    if (!workspace || !conversationActivityQuery.isSuccess || conversationActivityQuery.isPlaceholderData || !conversationActivityQuery.data || !pageVisible
      || activitySnapshot !== conversationActivityQuery.data) return;
    for (const bindingId of queuedMessageBindings(host, workspace.id)) {
      if (bindingId !== activeComposerScope.current && !runningConversationIds.has(bindingId)) void dispatchBackgroundQueuedMessage(bindingId);
    }
  }, [activitySnapshot, conversationActivityQuery.data, conversationActivityQuery.isPlaceholderData, conversationActivityQuery.isSuccess, dispatchBackgroundQueuedMessage, host, pageVisible, runningConversationIds, workspace]);
  const migrateStreaming = useMutation({
    mutationFn: (_message: QueuedMessage) => {
      void _message;
      const providerId = selected?.model_provider_id || contextQuery.data?.provider_id;
      if (!providerId) throw new ApiError('此历史会话缺少可迁移的模型供应商，请新建会话。', 'AGENT_CONVERSATION_PROVIDER_REQUIRED', {}, 409);
      const provider = connectedProviders.find(item => item.id === providerId);
      return api.migrateStreamingConversation(
        workspace!.id,
        selected!.id,
        providerId,
        selected?.model_name || configuredModelName(provider, contextQuery.data?.model_name),
        selected?.model_name ? selected.reasoning_effort : contextQuery.data?.reasoning_effort,
      );
    },
    onSuccess: (value, message) => {
      if (!workspace) return;
      const nextScopeMessage: QueuedMessage = {
        ...message,
        scope: value.id,
        deliveryState: 'queued',
        nativeGuidance: false,
      };
      const retained = retainSubmission(nextScopeMessage);
      if (!retained) return;
      acknowledgeSubmission(message);
      commitQueuedMessages(current => current.filter(item => item.id !== message.id));
      setPendingCreatedId(value.id);
      setPendingMigratedSend({ ...retained, bindingId: value.id });
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', workspace.id) });
      onNavigate(conversationPath(value.id));
    },
    onError: (error, message) => {
      // A failed streaming migration never proves delivery. Keep the browser
      // intent in its original scope so the user can select a provider, edit,
      // or explicitly retry it; only a successful migration moves it to a
      // new binding.
      restoreUnconfirmedSubmission({ ...message, bindingId: message.scope });
      reportOperationError(message.scope, error);
    },
  });
  const removePendingAttachmentFromScope = useCallback((id: string, scope: string) => {
    const ids = pendingAttachmentIdsByScope.current.get(scope);
    if (!ids) return;
    ids.delete(id);
    if (!ids.size) pendingAttachmentIdsByScope.current.delete(scope);
  }, []);
  const upload = useMutation({ mutationFn: ({ file, id, scope, bindingId, workDirectoryId }: { file: File; id: string; scope: string; bindingId?: string; workDirectoryId?: string }) => {
    const onProgress = (progress: number) => setPendingAttachments(current => current.map(item => item.id === id ? { ...item, progress } : item));
    return bindingId
      ? api.uploadConversationAttachment(workspace!.id, bindingId, file, onProgress)
      : api.uploadDraftAttachment(workspace!.id, file, workDirectoryId, scope, onProgress);
  }, onSuccess: (value, request) => {
    const removed = removedPendingAttachmentIds.current.delete(request.id);
    removePendingAttachmentFromScope(request.id, request.scope);
    setPendingAttachments(current => {
      const pending = current.find(item => item.id === request.id);
      if (pending?.previewUrl) URL.revokeObjectURL(pending.previewUrl);
      return current.filter(item => item.id !== request.id);
    });
    if (removed || discardedDraftScopes.current.has(request.scope)) {
      if (workspace && !request.bindingId) void api.deleteDraftAttachments(workspace.id, request.scope, value.path).catch(() => undefined);
      return;
    }
    const snapshot = composerDraftsByScope.current.get(request.scope) ?? { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] };
    const attachments = [...snapshot.attachments, value];
    composerDraftsByScope.current.set(request.scope, { ...snapshot, attachments });
    if (activeComposerScope.current === request.scope) setAttachments(attachments);
    persistComposerDraft(request.scope);
  }, onError: (_error, request) => {
    if (removedPendingAttachmentIds.current.delete(request.id) || discardedDraftScopes.current.has(request.scope)) {
      removePendingAttachmentFromScope(request.id, request.scope);
      return;
    }
    setPendingAttachments(current => current.map(item => item.id === request.id ? { ...item, state: 'failed', progress: 100 } : item));
  } });
  const startAttachmentUpload = useCallback((file: File) => {
    if (!composerScope) return;
    const id = randomId();
    const previewUrl = file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined;
    const pending = { id, scope: composerScope, file, filename: file.name, mimeType: file.type, previewUrl, progress: 0, state: 'uploading' as const };
    const scopePendingIds = pendingAttachmentIdsByScope.current.get(composerScope) ?? new Set<string>();
    scopePendingIds.add(id);
    pendingAttachmentIdsByScope.current.set(composerScope, scopePendingIds);
    setPendingAttachments(current => [...current, pending]);
    persistComposerDraft(composerScope);
    upload.mutate({ file, id, scope: composerScope, bindingId: selected?.id, workDirectoryId: conversationDraft?.workDirectoryId });
  }, [composerScope, conversationDraft?.workDirectoryId, persistComposerDraft, selected?.id, upload]);
  const addWorkspaceReferences = useCallback((paths: string[]) => {
    setWorkspaceReferences(current => [...current, ...paths.flatMap(path => current.some(reference => reference.path === path) ? [] : [{ path, kind: 'file' as const, display_name: path.split('/').filter(Boolean).pop() ?? path }])]);
  }, []);
  const addConversationReference = useCallback(({ bindingId, title }: { bindingId: string; eventId: string; title: string }) => {
    setReferences(current => current.some(reference => reference.sourceBindingId === bindingId) ? current : [...current, { eventId: '', content: title, sourceBindingId: bindingId, title }]);
  }, []);
  const acceptsConversationDrop = useCallback((event: React.DragEvent<HTMLElement>) => Boolean(canCompose && composerScope) && ((features.attachments && event.dataTransfer.types.includes('Files'))
    || event.dataTransfer.types.includes(WORKSPACE_FILE_TRANSFER_TYPE)
    || event.dataTransfer.types.includes(CONVERSATION_REFERENCE_TRANSFER_TYPE)), [canCompose, composerScope, features.attachments]);
  const clearConversationDrop = useCallback(() => {
    setConversationDropActive(false);
  }, []);
  useEffect(() => {
    clearConversationDrop();
    window.addEventListener('dragend', clearConversationDrop);
    window.addEventListener('drop', clearConversationDrop);
    window.addEventListener('blur', clearConversationDrop);
    return () => {
      window.removeEventListener('dragend', clearConversationDrop);
      window.removeEventListener('drop', clearConversationDrop);
      window.removeEventListener('blur', clearConversationDrop);
    };
  }, [canCompose, composerScope, clearConversationDrop]);
  const handleConversationDrop = useCallback((event: React.DragEvent<HTMLElement>) => {
    if (!acceptsConversationDrop(event)) return;
    event.preventDefault();
    const files = features.attachments && composerScope ? transferredFiles(event.dataTransfer) : [];
    const workspacePaths = transferredWorkspacePaths(event.dataTransfer);
    const conversationReference = transferredConversationReference(event.dataTransfer);
    clearConversationDrop();
    if (conversationReference) addConversationReference(conversationReference);
    if (workspacePaths.length) addWorkspaceReferences(workspacePaths);
    files.forEach(startAttachmentUpload);
  }, [acceptsConversationDrop, addConversationReference, addWorkspaceReferences, clearConversationDrop, composerScope, features.attachments, startAttachmentUpload]);
  const retryPendingAttachment = useCallback((id: string) => {
    const pending = pendingAttachments.find(item => item.id === id);
    if (!pending || !composerScope || pending.scope !== composerScope) return;
    setPendingAttachments(current => current.map(item => item.id === id ? { ...item, state: 'uploading', progress: 0 } : item));
    upload.mutate({ file: pending.file, id, scope: pending.scope, bindingId: selected?.id, workDirectoryId: conversationDraft?.workDirectoryId });
  }, [composerScope, conversationDraft?.workDirectoryId, pendingAttachments, selected?.id, upload]);
  const removePendingAttachment = useCallback((id: string) => {
    removedPendingAttachmentIds.current.add(id);
    setPendingAttachments(current => {
      const pending = current.find(item => item.id === id);
      if (pending?.previewUrl) URL.revokeObjectURL(pending.previewUrl);
      if (pending) removePendingAttachmentFromScope(id, pending.scope);
      return current.filter(item => item.id !== id);
    });
  }, [removePendingAttachmentFromScope]);
  const fork = useMutation({
    mutationFn: (request: ConversationForkRequest) => api.forkConversation(request.workspaceId, request.bindingId, request.eventId),
    onMutate: request => {
      setForkCreations(current => [...current, { request }]);
      if (request.scope !== forkCreationScope.current) return;
      pendingForkRevealKey.current = request.key;
      setOperationError(undefined);
      setSidebarListMode('workspaces');
      setConversationRailCollapsed(false);
      updateSidebarCollapse(current => ({ ...current, groups: current.groups.filter(id => id !== (request.workDirectoryId ?? 'root')) }));
    },
    onSuccess: (value, request) => {
      setForkCreations(current => current.map(item => item.request.key === request.key ? { request, result: value } : item));
      if (request.scope !== forkCreationScope.current) return;
      queryClient.setQueryData(sessionQueryKey(host, 'conversation', request.workspaceId, value.id), value);
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversations', request.workspaceId) });
      // Choosing another conversation while the fork is creating must not
      // let the old callback take over that new conversation's route.
      if (activeComposerScope.current !== request.bindingId) return;
      setPendingCreatedId(value.id);
      setSidebarRevealBindingId(value.id);
      onNavigate(conversationPath(value.id));
    },
    onError: (error, request) => {
      setForkCreations(current => current.map(item => item.request.key === request.key ? { request, error } : item));
      if (request.scope === forkCreationScope.current) reportOperationError(request.bindingId, error);
    },
    onSettled: (_value, _error, request) => { forkRequestLocks.current.delete(conversationForkLockKey(request)); },
  });
  const requestFork = (eventId: string) => {
    if (!workspace || !selected) return;
    const request: ConversationForkRequest = {
      key: randomId(), workspaceId: workspace.id, bindingId: selected.id, eventId,
      title: `Fork · ${selected.display_title || '会话'}`,
      workDirectoryId: selected.work_directory_id, scope: familyDeletionScope,
    };
    const lockKey = conversationForkLockKey(request);
    if (forkRequestLocks.current.has(lockKey)) return;
    forkRequestLocks.current.add(lockKey);
    const directoryName = selected.work_directory_id
      ? workDirectories.find(directory => directory.id === selected.work_directory_id)?.display_name ?? '当前工作区'
      : '节点工作目录';
    void dialog.confirm({ title: '从此处分叉会话？', message: `将保留当前会话在“${directoryName}”中的工作目录和截至此回复的历史记录，创建一条可独立继续的新会话。源会话不会被修改。`, confirmLabel: '创建分叉会话' }).then(confirmed => {
      if (!confirmed || request.scope !== forkCreationScope.current) { forkRequestLocks.current.delete(lockKey); return; }
      fork.mutate(request);
    });
  };
  const condense = useMutation({
    mutationFn: ({ workspaceId, bindingId }: { workspaceId: string; bindingId: string }) => api.condenseConversation(workspaceId, bindingId),
    onMutate: request => {
      setOperationError(undefined);
      setCondensationStatus({
        bindingId: request.bindingId,
        startedAt: Date.now(),
        existingEventIds: new Set(displayedEvents.map(event => event.id)),
      });
    },
    onSuccess: (value, request) => {
      setCondensationStatus(current => current?.bindingId === request.bindingId
        ? { ...current, taskId: value.task_id ?? undefined }
        : current);
      if (request.bindingId === activeComposerScope.current) void synchronizeConversationEvents(true, 'condensation_accepted');
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', request.workspaceId) });
    },
    onError: (error, request) => {
      setCondensationStatus(current => current?.bindingId === request.bindingId ? undefined : current);
      if (request.bindingId === activeComposerScope.current) reconcileConversationProjection();
      reportOperationError(request.bindingId, error);
    },
  });
  const interrupt = useMutation({
    mutationFn: (request: { workspaceId: string; bindingId: string }) => api.interruptConversation(request.workspaceId, request.bindingId),
    onMutate: request => {
      if (request.bindingId !== activeComposerScope.current) return;
      setOperationError(undefined);
      setTurnState('pausing');
    },
    onSuccess: (_value, request) => {
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', request.workspaceId) });
      if (request.bindingId !== activeComposerScope.current) return;
      reconcileConversationProjection('pause_post_action');
      onHostStateChanged?.();
    },
    onError: (error, request) => {
      if (request.bindingId !== activeComposerScope.current) return;
      setTurnState(current => current === 'pausing' ? 'running' : current);
      reportOperationError(request.bindingId, error);
    },
  });
  const cancelSubmission = useMutation({
    mutationFn: (request: { workspaceId: string; message: BoundQueuedMessage }) =>
      api.cancelMessageSubmission(request.workspaceId, request.message.bindingId, request.message.id),
    onMutate: ({ message }) => setCancellingSubmission({ bindingId: message.bindingId, submissionId: message.id }),
    onSuccess: (result, { workspaceId, message }) => {
      if (result.cancelled) restoreCancelledSubmission(message);
      else interrupt.mutate({ workspaceId, bindingId: message.bindingId });
    },
    onError: (error, { message }) => reportOperationError(message.bindingId, error),
    onSettled: (_value, _error, { message }) => setCancellingSubmission(current => current?.submissionId === message.id ? undefined : current),
  });
  const cancelBootstrap = useMutation({
    mutationFn: (request: { workspaceId: string; message: QueuedMessage }) =>
      api.cancelConversationBootstrap?.(request.workspaceId, request.message.scope) ?? Promise.resolve({ cancelled: false }),
    onMutate: ({ message }) => setCancellingSubmission({ bindingId: message.scope, submissionId: message.id }),
    // A cancelled creation answers AGENT_MESSAGE_CANCELLED and the creation
    // request's own onError restores the composer. A first user event that was
    // already delivered cannot be retracted, so there is nothing to undo here.
    onError: (error, { message }) => reportOperationError(message.scope, error),
    onSettled: (_value, _error, { message }) => setCancellingSubmission(current => current?.submissionId === message.id ? undefined : current),
  });
  const requestInterrupt = useCallback(() => {
    if (!workspace || !selected || cancellingSubmission?.bindingId === selected.id
      || interrupt.isPending && interrupt.variables?.bindingId === selected.id) return;
    const reconnect = flowWeaveReconnect?.bindingId === selected.id ? flowWeaveReconnect : undefined;
    if (reconnect) {
      setFlowWeaveReconnect(undefined);
      setSuppressedRecoveryErrorIds(current => {
        const next = new Set(current);
        next.delete(reconnect.errorEventId);
        return next;
      });
      setExhaustedRecoveryErrorIds(current => new Set([...current, reconnect.errorEventId]));
    }
    const message = [...outgoingSubmissions.current.values()].reverse().find(item => item.bindingId === selected.id);
    if (message) {
      cancelSubmission.mutate({ workspaceId: workspace.id, message });
      return;
    }
    // Accepted native messages use the existing formal interrupt action.
    interrupt.mutate({ workspaceId: workspace.id, bindingId: selected.id });
  }, [cancelSubmission, cancellingSubmission?.bindingId, flowWeaveReconnect, interrupt, selected, workspace]);
  const resume = useMutation({
    mutationFn: (request: { workspaceId: string; bindingId: string }) => api.resumeConversation(request.workspaceId, request.bindingId),
    onMutate: request => {
      const queryKey = sessionQueryKey(host, 'conversation-input-readiness', request.workspaceId, request.bindingId);
      const previousReadiness = queryClient.getQueryData<AgentConversationInputReadiness>(queryKey);
      // A cached paused readiness predates this explicit control transition.
      queryClient.setQueryData<AgentConversationInputReadiness>(queryKey, current => current
        ? { ...current, ready: false, execution_status: 'resuming' }
        : current);
      if (request.bindingId === activeComposerScope.current) {
        forceReadinessRefresh.current = true;
        setTurnState('resuming');
      }
      return { previousReadiness };
    },
    onSuccess: (value, request) => {
      setConversationUnread(request.bindingId, false);
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-activity', request.workspaceId) });
      if (request.bindingId !== activeComposerScope.current) {
        void queryClient.invalidateQueries({
          queryKey: sessionQueryKey(host, 'conversation-input-readiness', request.workspaceId, request.bindingId),
          exact: true,
        });
        return;
      }
      if (value.cursor) setActiveTurnEventId(value.cursor);
      setTurnState('running');
      reconcileConversationProjection();
      onHostStateChanged?.();
    },
    onError: (error, request, context) => {
      const queryKey = sessionQueryKey(host, 'conversation-input-readiness', request.workspaceId, request.bindingId);
      queryClient.setQueryData<AgentConversationInputReadiness>(queryKey, current => (
        current?.execution_status === 'resuming' ? context?.previousReadiness : current
      ));
      void queryClient.invalidateQueries({ queryKey, exact: true });
      if (request.bindingId === activeComposerScope.current) setTurnState('paused');
      reportOperationError(request.bindingId, error);
    },
  });
  useEffect(() => {
    if (!selected || !latestRecoverableGatewayError
      || exhaustedRecoveryErrorIds.has(latestRecoverableGatewayError.id)) return;
    if (flowWeaveReconnect?.bindingId === selected.id) {
      setSuppressedRecoveryErrorIds(current => new Set([...current, latestRecoverableGatewayError.id]));
      return;
    }
    setSuppressedRecoveryErrorIds(current => new Set([...current, latestRecoverableGatewayError.id]));
    setFlowWeaveReconnect({
      bindingId: selected.id,
      errorEventId: latestRecoverableGatewayError.id,
      attempt: 1,
      baselineEventIds: new Set(currentFormalEvents.map(event => event.id)),
      resumeIssued: false,
    });
    setTurnState('reconnecting');
  }, [currentFormalEvents, exhaustedRecoveryErrorIds, flowWeaveReconnect, latestRecoverableGatewayError, selected]);
  useEffect(() => {
    if (!workspace || !selected || !flowWeaveReconnect
      || flowWeaveReconnect.bindingId !== selected.id) return;
    const progressed = currentFormalEvents.some(event => (
      !flowWeaveReconnect.baselineEventIds.has(event.id)
      && !isOpenHandsConversationTerminalError(event)
    ));
    if (progressed) {
      setFlowWeaveReconnect(undefined);
      setTurnState('running');
      reconcileConversationProjection('flowweave_reconnect_progress');
      return;
    }
    if (!flowWeaveReconnect.resumeIssued) {
      if (flowWeaveReconnect.attempt >= FLOWWEAVE_RECONNECT_MAX_ATTEMPTS) {
        setSuppressedRecoveryErrorIds(current => {
          const next = new Set(current);
          next.delete(flowWeaveReconnect.errorEventId);
          return next;
        });
        setExhaustedRecoveryErrorIds(current => new Set([...current, flowWeaveReconnect.errorEventId]));
        setFlowWeaveReconnect(undefined);
        setTurnState('idle');
        return;
      }
      setFlowWeaveReconnect(current => current
        && current.bindingId === selected.id
        && current.errorEventId === flowWeaveReconnect.errorEventId
        ? { ...current, resumeIssued: true }
        : current);
      void api.resumeConversation(workspace.id, selected.id)
        .then(() => reconcileConversationProjection('flowweave_reconnect_resume'))
        .catch(() => reconcileConversationProjection('flowweave_reconnect_error'));
      return;
    }
    const timer = window.setTimeout(() => {
      setFlowWeaveReconnect(current => current
        && current.bindingId === selected.id
        && current.errorEventId === flowWeaveReconnect.errorEventId
        ? { ...current, attempt: current.attempt + 1, resumeIssued: false }
        : current);
    }, FLOWWEAVE_RECONNECT_OBSERVATION_MS);
    return () => window.clearTimeout(timer);
  }, [api, currentFormalEvents, flowWeaveReconnect, reconcileConversationProjection, selected, workspace]);

  const decideConfirmation = useMutation({
    mutationFn: (accept: boolean) => api.decideConfirmation(workspace!.id, selected!.id, pendingConfirmation!.pending_actions_digest!, accept, confirmationReason.trim()),
    onSuccess: value => {
      const cursor = value.cursor ?? undefined;
      if (cursor) setActiveTurnEventId(current => current ?? cursor);
      setConfirmationReason('');
      setRequestStartedAt(Date.now());
      setTurnState('running');
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'conversation-confirmation', workspace!.id, selected!.id) });
      refresh();
    },
    onError: error => reportOperationError(selected?.id, error),
  });
  const rewrite = useMutation({
    mutationFn: ({ bindingId, eventId, content, attachments, references, workspaceReferences, annotations }: RewriteRequest) => api.rerunMessage(
      workspace!.id, bindingId, eventId, content, attachments, references, workspaceReferences, annotations,
    ),
    onMutate: request => {
      const scope = request.bindingId;
      const hiddenEventsKey = sessionQueryKey(host, 'rewritten-event-ids', projectionIdentity, workspace?.id, scope);
      const optimisticEventId = `pending-rewrite:${randomId()}`;
      const branch = eventBranchIds(displayedEvents, request.eventId);
      const branchSubmissionIds = new Set(displayedEvents.flatMap(event => {
        const submissionId = event.payload._flowweave_submission_id;
        return branch.has(event.id) && typeof submissionId === 'string' ? [submissionId] : [];
      }));
      const replacementParentId = displayedEvents.find(event => event.id === request.eventId)?.payload.parent_id;
      const removedProjections: LocalMessageProjection[] = [];
      commitQueuedMessages(() => []);
      updateLocalMessageProjections(current => {
        for (const [submissionId, item] of current) {
          if (item.scope !== scope) continue;
          if (item.state === 'queued') {
            current.delete(submissionId);
            continue;
          }
          if ((item.canonicalEventId && branch.has(item.canonicalEventId)) || branchSubmissionIds.has(submissionId)) {
            removedProjections.push(item);
            current.delete(submissionId);
          }
        }
        current.set(optimisticEventId, {
          submissionId: optimisticEventId,
          scope,
          renderKey: optimisticEventId,
          replacedEventId: request.eventId,
          state: 'submitting',
          event: { id: optimisticEventId, event_type: 'MESSAGE', payload: {
            source: 'user', content: request.content, parent_id: replacementParentId,
            attachments: request.attachments,
            conversation_references: request.references,
            workspace_references: request.workspaceReferences,
            collaboration_annotations: request.annotations,
          } },
          formalEventIdsAtSubmission: snapshotFormalEventIds(scope),
        });
      });
      queryClient.setQueryData<Set<string>>(hiddenEventsKey, current => new Set([...(current ?? []), ...branch]));
      setActiveTurnEventId(undefined);
      setRequestStartedAt(Date.now());
      setTurnState('running');
      return { scope, optimisticEventId, branch, hiddenEventsKey, removedProjections };
    },
    onSuccess: (value, request, context) => {
      const eventId = value.event_id ?? undefined;
      if (eventId && context) {
        if (activeComposerScope.current === context.scope) setActiveTurnEventId(eventId);
        updateLocalMessageProjections(current => {
          const projection = current.get(context.optimisticEventId);
          if (!projection) return;
          current.set(context.optimisticEventId, { ...projection, canonicalEventId: eventId, state: 'accepted', confirmationExpiresAt: Date.now() + SUBMISSION_EVENT_CONFIRMATION_TIMEOUT_MS });
        });
        releaseDeferredFormalUserEvents(context.scope);
      }
      refresh(context?.scope);
    },
    onError: (error, _request, context) => {
      if (context) {
        updateLocalMessageProjections(current => {
          current.delete(context.optimisticEventId);
          for (const projection of context.removedProjections) current.set(projection.submissionId, projection);
        });
        if (getAgentSessionCacheIdentity() === projectionIdentity) {
          queryClient.setQueryData<Set<string>>(context.hiddenEventsKey, current => (
            current && new Set([...current].filter(eventId => !context.branch.has(eventId)))
          ));
        }
        releaseDeferredFormalUserEvents(context.scope, true);
      }
      if (context && activeComposerScope.current === context.scope) {
        setRequestStartedAt(undefined);
        setTurnState('paused');
      }
      reportOperationError(context?.scope, error);
    },
  });
  useEffect(() => {
    if (!pendingMigratedSend || selected?.id !== pendingMigratedSend.bindingId || send.isPending) return;
    const message = pendingMigratedSend;
    setPendingMigratedSend(undefined);
    dispatchMessage(message);
  }, [dispatchMessage, pendingMigratedSend, selected?.id, send.isPending]);
  useEffect(() => {
    if (turnState !== 'pausing' || !inputReadinessQuery.data?.ready) return;
    if (pendingRewrite) {
      const request = pendingRewrite;
      setPendingRewrite(undefined);
      rewrite.mutate(request);
    } else setTurnState('paused');
  }, [inputReadinessQuery.data?.ready, pendingRewrite, rewrite, turnState]);
  const requestRewrite = useCallback((eventId: string, content: string) => {
    if (!workspace || !selected) return;
    const original = displayedEvents.find(event => event.id === eventId);
    const request: RewriteRequest = {
      bindingId: selected.id,
      eventId,
      content,
      attachments: original?.payload.attachments,
      references: original?.payload.conversation_references,
      workspaceReferences: original?.payload.workspace_references,
      annotations: original?.payload.collaboration_annotations,
    };
    if (effectiveTurnState === 'running') {
      setPendingRewrite(request);
      interrupt.mutate({ workspaceId: workspace.id, bindingId: selected.id });
      return;
    }
    if (effectiveTurnState === 'pausing') {
      setPendingRewrite(request);
      return;
    }
    if (effectiveTurnState === 'idle' || effectiveTurnState === 'paused') rewrite.mutate(request);
  }, [displayedEvents, effectiveTurnState, interrupt, rewrite, selected, workspace]);
  const currentConversationSubmitting = (
    send.isPending && send.variables?.bindingId === selected?.id && !restoredSubmissionIds.current.has(send.variables.id)
  ) || (
    rewrite.isPending && rewrite.variables?.bindingId === selected?.id
  ) || (
    bootstrap.isPending && pendingBootstrap?.draft.id === conversationDraft?.id
  ) || submissionConfirmationPending || activeLocalMessageProjections.some(projection => projection.state === 'submitting');
  const openConversationDraft = useCallback(async (next: Omit<ConversationDraft, 'id'>, options: { restoreRecovery?: boolean; selectStandaloneRoot?: boolean } = {}) => {
    if (pendingBootstrap) pendingBootstrapSelectionScope.current = undefined;
    const outgoingScope = activeComposerScope.current;
    const draftRoute = (workDirectoryId?: string) => {
      if (host.id !== 'agent-workspace' || !workDirectoryId) return host.rootPath;
      return `${host.rootPath}?draft_work_directory_id=${encodeURIComponent(workDirectoryId)}`;
    };
    if (outgoingScope) persistComposerDraft(outgoingScope);
    if (!options.restoreRecovery && workspace && conversationDraft && outgoingScope === conversationDraft.id
      && pendingBootstrap?.draft.id !== conversationDraft.id && bootstrapRecovery?.draft.id !== conversationDraft.id) {
      const snapshot = composerDraftsByScope.current.get(conversationDraft.id) ?? {
        content: composerDraftRef.current,
        attachments,
        references,
        workspaceReferences,
        annotations: composerAnnotations,
      };
      const recovery = {
        draft: conversationDraft,
        ...snapshot,
        providerId: newConversationProviderId,
        modelName: newConversationModelName,
        reasoningEffort: newConversationReasoningEffort,
      };
      const draftKey = conversationDraft.workDirectoryId ?? 'root';
      const storageKey = conversationDraftStorageKey(host.id, workspace.id, conversationDraft.workDirectoryId);
      if (conversationDraftHasContent(recovery)) {
        writeConversationDraft(storageKey, recovery);
        setRecoverableConversationDrafts(current => ({ ...current, [draftKey]: recovery }));
      } else {
        writeConversationDraft(storageKey, undefined);
        setRecoverableConversationDrafts(current => {
          if (!current[draftKey]) return current;
          const next = { ...current };
          delete next[draftKey];
          return next;
        });
      }
    }
    setForegroundTurn(undefined);
    setActiveTurnEventId(undefined);
    setRequestStartedAt(undefined);
    setTurnState('idle');
    clearBootstrapRecovery();
    const recovery = options.restoreRecovery && workspace
      ? readConversationDraft(conversationDraftStorageKey(host.id, workspace.id, next.workDirectoryId))
      : undefined;
    if (recovery) {
      const snapshot = {
        content: recovery.content,
        attachments: recovery.attachments,
        references: recovery.references,
        workspaceReferences: recovery.workspaceReferences ?? [],
        annotations: recovery.annotations,
      };
      composerDraftsByScope.current.set(recovery.draft.id, snapshot);
      setConversationDraft(recovery.draft);
      replaceComposerDraft(snapshot.content, recovery.draft.id);
      setAttachments(snapshot.attachments);
      setReferences(snapshot.references);
      setWorkspaceReferences(snapshot.workspaceReferences);
      setComposerAnnotations(snapshot.annotations);
      setNewConversationProviderId(recovery.providerId);
      setNewConversationModelName(recovery.modelName);
      setNewConversationReasoningEffort(recovery.reasoningEffort);
    } else {
      const configuration = host.id === 'agent-workspace' && workspace
        ? await queryClient.fetchQuery({
          queryKey: sessionQueryKey(host, 'session-configuration', workspace.id, next.workDirectoryId ?? 'root'),
          queryFn: () => agentWorkspaceApi.agentWorkspaceSessionConfiguration(workspace.id, next.workDirectoryId),
          staleTime: 30_000,
        })
        : undefined;
      const draft = {
        ...next,
        id: randomId(),
        capabilityVersionIds: next.capabilityVersionIds ?? configuration?.capability_version_ids,
        credentialIds: next.credentialIds ?? configuration?.credential_ids,
      };
      composerDraftsByScope.current.set(draft.id, { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] });
      setConversationDraft(draft);
      replaceComposerDraft('', draft.id);
      setAttachments([]);
      setReferences([]); setWorkspaceReferences([]);
      setComposerAnnotations([]);
    }
    setPendingBootstrap(undefined);
    setWorkspaceScopeMigration(undefined);
    setScopedLiveEvents([]);
    updateLocalMessageProjections(current => { current.clear(); });
    deferredFormalUserEvents.current.clear();
    setTurnState('idle');
    const path = draftRoute(recovery?.draft.workDirectoryId ?? next.workDirectoryId);
    if (pageActiveRef.current) {
      onNavigate(path, false, options.selectStandaloneRoot && path === host.rootPath && host.id === 'agent-workspace'
        ? { standaloneAgentReturnTarget: 'root' }
        : undefined);
      requestAnimationFrame(() => composerRef.current?.focus());
    }
  }, [attachments, bootstrapRecovery, clearBootstrapRecovery, composerAnnotations, conversationDraft, host, newConversationModelName, newConversationProviderId, newConversationReasoningEffort, onNavigate, pendingBootstrap, persistComposerDraft, queryClient, references, replaceComposerDraft, updateLocalMessageProjections, workspace, workspaceReferences]);
  useEffect(() => {
    if (!pageActive || !autoOpenDraft || scheduleRoute || !workspace || selectedBindingId || conversationDraft || workspaceToolsScope) return;
    const directory = draftWorkDirectoryId
      ? workDirectoriesQuery.data?.items.find(item => item.id === draftWorkDirectoryId)
      : undefined;
    if (draftWorkDirectoryId && !directory) return;
    openConversationDraft({ workDirectoryId: directory?.id, displayName: directory?.display_name ?? '根工作区' }, { restoreRecovery: true });
  }, [autoOpenDraft, conversationDraft, draftWorkDirectoryId, openConversationDraft, pageActive, scheduleRoute, selectedBindingId, workDirectoriesQuery.data?.items, workspace, workspaceToolsScope]);
  const resumePendingBootstrap = useCallback(() => {
    const pending = pendingBootstrap;
    if (!pending) return;
    const draft = pending.draft;
    pendingBootstrapSelectionScope.current = draft.id;
    const outgoingScope = activeComposerScope.current;
    if (outgoingScope) persistComposerDraft(outgoingScope);
    composerDraftsByScope.current.set(draft.id, {
      content: '', attachments: [], references: [], workspaceReferences: [], annotations: [],
    });
    setConversationDraft(draft);
    replaceComposerDraft('', draft.id);
    setAttachments([]);
    setReferences([]);
    setWorkspaceReferences([]);
    setComposerAnnotations([]);
    setActivityPreviewBindingId(undefined);
    setWorkspaceScopeMigration(undefined);
    if (!pageActiveRef.current) return;
    const path = draft.workDirectoryId && host.id === 'agent-workspace'
      ? `${host.rootPath}?draft_work_directory_id=${encodeURIComponent(draft.workDirectoryId)}`
      : host.rootPath;
    onNavigate(path);
    requestAnimationFrame(() => composerRef.current?.focus());
  }, [host, onNavigate, pendingBootstrap, persistComposerDraft, replaceComposerDraft]);
  const enqueueDraft = useCallback((draftContent = composerDraftRef.current) => {
    const scopePendingAttachments = pendingAttachments.filter(item => item.scope === composerScope);
    if (scopePendingAttachments.some(item => item.state === 'failed')) {
      setOperationError(new Error('有附件不可用，请重新上传。'));
      return;
    }
    if (scopePendingAttachments.length) {
      setOperationError(new Error('附件正在上传，请稍候。'));
      return;
    }
    const content = draftContent.trim();
    if ((!content && !attachments.length && !references.length && !workspaceReferences.length && !composerAnnotations.length) || migrateStreaming.isPending || pendingMigratedSend || effectiveTurnState === 'pausing' || effectiveTurnState === 'resuming' || effectiveTurnState === 'reconnecting'
      || (!queueModeEnabled && effectiveTurnState === 'running')) return;
    if (!composerScope || (conversationDraft ? !canBootstrap || bootstrap.isPending : !canWrite || !selected)) return;
    const shouldQueue = selectedCondensing || effectiveTurnState === 'running';
    let message: QueuedMessage = { id: randomId(), scope: composerScope, content, items: attachments, references, workspaceReferences, annotations: composerAnnotations };
    if (selected && !shouldQueue) {
      const retained = retainSubmission(message);
      if (!retained) return;
      message = retained;
    } else if (conversationDraft && canBootstrap && !bootstrap.isPending) {
      const saved = writeBootstrapRecovery(host.bootstrapRecoveryStorageKey, {
        draft: conversationDraft, message, providerId: newConversationProviderId,
        modelName: newConversationModelName, reasoningEffort: newConversationReasoningEffort, attempts: 0,
      });
      if (!saved) {
        reportOperationError(message.scope, new Error('浏览器暂时无法保存消息，请释放本地存储空间后重试。'));
        return;
      }
    }
    replaceComposerDraft('');
    setOperationError(undefined);
    composerDraftsByScope.current.set(composerScope, { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] });
    if (workspace) clearConversationComposerDraft(host.id, workspace.id, composerScope);
    setAttachments([]);
    setReferences([]); setWorkspaceReferences([]); setComposerAnnotations([]);
    if (conversationDraft) {
      if (canBootstrap && !bootstrap.isPending) {
        pendingBootstrapSelectionScope.current = conversationDraft.id;
        setPendingBootstrap({ draft: conversationDraft, message });
        showOptimisticUserBubble(message, 'pending-bootstrap');
        setRequestStartedAt(Date.now());
        setTurnState('running');
        bootstrap.mutate(message);
      }
      else { replaceComposerDraft(content); setAttachments(attachments); setReferences(references); setWorkspaceReferences(workspaceReferences); setComposerAnnotations(composerAnnotations); }
      return;
    }
    if (!canWrite) { replaceComposerDraft(content); setAttachments(attachments); setReferences(references); setWorkspaceReferences(workspaceReferences); setComposerAnnotations(composerAnnotations); return; }
    if (!selected) return;
    // Only a live turn or context condensation may defer Enter into the
    // editable browser queue. Idle and paused conversations continue directly.
    const queuedMessage: QueuedMessage = {
      ...message,
      nativeGuidance: false,
      deliveryState: 'queued',
      createdAt: Date.now(),
    };
    if (shouldQueue) {
      commitQueuedMessages(items => [...items, queuedMessage]);
      return;
    }
    if (!selected.streaming_callback_ready) {
      migrateStreaming.mutate(queuedMessage);
      return;
    }
    dispatchMessage({ ...queuedMessage, bindingId: selected.id }, true);
  }, [attachments, bootstrap, canBootstrap, canWrite, commitQueuedMessages, composerAnnotations, composerScope, conversationDraft, dispatchMessage, effectiveTurnState, host, migrateStreaming, newConversationModelName, newConversationProviderId, newConversationReasoningEffort, pendingAttachments, pendingMigratedSend, queueModeEnabled, references, replaceComposerDraft, reportOperationError, retainSubmission, selected, selectedCondensing, showOptimisticUserBubble, workspace, workspaceReferences]);
  const sendDraftDirectly = useCallback((draftContent = composerDraftRef.current) => {
    if (selectedCondensing) {
      enqueueDraft(draftContent);
      return;
    }
    const scopePendingAttachments = pendingAttachments.filter(item => item.scope === composerScope);
    if (scopePendingAttachments.some(item => item.state === 'failed')) {
      setOperationError(new Error('有附件不可用，请重新上传。'));
      return;
    }
    if (scopePendingAttachments.length) {
      setOperationError(new Error('附件正在上传，请稍候。'));
      return;
    }
    const content = draftContent.trim();
    const hasComposerMessage = Boolean(content || attachments.length || references.length || workspaceReferences.length || composerAnnotations.length);
    if (!hasComposerMessage) {
      const queuedMessage = queuedMessages.find(message => message.deliveryState === 'queued' && message.scope === selected?.id);
      if (!queueModeEnabled || !queuedMessage || !canWrite || conversationDraft || migrateStreaming.isPending || pendingMigratedSend || !selected) return;
      // With an empty composer, Command/Alt+Enter promotes the queue head to
      // an immediate send. Historical conversations first receive the required
      // streaming migration; the queued item remains editable until it completes.
      if (!selected.streaming_callback_ready) {
        if (effectiveTurnState === 'idle') migrateStreaming.mutate(queuedMessage);
        return;
      }
      dispatchMessage({ ...queuedMessage, bindingId: selected.id, nativeGuidance: effectiveTurnState === 'running' });
      return;
    }
    if (!canWrite || conversationDraft || !selected || (!queueModeEnabled && effectiveTurnState === 'running')) return;
    if (effectiveTurnState === 'running' && !selected.streaming_callback_ready) {
      // A historical conversation cannot use OpenHands' native running-turn
      // append until its streaming bridge has been migrated. Keep the intent
      // safe and editable rather than attempting a request the server must
      // reject.
      enqueueDraft(draftContent);
      return;
    }
    const message = retainSubmission({
      id: randomId(),
      scope: selected.id,
      content,
      items: attachments,
      references,
      workspaceReferences,
      annotations: composerAnnotations,
      nativeGuidance: effectiveTurnState === 'running',
      deliveryState: 'queued',
      createdAt: Date.now(),
    });
    if (!message) return;
    replaceComposerDraft('');
    setOperationError(undefined);
    if (composerScope) composerDraftsByScope.current.set(composerScope, { content: '', attachments: [], references: [], workspaceReferences: [], annotations: [] });
    if (workspace && composerScope) clearConversationComposerDraft(host.id, workspace.id, composerScope);
    setAttachments([]);
    setReferences([]); setWorkspaceReferences([]); setComposerAnnotations([]);
    dispatchMessage({ ...message, bindingId: selected.id }, true);
  }, [attachments, canWrite, composerAnnotations, composerScope, conversationDraft, dispatchMessage, effectiveTurnState, enqueueDraft, host.id, migrateStreaming, pendingAttachments, pendingMigratedSend, queueModeEnabled, queuedMessages, references, replaceComposerDraft, retainSubmission, selected, selectedCondensing, workspace, workspaceReferences]);
  const answerPendingQuestion = useCallback((content: string, answeredQuestion?: string) => {
    if (!canWrite || conversationDraft || !selected || !pendingQuestion) return;
    setOperationError(undefined);
    if (pendingQuestion.action_id) dismissQuestionAction(pendingQuestion.action_id);
    // The answer is an ordinary user message; sending it is what resumes the
    // native WAITING_FOR_USER_INPUT conversation.
    dispatchMessage({
      id: randomId(),
      scope: selected.id,
      bindingId: selected.id,
      content,
      items: [],
      references: [],
      workspaceReferences: [],
      annotations: [],
      answeredQuestion,
      // Running: native follow-up; waiting/paused/finished: an ordinary new message.
      nativeGuidance: effectiveTurnState === 'running',
      deliveryState: 'queued',
      createdAt: Date.now(),
    }, true);
  }, [canWrite, conversationDraft, dismissQuestionAction, dispatchMessage, effectiveTurnState, pendingQuestion, selected]);
  const sendQueuedMessageImmediately = useCallback((message: QueuedMessage) => {
    if (selectedCondensing || !queueModeEnabled || !canWrite || effectiveTurnState !== 'running' || !selected?.streaming_callback_ready || message.scope !== selected.id || message.deliveryState !== 'queued') return;
    dispatchMessage({ ...message, bindingId: selected.id, nativeGuidance: true });
  }, [canWrite, dispatchMessage, effectiveTurnState, queueModeEnabled, selected, selectedCondensing]);
  const moveQueuedMessage = useCallback((sourceId: string, targetId: string) => {
    if (sourceId === targetId) return;
    commitQueuedMessages(items => {
      const sourceIndex = items.findIndex(item => item.id === sourceId);
      const targetIndex = items.findIndex(item => item.id === targetId);
      if (sourceIndex < 0 || targetIndex < 0) return items;
      const next = [...items];
      const [source] = next.splice(sourceIndex, 1);
      next.splice(sourceIndex < targetIndex ? targetIndex - 1 : targetIndex, 0, source);
      return next;
    });
  }, [commitQueuedMessages]);
  const editQueuedMessage = useCallback((message: QueuedMessage) => {
    if (message.deliveryState !== 'queued') return;
    commitQueuedMessages(items => items.filter(item => item.id !== message.id));
    removeLocalMessageProjection(message.id, message.scope);
    replaceComposerDraft(message.content);
    setAttachments(message.items);
    setReferences(message.references);
    setWorkspaceReferences(message.workspaceReferences ?? []);
    setComposerAnnotations(message.annotations);
    setQueuedMessageMenuId(undefined);
    requestAnimationFrame(() => composerRef.current?.focus());
  }, [commitQueuedMessages, removeLocalMessageProjection, replaceComposerDraft]);
  const toggleQueueMode = useCallback(() => {
    const enabled = !queueModeEnabled;
    writeQueueMode(queueModeStorageKey, enabled);
    setQueueMode({ storageKey: queueModeStorageKey, enabled });
    setQueuedMessageMenuId(undefined);
  }, [queueModeEnabled, queueModeStorageKey]);

  useEffect(() => {
    if (turnState === 'pausing' || !queuedMessages.length || !inputReadinessQuery.data?.ready) return;
    if (queuedMessages.some(message => message.scope === selected?.id && sendingMessageIds.current.has(message.id))) return;
    setTurnState('idle');
  }, [inputReadinessQuery.data?.ready, queuedMessages, selected?.id, turnState]);
  useEffect(() => {
    const onEscape = (event: KeyboardEvent) => confirmPauseOnEscapeRef.current?.(event);
    document.addEventListener('keydown', onEscape);
    return () => {
      document.removeEventListener('keydown', onEscape);
      if (escPauseConfirmationTimer.current !== undefined) window.clearTimeout(escPauseConfirmationTimer.current);
    };
  }, []);

  const composerHasContent = Boolean(
    composerHasText || attachments.length || pendingAttachments.some(item => item.scope === composerScope) || references.length || workspaceReferences.length || composerAnnotations.length,
  );
  const fallbackHydrationPending = selectedHydrationPhase === 'fallback'
    && (eventsQuery.isPending || inputReadinessQuery.isPending || contextQuery.isPending);
  const routedConversationResolving = Boolean(
    routeBindingId && !selected && !selectedConversationQuery.isError,
  );
  const hydrationInteractionPending = Boolean(
    routedConversationResolving
    || (selected && (selectedHydrationPhase === 'loading' || fallbackHydrationPending)),
  );
  // Bootstrap already owns a submitted local turn and receives an authoritative
  // binding projection. Keep that surface mounted while formal hydration catches
  // up instead of replacing it with a transient loading screen.
  const conversationInitialLoading = hydrationInteractionPending && !bootstrapPresentationScope;
  const conversationSnapshotUnavailable = Boolean(selected && selectedHydrationPhase === 'unavailable');
  useEffect(() => {
    if (!conversationReferenceTarget || conversationReferenceTarget.source_binding_id !== selected?.id || conversationInitialLoading) return;
    if (!displayedEvents.some(event => event.id === conversationReferenceTarget.event_id)) {
      void revealHistoryThrough(conversationReferenceTarget.event_id);
    }
  }, [conversationInitialLoading, conversationReferenceTarget, displayedEvents, historyCacheRevision, revealHistoryThrough, selected?.id]);
  const currentSessionControlState: TurnState = effectiveTurnState === 'pausing' || effectiveTurnState === 'paused' || effectiveTurnState === 'resuming' || effectiveTurnState === 'reconnecting'
    ? effectiveTurnState
    : foregroundSubmissionAwaitingFormalEvent
      ? 'running'
      : goalLoopContinues
        // Between two Goal rounds the run reads finished although the loop goes on:
        // keep the pause control available instead of reading idle.
        ? 'running'
        : currentFormalTurnFinished
          ? 'idle'
          : effectiveTurnState;
  const interruptableActiveTurn = canInterrupt && currentSessionControlState === 'running';
  const composerControlMode: ComposerControlMode = uncreatedConversationDraft
    ? 'idle'
    : selectedCondensing
      ? 'condensing'
      : rewriteAwaitingFormalEvent
        ? 'rewriting'
      : !selected && !conversationDraft
        ? 'read-only'
        : (hydrationInteractionPending && !bootstrapPresentationScope) || conversationSnapshotUnavailable
          ? 'reconciling'
          : currentSessionControlState === 'pausing'
            ? 'pausing'
            : interruptableActiveTurn
              ? 'running'
              : selected && !canWrite
                ? 'read-only'
                : currentSessionControlState === 'running'
                  ? 'running'
                  : currentSessionControlState === 'paused'
                    ? 'paused'
                    : currentSessionControlState === 'resuming'
                      ? 'resuming'
                      : currentSessionControlState === 'reconnecting'
                        ? 'reconnecting'
                        : 'idle';
  const queueDispatchReady = composerControlMode === 'idle' && !nativeTurnFailed;
  useEffect(() => {
    if (!selected || !queueModeEnabled || !queueDispatchReady) return;
    const queueHead = queuedMessages.find(message => message.scope === selected.id && message.deliveryState === 'queued');
    if (!queueHead || queueHead.requiresRetry || sendingMessageIds.current.has(queueHead.id)) return;
    const terminalKey = selected.id;
    if (autoDispatchedQueueTerminal.current === terminalKey) return;
    // A draft belongs to this just-completed turn. Mark its terminal edge as
    // handled so submitting that draft cannot race a stale idle readiness read.
    if (composerHasContent) {
      autoDispatchedQueueTerminal.current = terminalKey;
      return;
    }
    if (pendingConfirmation || migrateStreaming.isPending || pendingMigratedSend) return;
    autoDispatchedQueueTerminal.current = terminalKey;
    if (!selected.streaming_callback_ready) {
      migrateStreaming.mutate(queueHead);
      return;
    }
    dispatchMessage({ ...queueHead, bindingId: selected.id, nativeGuidance: false });
  }, [composerHasContent, dispatchMessage, migrateStreaming, pendingConfirmation, pendingMigratedSend, queueDispatchReady, queueModeEnabled, queuedMessages, selected]);

  useEffect(() => {
    if (!queueDispatchReady || !selected?.id) autoDispatchedQueueTerminal.current = undefined;
  }, [queueDispatchReady, selected?.id]);

  if (workspaceQuery.isLoading) return <main className="agent-workbench-loading">正在打开 Agent 工作台…</main>;
  if (workspaceQuery.error || !workspace) {
    const error = workspaceQuery.error;
    const detail = error instanceof ApiError ? `${error.code}：${error.message}` : '无法读取节点会话上下文。';
    return <main className="agent-workbench-loading"><b>无法打开 Agent 工作台</b><span>{detail}</span><button type="button" className="secondary" onClick={() => void workspaceQuery.refetch()}>重试</button></main>;
  }
  const draftProviderInfo = connectedProviders.find(item => item.id === newConversationProviderId);
  const draftConversationModel = draftProviderInfo?.models.find(model => model.enabled && model.model_name === newConversationModelName)
    ?? draftProviderInfo?.models.find(model => model.enabled && model.is_default);
  const availableDraftModels = draftProviderInfo?.models.filter(model => model.enabled) ?? [];
  const supportedDraftEfforts = draftConversationModel?.supported_reasoning_efforts ?? [];
  const conversationProviderInfo = connectedProviders.find(item => item.id === conversationProviderId);
  const activeConversationModelName = conversationModelName
    || selected?.model_name
    || configuredModelName(conversationProviderInfo, contextQuery.data?.model_name)
    || contextQuery.data?.model_name
    || '';
  const conversationModel = conversationProviderInfo?.models.find(model => model.enabled && model.model_name === activeConversationModelName)
    ?? conversationProviderInfo?.models.find(model => model.enabled && model.is_default);
  const availableConversationModels = conversationProviderInfo?.models.filter(model => model.enabled) ?? [];
  const supportedEfforts = conversationModel?.supported_reasoning_efforts ?? [];
  const currentContextTokens = currentContext?.used_tokens;
  const hasCurrentContextUsage = typeof currentContextTokens === 'number' && currentContextTokens >= 0;
  const composerNote = visibleQueuedMessages.length > 0
    ? queueModeEnabled ? `已排队 ${visibleQueuedMessages.length} 条` : `队列已关闭 · 保留 ${visibleQueuedMessages.length} 条`
    : '';
  const conversationPresentationScope = bootstrapPresentationScope ?? selected?.id ?? conversationDraft?.id;
  const hydrationError = selectedHydrationPhase === 'unavailable' ? hydrationPhase?.error : undefined;
  const visibleError = operationError ?? hydrationError ?? confirmationQuery.error ?? eventsQuery.error;
  const composerActionSends = composerHasContent && !pendingConfirmation;
  const composerControl = (() => {
    if (selected && cancellingSubmission?.bindingId === selected.id) return { label: '正在取消发送', disabled: true, editable: true, action: 'none' as const };
    if (bootstrap.isPending && pendingBootstrap?.draft.id === conversationDraft?.id && api.cancelConversationBootstrap) {
      return cancellingSubmission?.bindingId === pendingBootstrap?.message.scope
        ? { label: '正在取消发送', disabled: true, editable: true, action: 'none' as const }
        : { label: '取消发送', disabled: false, editable: false, action: 'cancel-bootstrap' as const };
    }
    const actionBlocked = Boolean(pendingConfirmation)
      || bootstrap.isPending
      || migrateStreaming.isPending
      || Boolean(pendingMigratedSend);
    switch (composerControlMode) {
      case 'running':
        return composerActionSends
          ? { label: '发送消息', disabled: actionBlocked || !canWrite, editable: canWrite && !actionBlocked, action: 'send' as const }
          : { label: '暂停当前 Agent', disabled: actionBlocked || !canInterrupt, editable: canWrite && !actionBlocked, action: 'interrupt' as const };
      case 'paused':
        return composerActionSends
          ? { label: '发送消息', disabled: actionBlocked || !canWrite, editable: canWrite && !actionBlocked, action: 'send' as const }
          : { label: '继续当前 Agent', disabled: actionBlocked, editable: canWrite && !actionBlocked, action: 'resume' as const };
      case 'pausing':
        return { label: '暂停请求已发送', disabled: true, editable: false, action: 'none' as const };
      case 'resuming':
        return { label: '正在继续 Agent', disabled: true, editable: false, action: 'none' as const };
      case 'reconnecting':
        return { label: '暂停当前 Agent', disabled: actionBlocked || !canInterrupt, editable: canWrite && !actionBlocked, action: 'interrupt' as const };
      case 'rewriting':
        return { label: '正在重新思考', disabled: true, editable: false, action: 'none' as const };
      case 'reconciling':
        return { label: '正在同步 Agent 状态', disabled: true, editable: false, action: 'none' as const };
      case 'read-only':
        return { label: '当前会话不可编辑', disabled: true, editable: false, action: 'none' as const };
      case 'condensing':
        return composerActionSends
          ? { label: '发送后排队', disabled: actionBlocked, editable: !actionBlocked, action: 'send' as const }
          : { label: '正在压缩上下文', disabled: true, editable: !actionBlocked, action: 'none' as const };
      case 'idle':
        return {
          label: bootstrap.isPending ? '正在创建会话' : migrateStreaming.isPending || pendingMigratedSend ? '正在迁移历史会话' : pendingConfirmation ? '等待工具确认' : '发送消息',
          disabled: actionBlocked || !(canWrite || canBootstrap) || !composerHasContent || queuedMessages.some(message => message.scope === selected?.id && sendingMessageIds.current.has(message.id)),
          editable: !actionBlocked,
          action: 'send' as const,
        };
    }
  })();
  const composerStatus = idleUncreatedConversationDraft
    ? (conversationDraft && !newConversationModelName ? '请选择模型' : undefined)
    : bootstrapRecovery
      ? '正在安全核对首条消息'
      : conversationDraft && !newConversationModelName ? '请选择模型' : persistModel.isPending ? '正在保存模型设置' : pendingConfirmation ? '等待工具确认' : finalReplyAwaitingNativeCompletion ? '回复已生成，正在收尾' : composerControlMode === 'reconnecting' ? `正在尝试重连（${flowWeaveReconnect?.attempt ?? 1}/${FLOWWEAVE_RECONNECT_MAX_ATTEMPTS}）` : streamStatus === 'recovering' ? '连接恢复中' : composerControlMode === 'rewriting' ? '正在重新思考' : composerControlMode === 'reconciling' ? '正在同步 Agent 状态' : composerControlMode === 'read-only' ? '当前会话不可编辑' : composerControlMode === 'condensing' ? '正在压缩上下文' : composerControlMode === 'pausing' ? '正在暂停' : composerControlMode === 'paused' ? '已暂停' : composerControlMode === 'resuming' ? '正在继续' : undefined;
  const runComposerAction = () => {
    if (composerControl.action === 'send') {
      if (goalModeEnabled) startGoalFromComposer(composerDraftRef.current);
      else enqueueDraft();
    }
    else if (composerControl.action === 'cancel-bootstrap' && workspace && pendingBootstrap) cancelBootstrap.mutate({ workspaceId: workspace.id, message: pendingBootstrap.message });
    else if (composerControl.action === 'interrupt') void requestInterrupt();
    else if (composerControl.action === 'resume' && workspace && selected) resume.mutate({ workspaceId: workspace.id, bindingId: selected.id });
  };
  const confirmPauseOnEscape = (event: KeyboardEvent) => {
    if (event.key !== 'Escape' || event.defaultPrevented || composerControl.action !== 'interrupt' || composerControl.disabled) return;
    const target = event.target instanceof Element ? event.target : document.activeElement;
    if (target?.closest('.agent-child-conversation-panel, [data-agent-child-tab]')) return;
    event.preventDefault();
    if (escPauseConfirmation) {
      if (escPauseConfirmationTimer.current !== undefined) window.clearTimeout(escPauseConfirmationTimer.current);
      escPauseConfirmationTimer.current = undefined;
      setEscPauseConfirmation(false);
      void requestInterrupt();
      return;
    }
    setEscPauseConfirmation(true);
    escPauseConfirmationTimer.current = window.setTimeout(() => {
      escPauseConfirmationTimer.current = undefined;
      setEscPauseConfirmation(false);
    }, ESC_PAUSE_CONFIRMATION_DURATION_MS);
  };
  confirmPauseOnEscapeRef.current = confirmPauseOnEscape;
  // A conversation can predate the explicit work-directory binding while
  // still carrying its authoritative working_directory.  Prefer it over the
  // shared project root so paths in its transcript stay relative to the
  // directory where that conversation actually ran.
  const activeWorkspaceRoot = activeWorkspaceDetailsQuery.data?.working_directory
    ?? selected?.working_directory
    ?? (selected?.work_directory_id
      ? workDirectories.find(directory => directory.id === selected.work_directory_id)?.current_version.working_directory
      : undefined)
    ?? (conversationDraft?.workDirectoryId
      ? workDirectories.find(directory => directory.id === conversationDraft.workDirectoryId)?.current_version.working_directory
      : undefined)
    ?? workDirectoriesQuery.data?.root.working_directory;
  const rootWorkspaceDirectory = workDirectoriesQuery.data?.root.working_directory;
  const openWorkspaceFileLink = (href: string, sourcePath?: string) => {
    if (filePreviewRequest?.kind === 'workspace' && filePreviewRequest.childParentId && sourcePath) {
      const path = workspaceMarkdownLinkPath(href, filePreviewRequest.previewWorkingDirectory, sourcePath);
      if (!path) return false;
      setFilePreviewRequest({ ...filePreviewRequest, key: randomId(), path, filename: path.split('/').at(-1) || path, mimeType: undefined, imageDataUrl: undefined, attachment: undefined });
      return true;
    }
    if (!workspaceMarkdownFileHref(href)) return false;
    const path = workspaceMarkdownLinkPath(href, activeWorkspaceRoot, sourcePath);
    if (!path) {
      // Do not let a relative Markdown URL escape into browser routing.  It
      // may look harmless in an Agent reply, but it is not an authorized
      // workspace target.
      setOperationError(new Error('链接目标不在当前工作目录中。'));
      return true;
    }
    const attachment = sessionAttachments.find(item => item.path === path);
    if (attachment) {
      previewAttachment(attachment, selected?.id);
      return true;
    }
    setFilePreviewRequest({
      key: randomId(),
      // Agent replies are free-form Markdown: its visible label is not a
      // trustworthy file identity.  A bare relative link (for example `.`)
      // resolves to the authorized working directory, which must be treated
      // as a directory instead of falling through to the file preview guard.
      kind: path === activeWorkspaceRoot ? 'directory' : 'workspace',
      path,
      filename: path.split('/').filter(Boolean).at(-1) || path,
    });
    return true;
  };
  const openBrowserLink = (href: string) => {
    const url = normalizeBrowserUrl(href);
    if (!url || !isWorkspaceBrowserUrl(url)) return false;
    setBrowserRequest({ key: randomId(), scopeKey: workspaceToolScopeKey, url });
    setDrawerOpen(true);
    return true;
  };
  const previewMarkdownImage = (src: string, alt?: string) => {
    const path = workspaceMarkdownImagePath(src, activeWorkspaceRoot);
    setFilePreviewRequest(path ? {
      key: randomId(), kind: 'workspace', path, filename: alt || path.split('/').filter(Boolean).at(-1) || '图片', mimeType: 'image/*',
    } : {
      key: randomId(), kind: 'image', filename: alt || '会话图片', url: src,
    });
  };
  const workspaceMarkdownImageUrl = (href: string) => {
    const path = workspaceMarkdownImagePath(href, activeWorkspaceRoot);
    if (workspace && path) return fileUrl(workspace.id, path, {
      bindingId: selected?.id,
      workDirectoryId: selected ? undefined : conversationDraft?.workDirectoryId,
      download: false,
    });
    // Invalid local targets must not fall through to an unscoped browser URL
    // or retain a stale API URL carrying another conversation's binding.
    return /^(?:https?:\/\/|data:image\/|blob:)/i.test(href) && workspaceFileApiPath(href) === undefined
      ? undefined : '';
  };
  const currentWorkspaceName = activeWorkspaceDetailsQuery.data?.scope.display_name
    ?? (selected?.work_directory_id
      ? workDirectories.find(directory => directory.id === selected.work_directory_id)?.display_name
      : undefined)
    ?? conversationDraft?.displayName
    ?? '根工作区';
  const currentWorkspaceRelativePath = workspaceRelativePath(
    activeWorkspaceRoot ?? rootWorkspaceDirectory ?? '',
    rootWorkspaceDirectory,
  );
  const copyCurrentWorkspacePath = () => {
    void copyTextToClipboard(currentWorkspaceRelativePath).then(() => {
      setWorkspacePathCopied(true);
      if (workspacePathCopyTimer.current !== undefined) window.clearTimeout(workspacePathCopyTimer.current);
      workspacePathCopyTimer.current = window.setTimeout(() => {
        setWorkspacePathCopied(false);
        workspacePathCopyTimer.current = undefined;
      }, WORKSPACE_PATH_COPIED_DURATION_MS);
    }).catch(() => undefined);
  };
  function previewPointerWorkDirectoryDrop(clientY: number, clientX: number) {
    const target = document.elementFromPoint(clientX, clientY)?.closest<HTMLElement>('[data-work-directory-id]');
    const id = target?.dataset.workDirectoryId;
    const draggedId = draggedWorkDirectoryRef.current;
    if (!target || !id || !draggedId || id === draggedId) return;
    const after = clientY >= target.getBoundingClientRect().top + target.getBoundingClientRect().height / 2;
    const next = { id, after };
    workDirectoryDropTargetRef.current = next;
    setWorkDirectoryDropTarget(current => current?.id === id && current.after === after ? current : next);
  }
  function endPointerWorkDirectoryDrag() {
    const draggedId = draggedWorkDirectoryRef.current;
    const target = workDirectoryDropTargetRef.current;
    if (draggedId && target && draggedId !== target.id) {
      const reordered = workDirectories.filter(item => item.id !== draggedId);
      const targetIndex = reordered.findIndex(item => item.id === target.id);
      if (targetIndex >= 0) reordered.splice(targetIndex + (target.after ? 1 : 0), 0, workDirectories.find(item => item.id === draggedId)!);
      persistWorkDirectoryOrder(reordered.map(item => item.id));
    }
    draggedWorkDirectoryRef.current = undefined;
    workDirectoryDropTargetRef.current = undefined;
    setDraggedWorkDirectoryId(undefined);
    setWorkDirectoryDropTarget(undefined);
  }
  function startPointerWorkDirectoryDrag(event: React.PointerEvent<HTMLElement>, directoryId: string) {
    if (event.button !== 0 || (event.target instanceof Element && event.target.closest('.agent-workspace-group-actions'))) return;
    const startX = event.clientX;
    const startY = event.clientY;
    let dragging = false;
    const move = (pointerEvent: PointerEvent) => {
      if (!dragging && Math.hypot(pointerEvent.clientX - startX, pointerEvent.clientY - startY) < 6) return;
      if (!dragging) {
        dragging = true;
        draggedWorkDirectoryRef.current = directoryId;
        workDirectoryDropTargetRef.current = undefined;
        setDraggedWorkDirectoryId(directoryId);
        setWorkDirectoryDropTarget(undefined);
        document.body.style.userSelect = 'none';
      }
      previewPointerWorkDirectoryDrop(pointerEvent.clientY, pointerEvent.clientX);
    };
    const end = (pointerEvent: PointerEvent) => {
      window.removeEventListener('pointermove', move, true);
      window.removeEventListener('pointerup', end, true);
      window.removeEventListener('pointercancel', end, true);
      if (dragging) {
        pointerEvent.preventDefault();
        document.body.style.userSelect = '';
        endPointerWorkDirectoryDrag();
      }
    };
    window.addEventListener('pointermove', move, true);
    window.addEventListener('pointerup', end, true);
    window.addEventListener('pointercancel', end, true);
  }
  function commitConversationDrop(draggedId: string | undefined, target: AgentConversation | undefined, after: boolean, group: AgentConversation[]) {
    if (!draggedId || !target || draggedId === target.id) return;
    const reordered = moveConversationInGroup(group, draggedId, target.id, after);
    const movedIndex = reordered.findIndex(item => item.id === draggedId);
    if (movedIndex < 0) return;
    if (group.every(item => item.pinned)) {
      persistPinnedOrder(reordered.map(item => item.id));
      return;
    }
    // Reorder the visible list synchronously. The persistence request follows
    // in the background and never controls this interaction or rolls it back.
    setConversationOrder(current => ({
      ...current,
      [conversationScopeKey(target)]: reordered.map(item => item.id),
    }));
    synchronizeConversationOrder(draggedId, reordered.map(candidate => candidate.id));
  }
  function stopConversationDragAutoScroll() {
    conversationDragPointerYRef.current = undefined;
    if (conversationDragScrollFrameRef.current !== undefined) {
      window.cancelAnimationFrame(conversationDragScrollFrameRef.current);
      conversationDragScrollFrameRef.current = undefined;
    }
  }
  function updateConversationDragAutoScroll(pointerY: number) {
    conversationDragPointerYRef.current = pointerY;
    if (conversationDragScrollFrameRef.current !== undefined) return;
    const scroll = () => {
      conversationDragScrollFrameRef.current = undefined;
      const sidebar = sidebarListRef.current;
      const currentPointerY = conversationDragPointerYRef.current;
      if (!sidebar || currentPointerY === undefined || !draggedConversationRef.current) return;
      const bounds = sidebar.getBoundingClientRect();
      const threshold = Math.min(120, Math.max(72, bounds.height * 0.22));
      const distanceFromTop = currentPointerY - bounds.top;
      const distanceFromBottom = bounds.bottom - currentPointerY;
      const edgeDepth = distanceFromTop < threshold
        ? distanceFromTop - threshold
        : distanceFromBottom < threshold ? threshold - distanceFromBottom : 0;
      let canContinueScrolling = false;
      if (edgeDepth !== 0) {
        const direction = Math.sign(edgeDepth);
        const maxScrollTop = Math.max(0, sidebar.scrollHeight - sidebar.clientHeight);
        const canScroll = direction < 0 ? sidebar.scrollTop > 0 : sidebar.scrollTop < maxScrollTop;
        if (canScroll) {
          const progress = Math.abs(edgeDepth) / threshold;
          const amount = 0.5 + progress * progress * 7.5;
          sidebar.scrollBy({ top: direction * amount, behavior: 'auto' });
          canContinueScrolling = true;
        }
      }
      if (canContinueScrolling && conversationDragPointerYRef.current !== undefined && draggedConversationRef.current) {
        conversationDragScrollFrameRef.current = window.requestAnimationFrame(scroll);
      }
    };
    conversationDragScrollFrameRef.current = window.requestAnimationFrame(scroll);
  }
  function clearConversationDrag() {
    stopConversationDragAutoScroll();
    draggedConversationRef.current = undefined;
    dragTargetRef.current = undefined;
    pointerDragGroupRef.current = undefined;
    setDraggedBindingId(undefined);
    setDragTarget(undefined);
  }
  function startConversationDrag(event: React.DragEvent<HTMLButtonElement>, item: AgentConversation, group: AgentConversation[]) {
    draggedConversationRef.current = item.id;
    pointerDragGroupRef.current = group;
    setDraggedBindingId(item.id);
    setDragTarget(undefined);
    const anchorEventId = item.id === selected?.id ? displayedEvents.at(-1)?.id : undefined;
    event.dataTransfer.effectAllowed = 'copyMove';
    event.dataTransfer.setData(CONVERSATION_REFERENCE_TRANSFER_TYPE, JSON.stringify({ bindingId: item.id, eventId: anchorEventId || '', title: conversationName(item) }));
    event.dataTransfer.setData('text/plain', conversationName(item));
  }
  function draggedConversationId(event: React.DragEvent<HTMLElement>) {
    const inMemoryId = draggedConversationRef.current;
    if (inMemoryId) return inMemoryId;
    try {
      const payload = JSON.parse(event.dataTransfer.getData(CONVERSATION_REFERENCE_TRANSFER_TYPE)) as { bindingId?: unknown };
      return typeof payload.bindingId === 'string' ? payload.bindingId : undefined;
    } catch {
      return undefined;
    }
  }
  function previewConversationDrop(event: React.DragEvent<HTMLDivElement>, target: AgentConversation, group: AgentConversation[]) {
    const draggedId = draggedConversationId(event);
    if (!draggedId || !group.some(item => item.id === draggedId) || draggedId === target.id) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    const bounds = event.currentTarget.getBoundingClientRect();
    const after = event.clientY >= bounds.top + bounds.height / 2;
    const next = { bindingId: target.id, after };
    dragTargetRef.current = next;
    setDragTarget(current => current?.bindingId === target.id && current.after === after ? current : next);
  }
  function dropConversation(event: React.DragEvent<HTMLDivElement>, target: AgentConversation, group: AgentConversation[]) {
    const draggedId = draggedConversationId(event);
    if (!draggedId || !group.some(item => item.id === draggedId)) return;
    event.preventDefault();
    const bounds = event.currentTarget.getBoundingClientRect();
    const after = event.clientY >= bounds.top + bounds.height / 2;
    commitConversationDrop(draggedId, target, after, group);
    clearConversationDrag();
  }
  function endConversationDrag(event: React.DragEvent<HTMLButtonElement>) {
    const draggedId = draggedConversationRef.current;
    const group = pointerDragGroupRef.current;
    if (draggedId && group?.some(item => item.id === draggedId)) {
      const targetElement = document.elementFromPoint(event.clientX, event.clientY)
        ?.closest<HTMLElement>('[data-conversation-binding-id]');
      const targetId = targetElement?.dataset.conversationBindingId;
      const hoveredTarget = dragTargetRef.current;
      const target = targetId
        ? group.find(item => item.id === targetId)
        : hoveredTarget ? group.find(item => item.id === hoveredTarget.bindingId) : undefined;
      if (target && target.id !== draggedId) {
        const after = targetElement
          ? event.clientY >= targetElement.getBoundingClientRect().top + targetElement.getBoundingClientRect().height / 2
          : hoveredTarget?.after;
        if (after !== undefined) commitConversationDrop(draggedId, target, after, group);
      }
    }
    clearConversationDrag();
  }
  async function exportConversation(conversation: AgentConversation): Promise<void> {
    if (!workspace) return;
    try {
      const latest = await api.conversationEvents(workspace.id, conversation.id);
      const seenHistoryCursors = new Set<string>();
      let events = latest.events;
      let historyCursor = latest.history_cursor;
      while (historyCursor) {
        if (seenHistoryCursors.has(historyCursor)) throw new Error('导出会话记录时，历史分页游标没有推进。');
        seenHistoryCursors.add(historyCursor);
        const older = await api.conversationEvents(workspace.id, conversation.id, undefined, historyCursor);
        events = mergeConversationEvents(older.events, events);
        historyCursor = older.history_cursor;
      }
      downloadConversationMarkdown(conversation, events);
    } catch (error) {
      reportOperationError(conversation.id, error instanceof Error ? error : new Error('导出会话记录失败'));
    }
  }
  const conversationRow = (item: AgentConversation, group: AgentConversation[], options: { allowDrag?: boolean; workspaceName?: string; onSelect?: () => void; onDoubleClick?: () => void; onMarkRead?: () => void } = {}) => {
    item = familyDeletions[item.id] ?? item;
    // The batched native activity snapshot is the sidebar's authority for
    // every row. A selected transcript may temporarily show its local send /
    // pause / resume transition before that snapshot catches up, but a stale
    // hydration readiness must never keep only the selected row spinning after
    // the shared snapshot has observed completion.
    const selectedHasFinalFormalReply = item.id === selected?.id
      && (selectedFormalTurnFinished || nativeFailureSettled || streamCompletionAcknowledged);
    const selectedLocalTransition = item.id === selected?.id
      && !selectedHasFinalFormalReply
      && conversationActivity.active;
    const running = item.lifecycle === 'DELETE_PENDING' ? false : selectedHasFinalFormalReply
      ? false
      : runningConversationIds.has(item.id)
        || condensingConversationIds.has(item.id)
        || selectedLocalTransition;
    const selectedPossiblyStuck = eventsQuery.data?.monitoring?.possibly_stuck;
    const possiblyStuck = item.id === selected?.id
      ? !selectedFormalTurnFinished && (selectedPossiblyStuck ?? possiblyStuckConversationIds.has(item.id))
      : possiblyStuckConversationIds.has(item.id);
    const failed = failedConversationIds.has(item.id);
    // Unread is a user-isolated server projection. Activity only decides
    // whether a persisted SYSTEM unread record is an alert right now.
    const unread = unreadConversationIds.has(item.id) || Boolean(item.unread);
    const unreadOrigin = item.unread_origin;
    const conversationWritable = Boolean(item.write_available);
    const draggable = options.allowDrag !== false && item.lifecycle !== 'DELETE_PENDING';
    const orderSync = conversationOrderSync[item.id];
    const childActivity = childActivityByParent.get(item.id);
    const childStatus = workspace && item.lifecycle !== 'DELETE_PENDING' && (item.child_summary?.total || childActivity || item.id === selected?.id)
      ? <WorkspaceConversationChildStatus workspaceId={workspace.id} item={item} activity={childActivity} activityUpdatedAt={childActivityUpdatedAt} readingChildren={readingChildren}/>
      : undefined;
    return <WorkspaceConversationRow key={item.id} item={item} childStatus={childStatus} selectedBindingId={selectedBindingId} workspaceName={options.workspaceName} running={running} possiblyStuck={possiblyStuck} failed={failed} waitingUserInput={item.id === selected?.id && questionQuery.data ? Boolean(pendingQuestion) : waitingUserInputConversationIds.has(item.id)} unread={unread} unreadOrigin={unreadOrigin} pinned={Boolean(item.pinned)} conversationWritable={conversationWritable} removing={remove.isPending || archive.isPending} deleteDisabled={running} dragging={draggable && draggedBindingId === item.id} dropPosition={draggable && dragTarget?.bindingId === item.id ? (dragTarget.after ? 'after' : 'before') : undefined} orderSyncState={orderSync?.state} onDragStart={draggable ? event => startConversationDrag(event, item, group) : undefined} onDragOver={draggable ? event => previewConversationDrop(event, item, group) : undefined} onDrop={draggable ? event => dropConversation(event, item, group) : undefined} onDragEnd={draggable ? endConversationDrag : undefined} onRetryOrder={orderSync?.state === 'failed' ? () => synchronizeConversationOrder(item.id, orderSync.orderedBindingIds) : undefined} onSelect={options.onSelect ?? (() => selectConversation(item.id))} onDoubleClick={options.onDoubleClick} onTogglePin={() => toggleConversationPin(item.id)} onExport={() => { void exportConversation(item); }} onMarkUnread={() => markConversationUnread(item.id)} onMarkRead={options.onMarkRead} onAcknowledgeAlert={() => markConversationRead(item.id)} onArchive={api.archiveConversation && conversationWritable ? () => archive.mutate({ workspaceId: workspace!.id, bindingId: item.id, scope: activeComposerScope.current }) : undefined} onDelete={features.conversationDeletion && conversationWritable ? () => void confirmDeletion('会话', conversationName(item), item.child_summary?.total ? item.id : undefined).then(ok => { if (ok) remove.mutate(item.id); }) : undefined}/>;
  };
  const pendingBootstrapItem = pendingBootstrap
    ? <button type="button" className={pendingBootstrap.draft.id === conversationDraft?.id ? 'active' : ''} aria-current={pendingBootstrap.draft.id === conversationDraft?.id ? 'page' : undefined} aria-label={`${pendingConversationName(pendingBootstrap.message)}，正在创建会话`} onClick={resumePendingBootstrap}><LoaderCircle className="conversation-activity-spin" size={13}/><span><b>{pendingConversationName(pendingBootstrap.message)}</b><small>正在创建会话</small></span><ChevronRight size={13}/></button>
    : null;
  const pendingForkItems = (workDirectoryId?: string) => visibleForkCreations
    .filter(item => !item.result && (item.request.workDirectoryId ?? undefined) === workDirectoryId)
    .map(({ request, error }) => <div key={request.key} className="agent-workspace-conversation agent-workspace-fork-creation" role="status" aria-live="polite" aria-busy={!error} data-fork-request-id={request.key}>
      {error ? (
        <span className="agent-workspace-fork-error" title={error.message}>
          <b>{request.title}</b>
          <small>分叉创建失败: {error.message}</small>
        </span>
      ) : (
        <button type="button" className="agent-workspace-conversation-select" aria-label={`${request.title}，正在创建分叉会话`} title={request.title}>
          <span><b>{request.title}</b><small>正在创建分叉会话</small></span>
        </button>
      )}
      {error
        ? <button type="button" className="agent-workspace-conversation-sync" aria-label={`移除失败的分叉记录 ${request.title}`} title="移除失败记录" onClick={() => setForkCreations(current => current.filter(item => item.request.key !== request.key))}><X size={14}/></button>
        : <LoaderCircle className="agent-workspace-conversation-running" aria-hidden="true" size={14}/>}
    </div>);
  const recoverableDraftItem = (workDirectoryId: string | undefined, displayName: string) => {
    const recovery = recoverableConversationDrafts[workDirectoryId ?? 'root'];
    if (!recovery || pendingBootstrap?.draft.id === recovery.draft.id) return null;
    const active = conversationDraft?.id === recovery.draft.id;
    const contentSummary = recovery.content.trim().replace(/\s+/g, ' ');
    const summary = contentSummary
      ? `${contentSummary.slice(0, 80)}${contentSummary.length > 80 ? '…' : ''}`
      : [
        recovery.attachments.length ? `${recovery.attachments.length} 个附件` : '',
        recovery.references.length ? `${recovery.references.length} 条会话引用` : '',
        recovery.workspaceReferences?.length ? `${recovery.workspaceReferences.length} 条工作区引用` : '',
        recovery.annotations.length ? `${recovery.annotations.length} 条注释` : '',
      ].filter(Boolean).join(' · ');
    return <button type="button" className={active ? 'active' : ''} aria-current={active ? 'page' : undefined} aria-label={`恢复${displayName}的未发送草稿`} onClick={() => openConversationDraft({ workDirectoryId, displayName }, { restoreRecovery: true })}><FileText size={13}/><span><b>未发送草稿</b><small>{summary}</small></span><ChevronRight size={13}/></button>;
  };
  const rootConversations = unpinnedConversations.filter(item => !item.work_directory_id);
  const routedRootConversationIndex = sidebarReveal.expandCollapsed || !collapsedConversationGroups.has('root')
    ? rootConversations.findIndex(item => item.id === pendingSidebarRevealBindingId)
    : -1;
  const selectedRootConversationIndex = rootConversations.findIndex(item => item.id === selectedBindingId);
  const conversationsForDirectory = (workDirectoryId: string) => unpinnedConversations.filter(
    item => item.work_directory_id === workDirectoryId,
  );
  const setConversationGroupCollapsed = (groupId: string, collapsed: boolean) => {
    if (collapsed) setSidebarRevealBindingId(undefined);
    const sidebar = sidebarListRef.current;
    const group = sidebar?.querySelector<HTMLElement>(`[data-workspace-group-id="${CSS.escape(groupId)}"]`);
    pendingWorkspaceGroupAnchor.current = sidebar && group && sidebarListMode === 'workspaces'
      ? { groupId, top: group.getBoundingClientRect().top }
      : undefined;
    updateSidebarCollapse(current => {
      const next = new Set(current.groups);
      if (collapsed) next.add(groupId);
      else next.delete(groupId);
      return { ...current, groups: [...next] };
    });
  };
  const discardEmptyConversationDraft = () => {
    const outgoingDraft = conversationDraft;
    if (!outgoingDraft || activeComposerScope.current !== outgoingDraft.id || !workspace
      || conversationDraftHasContent({
        draft: outgoingDraft,
        content: composerDraftRef.current,
        attachments,
        references,
        workspaceReferences,
        annotations: composerAnnotations,
        providerId: newConversationProviderId,
        modelName: newConversationModelName,
        reasoningEffort: newConversationReasoningEffort,
      })) return;
    conversationDraftsByScope.current.delete(outgoingDraft.id);
    composerDraftsByScope.current.delete(outgoingDraft.id);
    writeConversationDraft(
      conversationDraftStorageKey(host.id, workspace.id, outgoingDraft.workDirectoryId),
      undefined,
    );
  };
  const selectConversation = (bindingId: string, { revealSidebar = false }: { revealSidebar?: boolean } = {}) => {
    if (pendingBootstrap) pendingBootstrapSelectionScope.current = undefined;
    setConversationReferenceTarget(undefined);
    manualSidebarRoute.current = revealSidebar ? undefined : bindingId;
    if (revealSidebar && bindingId === routeBindingId) setSidebarRevealBindingId(bindingId);
    else if (!revealSidebar) setSidebarReveal({ bindingId: undefined, expandCollapsed: false });
    const outgoingScope = activeComposerScope.current;
    if (outgoingScope) persistComposerDraft(outgoingScope);
    discardEmptyConversationDraft();
    const activityConversation = activityConversations.find(item => item.id === bindingId);
    const conversation = activityConversation?.final_reply_preview
      ? activityConversation
      : conversationsById.get(bindingId) ?? activityConversation;
    const preview = conversation?.final_reply_preview;
    if (preview && conversation?.unread && conversation.unread_origin === 'MANUAL' && workspace) {
      const cached = queryClient.getQueryData<OpenHandsConversationEventBatch>(
        sessionQueryKey(host, 'conversation-events', workspace.id, bindingId),
      );
      if (!cached?.events.some(event => event.id === preview.event_id && isOpenHandsAgentReply(event))) {
        invalidateTrustedHydration(workspace.id, bindingId);
        if (bindingId === selected?.id) retryConversationHydration();
      }
    }
    setImmediateFinalReplyPreview(
      preview && conversation?.unread && conversation.unread_origin === 'MANUAL'
        ? {
            bindingId,
            selectedAt: Date.now(),
            event: {
              id: preview.event_id,
              event_type: 'MESSAGE',
              payload: {
                source: 'agent',
                parent_id: '__root__',
                content: preview.content,
                final_reply: true,
                timestamp: conversation.updated_at,
              },
            },
          }
        : undefined,
    );
    if (unreadConversationIds.has(bindingId) || conversation?.unread) markConversationRead(bindingId);
    setActivityPreviewBindingId(undefined);
    setConversationDraft(undefined);
    onNavigate(conversationPath(bindingId));
  };
  const openConversationReference = (reference: AgentConversationReference) => {
    const sourceId = reference.source_binding_id;
    if (!sourceId || !workspace) return;
    const parentId = selected?.id;
    const children = queryClient.getQueryData<AgentChildConversation[]>(childConversationsQueryKey(host, workspace.id, parentId));
    if (children?.some(child => child.id === sourceId)) {
      setChildResultPreview(reference);
      return;
    }
    const navigate = () => {
      selectConversation(sourceId, { revealSidebar: true });
      setConversationReferenceTarget(reference.kind === 'conversation' ? undefined : { ...reference });
    };
    if (conversations.some(conversation => conversation.id === sourceId)) { navigate(); return; }
    // An unloaded reference can name a child or a deleted conversation. Check
    // the ordinary entry before navigating so a result cannot open a child route.
    void api.conversation(workspace.id, sourceId).then(() => {
      if (activeComposerScope.current === parentId) navigate();
    }).catch(reason => {
      if (activeComposerScope.current !== parentId) return;
      if (reason instanceof ApiError && [403, 404, 409].includes(reason.status)) setChildResultPreview(reference);
      else setOperationError(reason instanceof Error ? reason : new Error('引用来源暂时不可用'));
    });
  };

  const toggleSidebarListMode = () => {
    if (sidebarListMode === 'activity') setActivityPreviewBindingId(undefined);
    else workspaceSidebarScrollTopBeforeActivity.current = sidebarListRef.current?.scrollTop;
    setSidebarListMode(current => current === 'activity' ? 'workspaces' : 'activity');
  };
  const previewActivityConversation = (bindingId: string) => {
    if (pendingBootstrap) pendingBootstrapSelectionScope.current = undefined;
    const outgoingScope = activeComposerScope.current;
    if (outgoingScope) persistComposerDraft(outgoingScope);
    discardEmptyConversationDraft();
    setConversationDraft(undefined);
    setActivityPreviewBindingId(bindingId);
  };
  const openActivityConversation = (bindingId: string) => {
    setSidebarListMode('workspaces');
    selectConversation(bindingId, { revealSidebar: true });
  };
  const activityWorkspaceName = (item: AgentConversation) => item.work_directory_id
    ? workDirectories.find(directory => directory.id === item.work_directory_id)?.display_name ?? '未知工作区'
    : workDirectoriesQuery.data?.root.display_name ?? '根工作区';
  const startConversationSearch = (query: string, scope: { workDirectoryIds?: string[]; includeRoot: boolean }) => {
    if (!workspace || !api.startConversationSearch || conversationSearchSubmission.current) return;
    conversationSearchSubmission.current = true;
    setConversationSearchSubmitting(true);
    const owner = conversationSearchOwner.current;
    void api.startConversationSearch(workspace.id, query, scope.workDirectoryIds, scope.includeRoot).then(search => {
      if (conversationSearchOwner.current !== owner) return;
      setConversationSearchId(search.id);
      setConversationSearchCursor(undefined);
      setConversationSearchHits([]);
      setConversationSearchOpen(true);
    }).catch(reason => {
      if (conversationSearchOwner.current !== owner) return;
      setOperationError(reason instanceof Error ? reason : new Error('无法开始会话搜索'));
    }).finally(() => {
      conversationSearchSubmission.current = false;
      setConversationSearchSubmitting(false);
    });
  };
  const openConversationSearchHit = (bindingId: string, eventId: string) => {
    conversationSearchTargetBindingId.current = bindingId;
    setConversationSearchTargetEventId(eventId);
    setConversationSearchOpen(false);
    const archived = conversationSearchHits.some(hit => hit.binding_id === bindingId && hit.archived_at);
    selectConversation(bindingId, { revealSidebar: !archived });
  };
  const archiveWorkDirectory = async (directory: AgentSessionWorkDirectory) => {
    if (!api.archiveWorkDirectory || !workspace) return;
    const workspaceId = workspace.id;
    const operationScope = activeComposerScope.current;
    const bindingIds = new Set([...conversations, ...pinnedConversations, ...activityConversations, ...(selected ? [selected] : [])]
      .filter(item => item.work_directory_id === directory.id).map(item => item.id));
    setOperationError(undefined);
    try {
      await api.archiveWorkDirectory(workspaceId, directory.id);
      await queryClient.cancelQueries({ queryKey: sessionQueryKey(host, 'work-directories', workspaceId) });
      queryClient.setQueryData<typeof workDirectoriesQuery.data>(sessionQueryKey(host, 'work-directories', workspaceId), current => current && ({ ...current, items: current.items.filter(item => item.id !== directory.id) }));
      reconcileArchivedConversations(workspaceId, bindingIds, directory.id);
      if (archiveSelectionRef.current.workspaceId === workspaceId && archiveSelectionRef.current.draftDirectoryId === directory.id) setConversationDraft(undefined);
      await queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'work-directories', workspaceId) });
      void queryClient.invalidateQueries({ queryKey: ['agent-work-directories', workspaceId] });
      if (archiveSelectionRef.current.workspaceId === workspaceId && activeComposerScope.current === operationScope) setOperationError(undefined);
    } catch (reason) {
      if (archiveSelectionRef.current.workspaceId === workspaceId && activeComposerScope.current === operationScope) setOperationError(reason instanceof Error ? reason : new Error('归档工作区失败'));
    }
  };
  const removeWorkDirectory = async (directory: AgentSessionWorkDirectory, keepFiles = false) => {
    if (!api.deleteWorkDirectory) return;
    if (keepFiles) {
      const confirmed = await dialog.confirm({
        title: `移除工作区“${directory.display_name}”？`,
        message: '会删除其中的 OpenHands 会话，并从列表中移除该工作区；工作区绑定的目录和会话涉及的文件会保留，不会被删除。',
        confirmLabel: '确认移除',
        tone: 'danger',
      });
      if (!confirmed) return;
    } else if (!await confirmDeletion('工作区', directory.display_name)) return;
    setOperationError(undefined);
    try {
      const workspaceId = workspace!.id;
      await api.deleteWorkDirectory(workspaceId, directory.id, keepFiles ? { keepFiles: true } : undefined);
      await queryClient.cancelQueries({ queryKey: sessionQueryKey(host, 'work-directories', workspaceId) });
      queryClient.setQueryData<typeof workDirectoriesQuery.data>(sessionQueryKey(host, 'work-directories', workspaceId), current => current && ({ ...current, items: current.items.filter(item => item.id !== directory.id) }));
      reconcileArchivedConversations(workspaceId, new Set(), directory.id);
      if (archiveSelectionRef.current.workspaceId === workspaceId && archiveSelectionRef.current.draftDirectoryId === directory.id) setConversationDraft(undefined);
      await queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'work-directories', workspaceId) });
      void queryClient.invalidateQueries({ queryKey: ['agent-work-directories', workspaceId] });
      setOperationError(undefined);
    } catch (reason) { reportOperationError('work-directory-delete', reason instanceof Error ? reason : new Error(keepFiles ? '移除工作区失败' : '删除工作区失败')); }
  };
  const startConversationRailResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (window.innerWidth <= 1100) return;
    event.preventDefault();
    // Write the width straight to the CSS variable while dragging so the huge
    // workbench component is not re-rendered per frame; commit once on release.
    const page = (event.currentTarget as HTMLElement).closest<HTMLElement>('.agent-workbench-page');
    const startX = event.clientX;
    const startWidth = conversationRailWidth;
    let frame: number | undefined;
    let latestX = startX;
    const widthAt = () => clampConversationRailWidth(startWidth + latestX - startX);
    const applyWidth = () => {
      frame = undefined;
      page?.style.setProperty('--conversation-rail-width', `${widthAt()}px`);
    };
    const move = (moveEvent: PointerEvent) => {
      latestX = moveEvent.clientX;
      if (frame === undefined) frame = window.requestAnimationFrame(applyWidth);
    };
    const stop = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', stop);
      window.removeEventListener('pointercancel', stop);
      if (frame !== undefined) window.cancelAnimationFrame(frame);
      const width = widthAt();
      page?.style.setProperty('--conversation-rail-width', `${width}px`);
      setConversationRailWidth(width);
      document.body.classList.remove('agent-rail-resizing');
      document.body.style.removeProperty('cursor');
      document.body.style.removeProperty('user-select');
    };
    document.body.classList.add('agent-rail-resizing');
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', stop, { once: true });
    window.addEventListener('pointercancel', stop, { once: true });
  };
  return <main className={`agent-workbench-page${!onReturnToSource && !embedded ? ' agent-workbench-app-shell' : ''}${embedded ? ' agent-workbench-embedded' : ''}${homeRailCollapsed ? ' conversation-rail-collapsed' : ''}`} style={{ '--conversation-rail-width': `${conversationRailWidth}px` } as CSSProperties}>
    {!onReturnToSource && !embedded && <nav className="agent-workbench-app-nav" aria-label="Agent 工作区导航"><button type="button" className={visibleAgentWorkspaceView === 'home' ? 'active' : ''} aria-current={visibleAgentWorkspaceView === 'home' ? 'page' : undefined} aria-label="主页" aria-pressed={homeRailCollapsed} title={homeRailCollapsed ? '展开会话侧栏' : '收起会话侧栏'} onClick={returnToHome}><Home size={17}/></button><button type="button" aria-label="个人助手" title="个人助手" onClick={() => onNavigate('/agent/assistant')}><Orbit size={18}/></button><button type="button" className={visibleAgentWorkspaceView === 'schedules' ? 'active' : ''} aria-current={visibleAgentWorkspaceView === 'schedules' ? 'page' : undefined} aria-label="定时任务" title="定时任务" onClick={() => { rememberHomeRoute(); setAgentWorkspaceView('schedules'); onNavigate('/agent/schedules'); }}><CalendarClock size={17}/></button><button type="button" className={visibleAgentWorkspaceView === 'management' ? 'active' : ''} aria-current={visibleAgentWorkspaceView === 'management' ? 'page' : undefined} aria-label="会话管理" title="会话管理" onClick={() => { rememberHomeRoute(); setAgentWorkspaceView('management'); }}><MessageSquareText size={17}/></button><button type="button" className={`agent-workbench-settings-trigger${visibleAgentWorkspaceView === 'settings' ? ' active' : ''}`} aria-current={visibleAgentWorkspaceView === 'settings' ? 'page' : undefined} aria-label="工作区设置" title="设置" onClick={toggleSettings}><Settings size={17}/></button></nav>}
    {visibleAgentWorkspaceView === 'settings' && <AgentWorkspaceSettings workspaceId={workspace.id}/>}
    {visibleAgentWorkspaceView === 'schedules' && workspace && <AgentConversationSchedulesPanel workspaceId={workspace.id} activeBindingId={selected?.id} activeConversationCapabilities={selected?.capabilities} embedded showDetail={!routeBindingId && !activityPreviewBindingId} renderConversation={occurrence => {
      const item = occurrence.conversation ?? { id: occurrence.binding_id, display_title: occurrence.conversation_title, lifecycle: 'ACTIVE', streaming_callback_ready: true, created_at: occurrence.created_at, updated_at: occurrence.created_at };
      const current = item.id === selected?.id ? selected : undefined;
      const activity = activitySnapshot?.conversations?.find(value => value.id === item.id);
      const pendingUnread = pendingUnreadUpdates.current.get(item.id);
      const latest = activity && Date.parse(activity.updated_at) >= Date.parse(item.updated_at) ? { ...item, ...activity } : item;
      return conversationRow({ ...latest, ...current, ...(pendingUnread ? { unread: pendingUnread.unread, unread_origin: pendingUnread.unreadOrigin } : {}) }, [], { allowDrag: false });
    }} onSelectSchedule={() => { setActivityPreviewBindingId(undefined); onNavigate('/agent/schedules'); }}/>}
    {visibleAgentWorkspaceView === 'management' && <section className="agent-conversation-management-page" aria-label="会话管理"><ConversationManagementPage onDeleted={({ workspaceId, bindingIds }) => reconcileArchivedConversations(workspaceId, new Set(bindingIds))} onDirectoryDeleted={({ workspaceId, workDirectoryId, bindingIds }) => {
      reconcileArchivedConversations(workspaceId, new Set(bindingIds), workDirectoryId);
      if (archiveSelectionRef.current.draftDirectoryId === workDirectoryId) setConversationDraft(undefined);
    }} onArchived={({ workspaceId, workDirectoryId, bindingIds }) => {
      reconcileArchivedConversations(workspaceId, new Set(bindingIds));
      if (archiveSelectionRef.current.workspaceId === workspaceId) {
        for (const bindingId of bindingIds) archivedConversationDirectoryIds.current.set(bindingId, workDirectoryId);
      }
    }} onRestored={({ bindingId, workDirectoryId, conversation }) => {
      const restoredIds = new Set(bindingId ? [bindingId] : [...archivedConversationDirectoryIds.current].filter(([, directoryId]) => directoryId === workDirectoryId).map(([id]) => id));
      setOptimisticallyRemovedConversationIds(current => new Set([...current].filter(id => !restoredIds.has(id))));
      for (const id of restoredIds) archivedConversationDirectoryIds.current.delete(id);
      if (workDirectoryId) setArchivedDirectoryIds(current => new Set([...current].filter(id => id !== workDirectoryId)));
      if (conversation) revealRestoredConversation(conversation);
    }}/></section>}
    {selected && <ConversationStreamObserver workspaceId={workspace.id} bindingId={selected.id} enabled={streamEnabled} onEvent={onStreamEvent} onStatus={updateStreamStatus} onReconnect={onStreamReconnect}/>}
    {workspace && queuedMessageBindings(host, workspace.id).filter(bindingId => bindingId !== selected?.id).map(bindingId => (
      <ConversationStreamObserver
        key={`queue-dispatch:${bindingId}`}
        workspaceId={workspace.id}
        bindingId={bindingId}
        enabled={Boolean(runtime?.write_available)}
        onEvent={onBackgroundQueueStreamEvent}
        onStatus={() => undefined}
      />
    ))}
    {conversationSearchOpen && <ConversationSearchDialog search={conversationSearchQuery.data} hits={conversationSearchHits} hasMore={Boolean(conversationSearchQuery.data?.next_cursor)} workDirectories={workDirectories} rootLabel={workDirectoriesQuery.data?.root.display_name ?? '根工作区'} onClose={() => setConversationSearchOpen(false)} onSubmit={startConversationSearch} onLoadMore={() => { if (conversationSearchQuery.data?.next_cursor) setConversationSearchCursor(conversationSearchQuery.data.next_cursor); }} error={conversationSearchQuery.error?.message} submitting={conversationSearchSubmitting || (conversationSearchQuery.isFetching && conversationSearchCursor === undefined)} loadingMore={conversationSearchQuery.isFetching && conversationSearchCursor !== undefined} onOpenHit={openConversationSearchHit}/>}{/* Conversation search */}
    {childResultPreview && <ConversationReferencePreview reference={childResultPreview} title="子会话结果" onClose={() => setChildResultPreview(undefined)}/>}
    {filePreviewRequest && <ConversationFilePreviewDialog
      key={filePreviewRequest.key}
      request={filePreviewRequest}
      gallery={previewGallery}
      onNavigate={setFilePreviewRequest}
      workspaceId={workspace.id}
      bindingId={selected?.id}
      workDirectoryId={selected ? undefined : conversationDraft?.workDirectoryId}
      onClose={() => setFilePreviewRequest(undefined)}
      onOpenInTab={openPreviewInTab}
      onOpenWorkspaceFile={openWorkspaceFileLink}
    />}
    {visibleAgentWorkspaceView === 'home' && !embedded && <aside className="agent-workbench-rail">
      <div className="agent-conversation-rail-resizer" role="separator" aria-label="调整会话列表宽度" aria-orientation="vertical" onPointerDown={startConversationRailResize}/>
      <header className={!onReturnToSource && features.workDirectories ? 'agent-workbench-rail-actions-only' : undefined}>{onReturnToSource && <button type="button" className="agent-session-return" aria-label="返回来源" title="返回来源" onClick={onReturnToSource}><ArrowLeft size={16}/></button>}{(onReturnToSource || !features.workDirectories) && <div className="agent-session-host-heading"><span className="eyebrow" hidden={Boolean(hostHeading)}>{scopeWorkDirectoryId ? 'CASE CONTROL CONVERSATION' : onReturnToSource ? 'FLOWRUN NODE WORKSPACE' : 'FLOWRUN NODE'}</span><h1>{hostHeading ?? (scopeWorkDirectoryId ? '事项协调会话' : onReturnToSource ? workspace?.display_name || '节点会话' : '节点会话')}</h1></div>}<div className="agent-workbench-create-actions"><button type="button" className={`agent-workbench-activity-trigger${sidebarListMode === 'activity' ? ' active' : ''}`} aria-label={`查看活动会话${activityConversations.length ? `（${activityConversations.length}）` : ''}`} title="查看活动会话" onClick={toggleSidebarListMode}><Bell size={15}/>{activityConversations.length > 0 && <span aria-hidden="true">{activityConversations.length > 99 ? '99+' : activityConversations.length}</span>}</button>{scopeWorkDirectoryId === undefined && <button className="primary" disabled={!conversationSearchSupported} onClick={() => setConversationSearchOpen(true)}>{conversationSearchQuery.data?.state === 'PENDING' || conversationSearchQuery.data?.state === 'RUNNING' ? <LoaderCircle className="conversation-activity-spin" size={15}/> : conversationSearchQuery.data?.state === 'SUCCEEDED' ? <Check size={15}/> : <Search size={15}/>}{conversationSearchQuery.data?.state === 'SUCCEEDED' ? '搜索完成' : '搜索会话'}</button>}{features.workDirectories && scopeWorkDirectoryId === undefined && <button type="button" className="secondary" aria-label="新增工作区" disabled={!runtimeWritable} onClick={() => setWorkDirectoryCreatorOpen(true)}><FolderPlus size={14}/>新增工作区</button>}</div></header>
      <div ref={sidebarListRef} className="agent-workbench-list" onDragOver={event => {
        if (draggedConversationRef.current) updateConversationDragAutoScroll(event.clientY);
      }} onScroll={event => {
        showSidebarScrollbar(event.currentTarget);
        if (sidebarListMode !== 'workspaces') return;
        const scrollTop = event.currentTarget.scrollTop;
        if (restoringWorkspaceSidebarScrollTop.current === scrollTop) {
          restoringWorkspaceSidebarScrollTop.current = undefined;
          workspaceSidebarScrollTopBeforeActivity.current = undefined;
          return;
        }
        restoringWorkspaceSidebarScrollTop.current = undefined;
        workspaceSidebarScrollTopBeforeActivity.current = undefined;
        const spacer = workspaceGroupAnchorSpacer.current;
        if (spacer) {
          const height = parseFloat(spacer.style.height) || 0;
          const required = Math.max(0, scrollTop - (event.currentTarget.scrollHeight - event.currentTarget.clientHeight - height));
          if (required < height) spacer.style.height = `${required}px`;
        }
        workspaceSidebarScrollTop.current = scrollTop;
        if (!sidebarScrollStorageKey) return;
        try { sessionStorage.setItem(sidebarScrollStorageKey, String(scrollTop)); } catch { /* browser session state only */ }
      }}>
        {conversationActivityQuery.isError && <p role="status" className="agent-workspace-activity-refresh">{activitySnapshot ? '会话状态待更新，暂保留上次结果' : '会话状态暂时不可用'}</p>}
        {sidebarListMode === 'activity'
          ? <section className="agent-workspace-activity" aria-label="活动会话"><header><div><span className="eyebrow">ACTIVITY</span><b>活动</b></div><button type="button" aria-label="返回工作区列表" title="返回工作区列表" onClick={() => { setActivityPreviewBindingId(undefined); setSidebarListMode('workspaces'); }}><ArrowLeft size={15}/></button></header>{activityConversations.length ? activityConversations.map(item => conversationRow(item, [], { allowDrag: false, workspaceName: activityWorkspaceName(item), onSelect: () => previewActivityConversation(item.id), onDoubleClick: () => openActivityConversation(item.id), onMarkRead: () => markConversationRead(item.id) })) : <p>没有正在运行或未读的会话。</p>}</section>
          : <>{pinnedConversations.length > 0 && <section className={`agent-workspace-pinned${pinnedConversationsCollapsed ? ' collapsed' : ''}`} aria-label="置顶会话"><header><button type="button" aria-label={`${pinnedConversationsCollapsed ? '展开' : '收起'}置顶会话`} aria-expanded={!pinnedConversationsCollapsed} aria-controls="agent-workspace-pinned-content" onClick={() => setPinnedConversationsCollapsed(!pinnedConversationsCollapsed)}><Pin size={13}/><span>置顶</span></button></header><div id="agent-workspace-pinned-content" hidden={pinnedConversationsCollapsed}>{pinnedConversations.map(item => conversationRow(item, pinnedConversations))}</div></section>}
            <WorkspaceConversationGroup groupId="root" label="根工作区" onOpenWorkspaceTools={features.workDirectories ? () => openWorkspaceTools() : undefined} conversationCount={rootConversations.length} hasMore={Boolean(conversationPagesByScope.__root__?.next_cursor)} loadingMore={loadingConversationScope === '__root__'} onLoadMore={() => loadMoreConversations('__root__')} collapsed={collapsedConversationGroups.has('root')} onCollapsedChange={collapsed => setConversationGroupCollapsed('root', collapsed)} revealConversationIndex={routedRootConversationIndex >= 0 ? routedRootConversationIndex : undefined} selectedConversationIndex={selectedRootConversationIndex >= 0 ? selectedRootConversationIndex : undefined} onRevealConversation={completeSidebarReveal} canCreateConversation={canOpenConversation} onCreateConversation={() => openConversationDraft({ displayName: '根工作区' }, { restoreRecovery: true, selectStandaloneRoot: true })} onConfigureSession={runtimeWritable ? () => { setWorkspaceSessionConfigurationScope(null); setWorkspaceSessionConfigurationOpen(true); } : undefined} restoredConversationCount={restoredConversationCounts.root ?? 0} onRestoredConversationsVisible={() => markRestoredConversationsVisible('root')}>
              {visibleCount => <>{pendingForkItems()}{pendingBootstrapItem && !pendingBootstrap?.draft.workDirectoryId ? pendingBootstrapItem : recoverableDraftItem(undefined, '根工作区')}{rootConversations.slice(0, visibleCount).map(item => conversationRow(item, rootConversations))}</>}
            </WorkspaceConversationGroup>
            {features.workDirectories && workDirectories.map(directory => { const group = conversationsForDirectory(directory.id); const routeIndex = sidebarReveal.expandCollapsed || !collapsedConversationGroups.has(directory.id) ? group.findIndex(item => item.id === pendingSidebarRevealBindingId) : -1; const selectedIndex = group.findIndex(item => item.id === selectedBindingId); return <WorkspaceConversationGroup key={directory.id} groupId={directory.id} label={directory.display_name} onOpenWorkspaceTools={() => openWorkspaceTools(directory.id)} conversationCount={group.length} hasMore={Boolean(conversationPagesByScope[directory.id]?.next_cursor)} loadingMore={loadingConversationScope === directory.id} onLoadMore={() => loadMoreConversations(directory.id)} draggable dragging={draggedWorkDirectoryId === directory.id} dropPosition={workDirectoryDropTarget?.id === directory.id ? (workDirectoryDropTarget.after ? 'after' : 'before') : undefined} onPointerDragStart={event => startPointerWorkDirectoryDrag(event, directory.id)} collapsed={collapsedConversationGroups.has(directory.id)} onCollapsedChange={collapsed => setConversationGroupCollapsed(directory.id, collapsed)} revealConversationIndex={routeIndex >= 0 ? routeIndex : undefined} selectedConversationIndex={selectedIndex >= 0 ? selectedIndex : undefined} onRevealConversation={completeSidebarReveal} canCreateConversation={canOpenConversation} onCreateConversation={() => openConversationDraft({ workDirectoryId: directory.id, displayName: directory.display_name }, { restoreRecovery: true })} onConfigureSession={runtimeWritable ? () => { setWorkspaceSessionConfigurationScope(directory.id); setWorkspaceSessionConfigurationOpen(true); } : undefined} onEdit={api.updateWorkDirectory && runtimeWritable ? () => setWorkDirectoryEditor(directory) : undefined} onArchive={api.archiveWorkDirectory && runtimeWritable ? () => void archiveWorkDirectory(directory) : undefined} onDetach={api.deleteWorkDirectory && runtimeWritable ? () => void removeWorkDirectory(directory, true) : undefined} onDelete={api.deleteWorkDirectory && runtimeWritable ? () => void removeWorkDirectory(directory) : undefined} restoredConversationCount={restoredConversationCounts[directory.id] ?? 0} onRestoredConversationsVisible={() => markRestoredConversationsVisible(directory.id)}>
              {visibleCount => <>{pendingForkItems(directory.id)}{pendingBootstrapItem && pendingBootstrap?.draft.workDirectoryId === directory.id ? pendingBootstrapItem : recoverableDraftItem(directory.id, directory.display_name)}{group.slice(0, visibleCount).map(item => conversationRow(item, group))}</>}
            </WorkspaceConversationGroup>; })}<div ref={workspaceGroupAnchorSpacer} aria-hidden="true"/></>}
      </div>
      {features.capabilities && (selected || features.draftCapabilitySelection) && <footer className="agent-workbench-rail-footer"><button type="button" title={selected ? '会话配置' : '新会话配置'} aria-label={selected ? '会话配置' : '新会话配置'} disabled={selected ? !canWrite : !runtimeWritable} onClick={() => setCapabilityManagerOpen(true)}><Boxes size={13}/><span><b>会话配置</b></span><ChevronRight size={12}/></button></footer>}
    </aside>}
    {(visibleAgentWorkspaceView === 'home' || (visibleAgentWorkspaceView === 'schedules' && Boolean(routeBindingId || activityPreviewBindingId))) && <section className={`agent-workbench-main${fullScreenConversationActive ? ' fullscreen-conversation-active' : ''}`} onDragEnter={event => {
        if (!acceptsConversationDrop(event)) return;
        event.preventDefault();
        setConversationDropActive(true);
      }} onDragOver={event => {
        if (!acceptsConversationDrop(event)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
        setConversationDropActive(true);
      }} onDragLeave={event => {
        if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
        clearConversationDrop();
      }} onDrop={handleConversationDrop}>
      <header className="agent-workbench-header"><div><nav className="agent-conversation-tabs" aria-label="会话页签"><button type="button" className="active" aria-current="page" title={selected ? conversationName(selected) : undefined} onDoubleClick={() => { if (!selected || !canWrite) return; setTitle(conversationName(selected)); setEditing(true); }}><MessageSquareText size={14}/><span>{selected ? conversationName(selected) : conversationDraft ? '新会话' : '开始一个新的会话'}</span></button></nav>{editing && <div className="agent-title-edit"><input ref={titleInput} aria-label="会话标题" value={title} onChange={event => setTitle(event.target.value)} onBlur={() => { if (!rename.isPending) { setTitle(selected ? conversationName(selected) : ''); setEditing(false); } }} onKeyDown={event => { if (event.nativeEvent.isComposing || event.keyCode === 229) return; if (event.key === 'Enter' && title.trim()) { event.preventDefault(); rename.mutate(); } if (event.key === 'Escape') { setTitle(selected ? conversationName(selected) : ''); setEditing(false); } }}/></div>}</div></header>
      <div className="agent-workbench-content">
      {selected?.archived_at && <section className="agent-runtime-recover agent-archived-notice" aria-label="归档会话提示"><div className="agent-archived-copy"><span className="agent-archived-icon"><Archive size={14}/></span><span><b>已归档 · 只读历史</b><small>恢复后可继续交互</small></span></div><button type="button" className="secondary" disabled={restoreSearchConversation.isPending} onClick={async () => {
        const target = { workspaceId: workspace.id, bindingId: selected.id };
        if (await dialog.confirm({ title: '恢复并继续会话？', message: '所属工作区会同时恢复，其他会话保持归档。', confirmLabel: '恢复并继续' })) restoreSearchConversation.mutate(target);
      }}>{restoreSearchConversation.isPending ? <><LoaderCircle size={13} className="conversation-activity-spin"/>正在恢复…</> : <><ArchiveRestore size={13}/>恢复会话</>}</button></section>}
      {runtime?.state === 'RECOVERING' && <section className="agent-runtime-recover"><LoaderCircle size={18}/><div><b>运行环境正在恢复</b><span>{runtime.message || '历史会话和工作区文件仍可查看；恢复完成后可继续发送消息和使用终端。'}</span></div></section>}
      {familyDeletionPending && selected ? <ConversationDeletionPanel conversation={selected} hostId={host.id} pending={remove.isPending} onRetry={() => remove.mutate(selected.id)}/> : conversationSnapshotUnavailable ? <div className="conversation-surface-empty"><b>会话暂时无法加载</b></div> : conversationInitialLoading ? <div className="conversation-surface-empty" role="status"><LoaderCircle className="conversation-activity-spin" size={16}/><b>正在加载会话</b><span>正在读取最新消息与会话状态…</span></div> : selected || conversationDraft ? <OpenQuestionContext.Provider value={openQuestionValue}><ConversationSurface
        key={`transcript:${conversationPresentationScope ?? 'conversation'}`}
        events={displayedEvents}
        goalLocateEventId={conversationSearchTargetEventId}
        isGenerating={conversationVisuallyActive}
        isPaused={conversationActivity.state === 'paused'}
        isFailed={nativeFailureSettled}
        pausing={conversationActivity.state === 'pausing'}
        reconnectingAttempt={reconnectingCurrentConversation ? flowWeaveReconnect?.attempt : undefined}
        reconnectingMaxAttempts={FLOWWEAVE_RECONNECT_MAX_ATTEMPTS}
        emptyResponseRecoveryActive={emptyResponseRecoveryActive}
        modelRetryStatus={modelRetryStatus}
        historyPending={Boolean(selected && historyLoadingBindingId === selected.id)}
        cachedHistoryMarkerCount={cachedHistoryMarkerCount}
        cachedHistoryUserMessages={cachedHistoryUserMessages}
        hasCachedOlderHistory={hasCachedOlderHistory}
        onRequestOlderHistory={requestNextHistoryPage}
        onRevealHistoryThrough={revealIndexedHistoryThrough}
        conversationScope={selected?.id ?? conversationDraft?.id}
        referenceLocation={conversationReferenceTarget?.source_binding_id === selected?.id ? conversationReferenceTarget : undefined}
        searchLocation={inConversationSearchLocation?.bindingId === selected?.id ? inConversationSearchLocation : undefined}
        initialScrollSnapshot={conversationScrollSnapshots.current.get(selected?.id ?? conversationDraft?.id ?? '')}
        onScrollSnapshotChange={updateConversationScrollSnapshot}
        historyPrepend={historyPrepend}
        onHistoryAnchorCaptured={onHistoryAnchorCaptured}
        onHistoryAnchorRestored={onHistoryAnchorRestored}
        requestStartedAt={requestStartedAt}
        requestSubmitting={currentConversationSubmitting}
        rewritePending={rewriteAwaitingFormalEvent}
        condensationPending={selectedCondensing}
        condensationStartedAt={condensationStatus?.bindingId === selected?.id ? condensationStatus?.startedAt : undefined}
        onRewrite={selected && canWrite && features.rewrite ? requestRewrite : undefined}
        onFork={canFork ? requestFork : undefined}
        onOpenAttachment={features.attachments ? previewAttachment : undefined}
        attachmentImageUrl={attachment => workspace && selected
          ? fileUrl(workspace.id, attachment.path, { bindingId: selected.id, download: false })
          : undefined}
        onOpenWorkspaceReference={previewWorkspaceReference}
        onPreviewCandidateFile={candidateOutputUrl && workspace ? previewCandidateFile : undefined}
        onReviewChanges={openChangesReview}
        onOpenSourceLocation={openSourceLocation}
        onOpenWorkspaceFile={openWorkspaceFileLink}
        onOpenBrowser={openBrowserLink}
        onOpenImage={previewMarkdownImage}
        workspaceImageUrl={workspaceMarkdownImageUrl}
        workspaceRoot={activeWorkspaceRoot}
        conversationName={bindingId => bindingId ? conversationsById.get(bindingId)?.display_title ?? (bindingId === selected?.id ? conversationName(selected) : undefined) : undefined}
        onOpenConversationReference={openConversationReference}
        onCreateAnnotation={selected && canWrite ? anchor => void createAnnotation('CONVERSATION_TEXT', anchor) : undefined}
        onSidebarQuestion={selected ? reference => setSidebarQuestions(current => ({
          ...current,
          [selected.id]: {
            ...current[selected.id],
            requestKey: randomId(),
            sourceBindingId: selected.id,
            reference: {
              source_binding_id: reference.sourceBindingId,
              event_id: reference.eventId,
              content: reference.content,
              ...(reference.compactStart !== undefined && reference.compactEnd !== undefined
                ? { selection: { compact_start: reference.compactStart, compact_end: reference.compactEnd } }
                : {}),
            },
          },
        })) : undefined}
        onLocateAnnotation={locateAnnotation}
        taskControl={eventsQuery.data?.task_control ?? EMPTY_TASK_CONTROL}
        monitoring={conversationVisuallyActive ? eventsQuery.data?.monitoring : undefined}
        connectionState={inputReadinessQuery.isError ? 'unavailable' : streamStatus === 'recovering' ? 'recovering' : streamStatus === 'connecting' ? 'checking' : inputReadinessQuery.isFetching && !inputReadinessQuery.data ? 'checking' : 'connected'}
      /></OpenQuestionContext.Provider> : <div className="agent-workbench-empty"><Bot size={32}/><b>新建会话开始协作</b><span>{features.workDirectories ? '每个会话共享同一工作区，但保留独立的对话与事件记录。' : '会话固定在当前节点 Attempt 的隔离工作目录。'}</span><button className="primary" disabled={!canOpenConversation} onClick={() => openConversationDraft({ displayName: features.workDirectories ? '根工作区' : '节点工作目录' }, { selectStandaloneRoot: features.workDirectories })}><Plus size={15}/>新建会话</button></div>}
      {visibleError && <ConversationErrorNotice key={`error:${composerScope}`} error={visibleError} onDismiss={dismissOperationError} transient={visibleError === operationError} onRetry={visibleError === hydrationError ? retryConversationHydration : undefined}/>}
      {!visibleError && submissionRecoveryNotice && submissionRecoveryNotice.scope === composerScope && <ConversationErrorNotice key={`recovery:${composerScope}`} error={submissionRecoveryNotice.error} onDismiss={() => setSubmissionRecoveryNotice(undefined)}/>}
      </div>
      {(selected || conversationDraft) && runtime?.state !== 'RECOVERING' && !conversationInitialLoading && !conversationSnapshotUnavailable && <div className="agent-composer-dock">
        {pendingQuestion && !pendingConfirmation && <UserQuestionCard question={pendingQuestion} busy={!canWrite} onAnswer={answerPendingQuestion} onClose={dismissPendingQuestion}/>}
        <div className={`agent-composer ${conversationVisuallyActive || pendingConfirmation ? 'busy' : ''}`}>
        {pendingConfirmation && <section className="agent-confirmation" aria-label="工具执行确认"><header><ShieldAlert size={17}/><div><b>工具正在等待你的确认</b><span>动作尚未执行。请核对整批内容后批准或拒绝。</span></div></header><div className="agent-confirmation-actions">{(pendingConfirmation.actions ?? []).map((action: AgentPendingConfirmationAction) => <article key={action.digest}><div><b>{action.summary || action.tool_name}</b><span>{action.security_risk || 'UNKNOWN'}</span></div>{Object.keys(action.arguments).length > 0 && <pre>{JSON.stringify(action.arguments, null, 2)}</pre>}</article>)}</div><textarea aria-label="工具确认理由" value={confirmationReason} maxLength={2000} placeholder="填写批准或拒绝理由…" onChange={event => setConfirmationReason(event.target.value)}/><footer><button type="button" className="danger" disabled={!confirmationReason.trim() || decideConfirmation.isPending} onClick={() => decideConfirmation.mutate(false)}><X size={14}/>拒绝整批</button><button type="button" className="primary" disabled={!confirmationReason.trim() || decideConfirmation.isPending} onClick={() => decideConfirmation.mutate(true)}><Check size={14}/>批准整批</button></footer></section>}
        {(visibleQueuedMessages.length > 0 || (selected && !queueModeEnabled)) && <section className="agent-queued-messages" aria-label="消息投递队列">
          <header><b>消息队列</b><span>{queueModeEnabled ? `${visibleQueuedMessages.length} 条等待发送` : `队列模式已关闭；保留 ${visibleQueuedMessages.length} 条消息`}</span>{!queueModeEnabled && visibleQueuedMessages.length === 0 && <button type="button" className="queue-mode-toggle" onClick={toggleQueueMode}><ListRestart size={12}/>启用队列模式</button>}</header>
          {visibleQueuedMessages.map((message, index) => {
            const editable = true;
            const removable = true;
            const contextSummary = queuedMessageContextSummary(message);
            return <article
              key={message.id}
              draggable={editable && queueModeEnabled}
              onDragStart={event => {
                if (!editable || !queueModeEnabled || !(event.target instanceof Element) || !event.target.closest('.queue-drag-handle')) {
                  event.preventDefault();
                  return;
                }
                event.dataTransfer.effectAllowed = 'move';
                event.dataTransfer.setData('text/plain', message.id);
                setDraggedQueuedMessageId(message.id);
              }}
              onDragOver={event => {
                if (editable && queueModeEnabled && draggedQueuedMessageId && draggedQueuedMessageId !== message.id) event.preventDefault();
              }}
              onDrop={event => {
                event.preventDefault();
                const sourceId = event.dataTransfer.getData('text/plain') || draggedQueuedMessageId;
                if (sourceId && editable && queueModeEnabled) moveQueuedMessage(sourceId, message.id);
                setDraggedQueuedMessageId(undefined);
              }}
              onDragEnd={() => setDraggedQueuedMessageId(undefined)}
              className={draggedQueuedMessageId === message.id ? 'dragging' : undefined}
            >
              <button type="button" className="queue-drag-handle" aria-label={`拖动排队消息 ${index + 1} 以调整顺序`} title="拖动调整顺序" disabled={!editable || !queueModeEnabled} tabIndex={-1}><GripVertical size={14}/></button>
              <small>{index + 1}</small>
              <p title={contextSummary || undefined}>{[message.content, contextSummary].filter(Boolean).join(' · ') || '排队消息'}</p>
              <div ref={queuedMessageMenuId === message.id ? queuedMessageMenuRef : undefined}>
                {editable && <button type="button" aria-label={`调整方向排队消息 ${index + 1}`} title={queueModeEnabled ? '立即发送，调整当前回复方向' : '队列模式已关闭'} disabled={selectedCondensing || !queueModeEnabled || !canWrite || effectiveTurnState !== 'running' || !selected?.streaming_callback_ready || message.scope !== selected.id} onClick={() => sendQueuedMessageImmediately(message)}><CornerDownRight size={12}/>调整方向</button>}
                <button type="button" className="queue-remove" aria-label={`移除排队消息 ${index + 1}`} disabled={!removable} onClick={() => { commitQueuedMessages(items => items.filter(item => item.id !== message.id)); removeLocalMessageProjection(message.id, message.scope); setQueuedMessageMenuId(current => current === message.id ? undefined : current); }}><Trash2 size={13}/></button>
                {editable && <button type="button" className="queue-more" aria-label={`更多排队消息操作 ${index + 1}`} title="更多操作" aria-haspopup="menu" aria-expanded={queuedMessageMenuId === message.id} onClick={() => setQueuedMessageMenuId(current => current === message.id ? undefined : message.id)}><Ellipsis size={14}/></button>}
                {editable && queuedMessageMenuId === message.id && <ViewportPopover ref={queuedMessagePopoverRef} anchor={() => queuedMessageMenuRef.current?.querySelector('.queue-more')} align="end" placement="top" className="queue-menu" role="menu" aria-label="排队消息操作">
                  <button type="button" role="menuitem" onClick={() => editQueuedMessage(message)}><Pencil size={12}/>编辑消息</button>
                  <button type="button" role="menuitem" onClick={toggleQueueMode}><ListRestart size={12}/>{queueModeEnabled ? '关闭队列模式' : '启用队列模式'}</button>
                </ViewportPopover>}
              </div>
            </article>;
          })}
        </section>}
                  <AgentComposerInput key={bootstrapPresentationScope ?? composerScope ?? 'composer'} ref={composerRef} initialDraft={composerDraftRef.current} scope={composerScope} suggestions={visibleComposerSuggestions} placeholder={goalModeEnabled ? '输入验收目标，发送后将启动目标循环…' : pendingConfirmation ? '请先处理上方工具确认…' : composerControlMode === 'condensing' ? '可继续输入，发送后将排队…' : composerControlMode === 'reconciling' ? '正在同步 Agent 状态…' : composerControlMode === 'read-only' ? '当前会话不可编辑…' : '给 Agent 发消息…'} disabled={!composerControl.editable} onDraftChange={setComposerDraft} onContentPresenceChange={onComposerContentPresenceChange} onDraftPersist={persistComposerDraft} onPaste={event => { if (!features.attachments) return; const files = transferredFiles(event.clipboardData); if (!files.length) return; event.preventDefault(); files.forEach(startAttachmentUpload); }} onSubmit={content => goalModeEnabled ? startGoalFromComposer(content) : enqueueDraft(content)} onDirectSubmit={content => goalModeEnabled ? startGoalFromComposer(content) : sendDraftDirectly(content)} onManageCapabilities={features.capabilities && (selected || features.draftCapabilitySelection) ? () => setCapabilityManagerOpen(true) : undefined} onNativeAction={action => { if (action === 'CONDENSE' && canCondense && !condense.isPending && workspace && selected) condense.mutate({ workspaceId: workspace.id, bindingId: selected.id }); }} onWorkspaceReferenceSelected={() => { setWorkspaceReferenceQuery(''); setWorkspaceReferencePickerOpen(true); }}/>
        <div className="agent-composer-attachments">
        {(features.attachments && (attachments.length > 0 || pendingAttachments.some(item => item.scope === composerScope)) || references.length > 0 || composerAnnotations.length > 0) && <div className="agent-attachments" aria-label="已添加的附件和会话引用">{features.attachments && <>{attachments.map((item, index) => <span key={item.path}><button type="button" className="agent-attachment-open" title={`预览附件：${item.filename}`} onClick={() => previewAttachment(item)}>{composerAttachmentImageUrl(item) ? <img src={composerAttachmentImageUrl(item)} alt=""/> : <FileTypeIcon filename={item.filename} mimeType={item.mime_type} size={16}/>}<em>{item.filename}</em></button><button type="button" className="agent-attachment-alias" aria-label={`引用附件 ${index + 1}`} title={`插入 @附件${index + 1}`} onClick={() => insertAttachmentAlias(item)}>@</button><button type="button" className="agent-attachment-remove" aria-label={`移除附件 ${item.filename}`} onClick={() => {
  const remove = () => setAttachments(all => all.filter(candidate => candidate.path !== item.path));
  if (selected && workspace) {
    void api.deletePendingAttachment(workspace.id, selected.id, item.path).then(remove).catch(error => reportOperationError(selected.id, error));
  } else {
    remove();
    if (conversationDraft && workspace) void api.deleteDraftAttachments(workspace.id, conversationDraft.id, item.path).catch(() => undefined);
  }
}}>×</button></span>)}{pendingAttachments.filter(item => item.scope === composerScope).map(item => <span key={item.id} className={`agent-pending-attachment ${item.state}`} title={item.state === 'failed' ? '附件上传失败，请重试或删除。' : `正在上传 ${item.progress}%`}><span className="agent-attachment-open">{item.previewUrl ? <img src={item.previewUrl} alt=""/> : <FileTypeIcon filename={item.filename} mimeType={item.mimeType} size={16}/>}<em>{item.filename}</em>{item.state === 'uploading' && <small>{item.progress}%</small>}{item.state === 'failed' && <span className="agent-attachment-retry-overlay"><button type="button" onClick={() => retryPendingAttachment(item.id)}>重试</button></span>}</span>{item.state === 'uploading' && <i className="agent-attachment-progress" style={{ '--upload-progress': `${item.progress}%` } as CSSProperties}/>}<button type="button" className="agent-attachment-remove" aria-label={`移除附件 ${item.filename}`} onClick={() => removePendingAttachment(item.id)}>×</button></span>)}</>}<ComposerConversationReferenceList references={references} onOpen={reference => openConversationReference({ event_id: reference.eventId, source_binding_id: reference.sourceBindingId, content: reference.content })} onRemove={reference => setReferences(current => current.filter(item => item !== reference))}/>{(selected || conversationDraft) && <ComposerAnnotationList annotations={composerAnnotations} currentBindingId={selected?.id ?? conversationDraft?.id} onLocate={locateAnnotation} onRemove={annotation => setComposerAnnotations(current => current.filter(item => item.id !== annotation.id))} onUpdate={(annotation, comment) => void updateAnnotation(annotation, comment)}/>}</div>}
        {workspaceReferences.length > 0 && <div className="agent-attachments agent-workspace-references" aria-label="已添加的工作区引用">{workspaceReferences.map((reference, index) => <span key={workspaceReferenceKey(reference)} title={reference.path}><button type="button" className="agent-attachment-open" title={`预览本地引用：${reference.display_name}`} onClick={() => previewWorkspaceReference(reference)}>{reference.kind === 'directory' ? <Folder size={16}/> : <FileTypeIcon filename={reference.display_name} mimeType="text/plain" size={16}/>}<em>{reference.display_name}</em></button><button type="button" className="agent-attachment-alias" aria-label={`引用本地文件 ${index + 1}`} title={`插入 @本地文件${index + 1}`} onClick={() => insertWorkspaceReferenceAlias(reference)}>@</button><button type="button" className="agent-attachment-remove" aria-label={'移除工作区引用 ' + reference.display_name} onClick={() => setWorkspaceReferences(current => current.filter(item => workspaceReferenceKey(item) !== workspaceReferenceKey(reference)))}>×</button></span>)}</div>}
        </div>
        <footer>
          <div className="agent-composer-context">
            {features.attachments && (selected || conversationDraft) && <><input ref={attachmentInput} aria-label="上传附件" type="file" multiple hidden onChange={event => { Array.from(event.target.files ?? []).forEach(startAttachmentUpload); event.currentTarget.value = ''; }}/><button type="button" aria-label="添加附件" disabled={!canCompose || Boolean(pendingConfirmation)} onClick={() => attachmentInput.current?.click()}><Plus size={17}/></button></>}
            {selected && <ConversationContextUsage context={currentContext} loading={contextQuery.isLoading} error={contextQuery.isError} usagePending={!hasCurrentContextUsage || (currentContext?.usage_current === false && contextQuery.data?.used_tokens === currentContextTokens)}/>}
            <span className="agent-composer-status agent-composer-status-slot" aria-hidden={!composerStatus}>{composerStatus}</span>
            <span className="agent-composer-note agent-composer-note-slot" aria-hidden={!composerNote}>{composerNote}</span>
          </div>
          <div className="agent-composer-actions">
            {features.modelSelection && (selected ? <ComposerModelMenu providers={connectedProviders} providerId={conversationProviderId} modelName={activeConversationModelName} models={availableConversationModels} efforts={supportedEfforts} effort={reasoningEffort ?? selected.reasoning_effort ?? contextQuery.data?.reasoning_effort ?? conversationModel?.default_reasoning_effort ?? ''} disabled={!canWrite || conversationActivity.active || queuedMessages.length > 0 || Boolean(pendingConfirmation) || persistModel.isPending || migrateStreaming.isPending || Boolean(pendingMigratedSend)} onSelect={(providerId, modelName) => { const model = connectedProviders.find(item => item.id === providerId)?.models.find(item => item.enabled && item.model_name === modelName); if (!model) return; const effort = model.default_reasoning_effort ?? null; setConversationProviderId(providerId); setConversationModelName(modelName); setReasoningEffort(effort); persistModel.mutate({ providerId, modelName, effort }); }} onEffortChange={effort => { const nextEffort = effort || null; setReasoningEffort(nextEffort); persistModel.mutate({ providerId: conversationProviderId, modelName: activeConversationModelName, effort }); }}/> : <ComposerModelMenu providers={connectedProviders} providerId={newConversationProviderId} modelName={newConversationModelName} models={availableDraftModels} efforts={supportedDraftEfforts} effort={newConversationReasoningEffort ?? draftConversationModel?.default_reasoning_effort ?? ''} disabled={!canOpenConversation || bootstrap.isPending} onSelect={(providerId, modelName) => { const model = connectedProviders.find(item => item.id === providerId)?.models.find(item => item.enabled && item.model_name === modelName); if (!model) return; setNewConversationProviderId(providerId); setNewConversationModelName(modelName); setNewConversationReasoningEffort(model.default_reasoning_effort ?? null); }} onEffortChange={effort => setNewConversationReasoningEffort(effort || null)}/>) }
            <button type="button" className={`agent-send${escPauseConfirmation && composerControl.action === 'interrupt' ? ' escape-confirmation' : ''}${composerControl.action === 'resume' || composerControlMode === 'pausing' ? ' resume' : ''}`} aria-label={escPauseConfirmation && composerControl.action === 'interrupt' ? '再次按 Esc 暂停当前 Agent' : composerControl.label} disabled={composerControl.disabled} onClick={runComposerAction}>{escPauseConfirmation && composerControl.action === 'interrupt' ? 'Esc' : pendingConfirmation ? <ShieldAlert size={14}/> : composerControl.action === 'send' ? <Send size={16}/> : composerControl.action === 'resume' || composerControlMode === 'pausing' ? <Play size={12} fill="currentColor"/> : composerControlMode === 'read-only' ? <CircleAlert size={15}/> : composerControl.action === 'interrupt' || composerControl.action === 'cancel-bootstrap' ? <Square size={10} fill="currentColor"/> : <LoaderCircle className="conversation-activity-spin" size={15}/>}</button>
          </div>
        </footer>
        </div>
        <div className="agent-composer-bottom">
          <button type="button" className={`agent-current-workspace${workspacePathCopied ? ' copied' : ''}`} title={`${workspacePathCopied ? '已复制' : '点击复制'}：${currentWorkspaceRelativePath}`} aria-label={workspacePathCopied ? `工作区路径已复制：${currentWorkspaceRelativePath}` : `当前工作区：${currentWorkspaceName}；点击复制相对根工作区路径：${currentWorkspaceRelativePath}`} onClick={copyCurrentWorkspacePath}>
            <Folder size={16}/><span>{currentWorkspaceName}</span>{workspacePathCopied && <small aria-live="polite">已复制</small>}
          </button>
          <ConversationTaskPlan events={displayedEvents} isGenerating={taskPlanLayoutActive} conversationScope={selected?.id ?? conversationDraft?.id}/>
          {(selected || conversationDraft) && <ConversationGoalMode goalStatus={latestGoalStatus} enabled={goalModeEnabled} canEnable={canStartGoal} pending={goalControl.isPending || bootstrap.isPending} onToggle={() => setGoalModeEnabled(current => !current)} rounds={goalRoundInfo.rounds} firstRoundSeconds={goalRoundInfo.firstRoundSeconds} onControl={handleGoalControl} onLocate={locateGoalMessage} onLocateRound={locateGoalRound}/>}
        </div>
      </div>}
      {conversationDropActive && <div className="agent-workbench-drop-overlay" role="status" aria-live="polite"><div><Plus size={22}/><b>松开以添加到当前会话</b><span>支持附件、工作区文件和会话引用</span></div></div>}
    </section>}
    {(visibleAgentWorkspaceView === 'home' || (visibleAgentWorkspaceView === 'schedules' && Boolean(routeBindingId || activityPreviewBindingId))) && <WorkspaceDrawer
      open={drawerOpen}
      onOpen={() => setDrawerOpen(true)}
      onFullScreenConversationActiveChange={setFullScreenConversationActive}
      childActivity={activitySnapshot?.child_activity ?? []}
      readingChildren={readingChildren}
      onReadChild={readChild}
      onActiveChildChange={setFocusedChild}
      onClose={() => {
        setFileSelectionReference(undefined);
        setDrawerOpen(false);
      }}
      onAnnotateFileSelection={(selected && canWrite) || conversationDraft ? (path, selection, quote) => void createAnnotation('WORKSPACE_FILE_RANGE', { path, selection, quote }) : undefined}
      highlightedFileSelection={fileSelectionReference}
      workspaceId={workspace.id}
      scopeKey={workspaceToolScopeKey}
      migrateFromScopeKey={workspaceScopeMigration}
      bindingId={selected?.id}
      workDirectoryId={selected ? undefined : conversationDraft?.workDirectoryId ?? workspaceToolsScope?.workDirectoryId}
      conversation={selected}
      conversationCumulativeTokens={contextQuery.data?.cumulative_tokens}
      conversationSearch={(selected || conversationDraft) && runtime?.state !== 'RECOVERING' && !conversationInitialLoading && !conversationSnapshotUnavailable ? <InConversationSearch key={selected?.id ?? conversationDraft?.id} events={inConversationSearchEvents} onLocate={locateInConversationSearch}/> : undefined}
      attachments={drawerAttachments}
      sources={drawerSources}
      attachmentRequest={attachmentRequest}
      candidatePreviewRequest={candidatePreviewRequest}
      markdownFileRequest={sourceLocationRequest}
      browserRequest={browserRequest}
      onBrowserRequestHandled={key => setBrowserRequest(current => current?.key === key ? undefined : current)}
      htmlPreviewRequest={htmlPreviewRequest}
      reviewChanges={reviewChanges}
      reviewRequestId={reviewRequestId}
      sessionChanges={sessionFileChanges}
      onReviewChanges={openChangesReview}
      runtimeAvailable={Boolean(runtime?.terminal_available ?? runtime?.write_available)}
      gitSwitchAvailable={Boolean(runtimeWritable && (!selected || canWrite) && !conversationVisuallyActive && !selectedCondensing)}
      runtimeTasks={runtimeTasks}
      agentDefinitions={agentDefinitionAssets}
      sessionStopped={sessionStopped}
      sidebarQuestion={sidebarQuestions[workspaceToolScopeKey]}
      onSidebarDraftChange={(sourceBindingId, draft) => setSidebarQuestions(current => current[sourceBindingId] ? { ...current, [sourceBindingId]: { ...current[sourceBindingId], draft } } : current)}
      onSidebarBindingCreated={(sourceBindingId, sidebarBindingId) => setSidebarQuestions(current => current[sourceBindingId] ? { ...current, [sourceBindingId]: { ...current[sourceBindingId], sidebarBindingId } } : current)}
      onOpenSidebarQuestion={selected ? () => setSidebarQuestions(current => ({ ...current, [selected.id]: { ...current[selected.id], requestKey: randomId(), sourceBindingId: selected.id } })) : undefined}
      onQuoteChildResult={quoteChildResult}
      onPreviewAttachment={previewAttachment}
      onOpenConversationReference={openConversationReference}
      onCloseSidebarQuestion={() => {
        const question = sidebarQuestions[workspaceToolScopeKey];
        if (!question) return;
        clearSidebarDraft(workspace.id, question.sourceBindingId);
        if (!question.sidebarBindingId && question.draft?.draftConversationId) {
          void agentWorkspaceApi.deleteAgentWorkspaceDraftAttachments(
            workspace.id, question.draft.draftConversationId,
          ).catch(() => undefined);
        }
        setSidebarQuestions(current => {
          if (!current[workspaceToolScopeKey]) return current;
          const next = { ...current };
          delete next[workspaceToolScopeKey];
          return next;
        });
      }}
    />}
    {workspaceReferencePickerOpen && <WorkspaceReferencePicker
      entries={workspaceReferenceIndexQuery.data?.files ?? []}
      root={workspaceReferenceIndexQuery.data?.working_directory ?? activeWorkspaceRoot ?? ''}
      query={workspaceReferenceQuery}
      onQueryChange={setWorkspaceReferenceQuery}
      selectedReferences={workspaceReferences}
      onApply={entries => {
        setWorkspaceReferences(entries.map(entry => ({
          path: entry.path,
          kind: entry.kind,
          display_name: entry.path.split('/').filter(Boolean).pop() ?? entry.path,
        })));
        setWorkspaceReferencePickerOpen(false);
        setWorkspaceReferenceQuery('');
      }}
      onClose={() => { setWorkspaceReferencePickerOpen(false); setWorkspaceReferenceQuery(''); }}
    />}
    {workDirectoryCreatorOpen && <WorkDirectoryCreator workspaceId={workspace.id} onClose={() => setWorkDirectoryCreatorOpen(false)} onCreated={directory => {
      queryClient.setQueryData<AgentSessionWorkDirectoryList>(sessionQueryKey(host, 'work-directories', workspace.id), current => current ? { ...current, items: [directory, ...current.items.filter(item => item.id !== directory.id)] } : current);
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'work-directories', workspace.id) });
    }}/>}
        {workDirectoryEditor && api.updateWorkDirectory && <WorkDirectoryEditor directory={workDirectoryEditor} workspaceId={workspace.id} onClose={() => setWorkDirectoryEditor(undefined)} onUpdated={directory => {
      queryClient.setQueryData<AgentSessionWorkDirectoryList>(sessionQueryKey(host, 'work-directories', workspace.id), current => current ? { ...current, items: current.items.map(item => item.id === directory.id ? directory : item) } : current);
      void queryClient.invalidateQueries({ queryKey: sessionQueryKey(host, 'work-directories', workspace.id) });
    }}/>}
    {capabilityManagerOpen && (selected || features.draftCapabilitySelection) && <CapabilityManager key={selected?.id ?? conversationDraft?.id ?? workspace.id} workspaceId={workspace.id} bindingId={selected?.id} conversationCapabilities={selected?.capabilities} draftCapabilityIds={conversationDraft?.capabilityVersionIds ?? workspaceSessionConfigurationQuery.data?.capability_version_ids} draftCredentialIds={conversationDraft?.credentialIds ?? workspaceSessionConfigurationQuery.data?.credential_ids} onClose={() => setCapabilityManagerOpen(false)} onCreateEnhancedConversation={capabilityVersionIds => { const directory = selected?.work_directory_id ? workDirectories.find(item => item.id === selected.work_directory_id) : undefined; setCapabilityManagerOpen(false); if (conversationDraft) setConversationDraft(current => current ? { ...current, capabilityVersionIds } : current); else void openConversationDraft({ workDirectoryId: directory?.id, displayName: directory?.display_name ?? '根工作区', capabilityVersionIds }); }} onDraftCredentialIdsChange={credentialIds => setConversationDraft(current => current ? { ...current, credentialIds } : current)}/>}

    {workspaceSessionConfigurationOpen && workspaceSessionConfigurationQuery.data && <CapabilityManager configurationPreset workspaceId={workspace.id} draftCapabilityIds={workspaceSessionConfigurationQuery.data.capability_version_ids} draftCredentialIds={workspaceSessionConfigurationQuery.data.credential_ids} onClose={() => { setWorkspaceSessionConfigurationOpen(false); setWorkspaceSessionConfigurationScope(undefined); }} onSaveConfiguration={async configuration => {
      const saved = await agentWorkspaceApi.replaceAgentWorkspaceSessionConfiguration(
        workspace.id,
        {
          capability_version_ids: configuration.capabilityVersionIds,
          credential_ids: configuration.credentialIds,
        },
        workspaceSessionConfigurationScope ?? undefined,
      );
      queryClient.setQueryData(
        sessionQueryKey(host, 'session-configuration', workspace.id, workspaceSessionConfigurationScope ?? 'root'),
        saved,
      );
    }}/>}



  </main>;
}
