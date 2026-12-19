import { activeRerunSource } from '../stepwiseRerun';
import { Background, Controls, Handle, Position, ReactFlow, useNodesState, type Connection, type Edge, type Node, type NodeProps } from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { AlertTriangle, ArrowLeft, Bot, Boxes, Check, ChevronDown, ChevronRight, Copy, Download, ExternalLink, Eye, FileText, FolderClosed, GripVertical, Info, Play, Plus, RefreshCw, Send, StopCircle, Trash2, Upload, X } from 'lucide-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createPortal } from 'react-dom';
import { Fragment, Suspense, createContext, lazy, useContext, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from 'react';
import { ApiError, api, artifactContentUrl, subscribeToRun } from '../api/client';
import { flowMappingEdgeTypes, withMappingLabelOffsets } from '../components/flowMappingEdgeLayout';
import { isOpenHandsAgentReply } from '../components/conversationEvents';
import { LaunchOptionMenu } from '../components/LaunchOptionMenu';
import { readOnFail, writeOnFail, type OnFailAction } from '../utils/gateFailurePolicy';
import { Pagination } from '../components/Pagination';
import { useProductDialog } from '../components/ProductDialogContext';
import { RuntimeConfirmationPanel } from '../components/RuntimeConfirmationPanel';
import { useEscapeClose } from '../components/useEscapeClose';
import { useWorkbenchStore } from '../store/workbench';
import type { AgentPreset, ArtifactVersion, AttemptState, AutomaticNodePlan, AutomaticRecordConfigDocument, FlowRun, FlowRunAutomaticRecord, FlowRunAutomaticRecordSummary, FlowRunStepwiseRecord, GateAgentPreset, GateEvaluation, GatePolicy, GateRemediationResult, IOField, NodeAttempt, NodeRun, OpenHandsConversationEvent, OpenHandsConversationEventBatch, RecordConfigDocument, SnapshotDefinition, SnapshotFlowNode, StepwiseNodeDraft, StepwiseRuntimePortMapping, TokenUsageSummary } from '../types';
import { withDeploymentBase, withoutDeploymentBase } from '../deploymentPath';
import { ReadOnlySessionConfiguration, type FrozenSessionConfigurationItem } from '../components/agent-session/ReadOnlySessionConfiguration';
import { configurationIssues, configurationErrorIssues, configurationTab, type ConfigurationIssue, type ConfigurationField as ConfigurationFieldName } from '../utils/nodeConfiguration';
import { writableAgentPreset, writableGates } from '../utils/agentPresetWrite';
import './run-record-detail.css';
import { flowRunPath, parseFlowRunPath, type FlowRunLocation } from '../flowRunNavigation';

const SessionCapabilityManager = lazy(() => import('../components/agent-session/AgentSessionWorkbench').then(module => ({ default: module.CapabilityManager })));

const attemptState = (run: NodeRun) => run.attempts.at(-1)?.state ?? run.state;
const RUN_RAIL_PAGE_SIZE = 10;

const ATTEMPT_STATE_LABELS: Record<AttemptState, string> = {
  WAITING_INPUT: '等待补充输入',
  START_GATES: '正在检查启动条件',
  START_BLOCKED: '启动条件未通过',
  WAITING_START_CONFIRMATION: '待启动',
  EXECUTING: '正在执行',
  WAITING_HUMAN: '等待人工回复',
  WAITING_CONFIRMATION: '等待工具批次确认',
  END_GATES: '正在检查完成条件',
  END_BLOCKED: '完成条件未通过',
  WAITING_ACCEPTANCE: '等待验收',
  ACCEPTED: '已完成',
  REJECTED: '已退回',
  CANCELLED: '已取消',
};
const FLOW_STATE_LABELS: Record<string, string> = {
  ACTIVE: '运行中', WAITING_HUMAN: '等待人工处理', COMPLETED: '已完成', FAILED: '运行失败', CANCELLED: '已取消',
};
const usageLabel = (usage?: TokenUsageSummary) => `累计 ${(usage?.total_tokens ?? 0).toLocaleString('zh-CN')} Token · $${(usage?.accumulated_cost ?? 0).toFixed(6)}`;
// Bump this whenever graph rendering changes. It also guarantees that a web
// deployment produces a new content-hashed bundle instead of reusing an
// immutable asset cached by an earlier graph renderer.
const GRAPH_RENDER_REVISION = '2026-10-28.1';

const fieldName = (field: Pick<IOField, 'display_name'> | undefined, fallback = '未命名字段') => field?.display_name?.trim() || fallback;

const runtimeNodeInputs = (node: SnapshotFlowNode): IOField[] => {
  const overrides = node.runtime_port_overrides?.inputs ?? [];
  const overridden = new Set(overrides.map(field => field.field_key));
  return [...node.asset.inputs.filter(field => !overridden.has(field.field_key)), ...overrides];
};

const runtimeNodeOutputs = (node: SnapshotFlowNode): IOField[] => {
  const overrides = node.runtime_port_overrides?.outputs ?? [];
  const overridden = new Set(overrides.map(field => field.field_key));
  return [...node.asset.outputs.filter(field => !overridden.has(field.field_key)), ...overrides];
};

const nodeForRun = (run: FlowRun, nodeRun: NodeRun) => {
  const snapshotId = nodeRun.attempts.at(-1)?.snapshot_id;
  const snapshot = run.snapshots.find(item => item.id === snapshotId)
    ?? run.snapshots.find(item => item.id === run.active_snapshot_id)
    ?? run.snapshots.at(-1);
  return snapshot?.definition.nodes.find(item => item.instance_key === nodeRun.flow_node_snapshot_key);
};

const nodeRunName = (run: FlowRun, nodeRun: NodeRun) => {
  const node = nodeForRun(run, nodeRun);
  return nodeRun.name?.trim() || node?.alias || node?.asset.name || nodeRun.flow_node_snapshot_key;
};

const nodeVisitNumber = (run: FlowRun, nodeRun: NodeRun) => run.node_runs
  .filter(item => item.flow_node_snapshot_key === nodeRun.flow_node_snapshot_key && item.sequence_no <= nodeRun.sequence_no)
  .length;

const attemptStateLabel = (run: NodeRun) => {
  const attempt = run.attempts.at(-1);
  const state = attempt?.state ?? run.state;
  if (attempt?.error_code === 'RUNTIME_FAILED') return '节点执行失败';
  return state in ATTEMPT_STATE_LABELS ? ATTEMPT_STATE_LABELS[state as AttemptState] : state;
};

function openNodeSession(
  flowRunId: string,
  nodeRunId: string,
  attemptId: string,
  bindingId?: string,
  returnContext?: { runId: string; mode: WorkbenchMode; automaticRecordId?: string; stepwiseRecordId?: string },
): void {
  const base = `/flow-runs/${encodeURIComponent(flowRunId)}/nodes/${encodeURIComponent(nodeRunId)}/attempts/${encodeURIComponent(attemptId)}/agent-sessions`;
  // Preserve the originating Workbench selection in the previous history
  // entry. The node-session route is browser-addressable, but Back should
  // return to this exact Attempt rather than lose Zustand's transient state.
  window.history.replaceState({
    talosFlowRun: {
      runId: returnContext?.runId ?? flowRunId,
      nodeRunId,
      attemptId,
      mode: returnContext?.mode ?? 'MANUAL',
      automaticRecordId: returnContext?.automaticRecordId,
      stepwiseRecordId: returnContext?.stepwiseRecordId,
    },
  }, '', window.location.href);
  window.history.pushState({
    talosNodeSession: true,
    talosFlowRun: {
      runId: returnContext?.runId ?? flowRunId,
      nodeRunId,
      attemptId,
      mode: returnContext?.mode ?? 'MANUAL',
      automaticRecordId: returnContext?.automaticRecordId,
      stepwiseRecordId: returnContext?.stepwiseRecordId,
    },
  }, '', withDeploymentBase(bindingId ? `${base}/${encodeURIComponent(bindingId)}` : base));
  window.dispatchEvent(new PopStateEvent('popstate'));
}

type WorkbenchMode = 'MANUAL' | 'AUTOMATIC';
type RecordListFilter = 'ALL' | WorkbenchMode;

type CopyTarget =
  | { mode: 'STEPWISE'; record: FlowRunStepwiseRecord }
  | { mode: 'AUTOMATIC'; record: FlowRunAutomaticRecord };

type SelectionModifiers = { extend: boolean; range: boolean };
type ExportTarget = 'download' | 'clipboard';

const configExportFilename = (config: RecordConfigDocument) => `${['talos.stepwise-record-config', 'flowweave.stepwise-record-config'].includes(config.format) ? 'talos-stepwise-records' : 'talos-continuous-records'}-${new Date().toISOString().slice(0, 10)}.json`;

function downloadConfigDocument(config: RecordConfigDocument): void {
  const url = URL.createObjectURL(new Blob([JSON.stringify(config, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = configExportFilename(config);
  link.click();
  URL.revokeObjectURL(url);
}

async function copyConfigDocument(config: RecordConfigDocument): Promise<void> {
  const text = JSON.stringify(config, null, 2);
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // Clipboard permissions are commonly denied in embedded or non-secure
      // browser contexts. Keep the same fallback used by older browsers.
    }
  }
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  document.body.append(textarea);
  textarea.select();
  if (!document.execCommand('copy')) throw new Error('浏览器未允许复制到剪贴板。');
  textarea.remove();
}

function rangeIds<T extends { id: string }>(items: T[], fromId: string, toId: string): string[] {
  const from = items.findIndex(item => item.id === fromId);
  const to = items.findIndex(item => item.id === toId);
  if (from < 0 || to < 0) return [toId];
  return items.slice(Math.min(from, to), Math.max(from, to) + 1).map(item => item.id);
}

const isDirectNodeRun = (record: NodeRun) => {
  const attempt = record.attempts.at(-1);
  return record.created_from === 'HUMAN_CHAT' || attempt?.startup_mode === 'CHAT';
};

const isUnconfiguredStepRecord = (record: NodeRun) => {
  const attempt = record.attempts.at(-1);
  return record.created_from === 'FLOW_TRANSITION'
    && attempt?.state === 'WAITING_INPUT'
    && attempt.startup_prompt == null;
};

/**
 * The flow position is the last durable NodeRun reached by this record.  It
 * intentionally does not depend on the outcome of that NodeRun: a failed or
 * completed final node is still where the record has flowed to.
 */
const activeFlowNodeRun = (records: NodeRun[]): NodeRun | undefined => records.reduce<NodeRun | undefined>(
  (latest, candidate) => !latest || candidate.sequence_no > latest.sequence_no ? candidate : latest,
  undefined,
);

/**
 * A stepwise record that has flowed past its last NodeRun exposes the reached
 * successor as an unstarted draft. That draft is the record's flow position,
 * exactly as an auto-created successor is for a continuous record.
 */
const pendingStepwiseDraftKey = (record: FlowRun): string | undefined => {
  if (!(record as FlowRunStepwiseRecord).stepwise_node_drafts) return undefined;
  const current = activeFlowNodeRun(record.node_runs);
  if (!current) return initialFlowNodeKey(record);
  if (attemptState(current) !== 'ACCEPTED') return undefined;
  const definition = (record.snapshots.find(item => item.id === record.active_snapshot_id) ?? record.snapshots.at(-1))?.definition;
  const candidates = (definition?.edges ?? []).filter(edge => edge.source_instance_key === current.flow_node_snapshot_key)
    .map(edge => edge.target_instance_key).filter(key => !record.node_runs.some(item => item.flow_node_snapshot_key === key)
      && (definition?.edges ?? []).filter(edge => edge.target_instance_key === key).every(edge => {
        const latest = [...record.node_runs].reverse().find(item => item.flow_node_snapshot_key === edge.source_instance_key);
        return latest && attemptState(latest) === 'ACCEPTED';
      }));
  return candidates[0];
};

function initialFlowNodeKey(record: FlowRun): string | undefined {
  if ('start_node_key' in record && typeof record.start_node_key === 'string') {
    return record.start_node_key;
  }
  const snapshot = record.snapshots.find(item => item.id === record.active_snapshot_id)
    ?? record.snapshots.at(-1);
  return snapshot?.definition.default_entry_key ?? snapshot?.definition.nodes[0]?.instance_key;
}

function selectedRecordNodeRun(record: FlowRun | undefined, selectedNodeRunId?: string, selectedNodeKey?: string): NodeRun | undefined {
  if (!record) return undefined;
  const active = activeFlowNodeRun(record.node_runs);
  const selectedById = record.node_runs.find(item => item.id === selectedNodeRunId);
  if (selectedNodeKey) {
    const selectedByKey = [...record.node_runs].reverse().find(item => item.flow_node_snapshot_key === selectedNodeKey);
    if (selectedByKey) return selectedByKey;
    // An explicit graph choice can point at the next node before that node has
    // a durable run. Never fall back to the previously selected Attempt: the
    // right panel must configure the visible node instead of showing stale
    // details from its predecessor.
    if (selectedById?.flow_node_snapshot_key !== selectedNodeKey) return undefined;
  }
  return selectedById ?? (!selectedNodeRunId ? active : undefined);
}

function RunRail({ mode, listFilter, manualRecords, automaticRecords, automaticError, selected, selectedStepwiseId, canCopyManualRecord, canDeleteManualRecords, stepwiseSelectedIds, automaticSelectedIds, manualBusyId, selectedAutomaticId, automaticBusyId, stepwiseLaunch, onListFilterChange, onCreateRecord, onSelectManualRecord, onCreateManualRecord, onCopyManual, onExportManual, onDeleteManualRecord, onSelectAutomatic, onClearSelection, onDeleteAutomatic, onCopyAutomatic, onExportAutomatic, onStartAutomatic }: {
  mode: WorkbenchMode; listFilter: RecordListFilter; manualRecords: FlowRunStepwiseRecord[]; automaticRecords: FlowRunAutomaticRecordSummary[]; selected?: string; selectedStepwiseId?: string; canCopyManualRecord: boolean; canDeleteManualRecords: boolean;
  automaticError?: string; stepwiseSelectedIds: Set<string>; automaticSelectedIds: Set<string>;
  manualBusyId?: string;
  selectedAutomaticId?: string; automaticBusyId?: string; stepwiseLaunch?: { recordId: string; ready: boolean; busy: boolean; rerun?: boolean; onStart: () => void }; onListFilterChange: (filter: RecordListFilter) => void; onCreateRecord: () => void;
  onSelectManualRecord: (id: string, modifiers: SelectionModifiers) => void; onCreateManualRecord: () => void; onCopyManual: () => void; onExportManual: () => void; onDeleteManualRecord: () => void; onSelectAutomatic: (id: string, modifiers: SelectionModifiers) => void; onClearSelection: () => void;
  onDeleteAutomatic: () => void; onCopyAutomatic: () => void; onExportAutomatic: () => void; onStartAutomatic: (record: FlowRunAutomaticRecordSummary) => void;
}) {
  const stepwiseCount = stepwiseSelectedIds.size;
  const automaticCount = automaticSelectedIds.size;
  const modifiers = (event: ReactMouseEvent): SelectionModifiers => ({ extend: event.metaKey || event.ctrlKey, range: event.shiftKey });
  const [collapsedScheduleIds, setCollapsedScheduleIds] = useState<Set<string>>(new Set());
  const [recordPage, setRecordPage] = useState(1);
  const records = listFilter === 'AUTOMATIC' ? automaticRecords : listFilter === 'MANUAL' ? manualRecords : [
    ...manualRecords.map(record => ({ kind: 'MANUAL' as const, record, startedAt: record.started_at })),
    ...automaticRecords.map(record => ({ kind: 'AUTOMATIC' as const, record, startedAt: record.started_at })),
  ].sort((left, right) => right.startedAt.localeCompare(left.startedAt));
  const pageCount = Math.max(1, Math.ceil(records.length / RUN_RAIL_PAGE_SIZE));
  const visibleRecords = records.slice((recordPage - 1) * RUN_RAIL_PAGE_SIZE, recordPage * RUN_RAIL_PAGE_SIZE);
  const visibleManualRecords = listFilter === 'MANUAL' ? visibleRecords as FlowRunStepwiseRecord[] : [];
  const visibleAutomaticRecords = listFilter === 'AUTOMATIC' ? visibleRecords as FlowRunAutomaticRecordSummary[] : [];
  const visibleAllRecords = listFilter === 'ALL' ? visibleRecords as Array<{ kind: WorkbenchMode; record: FlowRunStepwiseRecord | FlowRunAutomaticRecordSummary; startedAt: string }> : [];
  const selectedRecordId = mode === 'AUTOMATIC' ? selectedAutomaticId : mode === 'MANUAL' ? selectedStepwiseId : selected;
  const selectedRecordIndex = selectedRecordId ? records.findIndex(record => ('record' in record ? record.record.id : record.id) === selectedRecordId) : -1;
  useEffect(() => {
    setRecordPage(1);
  }, [listFilter]);
  useEffect(() => {
    setRecordPage(current => Math.min(current, pageCount));
  }, [pageCount]);
  useEffect(() => {
    if (selectedRecordIndex >= 0) setRecordPage(Math.floor(selectedRecordIndex / RUN_RAIL_PAGE_SIZE) + 1);
  }, [selectedRecordIndex]);
  const scheduledRecords = visibleAutomaticRecords.filter(record => record.schedule_id);
  const standaloneAutomaticRecords = visibleAutomaticRecords.filter(record => !record.schedule_id);
  const selectAllRecord = (item: { kind: WorkbenchMode; record: FlowRunStepwiseRecord | FlowRunAutomaticRecordSummary }) => {
    if (item.kind === 'AUTOMATIC') onSelectAutomatic(item.record.id, { extend: false, range: false });
    else onSelectManualRecord(item.record.id, { extend: false, range: false });
  };
  const scheduleGroups = [...new Set(scheduledRecords.map(record => record.schedule_id!))].map(scheduleId => ({
    id: scheduleId,
    name: scheduledRecords.find(record => record.schedule_id === scheduleId)?.schedule_name || '定时连续运行',
    records: scheduledRecords.filter(record => record.schedule_id === scheduleId),
  }));
  const automaticRecordItem = (record: FlowRunAutomaticRecordSummary) => {
    const ready = record.plan?.readiness?.ready ?? false;
    const stateLabel = record.state === 'DRAFT' ? ready ? '草稿已就绪' : '草稿待补齐' : FLOW_STATE_LABELS[record.state] ?? record.state;
    return <article key={record.id} className={automaticSelectedIds.has(record.id) ? 'active' : ''} data-record-state={record.state.toLowerCase()}><button type="button" className="automatic-record-select" aria-pressed={automaticSelectedIds.has(record.id)} onClick={event => onSelectAutomatic(record.id, modifiers(event))}><i title={stateLabel} aria-label={stateLabel}/><span><b>{record.name}</b></span></button>{record.state === 'DRAFT' && <button type="button" className="automatic-record-start" aria-label={`启动连续运行 ${record.name}`} disabled={!ready || Boolean(automaticBusyId)} onClick={() => onStartAutomatic(record)}><Play size={12}/>{automaticBusyId === record.id ? '启动中…' : '启动'}</button>}</article>;
  };
  const manualToolbar = mode === 'MANUAL' ? <div className="automatic-record-toolbar manual-record-toolbar"><button type="button" className="secondary" disabled={stepwiseCount > 1 ? Boolean(manualBusyId) : !canCopyManualRecord || Boolean(manualBusyId)} onClick={stepwiseCount > 1 ? onExportManual : onCopyManual}><Copy size={13}/>{manualBusyId ? '处理中…' : stepwiseCount > 1 ? `导出 (${stepwiseCount})` : '拷贝'}</button><button type="button" className="danger" disabled={!canDeleteManualRecords || Boolean(manualBusyId)} onClick={onDeleteManualRecord}><Trash2 size={13}/>{stepwiseCount > 1 ? `删除 (${stepwiseCount})` : '删除'}</button><button type="button" className="primary" disabled={Boolean(manualBusyId)} onClick={onCreateManualRecord}><Plus size={13}/>新增</button></div> : null;
  const nodeRecordLabel = '逐步运行记录';
  const manualRecordItem = (record: FlowRunStepwiseRecord) => {
    const stateLabel = FLOW_STATE_LABELS[record.state] ?? record.state;
    const launch = stepwiseLaunch?.recordId === record.id ? stepwiseLaunch : undefined;
    return <article key={record.id} className={stepwiseSelectedIds.has(record.id) ? 'active' : ''} data-record-state={record.state.toLowerCase()}>
      <button type="button" className="automatic-record-select" aria-pressed={stepwiseSelectedIds.has(record.id)} onClick={event => onSelectManualRecord(record.id, modifiers(event))}><i title={stateLabel} aria-label={stateLabel}/><span><b>{record.name}</b></span></button>
      {launch && <button type="button" className="automatic-record-start" aria-label={`${launch.rerun ? '重跑' : '启动'}逐步运行 ${record.name}`} disabled={!launch.ready || launch.busy} onClick={launch.onStart}><Play size={12}/>{launch.busy ? `${launch.rerun ? '重跑' : '启动'}中…` : launch.rerun ? '重跑' : '启动'}</button>}
    </article>;
  };
  const allRecordItem = (item: { kind: WorkbenchMode; record: FlowRunStepwiseRecord | FlowRunAutomaticRecordSummary; startedAt: string }) => {
    const active = item.kind === 'AUTOMATIC' ? automaticSelectedIds.has(item.record.id) : stepwiseSelectedIds.has(item.record.id);
    const state = item.record.state === 'DRAFT' ? '草稿' : FLOW_STATE_LABELS[item.record.state] ?? item.record.state;
    const detail = item.kind === 'AUTOMATIC'
      ? `${(item.record as FlowRunAutomaticRecordSummary).progress.accepted}/${(item.record as FlowRunAutomaticRecordSummary).plan.reachable_node_count} 节点完成`
      : (item.record as FlowRunStepwiseRecord).start_node_key ? '从已选起始节点逐步执行' : '等待配置起始节点';
    return <article key={`${item.kind}:${item.record.id}`} className={`unified-run-record ${active ? 'active' : ''}`}><button type="button" aria-pressed={active} onClick={() => selectAllRecord(item)}><i/><span><small>{item.kind === 'AUTOMATIC' ? '连续运行' : '逐步运行'} · {state}</small><b>{item.record.name}</b><em>{detail}</em></span><time>{new Date(item.startedAt).toLocaleString()}</time></button></article>;
  };
  const currentCount = listFilter === 'AUTOMATIC' ? automaticCount : listFilter === 'MANUAL' ? stepwiseCount : automaticCount + stepwiseCount;
  return <aside className="run-rail flow-run-inner-rail" onClick={event => { if (!isInteractiveClick(event.target)) onClearSelection(); }}>
    <div className="run-rail-fixed">
      <header className="unified-run-rail-head"><span><b>运行记录</b><small>选择记录后在右侧查看与操作</small></span><button type="button" className="primary" onClick={onCreateRecord}><Plus size={13}/>新建运行</button></header>
      <nav className="inner-run-mode-tabs unified-run-filter" role="tablist" aria-label="运行记录类型"><button type="button" role="tab" aria-selected={listFilter === 'ALL'} className={listFilter === 'ALL' ? 'active' : ''} onClick={() => onListFilterChange('ALL')}>全部</button><button type="button" role="tab" aria-selected={listFilter === 'MANUAL'} className={listFilter === 'MANUAL' ? 'active' : ''} onClick={() => onListFilterChange('MANUAL')}>逐步</button><button type="button" role="tab" aria-selected={listFilter === 'AUTOMATIC'} className={listFilter === 'AUTOMATIC' ? 'active' : ''} onClick={() => onListFilterChange('AUTOMATIC')}>连续</button></nav>
      {listFilter === 'MANUAL' ? manualToolbar : listFilter === 'AUTOMATIC' ? <div className="automatic-record-toolbar"><button type="button" className="secondary" disabled={automaticCount > 1 ? Boolean(automaticBusyId) : !selectedAutomaticId || Boolean(automaticBusyId)} onClick={automaticCount > 1 ? onExportAutomatic : onCopyAutomatic}><Copy size={13}/>{automaticBusyId ? '处理中…' : automaticCount > 1 ? `导出 (${automaticCount})` : '拷贝'}</button><button type="button" className="danger" disabled={!automaticCount || Boolean(automaticBusyId)} onClick={onDeleteAutomatic}><Trash2 size={13}/>{automaticCount > 1 ? `删除 (${automaticCount})` : '删除'}</button></div> : <div className="unified-run-selection-note">已选择 {currentCount} 条记录；切换类型后可执行对应导出、拷贝或删除。</div>}
    </div>
    <section className="run-history-panel" aria-label="运行记录">
      <div className="run-history-title"><b>{listFilter === 'ALL' ? '全部运行记录' : listFilter === 'AUTOMATIC' ? '连续运行记录' : nodeRecordLabel}</b></div>
      <div className="run-history-scroll">
        {listFilter === 'ALL' ? <div className="automatic-record-list unified-run-record-list">{visibleAllRecords.map(allRecordItem)}{!records.length && <p>暂无运行记录，点击“新建运行”创建。</p>}</div> : listFilter === 'MANUAL' ? <div className="automatic-record-list node-record-list">{visibleManualRecords.map(manualRecordItem)}{!manualRecords.length && <p>暂无逐步运行记录，点击“新建运行”创建。</p>}</div> : <div className="automatic-record-list">{standaloneAutomaticRecords.map(automaticRecordItem)}{scheduleGroups.map(group => { const open = !collapsedScheduleIds.has(group.id); return <section className="automatic-schedule-directory" key={group.id}><button type="button" className="automatic-schedule-directory-toggle" aria-expanded={open} onClick={() => setCollapsedScheduleIds(current => { const next = new Set(current); if (next.has(group.id)) next.delete(group.id); else next.add(group.id); return next; })}>{open ? <ChevronDown size={13}/> : <ChevronRight size={13}/>}<FolderClosed size={13}/><span><b>{group.name}</b><small>{group.records.length} 条定时连续运行记录</small></span></button>{open && <div className="automatic-schedule-directory-records">{group.records.map(automaticRecordItem)}</div>}</section>; })}{automaticError ? <p className="error">连续运行记录加载失败：{automaticError}</p> : !automaticRecords.length && <p>暂无连续运行记录。</p>}</div>}
      </div>
      <Pagination page={recordPage} pageSize={RUN_RAIL_PAGE_SIZE} total={records.length} onPageChange={setRecordPage} variant="arrows"/>
    </section>
  </aside>;
}

function isInteractiveClick(target: EventTarget | null): boolean {
  return target instanceof Element && Boolean(target.closest('button, a, input, textarea, select, [role="button"]'));
}

function isFlowInternalClick(target: EventTarget | null): boolean {
  return target instanceof Element && Boolean(target.closest(
    'button, a, input, textarea, select, [role="button"], .react-flow__node, .react-flow__edge, .react-flow__controls, .run-side-panel',
  ));
}

type RuntimePortDirection = 'INPUT' | 'OUTPUT';
type SnapshotGraphNodeData = {
  label: string;
  status: string;
  stateLabel?: string;
  activeFlowTarget: boolean;
  visits: number;
  inputs: IOField[];
  outputs: IOField[];
  onAddRuntimePort?: (direction: RuntimePortDirection) => void;
  canConfigureRuntimePorts: boolean;
};

function SnapshotGraphNode({ data, selected }: NodeProps<Node<SnapshotGraphNodeData>>) {
  const execution = data.stateLabel || (data.visits ? `运行 ${data.visits} 次` : '');
  const addPort = (event: ReactMouseEvent, direction: RuntimePortDirection) => {
    event.stopPropagation();
    data.onAddRuntimePort?.(direction);
  };
  return <article className={`flow-asset-node run-graph-node ${data.status}${data.activeFlowTarget ? ' flow-active-target' : ''}${selected ? ' snapshot-selected' : ''}`} data-selected={selected || undefined} data-active-flow-target={data.activeFlowTarget || undefined}>
    <Handle id="flow-target" className="flow-direction-handle run-flow-handle" type="target" position={Position.Left} isConnectable={false}/>
    <div className="flow-node-head"><span className="flow-node-kind">AGENT</span>{data.activeFlowTarget && <span className="flow-active-target-marker">当前流转节点</span>}{execution && <small className="run-node-execution">{execution}{data.stateLabel && data.visits ? ` · 运行 ${data.visits} 次` : ''}</small>}</div>
    <strong>{data.label}</strong>
    {[...data.inputs, ...data.outputs].some(field => field.runtime_port) && <small>含运行端口</small>}
    <div className="flow-port-groups"><section aria-label="输入端口"><span>输入</span>{data.inputs.length ? data.inputs.map(field => <div className={`flow-port-row flow-port-input${field.runtime_port ? ' runtime-port' : ''}`} key={field.field_key}><Handle id={`input:${field.field_key}`} className="data-port-handle run-data-handle input" type="target" position={Position.Left} isConnectable={Boolean(data.canConfigureRuntimePorts && field.runtime_port)}/><b>{fieldName(field)}</b><small>{field.data_type}{field.runtime_port ? ' · 本次运行' : ''}</small></div>) : <div className="flow-port-row flow-port-input"><em>无输入</em></div>}{data.onAddRuntimePort && <button type="button" className="run-port-add" onClick={event => addPort(event, 'INPUT')}><Plus size={12}/>新增输入</button>}</section><section aria-label="输出端口"><span>输出</span>{data.outputs.length ? data.outputs.map(field => <div className={`flow-port-row flow-port-output${field.runtime_port ? ' runtime-port' : ''}`} key={field.field_key}><b>{fieldName(field)}</b><small>{field.data_type}{field.output_scope && field.output_scope !== 'FLOW' ? ` · ${field.output_scope === 'CASE' ? 'Case' : '观察'}` : ''}{field.runtime_port ? ' · 本次运行' : ''}</small><Handle id={`output:${field.field_key}`} className="data-port-handle run-data-handle output" type="source" position={Position.Right} isConnectable={Boolean(data.canConfigureRuntimePorts && field.runtime_port)}/></div>) : <div className="flow-port-row flow-port-output"><em>无输出</em></div>}{data.onAddRuntimePort && <button type="button" className="run-port-add" onClick={event => addPort(event, 'OUTPUT')}><Plus size={12}/>新增输出</button>}</section></div>
    <Handle id="flow-source" className="flow-direction-handle run-flow-handle" type="source" position={Position.Right} isConnectable={false}/>
  </article>;
}

const runSnapshotNodeTypes = { snapshotNode: SnapshotGraphNode };

function reachableNodeKeys(run: FlowRun, startNodeKey?: string, snapshotId?: string): Set<string> {
  const snapshot = (snapshotId ? run.snapshots.find(item => item.id === snapshotId) : undefined)
    ?? run.snapshots.find(item => item.id === run.active_snapshot_id)
    ?? run.snapshots.at(-1);
  if (!startNodeKey || !snapshot) return new Set(snapshot?.definition.nodes.map(node => node.instance_key));
  const downstream = new Map<string, string[]>();
  for (const edge of snapshot.definition.edges ?? []) {
    const targets = downstream.get(edge.source_instance_key) ?? [];
    targets.push(edge.target_instance_key);
    downstream.set(edge.source_instance_key, targets);
  }
  const reachable = new Set<string>();
  const pending = [startNodeKey];
  while (pending.length) {
    const key = pending.pop();
    if (!key || reachable.has(key)) continue;
    reachable.add(key);
    pending.push(...(downstream.get(key) ?? []));
  }
  return reachable;
}

/** A draft node becomes configurable once every in-scope predecessor has a
 * saved plan. Input readiness remains a start-time concern, so users can
 * complete and review the whole continuous chain before providing live data. */
function unlockedAutomaticNodeKeys(run: FlowRun, record: FlowRunAutomaticRecord): Set<string> {
  const snapshot = run.snapshots.find(item => item.id === run.active_snapshot_id) ?? run.snapshots.at(-1);
  if (!snapshot || record.state !== 'DRAFT') return new Set(record.reachable_node_keys);
  const reachable = new Set(record.reachable_node_keys);
  const savedPlans = new Set(Object.keys(record.node_plans));
  const predecessors = new Map<string, string[]>();
  for (const edge of snapshot.definition.edges ?? []) {
    if (!reachable.has(edge.source_instance_key) || !reachable.has(edge.target_instance_key)) continue;
    const items = predecessors.get(edge.target_instance_key) ?? [];
    items.push(edge.source_instance_key);
    predecessors.set(edge.target_instance_key, items);
  }
  const unlocked = new Set<string>();
  for (const key of record.reachable_node_keys) {
    const upstream = predecessors.get(key) ?? [];
    if (key === record.start_node_key || upstream.every(parent => savedPlans.has(parent))) unlocked.add(key);
  }
  return unlocked;
}

function readyAutomaticPlanKeys(record?: FlowRunAutomaticRecord): Set<string> {
  if (!record) return new Set();
  const incomplete = new Set(record.readiness.issues.map(issue => issue.node_key));
  return new Set(Object.keys(record.node_plans).filter(key => !incomplete.has(key)));
}

function SnapshotGraph({ run, snapshotId, draftDefinition, selectedKey, activeNodeRunId, activeNodeKey, onSelect, onDoubleSelect, onClearSelection, onAddRuntimePort, onConnectRuntimePorts, reachableKeys, selectableKeys, configuredPlanKeys, executionRun, missingPlanKeys, showExecutionState = true, neutralHelp, neutralView = false }: { run: FlowRun; snapshotId?: string; draftDefinition?: SnapshotDefinition; selectedKey?: string; activeNodeRunId?: string; activeNodeKey?: string; onSelect: (key: string) => void; onDoubleSelect?: (key: string) => void; onClearSelection?: () => void; onAddRuntimePort?: (nodeKey: string, direction: RuntimePortDirection) => void; onConnectRuntimePorts?: (connection: Connection) => void; reachableKeys?: Iterable<string>; selectableKeys?: Iterable<string>; configuredPlanKeys?: Iterable<string>; executionRun?: FlowRun; missingPlanKeys?: Iterable<string>; showExecutionState?: boolean; neutralHelp?: string; neutralView?: boolean }) {
  const [linkMode, setLinkMode] = useState<'flow' | 'data'>('flow');
  // A NodeAttempt executes against its immutable snapshot. A runtime draft is
  // previewed separately and is never substituted for an Attempt's history.
  const snapshot = useMemo(() => draftDefinition ? { id: 'runtime-revision-draft', definition: draftDefinition, definition_hash: 'draft' } : (snapshotId ? run.snapshots.find(item => item.id === snapshotId) : undefined)
    ?? run.snapshots.find(item => item.id === run.active_snapshot_id)
    ?? run.snapshots.at(-1), [draftDefinition, run.active_snapshot_id, run.snapshots, snapshotId]);
  const reachable = useMemo(() => new Set(reachableKeys ?? (snapshot?.definition.nodes ?? []).map(node => node.instance_key)), [reachableKeys, snapshot]);
  const selectable = useMemo(() => new Set(selectableKeys ?? reachable), [reachable, selectableKeys]);
  const configuredPlans = useMemo(() => new Set(configuredPlanKeys), [configuredPlanKeys]);
  const missingPlans = useMemo(() => new Set(missingPlanKeys), [missingPlanKeys]);
  const [graphNodes, edges] = useMemo(() => {
    const graphNodes: Node<SnapshotGraphNodeData>[] = (snapshot?.definition.nodes ?? []).map(item => {
      const visits = (executionRun?.node_runs ?? []).filter(nodeRun => nodeRun.flow_node_snapshot_key === item.instance_key);
      const latest = visits.at(-1);
      const latestAttempt = latest?.attempts.at(-1);
      const activeFlowTarget = Boolean(activeNodeRunId && latest?.id === activeNodeRunId || activeNodeKey && item.instance_key === activeNodeKey);
      const blocked = latestAttempt?.state === 'START_BLOCKED' || latestAttempt?.state === 'END_BLOCKED';
      const waiting = latestAttempt?.state === 'WAITING_HUMAN'
        || latestAttempt?.state === 'WAITING_CONFIRMATION'
        || latestAttempt?.state === 'WAITING_ACCEPTANCE';
      const status = neutralView ? 'neutral'
        : !reachable.has(item.instance_key) ? 'out-of-scope'
        : !selectable.has(item.instance_key) ? 'automatic-locked'
          : showExecutionState && (latest?.state === 'FAILED' || (latest?.state === 'ACTIVE' && blocked)) ? 'failed'
          : configuredPlans.has(item.instance_key) ? 'automatic-configured'
          : missingPlans.has(item.instance_key) ? 'automatic-missing'
          : !showExecutionState ? 'neutral'
            : latest?.state === 'ACTIVE' ? waiting ? 'waiting' : 'current'
              : latest?.state === 'ACCEPTED' ? 'accepted'
                : latest?.state === 'CANCELLED' ? 'cancelled' : 'inactive';
      const stateLabel = showExecutionState
        ? status === 'current' ? (latestAttempt ? ATTEMPT_STATE_LABELS[latestAttempt.state] : '当前激活')
          : status === 'waiting' || status === 'failed' ? (latestAttempt ? ATTEMPT_STATE_LABELS[latestAttempt.state] : undefined)
            : status === 'accepted' ? '已完成' : status === 'cancelled' ? '已取消' : undefined
        : undefined;
              return { id: item.instance_key, type: 'snapshotNode', selected: item.instance_key === selectedKey, selectable: selectable.has(item.instance_key), position: { x: item.position_x, y: item.position_y }, data: { label: item.alias || item.asset.name, status, stateLabel, activeFlowTarget, visits: showExecutionState ? visits.length : 0, inputs: runtimeNodeInputs(item), outputs: runtimeNodeOutputs(item), onAddRuntimePort: onAddRuntimePort && !visits.length ? (direction: RuntimePortDirection) => onAddRuntimePort(item.instance_key, direction) : undefined, canConfigureRuntimePorts: Boolean(onAddRuntimePort) && !visits.length } };
    });
    const directionEdges: Edge[] = (snapshot?.definition.edges ?? []).map((item, index) => ({ id: `flow-${item.id ?? index}`, source: item.source_instance_key, sourceHandle: 'flow-source', target: item.target_instance_key, targetHandle: 'flow-target', type: 'bezier', className: 'flow-direction-edge' }));
    const mappingEdges = withMappingLabelOffsets((snapshot?.definition.port_mappings ?? []).map((item, index) => ({
      id: `mapping-${item.id ?? index}`,
      source: item.source_instance_key,
      sourceHandle: `output:${item.source_output_key}`,
      target: item.target_instance_key,
      targetHandle: `input:${item.target_input_key}`,
      type: 'bezier',
      className: 'flow-mapping-edge',
      label: `${fieldName(snapshot?.definition.nodes.find(node => node.instance_key === item.source_instance_key)?.asset.outputs.find(field => field.field_key === item.source_output_key))} → ${fieldName(snapshot?.definition.nodes.find(node => node.instance_key === item.target_instance_key)?.asset.inputs.find(field => field.field_key === item.target_input_key))}`,
    })));
    const graphEdges = [
      ...directionEdges.map(edge => ({ ...edge, selectable: false, style: { opacity: linkMode === 'flow' ? 1 : 0.16 } })),
      ...mappingEdges.map(edge => ({ ...edge, selectable: false, style: { opacity: linkMode === 'data' ? 1 : 0.16 } })),
    ];
    return [graphNodes, graphEdges] as const;
  }, [activeNodeKey, activeNodeRunId, configuredPlans, executionRun?.node_runs, linkMode, missingPlans, neutralView, onAddRuntimePort, reachable, selectable, selectedKey, showExecutionState, snapshot]);
  const [nodes, setNodes, onNodesChange] = useNodesState<Node<SnapshotGraphNodeData>>([]);
  useEffect(() => {
    setNodes(current => graphNodes.map(node => ({
      ...node,
      // A FlowRun always renders its frozen definition, but arranging this
      // read-only view is a local browser preference and must not mutate it.
      position: current.find(item => item.id === node.id)?.position ?? node.position,
    })));
  }, [graphNodes, setNodes]);
  const graphKey = `${GRAPH_RENDER_REVISION}:${snapshot?.id ?? 'snapshot'}:${snapshot?.definition_hash ?? ''}`;
  const canvasRef = useRef<HTMLDivElement>(null);
  const fitGraph = useRef<(() => void) | null>(null);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let width = canvas.clientWidth, height = canvas.clientHeight;
    let frame = 0;
    const observer = new ResizeObserver(() => {
      if (canvas.clientWidth === width && canvas.clientHeight === height) return;
      width = canvas.clientWidth; height = canvas.clientHeight;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => { if (width && height) fitGraph.current?.(); });
    });
    observer.observe(canvas);
    return () => { observer.disconnect(); cancelAnimationFrame(frame); };
  }, [graphKey]);

  const help = neutralView ? neutralHelp ?? '选择一条运行记录后查看执行状态。' : selectable.size < reachable.size ? '灰色节点需先完成上游配置；红色节点仍需补齐当前配置。' : missingPlans.size ? '红色节点尚未完成连续运行配置；点击节点可单独配置。' : showExecutionState ? '灰色节点尚未激活；实线表示流程走向，蓝线表示产物映射。可拖拽节点调整当前视图。' : `${neutralHelp ?? '选择一条运行记录后查看执行状态。'} 可拖拽节点调整当前视图。`;
  return <section className="run-graph" data-graph-render-revision={GRAPH_RENDER_REVISION}><header><b>流程图</b><span className="run-graph-help" title={help} aria-label={help}><Info size={13}/></span><div className="flow-link-mode run-link-mode" aria-label="运行图连线模式"><button type="button" className={linkMode === 'flow' ? 'active' : ''} aria-pressed={linkMode === 'flow'} onClick={() => setLinkMode('flow')}>流程走向</button><button type="button" className={linkMode === 'data' ? 'active' : ''} aria-pressed={linkMode === 'data'} onClick={() => setLinkMode('data')}>产物流转</button></div><code title={`定义 Hash ${snapshot?.definition_hash ?? ''}`}>{snapshot?.definition_hash.slice(0, 8)}</code></header><div className="run-graph-canvas" ref={canvasRef}><ReactFlow key={graphKey} onInit={instance => { fitGraph.current = () => { void instance.fitView({ padding: 0.16, duration: 0 }); }; }} nodeTypes={runSnapshotNodeTypes} edgeTypes={flowMappingEdgeTypes} nodes={nodes} edges={edges} onNodesChange={onNodesChange} nodesConnectable={Boolean(onConnectRuntimePorts)} fitView onConnect={connection => onConnectRuntimePorts?.(connection)} onPaneClick={onClearSelection} onNodeClick={(_, node) => { if (selectable.has(node.id)) onSelect(node.id); }} onNodeDoubleClick={(_, node) => { if (selectable.has(node.id)) onDoubleSelect?.(node.id); }}><Background/><Controls showInteractive={false}/></ReactFlow></div></section>;
}

