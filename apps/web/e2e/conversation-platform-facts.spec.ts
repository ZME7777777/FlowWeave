import { expect, test } from '@playwright/test';

const initialTimestamp = '2026-10-12T09:59:00Z';

test('Platform fact notifications keep the coordinator process in one activity group', async ({ page }) => {
  let authenticated = false;
  const user = { id: 'facts-turn-user', username: 'facts-turn-user', role: 'USER', is_super_admin: false };
  const workspace = { id: 'facts-turn-workspace', display_name: '事实回合工作区', desired_state: 'RUNNING', updated_at: initialTimestamp };
  const conversation = {
    id: 'facts-turn-conversation', display_title: '事实回合', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: initialTimestamp, updated_at: initialTimestamp,
  };
  const marker = '---FLOWWEAVE_MESSAGE_CONTEXT_V6---\n' + JSON.stringify({
    version: 6, case_id: 'case-1', current_case_row_version: 1,
    current_user_request: { content: '场景收到 2 条平台事实（节点 collect）。' },
    platform_facts: [{ fact_type: 'GATE_EVALUATED', node_key: 'collect', node_name: '采集', node_attempt_id: 'attempt-1', gates: [{ policy_id: '__platform_output_contract__', label: '平台交付校验', stage: 'END', decision: 'PASS' }, { policy_id: 'author-1', label: '完成门禁 1', stage: 'END', decision: 'FAIL' }] }, { fact_type: 'ARTIFACT_REGISTERED', node_key: 'collect', node_name: '采集', artifact_label: 'report v2' }],
  });
  const call = (id: string, parent: string, text: string) => ({ id, event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: parent, action_id: id, tool_call_id: id + '-call', event_name: 'TerminalAction', tool_name: 'terminal', content: text, details: { command: 'pwd' }, timestamp: '2026-10-12T10:00:10Z' } });
  const events = [
    { id: 'snapshot-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '---FLOWWEAVE_MESSAGE_CONTEXT_V6---\n' + JSON.stringify({ version: 6, case_id: 'case-1', current_user_request: { content: '你是场景“演示”的协调 Agent。' }, platform_facts: [{ fact_type: 'CASE_SNAPSHOT', working_directory: '/runtime/x', snapshot: { name: '演示', objective: '验证', stages: [{}, {}], materials: [{}] } }] }), timestamp: '2026-10-12T09:58:00Z' } },
    { id: 'snapshot-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'snapshot-user', content: '已读取场景', timestamp: '2026-10-12T09:58:30Z' } },
    { id: 'facts-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'snapshot-reply', content: marker, timestamp: initialTimestamp } },
    call('facts-action-1', 'facts-user', '核对状态'),
    call('facts-action-2', 'facts-action-1', '读取会话'),
    call('facts-action-3', 'facts-action-2', '更新清单'),
  ];

  const batch = { events, next_cursor: 'facts-action-3', history_cursor: null, result: { status: 'COMPLETED' } };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const json = (body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path.endsWith('/auth/me')) return authenticated ? json(user) : json({ error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login')) { authenticated = true; return json(user); }
    if (path.endsWith('/agent-workspaces/default')) return json(workspace);
    if (path.endsWith('/runtime')) return json({ state: 'ACTIVE', write_available: true, updated_at: initialTimestamp });
    if (path.endsWith('/conversations')) return json({ items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) return json({ events: batch, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 100, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } });
    if (path.endsWith('/events')) return json(batch);
    if (path.endsWith('/input-readiness')) return json({ ready: true, execution_status: 'idle' });
    if (path.endsWith('/pending-confirmation')) return json({ pending: false });
    if (path.endsWith('/context')) return json({ model_name: 'test-model', window_tokens: 128_000, used_tokens: 100, usage_current: true });
    if (path.endsWith('/work-directories')) return json({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/model-providers')) return json([{ id: 'facts-turn-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true }] }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json([]);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(conversation);
    return json({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await page.getByLabel('账号').fill(user.username);
  await page.getByLabel('密码').fill('test-password');
  await page.getByRole('button', { name: '进入工作空间' }).click();
  await page.goto(`/agent/conversations/${conversation.id}`);

  await expect(page.locator('.conversation-message-platform-fact', { hasText: '场景快照' })).toContainText('2 个阶段 · 1 份资料');
  // Each gate and artifact is named; the first turn has a snapshot chip, the second has 2 gates + 1 artifact.
  const chips = page.locator('.conversation-message-platform-fact');
  await expect(chips).toHaveCount(4);  // 1 snapshot + 2 gates + 1 artifact
  const nonSnapshot = chips.filter({ hasNotText: '场景快照' });
  await expect(nonSnapshot).toHaveCount(3);
  await expect(nonSnapshot.nth(0)).toContainText('平台交付校验');
  await expect(nonSnapshot.nth(0)).toContainText('采集 · 通过');
  await expect(nonSnapshot.nth(1)).toContainText('完成门禁 1');
  await expect(nonSnapshot.nth(1)).toContainText('未通过');
  await expect(nonSnapshot.nth(2)).toContainText('report v2');
  // Chips are buttons (open popover), but jump-target button appears only in Case host.
  await expect(page.locator('button.conversation-message-platform-fact')).toHaveCount(4);
  await expect(page.getByText('FLOWWEAVE_MESSAGE_CONTEXT')).toHaveCount(0);
  await expect(page.locator('.conversation-turn')).toHaveCount(2);
  await expect(page.locator('.conversation-activity-group')).toHaveCount(1);
});
