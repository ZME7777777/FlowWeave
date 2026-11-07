import { ViewportPopover } from './ViewportPopover';
import { BookOpen, Box, Check, CircleCheck, Circle, MessageCirclePlus, MessageCircleQuestion, ChevronDown, ChevronRight, CircleAlert, ClipboardList, Copy, ExternalLink, Eye, FileCode2, FileCog, FileJson, FilePenLine, FilePlus2, FileText, FileType2, GitFork, Link, LoaderCircle, PanelRightOpen, PanelTop, Pencil, PlugZap, Quote, Search, ShieldCheck, Sparkles, SquareTerminal, Target, Workflow, Wrench } from 'lucide-react';
import { createContext, Fragment, useState, lazy, useContext, memo, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, type PointerEvent as ReactPointerEvent, type ReactNode, type RefObject } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { AgentActivitySummary, AgentAttachment, AgentConversationAnnotation, AgentConversationReference, AgentWorkspaceReference, OpenHandsConversationEvent, RuntimeTaskControlSnapshot, GateEvaluation } from '../types';
import { api, artifactContentUrl } from '../api/client';
import { SubagentAvatar } from './SubagentAvatar';
import { FileTypeIcon } from './FileTypeIcon';
import { ConversationTextReveal } from './ConversationTextReveal';
import { useEscapeClose } from './useEscapeClose';
import { subagentAvatarSlotForEvent, subagentAvatarSlots, type SubagentAvatarSlot } from '../utils/subagentAvatar';
import { workspaceFileChanges, workspaceRelativePath, type WorkspaceFileChange } from './agent-session/fileChanges';
import { isFlowWeaveInternalProtocolMessage, isFlowWeaveMessageContext, isOpenHandsAgentReply, isOpenHandsConversationTerminalError, isOpenHandsEmptyResponseRecovery, orderOpenHandsConversationEvents, parseOpenHandsEventTime, projectFlowWeaveMessageContext } from './conversationEvents';
import { conversationSearchPattern } from './conversationSearch';
import { ConversationTurnWindow } from './ConversationTurnWindow';
import { useConversationTurnWindow, type ConversationTurnLayouts } from './useConversationTurnWindow';
import './conversation-surface.css';

type PlatformGate = { policy_id?: string; label?: string; stage?: string; decision?: string; error_code?: string };
type PlatformFact = {
  fact_type?: string; node_key?: string; node_name?: string; artifact_label?: string; gates?: PlatformGate[];
  snapshot?: { stages?: unknown[]; materials?: unknown[] };
  [key: string]: unknown;
};

/** A host that can open what a platform fact refers to returns the action for that fact, or nothing. */
export const PlatformFactContext = createContext<(fact: Record<string, unknown>) => (() => void) | undefined>(() => undefined);


const PLATFORM_FACT_LABELS: Record<string, string> = {
  GATE_EVALUATED: '门禁结果', ARTIFACT_REGISTERED: '产物登记', NODE_ACCEPTED: '节点已接受', NODE_REJECTED: '节点被拒绝',
  NODE_EXECUTION_FINISHED: '节点执行结束', EXECUTION_FAILED: '执行失败', REVIEW_REQUIRED: '需要复核',
  MATERIALS_CHANGED: '资料变更', SESSION_CONFIG_CHANGED: '会话配置变更', CASE_RESUMED: '场景恢复', CASE_START_REQUESTED: '请求启动',
  CASE_SNAPSHOT: '场景快照',
};

/** Generate a human-friendly summary for platform facts. */
function platformFactSummary(facts: PlatformFact[]): string {
  const gates = facts.flatMap(f => f.gates ?? []);
  const passed = gates.filter(g => g.decision === 'PASS').length;
  const failed = gates.filter(g => g.decision === 'FAIL' || g.decision === 'BLOCKED').length;
  const artifacts = facts.filter(f => f.fact_type === 'ARTIFACT_REGISTERED').length;
  const snapshots = facts.filter(f => f.fact_type === 'CASE_SNAPSHOT').length;

  const parts: string[] = [];
  if (snapshots > 0) parts.push(`场景已就绪`);
  if (passed > 0) parts.push(`${passed} 个门禁通过`);
  if (failed > 0) parts.push(`${failed} 个门禁未通过`);
  if (artifacts > 0) parts.push(`${artifacts} 份产物已登记`);

  return parts.join('，') || '平台更新';
}
const GATE_DECISIONS: Record<string, string> = { PASS: '通过', FAIL: '未通过', ERROR: '出错' };

interface PlatformChip { key: string; title: string; detail: string; fact: PlatformFact; gate?: PlatformGate }

/** One chip per concrete thing: each gate and each artifact is named, not just typed. */
function platformChips(facts: PlatformFact[]): PlatformChip[] {
  return facts.flatMap((fact, index): PlatformChip[] => {
    const type = fact.fact_type ?? '';
    const node = fact.node_name ?? fact.node_key ?? '';
    // Acceptance carries no content of its own; the gate and artifact chips say what happened.
    if (type === 'NODE_ACCEPTED') return [];
    if (type === 'CASE_SNAPSHOT') return [{ key: `${index}`, title: PLATFORM_FACT_LABELS[type], detail: `${fact.snapshot?.stages?.length ?? 0} 个阶段 · ${fact.snapshot?.materials?.length ?? 0} 份资料`, fact }];
    if (fact.gates?.length) return fact.gates.map((gate, gateIndex) => ({
      key: `${index}:${gateIndex}`,
      title: gate.label ?? gate.policy_id ?? PLATFORM_FACT_LABELS[type] ?? type,
      detail: [node, GATE_DECISIONS[gate.decision ?? ''] ?? gate.decision].filter(Boolean).join(' · '),
      fact, gate,
    }));
    if (type === 'ARTIFACT_REGISTERED' && fact.artifact_label) return [{ key: `${index}`, title: fact.artifact_label, detail: [node, '产物登记'].filter(Boolean).join(' · '), fact }];
    return [{ key: `${index}`, title: PLATFORM_FACT_LABELS[type] ?? type, detail: node, fact }];
  });
}

const factString = (fact: PlatformFact, key: string) => typeof fact[key] === 'string' && fact[key] ? fact[key] as string : undefined;

/** The latest recorded evaluation of one gate, read from the execution run like the node page does. */
function PlatformGateDetail({ fact, gate }: { fact: PlatformFact; gate: PlatformGate }) {
  const runId = factString(fact, 'execution_flow_run_id');
  const attemptId = factString(fact, 'node_attempt_id');
  const query = useQuery({
    queryKey: ['flow-run', runId],
    queryFn: () => api.flowRun(runId!),
    enabled: Boolean(runId && attemptId),
    staleTime: 30_000,
  });
  const attempt = query.data?.node_runs.flatMap(run => run.attempts).find(item => item.id === attemptId);
  const evaluation: GateEvaluation | undefined = attempt?.gate_evaluations
    .filter(item => item.policy_snapshot_key === gate.policy_id && (!gate.stage || item.stage === gate.stage))
    .sort((a, b) => b.evaluation_attempt - a.evaluation_attempt)[0];
  const fallback = typeof (gate as { reason?: unknown }).reason === 'string' ? (gate as { reason: string }).reason : '';
  const decision = evaluation?.decision ?? gate.decision ?? '';
  const summary = evaluation?.result.summary ?? fallback;
  const reasons = Array.isArray(evaluation?.result.reasons) ? evaluation!.result.reasons.filter(item => typeof item === 'string' && item.trim()) : [];
  const rawEvidence = evaluation?.result.evidence;
  const evidence = Array.isArray(rawEvidence) ? rawEvidence : [];
  const errorCode = evaluation?.error_code ?? gate.error_code;
  return <div className={`platform-fact-gate gate-${decision.toLowerCase()}`}>
    <div className="gate-header"><b>{GATE_DECISIONS[decision] ?? decision}</b>{gate.stage && <span>{gate.stage === 'START' ? '启动门禁' : '结束门禁'}</span>}</div>
    {query.isLoading && <small className="artifact-note">正在读取门禁结果…</small>}
    {query.isError && <small className="artifact-note">门禁结果读取失败，以下为通知中的摘要。</small>}
    {summary && <p className="gate-reason">{summary}</p>}
    {reasons.length > 0 && <ul className="gate-reasons">{reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul>}
    {evidence.length > 0 && <div className="platform-fact-artifact-content">
      <div className="artifact-label">证据</div>
      <pre>{evidence.map(item => typeof item === 'string' ? item : JSON.stringify(item, null, 2)).join('\n\n')}</pre>
    </div>}
    {errorCode && <div className="gate-reason">错误码：{errorCode}</div>}
    {evaluation?.log_excerpt && <div className="platform-fact-artifact-content">
      <div className="artifact-label">日志</div>
      <pre>{evaluation.log_excerpt}</pre>
    </div>}
    {!query.isLoading && !summary && !reasons.length && !evidence.length && !evaluation?.log_excerpt && <small className="artifact-note">该门禁没有记录说明。</small>}
  </div>;
}

const ARTIFACT_PREVIEW_LIMIT = 20_000;

/** File content of one registered artifact, previewed like the node page. */
function PlatformArtifactDetail({ fact }: { fact: PlatformFact }) {
  const artifactId = factString(fact, 'artifact_version_id');
  const mime = factString(fact, 'artifact_mime_type') ?? '';
  const inline = factString(fact, 'artifact_content');
  const image = mime.startsWith('image/');
  const query = useQuery({
    queryKey: ['artifact-content', artifactId],
    queryFn: () => api.artifactContent(artifactId!),
    enabled: Boolean(artifactId) && !image,
    staleTime: Infinity,
  });
  const text = query.data ?? inline;
  const size = typeof fact.artifact_byte_size === 'number' ? fact.artifact_byte_size : undefined;
  return <div className="platform-fact-artifact-content">
    {(mime || size !== undefined) && <div className="artifact-label">{[mime, size !== undefined ? `${Math.max(1, Math.round(size / 1024))} KB` : ''].filter(Boolean).join(' · ')}</div>}
    {image && artifactId && <img src={artifactContentUrl(artifactId)} alt={fact.artifact_label ?? '产物图片'}/>}
    {!image && query.isLoading && !inline && <small className="artifact-note">正在读取文件内容…</small>}
    {!image && query.isError && !inline && <small className="artifact-note">文件内容读取失败。</small>}
    {!image && text !== undefined && <pre>{text.length > ARTIFACT_PREVIEW_LIMIT ? `${text.slice(0, ARTIFACT_PREVIEW_LIMIT)}\n…（内容过长，已截断）` : text || '（空文件）'}</pre>}
    {artifactId && <a href={artifactContentUrl(artifactId, true)} target="_blank" rel="noopener noreferrer">下载文件</a>}
  </div>;
}

/** Platform events: named chips; gates and artifacts open their recorded content. */
function PlatformFactChips({ facts }: { facts: PlatformFact[] }) {
  const [openKey, setOpenKey] = useState<string | undefined>(undefined);
  const anchors = useRef(new Map<string, HTMLElement>());
  const popover = useRef<HTMLDivElement>(null);
  const resolve = useContext(PlatformFactContext);

  useEffect(() => {
    if (openKey === undefined) return;
    const close = () => setOpenKey(undefined);
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') close(); };
    const onPointer = (event: PointerEvent) => {
      const target = event.target as Node;
      if (popover.current?.contains(target) || anchors.current.get(openKey)?.contains(target)) return;
      close();
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onPointer, true);
    return () => { document.removeEventListener('keydown', onKey, true); document.removeEventListener('pointerdown', onPointer, true); };
  }, [openKey]);

  const chips = platformChips(facts);
  const active = chips.find(chip => chip.key === openKey);
  const fact = active?.fact;
  const snapshot = fact?.snapshot as { name?: string; objective?: string } | undefined;
  const jumpTarget = fact ? resolve(fact) : undefined;

  return <div className="conversation-message-attachments" aria-label="平台事实">
    {chips.map(chip => {
      const link = chip.fact.fact_type === 'ARTIFACT_REGISTERED' ? factString(chip.fact, 'artifact_uri') : undefined;
      return <button type="button" key={chip.key} ref={element => {
        if (element) anchors.current.set(chip.key, element);
        else anchors.current.delete(chip.key);
      }}
        className="conversation-message-attachment conversation-message-platform-fact"
        aria-haspopup={link ? undefined : 'dialog'} aria-expanded={link ? undefined : openKey === chip.key}
        title={link ? `打开 ${link}` : `查看 ${chip.title}`}
        onClick={() => {
          if (link) { window.open(link, '_blank', 'noopener,noreferrer'); return; }
          setOpenKey(openKey === chip.key ? undefined : chip.key);
        }}>
        {link ? <ExternalLink size={16}/> : <ClipboardList size={16}/>}
        <span><b>{chip.title}</b>{chip.detail && <small>{chip.detail}</small>}</span>
      </button>;
    })}
    {active && openKey && <ViewportPopover ref={popover} anchor={() => anchors.current.get(openKey)} gap={6}
      className="platform-fact-popover" role="dialog" aria-label={`${active.title}详情`}>
      <header>{active.title}{active.detail && <small>{active.detail}</small>}</header>
      {snapshot && typeof snapshot === 'object' && <dl>
        {snapshot.name && <><dt>场景</dt><dd>{snapshot.name}</dd></>}
        {snapshot.objective && <><dt>目标</dt><dd>{snapshot.objective}</dd></>}
      </dl>}
      {active.gate && fact && <PlatformGateDetail fact={fact} gate={active.gate}/>}
      {!active.gate && fact?.fact_type === 'ARTIFACT_REGISTERED' && <PlatformArtifactDetail fact={fact}/>}
      {jumpTarget && <button type="button" className="platform-fact-jump" onClick={() => { setOpenKey(undefined); jumpTarget(); }}>在节点页面查看</button>}
    </ViewportPopover>}
  </div>;
}

type ItemKind = 'user' | 'assistant' | 'thought' | 'tool' | 'error' | 'condensation' | 'goal' | 'security' | 'platform-facts';

interface Item {
  event: OpenHandsConversationEvent;
  kind: ItemKind;
  title: string;
  content: string;
}

interface ProcessSegment {
  items: Item[];
  messageIndex: number;
  startedBy: Item;
  interruptedBy?: OpenHandsConversationEvent;
}

interface Turn {
  id: string;
  renderKey: string;
  user?: Item;
  /** Wall-clock periods split only after a formal interruption. */
  processSegments: ProcessSegment[];
  assistant?: Item;
  /** Every assistant reply of the turn in order; a Goal loop answers once per round. */
  replies?: Item[];
  activity: Item[];
}

export interface ModelRetryStatus {
  /** Live retry frames always provide these; historical terminal events do not. */
  attempt?: number;
  maxAttempts?: number;
  failureKind: string;
  final: boolean;
  modelRole: 'primary' | 'fallback';
  subject?: 'model' | 'execution' | 'condensation';
  errorCode?: string;
}

interface UserMessageNavigationItem {
  id: string;
  content: string;
  cached?: boolean;
}

const HISTORY_REVEAL_WINDOW_MIN_PX = 360;
const HISTORY_REVEAL_WINDOW_VIEWPORT_RATIO = 0.75;
const EMPTY_EVENT_IDS: ReadonlySet<string> = new Set();

export interface ConversationReference {
  eventId: string;
  content: string;
  sourceBindingId: string;
  title?: string;
  comment?: string;
  commentId?: string;
  compactStart?: number;
  compactEnd?: number;
}

interface ConversationAnnotationReference extends ConversationReference {
  /**
   * Offset in the event's whitespace-free rendered text.  It disambiguates
   * repeated quoted text without persisting any separate annotation record.
   */
  compactStart: number;
}

interface ConversationTextHighlight {
  fallbackToEvent?: boolean;
  eventId: string;
  quote: string;
  compactStart?: number;
}

export interface ConversationSearchLocation {
  bindingId: string;
  eventId: string;
  query: string;
  matchIndex: number;
  eventIds: string[];
  navigationId: number;
}

interface ConversationHighlightRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

interface ActivityEntry {
  id: string;
  item: Item;
  action?: Item;
  results: Item[];
  /** The same user-visible text is already the immediately preceding Think. */
  hideThought?: boolean;
}

interface ProgressActivityGroup {
  id: string;
  progress: Item;
  entries: ActivityEntry[];
}

type ActivityRow =
  | { kind: 'entry'; entry: ActivityEntry }
  | { kind: 'progress-group'; group: ProgressActivityGroup };

type TaskListStatus = 'todo' | 'in_progress' | 'done';

interface TaskListItem {
  title: string;
  notes: string;
  status: TaskListStatus;
}

interface TaskListSnapshot {
  items: TaskListItem[];
  command: 'view' | 'plan' | undefined;
  timestamp?: string;
}

function taskListFromDetails(details: Record<string, unknown> | undefined): TaskListItem[] | undefined {
  const rawTasks = details?.task_list;
  if (!Array.isArray(rawTasks)) return undefined;
  return rawTasks.flatMap(task => {
    if (!task || typeof task !== 'object' || Array.isArray(task)) return [];
    const value = task as Record<string, unknown>;
    const title = typeof value.title === 'string' ? value.title.trim() : '';
    if (!title) return [];
    const rawStatus = typeof value.status === 'string' ? value.status : 'todo';
    const status: TaskListStatus = rawStatus === 'done' || rawStatus === 'in_progress' ? rawStatus : 'todo';
    return [{ title: title.slice(0, 1_000), notes: typeof value.notes === 'string' ? value.notes.slice(0, 8_000) : '', status }];
  });
}

function taskListSnapshot(actionDetails: Record<string, unknown>, resultDetails: Record<string, unknown>, timestamp?: unknown): TaskListSnapshot | undefined {
  const resultItems = taskListFromDetails(resultDetails);
  const actionItems = taskListFromDetails(actionDetails);
  const items = resultItems ?? actionItems;
  if (!items) return undefined;
  const command = detailText(resultDetails.command) || detailText(actionDetails.command);
  return {
    items,
    command: command === 'plan' || command === 'view' ? command : undefined,
    timestamp: typeof timestamp === 'string' ? timestamp : undefined,
  };
}

function taskStatusLabel(status: TaskListStatus): string {
  return status === 'done' ? '已完成' : status === 'in_progress' ? '进行中' : '待办';
}

function TaskStatusIcon({ status }: { status: TaskListStatus }) {
  return status === 'done'
    ? <Check className="conversation-task-status-icon done" size={14} aria-label="已完成"/>
    : <span className={`conversation-task-status-icon ${status}`} aria-label={taskStatusLabel(status)}>{status === 'in_progress' && <i/>}</span>;
}

function TaskListItems({ items, source, currentTaskIndex, currentTaskRef }: { items: TaskListItem[]; source?: string; currentTaskIndex?: number; currentTaskRef?: RefObject<HTMLLIElement | null> }) {
  if (!items.length) return <p className="conversation-task-list-empty">当前没有任务。</p>;
  return <ol className="conversation-task-list">
    {items.map((task, index) => <li key={`${index}:${task.title}`} ref={index === currentTaskIndex ? currentTaskRef : undefined} data-current-task={index === currentTaskIndex || undefined}>
      <details>
        <summary><TaskStatusIcon status={task.status}/><span><b>{task.title}</b><small>{taskStatusLabel(task.status)}</small></span><ChevronRight size={13}/></summary>
        <div className="conversation-task-detail">
          {task.notes ? <p>{task.notes}</p> : <p>此任务没有附加说明。</p>}
          {source && <small>{source}</small>}
        </div>
      </details>
    </li>)}
  </ol>;
}

function latestCurrentTaskList(events: OpenHandsConversationEvent[]): TaskListSnapshot | undefined {
  for (const event of [...events].reverse()) {
    if (event.event_type !== 'TOOL_RESULT' || event.payload.event_name !== 'TaskTrackerObservation') continue;
    const details = event.payload.details ?? {};
    if (details.is_error === true) continue;
    const items = taskListFromDetails(details);
    if (!items) continue;
    const command = detailText(details.command);
    return {
      items,
      command: command === 'plan' || command === 'view' ? command : undefined,
      timestamp: typeof event.payload.timestamp === 'string' ? event.payload.timestamp : undefined,
    };
  }
  return undefined;
}

function currentTurnEvents(events: OpenHandsConversationEvent[]): OpenHandsConversationEvent[] {
  let userEventIndex = -1;
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index];
    const source = String(event.payload.source ?? '').toLowerCase();
    if (event.event_type === 'MESSAGE' && (source === 'user' || source === 'human')) {
      userEventIndex = index;
      break;
    }
  }
  return userEventIndex >= 0 ? events.slice(userEventIndex) : [];
}

export function ConversationTaskPlan({ events, isGenerating, conversationScope }: { events: OpenHandsConversationEvent[]; isGenerating: boolean; conversationScope?: string }) {
  const currentEvents = useMemo(() => currentTurnEvents(events), [events]);
  const snapshot = useMemo(() => latestCurrentTaskList(currentEvents), [currentEvents]);
  const currentTurnId = currentEvents.find(event => event.event_type === 'MESSAGE'
    && ['user', 'human'].includes(String(event.payload.source ?? '').toLowerCase()))?.id;
  const retainedSnapshot = useRef<{ scope?: string; turnId?: string; snapshot: TaskListSnapshot } | undefined>(undefined);
  if (!isGenerating || retainedSnapshot.current?.scope !== conversationScope || retainedSnapshot.current?.turnId !== currentTurnId) {
    retainedSnapshot.current = undefined;
  }
  if (snapshot?.items.some(item => item.status !== 'done')) {
    retainedSnapshot.current = { scope: conversationScope, turnId: currentTurnId, snapshot };
  } else if (snapshot?.items.length) {
    retainedSnapshot.current = undefined;
  }
  const displayedSnapshot = snapshot?.items.some(item => item.status !== 'done')
    ? snapshot
    : retainedSnapshot.current?.snapshot;
  const completed = displayedSnapshot?.items.filter(item => item.status === 'done').length ?? 0;
  const showPlan = isGenerating && displayedSnapshot && displayedSnapshot.items.some(item => item.status !== 'done');

  if (!showPlan || !displayedSnapshot) return null;
  return <section className="conversation-live-task-plan" tabIndex={0} role="group" aria-label={`任务：${completed} / ${displayedSnapshot.items.length} 已完成`}>
    <div className="conversation-live-task-plan-summary"><ClipboardList size={14}/><span><b>任务</b><small>{`${completed} / ${displayedSnapshot.items.length} 已完成`}</small></span></div>
    <aside className="conversation-live-task-plan-preview" role="tooltip" aria-label="当前任务详情">
      <header><b>当前任务</b><small>{`${completed} / ${displayedSnapshot.items.length} 已完成`}</small></header>
      <ol>
        {displayedSnapshot.items.map((task, index) => <li key={`${index}:${task.title}`} data-status={task.status}>
          <TaskStatusIcon status={task.status}/><span><b>{task.title}</b>{task.notes && <small>{task.notes}</small>}</span><em>{taskStatusLabel(task.status)}</em>
        </li>)}
      </ol>
    </aside>
  </section>;
}

type TurnProcessBlock = { kind: 'activity'; id: string; items: Item[]; startedAt?: number; finishedAt?: number; active: boolean };

function eventAttachments(event: OpenHandsConversationEvent): AgentAttachment[] {
  return Array.isArray(event.payload.attachments) ? event.payload.attachments : [];
}