function RuntimePortDialog({ node, direction, onClose, onSave }: { node: SnapshotFlowNode; direction: RuntimePortDirection; onClose: () => void; onSave: (field: IOField) => void }) {
  const fields = direction === 'INPUT' ? runtimeNodeInputs(node) : runtimeNodeOutputs(node);
  const prefix = direction === 'INPUT' ? 'runtime_input' : 'runtime_output';
  const [displayName, setDisplayName] = useState('');
  const [dataType, setDataType] = useState<IOField['data_type']>('URL');
  const [description, setDescription] = useState('');
  const name = displayName.trim();
  const save = () => {
    let suffix = fields.filter(field => field.runtime_port).length + 1;
    let fieldKey = `${prefix}_${suffix}`;
    while (fields.some(field => field.field_key === fieldKey)) fieldKey = `${prefix}_${++suffix}`;
    onSave({ field_key: fieldKey, display_name: name, data_type: dataType, description: description.trim(), required: false, runtime_port: true, ...(direction === 'OUTPUT' ? { output_scope: 'FLOW' } : {}) });
  };
  return <div className="modal-backdrop"><section className="modal runtime-port-dialog" role="dialog" aria-modal="true" aria-label="新增运行端口"><header><div><span className="eyebrow">RUN PORT</span><h2>新增本次运行{direction === 'INPUT' ? '输入' : '输出'}</h2><p>{direction === 'INPUT' ? '未连线的新增输入为可选项，可留空后启动节点。' : '输出可按需连接到其他未启动节点的本次运行输入。'}</p></div><button type="button" className="ghost" onClick={onClose}><X size={17}/></button></header><label>名称<input autoFocus value={displayName} onChange={event => setDisplayName(event.target.value)}/></label><label>数据类型<LaunchOptionMenu label="运行端口数据类型" value={dataType} options={[{ value: 'URL', label: 'URL' }, { value: 'FILE', label: 'FILE' }]} onChange={value => setDataType(value as IOField['data_type'])}/></label><label>说明<textarea value={description} onChange={event => setDescription(event.target.value)}/></label><footer><button type="button" className="ghost" onClick={onClose}>取消</button><button type="button" className="primary" disabled={!name} onClick={save}>保存端口</button></footer></section></div>;
}

type GateHistoryGroup = {
  key: string;
  title: string;
  description: string;
  policy?: GatePolicy;
  evaluations: GateEvaluation[];
  platform?: boolean;
};

function GateList({ evaluations, policies = [], onViewDetails }: { evaluations: GateEvaluation[]; policies?: GatePolicy[]; onViewDetails?: (evaluation: GateEvaluation) => void }) {
  const [selected, setSelected] = useState<GateHistoryGroup>();
  const configured = [...policies].sort((left, right) => (left.stage === right.stage ? left.position - right.position : left.stage === 'START' ? -1 : 1));
  const configuredKeys = new Set(configured.map(item => item.id).filter((id): id is string => Boolean(id)));
  const sortEvaluations = (items: GateEvaluation[]) => [...items].sort((left, right) => new Date(right.created_at).getTime() - new Date(left.created_at).getTime() || right.evaluation_attempt - left.evaluation_attempt);
  const labelFor = (stage: GatePolicy['stage'], position: number) => `门禁 ${position + 1}${stage === 'START' ? '（启动）' : ''}`;
  const summary = (value: unknown, empty: string) => String(value || '').trim().replace(/\s+/g, ' ').slice(0, 64) || empty;
  const status = (evaluation: GateEvaluation) => gateDecisionText(evaluation.decision);
  const platformReviews = evaluations.filter(item => item.is_platform_output_review || item.policy_snapshot_key === '__platform_output_contract__');
  const legacyGroups = new Map<string, GateEvaluation[]>();
  evaluations.filter(item => !item.is_platform_output_review && item.policy_snapshot_key !== '__platform_output_contract__' && !configuredKeys.has(item.policy_snapshot_key)).forEach(item => {
    const key = `${item.stage}:${item.policy_snapshot_key}`;
    legacyGroups.set(key, [...(legacyGroups.get(key) ?? []), item]);
  });
  if (!configured.length && !legacyGroups.size && !platformReviews.length) return <div className="empty compact">本轮未配置门禁。</div>;
  const groups: GateHistoryGroup[] = [
    ...configured.map(policy => ({
      key: policy.id ?? `${policy.stage}-${policy.position}`,
      title: labelFor(policy.stage, policy.position),
      description: '门禁定义与审查记录',
      policy,
      evaluations: policy.id ? evaluations.filter(item => item.stage === policy.stage && item.policy_snapshot_key === policy.id) : [],
    })),
    ...[...legacyGroups.entries()].map(([key, items]) => ({ key: `legacy:${key}`, title: `${labelFor(items[0].stage, items[0].policy_position)}（历史）`, description: '历史门禁定义不可用，审查记录仍可查看。', evaluations: items })),
    ...(platformReviews.length ? [{ key: 'platform-output-review', title: '平台交付与映射校验记录', description: '确定性校验，不使用门禁提示词、脚本或模型。', evaluations: platformReviews, platform: true }] : []),
  ];
  return <div className="gate-results gate-overview-list">{groups.map(group => {
    const latest = sortEvaluations(group.evaluations)[0];
    return <button type="button" className="gate-overview-row" key={group.key} onClick={() => setSelected(group)}><span><b>{group.title}</b><small>{latest ? `${new Date(latest.created_at).toLocaleString()} · ${summary(latest.result.summary, latest.decision === 'ERROR' ? '门禁执行未完成' : '未记录审查摘要')}` : '尚无审查记录'}</small>{latest?.usage && <small>{usageLabel(latest.usage)}</small>}</span><strong className={latest?.decision === 'PASS' ? 'good' : latest ? 'bad' : 'neutral'}>{latest ? status(latest) : '未执行'}</strong><em>{group.evaluations.length} 条</em><ChevronRight size={15}/></button>;
  })}{selected && <GateHistoryDialog group={selected} onClose={() => setSelected(undefined)} onViewDetails={evaluation => { setSelected(undefined); onViewDetails?.(evaluation); }}/>}</div>;
}

function GateHistoryDialog({ group, onClose, onViewDetails }: { group: GateHistoryGroup; onClose: () => void; onViewDetails?: (evaluation: GateEvaluation) => void }) {
  useEscapeClose(onClose);
  const [definition, setDefinition] = useState<{ policy: GatePolicy; kind: 'prompt' | 'python' | 'model' }>();
  const [page, setPage] = useState(1);
  const sorted = [...group.evaluations].sort((left, right) => new Date(right.created_at).getTime() - new Date(left.created_at).getTime() || right.evaluation_attempt - left.evaluation_attempt);
  const pageSize = 5;
  const visible = sorted.slice((page - 1) * pageSize, page * pageSize);
  const summary = (value: unknown, empty: string) => String(value || '').trim().replace(/\s+/g, ' ').slice(0, 64) || empty;
  const status = (evaluation: GateEvaluation) => gateDecisionText(evaluation.decision);
  const preset = group.policy?.agent_preset ?? {};
  return <div className="modal-backdrop gate-history-backdrop" role="dialog" aria-modal="true" aria-label={`${group.title}详情`} onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}><section className="modal gate-history-dialog"><header><div><span className="eyebrow">GATE HISTORY</span><h2>{group.title}</h2><small>{group.description}</small></div><button type="button" className="ghost" aria-label={`关闭${group.title}详情`} onClick={onClose}><X size={17}/></button></header><div className="gate-history-dialog-body">{group.policy && <section className="gate-definition-list"><h3>门禁定义</h3><article><span><b>判定提示词</b><small>{summary(group.policy.config.prompt, '未配置')}</small></span><button type="button" className="secondary" onClick={() => setDefinition({ policy: group.policy!, kind: 'prompt' })}>查看</button></article><article><span><b>可选 Python 脚本</b><small>{summary(group.policy.config.code, '未配置')}</small></span><button type="button" className="secondary" onClick={() => setDefinition({ policy: group.policy!, kind: 'python' })}>查看</button></article><article><span><b>模型配置</b><small>{preset.model_provider_id || '未记录供应商'} · {preset.model_name || '未选择模型'}{preset.reasoning_effort ? ` · ${preset.reasoning_effort}` : ''}</small></span><button type="button" className="secondary" onClick={() => setDefinition({ policy: group.policy!, kind: 'model' })}>查看</button></article></section>}<section className="gate-review-records"><header><span><h3>执行记录</h3><small>每次 Gate 执行独立留存；点击查看详情。</small></span><em>{sorted.length} 条记录</em></header>{visible.length ? <div>{visible.map(evaluation => <article className="gate-review-record" key={evaluation.id}><span><b>第 {evaluation.evaluation_attempt} 次执行</b><small>{new Date(evaluation.created_at).toLocaleString()} · {summary(evaluation.result.summary, evaluation.decision === 'ERROR' ? '门禁执行未完成' : '未记录审查摘要')}</small></span><strong className={evaluation.decision === 'PASS' ? 'good' : 'bad'}>{status(evaluation)}</strong>{onViewDetails && <button type="button" className="ghost gate-conversation-button" onClick={() => onViewDetails(evaluation)}><Eye size={13}/>查看详情</button>}</article>)}</div> : <div className="empty compact">尚无审查记录。</div>}<Pagination page={page} pageSize={pageSize} total={sorted.length} onPageChange={setPage}/></section></div></section>{definition?.kind === 'prompt' && <GateContentDialog kind="prompt" initial={String(definition.policy.config.prompt || '')} readOnly onClose={() => setDefinition(undefined)} onSave={() => undefined}/>} {definition?.kind === 'python' && <GateContentDialog kind="python" initial={String(definition.policy.config.code || '')} readOnly onClose={() => setDefinition(undefined)} onSave={() => undefined}/>} {definition?.kind === 'model' && <GateModelDetailDialog policy={definition.policy} onClose={() => setDefinition(undefined)}/>}</div>;
}

function GateModelDetailDialog({ policy, onClose }: { policy: GatePolicy; onClose: () => void }) {
  useEscapeClose(onClose);
  const preset = policy.agent_preset ?? {};
  return <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="查看门禁模型配置" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}><section className="modal gate-model-detail-dialog"><header><div><span className="eyebrow">FROZEN GATE MODEL</span><h2>模型配置</h2></div><button type="button" className="ghost" aria-label="关闭模型配置" onClick={onClose}><X size={17}/></button></header><p>这是本轮门禁策略冻结的模型配置；单次审查详情会显示该次实际执行的配置。</p><dl><dt>模型供应商</dt><dd>{preset.model_provider_id || '未记录'}</dd><dt>模型</dt><dd>{preset.model_name || '未记录'}</dd><dt>思考程度</dt><dd>{preset.reasoning_effort || '默认'}</dd></dl><footer><button type="button" className="primary" onClick={onClose}>完成</button></footer></section></div>;
}

function gateResultText(value: unknown) {
  const text = String(value ?? '').trim();
  const translations: Record<string, string> = {
    'Insufficient evidence to establish a passing gate result.': '证据不足，无法判定门禁通过。',
    'No candidate artifact was reviewed in the available activity.': '本次执行中没有可供审查的候选产物。',
    'No validation results or acceptance-criteria checks were provided.': '未提供可验证的结果或验收标准检查。',
    'OpenHands completed without a formal FinishAction identity; outputs cannot be registered.': 'Agent 已返回结果，但 OpenHands 未提供可核验的正式完成事件标识，因此平台不会登记节点产物。',
    'OpenHands completed without a formal completion event identity': 'Agent 已返回结果，但 OpenHands 未提供可核验的正式完成事件标识。',
  };
  return translations[text] ?? text;
}

const OUTPUT_PROJECTION_ERROR = /^(RUNTIME_OUTPUT_MISSING|RUNTIME_OUTPUT_INVALID|RUNTIME_OUTPUT_FILE_NOT_FOUND|ARTIFACT_FILE_INVALID|ARTIFACT_FILE_TOO_LARGE):/;

function attemptErrorText(attempt: NodeAttempt): string | undefined {
  if (attempt.error_code === 'RUNTIME_COMPLETION_IDENTITY_MISSING') {
    return 'Agent 已返回结果，但 OpenHands 未提供可核验的正式完成事件标识；为避免将错误会话结果登记为节点产物，平台已暂停流转。可先从当前会话确认候选交付物，再点击“从 OpenHands 对账并补登”。';
  }
  if (attempt.error_code === 'RUNTIME_COMPLETION_IDENTITY_UNKNOWN') {
    return '平台尚未能确认当前 OpenHands 活跃分支的正式完成事件标识；为避免错误登记节点产物，平台已暂停流转。可点击“从 OpenHands 对账并补登”。';
  }
  // Continuous runs record the same native output-projection failure under
  // their scheduler code; present it exactly like a stepwise run.
  const outputProjectionFailure = attempt.error_code === 'RUNTIME_OUTPUT_PROJECTION_FAILED'
    || (attempt.error_code === 'AUTOMATIC_RUNTIME_DELIVERY_FAILED' && OUTPUT_PROJECTION_ERROR.test(attempt.error_detail ?? ''));
  if (outputProjectionFailure) {
    return `Agent 已结束本轮执行，但平台无法将候选交付物冻结为节点产物：${gateResultText(attempt.error_detail)}。请在节点会话中修订输出后再次提交；当前节点不会自动流转到下游。`;
  }
  return attempt.error_detail ? gateResultText(attempt.error_detail) : undefined;
}

function gateDecisionText(decision: GateEvaluation['decision']) {
  return decision === 'PASS' ? '通过' : decision === 'FAIL' ? '未通过' : '执行异常';
}

function mergeGateConversationEvents(older: OpenHandsConversationEvent[], newer: OpenHandsConversationEvent[]) {
  const events = new Map(older.map(event => [event.id, event]));
  for (const event of newer) events.set(event.id, event);
  return [...events.values()];
}

type GateConversationRecord = {
  id: string;
  kind: 'question' | 'answer';
  title: string;
  content: string;
};

function gateConversationRecords(events: OpenHandsConversationEvent[]): GateConversationRecord[] {
  const questions: GateConversationRecord[] = [];
  const answers: GateConversationRecord[] = [];
  for (const event of events) {
    const source = String(event.payload.source ?? '').toLowerCase();
    const content = String(event.payload.content ?? '').trim();
    if (event.event_type === 'MESSAGE' && (source === 'user' || source === 'human')) {
      const displayContent = String(event.payload.display_content ?? content).trim();
      if (displayContent) questions.push({ id: event.id, kind: 'question', title: '审查提问', content: displayContent });
      continue;
    }
    const isAssistantMessage = isOpenHandsAgentReply(event);
    const isFinishAnswer = event.event_type === 'COMPLETED' && event.payload.event_name === 'FinishAction';
    if ((isAssistantMessage || isFinishAnswer) && content) {
      answers.push({ id: event.id, kind: 'answer', title: '审查回复', content });
    }
  }
  return [
    questions[0] ?? { id: 'missing-question', kind: 'question', title: '审查提问', content: '该审查会话没有可展示的提问内容。' },
    answers.at(-1) ?? { id: 'missing-answer', kind: 'answer', title: '审查回复', content: '该审查会话没有可展示的回复内容。' },
  ];
}

function GateConversationRecordDialog({ record, onClose }: { record: GateConversationRecord; onClose: () => void }) {
  useEscapeClose(onClose);
  return <div className="modal-backdrop gate-transcript-record-backdrop" role="dialog" aria-modal="true" aria-label={`${record.title}完整内容`} onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}><section className="modal gate-transcript-record-dialog"><header><div><span className="eyebrow">GATE CONVERSATION</span><h2>{record.title}</h2><small>只读 · OpenHands 原生会话记录</small></div><button type="button" className="ghost" aria-label={`关闭${record.title}完整内容`} onClick={onClose}><X size={17}/></button></header><pre>{record.content}</pre></section></div>;
}

function GateConversationRecords({ events }: { events: OpenHandsConversationEvent[] }) {
  const [selected, setSelected] = useState<GateConversationRecord>();
  const records = useMemo(() => gateConversationRecords(events), [events]);
  const summary = (content: string) => content.replace(/\s+/g, ' ').trim().slice(0, 120);
  return <><div className="gate-transcript-records" role="group" aria-label="完整审查问答">{records.map(record => <button type="button" key={`${record.kind}:${record.id}`} className={record.kind} aria-label={`查看${record.title}完整内容`} onClick={() => setSelected(record)}><span><b>{record.title}</b><small>{summary(record.content)}</small></span><Eye size={15}/></button>)}</div>{selected && <GateConversationRecordDialog record={selected} onClose={() => setSelected(undefined)}/>}</>;
}

function GateDetailDialog({ attemptId, attemptStateVersion, evaluation, policy, canRetryWithProvider, onClose, onRetried }: { attemptId: string; attemptStateVersion: number; evaluation: GateEvaluation; policy?: GatePolicy; canRetryWithProvider: boolean; onClose: () => void; onRetried: (attempt: NodeAttempt) => void }) {
  useEscapeClose(onClose);
  const platformReview = evaluation.is_platform_output_review || evaluation.policy_snapshot_key === '__platform_output_contract__';
  const queryClient = useQueryClient();
  const queryKey = useMemo(() => ['gate-conversation', attemptId, evaluation.id] as const, [attemptId, evaluation.id]);
  const loadedHistoryFor = useRef<string | undefined>(undefined);
  const query = useQuery({ queryKey, queryFn: () => api.gateEvaluationEvents(attemptId, evaluation.id), enabled: !platformReview && evaluation.conversation_available === true });
  useEffect(() => {
    if (platformReview || !evaluation.conversation_available || !query.data?.history_cursor) return;
    const loadKey = `${attemptId}:${evaluation.id}`;
    if (loadedHistoryFor.current === loadKey) return;
    loadedHistoryFor.current = loadKey;
    let historyCursor: string | null | undefined = query.data.history_cursor;
    let cancelled = false;
    const load = async () => {
      while (historyCursor && !cancelled) {
        const older = await api.gateEvaluationEvents(attemptId, evaluation.id, undefined, historyCursor);
        if (cancelled) return;
        queryClient.setQueryData<OpenHandsConversationEventBatch>(queryKey, current => current
          ? { ...current, events: mergeGateConversationEvents(older.events, current.events), history_cursor: older.history_cursor }
          : older);
        historyCursor = older.history_cursor;
      }
    };
    void load().catch(() => { if (!cancelled) loadedHistoryFor.current = undefined; });
    return () => { cancelled = true; };
  }, [attemptId, evaluation.conversation_available, evaluation.id, platformReview, query.data?.history_cursor, queryClient, queryKey]);
  const providers = useQuery({ queryKey: ['model-providers'], queryFn: api.providers });
  const executionPreset = evaluation.agent_preset ?? policy?.agent_preset ?? {};
  const [retryPreset, setRetryPreset] = useState<GateAgentPreset>({ ...executionPreset });
  const [retryPrompt, setRetryPrompt] = useState(() => String(policy?.config.prompt || ''));
  const [retryCode, setRetryCode] = useState(() => String(policy?.config.code || ''));
  const retry = useMutation({ mutationFn: () => api.retryGateWithProvider(attemptId, evaluation.id, attemptStateVersion, retryPreset, retryPrompt, retryCode), onSuccess: onRetried });
  const events = query.data?.events ?? [] as OpenHandsConversationEvent[];
  const rawEvidence = evaluation.result.evidence;
  const evidence: Record<string, unknown>[] = Array.isArray(rawEvidence) ? rawEvidence.filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null) : [];
  const reviewedArtifacts = evaluation.reviewed_artifacts ?? [];
  const reviewedConsumers = evaluation.reviewed_downstream_consumers ?? [];
  const checkRow = (item: Record<string, unknown>, key: string) => <li className={item.status === 'PASS' ? 'pass' : 'fail'} key={key}><strong>{item.status === 'PASS' ? '通过' : '未通过'}</strong><span>{item.kind === 'OUTPUT' ? `输出 ${String(item.field_key ?? '')}` : `${String(item.source_output_key ?? '')} → ${String(item.target ?? '')}`}</span><small>{item.expected_type ? `期望 ${String(item.expected_type)}${item.actual_type ? ` · 实际 ${String(item.actual_type)}` : ''} · ` : ''}{gateResultText(item.reason)}</small></li>;
  const persistedOutputChecks = evidence.filter(item => item.kind === 'OUTPUT');
  const persistedMappingChecks = evidence.filter(item => item.kind === 'MAPPING');
  const legacyOutputChecks: Record<string, unknown>[] = reviewedArtifacts.map(item => ({ kind: 'OUTPUT', status: evaluation.decision, field_key: item.field_key, expected_type: item.artifact_type, actual_type: item.artifact_type, reason: '该产物已被冻结；此历史记录未保存逐项执行证据。' }));
  const legacyMappingChecks: Record<string, unknown>[] = reviewedConsumers.flatMap(consumer => consumer.mappings.map(mapping => ({ kind: 'MAPPING', status: evaluation.decision, source_output_key: mapping.source_output_key, target: `${consumer.alias || consumer.instance_key}.${mapping.target_input.display_name || mapping.target_input.field_key}`, expected_type: mapping.target_input.data_type, reason: '该映射来自冻结快照；此历史记录未保存逐项执行证据。' })));
  const outputChecks = persistedOutputChecks.length ? persistedOutputChecks : legacyOutputChecks;
  const mappingChecks = persistedMappingChecks.length ? persistedMappingChecks : legacyMappingChecks;
  const technicalFailure = evaluation.decision === 'ERROR';
  const provider = providers.data?.find(item => item.id === executionPreset.model_provider_id);
  const retryable = technicalFailure && !platformReview && canRetryWithProvider && Boolean(retryPreset.model_provider_id && retryPreset.model_name && retryPrompt.trim());
  return <div className="modal-backdrop gate-conversation-backdrop" role="dialog" aria-modal="true" aria-label="门禁详情" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}><section className="modal gate-detail-dialog"><header><div><h2>{platformReview ? '平台交付与映射校验详情' : '审查门禁详情'}</h2><small>只读 · {gateDecisionText(evaluation.decision)} · {platformReview ? '确定性平台校验' : '门禁审查记录'} · 第 {evaluation.evaluation_attempt} 次执行</small></div><button className="ghost" aria-label="关闭门禁详情" onClick={onClose}><X size={17}/></button></header><div className="gate-detail-body">{platformReview ? <section className="platform-check-details"><h3>逐项校验结果</h3><h4>输出校验</h4><ul>{outputChecks.length ? outputChecks.map((item, index) => checkRow(item, `output-${index}`)) : <li className="fail"><span>未找到冻结产物或逐项校验记录</span></li>}</ul><h4>下游端口映射</h4><ul>{mappingChecks.length ? mappingChecks.map((item, index) => checkRow(item, `mapping-${index}`)) : <li className="pass"><span>当前节点没有冻结的下游端口映射</span></li>}</ul><p className="platform-review-note">平台确定性校验不会创建审查 Agent 会话。</p></section> : <><section className={`gate-detail-summary${technicalFailure ? ' gate-detail-failure' : ''}`}><b>{gateResultText(evaluation.result.summary)}</b>{Array.isArray(evaluation.result.reasons) && evaluation.result.reasons.length > 0 && <ul>{evaluation.result.reasons.map((reason, index) => <li key={index}>{gateResultText(reason)}</li>)}</ul>}{technicalFailure && <dl className="gate-technical-details"><dt>错误代码</dt><dd>{evaluation.error_code || 'GATE_ERROR'}</dd>{evaluation.log_excerpt && <><dt>执行原因</dt><dd><pre>{evaluation.log_excerpt}</pre></dd></>}</dl>}</section><section className="gate-execution-config"><h3>本次门禁 Agent 配置</h3><p>{provider?.name || executionPreset.model_provider_id || '历史记录未保存供应商'} · {executionPreset.model_name || '未记录模型'}{executionPreset.reasoning_effort ? ` · ${executionPreset.reasoning_effort}` : ''}</p>{!evaluation.agent_preset && policy?.agent_preset && <small>该历史记录未保存单次配置，以上为本轮冻结门禁策略。</small>}</section>{technicalFailure && canRetryWithProvider && <section className="gate-provider-retry"><h3>修改本轮门禁后重试</h3><p>修改仅保存到当前执行记录的门禁副本，不会影响节点预设或以后复制的节点。</p><label>判定提示词<textarea aria-label="重试门禁判定提示词" value={retryPrompt} onChange={event => setRetryPrompt(event.target.value)}/></label><label>可选 Python 脚本<textarea aria-label="重试门禁 Python 脚本" className="code" value={retryCode} onChange={event => setRetryCode(event.target.value)}/></label><ModelPresetFields label="重试门禁" preset={retryPreset} onChange={setRetryPreset}/><button className="secondary full" disabled={!retryable || retry.isPending} onClick={() => retry.mutate()}>{retry.isPending ? '正在提交重试…' : '保存本轮配置并重试'}</button>{retry.error && <p className="error">{retry.error.message}</p>}</section>}<section className="gate-agent-transcript"><h3>完整审查对话</h3>{evaluation.conversation_available ? query.isLoading ? <div className="empty compact">正在读取完整对话…</div> : query.isError ? <p className="error">{query.error.message}</p> : events.length ? <GateConversationRecords events={events}/> : <div className="empty compact">该历史评估没有返回可展示的原生审查对话。</div> : <div className="empty compact">门禁 Agent 未能创建可恢复的审查会话；上方技术原因可用于定位。</div>}</section></>}</div></section></div>;
}

