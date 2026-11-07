import { expect, test } from '@playwright/test';
import { projectFlowWeaveMessageContext } from '../src/components/conversationEvents';

const rules = '【决策准则】'.repeat(200);
const snapshot = { case_id: 'c1', name: '演示', objective: '验证', materials: [], stages: [{ id: 's1' }, { id: 's2' }] };
const legacy = `你是场景“演示”的协调 Agent。本协调轮次：round-1。\n以下是本轮启动时冻结的场景目标、说明、完整有序路径与资料目录，资料正文按需读取。\n${JSON.stringify(snapshot, null, 2)}\n工作目录：/runtime/workspace/project/.flowweave/cases/c1。\n${rules}`;

test('legacy coordinator start prompt folds into a snapshot chip', () => {
  const event = { id: 'e1', event_type: 'MESSAGE', payload: { source: 'user', content: legacy } } as never;
  const projected = projectFlowWeaveMessageContext(event) as { payload: Record<string, unknown> };
  expect(projected.payload.display_content).toBe('你是场景“演示”的协调 Agent，本协调轮次：round-1。');
  expect(projected.payload.platform_facts).toMatchObject([{ fact_type: 'CASE_SNAPSHOT', snapshot: { name: '演示' }, working_directory: '/runtime/workspace/project/.flowweave/cases/c1' }]);
  expect(projected.payload.content).toBe(legacy); // what the model saw is untouched
});

test('an ordinary message that merely mentions the phrase is left alone', () => {
  const event = { id: 'e2', event_type: 'MESSAGE', payload: { source: 'user', content: '你是场景“演示”的协调 Agent' } } as never;
  expect((projectFlowWeaveMessageContext(event) as { payload: Record<string, unknown> }).payload.platform_facts).toBeUndefined();
});

test('a platform fact opens the node session only when it names a node attempt', async () => {
  const { platformFactTarget } = await import('../src/utils/platformFactTarget');
  expect(platformFactTarget({ execution_flow_run_id: 'r 1', node_run_id: 'n1', node_attempt_id: 'a1' }))
    .toBe('/flow-runs/r%201/nodes/n1/attempts/a1/agent-sessions');
  expect(platformFactTarget({ execution_flow_run_id: 'r1', node_run_id: 'n1' })).toBeUndefined();
  expect(platformFactTarget({ fact_type: 'MATERIALS_CHANGED' })).toBeUndefined();
  expect(platformFactTarget({ execution_flow_run_id: 'r1', node_run_id: '', node_attempt_id: 'a1' })).toBeUndefined();
});
