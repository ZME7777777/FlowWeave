import { create } from 'zustand';
import { createJSONStorage, persist, type StateStorage } from 'zustand/middleware';
import type { ViewName } from '../types';

const STORAGE_KEY = 'flowweave-workbench';
const STORAGE_VERSION = 4;
const VIEWS = new Set<ViewName>(['response-spaces','nodes', 'capabilities', 'environments', 'credentials', 'models', 'personal-assistant', 'model-capabilities', 'ldap-users', 'conversation-management', 'flows', 'runs', 'cases', 'schedules', 'workbench', 'agent-workbench']);

interface RunDirectoryState {
  selectedFlowId?: string;
  selectedRunId?: string;
  expandedFlowIds: string[];
  collapsedScheduleIds: string[];
  recordFilter: 'ALL' | 'MANUAL' | 'AUTOMATIC';
  recordSearch: string;
  selectedRecordKeys: string[];
  selectedRunIds: string[];
}

interface WorkbenchState {
  view: ViewName;
  selectedRunId?: string;
  selectedNodeRunId?: string;
  selectedAttemptId?: string;
  /** Browser-history restoration only; never persisted as a deep link. */
  selectedWorkbenchMode?: 'MANUAL' | 'AUTOMATIC';
  selectedAutomaticRecordId?: string;
  selectedStepwiseRecordId?: string;
  runDirectory: RunDirectoryState;
  pendingRunDirectoryFocusId?: string;
  focusRunDirectory: (flowId: string, runId: string) => void;
  clearRunDirectoryFocus: (runId: string) => void;
  setView: (view: ViewName) => void;
  updateRunDirectory: (updates: Partial<RunDirectoryState>) => void;
  openRun: (runId: string, nodeRunId?: string) => void;
  openAutomaticRecord: (parentRunId: string, recordId: string, nodeRunId?: string, attemptId?: string) => void;
  openStepwiseRecord: (parentRunId: string, recordId: string, nodeRunId?: string, attemptId?: string) => void;
  selectNodeRun: (id: string) => void;
  selectAttempt: (id: string) => void;
  selectExecution: (nodeRunId: string, attemptId?: string) => void;
}

type PersistedWorkbenchState = Pick<
  WorkbenchState,
  'view' | 'selectedRunId' | 'selectedNodeRunId' | 'selectedAttemptId'
>;

function sanitizePersistedState(value: unknown): PersistedWorkbenchState {
  const state = value && typeof value === 'object' ? value as Record<string, unknown> : {};
  const view = typeof state.view === 'string' && VIEWS.has(state.view as ViewName)
    ? state.view as ViewName
    : 'cases';
  return {
    // Run, Attempt and Conversation IDs are transient. Persisting them made a
    // browser refresh reopen deleted or obsolete Runtime contexts after a
    // deploy. Return to the Run list instead of restoring those deep links.
    view: view === 'workbench' || view === 'agent-workbench' ? 'runs' : view,
  };
}

const safeLocalStorage: StateStorage = {
  getItem: name => {
    try {
      const value = window.localStorage.getItem(name);
      if (value !== null) JSON.parse(value);
      return value;
    } catch {
      try { window.localStorage.removeItem(name); } catch { /* storage is unavailable */ }
      return null;
    }
  },
  setItem: (name, value) => {
    try { window.localStorage.setItem(name, value); } catch { /* keep in-memory state */ }
  },
  removeItem: name => {
    try { window.localStorage.removeItem(name); } catch { /* storage is unavailable */ }
  },
};

export const useWorkbenchStore = create<WorkbenchState>()(
  persist<WorkbenchState, [], [], PersistedWorkbenchState>(
    set => ({
      view: 'cases',
      runDirectory: {
        expandedFlowIds: [],
        collapsedScheduleIds: [],
        recordFilter: 'ALL',
        recordSearch: '',
        selectedRecordKeys: [],
        selectedRunIds: [],
      },
      focusRunDirectory: (flowId, runId) => set(state => ({
        view: 'runs', pendingRunDirectoryFocusId: runId,
        runDirectory: { ...state.runDirectory, selectedFlowId: flowId, selectedRunId: runId,
          expandedFlowIds: [...new Set([...state.runDirectory.expandedFlowIds, flowId])],
          recordFilter: 'ALL', recordSearch: '', selectedRecordKeys: [], selectedRunIds: [] },
      })),
      clearRunDirectoryFocus: runId => set(state => state.pendingRunDirectoryFocusId === runId ? { pendingRunDirectoryFocusId: undefined } : {}),
      setView: view => set({ view }),
      updateRunDirectory: updates => set(state => ({
        runDirectory: { ...state.runDirectory, ...updates },
      })),
      openRun: (selectedRunId, selectedNodeRunId) => set({
        view: 'workbench', selectedRunId, selectedNodeRunId, selectedAttemptId: undefined,
        selectedWorkbenchMode: undefined, selectedAutomaticRecordId: undefined, selectedStepwiseRecordId: undefined,
      }),
      openAutomaticRecord: (selectedRunId, selectedAutomaticRecordId, selectedNodeRunId, selectedAttemptId) => set({
        view: 'workbench', selectedRunId, selectedNodeRunId, selectedAttemptId,
        selectedWorkbenchMode: 'AUTOMATIC', selectedAutomaticRecordId, selectedStepwiseRecordId: undefined,
      }),
      openStepwiseRecord: (selectedRunId, selectedStepwiseRecordId, selectedNodeRunId, selectedAttemptId) => set({
        view: 'workbench', selectedRunId, selectedNodeRunId, selectedAttemptId,
        selectedWorkbenchMode: 'MANUAL', selectedAutomaticRecordId: undefined, selectedStepwiseRecordId,
      }),
      selectNodeRun: selectedNodeRunId => set({ selectedNodeRunId, selectedAttemptId: undefined }),
      selectAttempt: selectedAttemptId => set({ selectedAttemptId }),
      selectExecution: (selectedNodeRunId, selectedAttemptId) => set({
        selectedNodeRunId, selectedAttemptId,
      }),
    }),
    {
      name: STORAGE_KEY,
      version: STORAGE_VERSION,
      storage: createJSONStorage<PersistedWorkbenchState>(() => safeLocalStorage),
      partialize: ({ view }) => ({
        view: view === 'workbench' || view === 'agent-workbench' ? 'runs' : view,
      }),
      migrate: persisted => sanitizePersistedState(persisted),
      merge: (persisted, current) => ({ ...current, ...sanitizePersistedState(persisted) }),
      onRehydrateStorage: () => (_state, error) => {
        if (error) safeLocalStorage.removeItem(STORAGE_KEY);
      },
    },
  ),
);