function ArtifactList({ artifacts, expectedFields = [] }: { artifacts: ArtifactVersion[]; expectedFields?: SnapshotFlowNode['asset']['outputs'] }) {
  const latestByField = new Map<string, ArtifactVersion>();
  const fieldByKey = new Map(expectedFields.map(field => [field.field_key, field]));
  for (const artifact of artifacts) {
    const current = latestByField.get(artifact.field_key);
    if (!current || artifact.version_no > current.version_no) latestByField.set(artifact.field_key, artifact);
  }
  const visibleArtifacts = [...latestByField.values()].sort((left, right) => fieldName(fieldByKey.get(left.field_key), artifactLabel(left)).localeCompare(fieldName(fieldByKey.get(right.field_key), artifactLabel(right)), 'zh-CN'));
  const pendingFields = expectedFields.filter(field => !artifacts.some(artifact => artifact.field_key === field.field_key));
  return <section className="artifacts" aria-label="节点输出"><h3>节点输出</h3>{visibleArtifacts.map(item => <article key={item.id}><span className="artifact-version">v{item.version_no}</span><div><b>{fieldName(fieldByKey.get(item.field_key), artifactLabel(item))} · {item.artifact_type === 'FILE' ? '文件' : 'URL'}</b><small>{item.content_hash.slice(0, 10)} · {item.mime_type} · {item.byte_size} B</small><p>{item.uri || String(item.metadata?.filename || '')}</p><div className="artifact-actions">{item.uri ? <a className="ghost" href={item.uri} target="_blank" rel="noreferrer"><ExternalLink size={13}/>打开链接</a> : <><a className="ghost" href={artifactContentUrl(item.id)} target="_blank" rel="noreferrer"><FileText size={13}/>预览</a><a className="ghost" href={artifactContentUrl(item.id, true)}><Download size={13}/>下载</a></>}</div></div></article>)}{pendingFields.map(field => <article className="artifact-pending" key={field.field_key}><span className="artifact-version">—</span><div><b>{fieldName(field)} · {field.data_type}</b><small>{field.description || '节点定义的输出字段'}</small><p>等待本轮执行产出。</p></div></article>)}{!visibleArtifacts.length && !pendingFields.length && <div className="empty compact">该节点没有定义输出。</div>}</section>;
}

function artifactLabel(item: ArtifactVersion) {
  const name = typeof item.metadata?.display_name === 'string' && item.metadata.display_name.trim()
    ? item.metadata.display_name.trim()
    : item.field_key;
  return `${name} · v${item.version_no}`;
}

function artifactHref(item: ArtifactVersion, download = false) {
  return item.uri || artifactContentUrl(item.id, download);
}

type InputContract = SnapshotFlowNode['asset']['inputs'][number];

function RecordDetailsDialog({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEscapeClose(onClose);
  useEffect(() => {
    const element = dialog.current;
    const previous = document.activeElement;
    element?.showModal();
    return () => { element?.close(); if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true }); };
  }, []);
  return createPortal(<dialog ref={dialog} className="modal record-details-dialog" aria-label={title} onKeyDown={event => {
    if (event.key !== 'Tab') return;
    const controls = [...event.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not(:disabled), textarea:not(:disabled), [tabindex="0"]')];
    const first = controls[0], last = controls.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  }} onCancel={event => { event.preventDefault(); onClose(); }} onClick={event => { if (event.target === event.currentTarget) { const rect = event.currentTarget.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) onClose(); } }}><header><h2>{title}</h2><button type="button" className="ghost" aria-label={`关闭${title}`} onClick={onClose}><X size={17}/></button></header><div className="record-details-dialog-body">{children}</div></dialog>, document.body);
}

function RecordDetailSummary({ title, summary, children, onEdit, actionLabel }: { title: string; summary: string; children?: ReactNode; onEdit?: () => void; actionLabel?: string }) {
  const [open, setOpen] = useState(false);
  return <section className="record-detail-summary" aria-label={title}><h4>{title}</h4><span title={summary}>{summary}</span><button type="button" className="ghost" aria-haspopup="dialog" aria-label={actionLabel ?? `查看${title}`} onClick={onEdit ?? (() => setOpen(true))}>{onEdit ? '配置' : '查看'}<ChevronRight size={13}/></button>{open && <RecordDetailsDialog title={title} onClose={() => setOpen(false)}>{children}</RecordDetailsDialog>}</section>;
}

function InputSummary({ fields, bindings, artifacts, inputUrls = {}, onEdit }: { fields: InputContract[]; bindings: Record<string, string>; artifacts: ArtifactVersion[]; inputUrls?: Record<string, string>; onEdit?: () => void }) {
  const configured = fields.filter(field => bindings[field.field_key] || inputUrls[field.field_key]).length;
  return <RecordDetailSummary title="节点输入" summary={fields.length ? `${configured}/${fields.length} 项已配置` : '无需输入'} onEdit={fields.length ? onEdit : undefined} actionLabel={onEdit && fields.length ? '填写节点输入' : '查看节点输入'}><InputDetails fields={fields} bindings={bindings} artifacts={artifacts} inputUrls={inputUrls}/></RecordDetailSummary>;
}

function InputDetails({ fields, bindings, artifacts, inputUrls = {} }: { fields: InputContract[]; bindings: Record<string, string>; artifacts: ArtifactVersion[]; inputUrls?: Record<string, string> }) {
  return <section className="input-summary" aria-label="节点输入"><h4>输入</h4>{fields.length ? fields.map(field => {
    const artifact = artifacts.find(item => item.id === bindings[field.field_key]);
    const inputUrl = inputUrls[field.field_key];
    return <article key={field.field_key}><header><span><b>{fieldName(field)}</b>{field.description && <small>{field.description}</small>}</span><small>{field.data_type}</small></header>{artifact ? <><strong>{artifactLabel(artifact)}</strong><a href={artifactHref(artifact)} target="_blank" rel="noreferrer">{artifact.uri || String(artifact.metadata?.filename || '查看文件')}</a></> : inputUrl ? <><strong>已配置 URL</strong><a href={inputUrl} target="_blank" rel="noreferrer">{inputUrl}</a></> : <span className="input-summary-empty">尚未填写</span>}</article>;
  }) : <div className="empty compact">该节点无需输入。</div>}</section>;
}

type NodeInputResult = { bindings: Record<string, string>; artifacts: ArtifactVersion[] };

function mergeArtifacts(current: ArtifactVersion[], incoming: ArtifactVersion[]): ArtifactVersion[] {
  const replacements = new Map(incoming.map(item => [item.id, item]));
  return [...current.map(item => replacements.get(item.id) ?? item), ...incoming.filter(item => !current.some(existing => existing.id === item.id))];
}

function NodeInputDialog({ run, node, initialBindings = {}, initialUrls = {}, onClose, onSubmit }: { run: FlowRun; node: SnapshotFlowNode; initialBindings?: Record<string, string>; initialUrls?: Record<string, string>; onClose: () => void; onSubmit: (result: NodeInputResult) => void }) {
  useEscapeClose(onClose);
  const fields = runtimeNodeInputs(node);
  const [urls, setUrls] = useState<Record<string, string>>(() => Object.fromEntries(fields.filter(field => field.data_type === 'URL').map(field => {
    const artifact = run.artifacts.find(item => item.id === initialBindings[field.field_key]);
    return [field.field_key, artifact?.uri ?? initialUrls[field.field_key] ?? ''];
  })));
  const [files, setFiles] = useState<Record<string, File | undefined>>({});
  const [error, setError] = useState('');
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const inputElements = useRef(new Map<string, HTMLInputElement>());
  const submittingField = useRef<string | undefined>(undefined);
  const clearFieldError = (key: string) => setFieldErrors(current => { const next = { ...current }; delete next[key]; return next; });
  const submit = () => {
    const next: Record<string, string> = {};
    for (const field of fields) {
      const retained = initialBindings[field.field_key];
      const value = urls[field.field_key]?.trim();
      if (field.data_type === 'URL') {
        if (!value && !retained && field.required !== false) next[field.field_key] = `请填写${fieldName(field)}。`;
        else if (value) { try { const url = new URL(value); if (!['http:', 'https:'].includes(url.protocol) || !url.hostname) throw new Error(); } catch { next[field.field_key] = '请填写完整的 HTTP 或 HTTPS 地址。'; } }
      } else if (!files[field.field_key] && !retained && field.required !== false) next[field.field_key] = `请上传${fieldName(field)}。`;
      else if ((files[field.field_key]?.size ?? 0) > 25 * 1024 * 1024) next[field.field_key] = '文件不能超过 25 MiB。';
    }
    setFieldErrors(next); setError('');
    const first = Object.keys(next)[0];
    if (first) { inputElements.current.get(first)?.focus(); inputElements.current.get(first)?.scrollIntoView({ block: 'nearest' }); return; }
    mutation.mutate();
  };
  const mutation = useMutation({
    mutationFn: async () => {
      const bindings: Record<string, string> = {};
      const artifacts: ArtifactVersion[] = [];
      for (const field of fields) {
        submittingField.current = field.field_key;
        const retained = initialBindings[field.field_key];
        if (field.data_type === 'URL') {
          const value = urls[field.field_key]?.trim();
          const current = run.artifacts.find(item => item.id === retained);
          if (retained && current?.uri === value) { bindings[field.field_key] = retained; continue; }
          if (!value && retained) { bindings[field.field_key] = retained; continue; }
          if (!value && field.required === false) continue;
          if (!value) throw new Error(`请填写“${fieldName(field)}”。`);
          const artifact = await api.addNodeInputArtifact(run.id, node.instance_key, {
            field_key: field.field_key, artifact_type: 'URL', uri: value, mime_type: 'text/uri-list',
            metadata: { display_name: fieldName(field) },
          });
          bindings[field.field_key] = artifact.id;
          artifacts.push(artifact);
          continue;
        }
        const file = files[field.field_key];
        if (!file && retained) { bindings[field.field_key] = retained; continue; }
        if (!file && field.required === false) continue;
        if (!file) throw new Error(`请上传“${fieldName(field)}”。`);
        const artifact = await api.uploadNodeInputArtifact(run.id, node.instance_key, field.field_key, fieldName(field), file);
        bindings[field.field_key] = artifact.id;
        artifacts.push(artifact);
      }
      return { bindings, artifacts };
    },
    onSuccess: onSubmit,
    onError: reason => { const key = submittingField.current; if (reason instanceof ApiError && reason.status === 422 && key) { setFieldErrors({ [key]: '请检查此项的格式、文件类型与大小。' }); inputElements.current.get(key)?.focus(); } else setError(reason instanceof Error ? reason.message : '保存输入失败'); },
  });
  return <div className="modal-backdrop"><section className="modal node-input-dialog" role="dialog" aria-modal="true" aria-label="填写节点输入"><header><div><span className="eyebrow">NODE INPUTS</span><h2>填写 {node.alias || node.asset.name} 的输入</h2><p>字段由节点定义冻结生成；每个值只绑定当前节点，不会进入可复用产物池。</p></div><button type="button" className="ghost" aria-label="关闭输入表单" onClick={onClose}><X size={17}/></button></header><div className="node-input-dialog-body">{fields.map(field => {
    const current = run.artifacts.find(item => item.id === initialBindings[field.field_key]);
    return <label className="node-input-control" key={field.field_key} aria-invalid={Boolean(fieldErrors[field.field_key])}><span><b>{fieldName(field)}</b><small>{field.data_type}{field.description ? ` · ${field.description}` : ''}</small></span>{field.data_type === 'URL' ? <input aria-label={`填写输入 ${fieldName(field)}`} ref={element => { if (element) inputElements.current.set(field.field_key, element); else inputElements.current.delete(field.field_key); }} aria-invalid={Boolean(fieldErrors[field.field_key])} type="url" value={urls[field.field_key] ?? ''} onChange={event => { clearFieldError(field.field_key); setUrls(old => ({ ...old, [field.field_key]: event.target.value })); }} placeholder="https://example.com/resource"/> : <span className="platform-file-upload"><Upload size={16}/><span><b>{files[field.field_key]?.name || (typeof current?.metadata?.filename === 'string' ? current.metadata.filename : '选择文件')}</b><small>{files[field.field_key] ? `${files[field.field_key]?.size} B` : '图片、PDF、文档、压缩包等，最大 25 MiB'}</small></span><input aria-label={`上传输入文件 ${fieldName(field)}`} type="file" ref={element => { if (element) inputElements.current.set(field.field_key, element); else inputElements.current.delete(field.field_key); }} aria-invalid={Boolean(fieldErrors[field.field_key])} onChange={event => { clearFieldError(field.field_key); setFiles(old => ({ ...old, [field.field_key]: event.target.files?.[0] })); }}/></span>}{fieldErrors[field.field_key] && <small className="configuration-field-error" role="alert">{fieldErrors[field.field_key]}</small>}{current && <a className="current-input" href={artifactHref(current)} target="_blank" rel="noreferrer">当前绑定：{artifactLabel(current)}</a>}</label>; })}{!fields.length && <div className="empty compact">该节点没有定义输入，可直接创建执行。</div>}</div>{error && <p className="error">{error}</p>}<footer><button type="button" className="ghost" onClick={onClose}>取消</button><button className="primary" disabled={mutation.isPending} onClick={submit}>{mutation.isPending ? '保存输入中…' : '保存输入并继续'}</button></footer></section></div>;
}

type GateDraftDialog = { index?: number; gate: GatePolicy; readOnly: boolean };

const gateText = (gate: GatePolicy) => String(gate.config.prompt || gate.config.code || '');
const emptyGateAgentPreset = (): GateAgentPreset => ({});


function ModelPresetFields({ preset, onChange, readOnly = false, label = 'Agent', showReasoningEffort = true }: { preset: GateAgentPreset; onChange: (preset: GateAgentPreset) => void; readOnly?: boolean; label?: string; showReasoningEffort?: boolean }) {
  const providers = useQuery({ queryKey: ['model-providers'], queryFn: api.providers });
  const selectedProvider = providers.data?.find(item => item.id === preset.model_provider_id);
  const models = selectedProvider?.models.filter(item => item.enabled) ?? [];
  const update = (patch: Partial<GateAgentPreset>) => onChange({ ...preset, ...patch });
  const providerOptions = (providers.data ?? []).filter(item => item.available_for_nodes).map(item => ({ value: item.id, label: item.name }));
  const modelOptions = models.map(item => ({ value: item.model_name, label: item.model_name }));
  const effortOptions = [{ value: '', label: '默认' }, ...(models.find(item => item.model_name === preset.model_name)?.supported_reasoning_efforts ?? []).map(value => ({ value, label: value }))];
  return <div className={`agent-model-fields${showReasoningEffort ? '' : ' compact'}`}><label>模型供应商<LaunchOptionMenu label={`${label}模型供应商`} value={preset.model_provider_id ?? ''} options={providerOptions} disabled={readOnly} onChange={value => { const provider = providers.data?.find(item => item.id === value); const model = provider?.models.find(item => item.enabled && item.is_default) ?? provider?.models.find(item => item.enabled); update({ model_provider_id: provider?.id ?? null, model_name: model?.model_name ?? null, reasoning_effort: model?.default_reasoning_effort ?? null }); }}/></label><label>模型<LaunchOptionMenu label={`${label}模型`} value={preset.model_name ?? ''} options={modelOptions} disabled={readOnly || !selectedProvider} onChange={value => { const model = models.find(item => item.model_name === value); update({ model_name: model?.model_name ?? null, reasoning_effort: model?.default_reasoning_effort ?? null }); }}/></label>{showReasoningEffort && <label>思考程度<LaunchOptionMenu label={`${label}思考程度`} value={preset.reasoning_effort ?? ''} options={effortOptions} disabled={readOnly || !selectedProvider} onChange={value => update({ reasoning_effort: value || null })}/></label>}</div>;
}

function GateContentDialog({ kind, initial, readOnly, onClose, onSave }: { kind: 'prompt' | 'python'; initial: string; readOnly: boolean; onClose: () => void; onSave: (content: string, filename?: string) => void }) {
  const [content, setContent] = useState(initial);
  const [error, setError] = useState('');
  const label = kind === 'prompt' ? '判定提示词' : '可选 Python 脚本';
  const importFile = async (file?: File) => {
    if (!file) return;
    const valid = kind === 'prompt' ? /\.(md|txt)$/i.test(file.name) : /\.py$/i.test(file.name);
    if (!valid) { setError(kind === 'prompt' ? '判定提示词仅支持导入 .md 或 .txt 文件。' : 'Python 脚本仅支持导入 .py 文件。'); return; }
    onSave(await file.text(), file.name);
    onClose();
  };
  useEscapeClose(onClose);
  return <div className="modal-backdrop"><section className="modal gate-content-dialog" role="dialog" aria-modal="true" aria-label={`编辑${label}`}><header><div><span className="eyebrow">GATE CONTENT</span><h2>{readOnly ? `查看${label}` : `编辑${label}`}</h2></div><button type="button" className="ghost" onClick={onClose}><X size={17}/></button></header><label>{label}<textarea aria-label={label} className={kind === 'python' ? 'code' : ''} readOnly={readOnly} value={content} onChange={event => setContent(event.target.value)}/></label>{!readOnly && <label className="gate-file-import"><span><Upload size={15}/>从文件导入</span><small>{kind === 'prompt' ? '支持 .md 或 .txt 文件' : '仅支持 .py 文件'}</small><input aria-label={`导入${label}`} type="file" accept={kind === 'prompt' ? '.md,.txt,text/markdown,text/plain' : '.py,text/x-python'} onChange={event => void importFile(event.target.files?.[0])}/></label>}{error && <p className="error">{error}</p>}<footer>{!readOnly && <button type="button" className="ghost" onClick={onClose}>取消</button>}<button type="button" className="primary" onClick={() => { if (!readOnly) onSave(content); onClose(); }}>{readOnly ? '完成' : '保存'}</button></footer></section></div>;
}

type BusinessResultContractDraft = {
  schema_version: 1;
  node_kind: 'COLLECTION' | 'INVESTIGATION' | 'REPAIR';
  result_output_keys: string[];
  required_evidence_paths: string[];
  allowed_statuses?: string[];
};

const businessResultContract = (value: unknown): BusinessResultContractDraft | undefined => {
  if (!value || typeof value !== 'object') return undefined;
  const raw = value as Record<string, unknown>;
  if (!['COLLECTION', 'INVESTIGATION', 'REPAIR'].includes(String(raw.node_kind))) return undefined;
  return {
    schema_version: 1,
    node_kind: raw.node_kind as BusinessResultContractDraft['node_kind'],
    result_output_keys: Array.isArray(raw.result_output_keys) ? raw.result_output_keys.filter((item): item is string => typeof item === 'string') : [],
    required_evidence_paths: Array.isArray(raw.required_evidence_paths) ? raw.required_evidence_paths.filter((item): item is string => typeof item === 'string') : [],
    ...(Array.isArray(raw.allowed_statuses) ? { allowed_statuses: raw.allowed_statuses.filter((item): item is string => typeof item === 'string') } : {}),
  };
};

function BusinessResultContractDialog({ initial, readOnly, onClose, onSave }: { initial: unknown; readOnly: boolean; onClose: () => void; onSave: (contract?: BusinessResultContractDraft) => void }) {
  const existing = businessResultContract(initial);
  const [enabled, setEnabled] = useState(Boolean(existing));
  const [nodeKind, setNodeKind] = useState<BusinessResultContractDraft['node_kind']>(existing?.node_kind ?? 'COLLECTION');
  const [outputKeys, setOutputKeys] = useState((existing?.result_output_keys ?? []).join(', '));
  const [evidencePaths, setEvidencePaths] = useState((existing?.required_evidence_paths ?? []).join(', '));
  const [allowedStatuses, setAllowedStatuses] = useState((existing?.allowed_statuses ?? ['SUCCESS']).join(', '));
  const [error, setError] = useState('');
  useEscapeClose(onClose);
  const values = (value: string) => value.split(',').map(item => item.trim()).filter(Boolean);
  const save = () => {
    if (!enabled) { onSave(undefined); onClose(); return; }
    const result_output_keys = values(outputKeys);
    const required_evidence_paths = values(evidencePaths);
    const allowed_statuses = values(allowedStatuses);
    if (!result_output_keys.length || !required_evidence_paths.length || !allowed_statuses.length) { setError('请填写至少一个结果输出、必需证据路径和允许状态。'); return; }
    onSave({ schema_version: 1, node_kind: nodeKind, result_output_keys, required_evidence_paths, allowed_statuses });
    onClose();
  };
  return <div className="modal-backdrop"><section className="modal gate-content-dialog" role="dialog" aria-modal="true" aria-label="配置业务结果合同"><header><div><span className="eyebrow">BUSINESS RESULT</span><h2>{readOnly ? '查看业务结果合同' : '配置业务结果合同'}</h2></div><button type="button" className="ghost" onClick={onClose}><X size={17}/></button></header>{readOnly ? <div className="gate-config-lines"><article><span><b>节点类型</b><small>{existing?.node_kind || '未启用'}</small></span></article><article><span><b>结果输出</b><small>{existing?.result_output_keys.join(', ') || '未配置'}</small></span></article><article><span><b>必需证据</b><small>{existing?.required_evidence_paths.join(', ') || '未配置'}</small></span></article></div> : <div className="node-input-dialog-body"><label><span><b>启用确定性业务结果校验</b><small>会在独立 Agent 语义审查前拒绝 BLOCKED、缺证据或无结构化结果的输出。</small></span><input aria-label="启用业务结果合同" type="checkbox" checked={enabled} onChange={event => setEnabled(event.target.checked)}/></label>{enabled && <><label>节点类型<select aria-label="业务节点类型" value={nodeKind} onChange={event => setNodeKind(event.target.value as BusinessResultContractDraft['node_kind'])}><option value="COLLECTION">COLLECTION</option><option value="INVESTIGATION">INVESTIGATION</option><option value="REPAIR">REPAIR</option></select></label><label>结果输出 field_key（逗号分隔）<input aria-label="业务结果输出" value={outputKeys} onChange={event => setOutputKeys(event.target.value)} placeholder="repair_summary"/></label><label>必需 evidence 路径（逗号分隔）<input aria-label="业务必需证据" value={evidencePaths} onChange={event => setEvidencePaths(event.target.value)} placeholder="fingerprints, repository, tests, delivery"/></label><label>允许状态（逗号分隔）<input aria-label="业务允许状态" value={allowedStatuses} onChange={event => setAllowedStatuses(event.target.value)} placeholder="SUCCESS"/></label></>}</div>}{error && <p className="error">{error}</p>}<footer>{!readOnly && <button type="button" className="ghost" onClick={onClose}>取消</button>}<button type="button" className="primary" onClick={readOnly ? onClose : save}>{readOnly ? '完成' : '保存'}</button></footer></section></div>;
}

const ON_FAIL_OPTIONS = [
  { value: 'ESCALATE', label: '交由人工或协调 Agent 判断（默认）' },
  { value: 'RERUN', label: '重跑该节点（有次数上限）' },
  { value: 'STOP', label: '终止本次执行' },
];
const ON_FAIL_SUMMARY: Record<string, string> = { ESCALATE: '不预设处置，交由人工或协调 Agent 判断', RERUN: '失败后重跑，到达上限后交回人工', STOP: '失败后终止本次执行，不再重跑' };

/** Author-declared handling of a failed END gate; the platform only enforces it (it never forks a conversation). */
function GateFailureHandling({ gate, readOnly, onChange }: { gate: GatePolicy; readOnly: boolean; onChange: (config: Record<string, unknown>) => void }) {
  const { action, rounds } = readOnFail(gate.config);
  const write = (nextAction: OnFailAction, nextRounds = rounds) => onChange(writeOnFail(gate.config, nextAction, nextRounds));
  return <article><span><b>失败后处置</b><small>{ON_FAIL_SUMMARY[action]}{action === 'RERUN' ? `（最多 ${rounds} 轮）` : ''}</small></span><div className="gate-on-fail-controls"><LaunchOptionMenu label="门禁失败后处置" value={action} options={ON_FAIL_OPTIONS} disabled={readOnly} onChange={value => write(value as OnFailAction)}/>{action === 'RERUN' && <LaunchOptionMenu label="最大重跑轮数" value={String(rounds)} options={[1, 2, 3].map(count => ({ value: String(count), label: `${count} 轮` }))} disabled={readOnly} onChange={value => write('RERUN', Number(value))}/>}</div></article>;
}

function GateDraftDialog({ draft, onClose, onSave }: { draft: GateDraftDialog; onClose: () => void; onSave: (gate: GatePolicy) => void }) {
  const [gate, setGate] = useState(draft.gate);
  const [editor, setEditor] = useState<'prompt' | 'python' | 'model' | 'business'>();
  const [error, setError] = useState('');
  useEscapeClose(() => { if (editor) setEditor(undefined); else onClose(); });
  const editable = !draft.readOnly;
  const save = () => {
    if (!String(gate.config.prompt || '').trim()) { setError('请填写判定提示词。'); return; }
    if (!gate.agent_preset?.model_provider_id || !gate.agent_preset?.model_name) { setError('请选择门禁模型供应商和模型。'); return; }
    onSave({ ...gate, timeout_seconds: 300 });
  };
  const gatePreset = gate.agent_preset ?? emptyGateAgentPreset();
  const summary = (text: unknown, empty: string) => String(text || '').trim().replace(/\s+/g, ' ').slice(0, 64) || empty;
  return <div className="modal-backdrop"><section className="modal gate-draft-dialog" role="dialog" aria-modal="true" aria-label="配置门禁"><header><div><span className="eyebrow">{gate.stage === 'START' ? 'START GATE' : 'END GATE'}</span><h2>配置门禁</h2></div><button type="button" className="ghost" aria-label="关闭门禁弹窗" onClick={onClose}><X size={17}/></button></header><div className="gate-config-lines"><article><span><b>判定提示词</b><small>{summary(gate.config.prompt, '尚未填写')}</small></span><button type="button" className="secondary" onClick={() => setEditor('prompt')}>{editable ? '编辑' : '查看'}</button></article><article><span><b>可选 Python 脚本</b><small>{summary(gate.config.code, '未配置')}</small></span><button type="button" className="secondary" onClick={() => setEditor('python')}>{String(gate.config.code || '').trim() ? (editable ? '编辑' : '查看') : '添加'}</button></article>{gate.stage === 'END' && <article><span><b>业务结果合同</b><small>{businessResultContract(gate.config.business_result_contract) ? '已启用确定性结果与证据校验' : '未启用'}</small></span><button type="button" className="secondary" onClick={() => setEditor('business')}>{editable ? '配置' : '查看'}</button></article>}{gate.stage === 'END' && <GateFailureHandling gate={gate} readOnly={!editable} onChange={config => setGate(current => ({ ...current, config }))}/>}<article><span><b>配置大模型</b><small>{gatePreset.model_name || '未选择模型'}{gatePreset.reasoning_effort ? ` · ${gatePreset.reasoning_effort}` : ''}</small></span><button type="button" className="secondary" onClick={() => setEditor('model')}>{editable ? '配置' : '查看'}</button></article></div>{error && <p className="error">{error}</p>}<footer>{editable ? <><button type="button" className="ghost" onClick={onClose}>取消</button><button type="button" className="primary" onClick={save}>保存门禁</button></> : <button type="button" className="primary" onClick={onClose}>完成</button>}</footer></section>{editor === 'prompt' && <GateContentDialog kind="prompt" initial={String(gate.config.prompt || '')} readOnly={!editable} onClose={() => setEditor(undefined)} onSave={(prompt, filename) => { setGate(current => ({ ...current, config: { ...current.config, prompt, ...(filename ? { source_filename: filename } : {}) } })); setError(''); }}/>} {editor === 'python' && <GateContentDialog kind="python" initial={String(gate.config.code || '')} readOnly={!editable} onClose={() => setEditor(undefined)} onSave={(code, filename) => setGate(current => ({ ...current, config: { ...current.config, code, ...(filename ? { script_filename: filename } : {}) } }))}/>} {editor === 'business' && <BusinessResultContractDialog initial={gate.config.business_result_contract} readOnly={!editable} onClose={() => setEditor(undefined)} onSave={contract => setGate(current => { const config = { ...current.config }; if (contract) config.business_result_contract = contract; else delete config.business_result_contract; return { ...current, config }; })}/>} {editor === 'model' && <div className="modal-backdrop"><section className="modal agent-preset-model-dialog" role="dialog" aria-modal="true" aria-label="配置大模型"><header><div><span className="eyebrow">GATE MODEL</span><h2>配置大模型</h2><p>门禁独立运行，不继承主 Agent 的能力或上下文。</p></div><button type="button" className="ghost" onClick={() => setEditor(undefined)}><X size={17}/></button></header><ModelPresetFields label="门禁" preset={gatePreset} readOnly={!editable} onChange={agent_preset => setGate(current => ({ ...current, agent_preset }))}/><footer><button type="button" className="primary" onClick={() => setEditor(undefined)}>完成</button></footer></section></div>}</div>;
}

function GateDraftEditor({ gates, onChange }: { gates: GatePolicy[]; onChange: (gates: GatePolicy[]) => void }) {
  const [dialog, setDialog] = useState<GateDraftDialog>();
  useEscapeClose(() => setDialog(undefined), Boolean(dialog));
  const renumber = (items: GatePolicy[]) => items.map((gate, index, all) => ({ ...gate, position: all.slice(0, index).filter(candidate => candidate.stage === gate.stage).length }));
  const openNew = (stage: 'START' | 'END') => setDialog({ gate: { stage, position: gates.filter(gate => gate.stage === stage).length, gate_type: 'PROMPT', enabled: true, timeout_seconds: 300, config: { prompt: '', code: '' }, agent_preset: emptyGateAgentPreset() }, readOnly: false });
  const save = (gate: GatePolicy) => {
    onChange(dialog?.index === undefined ? [...gates, gate] : gates.map((item, index) => index === dialog.index ? gate : item));
    setDialog(undefined);
  };
  const remove = (index: number) => onChange(renumber(gates.filter((_, itemIndex) => itemIndex !== index)));
  return <section className="attempt-side-section gate-draft-editor">{(['START', 'END'] as const).map(stage => <section key={stage} className="gate-draft-stage"><header><h4>{stage === 'START' ? '开始门禁' : '结束门禁'}</h4><button type="button" className="secondary" onClick={() => openNew(stage)}><Plus size={13}/>添加门禁</button></header><div className="gate-draft-list">{gates.filter(gate => gate.stage === stage).map(gate => {
    const index = gates.indexOf(gate); const content = gateText(gate).trim();
    return <article key={`${stage}-${gate.position}`}><button type="button" className="gate-draft-open" onClick={() => setDialog({ index, gate, readOnly: true })}><span><b>门禁判定</b><small>{content ? content.replace(/\s+/g, ' ').slice(0, 72) : '尚未填写判定提示词'}</small></span><Eye size={14}/></button><div><button type="button" className="ghost" onClick={() => setDialog({ index, gate: gate.agent_preset ? gate : { ...gate, agent_preset: emptyGateAgentPreset() }, readOnly: false })}>编辑</button><button type="button" className="ghost gate-delete" onClick={() => remove(index)}><Trash2 size={14}/>删除</button></div></article>;
  })}</div></section>)}{dialog && <GateDraftDialog key={`${dialog.index ?? 'new'}-${dialog.gate.stage}-${dialog.readOnly}`} draft={dialog} onClose={() => setDialog(undefined)} onSave={save}/>}</section>;
}

const MANUAL_NODE_CONTEXT_ID = '__node_context_prompt__';

type NodeContextItem = { id: string; title: string; meta: string; digest?: string; text: string; source: 'NODE' | 'REPOSITORY' | 'SESSION'; applied: boolean };