function attachmentSize(bytes: number): string {
  if (!bytes) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.ceil(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function workspaceReferenceLabel(reference: AgentWorkspaceReference): string {
  const selection = reference.selection;
  return selection
    ? `${reference.relative_path ?? reference.display_name} · ${selection.start_line}:${selection.start_column}–${selection.end_line}:${selection.end_column}`
    : reference.kind === 'directory' ? '工作区目录 · 本地路径引用' : '工作区文件 · 本地路径引用';
}

function eventAnnotations(event: OpenHandsConversationEvent): AgentConversationAnnotation[] {
  const raw = event.payload.collaboration_annotations;
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  return raw.flatMap(item => {
    if (!item || typeof item !== 'object') return [];
    const annotation = item as AgentConversationAnnotation;
    if (
      typeof annotation.id !== 'string'
      || seen.has(annotation.id)
      || typeof annotation.anchor_kind !== 'string'
      || typeof annotation.anchor !== 'object'
      || typeof annotation.comment !== 'string'
    ) return [];
    seen.add(annotation.id);
    return [annotation];
  });
}

function annotationFileLabel(annotation: AgentConversationAnnotation): string | undefined {
  if (annotation.anchor_kind !== 'WORKSPACE_FILE_RANGE') return undefined;
  const { path, selection } = annotation.anchor;
  if (typeof path !== 'string' || !selection || typeof selection !== 'object') return undefined;
  const range = selection as Record<string, unknown>;
  if (!['start_line', 'start_column', 'end_line', 'end_column'].every(key => typeof range[key] === 'number')) return undefined;
  const filename = path.split('/').filter(Boolean).at(-1) || path;
  return `${filename} · ${range.start_line}:${range.start_column}–${range.end_line}:${range.end_column}`;
}

function isImageAttachment(attachment: AgentAttachment): boolean {
  return attachment.mime_type.startsWith('image/') || /\.(?:avif|gif|jpe?g|png|svg|webp)$/i.test(attachment.filename);
}

function MessageAttachmentThumbnail({ attachment, imageUrl }: { attachment: AgentAttachment; imageUrl?: string }) {
  const [failed, setFailed] = useState(false);
  const source = attachment.image_data_url || imageUrl;
  if (!isImageAttachment(attachment) || !source || failed) return <FileTypeIcon filename={attachment.filename} mimeType={attachment.mime_type} size={16}/>;
  return <img className="conversation-message-attachment-thumbnail" src={source} alt="" onError={() => setFailed(true)}/>;
}

function MessageAttachments({ attachments, references = [], workspaceReferences = [], annotations = [], onOpen, onOpenReference, onOpenWorkspaceReference, onOpenAnnotation, conversationName, imageUrl }: {
  attachments: AgentAttachment[];
  references?: AgentConversationReference[];
  workspaceReferences?: AgentWorkspaceReference[];
  annotations?: AgentConversationAnnotation[];
  onOpen?: (attachment: AgentAttachment) => void;
  onOpenReference?: (reference: AgentConversationReference) => void;
  onOpenWorkspaceReference?: (reference: AgentWorkspaceReference) => void;
  onOpenAnnotation?: (annotation: AgentConversationAnnotation) => void;
  conversationName?: (bindingId: string | undefined) => string | undefined;
  imageUrl?: (attachment: AgentAttachment) => string | undefined;
}) {
  if (!attachments.length && !references.length && !workspaceReferences.length && !annotations.length) return null;
  const annotationTitle = (annotation: AgentConversationAnnotation, index: number) => annotation.anchor_kind === 'CONVERSATION_TEXT'
    && typeof annotation.anchor.conversation_title === 'string'
    ? annotation.anchor.conversation_title
    : annotationFileLabel(annotation) ?? `会话引用 ${index + 1}`;
  return <div className="conversation-message-attachments" aria-label="消息附件">
    {attachments.map(attachment => <button
      type="button"
      key={attachment.path}
      className={`conversation-message-attachment${isImageAttachment(attachment) ? ' image' : ''}`}
      title={`查看附件：${attachment.filename}`}
      onClick={() => onOpen?.(attachment)}
    >
      <MessageAttachmentThumbnail attachment={attachment} imageUrl={imageUrl?.(attachment)}/><span><b>{attachment.filename}</b><small>{attachment.mime_type || '文件'}{attachmentSize(attachment.byte_size) ? ` · ${attachmentSize(attachment.byte_size)}` : ''}</small></span><Eye size={13}/>
    </button>)}
    {references.map((reference, index) => {
      const title = conversationName?.(reference.source_binding_id) ?? reference.title ?? `会话引用 ${index + 1}`;
      return <button type="button" key={`${reference.event_id}:${reference.content}`} className="conversation-message-attachment conversation-message-reference" aria-label={`打开会话 ${title}`} title={`打开会话：${title}`} onClick={() => onOpenReference?.(reference)}>
        <Quote size={16}/><span><b>{title}</b><small>已添加到本条消息</small></span>
        <PanelRightOpen size={13}/>
      </button>;
    })}
    {workspaceReferences.map(reference => <button type="button" key={`${reference.path}:${JSON.stringify(reference.selection ?? {})}`} className="conversation-message-attachment conversation-message-workspace-reference" title={reference.path} onClick={() => onOpenWorkspaceReference?.(reference)}>
      <FileText size={16}/><span><b>{reference.display_name}</b><small>{workspaceReferenceLabel(reference)}</small></span>
    </button>)}
    {annotations.map((annotation, index) => {
      const fileLabel = annotationFileLabel(annotation);
      const label = annotationTitle(annotation, index);
      return <button type="button" key={annotation.id} className="conversation-message-attachment conversation-message-annotation" title={fileLabel ?? `查看${label}的评论`} onClick={() => onOpenAnnotation?.(annotation)}>
        {fileLabel ? <FileText size={16}/> : <Quote size={16}/>}<span><b>{label}</b><small>{annotation.comment || (fileLabel ? '文件内容注释' : '会话文本注释')}</small></span><PanelRightOpen size={13}/>
      </button>;
    })}
  </div>;
}

export function ConversationReferencePreview({ reference, title, onClose, onLocate }: {
  reference: AgentConversationReference;
  title?: string;
  onClose: () => void;
  onLocate?: () => void;
}) {
  useEscapeClose(onClose);
  return <div className="conversation-reference-preview-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="conversation-reference-preview" role="dialog" aria-modal="true" aria-label="会话引用内容">
      <header><div><span className="eyebrow">CONVERSATION REFERENCE</span><h2>{title ?? '所选文本'}</h2></div><button type="button" className="ghost" aria-label="关闭会话引用内容" onClick={onClose}>关闭</button></header>
      <pre>{reference.content || '引用内容不可用'}</pre>
      <footer>{onLocate && <button type="button" className="secondary" onClick={onLocate}>{title ? '打开会话' : '定位原消息'}</button>}<button type="button" className="primary" onClick={onClose}>完成</button></footer>
    </section>
  </div>;
}

const ConversationMarkdown = lazy(() => import('./ConversationMarkdown').then(module => ({ default: module.ConversationMarkdown })));

function MessageMarkdown({ children, reveal = false, onOpenWorkspaceFile, onOpenBrowser, onOpenImage, workspaceImageUrl, preserveLiteralTrailingBackslashContinuations = false }: { children: string; reveal?: boolean; onOpenWorkspaceFile?: (href: string) => boolean; onOpenBrowser?: (href: string) => boolean; onOpenImage?: (src: string, alt?: string) => void; workspaceImageUrl?: (href: string) => string | undefined; preserveLiteralTrailingBackslashContinuations?: boolean }) {
  return <Suspense fallback={<div className="conversation-markdown-loading">正在渲染消息…</div>}><ConversationMarkdown reveal={reveal} onOpenWorkspaceFile={onOpenWorkspaceFile} onOpenBrowser={onOpenBrowser} onOpenImage={onOpenImage} workspaceImageUrl={workspaceImageUrl} preserveLiteralTrailingBackslashContinuations={preserveLiteralTrailingBackslashContinuations}>{children}</ConversationMarkdown></Suspense>;
}

interface CandidateOutput { fieldKey: string; artifactType: 'URL' | 'FILE'; value: string }

const OUTPUT_BLOCK_MARKER = '---FLOWWEAVE_OUTPUTS---';

interface CandidateOutputMessage {
  businessConclusion: string;
  outputs?: CandidateOutput[];
}

function candidateOutputMessage(content: string): CandidateOutputMessage {
  const marker = content.lastIndexOf(OUTPUT_BLOCK_MARKER);
  const businessConclusion = marker >= 0 ? content.slice(0, marker).trim() : '';
  let raw = (marker >= 0 ? content.slice(marker + OUTPUT_BLOCK_MARKER.length) : content).trim();
  if (raw.startsWith('```')) raw = raw.replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '');
  let value: unknown;
  try { value = JSON.parse(raw); } catch { return { businessConclusion: marker >= 0 ? businessConclusion : content }; }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return { businessConclusion: marker >= 0 ? businessConclusion : content };
  const outputs = (value as Record<string, unknown>).outputs;
  if (!outputs || typeof outputs !== 'object' || Array.isArray(outputs)) return { businessConclusion: marker >= 0 ? businessConclusion : content };
  const parsed: CandidateOutput[] = [];
  for (const [fieldKey, rawOutput] of Object.entries(outputs)) {
    if (!rawOutput || typeof rawOutput !== 'object' || Array.isArray(rawOutput)) return { businessConclusion: marker >= 0 ? businessConclusion : content };
    const output = rawOutput as Record<string, unknown>;
    const artifactType = output.artifact_type;
    const outputValue = artifactType === 'URL' ? output.uri : artifactType === 'FILE' ? output.path : undefined;
    if ((artifactType !== 'URL' && artifactType !== 'FILE') || typeof outputValue !== 'string' || !outputValue.trim()) return { businessConclusion: marker >= 0 ? businessConclusion : content };
    if (artifactType === 'URL') {
      try { if (!['http:', 'https:'].includes(new URL(outputValue).protocol)) return { businessConclusion: marker >= 0 ? businessConclusion : content }; } catch { return { businessConclusion: marker >= 0 ? businessConclusion : content }; }
    }
    if (artifactType === 'FILE' && (
      outputValue.startsWith('/')
      || outputValue.includes('\\')
      || outputValue.split('/').some(part => !part || part === '.' || part === '..')
    )) return { businessConclusion: marker >= 0 ? businessConclusion : content };
    parsed.push({ fieldKey, artifactType, value: outputValue.trim() });
  }
  return { businessConclusion, outputs: parsed.length ? parsed : undefined };
}

function CandidateOutputReply({ outputs, onPreviewFile }: {
  outputs: CandidateOutput[];
  onPreviewFile?: (output: CandidateOutput) => void;
}) {
  return <section className="conversation-candidate-outputs" aria-label="Agent 候选交付物"><header><b>执行 Agent 已提交 {outputs.length} 个候选交付物</b><small>此卡片由平台从 Agent 的结构化输出中解析生成，不是 Agent 发送的独立消息；文件预览仅限当前节点的授权范围。</small></header><div>{outputs.map(output => {
    return <article key={output.fieldKey}>{output.artifactType === 'URL' ? <Link size={15}/> : <FileText size={15}/>}<span><b>{output.fieldKey}</b><small>{output.artifactType === 'URL' ? 'URL 候选产物' : '文件候选产物'}</small><p>{output.artifactType === 'URL' ? output.value : output.value.split('/').at(-1)}</p></span>{output.artifactType === 'URL' ? <a href={output.value} target="_blank" rel="noopener noreferrer"><ExternalLink size={13}/>打开</a> : onPreviewFile ? <button type="button" onClick={() => onPreviewFile(output)}><PanelRightOpen size={13}/>预览</button> : null}</article>;
  })}</div></section>;
}

const PAUSE_INTERRUPTION_CONTENT = 'Tool call interrupted before completion. The conversation was paused.';

function isPauseInterruptionEvent(event: OpenHandsConversationEvent): boolean {
  return event.event_type === 'ERROR'
    && String(event.payload.source_type ?? '') === 'AgentErrorEvent'
    && String(event.payload.content ?? '') === PAUSE_INTERRUPTION_CONTENT;
}

function isConversationTerminalError(event: OpenHandsConversationEvent): boolean {
  return isOpenHandsConversationTerminalError(event);
}

function isAgentErrorEvent(event: OpenHandsConversationEvent): boolean {
  return event.event_type === 'ERROR'
    && (
      String(event.payload.event_name ?? '') === 'AgentErrorEvent'
      || String(event.payload.source_type ?? '') === 'AgentErrorEvent'
    );
}

function taskActionForAgentError(
  event: OpenHandsConversationEvent,
  taskActionsById: ReadonlyMap<string, OpenHandsConversationEvent>,
  taskActionsByToolCallId: ReadonlyMap<string, OpenHandsConversationEvent>,
): OpenHandsConversationEvent | undefined {
  if (!isAgentErrorEvent(event)) return undefined;
  for (const actionId of [event.payload.parent_id, event.payload.action_id]) {
    if (typeof actionId === 'string' && actionId) {
      const action = taskActionsById.get(actionId);
      if (action) return action;
    }
  }
  const toolCallId = event.payload.tool_call_id;
  return typeof toolCallId === 'string' && toolCallId
    ? taskActionsByToolCallId.get(toolCallId)
    : undefined;
}

function isProcessInterruptionEvent(event: OpenHandsConversationEvent): boolean {
  return isPauseInterruptionEvent(event) || isConversationTerminalError(event);
}

function itemsFor(event: OpenHandsConversationEvent, taskRetryError = false): Item[] {
  const content = typeof event.payload.content === 'string' ? event.payload.content : '';
  const thought = typeof event.payload.thought === 'string' ? event.payload.thought : '';
  const eventName = String(event.payload.event_name || event.event_type);
  if (event.event_type === 'MESSAGE') {
    const source = String(event.payload.source ?? '').toLowerCase();
    const isUser = source === 'user' || source === 'human';
    const displayContent = typeof event.payload.display_content === 'string'
      ? event.payload.display_content
      : isFlowWeaveMessageContext(content) ? '' : content;

    // V6 platform facts: system context with compact notification card
    if (isUser && event.payload.platform_facts && Array.isArray(event.payload.platform_facts)) {
      return [{ event, kind: 'platform-facts', title: '平台事实通知', content: displayContent }];
    }

    if (isUser && isFlowWeaveInternalProtocolMessage(content)) return [];
    // The Goal loop's own follow-up after a failed audit is loop control input,
    // not something the person typed: keep it inside the running turn.
    const goalFollowup = event.payload.goal_followup;
    if (isUser && goalFollowup) return [{ event, kind: 'goal', title: `目标未达成 · 第 ${goalFollowup.iteration} 轮追问`, content: goalFollowup.missing }];
    if (isUser) return [{ event, kind: 'user', title: '', content: displayContent }];
    if (isOpenHandsAgentReply(event)) return [{ event, kind: 'assistant', title: '', content }];
    if (isOpenHandsEmptyResponseRecovery(event)) return [];
    // A non-terminal agent MessageEvent is formal progress, not a reply. The
    // server marks the only assistant MessageEvent it has confirmed terminal.
    return content.trim() ? [{ event, kind: 'thought', title: eventName, content }] : [];
  }
  // THOUGHT is the native, non-terminal progress event. Render its safe
  // content as ordinary text, without exposing an implementation tool name.
  if (event.event_type === 'THOUGHT') {
    return [{ event, kind: 'thought', title: '', content: thought || content }];
  }
  if (event.event_type === 'CONDENSATION_REQUESTED') return [{ event, kind: 'condensation', title: '开始压缩上下文', content: '' }];
  if (event.event_type === 'CONDENSATION_COMPLETED') return [{ event, kind: 'condensation', title: '压缩完成', content: '' }];
  if (event.payload.goal_status) return [];
  if (event.event_type === 'SECURITY_ANALYSIS') return [{ event, kind: 'security', title: '安全分析', content: '' }];
  if (event.event_type === 'TOOL_CALL') return [{ event, kind: 'tool', title: eventName, content: thought || content }];
  // Its native observation only confirms that text was logged, so rendering it
  // as a generic tool result creates a redundant "Think · 已完成" row.
  if (event.event_type === 'TOOL_RESULT' && eventName === 'ThinkObservation') return [];
  if (event.event_type === 'TOOL_RESULT') return [{ event, kind: 'tool', title: eventName, content }];
  if (event.event_type === 'ERROR') {
    // A TaskAction validation/runtime failure is scoped to its native child
    // invocation. It does not end the parent Conversation, which may issue a
    // corrected TaskAction immediately afterwards.
    if (taskRetryError) {
      return [{ event, kind: 'thought', title: '', content: '子任务调用失败，Agent 正在重试。' }];
    }
    if (!isConversationTerminalError(event)) return [];
    return [{ event, kind: 'error', title: '本轮未能完成', content }];
  }
  if (event.event_type === 'COMPLETED') {
    // FinishAction.message is the formal user-facing delivery. Its top-level
    // commentary remains available in the event projection for diagnostics,
    // but is neither a tool step nor a second reply in the transcript.
    if (eventName !== 'FinishAction' || !content) return [];
    return [{ event, kind: 'assistant', title: '', content }];
  }
  // STATE is transport progress rather than conversation content. Other empty
  // protocol frames are similarly excluded from the product transcript.
  return content ? [{ event, kind: 'thought', title: eventName, content }] : [];
}

const userAncestorCache = new WeakMap<Map<string, OpenHandsConversationEvent>, Map<string, string | undefined>>();

function userAncestorId(
  event: OpenHandsConversationEvent,
  byId: Map<string, OpenHandsConversationEvent>,
): string | undefined {
  const cached = userAncestorCache.get(byId) ?? new Map<string, string | undefined>();
  userAncestorCache.set(byId, cached);
  if (cached.has(event.id)) return cached.get(event.id);
  const visited = new Set<string>();
  let owner: string | undefined;
  let current: OpenHandsConversationEvent | undefined = event;
  while (current && !visited.has(current.id)) {
    if (cached.has(current.id)) {
      owner = cached.get(current.id);
      break;
    }
    visited.add(current.id);
    const source = String(current.payload.source ?? '').toLowerCase();
    const content = typeof current.payload.content === 'string' ? current.payload.content : '';
    if (
      current.event_type === 'MESSAGE'
      && (source === 'user' || source === 'human')
      && !isFlowWeaveInternalProtocolMessage(content)
      // A Goal-loop follow-up is control input inside the running turn, not a boundary.
      && !current.payload.goal_followup
    ) {
      owner = current.id;
      break;
    }
    const parentId: string | null | undefined = current.payload.parent_id;
    current = parentId ? byId.get(parentId) : undefined;
  }
  for (const id of visited) cached.set(id, owner);
  return owner;
}

function itemUserAncestorId(
  event: OpenHandsConversationEvent,
  byId: Map<string, OpenHandsConversationEvent>,
  actionsById: Map<string, OpenHandsConversationEvent>,
  actionsByToolCallId: Map<string, OpenHandsConversationEvent>,
): string | undefined {
  const directOwner = userAncestorId(event, byId);
  if (directOwner) return directOwner;
  const actionId = event.payload.action_id;
  const toolCallId = event.payload.tool_call_id;
  const action = (typeof actionId === 'string' ? actionsById.get(actionId) : undefined)
    ?? (typeof toolCallId === 'string' ? actionsByToolCallId.get(toolCallId) : undefined);
  return action ? userAncestorId(action, byId) : undefined;
}

function unresolvedParentId(
  event: OpenHandsConversationEvent,
  byId: Map<string, OpenHandsConversationEvent>,
): string | undefined {
  const visited = new Set<string>();
  let current: OpenHandsConversationEvent | undefined = event;
  while (current && !visited.has(current.id)) {
    visited.add(current.id);
    const parentId = current.payload.parent_id;
    if (!parentId || parentId === '__root__') return undefined;
    const parent = byId.get(parentId);
    if (!parent) return parentId;
    current = parent;
  }
  return undefined;
}

function orphanTurnKey(
  event: OpenHandsConversationEvent,
  byId: Map<string, OpenHandsConversationEvent>,
  actionsById: Map<string, OpenHandsConversationEvent>,
  actionsByToolCallId: Map<string, OpenHandsConversationEvent>,
): string {
  const directParent = unresolvedParentId(event, byId);
  if (directParent) return `missing-parent:${directParent}`;
  const actionId = event.payload.action_id;
  const toolCallId = event.payload.tool_call_id;
  const action = (typeof actionId === 'string' ? actionsById.get(actionId) : undefined)
    ?? (typeof toolCallId === 'string' ? actionsByToolCallId.get(toolCallId) : undefined);
  const actionParent = action ? unresolvedParentId(action, byId) : undefined;
  return actionParent ? `missing-parent:${actionParent}` : `orphan:${event.id}`;
}

function isHistoricalAutoTitleError(
  event: OpenHandsConversationEvent,
  events: OpenHandsConversationEvent[],
): boolean {
  if (event.event_type !== 'ERROR' || event.payload.error_code !== 'NotFoundError') return false;
  // OpenHands 1.42 emitted this exact auxiliary title-generation failure as a
  // generic ConversationErrorEvent. It is only safe to suppress when a normal
  // assistant response is already present; other 404s remain visible.
  const detail = String(event.payload.content ?? '');
  const isKnownTitleProtocolFailure = detail.includes('litellm.NotFoundError')
    && detail.includes('OpenAIException')
    && detail.includes('Error code: 404');
  if (isKnownTitleProtocolFailure) {
    return events.some(candidate => {
      const assistantMessage = isOpenHandsAgentReply(candidate);
      const finishResponse = candidate.event_type === 'COMPLETED'
        && candidate.payload.event_name === 'FinishAction';
      return (assistantMessage || finishResponse) && Boolean(candidate.payload.content);
    });
  }
  const byId = new Map(events.map(candidate => [candidate.id, candidate]));
  const root = userAncestorId(event, byId);
  if (!root) return false;
  return events.some(candidate => {
    return isOpenHandsAgentReply(candidate)
      && userAncestorId(candidate, byId) === root;
  });
}

function turnsFor(events: OpenHandsConversationEvent[]): Turn[] {
  const turns: Turn[] = [];
  const turnsByUserId = new Map<string, { turn: Turn; messageIndex: number }>();
  const orphanTurnsByKey = new Map<string, Turn>();
  const ordered = orderOpenHandsConversationEvents(events);
  const byId = new Map(ordered.map(event => [event.id, event]));
  const actionEvents = ordered.filter(event => event.event_type === 'TOOL_CALL');
  const actionsById = new Map(actionEvents.flatMap(event => typeof event.payload.action_id === 'string' ? [[event.payload.action_id, event] as const] : []));
  const actionsByToolCallId = new Map(actionEvents.flatMap(event => typeof event.payload.tool_call_id === 'string' ? [[event.payload.tool_call_id, event] as const] : []));
  const taskActionsById = new Map<string, OpenHandsConversationEvent>();
  const taskActionsByToolCallId = new Map<string, OpenHandsConversationEvent>();
  for (const event of actionEvents) {
    if (String(event.payload.event_name ?? '') !== 'TaskAction') continue;
    taskActionsById.set(event.id, event);
    if (typeof event.payload.action_id === 'string' && event.payload.action_id) {
      taskActionsById.set(event.payload.action_id, event);
    }
    if (typeof event.payload.tool_call_id === 'string' && event.payload.tool_call_id) {
      taskActionsByToolCallId.set(event.payload.tool_call_id, event);
    }
  }
  for (const event of ordered) {
    if (isHistoricalAutoTitleError(event, ordered)) continue;
    if (isProcessInterruptionEvent(event)) {
      const ownerUserId = itemUserAncestorId(event, byId, actionsById, actionsByToolCallId);
      const processSegment = ownerUserId ? turnsByUserId.get(ownerUserId)?.turn.processSegments.at(-1) : undefined;
      if (processSegment) processSegment.interruptedBy = event;
    }
    const taskRetryError = Boolean(
      taskActionForAgentError(event, taskActionsById, taskActionsByToolCallId),
    );
    for (const item of itemsFor(event, taskRetryError)) {
      // Platform fact notifications are user-source messages with their own card,
      // but they still open the turn that owns the coordinator's following process.
      if (item.kind === 'user' || item.kind === 'platform-facts') {
        const renderKey = typeof item.event.payload._flowweave_render_key === 'string'
          ? item.event.payload._flowweave_render_key
          : item.event.id;
        const turn: Turn = {
          id: item.event.id,
          renderKey,
          user: item,
          processSegments: [{ items: [], messageIndex: 0, startedBy: item }],
          activity: [],
        };
        turns.push(turn);
        turnsByUserId.set(item.event.id, { turn, messageIndex: 0 });
        continue;
      }

      // Event windows can be incrementally refreshed or arrive out of order.
      // Associate every row with its formal user ancestor instead of the last
      // event rendered, so a late process event cannot move under an older turn.
      const ownerUserId = itemUserAncestorId(item.event, byId, actionsById, actionsByToolCallId);
      const owner = ownerUserId ? turnsByUserId.get(ownerUserId) : undefined;
      const unresolvedKey = owner ? owner.turn.renderKey : orphanTurnKey(item.event, byId, actionsById, actionsByToolCallId);
      const turn = owner?.turn ?? orphanTurnsByKey.get(unresolvedKey) ?? (() => {
        const orphan: Turn = {
          id: item.event.id,
          renderKey: unresolvedKey,
          processSegments: [{ items: [], messageIndex: 0, startedBy: item }],
          activity: [],
        };
        turns.push(orphan);
        orphanTurnsByKey.set(unresolvedKey, orphan);
        return orphan;
      })();
      const currentSegment = turn.processSegments.at(-1);
      if (currentSegment?.interruptedBy && item.kind !== 'assistant' && item.kind !== 'error') {
        turn.processSegments.push({ items: [], messageIndex: owner?.messageIndex ?? 0, startedBy: item });
      }
      if (item.kind === 'assistant') {
        (turn.replies ??= []).push(item);
        turn.assistant = item;
      } else {
        turn.activity.push(item);
        turn.processSegments.at(-1)?.items.push(item);
      }
    }
  }
  // Event windows may merge REST recovery with live frames in arrival order.
  // Keep each event attached to its user ancestor above, then order complete
  // user turns by their message time so a late frame cannot move an older send
  // beneath a newer one.
  return turns
    .map((turn, index) => ({ turn, index, timestamp: eventTime(turn.user) }))
    .sort((left, right) => {
      if (left.timestamp === undefined || right.timestamp === undefined || left.timestamp === right.timestamp) {
        return left.index - right.index;
      }
      return left.timestamp - right.timestamp;
    })
    .map(({ turn }) => turn);
}

/**
 * A Goal turn is one process. Its rounds are not separate blocks: every earlier
 * round's reply and each Judge follow-up are events inside that process, in the
 * order they happened, and only the last reply stays outside as the turn's reply.
 * `rounds` lists where each round starts, for navigation.
 */
interface GoalTurn {
  /** Process items with earlier replies and follow-ups folded in, in order. */
  process: Item[];
  /** The reply shown outside the process, once the loop has really ended. */
  finalReply?: Item;
  /** Start of each round: the first one is the typed goal, then each follow-up. */
  roundStarts: Array<{ eventId: string; label: string }>;
  /** Seconds each round took, keyed by the event that opened it (goal message or follow-up). */
  roundSeconds: Map<string, number>;
}

/**
 * How long each round of a Goal took, keyed by the event that opens it (the typed goal,
 * then each Judge follow-up). A round ends at the reply that closes it, or where the
 * next round opens when it was cut short; the last one ends at `lastEnd`.
 */
export function goalRoundDurations(
  opens: Array<{ id: string; at: number | undefined }>,
  closes: number[],
  lastEnd?: number,
): Map<string, number> {
  const seconds = new Map<string, number>();
  opens.forEach((open, index) => {
    if (open.at === undefined) return;
    const next = opens[index + 1]?.at;
    const closing = closes.filter(time => time >= open.at! && (next === undefined || time <= next)).at(-1);
    const end = closing ?? next ?? lastEnd;
    if (end !== undefined && end >= open.at) seconds.set(open.id, (end - open.at) / 1000);
  });
  return seconds;
}

function goalTurn(turn: Turn, hasAudit: boolean, goalActive: boolean): GoalTurn | undefined {
  const followups = turn.activity.filter(item => item.event.payload.goal_followup);
  if (!followups.length && !hasAudit) return undefined;
  const replies = turn.replies ?? [];
  // While the loop goes on no reply is final, including the latest one.
  const finalReply = goalActive ? undefined : replies.at(-1);

  // A round runs from the event that opens it (the typed goal, then each follow-up)
  // to the reply that closes it, or to the next opening when it was cut short.
  const opens = [
    ...(turn.user ? [{ id: turn.user.event.id, label: '第 1 轮', at: eventTime(turn.user) }] : []),
    ...followups.map((item, index) => ({ id: item.event.id, label: `第 ${index + 2} 轮`, at: eventTime(item) })),
  ];
  const closes = replies.map(reply => eventTime(reply)).filter((time): time is number => time !== undefined);
  const roundSeconds = goalRoundDurations(opens, closes, finalReply ? eventTime(finalReply) : undefined);

  // Each divider reports how long the round it opens took, so per-round time survives
  // although the goal is shown as one process with a single total.
  const stamped = (item: Item): Item => {
    // A divider opens round N+1, so it reports the round that just ended: the one opened before it.
    const position = opens.findIndex(open => open.id === item.event.id);
    const seconds = position > 0 ? roundSeconds.get(opens[position - 1].id) : undefined;
    return seconds === undefined ? item : { ...item, event: { ...item.event, payload: { ...item.event.payload, _flowweave_round_seconds: seconds } } };
  };
  const folded = new Set<Item>([...followups, ...replies.filter(reply => reply !== finalReply)]);
  const process = [
    ...turn.activity.filter(item => item.kind !== 'error' && !folded.has(item)),
    ...folded,
  ]
    .map((item, index) => ({ item, index, time: eventTime(item) }))
    .sort((left, right) => (left.time === undefined || right.time === undefined || left.time === right.time) ? left.index - right.index : left.time - right.time)
    .map(({ item }) => item.event.payload.goal_followup
      ? stamped(item)
      : item.event.event_type === 'MESSAGE' ? { ...item, kind: 'thought' as const } : item);
  return { process, finalReply, roundStarts: opens.map(({ id, label }) => ({ eventId: id, label })), roundSeconds };
}

function turnEventIndex(events: OpenHandsConversationEvent[]) {
  const byId = new Map(events.map(event => [event.id, event]));
  const eventsByUser = new Map<string, OpenHandsConversationEvent[]>();
  const goalAuditUsers = new Set<string>();
  for (const event of events) {
    const owner = userAncestorId(event, byId);
    if (!owner) continue;
    const owned = eventsByUser.get(owner);
    if (owned) owned.push(event);
    else eventsByUser.set(owner, [event]);
    if (event.payload.goal_status?.verdict) goalAuditUsers.add(owner);
  }
  return { eventsByUser, goalAuditUsers };
}

function fileChangesForTurn(index: ReturnType<typeof turnEventIndex>, turn: Turn): WorkspaceFileChange[] {
  const ownedEvents = turn.user && index.eventsByUser.get(turn.user.event.id);
  return workspaceFileChanges(ownedEvents || turn.activity.map(item => item.event));
}

function detailText(value: unknown): string {
  return typeof value === 'string' ? value.trim().slice(0, 500) : '';
}

function detailContent(value: unknown): string {
  return typeof value === 'string' ? value.trim().slice(0, 12_000) : '';
}

interface FileLineRange { start: number; end: number; }

function fileLineRange(details: Record<string, unknown>, resultDetails: Record<string, unknown>): FileLineRange | undefined {
  const viewRange = details.view_range ?? resultDetails.view_range;
  if (Array.isArray(viewRange) && viewRange.length === 2 && viewRange.every(value => typeof value === 'number' && Number.isInteger(value) && value > 0)) {
    const [start, end] = viewRange;
    return { start, end };
  }
  const insertLine = details.insert_line ?? resultDetails.insert_line;
  return typeof insertLine === 'number' && Number.isInteger(insertLine) && insertLine > 0
    ? { start: insertLine, end: insertLine }
    : undefined;
}

function fileLineLocation(details: Record<string, unknown>, resultDetails: Record<string, unknown>): string | undefined {
  const range = fileLineRange(details, resultDetails);
  return range ? range.start === range.end ? `第 ${range.start} 行` : `第 ${range.start}–${range.end} 行` : undefined;
}

function fileLocationLabel(path: string, range: FileLineRange): string {
  const filename = path.split('/').filter(Boolean).at(-1) || path;
  return `${filename}:${range.start}${range.end === range.start ? '' : `-${range.end}`}`;
}

function eventContentSignature(event: OpenHandsConversationEvent): string {
  const { content, thought, summary, event_name: eventName, tool_name: toolName, details, runtime_skill: runtimeSkill, runtime_task: runtimeTask } = event.payload;
  return JSON.stringify({ content, thought, summary, eventName, toolName, details, runtimeSkill, runtimeTask });
}

function workspacePath(value: string, workspaceRoot?: string | null): string {
  return workspaceRelativePath(value, workspaceRoot);
}

function workspaceRelativeText(value: string, workspaceRoot?: string | null): string {
  if (!workspaceRoot) return value;
  const containerPrefix = '/runtime/workspace/project/';
  const normalizedRoot = workspaceRoot.replaceAll('\\', '/');
  const relativeRoot = normalizedRoot.startsWith(containerPrefix) ? normalizedRoot.slice(containerPrefix.length) : normalizedRoot.replace(/^\/+/, '');
  const absoluteRoot = normalizedRoot.replace(/\/+$/, '');
  const prefixes = [absoluteRoot, containerPrefix + relativeRoot, '/' + relativeRoot]
    .filter(Boolean)
    .sort((left, right) => right.length - left.length);
  return prefixes.reduce((text, prefix) => text.split(prefix).join('.'), value);
}

function compactCommand(value: string, workspaceRoot?: string | null): string {
  const compact = workspaceRelativeText(value, workspaceRoot).replace(/\s+/g, ' ').trim();
  return compact.length > 110 ? `${compact.slice(0, 107)}...` : compact;
}

function messageSummary(value: string): string {
  const compact = value.replace(/\s+/g, ' ').trim();
  if (!compact) return '空消息';
  return compact.length > 72 ? `${compact.slice(0, 69)}...` : compact;
}

function groupedActivities(items: Item[]): ActivityEntry[] {
  const entries: ActivityEntry[] = [];
  const actionsById = new Map<string, ActivityEntry>();
  const actionsByToolCall = new Map<string, ActivityEntry>();
  const condensationRequests = new Map<string, ActivityEntry>();
  for (const item of items) {
    if (item.kind === 'condensation' && item.event.event_type === 'CONDENSATION_REQUESTED') {
      condensationRequests.set(item.event.id, { id: item.event.id, item, action: item, results: [] });
      continue;
    }
    if (item.kind !== 'tool' || item.event.event_type !== 'TOOL_CALL') continue;
    const entry = { id: item.event.id, item, action: item, results: [] } satisfies ActivityEntry;
    actionsById.set(item.event.id, entry);
    const toolCallId = detailText(item.event.payload.tool_call_id);
    if (toolCallId) actionsByToolCall.set(toolCallId, entry);
  }
  const emitted = new Set<ActivityEntry>();
  for (const item of items) {
    if (item.kind === 'condensation') {
      if (item.event.event_type === 'CONDENSATION_REQUESTED') {
        const entry = condensationRequests.get(item.event.id)!;
        if (!emitted.has(entry)) { entries.push(entry); emitted.add(entry); }
        continue;
      }
      const requestId = detailText(item.event.payload.condensation_request_event_id) || detailText(item.event.payload.parent_id);
      const entry = requestId ? condensationRequests.get(requestId) : undefined;
      if (entry) {
        entry.results.push(item);
        if (!emitted.has(entry)) { entries.push(entry); emitted.add(entry); }
      } else entries.push({ id: item.event.id, item, results: [item] });
      continue;
    }
    if (item.kind === 'tool' && item.event.event_type === 'TOOL_CALL') {
      const entry = actionsById.get(item.event.id)!;
      if (!emitted.has(entry)) { entries.push(entry); emitted.add(entry); }
      continue;
    }
    if (item.kind === 'tool' && item.event.event_type === 'TOOL_RESULT') {
      const actionId = detailText(item.event.payload.action_id);
      const toolCallId = detailText(item.event.payload.tool_call_id);
      const entry = (actionId ? actionsById.get(actionId) : undefined)
        ?? (toolCallId ? actionsByToolCall.get(toolCallId) : undefined);
      if (entry) {
        entry.results.push(item);
        if (!emitted.has(entry)) { entries.push(entry); emitted.add(entry); }
        continue;
      }
    }
    entries.push({ id: item.event.id, item, results: item.event.event_type === 'TOOL_RESULT' ? [item] : [] });
  }
  return entries;
}

function progressText(item: Item): string {
  return item.content.trim().slice(0, 2_000);
}

function isSameVisibleProgressText(left: string, right: string): boolean {
  const normalize = (text: string) => text.normalize('NFC').trim().replace(/\s+/gu, ' ');
  const normalizedLeft = normalize(left);
  return Boolean(normalizedLeft) && normalizedLeft === normalize(right);
}

function isNativeOperation(entry: ActivityEntry): boolean {
  return ['TerminalAction', 'FileEditorAction'].includes(String(entry.action?.event.payload.event_name ?? ''));
}

function entryHasProgress(entry: ActivityEntry): boolean {
  return entry.item.kind === 'thought' || Boolean(isNativeOperation(entry) && progressText(entry.action!));
}

function actionBelongsToProgress(entry: ActivityEntry, progress: Item, ownedEventIds: ReadonlySet<string>): boolean {
  const action = entry.action;
  if (!action || !isNativeOperation(entry)) return false;
  if (action.event.id === progress.event.id) return true;

  const progressResponseId = detailText(progress.event.payload.llm_response_id);
  const actionResponseId = detailText(action.event.payload.llm_response_id);
  if (progressResponseId && actionResponseId) return progressResponseId === actionResponseId;
  return ownedEventIds.has(detailText(action.event.payload.parent_id));
}

function activityRows(entries: ActivityEntry[]): ActivityRow[] {
  // ThinkObservation is intentionally excluded from the transcript. In an
  // OpenHands event tree it can still sit between ThinkAction and the next
  // tool action, with a fresh llm_response_id. Compare adjacent *visible*
  // entries as well, so that protocol-only frames cannot defeat the exact
  // duplicate-text safeguard.
  const visibleEntries = entries.map((entry, index) => {
    const previous = entries[index - 1];
    const actionText = entry.action?.content ?? '';
    const isRepeatedPreamble = previous?.item.kind === 'thought'
      && entry.action?.kind === 'tool'
      && isSameVisibleProgressText(progressText(previous.item), actionText);
    return isRepeatedPreamble ? { ...entry, hideThought: true } : entry;
  });
  const rows: ActivityRow[] = [];
  for (let index = 0; index < visibleEntries.length;) {
    const entry = visibleEntries[index];
    if (!entryHasProgress(entry)) {
      rows.push({ kind: 'entry', entry });
      index += 1;
      continue;
    }

    const progress = entry.item;
    const grouped: ActivityEntry[] = [];
    const ownedEventIds = new Set([progress.event.id]);
    let cursor = entry.item.kind === 'thought' ? index + 1 : index;
    while (cursor < visibleEntries.length) {
      const candidate = visibleEntries[cursor];
      if (candidate.item.kind === 'thought' || !actionBelongsToProgress(candidate, progress, ownedEventIds)) break;
      grouped.push(candidate);
      ownedEventIds.add(candidate.action!.event.id);
      for (const result of candidate.results) ownedEventIds.add(result.event.id);
      cursor += 1;
    }
    if (!grouped.length) {
      rows.push({ kind: 'entry', entry });
      index += 1;
      continue;
    }
    rows.push({
      kind: 'progress-group',
      group: { id: progress.event.id, progress, entries: grouped },
    });
    index = cursor;
  }
  return rows;
}

interface ActivityPresentation {
  title: string;
  status: string;
  thought?: string;
  command?: string;
  path?: string;
  sourcePath?: string;
  sourceRange?: FileLineRange;
  operation?: string;
  fileOperation?: FileOperationKind;
  fileKind?: FileKind;
  exitCode?: string;
  actionDetails?: Record<string, unknown>;
  resultDetails?: Record<string, unknown>;
  resultTimestamp?: string;
}

type ToolVisualKind = 'terminal' | 'file' | 'task-tracker' | 'skill' | 'browser' | 'mcp' | 'subagent' | 'workflow' | 'generic';
type FileOperationKind = 'read' | 'create' | 'edit' | 'undo' | 'generic';
type FileKind = 'code' | 'config' | 'data' | 'markdown' | 'text' | 'generic';

function fileOperationKind(command: string): FileOperationKind {
  if (command === 'view') return 'read';
  if (command === 'create' || command === 'write') return 'create';
  if (command === 'undo_edit') return 'undo';
  if (command === 'str_replace' || command === 'insert' || command === 'append') return 'edit';
  return 'generic';
}

function fileKindForPath(path?: string): FileKind {
  const fileName = path?.replaceAll('\\', '/').split('/').at(-1)?.toLowerCase() ?? '';
  if (/^(\.env|\.gitignore|\.dockerignore|\.npmrc|\.editorconfig)(\..*)?$/.test(fileName)
    || /\.(properties|ini|toml|conf|cfg)$/.test(fileName)) return 'config';
  if (/\.(json|jsonc|yaml|yml|xml|csv)$/.test(fileName)) return 'data';
  if (/\.(md|mdx|rst)$/.test(fileName)) return 'markdown';
  if (/\.(txt|log)$/.test(fileName)) return 'text';
  if (/\.(c|cc|cpp|cxx|cs|go|h|java|js|jsx|kt|php|py|rb|rs|sh|sql|swift|ts|tsx|vue|svelte|bash|zsh)$/.test(fileName)) return 'code';
  return 'generic';
}

function fileToolIcon(presentation: ActivityPresentation) {
  if (presentation.fileOperation === 'create') return FilePlus2;
  if (presentation.fileOperation === 'edit' || presentation.fileOperation === 'undo') return FilePenLine;
  if (presentation.fileKind === 'code') return FileCode2;
  if (presentation.fileKind === 'config') return FileCog;
  if (presentation.fileKind === 'data') return FileJson;
  if (presentation.fileKind === 'markdown') return FileType2;
  if (presentation.fileOperation === 'read') return Search;
  return FileText;
}

// OpenHands exposes MCP tools as "<server>_<tool>" (for example
// "localCode_get_outline"); "mcp_", "server.tool", "server__tool" and
// "server:tool" are accepted too. A server name that itself contains "_" is
// shortened to its first segment because the event carries no separate field.
function mcpServerLabel(toolName?: string): string | undefined {
  const raw = toolName?.trim().replace(/^mcp[_:]+/i, '');
  if (!raw) return undefined;
  const server = /^([^._:]+?)(?:__|[._:]|_)(?=.)/.exec(raw)?.[1];
  return server || undefined;
}

function toolVisualPresentation(eventName: string, toolName?: string): ToolVisualKind {
  const normalizedEventName = eventName.toLowerCase();
  const normalizedToolName = toolName?.toLowerCase() ?? '';
  if (normalizedEventName.includes('terminal')) return 'terminal';
  if (normalizedEventName.includes('fileeditor')) return 'file';
  if (normalizedEventName.includes('tasktracker')) return 'task-tracker';
  if (normalizedEventName.includes('invokeskill')) return 'skill';
  if (normalizedEventName.includes('browser')) return 'browser';
  if (normalizedEventName.includes('mcp') || normalizedToolName.startsWith('mcp_')) return 'mcp';
  if (normalizedEventName.includes('workflow') || normalizedToolName === 'workflow') return 'workflow';
  if (normalizedEventName === 'taskaction' || normalizedEventName === 'taskobservation') return 'subagent';
  return 'generic';
}

function activityPresentation(entry: ActivityEntry, active: boolean, workspaceRoot?: string | null, paused = false, parentFailed = false): ActivityPresentation {
  const item = entry.action ?? entry.item;
  if (item.kind === 'condensation') return { title: entry.results.some(result => result.event.event_type === 'CONDENSATION_COMPLETED') || item.event.event_type === 'CONDENSATION_COMPLETED' ? '压缩完成' : '开始压缩上下文', status: '' };
  if (item.kind === 'security') return { title: '安全分析已记录', status: 'OpenHands 原生安全事件' };
  if (item.kind === 'thought') {
    return {
      title: active ? '正在分析' : '分析',
      status: active ? '分析中' : '已完成',
      thought: item.content.slice(0, 2_000) || undefined,
    };
  }
  if (item.kind === 'error') return { title: '执行遇到问题', status: '失败' };
  const details = item.event.payload.details ?? {};
  const result = entry.results.at(-1);
  const resultDetails = result?.event.payload.details ?? {};
  const eventName = String(item.event.payload.event_name ?? '');
  const resultName = String(result?.event.payload.event_name ?? '');
  const path = detailText(details.path) || detailText(resultDetails.path) || detailText(details.file_path) || detailText(details.filename);
  const command = detailContent(details.command) || detailContent(resultDetails.command);
  const completed = entry.results.length > 0 || item.event.event_type === 'TOOL_RESULT';
  const failed = Boolean(resultDetails.is_error) || (typeof resultDetails.exit_code === 'number' && resultDetails.exit_code !== 0);
  const thought = entry.action?.content ? entry.action.content.slice(0, 2_000) : undefined;
  const summary = detailText(entry.action?.event.payload.summary);
  const actionTitle = (fallback: string) => summary || fallback;
  const exitCode = typeof resultDetails.exit_code === 'number' ? String(resultDetails.exit_code) : undefined;
  if (parentFailed && !completed && eventName !== 'TaskAction') return {
    title: command ? `结果未返回 ${compactCommand(command, workspaceRoot)}` : `${actionTitle('工具调用')} · 结果未返回`,
    status: '主会话异常结束，结果未返回',
    command: workspaceRelativeText(command, workspaceRoot) || undefined, thought, actionDetails: details, resultDetails,
  };
  if (eventName === 'TerminalAction' || eventName === 'TerminalObservation' || resultName === 'TerminalObservation') {
    const verb = failed ? '运行失败' : completed ? '已运行' : '正在运行';
    return {
      title: command ? `${verb} ${compactCommand(command, workspaceRoot)}` : actionTitle(completed ? '命令已执行' : '正在运行命令'),
      status: failed ? '终端 · 失败' : completed ? '终端 · 已完成' : '终端',
      command: workspaceRelativeText(command, workspaceRoot), thought, exitCode, actionDetails: details, resultDetails,
    };
  }
  if (eventName === 'FileEditorAction' || eventName === 'FileEditorObservation' || resultName === 'FileEditorObservation') {
    const operation = command.toLowerCase();
    const fileOperation = fileOperationKind(operation);
    const fileKind = fileKindForPath(path);
    const verb = operation === 'view' ? (failed ? '读取失败' : completed ? '已读取' : '正在读取')
      : ['create', 'write'].includes(operation) ? (failed ? '创建失败' : completed ? '已创建' : '正在创建')
        : operation === 'undo_edit' ? (failed ? '撤销失败' : completed ? '已撤销编辑' : '正在撤销编辑')
          : ['str_replace', 'insert', 'append'].includes(operation) ? (failed ? '编辑失败' : completed ? '已编辑' : '正在编辑')
            : failed ? '文件操作失败' : completed ? '已完成文件操作' : '正在处理文件';
    const displayPath = path ? workspacePath(path, workspaceRoot) : '';
    const sourceRange = fileLineRange(details, resultDetails);
    const lineLocation = fileLineLocation(details, resultDetails);
    return {
      title: displayPath ? `${verb} ${displayPath}${lineLocation ? ` · ${lineLocation}` : ''}` : actionTitle(verb),
      status: failed ? '文件编辑器 · 失败' : completed ? '文件编辑器 · 已完成' : '文件编辑器',
      path: displayPath || undefined, sourcePath: path || undefined, sourceRange,
      operation: workspaceRelativeText(command, workspaceRoot) || undefined, fileOperation, fileKind, thought, actionDetails: details, resultDetails,
    };
  }
  if (eventName === 'TaskTrackerAction') {
    return {
      title: completed ? (command === 'plan' ? '任务列表已更新' : '任务列表已读取') : actionTitle(command === 'plan' ? '正在更新任务列表' : '正在查看任务列表'),
      status: completed ? '任务跟踪 · 已完成' : '任务跟踪', thought, actionDetails: details, resultDetails, resultTimestamp: typeof result?.event.payload.timestamp === 'string' ? result.event.payload.timestamp : typeof item.event.payload.timestamp === 'string' ? item.event.payload.timestamp : undefined,
    };
  }
  if (eventName === 'TaskTrackerObservation') {
    return {
      title: command === 'plan' ? '任务列表已更新' : '任务列表已读取',
      status: completed ? '任务跟踪 · 已完成' : '任务跟踪', resultTimestamp: typeof item.event.payload.timestamp === 'string' ? item.event.payload.timestamp : undefined,
    };
  }
  if (eventName === 'InvokeSkillAction') return { title: completed ? `${actionTitle('技能调用')} · 已完成` : actionTitle('正在使用已启用技能'), status: completed ? '技能 · 已完成' : '技能', thought, actionDetails: details, resultDetails };
  if (eventName === 'InvokeSkillObservation') return { title: '技能调用已完成', status: completed ? '已完成' : '处理中' };
  if (eventName.includes('Browser')) return { title: completed ? `${actionTitle('浏览器操作')} · 已完成` : actionTitle('正在操作浏览器'), status: completed ? '浏览器 · 已完成' : '浏览器', thought, actionDetails: details, resultDetails };
  if (eventName.includes('MCP')) return { title: completed ? `${actionTitle('MCP 工具调用')} · 已完成` : actionTitle('正在调用 MCP 工具'), status: completed ? 'MCP · 已完成' : 'MCP', thought, actionDetails: details, resultDetails };
  if (eventName.includes('Workflow')) return { title: completed ? `${actionTitle('工作流')} · 已完成` : actionTitle('正在执行工作流'), status: completed ? '工作流 · 已完成' : '工作流', thought, actionDetails: details, resultDetails };
  if (eventName === 'TaskAction') {
    const runtimeTask = item.event.payload.runtime_task;
    const agentType = typeof runtimeTask?.subagent_type === 'string' && runtimeTask.subagent_type.trim()
      ? runtimeTask.subagent_type.trim()
      : 'general-purpose';
    const description = typeof runtimeTask?.description === 'string' ? runtimeTask.description.trim() : '';
    const label = description || actionTitle(`子智能体 ${agentType}`);
    const interrupted = paused && !completed;
    const unavailable = parentFailed && !completed;
    return {
      title: completed ? `子智能体 ${agentType} · ${label} · 已完成` : interrupted ? `子智能体 ${agentType} · ${label} · 已暂停` : unavailable ? `子智能体 ${agentType} · ${label} · 主会话异常结束` : `子智能体 ${agentType} · ${label}`,
      status: completed ? '子智能体 · 已完成' : interrupted ? '子智能体 · 已暂停，结果未返回' : unavailable ? '子智能体 · 主会话异常结束，结果未返回' : '子智能体 · 运行中',
      thought, actionDetails: details, resultDetails,
    };
  }
  if (eventName === 'TaskObservation') return { title: '子任务已完成', status: completed ? '已完成' : '处理中' };
  const toolName = eventName.replace(/(?:Action|Observation)$/, '') || '工具';
  return {
    title: completed ? `${actionTitle(toolName)} · 已完成` : actionTitle(`正在使用 ${toolName}`),
    status: completed ? '工具 · 已完成' : '工具',
    thought, actionDetails: details, resultDetails,
  };
}

function displayDetails(details: Record<string, unknown>, workspaceRoot?: string | null): string {
  const visible = Object.fromEntries(Object.entries(details).filter(([key]) => !['content', 'old_content', 'new_content'].includes(key)));
  return Object.keys(visible).length ? workspaceRelativeText(JSON.stringify(visible, null, 2), workspaceRoot).slice(0, 12_000) : '';
}

function ToolDetailPanel({ presentation, eventName, toolName, toolVisual, results, reveal = false, workspaceRoot, onOpenSourceLocation }: {
  presentation: ActivityPresentation;
  eventName: string;
  toolName?: string;
  toolVisual: ToolVisualKind;
  results: Item[];
  reveal?: boolean;
  workspaceRoot?: string | null;
  onOpenSourceLocation?: (path: string, line: number) => void;
}) {
  const details = presentation.actionDetails ?? {};
  const resultDetails = presentation.resultDetails ?? {};
  const isTerminal = toolVisual === 'terminal';
  const isFile = toolVisual === 'file';
  const isTaskTracker = toolVisual === 'task-tracker';
  const hasResultOutput = results.some(result => typeof result.content === 'string' && result.content.trim().length > 0);
  const hasDetail = Boolean(
    isTaskTracker || presentation.command || hasResultOutput || presentation.exitCode
    || Object.keys(details).length || Object.keys(resultDetails).length,
  );
  if (!hasDetail) return null;
  return <div className="conversation-tool-detail-panel"><ToolDetailContent
    details={details}
    resultDetails={resultDetails}
    results={results}
    presentation={presentation}
    isTerminal={isTerminal}
    isFile={isFile}
    isTaskTracker={isTaskTracker}
    eventName={eventName}
    toolName={toolName}
    reveal={reveal}
    workspaceRoot={workspaceRoot}
    onOpenSourceLocation={onOpenSourceLocation}
  /></div>;
}

function ToolDetailContent({ details, resultDetails, results, presentation, isTerminal, isFile, isTaskTracker, eventName, toolName, reveal = false, workspaceRoot, onOpenSourceLocation }: {
  details: Record<string, unknown>;
  resultDetails: Record<string, unknown>;
  results: Item[];
  presentation: ActivityPresentation;
  isTerminal: boolean;
  isFile: boolean;
  isTaskTracker: boolean;
  eventName: string;
  toolName?: string;
  reveal?: boolean;
  workspaceRoot?: string | null;
  onOpenSourceLocation?: (path: string, line: number) => void;
}) {
  const taskSnapshot = isTaskTracker ? taskListSnapshot(details, resultDetails, presentation.resultTimestamp) : undefined;
  const structured = displayDetails(details, workspaceRoot);
  const structuredResult = displayDetails(resultDetails, workspaceRoot);
  const fileText = detailContent(details.file_text);
  const oldText = detailContent(details.old_str);
  const newText = detailContent(details.new_str);
  const output = workspaceRelativeText(results.map(result => detailContent(result.content)).filter(Boolean).join('\n\n').slice(0, 12_000), workspaceRoot);
  return <>
      <b>{isTaskTracker ? '任务列表' : isTerminal ? 'Shell' : isFile ? '文件操作' : '工具调用'}</b>
      <dl className="conversation-tool-provenance">
        <dt>事件类型</dt><dd>{eventName || '未知事件'}</dd>
        {toolName && <><dt>工具名</dt><dd>{toolName}</dd></>}
      </dl>
      {taskSnapshot && <>
        <div className="conversation-task-list-summary">
          <span>{taskSnapshot.command === 'plan' ? '已更新的计划' : '当前计划快照'}</span>
          <small>{`${taskSnapshot.items.filter(item => item.status === 'done').length} / ${taskSnapshot.items.length} 已完成`}</small>
        </div>
        <TaskListItems items={taskSnapshot.items} source={taskSnapshot.timestamp ? `OpenHands 原生任务事件 · ${formatMessageTime(taskSnapshot.timestamp)}` : 'OpenHands 原生任务事件'}/>
      </>}
      {isTerminal && presentation.command && <pre><code><ConversationTextReveal reveal={reveal}>{`$ ${presentation.command}`}</ConversationTextReveal></code></pre>}
      {isFile && <dl>
        {presentation.operation && <><dt>操作</dt><dd><ConversationTextReveal reveal={reveal}>{presentation.operation}</ConversationTextReveal></dd></>}
        {presentation.path && <><dt>路径</dt><dd><ConversationTextReveal reveal={reveal}>{presentation.path}</ConversationTextReveal></dd></>}
        {presentation.sourcePath && presentation.sourceRange && onOpenSourceLocation && <><dt>定位</dt><dd><button type="button" className="conversation-source-location" title={`在文件标签页定位 ${fileLocationLabel(presentation.sourcePath, presentation.sourceRange)}`} onClick={() => onOpenSourceLocation(presentation.sourcePath!, presentation.sourceRange!.start)}>{fileLocationLabel(presentation.sourcePath, presentation.sourceRange)}</button></dd></>}
        {Array.isArray(details.view_range) && <><dt>行范围</dt><dd><ConversationTextReveal reveal={reveal}>{details.view_range.join(' - ')}</ConversationTextReveal></dd></>}
        {typeof details.insert_line === 'number' && <><dt>插入行</dt><dd><ConversationTextReveal reveal={reveal}>{String(details.insert_line)}</ConversationTextReveal></dd></>}
      </dl>}
      {fileText && <><small>写入内容</small><pre><code><ConversationTextReveal reveal={reveal}>{fileText}</ConversationTextReveal></code></pre></>}
      {oldText && <><small>替换前</small><pre><code><ConversationTextReveal reveal={reveal}>{oldText}</ConversationTextReveal></code></pre></>}
      {newText && <><small>替换后</small><pre><code><ConversationTextReveal reveal={reveal}>{newText}</ConversationTextReveal></code></pre></>}
      {!isTerminal && !isFile && !isTaskTracker && structured && <><small>原始操作</small><pre><code><ConversationTextReveal reveal={reveal}>{structured}</ConversationTextReveal></code></pre></>}
      {!isTaskTracker && output && <><small>执行结果</small><pre><code><ConversationTextReveal reveal={reveal}>{output}</ConversationTextReveal></code></pre></>}
      {!isTerminal && !isFile && !isTaskTracker && structuredResult && <><small>结果信息</small><pre><code><ConversationTextReveal reveal={reveal}>{structuredResult}</ConversationTextReveal></code></pre></>}
      {presentation.exitCode && <small>退出码 {presentation.exitCode}</small>}
    </>;
}

function TaskTrackerCard({ entry, presentation, reveal = false, running }: { entry: ActivityEntry; presentation: ActivityPresentation; reveal?: boolean; running: boolean }) {
  const action = entry.action ?? entry.item;
  const result = entry.results.at(-1);
  const snapshot = taskListSnapshot(
    action.event.payload.details ?? {},
    result?.event.payload.details ?? {},
    result?.event.payload.timestamp ?? action.event.payload.timestamp,
  );
  const completed = snapshot?.items.filter(task => task.status === 'done').length ?? 0;
  const loading = !result && action.event.event_type === 'TOOL_CALL';
  const progress = snapshot ? `${completed} / ${snapshot.items.length} 已完成` : undefined;
  const status = loading ? '正在更新' : [snapshot?.command === 'plan' ? '已更新' : '当前快照', progress].filter(Boolean).join(' · ');
  return <details className={`conversation-activity-row tool conversation-tool-detail task-tracker${running ? ' running' : ''}${reveal ? ' conversation-text-reveal-block' : ''}`} aria-label={`任务列表：${presentation.title}`}>
    <summary><ClipboardList size={13}/><div><b>{presentation.title}</b><small>{status}</small></div><ChevronRight className="conversation-expand-arrow" size={12}/></summary>
    <div className="conversation-tool-detail-panel conversation-task-tracker-body">
      {snapshot ? <><div className="conversation-task-list-summary"><span>{snapshot.command === 'plan' ? '任务清单' : '任务清单快照'}</span><small>{progress}</small></div><TaskListItems items={snapshot.items} source={snapshot.timestamp ? `OpenHands 原生任务事件 · ${formatMessageTime(snapshot.timestamp)}` : 'OpenHands 原生任务事件'}/></> : <p className="conversation-task-tracker-note">正在读取任务清单…</p>}
    </div>
  </details>;
}

function SkillLoadRow({ entry, reveal = false, running }: { entry: ActivityEntry; reveal?: boolean; running: boolean }) {
  const action = entry.action ?? entry.item;
  const result = entry.results.at(-1);
  const actionSkill = action.event.payload.runtime_skill;
  const resultSkill = result?.event.payload.runtime_skill;
  const skillName = resultSkill?.skill_name || actionSkill?.skill_name
    || detailText(result?.event.payload.details?.skill_name) || detailText(action.event.payload.details?.name) || '未命名 Skill';
  const phase = resultSkill?.phase ?? actionSkill?.phase ?? (result ? 'LOADED' : 'INVOKED');
  const failed = phase === 'ERROR' || result?.event.payload.details?.is_error === true;
  const status = failed ? '加载失败' : phase === 'LOADED' ? '已加载' : '加载中';
  return <article className={`conversation-activity-row tool skill-load${failed ? ' error' : running ? ' running' : ''}${reveal ? ' conversation-text-reveal-block' : ''}`} aria-label={`加载 Skill：${skillName}`}>
    <BookOpen size={13}/><div><b>{`加载 Skill ${skillName}`}</b><small>{status}</small></div>
  </article>;
}

/** Pair "1. question" / "1. answer" numbered lines (or a single question/answer) so the bubble can show each answer under its question. */
function pairAnsweredQuestions(asked: string, reply: string): Array<{ question: string; answer: string }> | undefined {
  const lines = (text: string) => text.split('\n').map(line => line.trim()).filter(Boolean);
  const numbered = (text: string) => lines(text).map(line => /^\d+\.\s+/.test(line) ? line.replace(/^\d+\.\s+/, '') : undefined);
  const questions = numbered(asked);
  if (questions.length > 1 && questions.every(Boolean)) {
    const answers = numbered(reply);
    if (answers.length !== questions.length || !answers.every(Boolean)) return undefined;
    return questions.map((question, index) => ({ question: question!, answer: answers[index]! }));
  }
  if (!reply.trim()) return undefined;
  return [{ question: asked.replace(/\s*\n\s*/g, ' '), answer: reply.trim() }];
}

/** Lets an ask_user row reopen the answer card when this action is the conversation's open question. */
export const OpenQuestionContext = createContext<{ actionId?: string; reopen?: (actionId: string) => void }>({});

/** Questions the user already answered, keyed by the ask_user action id (derived from later user messages that carry answered_question). */
const AnsweredQuestionsContext = createContext<ReadonlyMap<string, ReadonlySet<string>>>(new Map());

function answeredQuestionsByAction(events: Array<{ event_type?: string; id: string; payload: Record<string, unknown> }>): Map<string, Set<string>> {
  const result = new Map<string, Set<string>>();
  let lastAsk: string | undefined;
  for (const event of events) {
    if (event.event_type === 'TOOL_CALL' && event.payload.tool_name === 'ask_user') { lastAsk = event.id; continue; }
    const asked = event.event_type === 'MESSAGE' && event.payload.source === 'user' && typeof event.payload.answered_question === 'string' ? event.payload.answered_question : '';
    if (!asked.trim() || !lastAsk) continue;
    const set = result.get(lastAsk) ?? new Set<string>();
    const lines = asked.split('\n').map(line => line.trim()).filter(Boolean);
    const numbered = lines.length > 1 && lines.every(line => /^\d+\.\s+/.test(line));
    if (numbered) lines.forEach(line => set.add(line.replace(/^\d+\.\s+/, ''))); else set.add(lines.join(' '));
    result.set(lastAsk, set);
  }
  return result;
}

/** The agent's ask_user call: a normal-sized tool row; every question shows whether it has been answered. */
function AskUserRow({ entry, reveal = false }: { entry: ActivityEntry; reveal?: boolean }) {
  const action = entry.action ?? entry.item;
  const details = action.event.payload.details as { question?: unknown; questions?: unknown } | undefined;
  const asked = [
    details?.question,
    ...(Array.isArray(details?.questions) ? details.questions.map(item => (item as { question?: unknown } | null)?.question) : []),
  ].filter((item): item is string => typeof item === 'string' && item.trim().length > 0);
  const refused = entry.results.some(result => result.event.payload.details?.asked === false);
  const first = refused ? '提问未送达' : asked[0] ?? '向你提问';
  const openQuestion = useContext(OpenQuestionContext);
  const answeredSet = useContext(AnsweredQuestionsContext).get(action.event.id);
  const isAnswered = (text: string) => Boolean(answeredSet?.has(text.replace(/\s*\n\s*/g, ' ').trim()));
  const answeredCount = asked.filter(isAnswered).length;
  const allAnswered = asked.length > 0 && answeredCount === asked.length;
  const answerable = !refused && openQuestion.actionId === action.event.id && Boolean(openQuestion.reopen);
  const answerButton = answerable
    ? <button type="button" className="ask-user-answer" onClick={event => { event.preventDefault(); event.stopPropagation(); openQuestion.reopen!(action.event.id); }}>回答问题</button>
    : null;
  const className = `conversation-activity-row tool ask-user${refused ? ' error' : ''}${allAnswered ? ' answered' : ''}${reveal ? ' conversation-text-reveal-block' : ''}`;
  const leading = allAnswered ? <CircleCheck size={14}/> : <MessageCircleQuestion size={14}/>;
  if (refused || asked.length < 2) return <article className={className} aria-label="Agent 提问" data-ask-user-event-id={action.event.id}>
    {leading}<div><b title={first}>{first}</b></div>{allAnswered && <small className="ask-user-more">已回答</small>}{answerButton}
  </article>;
  return <details className={`${className} conversation-tool-detail`} aria-label="Agent 提问" data-ask-user-event-id={action.event.id} open={answeredCount > 0 && !allAnswered ? true : undefined}>
    <summary>{leading}<div><b title={first}>{first}</b></div><small className="ask-user-more" data-testid="ask-user-progress">{`已回答 ${answeredCount}/${asked.length}`}</small>{answerButton}<ChevronRight className="conversation-expand-arrow" size={12}/></summary>
    <ol className="ask-user-list">{asked.map((text, index) => {
      const done = isAnswered(text);
      return <li key={index} className={done ? 'answered' : 'pending'} data-answered={done}>
        {done ? <CircleCheck size={13} aria-label="已回答"/> : <Circle size={13} aria-label="待回答"/>}<span>{text}</span>
      </li>;
    })}</ol>
  </details>;
}

function eventTime(item?: Item): number | undefined {
  return parsedEventTime(item?.event.payload.timestamp);
}

function parsedEventTime(raw: unknown): number | undefined {
  return parseOpenHandsEventTime(raw);
}

function turnProcessBlocks(
  items: Item[],
  startedAt: number | undefined,
  finishedAt: number | undefined,
  active: boolean,
): TurnProcessBlock[] {
  if (!items.length) return [];
  return [{ kind: 'activity', id: 'activity-0', items, startedAt, finishedAt, active }];
}

function processBlocksForTurn(segments: ProcessSegment[], active: boolean, completedAt?: number): TurnProcessBlock[] {
  const firstSegment = segments[0];
  const lastSegment = segments.at(-1);
  if (!firstSegment || !lastSegment) return [];
  const interruptedAt = parsedEventTime(lastSegment.interruptedBy?.payload.timestamp);
  return turnProcessBlocks(
    segments.flatMap(segment => segment.items).filter(item => item.kind !== 'error' && !item.event.payload.goal_followup),
    eventTime(firstSegment.startedBy),
    interruptedAt ?? completedAt,
    active && interruptedAt === undefined,
  );
}

/** Format the wall-clock time attached to an actual OpenHands message event. */
function ModelChangeDivider({ change, timestamp }: { change: { from: string; to: string }; timestamp: unknown }) {
  const time = formatMessageTime(timestamp);
  const parsed = parseOpenHandsEventTime(timestamp);
  const sameDay = parsed !== undefined && new Date(parsed).toDateString() === new Date().toDateString();
  return <div className="conversation-model-change" role="note">
    {time && <time className="conversation-model-change-time">{sameDay ? `今天 ${time}` : time}</time>}
    <div className="conversation-model-change-line">
      <Box size={13} aria-hidden="true"/>
      <span>模型已从 <b>{change.from}</b> 更改为 <b>{change.to}</b>。</span>
    </div>
  </div>;
}

function formatMessageTime(raw: unknown): string | undefined {
  const value = parseOpenHandsEventTime(raw);
  if (value === undefined) return undefined;

  const timestamp = new Date(value);
  const now = new Date();
  const time = `${String(timestamp.getHours()).padStart(2, '0')}:${String(timestamp.getMinutes()).padStart(2, '0')}`;
  const isSameDay = timestamp.getFullYear() === now.getFullYear()
    && timestamp.getMonth() === now.getMonth()
    && timestamp.getDate() === now.getDate();
  if (isSameDay) return time;

  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const daysSinceMonday = (startOfToday.getDay() + 6) % 7;
  const startOfWeek = new Date(startOfToday);
  startOfWeek.setDate(startOfToday.getDate() - daysSinceMonday);
  const startOfNextWeek = new Date(startOfWeek);
  startOfNextWeek.setDate(startOfWeek.getDate() + 7);
  if (timestamp >= startOfWeek && timestamp < startOfNextWeek) {
    return `星期${'日一二三四五六'[timestamp.getDay()]} ${time}`;
  }

  return `${timestamp.getFullYear()}年${timestamp.getMonth() + 1}月${timestamp.getDate()}日 ${time}`;
}

function formatDuration(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = seconds % 60;
  if (hours) return `${hours}小时${minutes ? `${minutes}分钟` : ''}${remainder ? `${remainder}秒` : ''}`;
  if (minutes) return `${minutes}分钟${remainder ? `${remainder}秒` : ''}`;
  return `${remainder}秒`;
}

async function copyText(value: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return;
    } catch {
      // Some embedded or permission-restricted browsers still allow the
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

function elementForNode(node: Node | null): Element | null {
  if (node instanceof Element) return node;
  return node?.parentElement ?? null;
}

function isolatedUserSelection(selection: Selection): { content: HTMLElement; text: string } | undefined {
  if (!selection.rangeCount) return undefined;
  const anchor = elementForNode(selection.anchorNode);
  const focus = elementForNode(selection.focusNode);
  const content = anchor?.closest<HTMLElement>('.conversation-message.user .conversation-message-content');
  if (!content || !focus) return undefined;
  const range = selection.getRangeAt(0);
  if (content.contains(range.startContainer) && content.contains(range.endContainer)) {
    return { content, text: selection.toString() };
  }
  // A browser selection that starts in a user bubble may accidentally continue
  // into the following turn as the surface updates. Keep the copy operation
  // faithful to the message the user started selecting, not its descendants.
  return { content, text: content.innerText };
}

function elapsedSeconds(startedAt: number | undefined, finishedAt: number | undefined): number | undefined {
  if (startedAt === undefined || finishedAt === undefined) return undefined;
  return Math.max(0, (finishedAt - startedAt) / 1000);
}

function LiveElapsed({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <span className="conversation-live-elapsed">已耗时 {formatDuration(Math.max(0, (now - startedAt) / 1000))}</span>;
}

function activeToolLabel(eventName: string, toolName?: string, summary?: string, details?: Record<string, unknown>): string {
  const description = typeof details?.description === 'string' ? details.description.trim() : '';
  const explicitTool = summary?.trim() || toolName?.trim();
  if (eventName.includes('Terminal')) return '正在后台执行命令';
  if (eventName.includes('FileEditor')) return '正在处理文件';
  if (eventName.includes('Browser')) return '正在执行浏览器操作';
  if (eventName.includes('MCP')) return '正在调用 MCP 工具';
  if (eventName.includes('Workflow')) return '正在执行工作流';
  if (eventName.includes('Skill')) return '正在加载 Skill';
  if (eventName.includes('Task')) return description ? `子智能体正在执行：${description}` : '子智能体正在执行';
  const normalized = explicitTool || eventName.replace(/(?:Action|Observation)$/, '');
  return normalized && normalized !== 'TOOL_CALL' ? `正在执行 ${normalized}` : '正在执行工具';
}

function activeActivityLabel(entries: ActivityEntry[], requestSubmitting: boolean): string {
  if (requestSubmitting) return '正在提交消息';
  const pendingTool = [...entries].reverse().find(entry => entry.action?.kind === 'tool' && entry.results.length === 0)?.action;
  if (pendingTool) return activeToolLabel(
    String(pendingTool.event.payload.event_name ?? ''),
    typeof pendingTool.event.payload.tool_name === 'string' ? pendingTool.event.payload.tool_name : undefined,
    typeof pendingTool.event.payload.summary === 'string' ? pendingTool.event.payload.summary : undefined,
    pendingTool.event.payload.details,
  );
  const latest = entries.at(-1);
  if (latest?.item.kind === 'condensation' && latest.item.event.event_type === 'CONDENSATION_REQUESTED' && latest.results.length === 0) return '正在压缩上下文';
  return '正在思考';
}

type ConversationConnectionState = 'checking' | 'connected' | 'recovering' | 'unavailable';

function staleActivityLabel(
  fallback: string,
  monitoring: AgentActivitySummary | undefined,
  connectionState: ConversationConnectionState,
): string {
  if (connectionState === 'recovering') return '实时输出连接中断，正在恢复并补读会话事件';
  if (connectionState === 'checking' && !monitoring?.possibly_stuck) return '正在建立 OpenHands 实时输出连接';
  if (!monitoring?.possibly_stuck) return fallback;
  if (connectionState === 'unavailable') return '暂时无法读取 OpenHands 会话状态，正在重试连接';
  if (connectionState === 'checking') return '正在检查 OpenHands 会话连接';
  return '后台长时间未产生可确认进展。可暂停后继续以重新建立调用。';
}

function retryLabel(status: ModelRetryStatus): string {
  if (status.subject === 'condensation') return '↳ 上下文压缩未完成，本轮已停止';
  const isModelFailure = status.subject !== 'execution';
  const prefix = isModelFailure ? (status.modelRole === 'fallback' ? '备用模型' : '模型') : '本轮执行';
  const reason: Record<string, string> = {
    timeout: '响应超时', connection: '连接失败', service_unavailable: '服务暂不可用',
    empty_response: '返回空响应', rate_limit: '受到速率限制', auth: '凭据无效',
    quota: '额度不足', config: '配置不兼容', context_limit: '上下文超限',
    content_policy: '内容安全策略拒绝', internal: '内部异常', unknown: '调用失败',
  };
  const attempt = status.attempt !== undefined && status.maxAttempts !== undefined
    ? `（${status.attempt}/${status.maxAttempts}）`
    : '';
  if (status.final) {
    return isModelFailure
      ? `↳ ${prefix}${reason[status.failureKind] ?? '调用失败'}，本轮已停止${attempt}`
      : `↳ ${prefix}失败，本轮已停止`;
  }
  return `↳ ${prefix}服务短暂波动，正在自动重试${attempt}`;
}

function RetryStatus({ status, errorDetail }: { status: ModelRetryStatus; errorDetail?: string }) {
  const detail: Record<string, string> = {
    timeout: '模型响应超时。', connection: '无法连接模型网关。', service_unavailable: '模型服务返回了暂时不可用的响应。',
    empty_response: '模型没有返回完整的可用响应。', rate_limit: '模型服务暂时限制了请求速率。', auth: '模型凭据无效或权限不足。',
    quota: '模型账户额度不足。', config: '模型或请求参数不兼容。', context_limit: '请求超过模型上下文窗口。',
    content_policy: '模型内容安全策略拒绝了请求。', internal: '模型调用发生内部异常。', unknown: '模型调用发生未知异常。',
    no_eligible_events: '没有可安全压缩的事件区间。', insufficient_progress: '可压缩范围不足以满足最小进度要求。',
    summary_model_failed: '上下文摘要模型调用未完成。', condensation_unknown: '上下文压缩未能完成。',
  };
  const finalTitle: Record<string, string> = {
    timeout: '模型响应超时', connection: '模型连接失败', service_unavailable: '模型服务暂不可用',
    empty_response: '模型返回不完整响应', rate_limit: '模型请求受限', auth: '模型认证失败',
    quota: '模型额度不足', config: '模型配置不兼容', context_limit: '模型上下文超限',
    content_policy: '请求被安全策略拒绝', internal: '模型内部异常', unknown: '模型调用失败',
    no_eligible_events: '没有可压缩的上下文', insufficient_progress: '上下文不足以压缩',
    summary_model_failed: '上下文摘要生成失败', condensation_unknown: '上下文压缩未完成',
  };
  const recoveringDetail = '检测到可恢复的模型调用波动，系统正在按退避策略自动重试。';
  const summary = status.final
    ? (status.subject === 'execution' ? '本轮执行失败' : finalTitle[status.failureKind] ?? finalTitle.unknown)
    : retryLabel(status);
  const detailText = status.final
    ? (status.subject === 'execution' ? '执行过程中发生了不可恢复错误。' : detail[status.failureKind] ?? detail.unknown)
    : recoveringDetail;
  return <details className={`conversation-model-retry${status.final ? ' final' : ''}`}>
    <summary role="status" aria-label={summary}><ChevronRight className="conversation-expand-arrow" size={13}/><span>{summary}</span>{!status.final && <span className="conversation-turn-status-dots" aria-hidden="true"><i/><i/><i/></span>}</summary>
    <div className="conversation-model-retry-detail">
      <p>{detailText}{status.errorCode ? ` · 错误码：${status.errorCode}` : ''}</p>
      {status.final && errorDetail?.trim() && <pre aria-label="原始错误详情">{errorDetail.trim()}</pre>}
    </div>
  </details>;
}

function CurrentTurnStatus({ items, requestSubmitting, statusOverride, reconnecting = false, modelRetryStatus, monitoring, connectionState = 'connected' }: {
  items: Item[];
  requestSubmitting: boolean;
  statusOverride?: string;
  reconnecting?: boolean;
  modelRetryStatus?: ModelRetryStatus;
  monitoring?: AgentActivitySummary;
  connectionState?: ConversationConnectionState;
}) {
  if (modelRetryStatus) return <RetryStatus status={modelRetryStatus}/>;
  if (monitoring?.terminal_event_missing) return null;
  const activityLabel = activeActivityLabel(groupedActivities(items), requestSubmitting);
  const label = statusOverride ?? (requestSubmitting
    ? activityLabel
    : staleActivityLabel(activityLabel, monitoring, connectionState));
  const stalled = reconnecting || (!statusOverride && !requestSubmitting && monitoring?.possibly_stuck
    && connectionState === 'connected');
  const alertLabel = reconnecting
    ? '会话正在尝试重连'
    : '会话正在运行但后台长时间未产生可确认进展';
  return <div className={`conversation-turn-status${stalled ? ' stalled' : ''}`} role="status" aria-label={label}>
    {stalled && <CircleAlert className="conversation-turn-status-alert" role="img" aria-label={alertLabel} size={14}/>}
    <span>{label}</span>
    {!stalled && <span className="conversation-turn-status-dots" aria-hidden="true"><i/><i/><i/></span>}
  </div>;
}

function taskAvatarStatus(entry: ActivityEntry, item: Item, paused = false, parentFailed = false): 'running' | 'paused' | 'completed' | 'error' {
  const phases = [item.event, ...entry.results.map(result => result.event)]
    .map(event => event.payload.runtime_task?.phase);
  if (phases.includes('ERROR')) return 'error';
  if (phases.includes('COMPLETED')) return 'completed';
  if (parentFailed) return 'error';
  return paused ? 'paused' : 'running';
}

function securityAnalysisPresentation(event: OpenHandsConversationEvent): {
  title: string;
  summary: string;
  actionIds: string;
} {
  const risks = event.payload.security_analysis?.risks ?? [];
  const labels: Array<[string, string]> = [
    ['HIGH', '高风险'],
    ['MEDIUM', '中风险'],
    ['LOW', '低风险'],
    ['UNKNOWN', '未知风险'],
  ];
  const summary = labels
    .map(([risk, label]) => {
      const count = risks.filter(item => item.security_risk === risk).length;
      return count ? `${count} 项${label}` : '';
    })
    .filter(Boolean)
    .join(' · ');
  return {
    title: risks.length ? `安全策略已分析 ${risks.length} 个动作` : '安全策略未发现待执行动作',
    summary: summary || '未检测到可显示的风险结论',
    actionIds: risks.map(item => item.action_id).join(','),
  };
}

function ActivityEntryRow({ entry, active, reveal = false, paused = false, parentFailed = false, hideThought = false, avatarSlots, workspaceRoot, onOpenSourceLocation }: {
  entry: ActivityEntry;
  active: boolean;
  reveal?: boolean;
  paused?: boolean;
  parentFailed?: boolean;
  hideThought?: boolean;
  avatarSlots: ReadonlyMap<string, SubagentAvatarSlot>;
  workspaceRoot?: string | null;
  onOpenSourceLocation?: (path: string, line: number) => void;
}) {
  const item = entry.action ?? entry.item;
  const Icon = item.kind === 'error' ? CircleAlert : item.kind === 'security' ? ShieldCheck : item.kind === 'thought' || item.kind === 'condensation' ? Sparkles : Wrench;
  const eventName = String(item.event.payload.event_name ?? '');
  const toolName = detailText(item.event.payload.tool_name);
  const toolVisual = toolVisualPresentation(eventName, toolName);
  const mcpServer = toolVisual === 'mcp' ? mcpServerLabel(toolName) : undefined;
  const avatarSlot = eventName === 'TaskAction' || eventName === 'TaskObservation'
    ? subagentAvatarSlotForEvent(item.event, avatarSlots)
    : undefined;
  const presentation = activityPresentation(entry, active, workspaceRoot, paused, parentFailed);
  const ToolIcon = toolVisual === 'terminal' ? SquareTerminal : toolVisual === 'file' ? fileToolIcon(presentation) : toolVisual === 'browser' ? PanelTop : toolVisual === 'mcp' ? PlugZap : toolVisual === 'workflow' ? Workflow : Icon;
  const taskAvatar = avatarSlot && <SubagentAvatar slot={avatarSlot} status={taskAvatarStatus(entry, item, paused, parentFailed)} size={13}/>;
  const toolDetail = item.kind === 'tool'
    ? <ToolDetailPanel presentation={presentation} eventName={eventName} toolName={toolName || undefined} toolVisual={toolVisual} results={entry.results} reveal={reveal} workspaceRoot={workspaceRoot} onOpenSourceLocation={onOpenSourceLocation}/>
    : null;
  const condensationRunning = active && !paused && !parentFailed && item.kind === 'condensation' && item.event.event_type === 'CONDENSATION_REQUESTED' && entry.results.length === 0;
  const isNativeThink = item.event.event_type === 'THOUGHT';
  const referenceableThought = item.kind === 'thought' || (item.kind === 'tool' && Boolean(presentation.thought));
  const thoughtAttributes = referenceableThought ? { 'data-conversation-event-id': item.event.id } : {};
  const toolRunning = active && !paused && !parentFailed && entry.results.length === 0 && item.event.event_type === 'TOOL_CALL';
  if (item.kind === 'thought') return <article {...thoughtAttributes} className={`conversation-activity-row thought${isNativeThink ? ' native-think' : ''}`}>
    <MessageMarkdown reveal={reveal}>{presentation.thought ?? item.content}</MessageMarkdown>
  </article>;
  if (item.kind === 'condensation') return <article className={`conversation-activity-row tool condensation${condensationRunning ? ' running' : ''}`} role="status" aria-label={presentation.title}>
    <Sparkles size={13}/><div><b>{presentation.title}</b></div>
  </article>;
  if (item.kind === 'goal' && item.event.payload.goal_followup) {
    // A round boundary, drawn like a task-list entry: no card, no explanation.
    return <details className="conversation-goal-round" data-goal-followup-event-id={item.event.id} data-conversation-event-id={item.event.id}>
      <summary aria-label={item.title}><span className="conversation-task-status-icon in_progress" aria-hidden="true"><i/></span><b>{item.title}</b>{typeof item.event.payload._flowweave_round_seconds === 'number' && <small>{`上一轮 ${formatDuration(item.event.payload._flowweave_round_seconds)}`}</small>}{item.content && <ChevronRight className="conversation-expand-arrow" size={12}/>}</summary>
      {item.content && <p>{item.content}</p>}
    </details>;
  }
  if (item.kind === 'goal') {
    const goal = item.event.payload.goal_status!;
    const detail = item.content || (goal.status === 'complete' ? 'Judge 已确认当前目标的完成证据。' : goal.status === 'interrupted' ? '可在会话目标卡中恢复原目标。' : undefined);
    return <article className={`conversation-activity-row goal ${goal.status}`} role="status" aria-label={item.title}>
      <Target size={13}/><div><b>{item.title}</b><small>{`第 ${goal.iteration} / ${goal.max_iterations} 轮 · ${goal.objective}`}</small>{detail && <span>{detail}</span>}</div>
    </article>;
  }
  if (item.kind === 'security') {
    const security = securityAnalysisPresentation(item.event);
    return <article className="conversation-activity-row security-analysis" role="status" aria-label={security.title} data-security-analysis-event-id={item.event.id} data-security-action-ids={security.actionIds}>
      <ShieldCheck size={13}/><div className="conversation-activity-content"><b>{security.title}</b><small>{security.summary}</small></div>
    </article>;
  }
  if (eventName === 'TaskTrackerAction' || eventName === 'TaskTrackerObservation') return <div className={`conversation-tool-entry semantic tool-${toolVisual}`}>
    {!hideThought && presentation.thought && <article {...thoughtAttributes} className={`conversation-activity-row thought tool-thought tool-${toolVisual}`}><MessageMarkdown reveal={reveal}>{presentation.thought}</MessageMarkdown></article>}
    <TaskTrackerCard entry={entry} presentation={presentation} reveal={reveal} running={toolRunning}/>
  </div>;
  if (eventName === 'AskUserAction' || eventName === 'AskUserObservation') {
    if (eventName === 'AskUserObservation' && !entry.action) return null;
    return <AskUserRow entry={entry} reveal={reveal}/>;
  }
  if (eventName === 'InvokeSkillAction' || eventName === 'InvokeSkillObservation') return <div className={`conversation-tool-entry semantic tool-${toolVisual}`}>
    {!hideThought && presentation.thought && <article {...thoughtAttributes} className={`conversation-activity-row thought tool-thought tool-${toolVisual}`}><MessageMarkdown reveal={reveal}>{presentation.thought}</MessageMarkdown></article>}
    <SkillLoadRow entry={entry} reveal={reveal} running={toolRunning}/>
  </div>;
  if (item.kind === 'tool' && toolDetail) return <div className={`conversation-tool-entry tool-${toolVisual}`} data-tool-call-id={typeof item.event.payload.tool_call_id === 'string' ? item.event.payload.tool_call_id : undefined}>
    {!hideThought && presentation.thought && <article {...thoughtAttributes} className={`conversation-activity-row thought tool-thought tool-${toolVisual}`}>
      <MessageMarkdown reveal={reveal}>{presentation.thought}</MessageMarkdown>
    </article>}
    <details className={`conversation-activity-row tool conversation-tool-detail tool-${toolVisual}${toolRunning ? ' running' : ''}`} data-tool-kind={toolVisual} data-file-operation={toolVisual === 'file' ? presentation.fileOperation : undefined} data-file-kind={toolVisual === 'file' ? presentation.fileKind : undefined}>
      <summary aria-label={`查看执行详情：${presentation.title}`}>{mcpServer ? <span className="conversation-mcp-badge" title={`MCP：${mcpServer}`}>{taskAvatar ?? <ToolIcon size={13}/>}<span>{mcpServer}</span></span> : taskAvatar ?? <ToolIcon size={13}/>}<div><b title={presentation.title}>{presentation.title}</b></div><ChevronRight className="conversation-expand-arrow" size={12}/></summary>
      {toolDetail}
    </details>
  </div>;
  return <article className={`conversation-activity-row ${item.kind}`}>
    {taskAvatar ?? <ToolIcon size={13}/>}<div className="conversation-activity-content"><b title={presentation.title}>{presentation.title}</b><small>{presentation.status}</small>
      {presentation.thought && <span className="conversation-activity-thought"><MessageMarkdown reveal={reveal}>{presentation.thought}</MessageMarkdown></span>}
    </div>
  </article>;
}

function ProgressActivity({ group, active, revealEventIds, paused, parentFailed, avatarSlots, workspaceRoot, onOpenSourceLocation }: {
  group: ProgressActivityGroup;
  active: boolean;
  revealEventIds: ReadonlySet<string>;
  paused: boolean;
  parentFailed: boolean;
  avatarSlots: ReadonlyMap<string, SubagentAvatarSlot>;
  workspaceRoot?: string | null;
  onOpenSourceLocation?: (path: string, line: number) => void;
}) {
  return <section className="conversation-progress-group" data-progress-event-id={group.progress.event.id}>
    <article className="conversation-activity-row thought native-think">
      <MessageMarkdown reveal={revealEventIds.has(group.progress.event.id)}>{progressText(group.progress)}</MessageMarkdown>
    </article>
    <div className="conversation-progress-group-list">
      {group.entries.map(entry => {
        // The group header can be either a native Think or the first native
        // action with a preamble. Keep the action card, but do not show the
        // same formal action's preamble again inside that card. When the
        // header is a Think, retain the exact-text safeguard for the distinct
        // following action as well.
        const actionText = entry.action?.content ?? '';
        const isProgressAction = group.progress.event.id === entry.action?.event.id;
        const hideThought = entry.hideThought || isProgressAction || (group.progress.kind === 'thought'
          && group.progress.event.id !== entry.action?.event.id
          && isSameVisibleProgressText(progressText(group.progress), actionText));
        return <ActivityEntryRow key={entry.id} entry={entry} active={active} reveal={entryHasRevealedText(entry, revealEventIds)} paused={paused} parentFailed={parentFailed} hideThought={hideThought} avatarSlots={avatarSlots} workspaceRoot={workspaceRoot} onOpenSourceLocation={onOpenSourceLocation}/>;
      })}
    </div>
  </section>;
}

interface ActivityGroupProps {
  items: Item[];
  active: boolean;
  revealEventIds: ReadonlySet<string>;
  completionConfirmed?: boolean;
  paused?: boolean;
  parentFailed?: boolean;
  startedAt?: number;
  finishedAt?: number;
  avatarSlots: ReadonlyMap<string, SubagentAvatarSlot>;
  workspaceRoot?: string | null;
  onOpenSourceLocation?: (path: string, line: number) => void;
  display?: 'full' | 'source' | 'summary';
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

function sameActivityItems(left: Item[], right: Item[]): boolean {
  return left.length === right.length && left.every((item, index) => (
    item.event === right[index]?.event && item.kind === right[index]?.kind
  ));
}

function entryHasRevealedText(entry: ActivityEntry, revealEventIds: ReadonlySet<string>): boolean {
  return revealEventIds.has(entry.item.event.id)
    || Boolean(entry.action && revealEventIds.has(entry.action.event.id))
    || entry.results.some(result => revealEventIds.has(result.event.id));
}

const ActivityGroup = memo(function ActivityGroup({ items, active, revealEventIds, completionConfirmed = false, paused = false, parentFailed = false, startedAt, finishedAt, avatarSlots, workspaceRoot, onOpenSourceLocation, display = 'full', open: controlledOpen, onOpenChange }: ActivityGroupProps) {
  const elapsed = elapsedSeconds(startedAt, finishedAt);
  const entries = groupedActivities(items);
  const rows = activityRows(entries);
  const itemCount = entries.length;
  const hasUnfinishedTask = entries.some(entry => {
    const item = entry.action ?? entry.item;
    return String(item.event.payload.event_name ?? '') === 'TaskAction' && entry.results.length === 0;
  });
  // A turn can contain several segments after a formal interruption. Keep
  // every segment visible until its formal terminal reply closes the turn.
  const [uncontrolledOpen, setUncontrolledOpen] = useState(active || !completionConfirmed);
  useLayoutEffect(() => {
    if (completionConfirmed) setUncontrolledOpen(false);
  }, [completionConfirmed]);
  const open = controlledOpen ?? uncontrolledOpen;
  const [detailsMounted, setDetailsMounted] = useState(open);
  useEffect(() => {
    if (open) setDetailsMounted(true);
  }, [open]);
  const setOpen = useCallback((next: boolean) => {
    if (controlledOpen === undefined) setUncontrolledOpen(next);
    onOpenChange?.(next);
  }, [controlledOpen, onOpenChange]);
  const label = paused
    ? '已暂停，结果未返回'
    : parentFailed && hasUnfinishedTask ? '本轮异常结束，结果未返回'
      : elapsed === undefined ? '工作过程' : `耗时 ${formatDuration(elapsed)}`;
  const summary = <><ChevronRight size={14}/><span className="conversation-activity-meta"><span className="conversation-activity-status"><span>{active && startedAt !== undefined ? <LiveElapsed startedAt={startedAt}/> : active ? '处理中' : label}</span><span className={`conversation-activity-spinner-slot${active ? ' active' : ''}`} aria-hidden="true"><LoaderCircle className="conversation-activity-spin" size={13}/></span></span>{itemCount > 0 && <small>{itemCount} 项</small>}</span></>;
  const hasDetails = itemCount > 0;
  if (!hasDetails) return <div className={`conversation-activity-group summary-only${display === 'summary' ? ' conversation-process-summary' : ''}`}><div className="conversation-activity-summary">{summary}</div></div>;
  const activityList = open || detailsMounted ? <div className="conversation-activity-list">
    {rows.map(row => row.kind === 'progress-group'
      ? <ProgressActivity key={row.group.id} group={row.group} active={active} revealEventIds={revealEventIds} paused={paused} parentFailed={parentFailed} avatarSlots={avatarSlots} workspaceRoot={workspaceRoot} onOpenSourceLocation={onOpenSourceLocation}/>
      : <ActivityEntryRow key={row.entry.id} entry={row.entry} active={active} reveal={entryHasRevealedText(row.entry, revealEventIds)} paused={paused} parentFailed={parentFailed} hideThought={row.entry.hideThought} avatarSlots={avatarSlots} workspaceRoot={workspaceRoot} onOpenSourceLocation={onOpenSourceLocation}/>) }
  </div> : null;
  const completed = display === 'summary';
  return <details className={`${completed ? 'conversation-process-summary' : 'conversation-activity-group'}${active && !completed ? ' active' : ''}`} open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary aria-label={completed ? `${open ? '收起' : '展开'}工作过程` : undefined}>{summary}</summary>
    {activityList}
  </details>;
}, (previous, next) => (
  previous.active === next.active
  && previous.revealEventIds === next.revealEventIds
  && previous.completionConfirmed === next.completionConfirmed
  && previous.paused === next.paused
  && previous.parentFailed === next.parentFailed
  && previous.startedAt === next.startedAt
  && previous.finishedAt === next.finishedAt
  && previous.workspaceRoot === next.workspaceRoot
  && previous.onOpenSourceLocation === next.onOpenSourceLocation
  && previous.display === next.display
  && previous.open === next.open
  && previous.onOpenChange === next.onOpenChange
  && sameActivityItems(previous.items, next.items)
));

function AnnotationReplyContent({ content, reveal = false, annotations, structured = false, onLocateAnnotation, onOpenWorkspaceFile, onOpenBrowser, onOpenImage, workspaceImageUrl }: {
  content: string;
  reveal?: boolean;
  annotations: AgentConversationAnnotation[];
  structured?: boolean;
  onLocateAnnotation?: (annotation: AgentConversationAnnotation) => void;
  onOpenWorkspaceFile?: (href: string) => boolean;
  onOpenBrowser?: (href: string) => boolean;
  onOpenImage?: (src: string, alt?: string) => void;
  workspaceImageUrl?: (href: string) => string | undefined;
}) {
  const annotationById = useMemo(() => new Map(annotations.map(annotation => [annotation.id, annotation])), [annotations]);
  const marker = /::flowweave-annotation\{id="([^"]+)"\}/g;
  const markerLikeText = /::flowweave-annotation\{id=(?:"[^"\s}]*"?|[^}\s]*)\}?/g;
  const markerButton = (annotation: AgentConversationAnnotation, index: number) => <button
    key={`${annotation.id}:${index}`}
    type="button"
    className="conversation-annotation-marker"
    onPointerUp={event => event.stopPropagation()}
    onClick={() => onLocateAnnotation?.(annotation)}
  ><Quote size={12}/><span>注释 {annotations.findIndex(candidate => candidate.id === annotation.id) + 1}</span></button>;
  if (structured) {
    const visibleContent = content.replace(markerLikeText, '');
    return <>
      {visibleContent && <MessageMarkdown reveal={reveal} onOpenWorkspaceFile={onOpenWorkspaceFile} onOpenBrowser={onOpenBrowser} onOpenImage={onOpenImage} workspaceImageUrl={workspaceImageUrl}>{visibleContent}</MessageMarkdown>}
      {annotations.map(markerButton)}
    </>;
  }
  const parts: Array<{ content: string; annotation?: AgentConversationAnnotation }> = [];
  let cursor = 0;
  for (let matched = marker.exec(content); matched; matched = marker.exec(content)) {
    if (matched.index > cursor) parts.push({ content: content.slice(cursor, matched.index) });
    const annotation = annotationById.get(matched[1]);
    parts.push(annotation ? { content: '', annotation } : { content: matched[0] });
    cursor = matched.index + matched[0].length;
  }
  if (cursor < content.length) parts.push({ content: content.slice(cursor) });
  return <>
    {parts.map((part, index) => part.annotation
      ? markerButton(part.annotation, index)
      : part.content && <MessageMarkdown key={index} reveal={reveal} onOpenWorkspaceFile={onOpenWorkspaceFile} onOpenBrowser={onOpenBrowser} onOpenImage={onOpenImage} workspaceImageUrl={workspaceImageUrl}>{part.content}</MessageMarkdown>)}
  </>;
}

function ConversationFileChanges({ changes, onReviewChanges, workspaceRoot }: {
  changes: WorkspaceFileChange[];
  onReviewChanges?: (changes: WorkspaceFileChange[]) => void;
  workspaceRoot?: string | null;
}) {
  if (!changes.length) return null;
  const exactChanges = changes.filter(change => !change.contentUnavailable);
  return <section className="conversation-file-changes" aria-label={`本轮编辑了 ${changes.length} 个文件`}>
    <button type="button" onClick={() => onReviewChanges?.(changes)}><FileText size={15}/><span><b>{`已编辑 ${changes.length} 个文件`}</b><small><ins>{`+${exactChanges.reduce((total, change) => total + change.additions, 0)}`}</ins><del>{`-${exactChanges.reduce((total, change) => total + change.deletions, 0)}`}</del></small></span><PanelRightOpen size={14}/></button>
    <div>{changes.map(change => <button type="button" key={change.id} onClick={() => onReviewChanges?.([change])}><span title={workspaceRelativePath(change.path, workspaceRoot)}>{workspaceRelativePath(change.path, workspaceRoot)}</span>{change.contentUnavailable ? <em>已确认</em> : <><ins>{`+${change.additions}`}</ins><del>{`-${change.deletions}`}</del></>}</button>)}</div>
  </section>;
}

function AgentReply({ event, content, reveal = false, changes = [], onFork, onQuoteReply, onPreviewCandidateFile, onReviewChanges, onOpenWorkspaceFile, onOpenBrowser, onOpenImage, workspaceImageUrl, workspaceRoot, annotations = [], onLocateAnnotation }: {
  event: OpenHandsConversationEvent;
  content: string;
  reveal?: boolean;
  changes?: WorkspaceFileChange[];
  onFork?: () => void;
  onQuoteReply?: () => void;
  onPreviewCandidateFile?: (fieldKey: string, relativePath: string) => void;
  onReviewChanges?: (changes: WorkspaceFileChange[]) => void;
  onOpenWorkspaceFile?: (href: string) => boolean;
  onOpenBrowser?: (href: string) => boolean;
  onOpenImage?: (src: string, alt?: string) => void;
  workspaceImageUrl?: (href: string) => string | undefined;
  workspaceRoot?: string | null;
  annotations?: AgentConversationAnnotation[];
  onLocateAnnotation?: (annotation: AgentConversationAnnotation) => void;
}) {
  const eventId = event.id;
  const timestamp = formatMessageTime(event.payload.timestamp);
  // Candidate outputs are a presentation aid for the agent's structured
  // response. A provider can emit that response as an assistant MessageEvent
  // or a FinishAction. Do not make the card disappear merely because the
  // formal completion event has not yet been projected: the orchestration
  // layer separately verifies the native completion identity before
  // registering an Artifact.
  const candidateMessage = candidateOutputMessage(content);
  const structuredAnnotations = event.payload.collaboration_annotation_ids !== undefined;
  return <article className="conversation-message assistant" data-conversation-event-id={eventId} data-turn-terminal="true" data-event-id={eventId}>
    {candidateMessage.businessConclusion ? <AnnotationReplyContent content={candidateMessage.businessConclusion} reveal={reveal} annotations={annotations} structured={structuredAnnotations} onLocateAnnotation={onLocateAnnotation} onOpenWorkspaceFile={onOpenWorkspaceFile} onOpenBrowser={onOpenBrowser} onOpenImage={onOpenImage} workspaceImageUrl={workspaceImageUrl}/> : !candidateMessage.outputs && content ? <MessageMarkdown reveal={reveal} onOpenWorkspaceFile={onOpenWorkspaceFile} onOpenBrowser={onOpenBrowser} onOpenImage={onOpenImage} workspaceImageUrl={workspaceImageUrl}>{content}</MessageMarkdown> : null}
    {candidateMessage.outputs && <CandidateOutputReply outputs={candidateMessage.outputs} onPreviewFile={onPreviewCandidateFile ? output => onPreviewCandidateFile(output.fieldKey, output.value) : undefined}/>}
    {!candidateMessage.businessConclusion && !candidateMessage.outputs && !content && <span className="conversation-typing"><i/><i/><i/></span>}
    <ConversationFileChanges changes={changes} onReviewChanges={onReviewChanges} workspaceRoot={workspaceRoot}/>
    {(timestamp || onFork || onQuoteReply) && <footer className="conversation-message-meta assistant">
      {timestamp && <time dateTime={typeof event.payload.timestamp === 'string' ? event.payload.timestamp : undefined}>{timestamp}</time>}
      {onQuoteReply && <button type="button" className="conversation-message-fork" onClick={onQuoteReply}><Quote size={12}/>引用到父会话</button>}
      {onFork && <button type="button" className="conversation-message-fork" onClick={onFork}><GitFork size={12}/>从此处分叉会话</button>}
    </footer>}
  </article>;
}

function conversationAnnotationForSelection(selection: Selection, surface: HTMLElement, sourceBindingId: string | undefined): ConversationAnnotationReference | undefined {
  if (!selection.rangeCount) return undefined;
  const content = selection.toString().trim();
  if (!content) return undefined;
  const range = selection.getRangeAt(0);
  const start = elementForNode(range.startContainer);
  const end = elementForNode(range.endContainer);
  const message = start?.closest<HTMLElement>('[data-conversation-event-id]');
  if (!message || !end || !surface.contains(message) || !message.contains(range.startContainer) || !message.contains(range.endContainer)) return undefined;
  const eventId = message.dataset.conversationEventId;
  if (!eventId || !sourceBindingId) return undefined;
  // Keep this positional hint in the native user-message metadata alongside
  // the quote. Unlike a DOM node or rendered element index it remains stable
  // across syntax / Markdown spans, and the quote remains the compatibility
  // fallback for messages created before the hint existed.
  const before = document.createRange();
  before.selectNodeContents(message);
  before.setEnd(range.startContainer, range.startOffset);
  const compactStart = before.toString().replace(/\s+/g, '').length;
  return {
    eventId,
    content,
    sourceBindingId,
    compactStart,
    compactEnd: compactStart + content.replace(/\s+/g, '').length,
  };
}

function conversationHighlightRects(range: Range, root: HTMLElement): ConversationHighlightRect[] {
  const rootRect = root.getBoundingClientRect();
  const rects = Array.from(range.getClientRects())
    .filter(rect => rect.width > 0 && rect.height > 0)
    .map(rect => ({
      left: rect.left - rootRect.left,
      top: rect.top - rootRect.top,
      width: rect.width,
      height: rect.height,
    }));
  return rects.reduce<ConversationHighlightRect[]>((merged, rect) => {
    const previous = merged.at(-1);
    if (previous && Math.abs(previous.top - rect.top) < 2 && Math.abs(previous.height - rect.height) < 2 && rect.left <= previous.left + previous.width + 3) {
      previous.width = Math.max(previous.width, rect.left + rect.width - previous.left);
    } else {
      merged.push(rect);
    }
    return merged;
  }, []);
}

function conversationSearchRanges(root: HTMLElement, query: string): Range[] {
  if (!query) return [];
  const nodes: Array<{ node: Text; start: number; end: number }> = [];
  let text = '';
  let previousBlock: Element | null | undefined;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (!(node instanceof Text)) {
      if (node instanceof HTMLBRElement) text += '\n';
      continue;
    }
    // Message controls and file summaries are outside the searchable message body.
    if (node.parentElement?.closest('button, footer, .conversation-file-changes, .conversation-message-attachments, .katex, .conversation-mermaid')) continue;
    const block = node.parentElement?.closest('p, pre, td, th, li, h1, h2, h3, h4, h5, h6');
    if (text && block !== previousBlock) text += '\n';
    previousBlock = block;
    const start = text.length;
    text += node.data;
    nodes.push({ node, start, end: text.length });
  }
  // Resolve literal matches in rendered text, including Markdown/syntax spans,
  // without inserting markup into React-owned message nodes.
  const pattern = conversationSearchPattern(query);
  return Array.from(text.matchAll(pattern)).flatMap(match => {
    const start = nodes.find(entry => entry.end > match.index);
    const endOffset = match.index + match[0].length;
    const end = nodes.find(entry => entry.start < endOffset && entry.end >= endOffset);
    if (!start || !end) return [];
    const range = document.createRange();
    range.setStart(start.node, match.index - start.start);
    range.setEnd(end.node, endOffset - end.start);
    return [range];
  });
}

function conversationQuoteRange(root: HTMLElement, quote: string, compactStart?: number): Range | undefined {
  const compactQuote = quote.replace(/\s+/g, '');
  if (!compactQuote) return undefined;
  const characters: Array<{ node: Text; offset: number; value: string }> = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    for (let offset = 0; offset < node.data.length; offset += 1) {
      const value = node.data[offset];
      if (!/\s/.test(value)) characters.push({ node, offset, value });
    }
  }
  const compactText = characters.map(character => character.value).join('');
  const requestedOffset = typeof compactStart === 'number' && Number.isInteger(compactStart) && compactStart >= 0
    ? compactStart
    : undefined;
  const offset = requestedOffset !== undefined && compactText.slice(requestedOffset, requestedOffset + compactQuote.length) === compactQuote
    ? requestedOffset
    : compactText.indexOf(compactQuote);
  if (offset < 0) return undefined;
  const start = characters[offset];
  const end = characters[offset + compactQuote.length - 1];
  if (!start || !end) return undefined;
  const range = document.createRange();
  range.setStart(start.node, start.offset);
  range.setEnd(end.node, end.offset + 1);
  return range;
}

function isPauseInterruption(item: Item): boolean {
  return isPauseInterruptionEvent(item.event);
}

function isManualTaskInterruption(item: Item, taskControl: RuntimeTaskControlSnapshot[]): boolean {
  if (item.event.event_type !== 'ERROR') return false;
  const toolCallId = typeof item.event.payload.tool_call_id === 'string' ? item.event.payload.tool_call_id : '';
  if (!toolCallId) return false;
  return taskControl.some(control => control.tool_call_id === toolCallId && [
    'INTERRUPT_CONFIRMING',
    'INTERRUPT_CONFIRMED',
    'INTERRUPT_CONFIRMATION_FAILED',
    'RUNTIME_REPLACING',
    'RECOVERED',
  ].includes(control.control_state));
}

function terminalRetryStatus(item: Item): ModelRetryStatus {
  const code = String(item.event.payload.error_code ?? '');
  const safeCode = /^(?:[A-Z][A-Za-z0-9]*(?:Error|Exception)|[A-Z][A-Z0-9_]{2,80})$/.test(code)
    ? code
    : '';
  const modelErrorCodes = new Set([
    'BadGatewayError', 'GatewayTimeoutError', 'ServiceUnavailableError', 'ReadTimeout',
    'HTTPStatusError', 'RequestError', 'CloudflareError', 'OpenAIError', 'APIError',
    'BaseLLMException', 'AnthropicError', 'OpenRouterException', 'OllamaError',
  ]);
  const isModelError = code.startsWith('LLM') || modelErrorCodes.has(code);
  const classification = item.event.payload.classification;
  const kind = classification && typeof classification === 'object'
    ? String((classification as Record<string, unknown>).kind ?? '')
    : '';
  const condensationReason = classification && typeof classification === 'object'
    ? String((classification as Record<string, unknown>).reason ?? '')
    : '';
  if (code === 'NoCondensationAvailableException' && kind === 'condensation') {
    return {
      failureKind: new Set(['no_eligible_events', 'insufficient_progress', 'summary_model_failed']).has(condensationReason)
        ? condensationReason
        : 'condensation_unknown',
      final: true,
      modelRole: 'primary',
      subject: 'condensation',
      errorCode: safeCode || undefined,
    };
  }
  const failureKind = code === 'LLMTimeoutError' ? 'timeout'
    : code === 'LLMNoResponseError' ? 'empty_response'
    : code === 'LLMAuthenticationError' ? 'auth'
    : code === 'LLMRateLimitError' ? 'rate_limit'
    : code === 'LLMContextWindowExceedError' ? 'context_limit'
    : code === 'LLMContentPolicyViolationError' ? 'content_policy'
    : code === 'LLMBadRequestError' ? 'config'
    : code === 'LLMServiceUnavailableError' ? 'service_unavailable'
    : kind === 'quota' ? 'quota'
    : kind === 'internal' ? 'internal'
    : kind === 'config' ? 'config'
    : kind === 'auth' ? 'auth'
    : kind === 'rate_limit' ? 'rate_limit'
    : kind === 'transient' ? 'service_unavailable'
    : 'unknown';
  return {
    failureKind,
    final: true,
    modelRole: 'primary',
    subject: isModelError ? 'model' : 'execution',
    errorCode: safeCode || undefined,
  };
}

function ConversationFailure({ item, taskControl = [], retryStatus }: { item: Item; taskControl?: RuntimeTaskControlSnapshot[]; retryStatus?: ModelRetryStatus }) {
  if (isPauseInterruption(item)) return null;
  if (isManualTaskInterruption(item, taskControl)) {
    return <article className="conversation-interruption" data-turn-terminal="true" data-event-id={item.event.id} role="status">
      <Check size={15}/><div><b>本轮已按你的操作停止</b><p>你主动停止了当前 Agent 执行，部分子智能体尚未返回结果，本轮不会继续生成回复。</p><small>子智能体结果未确认</small></div>
    </article>;
  }
  const code = typeof item.event.payload.error_code === 'string' ? item.event.payload.error_code : '';
  // OpenHands 1.42 emitted failed auto-title metadata as a regular terminal
  // ConversationErrorEvent. The runtime patch prevents new events; this is a
  // final rendering safeguard for already-persisted history regardless of the
  // event order or branch projection returned by an older runtime.
  const isLegacyAutoTitleFailure = code === 'NotFoundError'
    && item.content.includes('litellm.NotFoundError')
    && item.content.includes('OpenAIException')
    && item.content.includes('Error code: 404');
  if (isLegacyAutoTitleFailure) return null;
return <div data-turn-terminal="true" data-event-id={item.event.id}><RetryStatus status={retryStatus ?? terminalRetryStatus(item)} errorDetail={item.content}/></div>;
}

export interface ConversationHistoryPrepend {
  id: number;
  scope: string;
  phase: 'capture' | 'restore';
}

export interface ConversationScrollSnapshot {
  scrollTop: number;
  bottomOffset: number;
  followLatest: boolean;
  savedAt: number;
  turnLayouts?: ConversationTurnLayouts;
  expandedProcesses?: ReadonlySet<string>;
}

export const ConversationSurface = memo(function ConversationSurface({ events, isGenerating, isPaused = false, isFailed = false, pausing = false, reconnectingAttempt, reconnectingMaxAttempts = 3, emptyResponseRecoveryActive = false, modelRetryStatus, historyPending = false, cachedHistoryMarkerCount = 0, cachedHistoryUserMessages = [], hasCachedOlderHistory = false, onRequestOlderHistory, onRevealHistoryThrough, conversationScope, referenceLocation, searchLocation, initialScrollSnapshot, onScrollSnapshotChange, historyPrepend, onHistoryAnchorCaptured, onHistoryAnchorRestored, requestStartedAt, requestSubmitting = false, rewritePending = false, condensationPending = false, condensationStartedAt, onRewrite, onFork, onQuoteReply, onOpenAttachment, attachmentImageUrl, onOpenWorkspaceReference, onPreviewCandidateFile, onReviewChanges, onOpenSourceLocation, onOpenWorkspaceFile, onOpenBrowser, onOpenImage, workspaceImageUrl, workspaceRoot, onCreateAnnotation, onSidebarQuestion, goalLocateEventId, onLocateAnnotation, conversationName, onOpenConversationReference, taskControl = [], monitoring, connectionState }: {
  events: OpenHandsConversationEvent[];
  isGenerating: boolean;
  /** Formal native conversation pause state, used only to label unfinished Task actions. */
  isPaused?: boolean;
  /** Formal native error/stuck readiness; never inferred from recoverable tool errors. */
  isFailed?: boolean;
  /** A pause request is pending confirmation from the native Runtime. */
  pausing?: boolean;
  /** FlowWeave is continuing the same native Conversation after a transient gateway error. */
  reconnectingAttempt?: number;
  reconnectingMaxAttempts?: number;
  /** Transient UI only; the persisted corrective event never enters history. */
  emptyResponseRecoveryActive?: boolean;
  /** Actual non-persistent transport retry progress for this binding only. */
  modelRetryStatus?: ModelRetryStatus;
  /** Older native pages are being inserted above the current latest window. */
  historyPending?: boolean;
  /** Lightweight ruler ticks for historical user messages held outside the rendered transcript. */
  cachedHistoryMarkerCount?: number;
  /** Cached user messages (id and content only) for ruler previews, oldest to newest. */
  cachedHistoryUserMessages?: Array<{ id: string; content: string }>;
  hasCachedOlderHistory?: boolean;
  onRequestOlderHistory?: () => void | Promise<void>;
  /** Reveals cached pages until the requested formal user event is rendered. */
  onRevealHistoryThrough?: (eventId: string) => Promise<boolean>;
  /** Binding identity that owns this transcript viewport. */
  conversationScope?: string;
  /** Explicit user navigation, scoped to the referenced binding and formal event. */
  referenceLocation?: AgentConversationReference;
  searchLocation?: ConversationSearchLocation;
  /** In-memory reading position captured before this scoped viewport unmounted. */
  initialScrollSnapshot?: ConversationScrollSnapshot;
  onScrollSnapshotChange?: (scope: string, snapshot: ConversationScrollSnapshot) => void;
  /** Explicitly brackets one scoped historical prepend. */
  historyPrepend?: ConversationHistoryPrepend;
  onHistoryAnchorCaptured?: (transaction: ConversationHistoryPrepend) => void;
  onHistoryAnchorRestored?: (transaction: ConversationHistoryPrepend) => void;
  requestStartedAt?: number;
  requestSubmitting?: boolean;
  rewritePending?: boolean;
  condensationPending?: boolean;
  condensationStartedAt?: number;
  onRewrite?: (eventId: string, content: string) => void;
  onFork?: (eventId: string) => void;
  onQuoteReply?: (eventId: string) => void;
  onOpenAttachment?: (attachment: AgentAttachment) => void;
  attachmentImageUrl?: (attachment: AgentAttachment) => string | undefined;
  onOpenWorkspaceReference?: (reference: AgentWorkspaceReference) => void;
  onPreviewCandidateFile?: (fieldKey: string, relativePath: string) => void;
  onReviewChanges?: (changes: WorkspaceFileChange[]) => void;
  onOpenSourceLocation?: (path: string, line: number) => void;
  /** Returns true only when a Markdown link was handled by the file preview. */
  onOpenWorkspaceFile?: (href: string) => boolean;
  /** Returns true only when a web URL was opened in the workspace browser. */
  onOpenBrowser?: (href: string) => boolean;
  onOpenImage?: (src: string, alt?: string) => void;
  workspaceImageUrl?: (href: string) => string | undefined;
  workspaceRoot?: string | null;
  onCreateAnnotation?: (anchor: { event_id: string; quote: string; compact_start: number }) => void;
  onSidebarQuestion?: (reference: ConversationReference) => void;
  /** Event the person asked to jump to; a folded Goal process opens when it holds that event. */
  goalLocateEventId?: string;
  onLocateAnnotation?: (annotation: AgentConversationAnnotation) => void;
  conversationName?: (bindingId: string | undefined) => string | undefined;
  onOpenConversationReference?: (reference: AgentConversationReference) => void;
  taskControl?: RuntimeTaskControlSnapshot[];
  monitoring?: AgentActivitySummary;
  connectionState?: ConversationConnectionState;
}) {
  const surface = useRef<HTMLElement>(null);
  const turnWindow = useConversationTurnWindow(surface, initialScrollSnapshot?.turnLayouts);
  const content = useRef<HTMLDivElement>(null);
  const shell = useRef<HTMLDivElement>(null);
  const initialPositioned = useRef(false);
  const followLatest = useRef(true);
  const userScrolledAway = useRef(false);
  const scrollInteractionStartY = useRef<number | null>(null);
  const scrollSnapshotFrame = useRef<number | undefined>(undefined);
  const lastVisibleScrollTop = useRef(initialScrollSnapshot?.scrollTop ?? 0);
  const scrollInteractionTowardLatest = useRef(false);
  const scrollbarVisibilityTimer = useRef<number | undefined>(undefined);
  const automaticScrollFrame = useRef<number | undefined>(undefined);
  const messageNavigation = useRef<HTMLElement>(null);
  const messageNavigationAtLatest = useRef(true);
  const messageNavigationScope = useRef<string | undefined>(undefined);
  const messageNavigationFrame = useRef<number | undefined>(undefined);
  const messageNavigationAutoScrollFrame = useRef<number | undefined>(undefined);
  const messageNavigationPreviewIndex = useRef<number | undefined>(undefined);
  const messageNavigationPointerY = useRef<number | undefined>(undefined);
  const messageNavigationDragPointerId = useRef<number | undefined>(undefined);
  const messageNavigationDragCapture = useRef<HTMLElement | undefined>(undefined);
  const messageNavigationDragStartY = useRef<number | undefined>(undefined);
  const messageNavigationDragMoved = useRef(false);
  const messageNavigationSuppressClick = useRef(false);
  const messageNavigationLocatedIndex = useRef<number | undefined>(undefined);
  const messageNavigationStyledButtons = useRef<Set<HTMLButtonElement>>(new Set());
  const historyRequestPending = useRef(false);
  const queuedHistoryTargetEventId = useRef<string | undefined>(undefined);
  const selectionReferenceFrame = useRef<number | undefined>(undefined);
  const historyAnchor = useRef<{
    id: number;
    scope: string;
    bottomOffset: number;
    element?: HTMLElement;
    offset?: number;
  } | undefined>(undefined);
  const previousContentSignal = useRef<ReadonlyArray<readonly [string, string]>>([]);
  const copyResetTimer = useRef<number | undefined>(undefined);
  const referenceHighlightTimer = useRef<number | undefined>(undefined);
  const referenceLocationPending = useRef(false);
  const searchLocationPending = useRef(false);
  const previousSearchTarget = useRef<string | undefined>(undefined);
  const rewriteEditor = useRef<HTMLTextAreaElement>(null);
  const [isAtLatest, setIsAtLatest] = useState(true);
  const [editingEventId, setEditingEventId] = useState<string>();
  const [editingContent, setEditingContent] = useState('');
  const [rewriteEditorOverflowing, setRewriteEditorOverflowing] = useState(false);
  const [copiedEventId, setCopiedEventId] = useState<string>();
  const [userNavigationTarget, setUserNavigationTarget] = useState<{ eventId: string; behavior: ScrollBehavior; located?: boolean }>();
  const [condensationElapsed, setCondensationElapsed] = useState(0);
  const [expandedCompletedProcesses, setExpandedCompletedProcesses] = useState<ReadonlySet<string>>(() => initialScrollSnapshot?.expandedProcesses ?? new Set());
  const [messagePreview, setMessagePreview] = useState<{ id: string; content: string; index: number; top: number }>();
  const [selectedReference, setSelectedReference] = useState<{ reference: ConversationAnnotationReference; range: Range }>();
  const [viewingReference, setViewingReference] = useState<AgentConversationReference>();
  const [highlightedReference, setHighlightedReference] = useState<ConversationTextHighlight>();
  const [referenceHighlightRects, setReferenceHighlightRects] = useState<ConversationHighlightRect[]>([]);
  const [searchHighlightRects, setSearchHighlightRects] = useState<Array<ConversationHighlightRect & { active: boolean; eventId: string; matchIndex: number }>>([]);
  const keepRewriteEditorVisible = useCallback(() => {
    const editor = rewriteEditor.current;
    const viewport = surface.current;
    if (!editor || !viewport) return;
    const form = editor.closest<HTMLElement>('.conversation-message-edit');
    if (!form) return;
    const viewportBounds = viewport.getBoundingClientRect();
    const formBounds = form.getBoundingClientRect();
    const bottomOverflow = formBounds.bottom - (viewportBounds.bottom - 8);
    const topOverflow = viewportBounds.top + 8 - formBounds.top;
    if (bottomOverflow > 0) viewport.scrollTop += bottomOverflow;
    else if (topOverflow > 0) viewport.scrollTop -= topOverflow;
  }, []);
  useLayoutEffect(() => {
    if (!editingEventId) return;
    const editor = rewriteEditor.current;
    if (!editor) return;
    followLatest.current = false;
    userScrolledAway.current = true;
    editor.focus({ preventScroll: true });
    editor.setSelectionRange(editor.value.length, editor.value.length);
  }, [editingEventId]);
  useLayoutEffect(() => {
    if (!editingEventId) return;
    const editor = rewriteEditor.current;
    if (!editor) return;
    editor.style.height = 'auto';
    const overflowing = editor.scrollHeight > 240;
    editor.style.height = `${Math.min(editor.scrollHeight, 240)}px`;
    if (!overflowing && editor.scrollTop !== 0) editor.scrollTop = 0;
    setRewriteEditorOverflowing(overflowing);
    keepRewriteEditorVisible();
    const frame = window.requestAnimationFrame(keepRewriteEditorVisible);
    return () => window.cancelAnimationFrame(frame);
  }, [editingContent, editingEventId, keepRewriteEditorVisible]);

  // Pausing a tool makes OpenHands emit one synthetic AgentErrorEvent. Keep
  // it as a formal process boundary, but itemsFor() suppresses its redundant
  // error row from the transcript.
  const visibleEvents = useMemo(
    () => events.map(projectFlowWeaveMessageContext),
    [events],
  );
  const turns = useMemo(() => turnsFor(visibleEvents), [visibleEvents]);
  const answeredQuestions = useMemo(() => answeredQuestionsByAction(visibleEvents as never), [visibleEvents]);
  const eventIndex = useMemo(() => turnEventIndex(events), [events]);
  const lastReplyTurnIndex = useMemo(() => turns.reduce((last, turn, index) => turn.assistant ? index : last, -1), [turns]);
  const pinnedEventIds = new Set([
    editingEventId, goalLocateEventId, highlightedReference?.eventId, userNavigationTarget?.eventId,
    referenceLocation && referenceLocation.source_binding_id === conversationScope ? referenceLocation.event_id : undefined,
    searchLocation && searchLocation.bindingId === conversationScope ? searchLocation.eventId : undefined,
  ].filter((id): id is string => Boolean(id)));
  const pinnedTurnIds = new Set(turns.filter(turn => pinnedEventIds.has(turn.id)
    || turn.activity.some(item => pinnedEventIds.has(item.event.id))
    || turn.replies?.some(item => pinnedEventIds.has(item.event.id))).map(turn => turn.id));
  const latestGoalStatus = useMemo(() => [...visibleEvents].reverse().find(event => event.payload.goal_status)?.payload.goal_status, [visibleEvents]);
  const revealEventIds = EMPTY_EVENT_IDS;
  // Locating an event that sits inside a folded Goal process opens that process and keeps it
  // open (the locate target itself is cleared as soon as the jump lands).
  useEffect(() => {
    const locateEventId = goalLocateEventId ?? highlightedReference?.eventId;
    if (!locateEventId) return;
    // A jump is the reader leaving the bottom on purpose: stop following the latest content,
    // otherwise the alignment that runs when the process unfolds drags the page back down.
    followLatest.current = false;
    userScrolledAway.current = true;
    setIsAtLatest(false);
    const owner = turns.find(turn => turn.activity.some(item => item.event.id === locateEventId));
    if (!owner) return;
    const key = `${conversationScope ?? 'conversation'}:${owner.renderKey}`;
    setExpandedCompletedProcesses(current => current.has(key) ? current : new Set(current).add(key));
  }, [conversationScope, goalLocateEventId, highlightedReference?.eventId, turns]);
  const contentGrowthSignal = useMemo(
    () => visibleEvents.map(event => [event.id, eventContentSignature(event)] as const),
    [visibleEvents],
  );
  const avatarSlots = useMemo(() => subagentAvatarSlots(visibleEvents), [visibleEvents]);
  const userMessageNavigation = useMemo<UserMessageNavigationItem[]>(() => {
    const rendered = turns.flatMap(turn => turn.user ? [{
      id: turn.user.event.id,
      content: turn.user.content,
      cached: false,
    }] : []);
    const renderedIds = new Set(rendered.map(message => message.id));
    // Project only user-message previews. Older process/reply DOM stays deferred,
    // and overlapping pages must not duplicate already-rendered formal messages.
    // Upstream already extracted user messages with id and content, no sorting needed.
    const cached = cachedHistoryUserMessages.flatMap(message =>
      renderedIds.has(message.id) ? [] : [{ ...message, cached: true }]
    );
    return [...cached, ...rendered];
  }, [cachedHistoryUserMessages, turns]);
  useLayoutEffect(() => {
    const navigation = messageNavigation.current;
    if (!navigation) return;
    if (messageNavigationScope.current !== conversationScope) {
      messageNavigationScope.current = conversationScope;
      messageNavigationAtLatest.current = true;
    }
    const alignWithLatestMessage = () => {
      if (messageNavigationAtLatest.current) navigation.scrollTop = navigation.scrollHeight;
    };
    alignWithLatestMessage();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(alignWithLatestMessage);
    observer.observe(navigation);
    const list = navigation.firstElementChild;
    if (list) observer.observe(list);
    return () => observer.disconnect();
  }, [conversationScope, userMessageNavigation.length]);
  const handleMessageNavigationScroll = useCallback(() => {
    const navigation = messageNavigation.current;
    if (!navigation) return;
    messageNavigationAtLatest.current = navigation.scrollHeight - navigation.scrollTop - navigation.clientHeight <= 1;
  }, []);
  const alignWithLatest = useCallback(() => {
    const element = surface.current;
    if (!element?.clientHeight) return;
    const target = Math.max(0, element.scrollHeight - element.clientHeight);
    if (Math.abs(element.scrollTop - target) <= 1) return;
    // Direct assignment is immediate and does not inherit page-level smooth
    // scrolling. Automatic transcript updates must not start an animation
    // that can compete with a user who starts reading history.
    element.scrollTop = target;
  }, []);
  const scrollToLatest = useCallback(() => {
    if (automaticScrollFrame.current !== undefined) {
      window.cancelAnimationFrame(automaticScrollFrame.current);
      automaticScrollFrame.current = undefined;
    }
    userScrolledAway.current = false;
    followLatest.current = true;
    setIsAtLatest(true);
    // This is an explicit user action, but it must still be immediate. A
    // smooth journey emits intermediate scroll events; those look exactly
    // like a user leaving the bottom and can stop a long transcript halfway.
    alignWithLatest();
    // Keep the bottom anchor after the click-triggered layout settles. This
    // also covers Markdown/image layout that changes in the same frame.
    automaticScrollFrame.current = window.requestAnimationFrame(() => {
      automaticScrollFrame.current = undefined;
      if (followLatest.current && !userScrolledAway.current) alignWithLatest();
    });
  }, [alignWithLatest]);
  const locateUserMessage = useCallback((eventId: string, behavior: ScrollBehavior = 'smooth') => {
    const element = surface.current;
    const target = element?.querySelectorAll<HTMLElement>('[data-user-event-id]');
    const message = Array.from(target ?? []).find(item => item.dataset.userEventId === eventId);
    if (!element) return false;
    if (!message) {
      if (!turns.some(turn => turn.user?.event.id === eventId)) return false;
      setUserNavigationTarget(current => current?.eventId === eventId ? current : { eventId, behavior });
      return true;
    }
    const top = message.getBoundingClientRect().top - element.getBoundingClientRect().top + element.scrollTop - 18;
    userScrolledAway.current = true;
    followLatest.current = false;
    element.scrollTo({ top: Math.max(0, top), behavior });
    return true;
  }, [turns]);
  useLayoutEffect(() => {
    if (!userNavigationTarget || userNavigationTarget.located) return;
    if (locateUserMessage(userNavigationTarget.eventId, userNavigationTarget.behavior)) {
      setUserNavigationTarget(current => current ? { ...current, located: true } : current);
    }
  }, [locateUserMessage, userNavigationTarget]);
  const requestOlderHistory = useCallback((eventId?: string) => {
    if (eventId) queuedHistoryTargetEventId.current = eventId;
    if (historyRequestPending.current) return;
    const reveal = () => {
      const targetEventId = queuedHistoryTargetEventId.current;
      queuedHistoryTargetEventId.current = undefined;
      const request = targetEventId && onRevealHistoryThrough
        ? onRevealHistoryThrough(targetEventId)
        : hasCachedOlderHistory && onRequestOlderHistory
          ? onRequestOlderHistory()
          : undefined;
      if (!request) return Promise.resolve(false);
      return Promise.resolve(request).then(revealed => {
        if (targetEventId && revealed !== false) locateUserMessage(targetEventId, 'auto');
        return revealed;
      });
    };
    historyRequestPending.current = true;
    void reveal().finally(() => {
      historyRequestPending.current = false;
      if (queuedHistoryTargetEventId.current) requestOlderHistory();
    });
  }, [hasCachedOlderHistory, locateUserMessage, onRequestOlderHistory, onRevealHistoryThrough]);
  const updateScrollPosition = useCallback(() => {
    const element = surface.current;
    if (!element?.clientHeight) return;
    const revealWindow = Math.max(HISTORY_REVEAL_WINDOW_MIN_PX, element.clientHeight * HISTORY_REVEAL_WINDOW_VIEWPORT_RATIO);
    if (element.scrollTop <= revealWindow) requestOlderHistory();
    const atLatest = element.scrollHeight - element.scrollTop - element.clientHeight <= 16;
    // Button visibility reflects geometry independently of scroll ownership:
    // one gesture can emit many scroll events after its capture handler ran.
    setIsAtLatest(atLatest);
    // Scroll events also occur when layout and direct scrollTop assignments
    // settle. They do not establish reading intent. Only the capture handlers
    // below can leave or resume follow mode.
    if (atLatest && (!userScrolledAway.current || scrollInteractionTowardLatest.current)) {
      userScrolledAway.current = false;
      followLatest.current = true;
    }
  }, [requestOlderHistory]);
  useEffect(() => {
    // Short transcripts may never emit a meaningful scroll event. Re-evaluate
    // the same reveal window when cached history or rendered content changes.
    updateScrollPosition();
  }, [cachedHistoryMarkerCount, conversationScope, hasCachedOlderHistory, historyPending, updateScrollPosition, visibleEvents.length]);
  const stopFollowingLatest = useCallback(() => {
    if (automaticScrollFrame.current !== undefined) {
      window.cancelAnimationFrame(automaticScrollFrame.current);
      automaticScrollFrame.current = undefined;
    }
    const element = surface.current;
    if (element) {
      // Cancel a pending browser smooth-scroll before it can retake the
      // viewport while the user is trying to move upward.
      element.scrollTo({ top: element.scrollTop, behavior: 'auto' });
    }
    userScrolledAway.current = true;
    followLatest.current = false;
    if (element) setIsAtLatest(element.scrollHeight - element.scrollTop - element.clientHeight <= 16);
  }, []);
  const highlightReferenceText = useCallback((highlight: ConversationTextHighlight) => {
    if (referenceHighlightTimer.current) window.clearTimeout(referenceHighlightTimer.current);
    referenceHighlightTimer.current = undefined;
    referenceLocationPending.current = true;
    setReferenceHighlightRects([]);
    setHighlightedReference(highlight);
  }, []);
  useLayoutEffect(() => {
    if (!referenceLocation || referenceLocation.source_binding_id !== conversationScope) return;
    stopFollowingLatest();
    highlightReferenceText({
      eventId: referenceLocation.event_id,
      quote: referenceLocation.content,
      compactStart: referenceLocation.selection?.compact_start,
      fallbackToEvent: true,
    });
  }, [conversationScope, highlightReferenceText, referenceLocation, stopFollowingLatest]);
  const updateReferenceHighlight = useCallback(() => {
    const element = surface.current;
    const highlightRoot = content.current;
    if (!highlightedReference || !element || !highlightRoot) return false;
    const target = Array.from(element.querySelectorAll<HTMLElement>('[data-conversation-event-id]'))
      .find(item => item.dataset.conversationEventId === highlightedReference.eventId);
    if (!target) return false;
    for (let parent = target.parentElement?.closest('details'); parent; parent = parent.parentElement?.closest('details')) parent.open = true;
    let range = conversationQuoteRange(target, highlightedReference.quote, highlightedReference.compactStart);
    if (!range && highlightedReference.fallbackToEvent) {
      // Whole-conversation drag references carry a title rather than a quote.
      // Their explicit formal event ID still provides an exact navigation target.
      range = document.createRange();
      range.selectNodeContents(target);
    }
    if (!range) return false;
    const rects = conversationHighlightRects(range, highlightRoot);
    if (!rects.length) return false;
    setReferenceHighlightRects(rects);
    if (referenceLocationPending.current) {
      const sourceRect = range.getBoundingClientRect();
      const surfaceRect = element.getBoundingClientRect();
      const top = sourceRect.top - surfaceRect.top + element.scrollTop - 28;
      element.scrollTo({ top: Math.max(0, top), behavior: 'auto' });
      referenceLocationPending.current = false;
    }
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
    if (!referenceHighlightTimer.current) {
      const selectedText = range.toString();
      referenceHighlightTimer.current = window.setTimeout(() => {
        setHighlightedReference(current => current === highlightedReference ? undefined : current);
        setReferenceHighlightRects([]);
        if (window.getSelection()?.toString() === selectedText) window.getSelection()?.removeAllRanges();
        referenceHighlightTimer.current = undefined;
      }, 1_500);
    }
    return true;
  }, [highlightedReference]);
  // Search has its own persistent overlay. Quote/annotation navigation may still
  // use the existing transient selection without clearing the other matches.
  useLayoutEffect(() => {
    const target = searchLocation && searchLocation.bindingId === conversationScope
      ? JSON.stringify([conversationScope, searchLocation.query, searchLocation.eventId, searchLocation.matchIndex, searchLocation.navigationId])
      : undefined;
    if (target !== previousSearchTarget.current) {
      previousSearchTarget.current = target;
      searchLocationPending.current = Boolean(target);
      if (target) stopFollowingLatest();
    }
  }, [conversationScope, searchLocation, stopFollowingLatest]);
  const updateSearchHighlights = useCallback(() => {
    const element = surface.current;
    const highlightRoot = content.current;
    if (!searchLocation || searchLocation.bindingId !== conversationScope || !element || !highlightRoot) {
      setSearchHighlightRects(current => current.length ? [] : current);
      return;
    }
    const eventIds = new Set(searchLocation.eventIds);
    const rects: Array<ConversationHighlightRect & { active: boolean; eventId: string; matchIndex: number }> = [];
    let activeRange: Range | undefined;
    for (const target of element.querySelectorAll<HTMLElement>('[data-conversation-event-id]')) {
      const eventId = target.dataset.conversationEventId!;
      if (!eventIds.has(eventId)) continue;
      if (eventId === searchLocation.eventId && searchLocationPending.current) {
        for (let parent = target.parentElement?.closest('details'); parent; parent = parent.parentElement?.closest('details')) parent.open = true;
      }
      conversationSearchRanges(target, searchLocation.query).forEach((range, matchIndex) => {
        const active = eventId === searchLocation.eventId && matchIndex === searchLocation.matchIndex;
        if (active) activeRange = range;
        rects.push(...conversationHighlightRects(range, highlightRoot).map(rect => ({ ...rect, active, eventId, matchIndex })));
      });
    }
    setSearchHighlightRects(rects);
    if (activeRange && searchLocationPending.current && activeRange.getClientRects().length) {
      const top = activeRange.getBoundingClientRect().top - element.getBoundingClientRect().top + element.scrollTop - 28;
      element.scrollTo({ top: Math.max(0, top), behavior: 'auto' });
      searchLocationPending.current = false;
    }
  }, [conversationScope, searchLocation]);
  useEffect(() => () => {
    if (referenceHighlightTimer.current) window.clearTimeout(referenceHighlightTimer.current);
  }, []);
  useLayoutEffect(() => {
    updateReferenceHighlight();
    updateSearchHighlights();
  }, [events, updateReferenceHighlight, updateSearchHighlights]);
  useEffect(() => {
    if ((!highlightedReference && !searchLocation) || !content.current) return;
    const highlightRoot = content.current;
    let updateFrame: number | undefined;
    const scheduleUpdate = () => {
      if (updateFrame !== undefined) return;
      updateFrame = window.requestAnimationFrame(() => {
        updateFrame = undefined;
        updateReferenceHighlight();
        updateSearchHighlights();
      });
    };
    const mutationObserver = new MutationObserver(mutations => {
      if (mutations.some(mutation => !(mutation.target instanceof Element ? mutation.target : mutation.target.parentElement)?.closest('.conversation-reference-highlights'))) scheduleUpdate();
    });
    mutationObserver.observe(highlightRoot, { childList: true, subtree: true, characterData: true });
    const resizeObserver = typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(scheduleUpdate);
    resizeObserver?.observe(highlightRoot);
    window.addEventListener('resize', scheduleUpdate);
    highlightRoot.addEventListener('scroll', scheduleUpdate, true);
    return () => {
      mutationObserver.disconnect();
      resizeObserver?.disconnect();
      window.removeEventListener('resize', scheduleUpdate);
      highlightRoot.removeEventListener('scroll', scheduleUpdate, true);
      if (updateFrame !== undefined) window.cancelAnimationFrame(updateFrame);
    };
  }, [highlightedReference, searchLocation, updateReferenceHighlight, updateSearchHighlights]);
  const locateTextAnnotation = useCallback((annotation: AgentConversationAnnotation) => {
    // Text anchors belong to this transcript. Resolving them here avoids the
    // FlowNode route's outer grid from becoming an accidental scroll target.
    const eventId = annotation.anchor.event_id;
    if (typeof eventId !== 'string' || !surface.current) return false;
    const quote = typeof annotation.anchor.quote === 'string' ? annotation.anchor.quote.trim() : '';
    const compactStart = typeof annotation.anchor.compact_start === 'number' ? annotation.anchor.compact_start : undefined;
    stopFollowingLatest();
    highlightReferenceText({ eventId, quote, compactStart });
    return true;
  }, [highlightReferenceText, stopFollowingLatest]);
  const locateAnnotation = useCallback((annotation: AgentConversationAnnotation) => {
    if (annotation.anchor_kind === 'CONVERSATION_TEXT' && locateTextAnnotation(annotation)) return;
    stopFollowingLatest();
    onLocateAnnotation?.(annotation);
  }, [locateTextAnnotation, onLocateAnnotation, stopFollowingLatest]);
  useEffect(() => {
    const locate = (event: Event) => {
      const annotation = (event as CustomEvent<AgentConversationAnnotation>).detail;
      if (annotation?.anchor_kind === 'CONVERSATION_TEXT') locateTextAnnotation(annotation);
    };
    window.addEventListener('flowweave:locate-conversation-annotation', locate);
    return () => window.removeEventListener('flowweave:locate-conversation-annotation', locate);
  }, [locateTextAnnotation]);
  const scrollToUserMessage = useCallback((eventId: string, behavior: ScrollBehavior = 'smooth') => {
    locateUserMessage(eventId, behavior);
  }, [locateUserMessage]);
  const showMessagePreview = useCallback((message: UserMessageNavigationItem, index: number, target: HTMLElement) => {
    const shellBounds = shell.current?.getBoundingClientRect();
    const targetBounds = target.getBoundingClientRect();
    if (!shellBounds) return;
    setMessagePreview({
      id: message.id,
      content: message.content,
      index,
      top: targetBounds.top - shellBounds.top + targetBounds.height / 2,
    });
  }, []);
  const clearMessageNavigationPreview = useCallback(() => {
    if (messageNavigationFrame.current !== undefined) {
      window.cancelAnimationFrame(messageNavigationFrame.current);
      messageNavigationFrame.current = undefined;
    }
    messageNavigationPreviewIndex.current = undefined;
    messageNavigationPointerY.current = undefined;
    messageNavigationStyledButtons.current.forEach(button => {
      button.style.removeProperty('--message-index-proximity');
      button.style.removeProperty('--message-index-proximity-percent');
      button.style.removeProperty('--message-index-width');
      button.style.removeProperty('--message-index-opacity');
      button.style.removeProperty('--message-index-halo');
    });
    messageNavigationStyledButtons.current.clear();
    setMessagePreview(undefined);
  }, []);
  const updateMessageNavigationPreview = useCallback((clientY: number) => {
    const buttons = Array.from(messageNavigation.current?.querySelectorAll<HTMLButtonElement>('button') ?? []);
    if (!buttons.length) return undefined;
    const firstBounds = buttons[0].getBoundingClientRect();
    const lastBounds = buttons.at(-1)?.getBoundingClientRect() ?? firstBounds;
    const firstCenter = firstBounds.top + firstBounds.height / 2;
    const lastCenter = lastBounds.top + lastBounds.height / 2;
    const pointerIndex = buttons.length === 1 || firstCenter === lastCenter
      ? 0
      : Math.max(0, Math.min(buttons.length - 1, (clientY - firstCenter) / (lastCenter - firstCenter) * (buttons.length - 1)));
    const styledButtons = new Set<HTMLButtonElement>();
    const firstStyledIndex = Math.max(0, Math.ceil(pointerIndex - 2));
    const lastStyledIndex = Math.min(buttons.length - 1, Math.floor(pointerIndex + 2));
    for (let index = firstStyledIndex; index <= lastStyledIndex; index += 1) {
      const button = buttons[index];
      const proximity = Math.max(0, 1 - Math.abs(index - pointerIndex) / 2);
      if (!proximity) continue;
      styledButtons.add(button);
      button.style.setProperty('--message-index-proximity', proximity.toFixed(3));
      button.style.setProperty('--message-index-proximity-percent', `${Math.round(proximity * 100)}%`);
      button.style.setProperty('--message-index-width', `${8 + 7 * proximity}px`);
      button.style.setProperty('--message-index-opacity', `${0.62 + 0.38 * proximity}`);
      button.style.setProperty('--message-index-halo', `${3 * proximity}px`);
    }
    messageNavigationStyledButtons.current.forEach(button => {
      if (styledButtons.has(button)) return;
      button.style.removeProperty('--message-index-proximity');
      button.style.removeProperty('--message-index-proximity-percent');
      button.style.removeProperty('--message-index-width');
      button.style.removeProperty('--message-index-opacity');
      button.style.removeProperty('--message-index-halo');
    });
    messageNavigationStyledButtons.current = styledButtons;
    const previewIndex = Math.max(0, Math.min(userMessageNavigation.length - 1, Math.round(pointerIndex)));
    const previewTarget = buttons[previewIndex];
    const previewMessage = userMessageNavigation[previewIndex];
    if (!previewTarget || !previewMessage) return undefined;
    if (messageNavigationPreviewIndex.current !== previewIndex) {
      messageNavigationPreviewIndex.current = previewIndex;
      showMessagePreview(previewMessage, previewIndex, previewTarget);
    }
    return previewIndex;
  }, [showMessagePreview, userMessageNavigation]);
  const updateMessageNavigationPointer = useCallback((clientY: number) => {
    const index = updateMessageNavigationPreview(clientY);
    if (index === undefined || !messageNavigationDragMoved.current || messageNavigationLocatedIndex.current === index) return;
    const message = userMessageNavigation[index];
    if (!message) return;
    messageNavigationLocatedIndex.current = index;
    if (message.cached) requestOlderHistory(message.id);
    else scrollToUserMessage(message.id, 'auto');
  }, [requestOlderHistory, scrollToUserMessage, updateMessageNavigationPreview, userMessageNavigation]);
  const scheduleMessageNavigationPointerUpdate = useCallback(() => {
    if (messageNavigationFrame.current !== undefined) return;
    messageNavigationFrame.current = window.requestAnimationFrame(() => {
      messageNavigationFrame.current = undefined;
      const clientY = messageNavigationPointerY.current;
      if (clientY !== undefined) updateMessageNavigationPointer(clientY);
    });
  }, [updateMessageNavigationPointer]);
  const startMessageNavigationAutoScroll = useCallback(() => {
    if (messageNavigationAutoScrollFrame.current !== undefined) return;
    const step = () => {
      messageNavigationAutoScrollFrame.current = undefined;
      const navigation = messageNavigation.current;
      const clientY = messageNavigationPointerY.current;
      if (!navigation || clientY === undefined || messageNavigationDragPointerId.current === undefined || !messageNavigationDragMoved.current) return;
      const bounds = navigation.getBoundingClientRect();
      const edgeSize = bounds.height / 4;
      const topStrength = edgeSize > 0 ? Math.max(0, Math.min(1, (bounds.top + edgeSize - clientY) / edgeSize)) : 0;
      const bottomStrength = edgeSize > 0 ? Math.max(0, Math.min(1, (clientY - (bounds.bottom - edgeSize)) / edgeSize)) : 0;
      const delta = bottomStrength > 0 ? Math.max(1, bottomStrength * 12) : topStrength > 0 ? -Math.max(1, topStrength * 12) : 0;
      if (!delta) return;
      const previousScrollTop = navigation.scrollTop;
      navigation.scrollTop += delta;
      updateMessageNavigationPointer(clientY);
      if (navigation.scrollTop !== previousScrollTop) messageNavigationAutoScrollFrame.current = window.requestAnimationFrame(step);
    };
    messageNavigationAutoScrollFrame.current = window.requestAnimationFrame(step);
  }, [updateMessageNavigationPointer]);
  const handleMessageNavigationPointerMove = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    messageNavigationPointerY.current = event.clientY;
    if (messageNavigationDragPointerId.current === event.pointerId && messageNavigationDragStartY.current !== undefined
      && Math.abs(event.clientY - messageNavigationDragStartY.current) > 2) {
      messageNavigationDragMoved.current = true;
    }
    scheduleMessageNavigationPointerUpdate();
    if (messageNavigationDragMoved.current) startMessageNavigationAutoScroll();
  }, [scheduleMessageNavigationPointerUpdate, startMessageNavigationAutoScroll]);
  const handleMessageNavigationPointerDown = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    event.preventDefault();
    messageNavigationDragPointerId.current = event.pointerId;
    messageNavigationDragCapture.current = event.currentTarget;
    messageNavigationDragStartY.current = event.clientY;
    messageNavigationDragMoved.current = false;
    messageNavigationSuppressClick.current = false;
    messageNavigationLocatedIndex.current = undefined;
    messageNavigationPointerY.current = event.clientY;
    event.currentTarget.setPointerCapture(event.pointerId);
    scheduleMessageNavigationPointerUpdate();
  }, [scheduleMessageNavigationPointerUpdate]);
  const finishMessageNavigationDrag = useCallback((event: ReactPointerEvent<HTMLElement>, cancelled = false) => {
    if (messageNavigationDragPointerId.current !== event.pointerId) return;
    const moved = messageNavigationDragMoved.current;
    if (!cancelled && !moved) {
      const index = updateMessageNavigationPreview(event.clientY);
      const message = index === undefined ? undefined : userMessageNavigation[index];
      if (message?.cached) requestOlderHistory(message.id);
      else if (message) scrollToUserMessage(message.id);
    }
    const capture = messageNavigationDragCapture.current;
    if (capture?.hasPointerCapture(event.pointerId)) capture.releasePointerCapture(event.pointerId);
    messageNavigationSuppressClick.current = !cancelled;
    messageNavigationDragPointerId.current = undefined;
    messageNavigationDragCapture.current = undefined;
    messageNavigationDragStartY.current = undefined;
    messageNavigationDragMoved.current = false;
    messageNavigationLocatedIndex.current = undefined;
    if (messageNavigationAutoScrollFrame.current !== undefined) {
      window.cancelAnimationFrame(messageNavigationAutoScrollFrame.current);
      messageNavigationAutoScrollFrame.current = undefined;
    }
    window.setTimeout(() => { messageNavigationSuppressClick.current = false; }, 0);
  }, [requestOlderHistory, scrollToUserMessage, updateMessageNavigationPreview, userMessageNavigation]);
  const handleMessageNavigationPointerLeave = useCallback(() => {
    if (messageNavigationDragPointerId.current === undefined) clearMessageNavigationPreview();
  }, [clearMessageNavigationPreview]);
  const showScrollbarTemporarily = useCallback(() => {
    const element = surface.current;
    if (!element) return;
    element.classList.add('scrollbar-visible');
    if (scrollbarVisibilityTimer.current !== undefined) window.clearTimeout(scrollbarVisibilityTimer.current);
    scrollbarVisibilityTimer.current = window.setTimeout(() => {
      surface.current?.classList.remove('scrollbar-visible');
      scrollbarVisibilityTimer.current = undefined;
    }, 700);
  }, []);
  useEffect(() => () => {
    if (scrollbarVisibilityTimer.current !== undefined) window.clearTimeout(scrollbarVisibilityTimer.current);
  }, []);
  const captureScrollSnapshot = useCallback(() => {
    const element = surface.current;
    if (!conversationScope || !element?.clientHeight) return;
    lastVisibleScrollTop.current = element.scrollTop;
    onScrollSnapshotChange?.(conversationScope, {
      scrollTop: element.scrollTop,
      bottomOffset: element.scrollHeight - element.scrollTop,
      followLatest: followLatest.current && !userScrolledAway.current,
      savedAt: Date.now(),
      turnLayouts: turnWindow.layouts,
      expandedProcesses: expandedCompletedProcesses,
    });
  }, [conversationScope, expandedCompletedProcesses, onScrollSnapshotChange, turnWindow.layouts]);
  const scheduleScrollSnapshot = useCallback(() => {
    if (!conversationScope || !onScrollSnapshotChange || scrollSnapshotFrame.current !== undefined) return;
    scrollSnapshotFrame.current = window.requestAnimationFrame(() => {
      scrollSnapshotFrame.current = undefined;
      captureScrollSnapshot();
    });
  }, [captureScrollSnapshot, conversationScope, onScrollSnapshotChange]);
  useLayoutEffect(() => () => {
    if (scrollSnapshotFrame.current !== undefined) window.cancelAnimationFrame(scrollSnapshotFrame.current);
    captureScrollSnapshot();
  }, [captureScrollSnapshot]);
  const handleScroll = useCallback(() => {
    if (!surface.current?.clientHeight) return;
    lastVisibleScrollTop.current = surface.current.scrollTop;
    updateScrollPosition();
    scrollInteractionTowardLatest.current = false;
    scheduleScrollSnapshot();
  }, [scheduleScrollSnapshot, updateScrollPosition]);
  const scheduleLatestAlignment = useCallback(() => {
    if (!followLatest.current || userScrolledAway.current || automaticScrollFrame.current !== undefined) return;
    automaticScrollFrame.current = window.requestAnimationFrame(() => {
      automaticScrollFrame.current = undefined;
      if (followLatest.current && !userScrolledAway.current) alignWithLatest();
    });
  }, [alignWithLatest]);
  const handleNativeContentToggle = useCallback(() => {
    // Native <details> changes do not necessarily re-render React. Queue the
    // alignment with other content growth so one layout change writes once.
    scheduleLatestAlignment();
  }, [scheduleLatestAlignment]);
  useEffect(() => {
    const observedContent = content.current;
    if (!observedContent) return;
    observedContent.addEventListener('toggle', handleNativeContentToggle, true);
    return () => observedContent.removeEventListener('toggle', handleNativeContentToggle, true);
  }, [handleNativeContentToggle]);
  useLayoutEffect(() => {
    const element = surface.current;
    if (!element || !historyPrepend || historyPrepend.scope !== conversationScope) return;
    if (historyPrepend.phase === 'capture') {
      if (historyAnchor.current?.id === historyPrepend.id) return;
      const surfaceBounds = element.getBoundingClientRect();
      const anchorElement = Array.from(element.querySelectorAll<HTMLElement>('[data-conversation-event-id], .conversation-activity-row'))
        .find(candidate => candidate.getBoundingClientRect().bottom > surfaceBounds.top);
      historyAnchor.current = {
        id: historyPrepend.id,
        scope: historyPrepend.scope,
        bottomOffset: element.scrollHeight - element.scrollTop,
        element: anchorElement,
        offset: anchorElement
          ? anchorElement.getBoundingClientRect().top - surfaceBounds.top
          : undefined,
      };
      onHistoryAnchorCaptured?.(historyPrepend);
      return;
    }
    const anchor = historyAnchor.current;
    if (!anchor || anchor.id !== historyPrepend.id || anchor.scope !== historyPrepend.scope) return;
    if (followLatest.current && !userScrolledAway.current) {
      alignWithLatest();
    } else if (anchor.element?.isConnected && anchor.offset !== undefined) {
      // A live event can append while this historical page is in flight. An
      // element anchor isolates the prepend correction from that tail growth,
      // keeping the exact row the reader was looking at in the same place.
      const surfaceBounds = element.getBoundingClientRect();
      element.scrollTop += anchor.element.getBoundingClientRect().top - surfaceBounds.top - anchor.offset;
    } else {
      // A replaced event is unusual, but retaining the previous offset is a
      // better fallback than leaving the prepend to move the reader.
      element.scrollTop = Math.max(0, element.scrollHeight - anchor.bottomOffset);
    }
    historyAnchor.current = undefined;
    onHistoryAnchorRestored?.(historyPrepend);
  }, [alignWithLatest, conversationScope, historyPrepend, onHistoryAnchorCaptured, onHistoryAnchorRestored]);
  useLayoutEffect(() => {
    const element = surface.current;
    if (!element || initialPositioned.current || !initialScrollSnapshot || !(turns.length || isGenerating)) return;
    initialPositioned.current = true;
    if (initialScrollSnapshot.followLatest) {
      followLatest.current = true;
      userScrolledAway.current = false;
      setIsAtLatest(true);
      alignWithLatest();
      return;
    }
    followLatest.current = false;
    userScrolledAway.current = true;
    setIsAtLatest(false);
    const maxTop = Math.max(0, element.scrollHeight - element.clientHeight);
    element.scrollTop = Math.min(maxTop, Math.max(0, initialScrollSnapshot.scrollTop));
  }, [alignWithLatest, initialScrollSnapshot, isGenerating, turns.length]);
  // Formal event rows are committed before this layout effect runs. Correct
  // their bottom offset synchronously so the browser cannot paint one frame at
  // the old scrollTop and then visibly snap to the latest content. Include the
  // visible text in the signal because OpenHands may enrich an existing event
  // without assigning a new id. Elapsed labels and CSS animations remain out of
  // the signal and therefore cannot drive transcript scrolling.
  useLayoutEffect(() => {
    const previous = previousContentSignal.current;
    const contentChanged = previous.length !== contentGrowthSignal.length
      || contentGrowthSignal.some((entry, index) => (
        entry[0] !== previous[index]?.[0]
        || entry[1] !== previous[index]?.[1]
      ));
    previousContentSignal.current = contentGrowthSignal;
    if (!initialPositioned.current && (turns.length || isGenerating)) {
      initialPositioned.current = true;
      alignWithLatest();
    } else if (contentChanged && followLatest.current && !userScrolledAway.current) {
      alignWithLatest();
    }
  }, [alignWithLatest, contentGrowthSignal, isGenerating, turns.length]);

  const hasTranscript = Boolean(turns.length || isGenerating);
  useLayoutEffect(() => {
    const element = surface.current;
    if (!element || !hasTranscript) return;
    let previousWidth = element.clientWidth;
    let previousHeight = element.clientHeight;
    let wasHidden = !element.clientHeight;
    // Observe only viewport visibility/width. Tool tabs hide this retained DOM,
    // and returning to a wider transcript reflows Markdown without new events.
    // Content height, elapsed labels and process animations cannot trigger this.
    const observer = new ResizeObserver(() => {
      if (!element.clientHeight) {
        wasHidden = true;
        return;
      }
      // The surface itself shrinks when a dock card (ask_user, confirmation) appears below it. A reader
      // following the latest content must be pushed up with it instead of being covered by the card.
      const heightChanged = element.clientHeight !== previousHeight;
      if (!wasHidden && heightChanged && element.clientWidth === previousWidth && followLatest.current && !userScrolledAway.current) {
        alignWithLatest();
        setIsAtLatest(true);
      }
      if (wasHidden || element.clientWidth !== previousWidth) {
        if (followLatest.current && !userScrolledAway.current) {
          alignWithLatest();
        } else if (wasHidden && element.scrollTop !== lastVisibleScrollTop.current) {
          element.scrollTop = lastVisibleScrollTop.current;
        }
        setIsAtLatest(element.scrollHeight - element.scrollTop - element.clientHeight <= 16);
      }
      wasHidden = false;
      previousWidth = element.clientWidth;
      previousHeight = element.clientHeight;
      lastVisibleScrollTop.current = element.scrollTop;
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [alignWithLatest, conversationScope, hasTranscript]);


  useEffect(() => () => {
    if (copyResetTimer.current) window.clearTimeout(copyResetTimer.current);
  }, []);
  useEffect(() => {
    if (!condensationPending) {
      setCondensationElapsed(0);
      return;
    }
    const startedAt = condensationStartedAt ?? Date.now();
    const update = () => setCondensationElapsed(Math.max(0, Date.now() - startedAt));
    update();
    const timer = window.setInterval(update, 1_000);
    return () => window.clearInterval(timer);
  }, [condensationPending, condensationStartedAt]);
  useEffect(() => () => {
    if (messageNavigationFrame.current !== undefined) window.cancelAnimationFrame(messageNavigationFrame.current);
    if (messageNavigationAutoScrollFrame.current !== undefined) window.cancelAnimationFrame(messageNavigationAutoScrollFrame.current);
  }, []);
  useEffect(() => () => {
    if (selectionReferenceFrame.current !== undefined) {
      window.cancelAnimationFrame(selectionReferenceFrame.current);
    }
  }, [conversationScope]);
  useEffect(() => {
    const onCopy = (event: ClipboardEvent) => {
      const selection = window.getSelection();
      if (!selection || !surface.current) return;
      const isolated = isolatedUserSelection(selection);
      if (!isolated || !surface.current.contains(isolated.content)) return;
      event.preventDefault();
      event.clipboardData?.setData('text/plain', isolated.text);
    };
    document.addEventListener('copy', onCopy);
    return () => document.removeEventListener('copy', onCopy);
  }, []);
  const copyUserMessage = useCallback((eventId: string, content: string) => {
    void copyText(content).then(() => {
      setCopiedEventId(eventId);
      if (copyResetTimer.current) window.clearTimeout(copyResetTimer.current);
      copyResetTimer.current = window.setTimeout(() => setCopiedEventId(current => current === eventId ? undefined : current), 1_500);
    }).catch(() => {
      // Native selection copy remains available when the browser rejects programmatic clipboard access.
    });
  }, []);
  const offerSelectedReference = useCallback((event: ReactPointerEvent<HTMLElement>) => {
    if (!onCreateAnnotation || !surface.current) return;
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    const pointerTarget = event.target instanceof Node ? elementForNode(event.target) : undefined;
    if (pointerTarget?.closest('a,button,input,textarea,select,summary,[contenteditable="true"]')) return;
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || !selection.rangeCount) {
      setSelectedReference(undefined);
      return;
    }
    if (selectionReferenceFrame.current !== undefined) window.cancelAnimationFrame(selectionReferenceFrame.current);
    selectionReferenceFrame.current = window.requestAnimationFrame(() => {
      selectionReferenceFrame.current = undefined;
      const currentSurface = surface.current;
      const currentSelection = window.getSelection();
      if (!currentSurface || !currentSelection || currentSelection.isCollapsed || !currentSelection.rangeCount) {
        setSelectedReference(undefined);
        return;
      }
      const reference = conversationAnnotationForSelection(currentSelection, currentSurface, conversationScope);
      if (!reference) {
        setSelectedReference(undefined);
        return;
      }
      const bounds = currentSelection.getRangeAt(0).getBoundingClientRect();
      if (!bounds.width && !bounds.height) {
        setSelectedReference(undefined);
        return;
      }
      setSelectedReference({
        reference,
        range: currentSelection.getRangeAt(0).cloneRange(),
      });
    });
  }, [conversationScope, onCreateAnnotation]);
  const locateReferenceSource = useCallback(() => {
    if (!viewingReference || !surface.current) return;
    stopFollowingLatest();
    setViewingReference(undefined);
    highlightReferenceText({ eventId: viewingReference.event_id, quote: viewingReference.content });
  }, [highlightReferenceText, stopFollowingLatest, viewingReference]);
  if (!turns.length && !isGenerating) return <div className="conversation-surface-empty"><b>会话已就绪</b><span>发送第一条消息，开始与 Agent 协作。</span></div>;
  const showJumpToLatest = !isAtLatest && Boolean(turns.length || isGenerating);
  return <AnsweredQuestionsContext.Provider value={answeredQuestions}><div ref={shell} className="conversation-surface-shell">
    {userMessageNavigation.length > 0 && <nav ref={messageNavigation} className="conversation-message-index" aria-label="用户消息导航" onScroll={handleMessageNavigationScroll} onPointerDown={handleMessageNavigationPointerDown} onPointerMove={handleMessageNavigationPointerMove} onPointerUp={finishMessageNavigationDrag} onPointerCancel={event => finishMessageNavigationDrag(event, true)} onPointerLeave={handleMessageNavigationPointerLeave}>
      <div className="conversation-message-index-list">
        {userMessageNavigation.map((message, index) => <button
          type="button"
          key={message.id}
          aria-label={`定位到用户消息：${messageSummary(message.content)}`}
          aria-describedby={messagePreview?.id === message.id ? 'conversation-message-preview' : undefined}
          onFocus={event => showMessagePreview(message, index, event.currentTarget)}
          onBlur={() => setMessagePreview(current => current?.id === message.id ? undefined : current)}
          onClick={() => {
            if (messageNavigationSuppressClick.current) {
              messageNavigationSuppressClick.current = false;
              return;
            }
            if (message.cached) requestOlderHistory(message.id);
            else scrollToUserMessage(message.id);
          }}
        >
          <span className="conversation-message-index-tick" aria-hidden="true"/>
        </button>)}
      </div>
    </nav>}
    {messagePreview && <aside id="conversation-message-preview" className="conversation-message-index-tooltip" role="tooltip" style={{ top: messagePreview.top }}><span>{messagePreview.content || '（空消息）'}</span></aside>}
    <section ref={surface} className="conversation-surface" aria-live="polite" onScroll={() => { handleScroll(); setSelectedReference(undefined); }} onClickCapture={event => {
      if (event.target instanceof Element && event.target.closest('summary')) scheduleLatestAlignment();
    }} onWheelCapture={event => {
      showScrollbarTemporarily();
      const element = surface.current;
      if (event.deltaY < 0 && (element?.scrollTop ?? 0) > 0) stopFollowingLatest();
      else if (event.deltaY > 0) scrollInteractionTowardLatest.current = true;
    }} onPointerDownCapture={event => {
      // Touch drags always belong to the viewport. For a mouse, only track
      // the native scrollbar itself so text selection cannot disable follow.
      if (event.pointerType === 'touch' || event.target === surface.current) {
        if (event.pointerType === 'mouse') showScrollbarTemporarily();
        scrollInteractionStartY.current = event.clientY;
        scrollInteractionTowardLatest.current = false;
      }
    }} onPointerMoveCapture={event => {
      if (scrollInteractionStartY.current === null) return;
      if (event.pointerType === 'mouse') showScrollbarTemporarily();
      // Dragging the native scrollbar thumb downward moves the transcript
      // toward newer content; its pointer direction is opposite to touch.
      if (event.clientY - scrollInteractionStartY.current > 3) scrollInteractionTowardLatest.current = true;
      else if (scrollInteractionStartY.current - event.clientY > 3 && (surface.current?.scrollTop ?? 0) > 0) stopFollowingLatest();
    }} onPointerUp={event => { scrollInteractionStartY.current = null; offerSelectedReference(event); }} onPointerCancel={() => { scrollInteractionStartY.current = null; }} onKeyDown={event => {
      if (['ArrowUp', 'PageUp', 'Home'].includes(event.key) && (surface.current?.scrollTop ?? 0) > 0) stopFollowingLatest();
      else if (['ArrowDown', 'PageDown', 'End'].includes(event.key)) scrollInteractionTowardLatest.current = true;
    }}>
      <div ref={content} className="conversation-surface-content">
      {referenceHighlightRects.length > 0 && <div className="conversation-reference-highlights" aria-hidden="true">{referenceHighlightRects.map((rect, index) => <i key={`${rect.left}:${rect.top}:${index}`} style={rect}/>)}</div>}
      {searchHighlightRects.length > 0 && <div className="conversation-reference-highlights conversation-search-highlights" aria-hidden="true">{searchHighlightRects.map(({ active, eventId, matchIndex, ...rect }, index) => <i key={`${eventId}:${matchIndex}:${index}`} data-search-event-id={eventId} data-search-match-index={matchIndex} className={active ? 'is-active' : undefined} style={rect}/>)}</div>}
      {historyPending && <div className="conversation-history-loading" role="status"><LoaderCircle size={14}/>正在载入更早的会话记录…</div>}
      {turns.map((turn, index) => <ConversationTurnWindow key={turn.renderKey} turnId={turn.id} layoutKey={turn.renderKey}
        layouts={turnWindow.layouts} observe={turnWindow.observe} viewport={surface}
        pinned={index === turns.length - 1 || pinnedTurnIds.has(turn.id)}>{() => {
        const isLatest = index === turns.length - 1;
        const isCurrent = isLatest && isGenerating;
        const isCurrentPaused = isLatest && isPaused;
        const errors = turn.activity.filter(item => item.kind === 'error');
        const recoveredErrorEventIds = new Set(turn.assistant ? errors.map(item => item.event.id) : []);
        const failures = errors.filter(item => !recoveredErrorEventIds.has(item.event.id));
        const parentFailed = failures.length > 0 || (isLatest && isFailed);
        const supersededAt = index < turns.length - 1 ? eventTime(turns[index + 1]?.user) : undefined;
        const finishedAt = eventTime(turn.assistant ?? failures.at(-1)) ?? supersededAt;
        const processSegments = turn.processSegments;
        const processBlocks = processBlocksForTurn(
          processSegments,
          isCurrent && !turn.assistant && !failures.length,
          finishedAt,
        );
        // A continuation can add another user event before the Runtime emits
        // the one formal reply for the whole conversation. Do not fold an
        // earlier process merely because it was superseded; close every
        // pending process together when that later formal reply arrives.
        const laterTurnHasFormalReply = index < lastReplyTurnIndex;
        const completionConfirmed = Boolean(turn.assistant || parentFailed || laterTurnHasFormalReply);
        const fileChanges = fileChangesForTurn(eventIndex, turn);
        const goalActive = latestGoalStatus?.active === true && isLatest;
        const goal = goalTurn(turn, eventIndex.goalAuditUsers.has(turn.id), goalActive);
        // A Goal turn keeps only its real final reply outside the process.
        const reply = goal ? goal.finalReply : turn.assistant;
        const userMessages = turn.user ? [turn.user] : [];
        const completedProcessKey = `${conversationScope ?? 'conversation'}:${turn.renderKey}`;
        const completedProcessExpanded = expandedCompletedProcesses.has(completedProcessKey);
        const setCompletedProcessExpanded = (open: boolean) => setExpandedCompletedProcesses(current => {
          const next = new Set(current);
          if (open) next.add(completedProcessKey);
          else next.delete(completedProcessKey);
          return next;
        });
        return <>
          {userMessages.map((message, messageIndex) => {
            const isContinuation = messageIndex > 0;
            const messageTimestamp = formatMessageTime(message.event.payload.timestamp);
            const messageProjectionState = message.event.payload._flowweave_projection_state;
            const messageDeliveryStatus = messageProjectionState === 'queued'
              ? '等待发送'
              : messageProjectionState === 'ambiguous'
                ? '发送结果待确认'
                : typeof message.event.payload._flowweave_delivery_status === 'string'
                  ? message.event.payload._flowweave_delivery_status
                  : undefined;
            return <Fragment key={turn.renderKey}>
              <div className={`conversation-user-message${isContinuation ? ' continuation' : ''}`}>{message.event.payload.model_change && <ModelChangeDivider change={message.event.payload.model_change} timestamp={message.event.payload.timestamp}/>}{editingEventId === message.event.id
                ? <form className="conversation-message-edit" onSubmit={event => { event.preventDefault(); if (editingContent.trim()) onRewrite?.(message.event.id, editingContent); }}><textarea ref={rewriteEditor} data-overflowing={rewriteEditorOverflowing || undefined} aria-label="编辑已发送消息" value={editingContent} disabled={rewritePending} onChange={event => setEditingContent(event.target.value)} onKeyDown={event => {

                  if (event.nativeEvent.isComposing || event.keyCode === 229) return;
                  if (event.key === 'Escape') {
                    event.preventDefault();
                    event.stopPropagation();
                    setEditingEventId(undefined);
                    return;
                  }
                  if (event.key !== 'Enter' || event.shiftKey) return;
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }}/><footer><button type="button" onClick={() => setEditingEventId(undefined)}>取消</button><button type="submit" disabled={!editingContent.trim() || rewritePending}>重新思考</button></footer></form>
                : <article data-user-event-id={message.event.id} data-conversation-event-id={message.event.id} className="conversation-message user">{Boolean(message.event.payload.parent_instruction) && <small className="conversation-parent-instruction">来自父会话的指令</small>}{message.kind === 'platform-facts' && Array.isArray(message.event.payload.platform_facts) && <>
                  <div className="conversation-message-content"><p>{platformFactSummary(message.event.payload.platform_facts as PlatformFact[])}</p></div>
                  <PlatformFactChips facts={message.event.payload.platform_facts as PlatformFact[]}/>
                </>}<MessageAttachments attachments={eventAttachments(message.event)} references={message.event.payload.conversation_references} workspaceReferences={message.event.payload.workspace_references} annotations={eventAnnotations(message.event)} onOpen={onOpenAttachment} onOpenReference={reference => { if (onOpenConversationReference) onOpenConversationReference(reference); else setViewingReference(reference); }} onOpenWorkspaceReference={onOpenWorkspaceReference} onOpenAnnotation={locateAnnotation} conversationName={conversationName} imageUrl={attachmentImageUrl}/>{(() => {
                  // Platform facts show chips only, not the text summary.
                  if (message.kind === 'platform-facts') return null;
                  const asked = typeof message.event.payload.answered_question === 'string' ? message.event.payload.answered_question.trim() : '';
                  if (!asked) return message.content && <div className="conversation-message-content"><MessageMarkdown preserveLiteralTrailingBackslashContinuations>{message.content}</MessageMarkdown></div>;
                  const pairs = pairAnsweredQuestions(asked, message.content);
                  if (!pairs) return <>
                    <p className="conversation-answered-question" title={asked}>{asked.replace(/\s*\n\s*/g, ' ')}</p>
                    {message.content && <div className="conversation-message-content"><MessageMarkdown preserveLiteralTrailingBackslashContinuations>{message.content}</MessageMarkdown></div>}
                  </>;
                  return <dl className="conversation-answered-list">{pairs.map((pair, pairIndex) => <div key={pairIndex}><dt title={pair.question}>{pair.question}</dt><dd>{pair.answer}</dd></div>)}</dl>;
                })()}<footer className="conversation-message-meta user">{messageDeliveryStatus && <small className="conversation-message-delivery-status" role="status">{messageDeliveryStatus}</small>}{messageTimestamp && <time dateTime={typeof message.event.payload.timestamp === 'string' ? message.event.payload.timestamp : undefined}>{messageTimestamp}</time>}<div className={`conversation-message-actions${onRewrite ? ' can-rewrite' : ''}`}><button type="button" className="conversation-message-copy" aria-label={copiedEventId === message.event.id ? '消息已复制' : '复制消息'} title={copiedEventId === message.event.id ? '已复制' : '复制消息'} onClick={() => copyUserMessage(message.event.id, message.content)}>{copiedEventId === message.event.id ? <Check size={13}/> : <Copy size={13}/>}</button>{onRewrite && <button type="button" className="conversation-message-rewrite" aria-label="编辑并重新思考" title="编辑并重新思考" onClick={() => { setEditingEventId(message.event.id); setEditingContent(message.content); }}><Pencil size={13}/></button>}</div></footer></article>}</div>
            </Fragment>;
          })}
          {goal && goal.process.length > 0 && (() => {
            // The goal's total time starts when the person sent it, not at its first tool call.
            const times = [turn.user, ...goal.process].map(item => eventTime(item)).filter((time): time is number => time !== undefined);
            const goalRunning = isCurrent && !failures.length && (goalActive || !goal.finalReply);
            const goalFinished = Boolean(goal.finalReply) && !goalActive;
            return <ActivityGroup
              items={goal.process}
              active={goalRunning}
              revealEventIds={revealEventIds}
              completionConfirmed={goalFinished}
              paused={isCurrentPaused && goalRunning}
              parentFailed={parentFailed}
              startedAt={times.length ? Math.min(...times) : undefined}
              finishedAt={goal.finalReply ? eventTime(goal.finalReply) : undefined}
              avatarSlots={avatarSlots}
              workspaceRoot={workspaceRoot}
              onOpenSourceLocation={onOpenSourceLocation}
              display={goalFinished ? 'summary' : 'full'}
              open={goalFinished ? completedProcessExpanded : undefined}
              onOpenChange={goalFinished ? setCompletedProcessExpanded : undefined}
            />;
          })()}
          {!goal && !completionConfirmed && processBlocks.map(block => <ActivityGroup
            key={block.id}
            items={block.items}
            active={block.active}
            revealEventIds={revealEventIds}
            completionConfirmed={completionConfirmed}
            paused={isCurrentPaused && !block.active}
            parentFailed={parentFailed && !block.active}
            startedAt={block.startedAt}
            finishedAt={block.finishedAt}
            avatarSlots={avatarSlots}
            workspaceRoot={workspaceRoot}
            onOpenSourceLocation={onOpenSourceLocation}
          />)}
          {goal && isCurrent && !failures.length && goalActive && latestGoalStatus && (
            <CurrentTurnStatus items={[]} requestSubmitting={false} statusOverride={`目标进行中 · 第 ${Math.min(latestGoalStatus.iteration + 1, latestGoalStatus.max_iterations)} / ${latestGoalStatus.max_iterations} 轮，正在核对`}/>
          )}
          {isCurrent && !turn.assistant && !failures.length && (
            <CurrentTurnStatus items={turn.activity} requestSubmitting={requestSubmitting} statusOverride={pausing ? '正在暂停 Agent' : reconnectingAttempt ? `正在尝试重连（${reconnectingAttempt}/${reconnectingMaxAttempts}）` : rewritePending ? '正在重新思考' : emptyResponseRecoveryActive ? '模型返回空响应，OpenHands 正在自动重试' : undefined} reconnecting={Boolean(reconnectingAttempt)} modelRetryStatus={modelRetryStatus} monitoring={monitoring} connectionState={connectionState}/>
          )}
          {processBlocks.length > 0 && turn.assistant && <div className="conversation-process-divider" role="separator" aria-label="工作过程结束"/>}
          {!goal && completionConfirmed && processBlocks.map(block => <ActivityGroup
            key={`${block.id}:summary`}
            items={block.items}
            active={false}
            revealEventIds={revealEventIds}
            completionConfirmed
            paused={isCurrentPaused}
            parentFailed={parentFailed}
            startedAt={block.startedAt}
            finishedAt={block.finishedAt}
            avatarSlots={avatarSlots}
            workspaceRoot={workspaceRoot}
            onOpenSourceLocation={onOpenSourceLocation}
            display="summary"
            open={completedProcessExpanded}
            onOpenChange={setCompletedProcessExpanded}
          />)}
          {reply && <AgentReply event={reply.event} content={reply.content} reveal={revealEventIds.has(reply.event.id)} changes={fileChanges} onFork={!isCurrent && onFork ? () => onFork(reply.event.id) : undefined} onQuoteReply={onQuoteReply ? () => onQuoteReply(reply.event.id) : undefined} onPreviewCandidateFile={onPreviewCandidateFile} onReviewChanges={onReviewChanges} onOpenWorkspaceFile={onOpenWorkspaceFile} onOpenBrowser={onOpenBrowser} onOpenImage={onOpenImage} workspaceImageUrl={workspaceImageUrl} workspaceRoot={workspaceRoot} annotations={reply.event.payload.collaboration_annotation_ids !== undefined ? eventAnnotations(reply.event) : turn.user ? eventAnnotations(turn.user.event) : []} onLocateAnnotation={locateAnnotation}/>}
          {failures.map(item => <ConversationFailure key={item.event.id} item={item} taskControl={taskControl} retryStatus={isLatest ? modelRetryStatus : undefined}/>)}
        </>;
      }}</ConversationTurnWindow>)}
      {turns.length === 0 && isGenerating && !condensationPending && <><ActivityGroup items={[]} active revealEventIds={revealEventIds} startedAt={requestStartedAt} avatarSlots={avatarSlots} workspaceRoot={workspaceRoot} onOpenSourceLocation={onOpenSourceLocation}/><CurrentTurnStatus items={[]} requestSubmitting={requestSubmitting} statusOverride={pausing ? '正在暂停 Agent' : reconnectingAttempt ? `正在尝试重连（${reconnectingAttempt}/${reconnectingMaxAttempts}）` : rewritePending ? '正在重新思考' : emptyResponseRecoveryActive ? '模型返回空响应，OpenHands 正在自动重试' : undefined} reconnecting={Boolean(reconnectingAttempt)} modelRetryStatus={modelRetryStatus} monitoring={monitoring} connectionState={connectionState}/></>}

      {condensationPending && <article className="conversation-condensation-progress" role="status" aria-label="正在压缩上下文">
        <LoaderCircle className="conversation-activity-spin" size={16}/>
        <div><header><b>正在压缩上下文</b><time>{formatDuration(condensationElapsed / 1_000)}</time></header><p>{condensationElapsed < 2_000 ? '请求已接受，正在等待 OpenHands 开始压缩。' : 'Condenser 正在生成较早上下文的结构化摘要。你仍可编辑消息，发送后将进入队列。'}</p></div>
      </article>}
      </div>
    </section>
    {viewingReference && <ConversationReferencePreview reference={viewingReference} onClose={() => setViewingReference(undefined)} onLocate={locateReferenceSource}/>}
    {selectedReference && <ViewportPopover className="conversation-add-reference" anchor={() => selectedReference.range.getBoundingClientRect()} gap={8}>
      <button type="button" onPointerDown={event => event.preventDefault()} onClick={() => { onCreateAnnotation?.({ event_id: selectedReference.reference.eventId, quote: selectedReference.reference.content, compact_start: selectedReference.reference.compactStart }); window.getSelection()?.removeAllRanges(); setSelectedReference(undefined); }}><Quote size={14}/>添加到会话</button>
      {onSidebarQuestion && <button type="button" onPointerDown={event => event.preventDefault()} onClick={() => { onSidebarQuestion(selectedReference.reference); window.getSelection()?.removeAllRanges(); setSelectedReference(undefined); }}><MessageCirclePlus size={14}/>在侧边聊天提问</button>}
    </ViewportPopover>}
    {showJumpToLatest && <button
      type="button"
      className={`conversation-jump-latest${isGenerating ? ' generating' : ''}`}
      aria-label={isGenerating ? '跳转到正在生成的最新回复' : '跳转到最新回复'}
      title={isGenerating ? '查看正在生成的最新回复' : '查看最新回复'}
      onClick={() => scrollToLatest()}
    >
      {isGenerating ? (
        <span className="conversation-jump-dots" aria-hidden="true"><i/><i/><i/></span>
      ) : (
        <ChevronDown size={19}/>
      )}
    </button>}
  </div></AnsweredQuestionsContext.Provider>;
});