function nodeContextItems(node: SnapshotFlowNode, contextIds: string[] | null, frozenSessionContexts: NonNullable<NodeAttempt['frozen_session_contexts']> = [], agentPreset?: AgentPreset | null): NodeContextItem[] {
  const selected = contextIds === null ? null : new Set(contextIds);
  const manual = node.asset.executor?.context_prompt?.trim();
  const frozenManual = agentPreset?.node_context_enabled ? agentPreset.node_context_prompt?.trim() || manual : manual;
  const nodeItems: NodeContextItem[] = [
    ...(frozenManual ? [{ id: MANUAL_NODE_CONTEXT_ID, title: '节点自定义上下文', meta: manual ? '节点定义 · 自由文本' : '本轮冻结 · 自由文本', text: frozenManual, source: 'NODE' as const, applied: selected === null || selected.has(MANUAL_NODE_CONTEXT_ID) }] : []),
    ...node.asset.context_capabilities.map(item => ({
      id: item.id,
      title: item.capability_key,
      meta: `节点 Context 能力 · ${item.digest.slice(0, 12)}`,
      digest: item.digest,
      text: item.text,
      source: 'REPOSITORY' as const,
      applied: selected === null || selected.has(item.id),
    })),
  ];
  const byId = new Map(nodeItems.map(item => [item.id, item]));
  frozenSessionContexts.forEach(item => {
    const existing = byId.get(item.id);
    if (existing) {
      existing.applied = true;
      existing.text = item.text;
      existing.digest = item.digest;
      return;
    }
    byId.set(item.id, {
      id: item.id,
      title: item.capability_key,
      meta: `本轮 Context 能力 · ${item.digest.slice(0, 12)}`,
      digest: item.digest,
      text: item.text,
      source: 'SESSION',
      applied: true,
    });
  });
  return [...byId.values()];
}

function NodeContextSummary({ node, contextIds, frozenSessionContexts = [], frozenAgentCapabilities = [], agentPreset }: {
  node: SnapshotFlowNode; contextIds: string[] | null;
  frozenSessionContexts?: NonNullable<NodeAttempt['frozen_session_contexts']>;
  frozenAgentCapabilities?: NonNullable<NodeAttempt['frozen_agent_capabilities']>;
  agentPreset?: AgentPreset | null; mode?: 'PROMPT' | 'CHAT';
}) {
  const [open, setOpen] = useState(false);
  const contexts = nodeContextItems(node, contextIds, frozenSessionContexts, agentPreset);
  const contextById = new Map(contexts.map(item => [item.id, item]));
  const items = new Map<string, FrozenSessionConfigurationItem>(contexts.map(item => [item.id, {
    id: item.id, capability_key: item.title, capability_type: 'CONTEXT', digest: item.digest,
    text: item.text, source: item.meta, applied: item.applied,
  }]));
  for (const item of frozenAgentCapabilities) {
    const context = contextById.get(item.id);
    items.set(item.id, {
      ...item, text: item.text ?? context?.text, source: '本轮冻结能力', applied: true,
    });
  }
  const capabilities = frozenAgentCapabilities.filter(item => item.capability_type !== 'CONTEXT');
  const displayedContexts = [...items.values()].filter(item => item.capability_type === 'CONTEXT');
  return <section className="record-detail-summary" aria-label="上下文与能力"><h4>上下文与能力</h4><span>{displayedContexts.filter(item => item.applied).length}/{displayedContexts.length} 项上下文 · {capabilities.length} 项能力</span><button type="button" className="ghost" aria-haspopup="dialog" aria-label="查看上下文与能力" onClick={() => setOpen(true)}>查看<ChevronRight size={13}/></button>{open && <ReadOnlySessionConfiguration items={[...items.values()]} onClose={() => setOpen(false)}/>}</section>;
}

function CapabilityPresetDialog({ selectedIds, onClose, onChange }: { selectedIds: string[]; onClose: () => void; onChange: (ids: string[]) => void }) {
  return createPortal(<Suspense fallback={<div className="modal-backdrop"><div className="modal" role="status">正在加载会话配置…</div></div>}><SessionCapabilityManager workspaceId="node-configuration" configurationPreset capabilitiesOnly draftCapabilityIds={selectedIds} draftCredentialIds={[]} onDraftCapabilityIdsChange={onChange} onSaveConfiguration={({ capabilityVersionIds }) => onChange(capabilityVersionIds)} onClose={onClose}/></Suspense>, document.body);
}

function FallbackModelDialog({ initial, primary, onClose, onSave }: { initial: NonNullable<AgentPreset['fallback_models']>; primary: GateAgentPreset; onClose: () => void; onSave: (models: NonNullable<AgentPreset['fallback_models']>) => void }) {
  useEscapeClose(onClose);
  const [models, setModels] = useState(initial);
  const [candidate, setCandidate] = useState<GateAgentPreset>({});
  const [draggedModelIndex, setDraggedModelIndex] = useState<number>();
  const providers = useQuery({ queryKey: ['model-providers'], queryFn: api.providers });
  const sameAsPrimary = candidate.model_provider_id === primary.model_provider_id
    && candidate.model_name === primary.model_name;
  const add = () => {
    if (!candidate.model_provider_id || !candidate.model_name || sameAsPrimary || models.length >= 3) return;
    if (models.some(item => item.model_provider_id === candidate.model_provider_id && item.model_name === candidate.model_name && (item.reasoning_effort ?? '') === (candidate.reasoning_effort ?? ''))) return;
    setModels(current => [...current, { model_provider_id: candidate.model_provider_id!, model_name: candidate.model_name!, reasoning_effort: candidate.reasoning_effort ?? null }]);
    setCandidate({});
  };
  const move = (sourceIndex: number, targetIndex: number) => setModels(current => {
    if (sourceIndex === targetIndex || sourceIndex < 0 || targetIndex < 0 || sourceIndex >= current.length || targetIndex >= current.length) return current;
    const next = [...current];
    const [source] = next.splice(sourceIndex, 1);
    next.splice(targetIndex, 0, source);
    return next;
  });
  const providerName = (providerId: string) => providers.data?.find(item => item.id === providerId)?.name ?? providerId;
  return <div className="modal-backdrop"><section className="modal agent-preset-model-dialog agent-fallback-dialog" role="dialog" aria-modal="true" aria-label="配置额度失败 fallback 模型"><header><div><span className="eyebrow">QUOTA FALLBACK</span><h2>硬额度失败时的备用模型</h2><p>仅在主模型返回不可恢复的额度／用量限制时，由 OpenHands 按以下顺序尝试。未配置即快速失败，不会静默换模。</p></div><button type="button" className="ghost" onClick={onClose}><X size={17}/></button></header>{models.length < 3 && <section className="agent-fallback-add" aria-labelledby="fallback-add-title"><div className="agent-fallback-section-heading"><span>1</span><div><h3 id="fallback-add-title">添加备用模型</h3><p>选择供应商、模型和思考程度后添加到下方优先级列表。</p></div></div><div className="agent-fallback-add-row"><ModelPresetFields label="备用" preset={candidate} onChange={setCandidate}/><button type="button" className="secondary agent-fallback-add-button" disabled={!candidate.model_provider_id || !candidate.model_name || sameAsPrimary} onClick={add}><Plus size={14}/>添加备用模型</button></div>{sameAsPrimary && <p className="field-hint">备用模型必须不同于主模型 {providerName(primary.model_provider_id ?? '')} · {primary.model_name}。</p>}</section>}<section className="agent-fallback-priority" aria-labelledby="fallback-priority-title"><div className="agent-fallback-section-heading"><span>2</span><div><h3 id="fallback-priority-title">备用模型优先级</h3><p>额度失败时从上到下依次尝试；拖动左侧把手调整顺序。</p></div></div>{models.length ? <ol className="agent-fallback-list">{models.map((item, index) => <li key={`${item.model_provider_id}:${item.model_name}:${item.reasoning_effort ?? ''}`} draggable onDragStart={event => { if (!(event.target instanceof Element) || !event.target.closest('.agent-fallback-drag-handle')) { event.preventDefault(); return; } event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', String(index)); setDraggedModelIndex(index); }} onDragOver={event => { if (draggedModelIndex !== undefined && draggedModelIndex !== index) event.preventDefault(); }} onDrop={event => { event.preventDefault(); const sourceIndex = Number(event.dataTransfer.getData('text/plain')); if (Number.isInteger(sourceIndex)) move(sourceIndex, index); setDraggedModelIndex(undefined); }} onDragEnd={() => setDraggedModelIndex(undefined)} className={draggedModelIndex === index ? 'dragging' : undefined}><button type="button" className="agent-fallback-drag-handle" aria-label={`拖动备用模型 ${index + 1} 以调整顺序`} title="拖动调整顺序" tabIndex={-1}><GripVertical size={16}/></button><span className="agent-fallback-order">{index + 1}</span><span className="agent-fallback-model"><b>{providerName(item.model_provider_id)} · {item.model_name}</b><small>{item.reasoning_effort ? `思考程度：${item.reasoning_effort}` : '默认思考程度'}</small></span><div className="agent-fallback-actions"><button type="button" className="ghost gate-delete" aria-label={`移除备用模型 ${index + 1}`} onClick={() => setModels(current => current.filter((_, position) => position !== index))}><Trash2 size={14}/><span>移除</span></button></div></li>)}</ol> : <p className="agent-fallback-empty">还没有备用模型。添加后会按这里的优先级，在主模型额度失败时依次尝试。</p>}</section><footer><button type="button" className="ghost" onClick={onClose}>取消</button><button type="button" className="primary" onClick={() => onSave(models)}>保存</button></footer></section></div>;
}

function AgentPresetEditor({ preset, onChange }: { preset: AgentPreset; onChange: (preset: AgentPreset) => void }) {
  const catalog = useQuery({ queryKey: ['capabilities'], queryFn: api.capabilities });
  const providers = useQuery({ queryKey: ['model-providers'], queryFn: api.providers });
  const [dialog, setDialog] = useState<'capabilities' | 'model' | 'fallback'>();
  useEscapeClose(() => setDialog(undefined), Boolean(dialog));
  const selectedCapabilities = (catalog.data ?? []).filter(item => preset.capability_version_ids.includes(item.id));
  const provider = providers.data?.find(item => item.id === preset.model_provider_id);
  const modelSummary = provider && preset.model_name ? `${provider.name} · ${preset.model_name}` : '未选择模型';
  const modelPreset: GateAgentPreset = { model_provider_id: preset.model_provider_id, model_name: preset.model_name, reasoning_effort: preset.reasoning_effort };
  const updateModel = (next: GateAgentPreset) => onChange({ ...preset, ...next });
  const fallbackModels = preset.fallback_models ?? [];
  return <section className="attempt-side-section agent-preset-editor"><header><div><h4>Agent 配置</h4></div></header><div className="agent-preset-modules"><ConfigurationField field="model"><button type="button" className="agent-preset-module" onClick={() => setDialog('model')}><span className="agent-preset-module-icon"><Bot size={17}/></span><span><b>大模型</b><small>{modelSummary}{preset.reasoning_effort ? ` · ${preset.reasoning_effort}` : ''}</small></span><em>配置</em></button></ConfigurationField><ConfigurationField field="fallback"><button type="button" className="agent-preset-module" onClick={() => setDialog('fallback')}><span className="agent-preset-module-icon"><RefreshCw size={17}/></span><span><b>额度失败备用模型</b><small>{fallbackModels.length ? `已冻结 ${fallbackModels.length} 个备用模型` : '未配置：额度失败不会自动换模'}</small></span><em>配置</em></button></ConfigurationField><ConfigurationField field="capabilities"><button type="button" className="agent-preset-module" onClick={() => setDialog('capabilities')}><span className="agent-preset-module-icon"><Boxes size={17}/></span><span><b>能力</b><small>{selectedCapabilities.length ? `已选 ${selectedCapabilities.length} 项 · ${selectedCapabilities.slice(0, 2).map(item => item.capability_key).join('、')}${selectedCapabilities.length > 2 ? '…' : ''}` : '未配置额外能力'}</small></span><em>配置</em></button></ConfigurationField></div>{dialog === 'capabilities' && <CapabilityPresetDialog selectedIds={preset.capability_version_ids} onClose={() => setDialog(undefined)} onChange={capability_version_ids => onChange({ ...preset, capability_version_ids })}/>} {dialog === 'model' && <div className="modal-backdrop"><section className="modal agent-preset-model-dialog" role="dialog" aria-modal="true" aria-label="配置大模型"><header><div><span className="eyebrow">LAUNCH MODEL</span><h2>配置大模型</h2><p>用于本次自动启动的首个主 Agent 会话。</p></div><button type="button" className="ghost" onClick={() => setDialog(undefined)}><X size={17}/></button></header><ModelPresetFields label="首会话" preset={modelPreset} onChange={updateModel}/><footer><button type="button" className="primary" onClick={() => setDialog(undefined)}>完成</button></footer></section></div>} {dialog === 'fallback' && <FallbackModelDialog initial={fallbackModels} primary={modelPreset} onClose={() => setDialog(undefined)} onSave={fallback_models => { onChange({ ...preset, fallback_models }); setDialog(undefined); }}/>} </section>;
}

function NodeContextPresetEditor({ preset, nodeContext, onChange, editable = true }: { preset: AgentPreset; nodeContext: string; onChange: (preset: AgentPreset) => void; editable?: boolean }) {
  const [dialog, setDialog] = useState<'context'>();
  useEscapeClose(() => setDialog(undefined), Boolean(dialog));
  const contextText = preset.node_context_prompt ?? nodeContext;
  return <section className="attempt-side-section node-context-preset"><article className="agent-preset-module context-module"><span className="agent-preset-module-icon context"><FileText size={17}/></span><span><b>大模型专属上下文</b><small>{preset.node_context_enabled ? (contextText.trim() ? '已启用 · 用于本节点执行' : '已启用，但尚未填写内容') : '未启用'}</small></span><div><button type="button" className="secondary" onClick={() => setDialog('context')}>{editable ? '配置' : '查看'}</button><button type="button" role="switch" aria-label="启用大模型专属上下文" aria-checked={preset.node_context_enabled} disabled={!editable} className={preset.node_context_enabled ? 'ghost' : 'primary'} onClick={() => onChange({ ...preset, node_context_enabled: !preset.node_context_enabled })}>{preset.node_context_enabled ? '停用' : '启用'}</button></div></article> {dialog === 'context' && <div className="modal-backdrop"><section className="modal agent-preset-context-dialog" role="dialog" aria-modal="true" aria-label="配置大模型专属上下文"><header><div><span className="eyebrow">NODE CONTEXT</span><h2>配置大模型专属上下文</h2><p>{editable ? '仅用于本次运行，点击保存配置后生效。' : '本次运行冻结的专属上下文。'}</p></div><button type="button" className="ghost" onClick={() => setDialog(undefined)}><X size={17}/></button></header><label className="agent-context-editor">专属上下文<textarea aria-label="大模型专属上下文" readOnly={!editable} value={contextText} onChange={event => onChange({ ...preset, node_context_prompt: event.target.value })} placeholder="输入本次运行的专属上下文"/></label><footer><button type="button" className="primary" onClick={() => setDialog(undefined)}>{editable ? '完成' : '关闭'}</button></footer></section></div>}</section>;
}

type PromptConfigurationTab = 'inputs' | 'agent' | 'gates' | 'history';

const PROMPT_CONFIGURATION_TABS = [
  { key: 'inputs', label: '输入与上下文' },
  { key: 'agent', label: 'Agent 配置' },
  { key: 'gates', label: '门禁配置' },
  { key: 'history', label: '执行记录' },
] as const;

function PromptConfigurationTabs({ active, onChange, id }: { active: PromptConfigurationTab; onChange: (tab: PromptConfigurationTab) => void; id: string }) {
  return <nav className="attempt-detail-tabs node-console-subtabs" role="tablist" aria-label="提示词执行配置" onKeyDown={event => {
    const index = PROMPT_CONFIGURATION_TABS.findIndex(tab => tab.key === active);
    const next = event.key === 'ArrowRight' ? (index + 1) % 4 : event.key === 'ArrowLeft' ? (index + 3) % 4 : event.key === 'Home' ? 0 : event.key === 'End' ? 3 : undefined;
    if (next === undefined) return;
    event.preventDefault();
    onChange(PROMPT_CONFIGURATION_TABS[next].key);
    event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  }}>{PROMPT_CONFIGURATION_TABS.map(tab => <button type="button" key={tab.key} id={`${id}-tab-${tab.key}`} role="tab" aria-selected={active === tab.key} aria-controls={`${id}-panel-${tab.key}`} tabIndex={active === tab.key ? 0 : -1} className={active === tab.key ? 'active' : ''} onClick={() => onChange(tab.key)}>{tab.label}</button>)}</nav>;
}

function StartupPromptSummary({ prompt, freezeHint, editable = true, onEdit }: { prompt?: string | null; freezeHint: string; editable?: boolean; onEdit: () => void }) {
  const text = typeof prompt === 'string' ? prompt.trim() : '';
  return <section className="attempt-side-section startup-prompt-summary"><header><div><h4 title={freezeHint}>启动提示词</h4></div></header><p title={text || undefined}>{text || '尚未填写启动提示词。'}</p>{editable && <footer><button type="button" className="secondary" onClick={onEdit}>编辑</button></footer>}</section>;
}

function StartupPromptDialog({ prompt, label = '节点启动提示词', onChange, onClose }: { prompt: string; label?: string; onChange: (prompt: string) => void; onClose: () => void }) {
  useEscapeClose(onClose);
  return <div className="modal-backdrop"><section className="modal startup-prompt-dialog" role="dialog" aria-modal="true" aria-label="编辑启动提示词"><header><div><span className="eyebrow">STARTUP PROMPT</span><h2>编辑启动提示词</h2></div><button type="button" className="ghost" aria-label="关闭启动提示词编辑" onClick={onClose}><X size={17}/></button></header><label>启动提示词<textarea aria-label={label} value={prompt} onChange={event => onChange(event.target.value)} placeholder="输入发送给 AI 的启动提示词"/></label><footer><button type="button" className="ghost" onClick={onClose}>取消</button><button type="button" className="primary" onClick={onClose}>完成</button></footer></section></div>;
}

function NodeExecutionHistory({ run, node, onSelectExecution }: { run: FlowRun; node: SnapshotFlowNode; onSelectExecution?: (nodeRun: NodeRun) => void }) {
  const nodeRuns = run.node_runs.filter(item => item.flow_node_snapshot_key === node.instance_key);
  return <section className="node-execution-history"><header><h4>执行记录</h4></header>{nodeRuns.length ? nodeRuns.map(item => <button type="button" key={item.id} disabled={!onSelectExecution} onClick={() => onSelectExecution?.(item)}><span><b>第 {nodeVisitNumber(run, item)} 次执行</b><small>{item.attempts.length} 个轮次 · {attemptStateLabel(item)}</small></span><ExternalLink size={13}/></button>) : <p className="field-hint">还没有执行记录。</p>}</section>;
}

const ConfigurationIssuesContext = createContext<ConfigurationIssue[]>([]);
function ConfigurationField({ field, children }: { field: ConfigurationFieldName; children: ReactNode }) {
  const issue = useContext(ConfigurationIssuesContext).find(item => item.field === field);
  const id = useId();
  return <div className={`node-configuration-field${issue ? ' invalid' : ''}`} data-configuration-field={field} tabIndex={issue ? -1 : undefined} aria-invalid={issue ? true : undefined} aria-describedby={issue ? id : undefined}>{children}{issue && <p id={id} className="configuration-field-error" role="alert">{issue.message}</p>}</div>;
}
function useConfigurationValidation(prompt: string, preset: AgentPreset, gates: GatePolicy[]) {
  const [attempted, setAttempted] = useState(false);
  const [serverIssues, setServerIssues] = useState<ConfigurationIssue[]>([]);
  const [focusVersion, setFocusVersion] = useState(0);
  const signature = JSON.stringify([prompt, preset, gates]);
  const previousSignature = useRef(signature);
  useEffect(() => { if (previousSignature.current !== signature) { previousSignature.current = signature; setServerIssues([]); } }, [signature]);
  const issues = [...(attempted ? configurationIssues(prompt, preset, gates) : []), ...serverIssues];
  return { issues, focusVersion, validate: () => {
    setAttempted(true); setServerIssues([]);
    if (!configurationIssues(prompt, preset, gates).length) return true;
    setFocusVersion(value => value + 1); return false;
  }, onError: (error: unknown) => {
    const next = configurationErrorIssues(error);
    setServerIssues(next); if (next.length) setFocusVersion(value => value + 1);
  } };
}

type NodeConfigurationPanelProps = {
  issues?: ConfigurationIssue[];
  focusVersion?: number;
  title: string;
  subtitle: string;
  mode: 'PROMPT' | 'CHAT';
  onModeChange: (mode: 'PROMPT' | 'CHAT') => void;
  promptTab: PromptConfigurationTab;
  onPromptTabChange: (tab: PromptConfigurationTab) => void;
  promptContent: ReactNode;
  agentContent: ReactNode;
  gateContent: ReactNode;
  historyContent: ReactNode;
  chatContent: ReactNode;
  action?: ReactNode;
  headerActions?: ReactNode;
  recordControl?: ReactNode;
  feedback?: ReactNode;
  belowContent?: ReactNode;
  chatEnabled?: boolean;
  fixedModeLabel?: string;
  compactToolbar?: boolean;
  hideHeaderTitle?: boolean;
  className?: string;
};

/**
 * The manual-node and automatic-run editors intentionally share one panel
 * shell.  Their persistence semantics differ, but the visible configuration
 * navigation, hierarchy, and scrolling contract must never drift apart.
 */
function NodeConfigurationPanel({
  issues = [], focusVersion = 0,
  title,
  subtitle,
  mode,
  onModeChange,
  promptTab,
  onPromptTabChange,
  promptContent,
  agentContent,
  gateContent,
  historyContent,
  chatContent,
  action,
  headerActions,
  recordControl,
  feedback,
  belowContent,
  chatEnabled = true,
  fixedModeLabel,
  compactToolbar = false,
  hideHeaderTitle = false,
  className,
}: NodeConfigurationPanelProps) {
  const contentRef = useRef<HTMLDivElement>(null);
  const panelClassName = ['action-panel', 'node-console', compactToolbar && 'node-console-compact-toolbar', hideHeaderTitle && 'node-console-actions-only', className].filter(Boolean).join(' ');
  const chatDisabledTitle = chatEnabled ? undefined : '连续运行记录只支持提示词执行';
  const id = useId();
  const tabScroll = useRef<Partial<Record<PromptConfigurationTab, number>>>({});
  const navigateSection = (next: PromptConfigurationTab) => {
    if (next === promptTab) return;
    tabScroll.current[promptTab] = contentRef.current?.scrollTop ?? 0;
    onPromptTabChange(next);
    requestAnimationFrame(() => {
      if (contentRef.current) contentRef.current.scrollTop = tabScroll.current[next] ?? 0;
    });
  };
  useLayoutEffect(() => {
    if (!focusVersion || !issues.length) return;
    const issue = issues[0];
    onPromptTabChange(configurationTab(issue.field));
    const frame = requestAnimationFrame(() => {
      const target = contentRef.current?.querySelector<HTMLElement>(`[data-configuration-field="${issue.field}"]`);
      target?.focus({ preventScroll: true }); target?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    });
    return () => cancelAnimationFrame(frame);
    // Validation attempts, not polling or typing, own focus.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusVersion]);
  const panels = { inputs: promptContent, agent: agentContent, gates: gateContent, history: historyContent };
  return <aside className={panelClassName} data-testid="node-configuration-panel"><header>{!hideHeaderTitle && <div><b title={title}>{title}</b><small>{fixedModeLabel ?? subtitle}</small></div>}{headerActions && <div className="node-console-header-actions">{headerActions}</div>}</header>{recordControl}{feedback}{!fixedModeLabel && <div className="node-console-mode-bar"><nav className="node-console-mode-tabs" aria-label="启动方式"><button className={mode === 'PROMPT' ? 'active' : ''} aria-pressed={mode === 'PROMPT'} onClick={() => onModeChange('PROMPT')}><span>提示词执行</span></button><button className={mode === 'CHAT' ? 'active' : ''} aria-pressed={mode === 'CHAT'} disabled={!chatEnabled} title={chatDisabledTitle} onClick={() => onModeChange('CHAT')}><span>会话启动</span></button></nav>{action}</div>}{mode === 'PROMPT' && <PromptConfigurationTabs id={id} active={promptTab} onChange={navigateSection}/>}<div className="action-content" ref={contentRef}>{mode === 'PROMPT' ? <div className="node-configuration-sections">{PROMPT_CONFIGURATION_TABS.map(tab => <section key={tab.key} id={`${id}-panel-${tab.key}`} role="tabpanel" aria-labelledby={`${id}-tab-${tab.key}`} data-config-section={tab.key} hidden={promptTab !== tab.key} style={promptTab !== tab.key ? { display: 'none' } : undefined}><ConfigurationIssuesContext.Provider value={issues}>{panels[tab.key]}</ConfigurationIssuesContext.Provider></section>)}</div> : chatContent}{belowContent}</div></aside>;

}

type NodeConsoleDraft = {
  bindings: Record<string, string>;
  inputArtifacts: ArtifactVersion[];
  gates: GatePolicy[];
  agentPreset: AgentPreset;
  prompt: string;
};

function NodeConsole({ run, node, startupMode, stepwiseDraft, initialBindings, localDraft, headerActions, refresh, onActivated, onDraftSaved, onDraftChange, onSelectExecution }: { run: FlowRun; node: SnapshotFlowNode; startupMode: 'PROMPT' | 'CHAT'; stepwiseDraft?: StepwiseNodeDraft; initialBindings?: Record<string, string>; localDraft?: NodeConsoleDraft; headerActions?: ReactNode; refresh: () => void; onActivated: (nodeRun: NodeRun) => void; onDraftSaved?: (draft: StepwiseNodeDraft) => void; onDraftChange?: (draft: NodeConsoleDraft) => void; onSelectExecution: (nodeRun: NodeRun) => void }) {
  const terminal = run.state === 'COMPLETED' || run.state === 'CANCELLED';
  const draftBindings = Object.fromEntries((stepwiseDraft?.input_bindings ?? []).map(item => [item.input_field_key, item.artifact_version_id]));
  const inheritedBindingsJson = JSON.stringify(initialBindings ?? draftBindings);
  const [promptTab, setPromptTab] = useState<PromptConfigurationTab>('inputs');
  const [inputDialogOpen, setInputDialogOpen] = useState(false);
  const [promptDialogOpen, setPromptDialogOpen] = useState(false);
  const [bindings, setBindings] = useState<Record<string, string>>({});
  const [inputArtifacts, setInputArtifacts] = useState<ArtifactVersion[]>(run.artifacts);
  const [gates, setGates] = useState<GatePolicy[]>([]);
  const [agentPreset, setAgentPreset] = useState<AgentPreset>({ capability_version_ids: [], node_context_enabled: false, node_context_prompt: node.asset.executor?.context_prompt ?? '' });
  const [prompt, setPrompt] = useState(node.asset.executor?.startup_prompt ?? '');
  const skipDraftSync = useRef(true);
  const initializedDraftScope = useRef<string | undefined>(undefined);
  useEffect(() => {
    const scope = `${run.id}:${node.instance_key}:${startupMode}`;
    if (initializedDraftScope.current === scope) return;
    initializedDraftScope.current = scope;
    skipDraftSync.current = true;
    setPromptTab('inputs');
    setInputDialogOpen(false);
    setPromptDialogOpen(false);
    setBindings(localDraft?.bindings ?? JSON.parse(inheritedBindingsJson) as Record<string, string>);
    setInputArtifacts(localDraft?.inputArtifacts ?? run.artifacts);
    setGates(localDraft?.gates ?? stepwiseDraft?.gates ?? []);
    setAgentPreset(localDraft?.agentPreset ?? stepwiseDraft?.agent_preset ?? { capability_version_ids: [], node_context_enabled: false, node_context_prompt: node.asset.executor?.context_prompt ?? '' });
    setPrompt(localDraft?.prompt ?? stepwiseDraft?.startup_prompt ?? node.asset.executor?.startup_prompt ?? '');
  }, [inheritedBindingsJson, localDraft?.agentPreset, localDraft?.bindings, localDraft?.gates, localDraft?.inputArtifacts, localDraft?.prompt, node.asset.executor?.context_prompt, node.asset.executor?.startup_prompt, node.instance_key, run.artifacts, run.id, startupMode, stepwiseDraft?.agent_preset, stepwiseDraft?.gates, stepwiseDraft?.startup_prompt]);
  useEffect(() => setInputArtifacts(current => mergeArtifacts(current, run.artifacts)), [run.artifacts]);
  const onDraftChangeRef = useRef(onDraftChange);
  useEffect(() => { onDraftChangeRef.current = onDraftChange; }, [onDraftChange]);
  useEffect(() => {
    if (skipDraftSync.current) {
      skipDraftSync.current = false;
      return;
    }
    onDraftChangeRef.current?.({ bindings, inputArtifacts, gates, agentPreset, prompt });
  }, [agentPreset, bindings, gates, inputArtifacts, prompt]);
  const validation = useConfigurationValidation(prompt, agentPreset, gates);
  const mutation = useMutation({
    onError: (error: Error) => validation.onError(error),
    mutationFn: async (nextBindings: Record<string, string>) => {
      if (stepwiseDraft && startupMode === 'PROMPT') return { draft: await api.saveStepwiseNodeDraft(run.id, node.instance_key, { expected_row_version: stepwiseDraft.row_version, startup_mode: 'PROMPT', startup_prompt: prompt, artifact_ids: nextBindings, input_urls: {}, gates, agent_preset: agentPreset }) };
      const sessionOnly = startupMode === 'CHAT';
      const activated = await api.activateNode(run.id, node.instance_key, sessionOnly ? {} : nextBindings, sessionOnly ? [] : gates, {}, startupMode, sessionOnly ? undefined : agentPreset, sessionOnly ? undefined : prompt);
      return { created: activated, openDraft: sessionOnly };
    },
    onSuccess: result => { if ('draft' in result && result.draft) { onDraftSaved?.(result.draft); refresh(); return; } onActivated(result.created); refresh(); if (result.openDraft) { const attempt = result.created.attempts.at(-1); if (attempt) openNodeSession(run.id, result.created.id, attempt.id); } },
  });
  const invalidMode = startupMode === 'PROMPT' && !prompt.trim();
  const invalidModel = startupMode === 'PROMPT' && (!agentPreset.model_provider_id || !agentPreset.model_name);
  const invalidGates = startupMode === 'PROMPT' && gates.some(gate => !String(gate.config.prompt || '').trim());
  const nodeRuns = run.node_runs.filter(item => item.flow_node_snapshot_key === node.instance_key && isDirectNodeRun(item) === (startupMode === 'CHAT'));
  const visits = nodeRuns.length;
  const saveDisabled = terminal || mutation.isPending;
  const runAction = <button className="primary node-run-button" disabled={saveDisabled} title={invalidModel ? '请在 Agent 配置中选择模型' : invalidMode ? '请在输入与上下文中填写启动提示词' : invalidGates ? '请在门禁配置中填写判定提示词' : undefined} onClick={() => { if (startupMode === 'CHAT' || validation.validate()) mutation.mutate(bindings); }}>{startupMode === 'PROMPT' ? <Check size={14}/> : <Play size={14}/>}{mutation.isPending ? '保存中…' : startupMode === 'PROMPT' ? '保存' : '启动节点会话'}</button>;
  const historyRun = { ...run, node_runs: run.node_runs.filter(item => isDirectNodeRun(item) === (startupMode === 'CHAT')) };
  const history = <NodeExecutionHistory run={historyRun} node={node} onSelectExecution={onSelectExecution}/>;
  return <><NodeConfigurationPanel issues={validation.issues} focusVersion={validation.focusVersion} className={startupMode === 'PROMPT' ? 'automatic-record-editor' : undefined} title={node.alias || node.asset.name} subtitle={`节点控制台 · 已执行 ${visits} 次`} mode={startupMode} fixedModeLabel={startupMode === 'CHAT' ? '直接启动' : '逐步运行'} onModeChange={() => undefined} compactToolbar headerActions={<>{headerActions}{runAction}</>} promptTab={promptTab} onPromptTabChange={setPromptTab} promptContent={<>{(stepwiseDraft || Object.keys(initialBindings ?? {}).length > 0) && <p className="field-hint">已填入上游映射输入</p>}<ConfigurationField field="inputs"><InputSummary fields={runtimeNodeInputs(node)} bindings={bindings} artifacts={inputArtifacts} onEdit={() => setInputDialogOpen(true)}/></ConfigurationField><ConfigurationField field="prompt"><StartupPromptSummary prompt={prompt} freezeHint="点击启动时才会随 Attempt 冻结。" onEdit={() => setPromptDialogOpen(true)}/></ConfigurationField><ConfigurationField field="context"><NodeContextPresetEditor preset={agentPreset} nodeContext={node.asset.executor?.context_prompt ?? ''} onChange={setAgentPreset}/></ConfigurationField></>} agentContent={<AgentPresetEditor preset={agentPreset} onChange={setAgentPreset}/>} gateContent={<ConfigurationField field="gates"><GateDraftEditor gates={gates} onChange={setGates}/></ConfigurationField>} historyContent={history} chatContent={history} belowContent={<>{terminal && <p className="field-hint">流程已结束，不能创建新的节点执行。</p>}{mutation.error && !configurationErrorIssues(mutation.error).length && <p className="error"><AlertTriangle size={14}/>{mutation.error.message}</p>}</>}/>{inputDialogOpen && <NodeInputDialog run={{ ...run, artifacts: inputArtifacts }} node={node} initialBindings={bindings} onClose={() => setInputDialogOpen(false)} onSubmit={({ bindings: nextBindings, artifacts }) => { setBindings(nextBindings); setInputArtifacts(current => mergeArtifacts(current, artifacts)); setInputDialogOpen(false); }}/>} {promptDialogOpen && <StartupPromptDialog prompt={prompt} onChange={setPrompt} onClose={() => setPromptDialogOpen(false)}/>}</>;
}

const AUTOMATIC_STAGE_ORDER = ['INPUT_READINESS', 'START_GATES', 'START_HANDOFF', 'RUNTIME_START', 'AGENT_RUNNING', 'END_GATES', 'FLOW_ADVANCE'];
const AUTOMATIC_STAGE_LABELS: Record<string, string> = {
  INPUT_READINESS: '校验输入', START_GATES: '检查开始门禁', START_HANDOFF: '启动节点', RUNTIME_START: '启动运行环境',
  AGENT_RUNNING: 'Agent 执行', RUNTIME_CONFIRMATION: '等待操作确认', END_GATES: '检查完成门禁', FLOW_ADVANCE: '流转后继节点',
  PAUSED: '执行已暂停', NEEDS_ATTENTION: '需要人工处理', WAITING_HUMAN: '等待人工输入', FINISHED: '本轮已结束',
};
const TASK_STATE_LABELS: Record<string, string> = { PENDING: '等待处理', RUNNING: '处理中', RETRY: '等待重试', SUCCEEDED: '本次处理完成', DEAD: '处理失败' };

function AutomaticProgressPanel({ progress }: { progress: NonNullable<NodeAttempt['automatic_progress']> }) {
  const currentIndex = AUTOMATIC_STAGE_ORDER.indexOf(progress.stage);
  const title = progress.needs_attention ? '状态未推进，平台正在自愈' : AUTOMATIC_STAGE_LABELS[progress.stage] ?? '连续运行处理中';
  const processedAt = progress.last_processed_at ? new Date(progress.last_processed_at).toLocaleString() : undefined;
  const retryAt = progress.next_retry_at ? new Date(progress.next_retry_at).toLocaleString() : undefined;
  const runtimeTasks = [
    ['事件监听', progress.runtime_wakeup],
    ['状态对账', progress.runtime_poll],
  ] as const;
  const hasRuntimeTaskDetails = runtimeTasks.some(([, task]) => task != null);
  return <section className={`automatic-progress-panel${progress.needs_attention || progress.task_state === 'DEAD' ? ' attention' : ''}`} data-testid="automatic-progress"><header><span><b>{title}</b><small>{progress.task_state ? TASK_STATE_LABELS[progress.task_state] ?? progress.task_state : '状态已持久化'}</small></span>{currentIndex >= 0 && <em>第 {currentIndex + 1}/{AUTOMATIC_STAGE_ORDER.length} 步</em>}</header>{currentIndex >= 0 && <ol>{AUTOMATIC_STAGE_ORDER.map((stage, index) => <li key={stage} className={index < currentIndex ? 'done' : index === currentIndex ? 'current' : ''}><i aria-hidden="true"/><span>{AUTOMATIC_STAGE_LABELS[stage]}</span></li>)}</ol>}<dl>{hasRuntimeTaskDetails ? runtimeTasks.map(([label, task]) => task && <Fragment key={label}><dt>{label}</dt><dd>{task.attempts} 次 / 上限 {task.max_attempts} · {TASK_STATE_LABELS[task.task_state] ?? task.task_state}</dd></Fragment>) : <>{progress.attempts > 0 && <><dt>后台尝试</dt><dd>{progress.attempts} 次{progress.max_attempts ? ` / 上限 ${progress.max_attempts}` : ''}</dd></>}{processedAt && <><dt>最近处理</dt><dd>{processedAt}</dd></>}{retryAt && <><dt>下次重试</dt><dd>{retryAt}</dd></>}</>}</dl>{progress.task_error && <p role="alert">{progress.task_error}</p>}{progress.needs_attention && <p role="status">任务已被领取但业务状态没有前进；平台会按持久记录自动重新计算并继续，不需要反复刷新或重新创建运行。</p>}</section>;
}

function FrozenExecutionConfiguration({ attempt }: { attempt: NodeAttempt }) {
  const preset = attempt.agent_preset;
  return <RecordDetailSummary title="执行配置" summary={`${preset?.model_name || '未记录模型'} · ${preset?.reasoning_effort || '默认'} · 已冻结`}>
    <section className="frozen-execution-configuration" aria-label="本轮冻结配置">
      <dl><dt>启动方式</dt><dd>{attempt.startup_mode === 'CHAT' ? '直接会话' : attempt.startup_mode === 'SKILL' ? 'Skill 执行' : '提示词执行'}</dd><dt>模型</dt><dd title={preset?.model_provider_id ?? undefined}>{preset?.model_name || '未记录'}</dd><dt>思考程度</dt><dd>{preset?.reasoning_effort || '默认'}</dd>{Boolean(preset?.fallback_models?.length) && <><dt>备用模型</dt><dd>{preset!.fallback_models!.map(model => model.model_name).join('、')}</dd></>}</dl>
      {attempt.startup_prompt && <section className="record-frozen-prompt"><h4>启动提示词</h4><pre>{attempt.startup_prompt}</pre></section>}
    </section>
  </RecordDetailSummary>;
}

function AttemptPanel({ run, nodeRun, attempt, refresh, navigate, sessionReturnContext, automaticArtifactScope, headerAction }: { run: FlowRun; nodeRun: NodeRun; attempt: NodeAttempt; refresh: () => void; navigate: (result: unknown, kind: string) => void; sessionReturnContext?: { runId: string; mode: WorkbenchMode; automaticRecordId?: string; stepwiseRecordId?: string }; automaticArtifactScope?: { parentRunId: string; recordId: string }; headerAction?: ReactNode }) {
  const dialog = useProductDialog();
  const [text, setText] = useState('');
  const [inputArtifacts, setInputArtifacts] = useState<ArtifactVersion[]>(run.artifacts);
  const [tab, setTab] = useState<'overview' | 'gates' | 'outputs' | 'audit'>('overview');
  const [artifactPage, setArtifactPage] = useState(1);
  const [auditPage, setAuditPage] = useState(1);
  const [manualOutputs, setManualOutputs] = useState<Record<string, string>>({});
  const [gateConversation, setGateConversation] = useState<GateEvaluation>();
  const attemptSnapshot = run.snapshots.find(item => item.id === attempt.snapshot_id);
  const activeSnapshot = run.snapshots.find(item => item.id === run.active_snapshot_id) ?? run.snapshots.at(-1);
  // Older attempts can reference snapshots that were compacted from the run
  // payload. Their contracts are still best represented by the active frozen
  // run snapshot, rather than an empty result panel.
  const attemptNode = (attemptSnapshot ?? activeSnapshot)?.definition.nodes.find(item => item.instance_key === nodeRun.flow_node_snapshot_key);
  const automaticInputArtifactIds = [...new Set(attempt.input_bindings.map(item => item.artifact_version_id).filter(Boolean))];
  const automaticOutputArtifactIds = [...new Set(attempt.candidate_output_set?.artifact_ids ?? [])];
  useEffect(() => { setTab('overview'); setArtifactPage(1); setAuditPage(1); setManualOutputs({}); }, [attempt.id]);
  useEffect(() => setInputArtifacts(current => mergeArtifacts(current, run.artifacts)), [run.artifacts]);
  const automaticInputArtifacts = useQuery({
    queryKey: ['flow-run-automatic-input-artifacts', automaticArtifactScope?.parentRunId, automaticArtifactScope?.recordId, attempt.id, automaticInputArtifactIds],
    queryFn: () => api.automaticRecordArtifacts(automaticArtifactScope!.parentRunId, automaticArtifactScope!.recordId, 1, undefined, automaticInputArtifactIds),
    enabled: Boolean(automaticArtifactScope && automaticInputArtifactIds.length),
  });
  const automaticArtifacts = useQuery({
    queryKey: ['flow-run-automatic-artifacts', automaticArtifactScope?.parentRunId, automaticArtifactScope?.recordId, attempt.id, artifactPage, automaticOutputArtifactIds],
    queryFn: () => api.automaticRecordArtifacts(
      automaticArtifactScope!.parentRunId,
      automaticArtifactScope!.recordId,
      artifactPage,
      automaticOutputArtifactIds.length ? undefined : attempt.id,
      automaticOutputArtifactIds,
    ),
    enabled: Boolean(automaticArtifactScope && (tab === 'outputs' || (attempt.state === 'END_BLOCKED' && attempt.error_code === 'AUTOMATIC_OUTPUT_REMEDIATION_EXHAUSTED'))),
  });
  const automaticArtifactAudit = useQuery({
    queryKey: ['flow-run-automatic-artifact-audit', automaticArtifactScope?.parentRunId, automaticArtifactScope?.recordId, auditPage],
    queryFn: () => api.automaticRecordArtifactAudit(automaticArtifactScope!.parentRunId, automaticArtifactScope!.recordId, auditPage),
    enabled: Boolean(automaticArtifactScope && tab === 'audit'),
  });
  const terminal = run.state === 'COMPLETED' || run.state === 'CANCELLED';
  const currentBinding = (field: string) => attempt.input_bindings.find(item => item.input_field_key === field)?.artifact_version_id ?? '';
  const mutation = useMutation({ mutationFn: async ({ kind, body }: { kind: string; body?: unknown }) => {
    if (kind === 'accept') return api.acceptAttempt(attempt.id, attempt.state_version);
    if (kind === 'accept-gate-risk') return api.acceptGateRisk(attempt.id, attempt.state_version, String((body as { reason: string }).reason));
    if (kind === 'remediate-gate-failure') return api.remediateGateFailure(attempt.id, attempt.state_version);
    if (kind === 'reconcile-runtime-completion') return api.reconcileRuntimeCompletion(attempt.id, attempt.state_version);
    if (kind === 'reject') return api.rejectAttempt(attempt.id, String((body as { reason: string }).reason), attempt.state_version);
    if (kind === 'human') return api.humanInput(attempt.id, String((body as { content: string }).content), attempt.state_version);
    if (kind === 'manual-outputs') return api.submitManualOutputs(
      attempt.id,
      attempt.state_version,
      body as Record<string, { artifact_type: 'URL'; uri: string } | { artifact_type: 'FILE'; path: string }>,
    );
    if (kind === 'force-manual-outputs') return api.submitManualOutputs(
      attempt.id,
      attempt.state_version,
      body as Record<string, { artifact_type: 'URL'; uri: string } | { artifact_type: 'FILE'; path: string }>,
      true,
    );
    if (kind === 'retry') return api.retryGates(attempt.id, attempt.state_version);
    if (kind === 'retry-cancel') return api.retryRuntimeCancel(attempt.id, attempt.state_version, 'RECONCILE_PARENT');
    if (kind === 'delete-runtime') return api.retryRuntimeCancel(attempt.id, attempt.state_version, 'DELETE_MANAGED_RUNTIME');
    return api.cancelAttempt(attempt.id, attempt.state_version);
  }, onSuccess: (result, variables) => {
    setText('');
    if (variables.kind === 'remediate-gate-failure') {
      const remediation = result as GateRemediationResult;
      openNodeSession(run.id, nodeRun.id, remediation.attempt.id, remediation.binding_id, sessionReturnContext);
      return;
    }
    navigate(result, variables.kind);
    refresh();
  } });
  const act = (kind: string, body?: unknown) => mutation.mutate({ kind, body });
  const remediationPending = mutation.isPending && mutation.variables?.kind === 'remediate-gate-failure';
  const attemptTerminal = attempt.state === 'ACCEPTED' || attempt.state === 'REJECTED' || attempt.state === 'CANCELLED';
  const nodeInputBindings = Object.fromEntries((attemptNode ? runtimeNodeInputs(attemptNode) : []).map(field => [field.field_key, currentBinding(field.field_key)]).filter(([, value]) => value));
  // Attempts created before runtime gate freezing retain their legacy gates in
  // the immutable snapshot. Prefer the frozen Attempt contract, but render the
  // snapshot contract as a read-only historical fallback so users still see
  // every configured gate before an evaluation has been produced.
  const gatePolicies = attempt.gate_policies?.length ? attempt.gate_policies : (attemptNode?.gates ?? []);
  const automaticAttempt = run.run_mode === 'AUTOMATIC';
  const runtimeFailed = attempt.error_code === 'RUNTIME_FAILED' || attempt.runtime_phase === 'FAILED';
  const completionReconciliationAvailable = attempt.state === 'END_BLOCKED'
    && ['RUNTIME_COMPLETION_IDENTITY_UNKNOWN', 'RUNTIME_COMPLETION_IDENTITY_MISSING'].includes(attempt.error_code ?? '');
  const completionIdentityFailure = completionReconciliationAvailable;
  const automaticGateFailureRound = Math.max(0, ...attempt.gate_evaluations
    .filter(item => item.stage === 'END' && item.decision === 'FAIL')
    .map(item => item.evaluation_attempt));
  const automaticGateRemediationPending = false;
  const automaticOutputOverrideRequired = automaticAttempt
    && attempt.state === 'END_BLOCKED'
    && attempt.error_code === 'AUTOMATIC_OUTPUT_REMEDIATION_EXHAUSTED';
  const manualOutputFields = attemptNode?.asset.outputs ?? [];
  const resolvedInputArtifacts = automaticArtifactScope
    ? mergeArtifacts(inputArtifacts, automaticInputArtifacts.data?.items ?? [])
    : inputArtifacts;
  const currentNodeArtifacts = automaticArtifactScope ? automaticArtifacts.data?.items ?? attempt.artifacts : attempt.artifacts;
  const manualOutputCandidates = new Map(manualOutputFields.map(field => [field.field_key, currentNodeArtifacts.filter(item => item.field_key === field.field_key)]));
  const manualOutputsReady = manualOutputFields.every(field => Boolean(manualOutputs[field.field_key]?.trim()));
  const manualOutputsPayload = Object.fromEntries(manualOutputFields.map(field => {
    const value = manualOutputs[field.field_key]?.trim() ?? '';
    if (automaticOutputOverrideRequired) {
      return [field.field_key, { artifact_type: field.data_type as 'FILE' | 'URL', artifact_id: value }];
    }
    return [field.field_key, field.data_type === 'FILE'
      ? { artifact_type: 'FILE' as const, path: value }
      : { artifact_type: 'URL' as const, uri: value }];
  }));
  const retryableAutomaticFailure = !attempt.error_code || [
    'GATE_CONFIG_INVALID',
    'AUTOMATIC_GATE_EXECUTION_FAILED',
    'AUTOMATIC_GATE_DELIVERY_FAILED',
    'AUTOMATIC_START_DELIVERY_FAILED',
    'AUTOMATIC_RUNTIME_DELIVERY_FAILED',
    'AUTOMATIC_TRANSITION_DELIVERY_FAILED',
    'AUTOMATIC_TRANSITION_INVALID',
  ].includes(attempt.error_code);
  const automaticGateStage = attempt.state === 'START_BLOCKED' ? '启动' : '完成';
  const runtimeStartCompatibilityRetry = automaticAttempt
    && attempt.state === 'START_BLOCKED'
    && attempt.error_code === 'AUTOMATIC_RUNTIME_DELIVERY_FAILED';
  const automaticGateDeliveryFailed = automaticAttempt && attempt.error_code === 'AUTOMATIC_GATE_DELIVERY_FAILED';
  const automaticGateExecutionFailed = automaticAttempt && attempt.error_code === 'AUTOMATIC_GATE_EXECUTION_FAILED';
  const automaticRemediationDeliveryFailed = automaticAttempt && attempt.error_code === 'AUTOMATIC_OUTPUT_REMEDIATION_DELIVERY_FAILED';
  // The Agent finished but its delivery block could not be frozen. Both run
  // modes present it as the same output-registration failure, not a gate FAIL.
  const automaticOutputProjectionFailed = attempt.state === 'END_BLOCKED' && (
    attempt.error_code === 'RUNTIME_OUTPUT_PROJECTION_FAILED'
    || (automaticAttempt
      && attempt.error_code === 'AUTOMATIC_RUNTIME_DELIVERY_FAILED'
      && OUTPUT_PROJECTION_ERROR.test(attempt.error_detail ?? ''))
  );
  const automaticBlockedTitle = completionIdentityFailure
    ? '节点完成信息不完整'
    : runtimeFailed
      ? '节点执行失败'
    : automaticGateRemediationPending
      ? '正在修订输出'
      : runtimeStartCompatibilityRetry
        ? '启动时运行时投递失败可恢复'
        : automaticOutputProjectionFailed
        ? '节点产物登记失败'
        : automaticGateExecutionFailed
        ? `自动${automaticGateStage}门禁执行失败`
        : automaticGateDeliveryFailed
          ? `自动${automaticGateStage}门禁投递失败`
          : automaticRemediationDeliveryFailed
            ? '自动输出修订启动失败'
            : automaticAttempt && attempt.state === 'START_BLOCKED'
              ? '启动门禁未通过'
              : automaticAttempt && automaticGateFailureRound > 0
                ? '节点输出不符合要求'
                : automaticAttempt
                  ? '连续运行需要人工处理'
                  : '门禁未通过';
  const automaticBlockedDescription = completionIdentityFailure || automaticOutputProjectionFailed
    ? attemptErrorText(attempt)
    : runtimeStartCompatibilityRetry
      ? '平台会复用当前 FlowRun Runtime 和记录级工作目录重新尝试启动，不会创建新的 Attempt Runtime 或修改已冻结的输入。'
      : automaticGateExecutionFailed || automaticGateDeliveryFailed
    ? '这是当前门禁执行或投递的技术故障，可能来自用户定义的门禁配置、所选供应商或服务异常，不表示节点输出不符合要求。请查看门禁详情；必要时切换门禁供应商后重试当前阶段。'
    : automaticRemediationDeliveryFailed
      ? '完成门禁已记录未通过，但平台未能创建输出修订会话。请恢复服务后重试当前阶段，或进入节点会话人工处理。'
      : undefined;
  return <aside className={`action-panel attempt-control${headerAction ? ' attempt-control-actions-only' : ''}`}><header>{!headerAction && <><div><b>{nodeRunName(run, nodeRun)}</b><small>第 {nodeVisitNumber(run, nodeRun)} 次执行 / 第 {attempt.attempt_no} 轮</small></div><small className="attempt-token-usage">{usageLabel(attempt.usage)}</small></>}{headerAction && <div className="attempt-header-actions">{headerAction}</div>}</header><nav className="attempt-detail-tabs" aria-label="执行详情"><button className={tab === 'overview' ? 'active' : ''} onClick={() => setTab('overview')}>概览</button><button className={tab === 'gates' ? 'active' : ''} onClick={() => setTab('gates')}>门禁结果</button><button className={tab === 'outputs' ? 'active' : ''} onClick={() => setTab('outputs')}>输出</button>{automaticArtifactScope && <button className={tab === 'audit' ? 'active' : ''} onClick={() => setTab('audit')}>历史审计</button>}</nav><div className="action-content">{tab === 'overview' && <><div className="state-banner"><span>状态</span><b>{runtimeFailed ? '节点执行失败' : ATTEMPT_STATE_LABELS[attempt.state] ?? attempt.state}</b><small><span data-testid="attempt-state" title={`状态版本 ${attempt.state_version}`}>{attempt.state}</span></small></div>{automaticAttempt && attempt.automatic_progress && (attempt.automatic_progress.stage !== 'FINISHED' || attempt.automatic_progress.needs_attention || attempt.automatic_progress.task_error || attempt.automatic_progress.task_state === 'DEAD') && <AutomaticProgressPanel progress={attempt.automatic_progress}/>}    {attempt.runtime_phase === 'CANCEL_FAILED' && <section className="terminal-run-panel"><h4>Agent 停止状态未确认</h4><p>{attempt.error_detail || '运行时停止失败，需要重新对账。FlowRun Runtime 的健康、替换和诊断入口位于会话工作台。'}</p>{attempt.runtime_cancel_recovery_modes.includes('RECONCILE_PARENT') && <button className="secondary full" disabled={mutation.isPending} onClick={() => act('retry-cancel')}>重新对账并重试停止</button>}</section>}
    {terminal ? <button className="secondary full node-session-entry" onClick={() => openNodeSession(run.id, nodeRun.id, attempt.id, attempt.binding_id ?? undefined, sessionReturnContext)}><Send size={15}/>查看节点会话</button> : (attempt.startup_mode === 'PROMPT' && attempt.state === 'WAITING_START_CONFIRMATION' ? automaticAttempt ? !attempt.automatic_progress && <section className="terminal-run-panel"><h4>正在自动启动</h4><p>连续运行已通过启动条件；平台正在启动当前节点，并会在完成后自动流转至后继节点。</p></section> : <section className="terminal-run-panel"><h4>配置已保存</h4><p>请在左侧当前逐步运行记录上启动该节点；完成后会停在下一个节点。</p></section> : <button className="secondary full node-session-entry" onClick={() => openNodeSession(run.id, nodeRun.id, attempt.id, attempt.binding_id ?? undefined, sessionReturnContext)}><Send size={15}/>进入节点会话</button>)}
    {nodeRun.attempts.length > 1 && <section className="attempt-switcher"><h4>修订轮次</h4><div>{nodeRun.attempts.map(item => <button key={item.id} className={item.id === attempt.id ? 'active' : ''} onClick={() => useWorkbenchStore.getState().selectAttempt(item.id)}>第 {item.attempt_no} 轮</button>)}</div></section>}
      {terminal ? <section className="terminal-run-panel terminal-run-summary"><span>{run.state === 'CANCELLED' ? '流程已取消' : '流程已完成'} · 会话只读</span></section> : <>
      {(attempt.startup_mode === 'CHAT' && attempt.state === 'WAITING_START_CONFIRMATION' || automaticOutputOverrideRequired) && <section className="manual-session-outputs"><h4>{automaticOutputOverrideRequired ? '选择已有输出并强制流转' : '提交会话产出'}</h4><p>{automaticOutputOverrideRequired ? '请选择本节点已经生成的输出文件，平台会直接复用所选产物并记录人工降级决定；无需填写运行时路径。' : '会话回复不会自动成为节点输出。请按冻结输出合同填写 URL 或共享工作区文件路径，平台校验并复制为候选产物后再运行完成门禁。'}</p>{automaticOutputOverrideRequired && automaticArtifacts.isLoading && <p className="field-hint">正在读取当前节点输出…</p>}{automaticOutputOverrideRequired && automaticArtifacts.isError && <p className="error">读取当前节点输出失败：{automaticArtifacts.error.message}</p>}{manualOutputFields.map(field => <label key={field.field_key}>{field.display_name || field.field_key} · {field.data_type}{automaticOutputOverrideRequired ? <LaunchOptionMenu label={`选择输出 ${field.display_name || field.field_key}`} value={manualOutputs[field.field_key] ?? ''} options={[{ value: '', label: '请选择节点输出' }, ...(manualOutputCandidates.get(field.field_key) ?? []).map(item => ({ value: item.id, label: `${item.metadata?.filename ? String(item.metadata.filename) : `${item.field_key} · v${item.version_no}`} · ${item.byte_size} B` }))]} disabled={automaticArtifacts.isLoading || (manualOutputCandidates.get(field.field_key) ?? []).length === 0} onChange={value => setManualOutputs(current => ({ ...current, [field.field_key]: value }))}/> : <input aria-label={`提交输出 ${field.display_name || field.field_key}`} value={manualOutputs[field.field_key] ?? ''} onChange={event => setManualOutputs(current => ({ ...current, [field.field_key]: event.target.value }))} placeholder={field.data_type === 'FILE' ? '/runtime/workspace/project/...' : 'https://...'}/>}</label>)}<button className="danger full" disabled={!manualOutputsReady || mutation.isPending || automaticArtifacts.isLoading || automaticArtifacts.isError} onClick={() => automaticOutputOverrideRequired ? void dialog.confirm({ title: '确认降级并强制流转？', message: '平台将复用你选择的节点输出，跳过后续门禁并记录人工降级决定。', confirmLabel: '确认强制流转', tone: 'danger' }).then(ok => ok && act('force-manual-outputs', manualOutputsPayload)) : act('manual-outputs', manualOutputsPayload)}>{mutation.isPending ? '提交中…' : automaticOutputOverrideRequired ? '确认降级并强制流转' : '提交候选输出并运行完成门禁'}</button></section>}
      {attempt.state === 'WAITING_HUMAN' && <><label>人工输入<textarea value={text} onChange={event => setText(event.target.value)}/></label><button className="primary full" disabled={!text} onClick={() => act('human', { content: text })}>提交并继续</button></>}
      {attempt.state === 'WAITING_CONFIRMATION' && <RuntimeConfirmationPanel attempt={attempt} onResolved={refresh}/>}
      {attempt.state === 'WAITING_ACCEPTANCE' && (automaticAttempt ? <section className="terminal-run-panel"><h4>等待平台自动流转</h4><p>完成门禁已通过。平台正在按冻结拓扑和端口映射验收产物并选择后继节点，无需进入会话推动。</p></section> : <><label>验收意见<textarea value={text} onChange={event => setText(event.target.value)} placeholder="退回时填写修改要求"/></label><button className="primary full" onClick={() => act('accept')}>完成节点并流转</button><button className="secondary full" disabled={!text} onClick={() => act('reject', { reason: text })}>退回修改</button></>)}
      {(attempt.state === 'START_BLOCKED' || attempt.state === 'END_BLOCKED') && <section className="terminal-run-panel"><h4>{automaticBlockedTitle}</h4><p>{automaticBlockedDescription || attemptErrorText(attempt) || (runtimeFailed ? '模型或运行时执行失败，尚未生成正式输出。可进入节点会话继续处理；OpenHands 接受继续或新消息后，后续正式事件会重新驱动本节点。' : '请查看门禁结果：可直接重新执行门禁，或根据门禁结论调整交付物后重试。只有人工明确接受风险时才会继续流转。')}</p>{completionReconciliationAvailable && <><small>平台会重新验证当前 OpenHands 活跃分支的正式完成回复、冻结输出合同和受管工作区文件；不会接受手工指定的事件 ID、路径或产物。</small><button className="primary full" disabled={mutation.isPending} onClick={() => void dialog.confirm({ title: '确认从 OpenHands 对账并补登？', message: '平台将依据正式完成事件 ID 幂等登记候选产物，并重新执行完成门禁。', confirmLabel: '确认对账并补登' }).then(ok => ok && act('reconcile-runtime-completion'))}>从 OpenHands 对账并补登</button></>}{runtimeFailed && <small>失败发生在 Runtime 执行阶段，不是完成门禁拒绝；当前没有可流转的正式 Artifact。会话可继续时，新的原生回合会恢复节点事件投影。</small>}{(!automaticAttempt || retryableAutomaticFailure) && !runtimeFailed && !completionReconciliationAvailable && <button className="secondary full" onClick={() => act('retry')}>重新执行门禁</button>}{attempt.state === 'END_BLOCKED' && !attempt.error_code && <><button className="primary full" disabled={mutation.isPending} onClick={() => void dialog.confirm({ title: '根据门禁结果调整并重试？', message: '平台会创建一条新的原生调整会话，发送本次门禁结论，并在创建成功后直接带你进入该会话。修订并完成后，平台会重新执行完成门禁。', confirmLabel: '创建并进入调整会话' }).then(ok => ok && act('remediate-gate-failure'))}>{remediationPending ? <><RefreshCw className="spin" size={14}/>正在创建并进入调整会话…</> : '根据门禁结果调整并重试'}</button>{remediationPending && <small role="status">正在从本轮完成边界创建调整分支并发送门禁结论，请稍候…</small>}<label>人工接受风险理由<textarea value={text} maxLength={4000} onChange={event => setText(event.target.value)} placeholder="说明为何在保留校验失败结论的情况下仍可验收和流转"/></label><button className="danger full" disabled={!text.trim() || mutation.isPending} onClick={() => void dialog.confirm({ title: '接受门禁风险并继续？', message: '校验 Agent 的 FAIL 结论会原样保留；本次操作会作为独立人工决定写入审计，并继续验收和流转。', confirmLabel: '接受风险并继续', tone: 'danger' }).then(ok => ok && act('accept-gate-risk', { reason: text.trim() }))}>接受风险并继续流转</button></>}</section>}
      {!attemptTerminal && <button className="danger full cancel-attempt-button" disabled={mutation.isPending} onClick={() => void dialog.confirm({ title: '取消当前节点的本轮执行？', message: '只会取消这个节点的当前轮次，其他节点执行和整个流程不会被取消。', confirmLabel: '取消本轮执行', tone: 'danger' }).then(ok => ok && act('cancel'))}><StopCircle size={15}/>取消本轮节点执行</button>}
    </>}<FrozenExecutionConfiguration attempt={attempt}/><InputSummary fields={attemptNode ? runtimeNodeInputs(attemptNode) : []} bindings={nodeInputBindings} artifacts={resolvedInputArtifacts}/> {attemptNode && <NodeContextSummary node={attemptNode} contextIds={attempt.context_ids ?? null} frozenSessionContexts={attempt.frozen_session_contexts} frozenAgentCapabilities={attempt.frozen_agent_capabilities} agentPreset={attempt.agent_preset} mode={attempt.startup_mode === 'CHAT' ? 'CHAT' : 'PROMPT'}/>}{automaticArtifactScope && automaticInputArtifacts.isError && <p className="error">读取本轮输入失败：{automaticInputArtifacts.error.message}</p>}
</>}{tab === 'gates' && <section className="attempt-side-section"><h4>门禁结果</h4><GateList evaluations={attempt.gate_evaluations} policies={gatePolicies} onViewDetails={setGateConversation}/></section>}{tab === 'outputs' && <section className="attempt-side-section attempt-side-artifacts">{automaticArtifactScope && automaticArtifacts.isLoading ? <div className="empty compact">正在读取节点输出…</div> : automaticArtifactScope && automaticArtifacts.isError ? <p className="error">{automaticArtifacts.error.message}</p> : <><ArtifactList artifacts={automaticArtifactScope ? automaticArtifacts.data?.items ?? [] : attempt.artifacts} expectedFields={attemptNode?.asset.outputs ?? []}/>{automaticArtifactScope && automaticArtifacts.data && <Pagination page={automaticArtifacts.data.page} pageSize={automaticArtifacts.data.page_size} total={automaticArtifacts.data.total} onPageChange={setArtifactPage}/>}</>}</section>}{tab === 'audit' && automaticArtifactScope && <section className="attempt-side-section artifact-audit-panel"><h4>历史重复产物审计</h4><p className="field-hint">只读审计</p>{automaticArtifactAudit.isLoading ? <div className="empty compact">正在读取只读审计…</div> : automaticArtifactAudit.isError ? <p className="error">{automaticArtifactAudit.error.message}</p> : automaticArtifactAudit.data?.items.length ? <><div>{automaticArtifactAudit.data.items.map(item => <article key={`${item.producer_attempt_id}:${item.field_key}:${item.content_hash}`}><b>{item.field_key} · {item.artifacts.length} 个候选版本</b><small>{item.evidence.kind === 'FORMAL_COMPLETION_ID_REPLAY' ? '共享正式完成身份' : '仅内容哈希相同'} · 输入引用 {item.artifacts.reduce((total, artifact) => total + artifact.input_references.length, 0)} 个</small><small>工作区引用：{item.workspace_impact.workspace_ref_recorded ? '已记录' : '未记录'}；工作目录：{item.workspace_impact.work_directory_count}</small><ul>{item.cleanup.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul></article>)}</div><Pagination page={automaticArtifactAudit.data.page} pageSize={automaticArtifactAudit.data.page_size} total={automaticArtifactAudit.data.total} onPageChange={setAuditPage}/></> : <div className="empty compact">未发现需要审阅的历史重复候选。</div>}</section>}{mutation.error && <p className="error">{mutation.error.message}</p>}</div>{gateConversation && <GateDetailDialog attemptId={attempt.id} attemptStateVersion={attempt.state_version} evaluation={gateConversation} policy={gatePolicies.find(policy => policy.id === gateConversation.policy_snapshot_key)} canRetryWithProvider={gateConversation.decision === 'ERROR' && ((attempt.state === 'START_BLOCKED' && gateConversation.stage === 'START') || (attempt.state === 'END_BLOCKED' && gateConversation.stage === 'END'))} onClose={() => setGateConversation(undefined)} onRetried={result => { setGateConversation(undefined); navigate(result, 'retry-with-provider'); refresh(); }}/>}</aside>;
}

function SnapshotSync({ run, currentVersion, onSynced }: { run: FlowRun; currentVersion?: number; onSynced: (run: FlowRun) => void }) {
  const active = run.snapshots.find(item => item.id === run.active_snapshot_id);
  const changed = currentVersion !== undefined && active?.definition.row_version !== currentVersion;
  const mutation = useMutation({ mutationFn: () => api.syncSnapshot(run.id, run.active_snapshot_version), onSuccess: onSynced });
  if (!changed) return null;
  return <section className="snapshot-sync" data-testid="snapshot-sync"><span title={`运行快照 v${run.active_snapshot_version} 使用流程定义 v${active?.definition.row_version}，当前流程为 v${currentVersion}。同步后新节点按最新配置执行，历史轮次与产物不变。`}><b>流程配置有更新</b><small>v{active?.definition.row_version} → v{currentVersion}</small></span><button className="secondary" onClick={() => mutation.mutate()} disabled={mutation.isPending}><RefreshCw size={13}/>{mutation.isPending ? '同步中…' : '同步'}</button>{mutation.error && <p className="error">{mutation.error.message}</p>}</section>;
}

const emptyAutomaticNodePlan = (node: SnapshotFlowNode): AutomaticNodePlan => ({
  startup_prompt: node.asset.executor?.startup_prompt ?? '',
  agent_preset: {
    capability_version_ids: [],
    node_context_enabled: false,
    node_context_prompt: node.asset.executor?.context_prompt ?? '',
  },
  gates: [], artifact_ids: {}, input_urls: {},
});

export function AutomaticRecordDialog({ run, onClose, onCreated, onImport }: { run: FlowRun; onClose: () => void; onCreated: (record: FlowRunAutomaticRecord) => void; onImport: () => void }) {
  const snapshot = run.snapshots.find(item => item.id === run.active_snapshot_id) ?? run.snapshots.at(-1);
  const nodes = snapshot?.definition.nodes ?? [];
  const [name, setName] = useState('');
  const [startNodeKey, setStartNodeKey] = useState(nodes[0]?.instance_key ?? '');
  const mutation = useMutation({
    mutationFn: () => {
      if (!run.environment_version_id) throw new Error('当前流程运行未绑定运行环境。');
      return api.createAutomaticRecord(run.id, {
        name: name.trim() || undefined,
        environment_version_id: run.environment_version_id,
        start_node_key: startNodeKey, node_plans: {},
      });
    },
    onSuccess: onCreated,
  });
  useEscapeClose(onClose);
  return <div className="modal-backdrop"><section className="modal automatic-record-dialog record-create-dialog" role="dialog" aria-modal="true" aria-label="新增连续运行"><header><h2>新增连续运行</h2><button type="button" className="ghost" aria-label="关闭新增连续运行" onClick={onClose}><X size={16}/></button></header><label>名称<input aria-label="连续运行名称" value={name} onChange={event => setName(event.target.value)} placeholder={`${run.name} · 连续运行`}/></label><label>起始节点<LaunchOptionMenu label="连续运行起始节点" value={startNodeKey} options={nodes.map(node => ({ value: node.instance_key, label: node.alias || node.asset.name }))} disabled={!nodes.length} onChange={setStartNodeKey}/></label><p className="record-git-notice">Git 身份将自动冻结为当前用户身份。</p>{mutation.error && <p className="error">{mutation.error.message}</p>}<footer><button type="button" className="ghost" onClick={onClose}>取消</button><button type="button" className="secondary" disabled={mutation.isPending} onClick={onImport}><Upload size={13}/>导入 / 粘贴</button><button type="button" className="primary" disabled={!startNodeKey || mutation.isPending} onClick={() => mutation.mutate()}>{mutation.isPending ? '创建中…' : '创建草稿'}</button></footer></section></div>;
}

export function StepwiseRecordDialog({ run, onClose, onCreated, onImport }: { run: FlowRun; onClose: () => void; onCreated: (record: FlowRunStepwiseRecord) => void; onImport: () => void }) {
  const snapshot = run.snapshots.find(item => item.id === run.active_snapshot_id) ?? run.snapshots.at(-1);
  const nodes = snapshot?.definition.nodes ?? [];
  const [name, setName] = useState('');
  const [startNodeKey, setStartNodeKey] = useState(nodes[0]?.instance_key ?? '');
  const mutation = useMutation({
    mutationFn: () => api.createStepwiseRecord(run.id, {
      name: name.trim() || undefined,
      start_node_key: startNodeKey,
    }),
    onSuccess: onCreated,
  });
  useEscapeClose(onClose);
  return <div className="modal-backdrop"><section className="modal automatic-record-dialog record-create-dialog" role="dialog" aria-modal="true" aria-label="新增逐步运行记录"><header><h2>新增逐步运行记录</h2><button type="button" className="ghost" aria-label="关闭新增逐步运行记录" onClick={onClose}><X size={16}/></button></header><label>记录名称<input aria-label="逐步运行记录名称" value={name} maxLength={220} autoFocus placeholder={`${run.name} · 批次执行`} onChange={event => setName(event.target.value)}/></label><label>起始节点<LaunchOptionMenu label="逐步运行起始节点" value={startNodeKey} options={nodes.map(node => ({ value: node.instance_key, label: node.alias || node.asset.name }))} disabled={!nodes.length} onChange={setStartNodeKey}/></label><p className="record-git-notice">Git 身份将自动冻结为当前用户身份。</p>{mutation.error && <p className="error">创建失败：{mutation.error.message}</p>}<footer><button type="button" className="ghost" disabled={mutation.isPending} onClick={onClose}>取消</button><button type="button" className="secondary" disabled={mutation.isPending} onClick={onImport}><Upload size={13}/>导入 / 粘贴</button><button type="button" className="primary" disabled={!startNodeKey || mutation.isPending} onClick={() => mutation.mutate()}>{mutation.isPending ? '创建中…' : '创建记录'}</button></footer></section></div>;
}

function CopyRecordDialog({ mode, sourceName, onClose, onCopy, onExport }: { mode: CopyTarget['mode']; sourceName: string; onClose: () => void; onCopy: (name: string) => Promise<void>; onExport?: (target: ExportTarget) => Promise<void> }) {
  const [name, setName] = useState(`${sourceName} · 副本`);
  const [exportFeedback, setExportFeedback] = useState<ExportTarget>();
  const recordLabel = mode === 'STEPWISE' ? '逐步运行记录' : '连续运行记录';
  const mutation = useMutation({ mutationFn: () => onCopy(name.trim()), onSuccess: onClose });
  const exportMutation = useMutation({
    mutationFn: (target: ExportTarget) => onExport!(target),
    onSuccess: (_, target) => setExportFeedback(target),
  });
  useEscapeClose(onClose);
  return <div className="modal-backdrop"><section className="modal automatic-record-dialog" role="dialog" aria-modal="true" aria-label={`拷贝${recordLabel}`}><header><div><span className="eyebrow">COPY RECORD</span><h2>拷贝{recordLabel}</h2><p>请为副本命名。确认后只复制初始配置与人工输入，不包含会话、输出或运行过程。</p></div><button type="button" className="ghost" aria-label={`关闭拷贝${recordLabel}`} onClick={onClose}><X size={17}/></button></header><label>副本名称<input aria-label="副本名称" value={name} maxLength={220} autoFocus onChange={event => setName(event.target.value)} /></label>{mutation.error && <p className="error">拷贝失败：{mutation.error.message}</p>}{exportMutation.error && <p className="error">导出失败：{exportMutation.error.message}</p>}{exportFeedback && <p className="field-hint" role="status">{exportFeedback === 'clipboard' ? '已复制到剪贴板。' : '已开始下载配置文件。'}</p>}<footer><button type="button" className="ghost" disabled={mutation.isPending || exportMutation.isPending} onClick={onClose}>取消</button>{onExport && <><button type="button" className="secondary" disabled={mutation.isPending || exportMutation.isPending} onClick={() => exportMutation.mutate('download')}><Download size={13}/>{exportMutation.isPending && exportMutation.variables === 'download' ? '下载中…' : exportFeedback === 'download' ? '已开始下载' : '下载'}</button><button type="button" className="secondary" disabled={mutation.isPending || exportMutation.isPending} onClick={() => exportMutation.mutate('clipboard')}><Copy size={13}/>{exportMutation.isPending && exportMutation.variables === 'clipboard' ? '复制中…' : exportFeedback === 'clipboard' ? '已复制到剪贴板' : '复制'}</button></>}<button type="button" className="primary" disabled={!name.trim() || mutation.isPending || exportMutation.isPending} onClick={() => mutation.mutate()}>{mutation.isPending ? '拷贝中…' : '确认拷贝'}</button></footer></section></div>;
}

export function RecordConfigImportDialog({ mode, onClose, onImport }: { mode: 'AUTOMATIC' | 'STEPWISE'; onClose: () => void; onImport: (config: RecordConfigDocument) => Promise<void> }) {
  const label = mode === 'AUTOMATIC' ? '连续运行' : '逐步运行';
  const [text, setText] = useState('');
  const [fileName, setFileName] = useState<string>();
  const [fileSize, setFileSize] = useState<number>();
  const [dragging, setDragging] = useState(false);
  const [fileError, setFileError] = useState('');
  const fileInput = useRef<HTMLInputElement>(null);
  const mutation = useMutation({ mutationFn: async () => { let config: unknown; try { config = JSON.parse(text); } catch { throw new Error('配置不是有效的 JSON 文件或 JSON 文本。'); } return onImport(config as RecordConfigDocument); }, onSuccess: onClose });
  const loadFile = (file?: File) => {
    if (!file) return;
    if (!/\.json$/i.test(file.name) && file.type !== 'application/json') {
      setFileError('仅支持导入 JSON 配置文件。');
      return;
    }
    setFileError('');
    setFileName(file.name);
    setFileSize(file.size);
    void file.text().then(setText).catch(() => setFileError('无法读取该配置文件，请重新选择。'));
  };
  const sizeLabel = fileSize === undefined ? '' : fileSize < 1024 ? `${fileSize} B` : `${(fileSize / 1024).toFixed(1)} KB`;
  useEscapeClose(onClose);
  return <div className="modal-backdrop"><section className="modal automatic-record-dialog" role="dialog" aria-modal="true" aria-label={`导入${label}配置`}><header><div><span className="eyebrow">IMPORT RECORD CONFIG</span><h2>导入{label}配置</h2><p>配置将新增到当前 FlowRun，并沿用当前 FlowRun 的环境。不会导入运行环境、会话、产物、文件或执行历史。</p></div><button type="button" className="ghost" aria-label={`关闭导入${label}配置`} onClick={onClose}><X size={17}/></button></header><section className={`automatic-config-upload${dragging ? ' dragging' : ''}${fileName ? ' selected' : ''}`} aria-label="上传 JSON 配置文件" onDragEnter={event => { event.preventDefault(); setDragging(true); }} onDragOver={event => event.preventDefault()} onDragLeave={event => { if (event.currentTarget === event.target) setDragging(false); }} onDrop={event => { event.preventDefault(); setDragging(false); loadFile(event.dataTransfer.files?.[0]); }}><input ref={fileInput} aria-label={`上传${label}配置`} type="file" accept="application/json,.json" onChange={event => loadFile(event.target.files?.[0])}/><span className="automatic-config-upload-icon"><FileText size={20}/></span><span><b>{fileName || '导入 JSON 配置文件'}</b><small>{fileName ? `${sizeLabel} · 已读取，可直接确认导入` : '拖放文件至此处，或选择本地导出的 JSON 文件'}</small></span><button type="button" className="secondary" onClick={() => fileInput.current?.click()}>{fileName ? '重新选择' : '选择文件'}</button></section><label className="automatic-config-paste">或粘贴 JSON<textarea aria-label={`粘贴${label}配置`} value={text} onChange={event => { setText(event.target.value); setFileError(''); }} placeholder={`粘贴导出的${label}配置 JSON`}/></label>{fileError && <p className="error">{fileError}</p>}{mutation.error && <p className="error">导入失败：{mutation.error.message}</p>}<footer><button type="button" className="ghost" disabled={mutation.isPending} onClick={onClose}>取消</button><button type="button" className="primary" disabled={!text.trim() || mutation.isPending} onClick={() => mutation.mutate()}>{mutation.isPending ? '导入中…' : '确认导入'}</button></footer></section></div>;
}

function RecordConfigExportDialog({ mode, count, onClose, onExport }: { mode: 'AUTOMATIC' | 'STEPWISE'; count: number; onClose: () => void; onExport: (target: ExportTarget) => Promise<void> }) {
  const [feedback, setFeedback] = useState<ExportTarget>();
  const mutation = useMutation({ mutationFn: (target: ExportTarget) => onExport(target), onSuccess: (_, target) => setFeedback(target) });
  const label = mode === 'AUTOMATIC' ? '连续运行' : '逐步运行';
  useEscapeClose(onClose);
  return <div className="modal-backdrop"><section className="modal automatic-record-dialog" role="dialog" aria-modal="true" aria-label={`导出${label}配置`}><header><div><span className="eyebrow">EXPORT RECORD CONFIG</span><h2>导出{label}配置</h2><p>将导出 {count} 条{label}记录的初始化配置。不包含环境、会话、产物、文件或执行历史。</p></div><button type="button" className="ghost" aria-label={`关闭导出${label}配置`} onClick={onClose}><X size={17}/></button></header>{mutation.error && <p className="error">导出失败：{mutation.error.message}</p>}{feedback && <p className="field-hint" role="status">{feedback === 'clipboard' ? '已复制到剪贴板。' : '已开始下载配置文件。'}</p>}<footer><button type="button" className="ghost" disabled={mutation.isPending} onClick={onClose}>取消</button><button type="button" className="secondary" disabled={mutation.isPending} onClick={() => mutation.mutate('download')}><Download size={13}/>{mutation.isPending && mutation.variables === 'download' ? '下载中…' : feedback === 'download' ? '已开始下载' : '下载'}</button><button type="button" className="primary" disabled={mutation.isPending} onClick={() => mutation.mutate('clipboard')}><Copy size={13}/>{mutation.isPending && mutation.variables === 'clipboard' ? '复制中…' : feedback === 'clipboard' ? '已复制到剪贴板' : '复制'}</button></footer></section></div>;
}


function stepwiseDraftReady(node?: SnapshotFlowNode, draft?: StepwiseNodeDraft): boolean {
  return Boolean(
    node
    && draft
    && draft.startup_prompt?.trim()
    && !configurationIssues(draft.startup_prompt ?? '', draft.agent_preset ?? { capability_version_ids: [], node_context_enabled: false }, draft.gates).length
    && draft.agent_preset
    && draft.agent_preset.model_provider_id
    && draft.agent_preset.model_name
    && runtimeNodeInputs(node)
      .filter(field => field.required !== false)
      .every(field => draft.input_bindings.some(binding => binding.input_field_key === field.field_key)),
  );
}

function AutomaticRecordEditor({ parent, record, selectedKey, launchAction, onDraft, onSaved }: { parent: FlowRun; record: FlowRunAutomaticRecord; selectedKey?: string; launchAction?: ReactNode; onDraft: (record: FlowRunAutomaticRecord) => void; onSaved: (record: FlowRunAutomaticRecord) => void }) {
  // A continuous record owns its own frozen FlowRun snapshot.  The parent can
  // later sync to a newer definition, which must not alter this draft's plan.
  const snapshot = record.snapshots.find(item => item.id === record.active_snapshot_id) ?? record.snapshots.at(-1);
  const [name, setName] = useState(record.name);
  const [plans, setPlans] = useState(record.node_plans);
  const [inputArtifacts, setInputArtifacts] = useState(record.artifacts);
  const [promptTab, setPromptTab] = useState<PromptConfigurationTab>('inputs');
  const [inputDialogOpen, setInputDialogOpen] = useState(false);
  const [promptDialogOpen, setPromptDialogOpen] = useState(false);
  const [saveFeedback, setSaveFeedback] = useState('');
  // The parent keeps unsaved automatic edits in an overlay, so polling cannot
  // replace them with an older server projection. Mirror that effective record
  // whenever the overlay or a successful save changes it.
  useEffect(() => { setName(record.name); setPlans(record.node_plans); setInputArtifacts(record.artifacts); }, [record.artifacts, record.name, record.node_plans]);
  const editorScope = useRef<string | undefined>(undefined);
  useEffect(() => { const scope = `${record.id}:${selectedKey}`; if (editorScope.current === scope) return; editorScope.current = scope; setPromptTab('inputs'); setInputDialogOpen(false); setPromptDialogOpen(false); setSaveFeedback(''); }, [record.id, selectedKey]);
  const activeKey = selectedKey;
  const node = snapshot?.definition.nodes.find(item => item.instance_key === activeKey);
  const plan = node && activeKey ? plans[activeKey] ?? emptyAutomaticNodePlan(node) : undefined;
  const boundArtifactIds = plan ? [...new Set(Object.values(plan.artifact_ids))] : [];
  const boundArtifacts = useQuery({
    queryKey: ['flow-run-automatic-bound-artifacts', parent.id, record.id, boundArtifactIds],
    queryFn: () => api.automaticRecordArtifacts(parent.id, record.id, 1, undefined, boundArtifactIds),
    enabled: boundArtifactIds.length > 0,
  });
  useEffect(() => {
    if (boundArtifacts.data) setInputArtifacts(current => mergeArtifacts(current, boundArtifacts.data.items));
  }, [boundArtifacts.data]);
  const editable = record.state === 'DRAFT';
  const patch = (value: Partial<AutomaticNodePlan>) => {
    if (!plan || !activeKey) return;
    const nextPlans = { ...plans, [activeKey]: { ...plan, ...value } };
    setPlans(nextPlans);
    onDraft({ ...record, node_plans: nextPlans, artifacts: inputArtifacts });
  };
  const validation = useConfigurationValidation(plan?.startup_prompt ?? '', plan?.agent_preset ?? { capability_version_ids: [], node_context_enabled: false }, plan?.gates ?? []);
  const save = useMutation({
    onError: (error: Error) => validation.onError(error),
    mutationFn: async () => {
      const nodePlans = activeKey && plan ? { ...plans, [activeKey]: plan } : plans;
      const payload = {
        name: name.trim() || record.name,
        start_node_key: record.start_node_key,
        node_plans: nodePlans,
      };
      try {
        return await api.updateAutomaticRecord(parent.id, record.id, {
          expected_row_version: record.row_version,
          ...payload,
        });
      } catch (reason) {
        if (!(reason instanceof ApiError) || reason.code !== 'VERSION_CONFLICT') throw reason;
        const latest = await api.automaticRecord(parent.id, record.id);
        return api.updateAutomaticRecord(parent.id, record.id, {
          expected_row_version: latest.row_version,
          ...payload,
        });
      }
    },
    onMutate: () => setSaveFeedback(''),
    onSuccess: saved => {
      onSaved(saved);
      setPlans(saved.node_plans);
      setSaveFeedback(saved.readiness.ready
        ? '配置已保存，连续运行已就绪。'
        : `配置已保存，仍有 ${saved.readiness.issues.length} 项待补齐：${saved.readiness.issues.map(issue => issue.message).join('；')}`);
    },
  });
  if (!node || !plan) return <aside className="action-panel automatic-record-editor"><div className="action-content automatic-empty">请在流程图中选择一个可配置节点。</div></aside>;
  const feedback = save.error ? configurationErrorIssues(save.error).length ? '' : `保存失败：${save.error.message}` : saveFeedback;
  const history = <NodeExecutionHistory run={record} node={node}/>;
  return <><NodeConfigurationPanel issues={validation.issues} focusVersion={validation.focusVersion} className="automatic-record-editor" title={node.alias || node.asset.name} subtitle={`${record.name} · ${editable ? '连续运行草稿配置' : '连续运行配置（只读）'}`} mode="PROMPT" fixedModeLabel="连续运行" onModeChange={() => undefined} chatEnabled={false} compactToolbar promptTab={promptTab} onPromptTabChange={setPromptTab} feedback={feedback && <div className={`automatic-save-feedback-banner ${save.error ? 'error' : 'success'}`} role={save.error ? 'alert' : 'status'}><b>{save.error ? '保存失败' : '已保存'}</b><span>{feedback}</span></div>} headerActions={<>{editable && <button className="primary node-run-button" disabled={save.isPending} onClick={() => { if (validation.validate()) save.mutate(); }}>{save.isPending ? '保存中…' : '保存'}</button>}{launchAction}</>} promptContent={<><ConfigurationField field="inputs"><InputSummary fields={node.asset.inputs} bindings={plan.artifact_ids} artifacts={inputArtifacts} inputUrls={plan.input_urls} onEdit={editable ? () => setInputDialogOpen(true) : undefined}/></ConfigurationField>{boundArtifacts.isLoading && <p className="field-hint">正在读取已绑定输入…</p>}{boundArtifacts.isError && <p className="error">读取已绑定输入失败：{boundArtifacts.error.message}</p>}<ConfigurationField field="prompt"><StartupPromptSummary prompt={plan.startup_prompt} freezeHint="连续运行启动时会随记录冻结。" editable={editable} onEdit={() => setPromptDialogOpen(true)}/></ConfigurationField><ConfigurationField field="context"><NodeContextPresetEditor preset={plan.agent_preset} nodeContext={node.asset.executor?.context_prompt ?? ''} onChange={agent_preset => patch({ agent_preset })} editable={editable}/></ConfigurationField></>} agentContent={editable ? <AgentPresetEditor preset={plan.agent_preset} onChange={agent_preset => patch({ agent_preset })}/> : <section className="attempt-side-section"><h4>首会话 Agent 配置</h4><p>{plan.agent_preset.model_name || '未选择模型'} · {plan.agent_preset.capability_version_ids.length} 项能力</p></section>} gateContent={editable ? <ConfigurationField field="gates"><GateDraftEditor gates={plan.gates} onChange={gates => patch({ gates })}/></ConfigurationField> : <GateList evaluations={[]} policies={plan.gates}/>} historyContent={history} chatContent={history}/>{inputDialogOpen && <NodeInputDialog run={{ ...record, artifacts: inputArtifacts }} node={node} initialBindings={plan.artifact_ids} initialUrls={plan.input_urls} onClose={() => setInputDialogOpen(false)} onSubmit={({ bindings: artifact_ids, artifacts }) => {
    const nextArtifacts = mergeArtifacts(inputArtifacts, artifacts);
    const input_urls = Object.fromEntries(Object.entries(plan.input_urls).filter(([fieldKey]) => !artifact_ids[fieldKey]));
    const nextPlans = { ...plans, [node.instance_key]: { ...plan, artifact_ids, input_urls } };
    setPlans(nextPlans);
    setInputArtifacts(nextArtifacts);
    onDraft({ ...record, node_plans: nextPlans, artifacts: nextArtifacts });
    setInputDialogOpen(false);
  }}/>} {promptDialogOpen && <StartupPromptDialog prompt={plan.startup_prompt} label={`自动启动提示词 ${activeKey}`} onChange={startup_prompt => patch({ startup_prompt })} onClose={() => setPromptDialogOpen(false)}/>}</>;
}

function AutomaticLegacyPlanRecoveryPanel({ parentRunId, record, onRecovered }: { parentRunId: string; record: FlowRunAutomaticRecord; onRecovered: (record: FlowRunAutomaticRecord) => void }) {
  const dialog = useProductDialog();
  const block = record.automatic_block;
  const gateLocations = block?.gates.map(gate => `节点 ${gate.node_key} 的第 ${gate.position + 1} 条门禁`) ?? [];
  const mutation = useMutation({
    mutationFn: () => api.upgradeAutomaticRecordLegacyPlan(parentRunId, record.id, record.row_version),
    onSuccess: onRecovered,
  });
  return <aside className="action-panel"><div className="action-content automatic-empty"><span className="eyebrow">CONTINUOUS RUN BLOCKED</span><h3>连续运行计划需要升级</h3><p>{gateLocations.length ? `${gateLocations.join('、')}来自旧版本，缺少稳定标识；平台尚未创建任何节点执行。` : '旧版本门禁缺少稳定标识；平台尚未创建任何节点执行。'}</p><p className="field-hint">升级只会为这条未执行的历史计划补齐门禁标识，并重新提交原有连续运行启动任务，不会改写已存在的会话、产物或执行记录。</p>{mutation.error && <p className="error">升级失败：{mutation.error.message}</p>}<button className="primary" disabled={mutation.isPending} onClick={() => void dialog.confirm({ title: '升级计划并重新启动？', message: '系统将补齐旧计划缺失的门禁标识，并重新提交连续运行启动任务。该操作仅适用于尚未创建节点执行的历史阻断记录。', confirmLabel: '升级并重新启动' }).then(confirmed => { if (confirmed) mutation.mutate(); })}>{mutation.isPending ? '升级并启动中…' : '升级计划并重新启动'}</button></div></aside>;
}

export function WorkbenchPage({ location }: { location?: FlowRunLocation }) {
  const dialog = useProductDialog();
  const qc = useQueryClient();
  const selection = useWorkbenchStore();
  // Each retained record owns its execution selection; another tab must not
  // overwrite it via the shell's transient navigation store.
  const [executionSelection, setExecutionSelection] = useState(() => ({ nodeRunId: selection.selectedNodeRunId, attemptId: selection.selectedAttemptId }));
  const selectedNodeRunId = executionSelection.nodeRunId;
  const selectedAttemptId = executionSelection.attemptId;
  const selectExecution = useCallback((nodeRunId?: string, attemptId?: string) => {
    setExecutionSelection(current => current.nodeRunId === nodeRunId && current.attemptId === attemptId ? current : { nodeRunId, attemptId });
    useWorkbenchStore.setState({ selectedNodeRunId: nodeRunId, selectedAttemptId: attemptId });
  }, []);
  const selectAttempt = useCallback((attemptId: string) => {
    setExecutionSelection(current => ({ ...current, attemptId }));
    useWorkbenchStore.setState({ selectedAttemptId: attemptId });
  }, []);
  const selectedRunId = location?.runId ?? selection.selectedRunId;
  const selectedWorkbenchMode = location?.mode ?? selection.selectedWorkbenchMode;
  const selectedAutomaticRecordId = location?.recordId ? (location.mode === 'AUTOMATIC' ? location.recordId : undefined) : selection.selectedAutomaticRecordId;
  const selectedStepwiseRecordId = location?.recordId ? (location.mode === 'MANUAL' ? location.recordId : undefined) : selection.selectedStepwiseRecordId;
  const [selectedNodeKey, setSelectedNodeKey] = useState<string>();
  const [mode, setMode] = useState<WorkbenchMode>(selectedWorkbenchMode ?? 'MANUAL');
  const [recordListFilter, setRecordListFilter] = useState<RecordListFilter>('ALL');
  const [newRecordMode, setNewRecordMode] = useState<WorkbenchMode>();
  const automaticEntrySelection = useRef<string | undefined>(undefined);
  const [selectedAutomaticId, setSelectedAutomaticId] = useState<string | undefined>(selectedAutomaticRecordId);
  const [selectedStepwiseId, setSelectedStepwiseId] = useState<string | undefined>(selectedStepwiseRecordId);
  const stepwiseEntrySelection = useRef({ runId: selectedRunId, recordId: selectedStepwiseRecordId });
  const initializedRunId = useRef<string | undefined | null>(null);
  const [stepwiseSelectedIds, setStepwiseSelectedIds] = useState<Set<string>>(new Set());
  const [runtimePortDialog, setRuntimePortDialog] = useState<{ nodeKey: string; direction: RuntimePortDirection }>();
  const [automaticSelectedIds, setAutomaticSelectedIds] = useState<Set<string>>(new Set());
  // Delete APIs return after durable cancellation/cleanup has been queued. A
  // worker performs physical deletion later, so keep accepted deletes out of
  // this local projection while polling may still receive their old rows.
  const [pendingManualDeletionIds, setPendingManualDeletionIds] = useState<Set<string>>(new Set());
  const [pendingStepwiseDeletionIds, setPendingStepwiseDeletionIds] = useState<Set<string>>(new Set());
  const [pendingAutomaticDeletionIds, setPendingAutomaticDeletionIds] = useState<Set<string>>(new Set());
  const [nodeConfigurationDrafts, setNodeConfigurationDrafts] = useState<Record<string, NodeConsoleDraft>>({});
  const [automaticDrafts, setAutomaticDrafts] = useState<Record<string, FlowRunAutomaticRecord>>({});
  const [automaticDialogOpen, setAutomaticDialogOpen] = useState(false);
  const [stepwiseDialogOpen, setStepwiseDialogOpen] = useState(false);
  const [automaticImportDialogOpen, setAutomaticImportDialogOpen] = useState(false);
  const [stepwiseImportDialogOpen, setStepwiseImportDialogOpen] = useState(false);

  const [automaticExportRecordIds, setAutomaticExportRecordIds] = useState<string[]>();
  const [stepwiseExportRecordIds, setStepwiseExportRecordIds] = useState<string[]>();
  const [copyTarget, setCopyTarget] = useState<CopyTarget>();

  const [automaticBusyId, setAutomaticBusyId] = useState<string>();
  const [manualBusyId, setManualBusyId] = useState<string>();
  const query = useQuery({ queryKey: ['flow-run', selectedRunId], queryFn: () => api.flowRun(selectedRunId!), enabled: Boolean(selectedRunId), refetchInterval: 5000 });

  const flowId = query.data?.flow_definition_id;
  const flow = useQuery({ queryKey: ['flow', flowId], queryFn: () => api.flow(flowId!), enabled: Boolean(flowId), refetchInterval: 5000 });
  const automatic = useQuery({ queryKey: ['flow-run-automatic-records', selectedRunId], queryFn: () => api.automaticRecordSummaries(selectedRunId!), enabled: Boolean(selectedRunId), refetchInterval: selectedAutomaticId ? false : 5000 });
  const automaticDetail = useQuery({ queryKey: ['flow-run-automatic-record', selectedRunId, selectedAutomaticId], queryFn: () => api.automaticRecord(selectedRunId!, selectedAutomaticId!), enabled: Boolean(selectedRunId && selectedAutomaticId), refetchInterval: 5000 });
  const stepwise = useQuery({ queryKey: ['flow-run-stepwise-records', selectedRunId], queryFn: () => api.stepwiseRecords(selectedRunId!), enabled: Boolean(selectedRunId), refetchInterval: selectedStepwiseId ? false : 5000 });
  const stepwiseDetail = useQuery({ queryKey: ['flow-run-stepwise-record', selectedRunId, selectedStepwiseId], queryFn: () => api.stepwiseRecord(selectedRunId!, selectedStepwiseId!), enabled: Boolean(selectedRunId && selectedStepwiseId && selectedStepwiseId !== selectedRunId), refetchInterval: 5000 });
  const stepwiseTemplateReadiness = useQuery({ queryKey: ['stepwise-template-readiness', selectedStepwiseId], queryFn: () => api.stepwiseTemplateReadiness(selectedStepwiseId!), enabled: Boolean(selectedStepwiseId && selectedStepwiseId !== selectedRunId), refetchInterval: selectedStepwiseId ? 5000 : false });
  // The stepwise rail endpoint already returns the complete frozen execution

  // record. Reuse it as the immediate detail projection while the independently
  // polled detail request is in flight, just as continuous execution resolves
  // its current node from the selected record rather than from request timing.
  const selectedStepwiseProjection = selectedStepwiseId
    ? stepwiseDetail.data ?? stepwise.data?.find(record => record.id === selectedStepwiseId)
    : undefined;
  const refresh = useCallback(() => {
    if (selectedRunId) {
      void qc.invalidateQueries({ queryKey: ['flow-run', selectedRunId] });
      void qc.invalidateQueries({ queryKey: ['flow-run-stepwise-records', selectedRunId] });
      if (selectedStepwiseId) void qc.invalidateQueries({ queryKey: ['flow-run-stepwise-record', selectedRunId, selectedStepwiseId] });
    }
    if (flowId) void qc.invalidateQueries({ queryKey: ['flow', flowId] });
    void qc.invalidateQueries({ queryKey: ['runs'] });
  }, [flowId, qc, selectedRunId, selectedStepwiseId]);
  useEffect(() => {
    if (initializedRunId.current === selectedRunId) return;
    initializedRunId.current = selectedRunId;
    automaticEntrySelection.current = undefined;
    setSelectedNodeKey(undefined);
    // The directory supplies a one-shot record selection before this mount.
    // Preserve it while resetting the previous Run's local editing state.
    const restored = useWorkbenchStore.getState();
    if (stepwiseEntrySelection.current.runId !== selectedRunId) {
      stepwiseEntrySelection.current = { runId: selectedRunId, recordId: restored.selectedRunId === selectedRunId ? restored.selectedStepwiseRecordId : undefined };
    }
    setSelectedStepwiseId(stepwiseEntrySelection.current.recordId);
    setStepwiseDialogOpen(false);
    setNodeConfigurationDrafts({});
    setAutomaticDrafts({});
    setStepwiseSelectedIds(new Set());
    setAutomaticSelectedIds(new Set());
    setPendingManualDeletionIds(new Set());
    setPendingStepwiseDeletionIds(new Set());
    setPendingAutomaticDeletionIds(new Set());
  }, [selectedRunId]);
  useEffect(() => selectedRunId ? subscribeToRun(selectedRunId, refresh) : undefined, [selectedRunId, refresh]);
  useEffect(() => {
    const run = query.data;
    if (!run) return;
    // Automatic records own their node runs. Their IDs must not be looked up
    // in the parent FlowRun while restoring a session return target.
    if ((mode === 'AUTOMATIC' && selectedAutomaticId) || (mode === 'MANUAL' && selectedStepwiseId)) return;
    const selectedNode = run.node_runs.find(item => item.id === selectedNodeRunId);
    if (selectedNodeRunId && !selectedNode) {
      selectExecution();
      return;
    }
    // Direct-launch is no longer an entry mode; historical direct sessions
    // stay reachable from the Agent workspace and are not restored here.
    if (selectedNode && isDirectNodeRun(selectedNode)) {
      selectExecution();
      return;
    }
    if (selectedNode) {
      if (mode !== 'MANUAL') setMode('MANUAL');
      setSelectedNodeKey(selectedNode.flow_node_snapshot_key);
    }
    if (selectedNode && !selectedAttemptId) {
      const latestAttempt = selectedNode.attempts.at(-1);
      if (latestAttempt) selectAttempt(latestAttempt.id);
      return;
    }
  }, [mode, query.data, selectAttempt, selectExecution, selectedAttemptId, selectedAutomaticId, selectedNodeRunId, selectedStepwiseId]);
  useEffect(() => {
    const legacyRun = query.data;
    if (
      mode !== 'MANUAL'
      || selectedStepwiseId !== legacyRun?.id
      || selectedNodeRunId
      || !legacyRun
    ) return;
    const current = activeFlowNodeRun(legacyRun.node_runs.filter(item => !isDirectNodeRun(item)));
    if (!current || attemptState(current) !== 'ACCEPTED') return;
    const snapshot = legacyRun.snapshots.find(item => item.id === legacyRun.active_snapshot_id)
      ?? legacyRun.snapshots.at(-1);
    const successorKeys = [...new Set((snapshot?.definition.edges ?? [])
      .filter(edge => edge.source_instance_key === current.flow_node_snapshot_key)
      .map(edge => edge.target_instance_key))];
    const missing = successorKeys.filter(key => !legacyRun.node_runs.some(item => item.flow_node_snapshot_key === key && item.state !== 'CANCELLED'));
    if (missing.length === 1) setSelectedNodeKey(missing[0]);
  }, [mode, query.data, selectedNodeRunId, selectedStepwiseId]);
  useEffect(() => {
    const record = automaticDetail.data;
    if (!record || !selectedAutomaticId) return;
    if (record.state === 'DRAFT') {
      const entry = `${selectedRunId}:${selectedAutomaticId}`;
      if (automaticEntrySelection.current !== entry) {
        automaticEntrySelection.current = entry;
        setSelectedNodeKey(current => current ?? record.start_node_key);
      }
      return;
    }
    // A history return may name an exact NodeRun. Otherwise the detail always
    // opens at the final durable flow position, including failed and completed
    // nodes. NodeRun state is an outcome, not the current-position pointer.
    const restored = record.node_runs.find(item => item.id === selectedNodeRunId)
      ?? activeFlowNodeRun(record.node_runs);
    if (restored) {
      setAutomaticSelectedIds(current => current.size ? current : new Set([selectedAutomaticId]));
      setSelectedNodeKey(restored.flow_node_snapshot_key);
      if (restored.id !== selectedNodeRunId || !selectedAttemptId) {
        selectExecution(restored.id, restored.attempts.at(-1)?.id);
      }
    }
  }, [automaticDetail.data, selectExecution, selectedAttemptId, selectedAutomaticId, selectedNodeRunId, selectedRunId]);
  useEffect(() => {
    const record = selectedStepwiseProjection;
    if (!record || !selectedStepwiseId) return;
    setStepwiseSelectedIds(current => current.size ? current : new Set([selectedStepwiseId]));
    const explicitNodeRun = record.node_runs.find(item => item.id === selectedNodeRunId);
    const reachedDraftKey = pendingStepwiseDraftKey(record);
    if (!explicitNodeRun && reachedDraftKey) {
      if (!selectedNodeKey) setSelectedNodeKey(reachedDraftKey);
      return;
    }
    const restored = explicitNodeRun ?? activeFlowNodeRun(record.node_runs);
    if (restored) {
      // A user may intentionally move from an accepted history node to an
      // uncreated successor to configure it.  There is no NodeRun ID to
      // restore for that successor, so preserve the explicit graph choice
      // instead of repeatedly snapping back to the last durable node.
      const pendingSuccessorSelected = Boolean(
        selectedNodeKey
        && selectedNodeKey !== restored.flow_node_snapshot_key
        && !record.node_runs.some(item => item.flow_node_snapshot_key === selectedNodeKey),
      );
      if (pendingSuccessorSelected) return;
      setSelectedNodeKey(restored.flow_node_snapshot_key);
      if (isUnconfiguredStepRecord(restored)) {
        // A reached successor is an input/configuration work item, not an
        // Attempt detail. Preserve the graph selection but leave its Attempt
        // unselected so the NodeConsole can collect configuration before the
        // explicit start action becomes available.
        selectExecution();
      } else if (restored.id !== selectedNodeRunId || !selectedAttemptId) {
        selectExecution(restored.id, restored.attempts.at(-1)?.id);
      }
    } else if (!selectedNodeKey) {
      setSelectedNodeKey(initialFlowNodeKey(record));
      selectExecution();
    }
  }, [selectedAttemptId, selectedNodeKey, selectedNodeRunId, selectedStepwiseId, selectedStepwiseProjection, selectExecution]);
  useEffect(() => {
    // The mode and automatic-record ID are a one-shot browser-history restore
    // hint. Workbench owns the live selection after it mounts, so do not let
    // this transient context affect a later Run opened from the list.
    const hint = useWorkbenchStore.getState();
    if (hint.selectedWorkbenchMode || hint.selectedAutomaticRecordId || hint.selectedStepwiseRecordId) {
      useWorkbenchStore.setState({
        selectedWorkbenchMode: undefined,
        selectedAutomaticRecordId: undefined,
        selectedStepwiseRecordId: undefined,
      });
    }
  }, [selectedAutomaticRecordId, selectedStepwiseRecordId, selectedWorkbenchMode]);
  useEffect(() => {
    const recordId = mode === 'AUTOMATIC' ? selectedAutomaticId : selectedStepwiseId;
    if (!selectedRunId || !recordId) return;
    const path = withDeploymentBase(flowRunPath({ runId: selectedRunId, mode, recordId }));
    if (window.location.pathname === path) return;
    const selection = useWorkbenchStore.getState();
    const state = { talosFlowRun: {
      runId: selectedRunId, mode,
      automaticRecordId: mode === 'AUTOMATIC' ? recordId : undefined,
      stepwiseRecordId: mode === 'MANUAL' ? recordId : undefined,
      nodeRunId: selection.selectedNodeRunId, attemptId: selection.selectedAttemptId,
    } };
    // Upgrade legacy parent-only links in place. A record selected from within
    // an existing record is a new history entry and a separate temporary tab.
    if (parseFlowRunPath(withoutDeploymentBase(window.location.pathname))?.recordId) window.history.pushState(state, '', path);
    else window.history.replaceState(state, '', path);
    window.dispatchEvent(new PopStateEvent('popstate', { state }));
  }, [mode, selectedAutomaticId, selectedRunId, selectedStepwiseId]);
  const [launchSlot, setLaunchSlot] = useState<HTMLElement | null>(null);
  const returnToRuns = () => {
    const source = window.history.state?.talosReturn as { path?: unknown; view?: unknown } | undefined;
    if (typeof source?.path === 'string' && source.path.startsWith('/') && source.view === 'cases') {
      const state = { talosReturn: source };
      useWorkbenchStore.setState({ view: 'cases', selectedRunId: undefined, selectedNodeRunId: undefined, selectedAttemptId: undefined });
      window.history.pushState(state, '', withDeploymentBase(source.path));
      window.dispatchEvent(new PopStateEvent('popstate', { state }));
      return;
    }
    const directory = useWorkbenchStore.getState().runDirectory;
    if (!directory.selectedRunId && query.data) useWorkbenchStore.getState().updateRunDirectory({ selectedFlowId: query.data.flow_definition_id, selectedRunId: query.data.id, expandedFlowIds: [...new Set([...directory.expandedFlowIds, query.data.flow_definition_id])] });
    useWorkbenchStore.setState({ view: 'runs', selectedRunId: undefined, selectedNodeRunId: undefined, selectedAttemptId: undefined });
    window.history.pushState({}, '', withDeploymentBase('/'));
    window.dispatchEvent(new PopStateEvent('popstate'));
  };
  if (!selectedRunId) return <div className="empty workbench-fallback"><b>未选择运行</b><button className="secondary" onClick={returnToRuns}><ArrowLeft size={14}/>返回运行列表</button></div>;
  const parentRun = query.data;
  if (query.isError) return <div className="empty workbench-fallback"><b>运行详情加载失败</b><span>{query.error.message}</span><button className="secondary" onClick={returnToRuns}><ArrowLeft size={14}/>返回运行列表</button></div>;
  if (!parentRun) return <div className="empty workbench-fallback"><span>加载运行状态…</span><button className="secondary" onClick={returnToRuns}><ArrowLeft size={14}/>返回运行列表</button></div>;
  // Older FlowRuns stored their stepwise NodeRuns directly on the parent.
  // Keep them readable as one legacy record while new records use the
  // dedicated child FlowRun resource. This is a display compatibility path,
  // not a new source of execution state.
  const parentStepNodes = parentRun.node_runs.filter(item => !isDirectNodeRun(item));
  const legacyStepwiseRecord = parentStepNodes.length ? {
    ...parentRun,
    name: `${parentRun.name} · 历史逐步运行`,
    parent_flow_run_id: parentRun.id,
    start_node_key: parentStepNodes[0]?.flow_node_snapshot_key,
  } satisfies FlowRunStepwiseRecord : undefined;
  const manualRecords = [
    ...(legacyStepwiseRecord ? [legacyStepwiseRecord] : []),
    ...(stepwise.data ?? []),
  ].filter(record => !pendingStepwiseDeletionIds.has(record.id));
  const legacyStepwise = selectedStepwiseId === parentRun.id;
  const selectedStepwise = selectedStepwiseId
    ? legacyStepwise ? parentRun : selectedStepwiseProjection
    : undefined;
  const requiresStepwiseRecord = mode === 'MANUAL' && !selectedStepwise && !stepwise.isError;
  const run = mode === 'MANUAL' && selectedStepwise ? selectedStepwise : parentRun;
  const updateCurrentRun = (updater: (current: FlowRun) => FlowRun) => {
    if (mode === 'MANUAL' && selectedStepwise && !legacyStepwise) {
      qc.setQueryData<FlowRunStepwiseRecord>(['flow-run-stepwise-record', parentRun.id, selectedStepwise.id], current => current ? updater(current) as FlowRunStepwiseRecord : current);
      return;
    }
    qc.setQueryData<FlowRun>(['flow-run', selectedRunId], current => current ? updater(current) : current);
  };
  const snapshot = run.snapshots.find(item => item.id === run.active_snapshot_id) ?? run.snapshots.at(-1);
  const visibleNodeRuns = run.node_runs.filter(item => !pendingManualDeletionIds.has(item.id));
  const stepRecords = visibleNodeRuns.filter(item => !isDirectNodeRun(item));
  const nodeRecords = stepRecords;
  const categorizedRun = { ...run, node_runs: nodeRecords };
  const selectedNode = snapshot?.definition.nodes.find(item => item.instance_key === selectedNodeKey);
  const nodeRun = run.node_runs.find(item => item.id === selectedNodeRunId);
  const attempt = nodeRun?.attempts.find(item => item.id === selectedAttemptId) ?? nodeRun?.attempts.at(-1);
  const pendingConfigurationNodeRun = mode === 'MANUAL' && selectedNodeKey
    ? nodeRecords.find(item => item.flow_node_snapshot_key === selectedNodeKey && isUnconfiguredStepRecord(item))
    : undefined;
  const selectedStepwiseRecord = mode === 'MANUAL' && selectedStepwise && selectedStepwise.parent_flow_run_id
    ? selectedStepwise as FlowRunStepwiseRecord
    : undefined;
  const saveRuntimePorts = async (
    nodePorts: Record<string, { inputs: IOField[]; outputs: IOField[] }>,
    mappings: StepwiseRuntimePortMapping[],
  ) => {
    if (!selectedStepwiseRecord || !snapshot) return;
    const updated = await api.saveStepwiseRuntimePorts(selectedStepwiseRecord.id, {
      expected_active_snapshot_version: snapshot.version,
      node_ports: nodePorts,
      port_mappings: mappings,
    });
    updateCurrentRun(() => updated);
    void stepwiseDetail.refetch();
  };
  const saveRuntimePort = async (node: SnapshotFlowNode, direction: RuntimePortDirection, field: IOField) => {
    const ports = {
      inputs: node.runtime_port_overrides?.inputs ?? [],
      outputs: node.runtime_port_overrides?.outputs ?? [],
    };
    const key = direction === 'INPUT' ? 'inputs' : 'outputs';
    await saveRuntimePorts({ [node.instance_key]: { ...ports, [key]: [...ports[key], field] } }, []);
  };
  const connectRuntimePorts = (connection: Connection) => {
    if (!snapshot || !connection.source || !connection.target || !connection.sourceHandle?.startsWith('output:') || !connection.targetHandle?.startsWith('input:')) return;
    const source = snapshot.definition.nodes.find(node => node.instance_key === connection.source);
    const target = snapshot.definition.nodes.find(node => node.instance_key === connection.target);
    const sourceOutputKey = connection.sourceHandle.slice('output:'.length);
    const targetInputKey = connection.targetHandle.slice('input:'.length);
    const output = source && runtimeNodeOutputs(source).find(field => field.field_key === sourceOutputKey);
    const input = target && runtimeNodeInputs(target).find(field => field.field_key === targetInputKey);
    if (!source || !target || !output?.runtime_port || !input?.runtime_port || output.data_type !== input.data_type) return;
    const existing = snapshot.definition.port_mappings.filter(mapping => mapping.runtime_port).map(mapping => ({ source_instance_key: mapping.source_instance_key, source_output_key: mapping.source_output_key, target_instance_key: mapping.target_instance_key, target_input_key: mapping.target_input_key }));
    if (existing.some(mapping => mapping.target_instance_key === target.instance_key && mapping.target_input_key === targetInputKey)) return;
    void saveRuntimePorts({
      [source.instance_key]: { inputs: source.runtime_port_overrides?.inputs ?? [], outputs: source.runtime_port_overrides?.outputs ?? [] },
      [target.instance_key]: { inputs: target.runtime_port_overrides?.inputs ?? [], outputs: target.runtime_port_overrides?.outputs ?? [] },
    }, [...existing, { source_instance_key: source.instance_key, source_output_key: sourceOutputKey, target_instance_key: target.instance_key, target_input_key: targetInputKey }]);
  };
  const savedStepwiseDraft = mode === 'MANUAL' && selectedStepwiseRecord && selectedNodeKey
    ? selectedStepwiseRecord.stepwise_node_drafts?.[selectedNodeKey]
    : undefined;
  const activeRerunSourceId = activeRerunSource(
    savedStepwiseDraft?.rerun_source_node_run_id,
    selectedNodeKey ? nodeRecords.filter(item => item.flow_node_snapshot_key === selectedNodeKey) : [],
  );
  const selectedStepwiseDraft = savedStepwiseDraft
    ?? (mode === 'MANUAL' && selectedStepwiseRecord && selectedNodeKey
      ? { row_version: 1, startup_mode: 'PROMPT' as const, gates: [], input_bindings: [] }
      : undefined);
  const inheritedTransitionBindings = (() => {
    if (pendingConfigurationNodeRun || !snapshot || !selectedNodeKey) return undefined;
    // Resolve inherited inputs from this record's durable accepted path, not
    // from rail selection state. The canvas, detail panel, and auto-filled
    // inputs then remain scoped to the same stepwise execution record.
    const bindings = snapshot.definition.port_mappings.flatMap(mapping => {
      if (mapping.target_instance_key !== selectedNodeKey) return [];
      const source = [...nodeRecords].reverse().find(item =>
        item.flow_node_snapshot_key === mapping.source_instance_key
        && attemptState(item) === 'ACCEPTED',
      );
      if (!source) return [];
      const artifact = source.attempts.at(-1)?.artifacts.find(item => item.field_key === mapping.source_output_key)
        ?? run.artifacts.find(item => item.producer_attempt_id === source.accepted_attempt_id && item.field_key === mapping.source_output_key);
      return artifact ? [[mapping.target_input_key, artifact.id] as const] : [];
    });
    return bindings.length ? Object.fromEntries(bindings) : undefined;
  })();
  const automaticSummaries = (automatic.data ?? []).filter(record => !pendingAutomaticDeletionIds.has(record.id));
  const selectedAutomatic = selectedAutomaticId
    ? automaticDrafts[selectedAutomaticId] ?? automaticDetail.data
    : undefined;
  // The rail endpoint is deliberately compact while the detail endpoint
  // carries the selected execution state. Do not let their independent poll
  // responses briefly show contradictory states for the same selected record.
  const automaticRecords: FlowRunAutomaticRecordSummary[] = selectedAutomatic
    ? automaticSummaries.map(record => record.id === selectedAutomatic.id ? {
      ...record,
      state: selectedAutomatic.state as FlowRunAutomaticRecordSummary['state'],
      row_version: selectedAutomatic.row_version,
      finished_at: selectedAutomatic.finished_at,
      progress: { ...record.progress, ...selectedAutomatic.progress },
    } : record)
    : automaticSummaries;
  const activeAutomaticNodeRun = selectedAutomatic?.state === 'DRAFT'
    ? undefined
    : activeFlowNodeRun(selectedAutomatic?.node_runs ?? []);
  const selectedAutomaticNodeRun = selectedAutomatic?.state === 'DRAFT' ? undefined : selectedAutomatic?.node_runs.find(
    item => item.id === selectedNodeRunId,
  ) ?? [...(selectedAutomatic?.node_runs ?? [])].reverse().find(
    item => item.flow_node_snapshot_key === selectedNodeKey,
  ) ?? (!selectedNodeRunId ? activeAutomaticNodeRun : undefined);
  const selectedAutomaticAttempt = selectedAutomaticNodeRun?.attempts.find(item => item.id === selectedAttemptId)
    ?? selectedAutomaticNodeRun?.attempts.at(-1);
  const selectedExecutionRecord = mode === 'AUTOMATIC'
    ? selectedAutomatic
    : mode === 'MANUAL'
      ? selectedStepwise
      : undefined;
  const activeExecutionNodeRun = mode === 'AUTOMATIC'
    ? activeAutomaticNodeRun
    : mode === 'MANUAL'
      ? activeFlowNodeRun(nodeRecords)
      : undefined;
  const activeStepwiseDraftKey = mode === 'MANUAL' && selectedStepwiseRecord ? pendingStepwiseDraftKey(selectedStepwiseRecord) : undefined;
  const selectedStepwiseNodeRun = mode === 'MANUAL'
    ? selectedRecordNodeRun(selectedStepwise, selectedNodeRunId, selectedNodeKey)
    : undefined;
  const selectedExecutionNodeRun = mode === 'AUTOMATIC'
    ? selectedAutomaticNodeRun
    : selectedStepwiseNodeRun;
  const selectedExecutionAttempt = mode === 'AUTOMATIC'
    ? selectedAutomaticAttempt
    : selectedStepwiseNodeRun && !isUnconfiguredStepRecord(selectedStepwiseNodeRun)
      ? selectedStepwiseNodeRun.attempts.find(item => item.id === selectedAttemptId) ?? selectedStepwiseNodeRun.attempts.at(-1)
      : undefined;
  const selectedExecutionSessionReturn = mode === 'AUTOMATIC' && selectedAutomatic
    ? { runId: parentRun.id, mode: 'AUTOMATIC' as const, automaticRecordId: selectedAutomatic.id }
    : mode === 'MANUAL' && selectedStepwise
      ? { runId: parentRun.id, mode: 'MANUAL' as const, stepwiseRecordId: selectedStepwise.id }
      : undefined;
  const nodeConfigurationDraftKey = selectedNodeKey
    ? `${mode}:${mode === 'MANUAL' ? selectedStepwiseId ?? parentRun.id : parentRun.id}:${selectedNodeKey}`
    : undefined;
  const retainNodeConfigurationDraft = (key: string, draft: NodeConsoleDraft) => setNodeConfigurationDrafts(current => ({ ...current, [key]: draft }));
  const discardNodeConfigurationDraft = (key?: string) => {
    if (!key) return;
    setNodeConfigurationDrafts(current => {
      const next = { ...current };
      delete next[key];
      return next;
    });
  };
  const clearNodeSelection = () => {
    setSelectedNodeKey(undefined);
    selectExecution();
  };
  const clearSelection = () => {
    setSelectedNodeKey(undefined);
    setSelectedAutomaticId(undefined);
    setSelectedStepwiseId(undefined);
    setStepwiseSelectedIds(new Set());
    setAutomaticSelectedIds(new Set());
    selectExecution();
  };
  const navigate = (result: unknown, kind: string) => {
    if (kind === 'delete') {
      qc.removeQueries({ queryKey: ['flow-run', selectedRunId] });
      void qc.invalidateQueries({ queryKey: ['runs'] });
      useWorkbenchStore.setState({ view: 'runs', selectedRunId: undefined, selectedNodeRunId: undefined, selectedAttemptId: undefined });
      window.history.pushState({}, '', withDeploymentBase('/'));
      window.dispatchEvent(new PopStateEvent('popstate'));
      return;
    }
    if (kind === 'reject' && result && typeof result === 'object' && 'id' in result && nodeRun) {
      const nextAttempt = result as NodeAttempt;
      updateCurrentRun(current => ({ ...current, node_runs: current.node_runs.map(item => item.id === nodeRun.id ? { ...item, attempts: [...item.attempts.map(existing => existing.id === attempt?.id ? { ...existing, state: 'REJECTED' as const } : existing), nextAttempt] } : item) }));
      selectExecution(nodeRun.id, nextAttempt.id);
    }
    if (kind === 'cancel' && result && typeof result === 'object' && 'node_run_id' in result) {
      const cancelled = result as NodeAttempt;
      updateCurrentRun(current => ({
        ...current,
        state: 'ACTIVE',
        completion_mode: null,
        finished_at: null,
        node_runs: current.node_runs.map(item => item.id === cancelled.node_run_id ? {
          ...item,
          state: 'CANCELLED',
          attempts: item.attempts.map(existing => existing.id === cancelled.id ? cancelled : existing),
        } : item),
      }));
      clearSelection();
    }
    if ((kind === 'complete' || kind === 'cancel') && result && typeof result === 'object' && 'node_runs' in result) {
      updateCurrentRun(() => result as FlowRun);
    }
    if (kind === 'sync' && result && typeof result === 'object' && 'node_runs' in result) {
      updateCurrentRun(() => result as FlowRun);
    }
    if ((kind === 'accept' || kind === 'accept-gate-risk') && result && typeof result === 'object' && 'node_runs' in result) {
      const updated = result as FlowRun;
      updateCurrentRun(() => updated);
      const acceptedSnapshot = updated.snapshots.find(item => item.id === nodeRun?.attempts.at(-1)?.snapshot_id)
        ?? updated.snapshots.find(item => item.id === updated.active_snapshot_id)
        ?? updated.snapshots.at(-1);
      const successorKeys = new Set((acceptedSnapshot?.definition.edges ?? [])
        .filter(edge => edge.source_instance_key === nodeRun?.flow_node_snapshot_key)
        .map(edge => edge.target_instance_key));
      const next = [...updated.node_runs].reverse().find(item => item.state === 'ACTIVE' && successorKeys.has(item.flow_node_snapshot_key))
        ?? [...updated.node_runs].reverse().find(item => item.state === 'ACTIVE')
        ?? updated.node_runs.at(-1);
      const nextDraftKey = mode === 'MANUAL'
        ? [...successorKeys].find(key => Boolean((updated as FlowRunStepwiseRecord).stepwise_node_drafts?.[key]))
        : undefined;
      if (nextDraftKey) {
        setSelectedNodeKey(nextDraftKey);
        selectExecution();
      } else if (next) {
        setSelectedNodeKey(next.flow_node_snapshot_key);
        if (mode === 'MANUAL' && isUnconfiguredStepRecord(next)) {
          selectExecution();
        } else {
          selectExecution(next.id, next.attempts.at(-1)?.id);
        }
      }
    }
    if (kind === 'activate' && result && typeof result === 'object' && 'attempts' in result) {
      const created = result as NodeRun;
      updateCurrentRun(current => ({
        ...current,
        node_runs: current.node_runs.some(item => item.id === created.id)
          ? current.node_runs.map(item => item.id === created.id ? created : item)
          : [...current.node_runs, created],
        progress: { ...current.progress, active: current.node_runs.some(item => item.id === created.id) ? current.progress.active : current.progress.active + 1 },
      }));
      selectExecution(created.id, created.attempts.at(-1)?.id);
    }
  };
  const automaticNeutralView = mode === 'AUTOMATIC' && !selectedAutomatic;
  const graphRun = selectedExecutionRecord ?? run;
  const selectedExecutionSnapshotId = selectedExecutionAttempt?.snapshot_id ?? attempt?.snapshot_id;
  const graphSnapshotId = selectedExecutionSnapshotId;
  const graphReachableKeys = mode === 'AUTOMATIC' && selectedAutomatic
    ? selectedAutomatic.reachable_node_keys
    : reachableNodeKeys(graphRun, undefined, graphSnapshotId);
  // A new manual run still begins from the graph. Once an execution is selected,
  // however, clicking a never-run node must not discard that selection.
  const graphSelectableKeys = mode === 'AUTOMATIC'
    ? selectedAutomatic
      ? selectedAutomatic.state === 'DRAFT'
        ? unlockedAutomaticNodeKeys(graphRun, selectedAutomatic)
        : new Set(selectedAutomatic.node_runs.map(item => item.flow_node_snapshot_key))
      : new Set<string>()
    : graphReachableKeys;
  const configuredAutomaticPlanKeys = mode === 'AUTOMATIC' && selectedAutomatic?.state === 'DRAFT'
    ? readyAutomaticPlanKeys(selectedAutomatic) : new Set<string>();
  const missingAutomaticPlanKeys = mode === 'AUTOMATIC' && selectedAutomatic?.state === 'DRAFT'
    ? selectedAutomatic.readiness.issues.map(issue => issue.node_key) : [];
  const graphSelectedKey = selectedNodeKey ?? activeExecutionNodeRun?.flow_node_snapshot_key ?? nodeRun?.flow_node_snapshot_key;
  // A step run is one FlowRun that pauses at each node. Its graph remains
  // scoped to the selected record's full persisted path, exactly as a
  // continuous record does. Direct launches are independent single-node
  // sessions, so only they remain scoped to one NodeRun.
  const directExecutionRun = undefined;
  const showExecutionState = mode === 'MANUAL'
    ? Boolean(selectedExecutionRecord)
    : Boolean(selectedAutomatic && selectedAutomatic.state !== 'DRAFT');
  const neutralGraphHelp = mode === 'MANUAL'
    ? '未选择逐步运行记录，当前显示中性流程定义；点击节点可保存一条新配置。'
    : selectedAutomatic?.state === 'DRAFT'
      ? '当前显示连续运行草稿配置；启动后将按持久节点执行事实更新状态。'
      : selectedAutomatic
        ? '当前显示该连续运行记录的持久执行状态；灰色节点尚未激活。'
      : '未选择连续运行记录，当前显示中性流程定义；请点击左侧“新增”。';

  const recordSummary = mode === 'AUTOMATIC'
    ? (selectedAutomatic?.name ?? automaticRecords.find(record => record.id === selectedAutomaticId)?.name
      ? { name: selectedAutomatic?.name ?? automaticRecords.find(record => record.id === selectedAutomaticId)?.name ?? '', label: '当前连续运行记录', state: selectedAutomatic?.state ?? automaticRecords.find(record => record.id === selectedAutomaticId)?.state }
      : undefined)
    : mode === 'MANUAL' && selectedStepwise
      ? { name: selectedStepwise.name, label: '当前逐步运行记录', state: selectedStepwise.state }
      : nodeRun
      ? { name: nodeRunName(run, nodeRun), label: '当前逐步运行记录', state: attemptStateLabel(nodeRun) }
      : undefined;
  const recordGitIdentity = (mode === 'AUTOMATIC' ? selectedAutomatic : selectedStepwise)?.git_identity;
  const activeRecord = mode === 'AUTOMATIC' ? selectedAutomatic : selectedStepwise;
  const selectedRecordType = mode === 'AUTOMATIC' ? '连续运行' : '逐步运行';
  const activeRecordStartNodeKey = mode === 'AUTOMATIC'
    ? selectedAutomatic?.start_node_key
    : selectedStepwiseRecord?.start_node_key;

  const reactivatePredecessorForRerun = (key: string) => {
    if (mode !== 'MANUAL' || !selectedStepwiseRecord) return;
    const existingRerun = selectedStepwiseRecord.stepwise_node_drafts?.[key];
    if (existingRerun?.rerun_source_node_run_id) {
      setManualBusyId(existingRerun.rerun_source_node_run_id);
      void api.cancelStepwiseNodeRerunEdit(selectedStepwiseRecord.id, key).then(updated => {
        qc.setQueryData(['flow-run-stepwise-record', parentRun.id, selectedStepwiseRecord.id], updated);
        setSelectedNodeKey(key);
        selectExecution(existingRerun.rerun_source_node_run_id ?? undefined);
      }).catch(reason => window.alert(reason instanceof Error ? reason.message : '无法取消节点重跑编辑。')).finally(() => {
        setManualBusyId(undefined);
        void stepwiseDetail.refetch();
      });
      return;
    }
    const source = [...nodeRecords].reverse().find(item =>
      item.flow_node_snapshot_key === key && item.state === 'ACCEPTED',
    );
    if (!source) return;
    const successors = (snapshot?.definition.edges ?? [])
      .filter(edge => edge.source_instance_key === key)
      .map(edge => edge.target_instance_key);
    const hasOnlyUnstartedSuccessors = successors.length > 0 && successors.every(successorKey =>
      Boolean(selectedStepwiseRecord.stepwise_node_drafts?.[successorKey])
      && !nodeRecords.some(item => item.flow_node_snapshot_key === successorKey),
    );
    if (!hasOnlyUnstartedSuccessors) return;
    setManualBusyId(source.id);
    void api.reactivateStepwiseNodeForRerun(selectedStepwiseRecord.id, key, source.id).then(draft => {
      qc.setQueryData<FlowRunStepwiseRecord>(['flow-run-stepwise-record', parentRun.id, selectedStepwiseRecord.id], current => current ? {
        ...current,
        stepwise_node_drafts: { ...(current.stepwise_node_drafts ?? {}), [key]: draft },
      } : current);
      setSelectedNodeKey(key);
      selectExecution();
    }).catch(reason => {
      window.alert(reason instanceof Error ? reason.message : '无法重新激活该节点。');
    }).finally(() => {
      setManualBusyId(undefined);
      void stepwiseDetail.refetch();
    });
  };
  const selectGraphNode = (key: string) => {
    if (mode === 'AUTOMATIC' && selectedAutomatic) {
      setSelectedNodeKey(key);
      const selected = [...selectedAutomatic.node_runs]
        .reverse()
        .find(item => item.flow_node_snapshot_key === key);
      if (selected) selectExecution(selected.id, selected.attempts.at(-1)?.id);
      else selectExecution();
      return;
    }
    if (mode === 'MANUAL' && requiresStepwiseRecord) return;
    if (mode !== 'AUTOMATIC') {
      const latest = [...nodeRecords].reverse().find(item => item.flow_node_snapshot_key === key && item.state !== 'CANCELLED');
      if (latest) {
        setSelectedNodeKey(key);
        if (mode === 'MANUAL' && isUnconfiguredStepRecord(latest)) {
          selectExecution();
        } else {
          selectExecution(latest.id, latest.attempts.at(-1)?.id);
        }
        return;
      }
      if (mode === 'MANUAL' && !latest && nodeRun && attemptState(nodeRun) === 'ACCEPTED') {
        // N1 remains the selected history source so its mapped outputs stay
        // available, while the canvas selection moves to the never-run N2
        // configuration surface. Do not turn N2 into an Attempt until its
        // configuration has been saved and explicitly started.
        setSelectedNodeKey(key);
        selectExecution();
        return;
      }
      // Preserve an existing execution selection when an unrelated, never-run
      // node is clicked. With no selection, retain the initial graph-to-console
      // flow used to create the first execution.
      if ((nodeRun || selectedNodeRunId) && !(mode === 'MANUAL' && selectedStepwiseRecord)) return;
    }
    setSelectedNodeKey(key);
    selectExecution();
  };
  const selectAutomaticHistory = (id: string, modifiers: SelectionModifiers) => {
    const isOnlySelected = automaticSelectedIds.size === 1 && automaticSelectedIds.has(id);
    if (!modifiers.extend && !modifiers.range && selectedAutomaticId === id && isOnlySelected) {
      clearSelection();
      return;
    }
    const record = automaticRecords.find(item => item.id === id);
    if (!record) return;
    if (modifiers.range && selectedAutomaticId) {
      setAutomaticSelectedIds(new Set(rangeIds(automaticRecords, selectedAutomaticId, id)));
    } else if (modifiers.extend) {
      setAutomaticSelectedIds(current => {
        const next = new Set(current);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
      });
    } else {
      setAutomaticSelectedIds(new Set([id]));
    }
    setSelectedAutomaticId(id);
    // The rail only has a summary. Node execution history is loaded by the
    // detail query after selection, so only drafts can select a node here.
    setSelectedNodeKey(record.state === 'DRAFT' ? record.plan.start_node_key : undefined);
    if (record.state !== 'DRAFT') {
      // Detail data is loaded after the rail summary. Clear a prior manual or
      // automatic selection so the detail effect can select this record's own
      // final flow position.
      selectExecution();
    }
  };
  const retainAutomaticDraft = (record: FlowRunAutomaticRecord) => setAutomaticDrafts(current => ({ ...current, [record.id]: record }));
  const replaceAutomatic = (record: FlowRunAutomaticRecord) => {
    setAutomaticDrafts(current => {
      const next = { ...current };
      delete next[record.id];
      return next;
    });
    qc.setQueryData(['flow-run-automatic-record', run.id, record.id], record);
    void qc.invalidateQueries({ queryKey: ['flow-run-automatic-records', run.id] });
  };
  const selectedStepwiseRecords = manualRecords.filter(item => stepwiseSelectedIds.has(item.id));
  const selectedAutomaticRecords = automaticRecords.filter(item => automaticSelectedIds.has(item.id));
  const canCopyStepwiseRecord = selectedStepwiseRecords.length === 1
    && Boolean(selectedStepwiseRecords[0].start_node_key)
    && (
      selectedStepwiseRecords[0].node_runs.length === 0
      || selectedStepwiseRecords[0].node_runs.some(
        nodeRun => nodeRun.flow_node_snapshot_key === selectedStepwiseRecords[0].start_node_key,
      )
    );
  const exportAutomaticRecords = async (recordIds: string[], target: ExportTarget) => {
    setAutomaticBusyId('config-export');
    try {
      const config = await api.exportAutomaticRecordConfigs(run.id, recordIds);
      if (target === 'download') downloadConfigDocument(config);
      else await copyConfigDocument(config);
    } finally { setAutomaticBusyId(undefined); }
  };
  const importAutomaticRecords = async (config: AutomaticRecordConfigDocument) => {
    const imported = await api.importAutomaticRecordConfigs(run.id, config);
    for (const record of imported) qc.setQueryData(['flow-run-automatic-record', run.id, record.id], record);
    void qc.invalidateQueries({ queryKey: ['flow-run-automatic-records', run.id] });
    const first = imported[0];
    if (first) {
      setAutomaticSelectedIds(new Set([first.id]));
      setSelectedAutomaticId(first.id);
      setSelectedNodeKey(first.start_node_key);
    }
  };
  const selectStepwiseRecord = (
    recordId: string,
    modifiers: SelectionModifiers = { extend: false, range: false },
    recordProjection?: FlowRunStepwiseRecord,
  ) => {
    const isOnlySelected = stepwiseSelectedIds.size === 1 && stepwiseSelectedIds.has(recordId);
    if (!modifiers.extend && !modifiers.range && selectedStepwiseId === recordId && isOnlySelected) {
      clearSelection();
      return;
    }
    if (modifiers.range && selectedStepwiseId) {
      setStepwiseSelectedIds(new Set(rangeIds(manualRecords, selectedStepwiseId, recordId)));
    } else if (modifiers.extend) {
      setStepwiseSelectedIds(current => {
        const next = new Set(current);
        if (next.has(recordId)) next.delete(recordId);
        else next.add(recordId);
        return next;
      });
    } else {
      setStepwiseSelectedIds(new Set([recordId]));
    }
    setSelectedStepwiseId(recordId);
    const record = recordProjection ?? manualRecords.find(item => item.id === recordId);
    const current = record ? activeFlowNodeRun(record.node_runs) : undefined;
    const reachedDraftKey = record ? pendingStepwiseDraftKey(record) : undefined;
    if (reachedDraftKey) {
      setSelectedNodeKey(reachedDraftKey);
      selectExecution();
    } else if (current && !isUnconfiguredStepRecord(current)) {
      setSelectedNodeKey(current.flow_node_snapshot_key);
      selectExecution(current.id, current.attempts.at(-1)?.id);
    } else {
      setSelectedNodeKey(current?.flow_node_snapshot_key ?? (record ? initialFlowNodeKey(record) : undefined));
      selectExecution();
    }
  };
  const selectCreatedStepwiseRecord = (record: FlowRunStepwiseRecord) => {
    qc.setQueryData<FlowRunStepwiseRecord[]>(['flow-run-stepwise-records', parentRun.id], current => [record, ...(current ?? [])]);
    qc.setQueryData(['flow-run-stepwise-record', parentRun.id, record.id], record);
    selectStepwiseRecord(record.id, undefined, record);
  };
  const exportStepwiseRecords = async (recordIds: string[], target: ExportTarget) => {
    setManualBusyId('config-export');
    try {
      const config = await api.exportStepwiseRecordConfigs(parentRun.id, recordIds);
      if (target === 'download') downloadConfigDocument(config);
      else await copyConfigDocument(config);
    } finally { setManualBusyId(undefined); }
  };
  const importStepwiseRecords = async (config: RecordConfigDocument) => {
    if (config.format !== 'talos.stepwise-record-config' && config.format !== 'flowweave.stepwise-record-config') {
      throw new Error('这不是逐步运行配置文件。');
    }
    const imported = await api.importStepwiseRecordConfigs(parentRun.id, config);
    for (const record of imported) {
      qc.setQueryData(['flow-run-stepwise-record', parentRun.id, record.id], record);
    }
    void qc.invalidateQueries({ queryKey: ['flow-run-stepwise-records', parentRun.id] });
    const first = imported[0];
    if (first) selectCreatedStepwiseRecord(first);
  };
  const deleteStepwiseRecord = () => {
    const recordIds = selectedStepwiseRecords.map(record => record.id);
    if (!recordIds.length || recordIds.includes(parentRun.id)) return;
    const count = recordIds.length;
    void dialog.confirm({
      title: count === 1 ? '删除逐步运行记录？' : `删除 ${count} 条逐步运行记录？`,
      message: count === 1
        ? '后台会先取消仍在运行的节点，再永久删除该记录的 OpenHands 会话、记录工作区、产物和执行历史；共享 FlowRun Runtime 不受影响。'
        : `后台会逐条取消仍在运行的节点，再永久删除这 ${count} 条记录的 OpenHands 会话、记录工作区、产物和执行历史；共享 FlowRun Runtime 不受影响。`,
      confirmLabel: '删除',
      tone: 'danger',
    }).then(async confirmed => {
      if (!confirmed) return;
      setManualBusyId('bulk-delete');
      setPendingStepwiseDeletionIds(current => new Set([...current, ...recordIds]));
      const results = await Promise.allSettled(recordIds.map(recordId => api.deleteStepwiseRecord(parentRun.id, recordId)));
      const deletedIds = recordIds.filter((_, index) => results[index].status === 'fulfilled');
      const failedIds = recordIds.filter((_, index) => results[index].status === 'rejected');
      if (deletedIds.length) {
        qc.setQueryData<FlowRunStepwiseRecord[]>(['flow-run-stepwise-records', parentRun.id], current =>
          current?.filter(record => !deletedIds.includes(record.id)) ?? [],
        );
        for (const recordId of deletedIds) qc.removeQueries({ queryKey: ['flow-run-stepwise-record', parentRun.id, recordId] });
      }
      if (failedIds.length) setPendingStepwiseDeletionIds(current => {
        const next = new Set(current);
        failedIds.forEach(recordId => next.delete(recordId));
        return next;
      });
      clearSelection();
      if (failedIds.length) {
        const firstFailure = results.find(result => result.status === 'rejected');
        void dialog.confirm({
          title: '删除逐步运行记录失败',
          message: firstFailure?.status === 'rejected' && firstFailure.reason instanceof Error
            ? firstFailure.reason.message
            : '部分删除请求未被平台接受，请稍后重试。',
          confirmLabel: '我知道了',
          cancelLabel: '关闭',
        });
      }
      setManualBusyId(undefined);
    });
  };
  const startStepwiseNode = (record: NodeRun) => {
    const latest = record.attempts.at(-1);
    if (!latest || latest.state !== 'WAITING_START_CONFIRMATION' || !selectedStepwise) return;
    setManualBusyId(record.id);
    void api.confirmStart(latest.id, latest.state_version, { startup_mode: 'PROMPT', prompt: latest.startup_prompt ?? undefined }).then(started => {
      qc.setQueryData<FlowRunStepwiseRecord>(['flow-run-stepwise-record', parentRun.id, selectedStepwise.id], current => current ? {
        ...current,
        state: 'ACTIVE',
        node_runs: current.node_runs.map(item => item.id === record.id ? {
          ...item, attempts: item.attempts.map(candidate => candidate.id === started.id ? started : candidate),
        } : item),
      } : current);
      openNodeSession(selectedStepwise.id, record.id, started.id, started.binding_id ?? undefined, { runId: parentRun.id, mode: 'MANUAL', stepwiseRecordId: selectedStepwise.id });
    }).catch(reason => {
      window.alert(reason instanceof Error ? reason.message : '启动节点失败，请稍后重试。');
    }).finally(() => {
      setManualBusyId(undefined);
      void stepwiseDetail.refetch();
      void qc.invalidateQueries({ queryKey: ['flow-run-stepwise-records', parentRun.id] });
    });
  };
  const startStepwiseDraft = (nodeKey: string, draft: StepwiseNodeDraft) => {
    if (!selectedStepwise) return;
    setManualBusyId(nodeKey);
    void api.startStepwiseNodeDraft(selectedStepwise.id, nodeKey, draft.row_version).then(started => {
      openNodeSession(selectedStepwise.id, started.node_run_id, started.id, started.binding_id ?? undefined, { runId: parentRun.id, mode: 'MANUAL', stepwiseRecordId: selectedStepwise.id });
    }).catch(reason => {
      window.alert(reason instanceof Error ? reason.message : '启动节点失败，请先保存最新配置后重试。');
    }).finally(() => {
      setManualBusyId(undefined);
      void stepwiseDetail.refetch();
      void qc.invalidateQueries({ queryKey: ['flow-run-stepwise-records', parentRun.id] });
    });
  };
  const refreshExecutionRecord = () => {
    if (mode === 'AUTOMATIC') {
      void automaticDetail.refetch();
      void automatic.refetch();
      return;
    }
    void stepwiseDetail.refetch();
  };
  const templateReadinessPanel = mode === 'MANUAL' && selectedStepwiseRecord && !selectedNodeKey && stepwiseTemplateReadiness.data
    ? <aside className="action-panel"><div className="action-content"><div className="panel-heading"><div><span className="eyebrow">CASE TEMPLATE</span><h3>{stepwiseTemplateReadiness.data.ready ? '可作为 Case 逐步模板' : '逐步模板尚未完整配置'}</h3><p>Case 会复制全部节点草稿；请为从起点可达的每个节点保存配置。</p></div></div><ul className="case-template-readiness">{stepwiseTemplateReadiness.data.nodes.map(node => <li className={node.status.toLowerCase()} key={node.node_key}><b>{node.node_name}</b><small>{node.status === 'READY' ? `已配置 · ${node.gate_count} 个 Gate${node.mapped_input_fields.length ? ` · 映射输入：${node.mapped_input_fields.join('、')}` : ''}` : node.status === 'MISSING_DRAFT' ? '尚未保存节点草稿' : [!node.has_prompt ? '缺少 Prompt' : '', !node.has_agent ? '缺少 Agent' : '', node.missing_fields.length ? `缺少输入：${node.missing_fields.join('、')}` : ''].filter(Boolean).join(' · ')}</small></li>)}</ul></div></aside>
    : undefined;
  const stepwiseDraftDirty = Boolean(savedStepwiseDraft && nodeConfigurationDraftKey && nodeConfigurationDrafts[nodeConfigurationDraftKey] && (() => {
    const draft = nodeConfigurationDrafts[nodeConfigurationDraftKey];
    const savedBindings = Object.fromEntries(savedStepwiseDraft.input_bindings.map(item => [item.input_field_key, item.artifact_version_id]));
    const canonical = (value: unknown): string => JSON.stringify(value, (_key, item) => item && typeof item === 'object' && !Array.isArray(item) ? Object.fromEntries(Object.keys(item).sort().map(key => [key, item[key]])) : item);
    return canonical([draft.prompt, writableAgentPreset(draft.agentPreset), writableGates(draft.gates), draft.bindings]) !== canonical([savedStepwiseDraft.startup_prompt, writableAgentPreset(savedStepwiseDraft.agent_preset ?? { capability_version_ids: [], node_context_enabled: false }), writableGates(savedStepwiseDraft.gates), savedBindings]);
  })());
  const canStartSelectedStepwise = Boolean(selectedStepwise && selectedNodeKey && parentRun.runtime_write_available && parentRun.environment_version_id && !['COMPLETED', 'CANCELLED'].includes(selectedStepwise.state)
    && (!selectedExecutionNodeRun || isUnconfiguredStepRecord(selectedExecutionNodeRun) || activeRerunSourceId || selectedExecutionAttempt?.state === 'WAITING_START_CONFIRMATION') && !stepwiseDraftDirty && (selectedNodeKey === initialFlowNodeKey(selectedStepwise) || (snapshot?.definition.edges ?? []).filter(edge => edge.target_instance_key === selectedNodeKey).every(edge => {
      const latest = [...selectedStepwise.node_runs].reverse().find(item => item.flow_node_snapshot_key === edge.source_instance_key);
      return latest && attemptState(latest) === 'ACCEPTED';
    })));
  const stepwiseLaunch = mode === 'MANUAL' && selectedStepwise
    ? selectedExecutionNodeRun && selectedExecutionAttempt?.state === 'WAITING_START_CONFIRMATION'
      ? { recordId: selectedStepwise.id, ready: true, busy: manualBusyId === selectedExecutionNodeRun.id, onStart: () => startStepwiseNode(selectedExecutionNodeRun) }
      : selectedNode && selectedNodeKey && savedStepwiseDraft && stepwiseDraftReady(selectedNode, savedStepwiseDraft)
        ? { recordId: selectedStepwise.id, ready: true, busy: manualBusyId === selectedNodeKey, rerun: Boolean(activeRerunSourceId), onStart: () => startStepwiseDraft(selectedNodeKey, savedStepwiseDraft) }
        : undefined
    : undefined;
  const recordLaunchControl = mode === 'AUTOMATIC' && selectedAutomatic?.state === 'DRAFT'
    ? <button type="button" className="primary" aria-label={`启动连续运行 ${selectedAutomatic.name}`} disabled={Boolean(automaticBusyId) || !selectedAutomatic.readiness.ready || !parentRun.runtime_write_available || Boolean(automaticDrafts[selectedAutomatic.id])} title={!selectedAutomatic.readiness.ready ? '请先补齐并保存所有节点配置' : undefined} onClick={() => { setAutomaticBusyId(selectedAutomatic.id); void api.startAutomaticRecord(parentRun.id, selectedAutomatic.id, selectedAutomatic.row_version).then(replaceAutomatic).catch(reason => window.alert(reason instanceof Error ? reason.message : '启动连续运行失败')).finally(() => setAutomaticBusyId(undefined)); }}><Play size={13}/>{automaticBusyId ? '启动中…' : '启动'}</button>
    : mode === 'MANUAL' && selectedNode && selectedStepwise && !['COMPLETED', 'CANCELLED'].includes(selectedStepwise.state)
      ? <button type="button" className="primary" aria-label={stepwiseLaunch?.rerun ? '重跑逐步节点' : '启动逐步节点'} disabled={!stepwiseLaunch?.ready || !canStartSelectedStepwise || Boolean(manualBusyId)} title={!canStartSelectedStepwise || !stepwiseLaunch?.ready ? '请先保存完整配置，并等待前驱节点完成及运行环境就绪' : undefined} onClick={stepwiseLaunch?.onStart}><Play size={13}/>{stepwiseLaunch?.busy ? '启动中…' : stepwiseLaunch?.rerun ? '重跑' : '启动'}</button>
      : undefined;
  const executionDetailPanel = !(
    mode === 'MANUAL'
    && activeRerunSourceId
    && selectedNodeKey === selectedExecutionNodeRun?.flow_node_snapshot_key
  ) && selectedExecutionRecord && selectedExecutionNodeRun && selectedExecutionAttempt
    ? <AttemptPanel
        run={selectedExecutionRecord}
        nodeRun={selectedExecutionNodeRun}
        attempt={selectedExecutionAttempt}
        refresh={refreshExecutionRecord}
        navigate={mode === 'AUTOMATIC' ? refreshExecutionRecord : navigate}
        sessionReturnContext={selectedExecutionSessionReturn}
        automaticArtifactScope={mode === 'AUTOMATIC' ? { parentRunId: parentRun.id, recordId: selectedExecutionRecord.id } : undefined}
        headerAction={undefined}
      />
    : undefined;
  const nodeConfigurationPanel = selectedNode
    ? <NodeConsole run={categorizedRun} node={selectedNode} startupMode="PROMPT" headerActions={undefined} stepwiseDraft={mode === 'MANUAL' ? selectedStepwiseDraft : undefined} initialBindings={inheritedTransitionBindings} localDraft={nodeConfigurationDraftKey ? nodeConfigurationDrafts[nodeConfigurationDraftKey] : undefined} refresh={() => { void stepwiseDetail.refetch(); }} onActivated={created => { discardNodeConfigurationDraft(nodeConfigurationDraftKey); setSelectedNodeKey(undefined); navigate(created, 'activate'); }} onDraftSaved={draft => { discardNodeConfigurationDraft(nodeConfigurationDraftKey); if (!selectedStepwise || !selectedNodeKey) return; qc.setQueryData<FlowRunStepwiseRecord>(['flow-run-stepwise-record', parentRun.id, selectedStepwise.id], current => current ? { ...current, stepwise_node_drafts: { ...(current.stepwise_node_drafts ?? {}), [selectedNodeKey]: draft } } : current); }} onDraftChange={draft => { if (nodeConfigurationDraftKey) retainNodeConfigurationDraft(nodeConfigurationDraftKey, draft); }} onSelectExecution={item => { setSelectedNodeKey(item.flow_node_snapshot_key); selectExecution(item.id, item.attempts.at(-1)?.id); }}/>
    : undefined;
  const stepwiseRecordPanel = executionDetailPanel
    ?? nodeConfigurationPanel
    ?? (stepwiseDetail.isError
      ? <aside className="action-panel"><div className="action-content error">逐步运行详情加载失败：{stepwiseDetail.error.message}</div></aside>
      : selectedStepwise
        ? <aside className="action-panel"><div className="action-content automatic-empty">该记录尚未到达节点，请在流程图中选择起始节点进行配置。</div></aside>
        : <aside className="action-panel"><div className="action-content automatic-empty">加载逐步运行详情…</div></aside>);
  const rail = <RunRail
    mode={mode}
    listFilter={recordListFilter}
    manualRecords={manualRecords}
    automaticRecords={automaticRecords}
    selected={mode !== 'AUTOMATIC' ? nodeRun?.id : undefined}
    selectedStepwiseId={selectedStepwiseId}
    canCopyManualRecord={canCopyStepwiseRecord}
    canDeleteManualRecords={Boolean(selectedStepwiseRecords.length) && !selectedStepwiseRecords.some(record => record.id === parentRun.id)}
    stepwiseSelectedIds={stepwiseSelectedIds}
    automaticSelectedIds={automaticSelectedIds}
    manualBusyId={manualBusyId}
    selectedAutomaticId={selectedAutomaticId}
    automaticBusyId={automaticBusyId}
    stepwiseLaunch={stepwiseLaunch}
    onListFilterChange={setRecordListFilter}
    onCreateRecord={() => setNewRecordMode(mode)}
    onSelectManualRecord={(id, modifiers) => { setMode('MANUAL'); selectStepwiseRecord(id, modifiers); }}
    onCreateManualRecord={() => setStepwiseDialogOpen(true)}
    onCopyManual={() => {
      if (selectedStepwiseRecords.length === 1) {
        setCopyTarget({ mode: 'STEPWISE', record: selectedStepwiseRecords[0] });
      }
    }}
    onExportManual={() => {
      if (selectedStepwiseRecords.length > 1) setStepwiseExportRecordIds(selectedStepwiseRecords.map(record => record.id));
    }}
    onDeleteManualRecord={deleteStepwiseRecord}
    onSelectAutomatic={id => { setMode('AUTOMATIC'); selectAutomaticHistory(id, { extend: false, range: false }); }}
    onClearSelection={clearSelection}
    onDeleteAutomatic={() => {
      const recordIds = selectedAutomaticRecords.map(record => record.id);
      if (!recordIds.length) return;
      const count = recordIds.length;
      void dialog.confirm({
        title: count === 1 ? '删除连续运行记录？' : `删除 ${count} 条连续运行记录？`,
        message: count === 1
          ? '后台会先取消仍在运行的节点，再永久删除该记录的 OpenHands 会话、记录工作区、产物和执行历史。'
          : `后台会逐条取消仍在运行的节点，再永久删除这 ${count} 条记录的 OpenHands 会话、记录工作区、产物和执行历史。`,
        confirmLabel: '删除',
        tone: 'danger',
      }).then(async confirmed => {
        if (!confirmed) return;
        setAutomaticBusyId('bulk-delete');
        setPendingAutomaticDeletionIds(current => new Set([...current, ...recordIds]));
        const results = await Promise.allSettled(recordIds.map(recordId => api.deleteAutomaticRecord(parentRun.id, recordId)));
        const deletedIds = recordIds.filter((_, index) => results[index].status === 'fulfilled');
        const failedIds = recordIds.filter((_, index) => results[index].status === 'rejected');
        if (deletedIds.length) {
          qc.setQueryData<FlowRunAutomaticRecordSummary[]>(['flow-run-automatic-records', parentRun.id], current =>
            current?.filter(record => !deletedIds.includes(record.id)) ?? [],
          );
          for (const recordId of deletedIds) qc.removeQueries({ queryKey: ['flow-run-automatic-record', parentRun.id, recordId] });
          setAutomaticDrafts(current => {
            const next = { ...current };
            deletedIds.forEach(recordId => delete next[recordId]);
            return next;
          });
        }
        if (failedIds.length) setPendingAutomaticDeletionIds(current => {
          const next = new Set(current);
          failedIds.forEach(recordId => next.delete(recordId));
          return next;
        });
        clearSelection();
        if (failedIds.length) {
          const firstFailure = results.find(result => result.status === 'rejected');
          void dialog.confirm({
            title: '删除连续运行记录失败',
            message: firstFailure?.status === 'rejected' && firstFailure.reason instanceof Error
              ? firstFailure.reason.message
              : '部分删除请求未被平台接受，请稍后重试。',
            confirmLabel: '我知道了',
            cancelLabel: '关闭',
          });
        }
        setAutomaticBusyId(undefined);
      });
    }}
    onCopyAutomatic={() => { if (selectedAutomatic) setCopyTarget({ mode: 'AUTOMATIC', record: selectedAutomatic }); }}
    onExportAutomatic={() => { if (selectedAutomaticRecords.length) setAutomaticExportRecordIds(selectedAutomaticRecords.map(record => record.id)); }}
    onStartAutomatic={record => { setAutomaticBusyId(record.id); void api.startAutomaticRecord(parentRun.id, record.id, record.row_version).then(replaceAutomatic).finally(() => setAutomaticBusyId(undefined)); }}
  />;
  const selectionPanel = mode === 'AUTOMATIC' && selectedAutomaticId ? selectedAutomatic ? selectedAutomatic.state === 'DRAFT' ? <AutomaticRecordEditor key={selectedAutomatic.id} parent={parentRun} record={selectedAutomatic} selectedKey={selectedNodeKey} launchAction={undefined} onDraft={retainAutomaticDraft} onSaved={replaceAutomatic}/> : selectedAutomatic.automatic_block?.code === 'AUTOMATIC_PLAN_GATE_ID_MISSING' ? <AutomaticLegacyPlanRecoveryPanel parentRunId={parentRun.id} record={selectedAutomatic} onRecovered={updated => { replaceAutomatic(updated); void automaticDetail.refetch(); void automatic.refetch(); }}/> : executionDetailPanel ?? <aside className="action-panel"><div className="action-content automatic-empty">该节点尚未激活。连续调度到达后会在这里显示执行、门禁和人工处理入口。</div></aside> : automaticDetail.isError ? <aside className="action-panel"><div className="action-content error">连续运行详情加载失败：{automaticDetail.error.message}</div></aside> : <aside className="action-panel"><div className="action-content automatic-empty">加载连续运行详情…</div></aside> : mode === 'MANUAL' ? (templateReadinessPanel ?? stepwiseRecordPanel) : executionDetailPanel ?? (nodeRun && attempt ? <AttemptPanel run={categorizedRun} nodeRun={nodeRun} attempt={attempt} refresh={() => { void stepwiseDetail.refetch(); }} navigate={navigate} sessionReturnContext={{ runId: parentRun.id, mode }} /> : selectedNode ? <NodeConsole run={categorizedRun} node={selectedNode} startupMode="CHAT" initialBindings={inheritedTransitionBindings} localDraft={nodeConfigurationDraftKey ? nodeConfigurationDrafts[nodeConfigurationDraftKey] : undefined} refresh={() => { void stepwiseDetail.refetch(); }} onActivated={created => { discardNodeConfigurationDraft(nodeConfigurationDraftKey); setSelectedNodeKey(undefined); navigate(created, 'activate'); }} onDraftChange={draft => { if (nodeConfigurationDraftKey) retainNodeConfigurationDraft(nodeConfigurationDraftKey, draft); }} onSelectExecution={item => { setSelectedNodeKey(item.flow_node_snapshot_key); selectExecution(item.id, item.attempts.at(-1)?.id); }}/> : null);
  void rail;

  return <>
    <header className="flow-run-workbench-header run-detail-header"><div className="run-detail-side"><button className="back" onClick={returnToRuns} aria-label="返回运行记录"><ArrowLeft size={14}/>返回</button><div className="run-detail-launch" ref={setLaunchSlot}>{launchSlot && recordLaunchControl ? createPortal(recordLaunchControl, launchSlot) : null}</div>{activeRecord && <><span className="run-detail-kind">{selectedRecordType}</span><span className="run-detail-state">{recordSummary?.state ? FLOW_STATE_LABELS[recordSummary.state] ?? recordSummary.state : '等待执行'}</span></>}</div><div className="run-workbench-record-summary"><h1 title={activeRecord?.name ?? parentRun.name}>{activeRecord?.name ?? parentRun.name}</h1></div></header>
    <section className="workbench-page flow-run-record-workspace" onClick={event => { if (!isFlowInternalClick(event.target)) clearNodeSelection(); }}>
      <main className="run-main run-record-main">
        {activeRecord ? <><div className="run-record-info-strip"><span><b>起点</b>{activeRecordStartNodeKey ?? '—'}</span>{recordGitIdentity && <span><b>Git</b>{recordGitIdentity.author}</span>}<span><b>创建</b>{new Date(activeRecord.started_at).toLocaleString()}</span></div>{mode !== 'AUTOMATIC' && run.state !== 'COMPLETED' && run.state !== 'CANCELLED' && <SnapshotSync run={run} currentVersion={flow.data?.row_version} onSynced={updated => navigate(updated, 'sync')}/>}<SnapshotGraph run={graphRun} snapshotId={graphSnapshotId} onAddRuntimePort={selectedStepwiseRecord ? (nodeKey, direction) => setRuntimePortDialog({ nodeKey, direction }) : undefined} onConnectRuntimePorts={selectedStepwiseRecord ? connectRuntimePorts : undefined} selectedKey={graphSelectedKey} activeNodeRunId={activeStepwiseDraftKey ? undefined : activeExecutionNodeRun?.id} activeNodeKey={activeStepwiseDraftKey ?? (mode === 'MANUAL' && !activeExecutionNodeRun && selectedStepwise ? initialFlowNodeKey(selectedStepwise) : undefined)} reachableKeys={graphReachableKeys} selectableKeys={graphSelectableKeys} configuredPlanKeys={configuredAutomaticPlanKeys} executionRun={selectedExecutionRecord ?? directExecutionRun} missingPlanKeys={missingAutomaticPlanKeys} showExecutionState={showExecutionState} neutralHelp={neutralGraphHelp} neutralView={automaticNeutralView} onClearSelection={clearNodeSelection} onSelect={selectGraphNode} onDoubleSelect={reactivatePredecessorForRerun}/></> : <div className="run-record-workspace-empty"><Boxes size={30}/><b>选择一条运行记录</b><span>返回运行记录列表并选择记录，查看节点执行状态。</span></div>}
      </main>
      <aside className="run-side-panel run-record-detail-panel">{selectionPanel ?? <div className="run-record-workspace-empty"><Boxes size={26}/><b>未选择节点</b><span>在画布中选择节点，查看当前记录的节点详情。</span></div>}</aside>
    </section>
    {copyTarget && <CopyRecordDialog mode={copyTarget.mode} sourceName={copyTarget.record.name} onClose={() => setCopyTarget(undefined)} onExport={copyTarget.mode === 'AUTOMATIC' ? target => exportAutomaticRecords([copyTarget.record.id], target) : copyTarget.mode === 'STEPWISE' ? target => exportStepwiseRecords([copyTarget.record.id], target) : undefined} onCopy={async name => {
      if (copyTarget.mode === 'STEPWISE') {
        setManualBusyId(copyTarget.record.id);
        try {
          const copied = await api.copyStepwiseRecord(parentRun.id, copyTarget.record.id, name);
          selectCreatedStepwiseRecord(copied);
        } finally { setManualBusyId(undefined); }
        return;
      }
      setAutomaticBusyId(copyTarget.record.id);
      try {
        const copied = await api.copyAutomaticRecord(run.id, copyTarget.record.id, name);
        qc.setQueryData(['flow-run-automatic-record', run.id, copied.id], copied);
        void qc.invalidateQueries({ queryKey: ['flow-run-automatic-records', run.id] });
        setAutomaticSelectedIds(new Set([copied.id]));
        setSelectedAutomaticId(copied.id);
        setSelectedNodeKey(copied.start_node_key);
      } finally { setAutomaticBusyId(undefined); }
    }}/>}
    {automaticDialogOpen && (
      <AutomaticRecordDialog
        run={run}
        onClose={() => setAutomaticDialogOpen(false)}
        onCreated={record => {
          setAutomaticDialogOpen(false);
          qc.setQueryData(['flow-run-automatic-record', run.id, record.id], record);
          void qc.invalidateQueries({ queryKey: ['flow-run-automatic-records', run.id] });
          setAutomaticSelectedIds(new Set([record.id]));
          setSelectedAutomaticId(record.id);
          setSelectedNodeKey(record.start_node_key);
        }}
        onImport={() => { setAutomaticDialogOpen(false); setAutomaticImportDialogOpen(true); }}
      />
    )}
    {stepwiseDialogOpen && <StepwiseRecordDialog run={parentRun} onClose={() => setStepwiseDialogOpen(false)} onImport={() => { setStepwiseDialogOpen(false); setStepwiseImportDialogOpen(true); }} onCreated={record => { setStepwiseDialogOpen(false); selectCreatedStepwiseRecord(record); }}/>}
    {automaticImportDialogOpen && <RecordConfigImportDialog mode="AUTOMATIC" onClose={() => setAutomaticImportDialogOpen(false)} onImport={config => { if (config.format !== 'talos.continuous-record-config' && config.format !== 'flowweave.continuous-record-config') throw new Error('这不是连续运行配置文件。'); return importAutomaticRecords(config); }}/>}
    {stepwiseImportDialogOpen && <RecordConfigImportDialog mode="STEPWISE" onClose={() => setStepwiseImportDialogOpen(false)} onImport={importStepwiseRecords}/>}
    {automaticExportRecordIds && <RecordConfigExportDialog mode="AUTOMATIC" count={automaticExportRecordIds.length} onClose={() => setAutomaticExportRecordIds(undefined)} onExport={target => exportAutomaticRecords(automaticExportRecordIds, target)}/>}
    {stepwiseExportRecordIds && <RecordConfigExportDialog mode="STEPWISE" count={stepwiseExportRecordIds.length} onClose={() => setStepwiseExportRecordIds(undefined)} onExport={target => exportStepwiseRecords(stepwiseExportRecordIds, target)}/>}
    {runtimePortDialog && snapshot && selectedStepwiseRecord && (() => {
      const node = snapshot.definition.nodes.find(item => item.instance_key === runtimePortDialog.nodeKey);
      return node ? <RuntimePortDialog node={node} direction={runtimePortDialog.direction} onClose={() => setRuntimePortDialog(undefined)} onSave={field => { void saveRuntimePort(node, runtimePortDialog.direction, field).then(() => setRuntimePortDialog(undefined)); }}/>: null;
    })()}
    {newRecordMode && <div className="modal-backdrop"><section className="modal record-mode-dialog" role="dialog" aria-modal="true" aria-label="选择运行类型"><header><div><span className="eyebrow">NEW RUN RECORD</span><h2>新建运行记录</h2><p>选择运行方式后，保留原有的名称、起始节点、Git 身份和导入配置能力。</p></div><button type="button" className="ghost" onClick={() => setNewRecordMode(undefined)}><X size={17}/></button></header><div className="record-mode-options"><button type="button" className={newRecordMode === 'MANUAL' ? 'active' : ''} onClick={() => setNewRecordMode('MANUAL')}><span><b>逐步运行</b><small>按节点配置、确认和启动，适合需要人工介入的执行。</small></span></button><button type="button" className={newRecordMode === 'AUTOMATIC' ? 'active' : ''} onClick={() => setNewRecordMode('AUTOMATIC')}><span><b>连续运行</b><small>预先补齐节点计划后，按流程自动推进。</small></span></button></div><footer><button type="button" className="ghost" onClick={() => setNewRecordMode(undefined)}>取消</button><button type="button" className="primary" onClick={() => { if (newRecordMode === 'AUTOMATIC') setAutomaticDialogOpen(true); else setStepwiseDialogOpen(true); setNewRecordMode(undefined); }}>继续创建</button></footer></section></div>}

  </>;
}
