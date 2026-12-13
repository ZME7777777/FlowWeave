import { expect, test, type Page, type Route, type WebSocketRoute } from '@playwright/test';

const now = '2026-09-12T09:30:00Z';
const previewPng = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLzwwAAAABJRU5ErkJggg==', 'base64');
const nestedMarkdownSource = [
  '```markdown',
  '# 内层标题',
  '',
  '```text',
  'inner content',
  '```',
  '',
  '外层源码的后续内容',
  '```',
].join('\n');
const user = {
  id: '00000000-0000-0000-0000-000000000021',
  username: 'cache-user',
  role: 'USER',
  is_super_admin: false,
};

async function json(route: Route, body: unknown, status = 200) {
  if (status === 404 && new URL(route.request().url()).pathname.endsWith('/session-configuration')) {
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ capability_version_ids: [], credential_ids: [] }) });
  }
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

async function login(page: Page) {
  await page.getByLabel('账号').fill(user.username);
  await page.getByLabel('密码').fill('test-password');
  await page.getByRole('button', { name: '进入工作空间' }).click();
  await expect(page.getByRole('button', { name: '账户与设置' })).toContainText(user.username);
}

test('Agent session hydrates the first screen without parallel Runtime snapshot reads', async ({ page }) => {
  let authenticated = false;
  let hydrationReads = 0;
  let fallbackReads = 0;
  const workspace = {
    id: 'hydration-workspace', display_name: '首屏水合工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'hydration-conversation', display_title: '首屏水合会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  };
  const hydration = {
    events: {
      events: [
        { id: 'hydration-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '读取首屏状态', timestamp: now } },
        { id: 'hydration-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'hydration-user', content: '已由 hydration 返回完整首屏。', timestamp: now } },
      ],
      next_cursor: 'hydration-agent', history_cursor: null, result: { status: 'COMPLETED' },
    },
    context: { model_name: 'hydration-model', window_tokens: 128_000, used_tokens: 2_048, usage_current: true },
    readiness: { ready: true, execution_status: 'idle' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) { hydrationReads += 1; return json(route, hydration); }
    if (path.endsWith('/events') || path.endsWith('/input-readiness') || path.endsWith('/context')) {
      fallbackReads += 1;
      return json(route, { error: { code: 'UNEXPECTED_FALLBACK', message: '首屏不应并发读取独立 Runtime 快照' } }, 500);
    }
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/hydration-conversation');
  await expect(page.getByText('已由 hydration 返回完整首屏。')).toBeVisible();
  await expect(page.getByLabel('发送 Agent 消息')).toBeEditable();
  expect(hydrationReads).toBe(1);
  expect(fallbackReads).toBe(0);
});


test('Agent session exports complete conversation history as Markdown from its context menu', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'markdown-export-workspace', display_name: 'Markdown 导出工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'markdown-export-conversation', display_title: '导出：会话 / 记录', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };
  const latestEvents = {
    events: [{ id: 'export-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'export-user', content: '这是最新回复。', timestamp: now } }],
    next_cursor: 'export-agent', history_cursor: 'export-history', result: { status: 'COMPLETED' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) return json(route, { events: latestEvents, context: { model_name: 'export-model', window_tokens: 128_000, used_tokens: 2_048, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } });
    if (path.endsWith('/events')) return url.searchParams.get('history_cursor') === 'export-history'
      ? json(route, { events: [{ id: 'export-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '这是更早的提问。', timestamp: now } }], next_cursor: 'export-agent', history_cursor: null })
      : json(route, latestEvents);
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/markdown-export-conversation');
  const conversationRow = page.locator(`[data-conversation-binding-id="${conversation.id}"]`).getByRole('button', { name: conversation.display_title, exact: true });
  await conversationRow.click({ button: 'right' });
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('menuitem', { name: '导出' }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^导出：会话 - 记录-\d{4}-\d{2}-\d{2}\.md$/);
  const stream = await download.createReadStream();
  expect(stream).toBeTruthy();
  const markdown = await new Response(stream).text();
  expect(markdown).toBe('# 导出：会话 / 记录\n\n## 用户\n\n这是更早的提问。\n\n## 助手\n\n这是最新回复。\n');
});

test('Agent session retries older history after a temporary Runtime failure', async ({ page }) => {
  let authenticated = false;
  let historyRequests = 0;
  const workspace = {
    id: 'history-retry-workspace', display_name: '历史重试工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'history-retry-conversation', display_title: '历史重试会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };
  const hydration = {
    events: {
      events: [
        { id: 'history-retry-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '当前消息', timestamp: now } },
        { id: 'history-retry-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'history-retry-user', content: '当前回复', final_reply: true, timestamp: now } },
      ],
      next_cursor: 'history-retry-agent', history_cursor: 'history-retry-page', result: { status: 'COMPLETED' },
    },
    context: { model_name: 'history-retry-model', window_tokens: 128_000, used_tokens: 2_048, usage_current: true },
    readiness: { ready: true, execution_status: 'idle' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) return json(route, hydration);
    if (path.endsWith('/events')) {
      if (url.searchParams.get('history_cursor') !== 'history-retry-page') return json(route, hydration.events);
      historyRequests += 1;
      if (historyRequests === 1) return json(route, { error: { code: 'AGENT_RUNTIME_UNAVAILABLE', message: '历史页暂时不可用' } }, 503);
      return json(route, {
        events: [{ id: 'history-retry-old-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '临时故障后恢复的更早消息', timestamp: now } }],
        next_cursor: 'history-retry-agent', history_cursor: null,
      });
    }
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/history-retry-conversation');
  await expect(page.getByText('当前回复')).toBeVisible();
  await expect.poll(() => historyRequests).toBe(2);
  await expect(page.getByText('临时故障后恢复的更早消息')).toBeVisible();
});

test('Agent session keeps its conversation URL while refreshing a deep link', async ({ page }) => {
  let authenticated = false;
  let releaseConversation: (() => void) | undefined;
  const conversationRead = new Promise<void>(resolve => { releaseConversation = resolve; });
  const workspace = { id: 'deep-link-workspace', display_name: '深链工作区', desired_state: 'RUNNING', updated_at: now };
  const listedConversation = {
    id: 'another-conversation', display_title: '列表中的其他会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };
  const restoredConversation = {
    id: 'refresh-target-conversation', display_title: '刷新后恢复的会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      return new URL(request.url()).searchParams.get('cursor')
        ? json(route, { items: [restoredConversation], next_cursor: null })
        : json(route, {
            items: [
              listedConversation,
              { ...listedConversation, id: 'another-conversation-2', display_title: '列表中的第二个会话' },
              { ...listedConversation, id: 'another-conversation-3', display_title: '列表中的第三个会话' },
            ],
            next_cursor: 'refresh-target-page',
          });
    }
    if (path.endsWith('/conversations/refresh-target-conversation') && request.method() === 'GET') {
      await conversationRead;
      return json(route, restoredConversation);
    }
    if (path.endsWith('/hydration')) return json(route, {
      events: {
        events: [{ id: 'restored-agent-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: '__root__', content: '已恢复刷新前的会话。', timestamp: now } }],
        next_cursor: 'restored-agent-reply', history_cursor: null, result: { status: 'COMPLETED' },
      },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 256, usage_current: true },
      readiness: { ready: true, execution_status: 'idle' },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/refresh-target-conversation');
  await expect(page.getByRole('button', { name: '列表中的其他会话', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/agent\/conversations\/refresh-target-conversation$/);
  releaseConversation?.();
  await expect(page.getByText('已恢复刷新前的会话。')).toBeVisible();
  await expect(page.locator('[data-conversation-binding-id="refresh-target-conversation"]').getByRole('button', { name: '刷新后恢复的会话', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/agent\/conversations\/refresh-target-conversation$/);
});


test('Accepted message reconciles its formal event without a second submission or reload', async ({ page }) => {
  let authenticated = false;
  let messageAccepted = false;
  let formalMessageVisible = false;
  let eventReadsAfterAcceptance = 0;
  let readinessReads = 0;
  let releaseMessageAcceptance: (() => void) | undefined;
  const messageAcceptance = new Promise<void>(resolve => { releaseMessageAcceptance = resolve; });
  const workspace = { id: 'stale-monitoring-workspace', display_name: '陈旧监控工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'stale-monitoring-conversation', display_title: '陈旧监控会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };
  const staleMonitoring = {
    last_event_id: 'prior-turn', last_event_type: 'MESSAGE', last_event_at: '2026-09-12T09:28:00Z',
    seconds_since_event: 90, stale_after_seconds: 60, possibly_stuck: false, subagent_count: 0, active_subagents: [],
  };
  const events = () => [
    { id: 'prior-turn', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '上一轮请求', timestamp: '2026-09-12T09:28:00Z' } },
    { id: 'prior-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'prior-turn', content: '上一轮已完成', timestamp: '2026-09-12T09:29:00Z' } },
    ...(formalMessageVisible ? [
      { id: 'accepted-message', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'prior-reply', content: '刚发送的消息', timestamp: now } },
      { id: 'accepted-thought', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'accepted-message', content: '正在执行当前任务', timestamp: now } },
    ] : []),
  ];

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, {
      items: [{ ...conversation, execution_status: messageAccepted ? 'running' : 'idle' }], next_cursor: null,
    });
    if (path.endsWith('/hydration')) return json(route, {
      events: { events: events(), next_cursor: null, history_cursor: null, monitoring: staleMonitoring },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
      readiness: { ready: !messageAccepted, execution_status: messageAccepted ? 'running' : 'idle' },
    });
    if (path.endsWith('/events')) {
      if (messageAccepted) {
        eventReadsAfterAcceptance += 1;
        if (eventReadsAfterAcceptance >= 2) formalMessageVisible = true;
      }
      return json(route, {
        events: events(), next_cursor: formalMessageVisible ? 'accepted-message' : 'prior-turn', history_cursor: null, monitoring: staleMonitoring,
      });
    }
    if (path.endsWith('/input-readiness')) {
      readinessReads += 1;
      // Model the stale terminal snapshot that can remain readable while the
      // accepted user event has not yet reached the formal event window.
      return json(route, { ready: true, execution_status: 'idle' });
    }
    if (path.endsWith('/messages') && request.method() === 'POST') {
      await messageAcceptance;
      messageAccepted = true;
      return json(route, { accepted: true, cursor: 'accepted-message' }, 202);
    }
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers')) return json(route, [{
      id: 'test-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true }],
    }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/stale-monitoring-conversation');
  await page.getByLabel('发送 Agent 消息').fill('刚发送的消息');
  await page.getByRole('button', { name: '发送消息' }).click();
  const localMessage = page.locator('[data-user-event-id^="pending-user:"]');
  await expect(localMessage).toHaveCount(1);
  await expect(localMessage).toContainText('刚发送的消息');
  await expect(page.locator('[data-user-event-id="accepted-message"]')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toHaveCount(0);

  releaseMessageAcceptance?.();
  await expect.poll(() => messageAccepted).toBe(true);
  await expect.poll(() => eventReadsAfterAcceptance).toBeGreaterThanOrEqual(2);
  // The preceding formal turn is complete and readiness is still stale idle,
  // but this accepted submission has not appeared in the event window yet.
  // It must retain the current turn's interrupt control until formal identity
  // catches up; otherwise the UI falsely offers a second send.
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toHaveCount(0);
  await expect.poll(() => readinessReads).toBeGreaterThan(0);
  await expect.poll(() => formalMessageVisible).toBe(true);
  await expect(page.getByText('正在执行当前任务', { exact: true })).toBeVisible();
  // Formal identity is now present, so the submission bridge has ended. The
  // stale terminal readiness must still not collapse this active formal branch.
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toHaveCount(0);
  await expect(localMessage).toHaveCount(0);
  await expect(page.locator('[data-user-event-id="accepted-message"]')).toHaveCount(1);
  await expect(page.locator('.conversation-message.user')).toHaveCount(2);
});


test('Generated conversation title updates both the sidebar and current header', async ({ page }) => {
  let authenticated = false;
  let generated = false;
  const workspace = {
    id: 'generated-title-workspace', display_name: '自动标题工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const initialConversation = {
    id: 'generated-title-conversation', display_title: '原始标题', title_state: 'PENDING',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  };
  const generatedConversation = {
    ...initialConversation, display_title: '自动生成的标题', title_state: 'GENERATED' as const,
  };
  const alternateConversation = {
    ...initialConversation, id: 'generated-title-alternate-conversation', display_title: '另一条会话', title_state: 'MANUAL' as const,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      return json(route, { items: [generated ? generatedConversation : initialConversation, alternateConversation], next_cursor: null });
    }
    if (path.endsWith('/hydration')) return json(route, {
      events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
      readiness: { ready: true, execution_status: 'idle' },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.endsWith('/conversations/generated-title-conversation') && request.method() === 'GET') return json(route, generated ? generatedConversation : initialConversation);
    if (path.endsWith('/conversations/generated-title-alternate-conversation') && request.method() === 'GET') return json(route, alternateConversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/generated-title-conversation');
  const sidebarConversation = page.locator('[data-conversation-binding-id="generated-title-conversation"]');
  const headerTitle = page.getByRole('navigation', { name: '会话页签', exact: true }).getByRole('button');
  await expect(sidebarConversation).toContainText('原始标题');
  await expect(headerTitle).toHaveText('原始标题');

  generated = true;
  await expect(sidebarConversation).toContainText('自动生成的标题', { timeout: 5_000 });
  await expect(headerTitle).toHaveText('自动生成的标题');

  await page.locator('[data-conversation-binding-id="generated-title-alternate-conversation"] .agent-workspace-conversation-select').click();
  await expect(headerTitle).toHaveText('另一条会话');
  await page.locator('[data-conversation-binding-id="generated-title-conversation"] .agent-workspace-conversation-select').click();
  await expect(sidebarConversation).toContainText('自动生成的标题');
  await expect(headerTitle).toHaveText('自动生成的标题');
});


test('Completed conversation shows an explicit loading state without appearing to think', async ({ page }) => {
  let authenticated = false;
  const unreadWrites: Array<{ unread: boolean; unread_origin?: string }> = [];
  let releaseConversation: (() => void) | undefined;
  const conversationGate = new Promise<void>(resolve => { releaseConversation = resolve; });
  let releaseHydration: (() => void) | undefined;
  const hydrationGate = new Promise<void>(resolve => { releaseHydration = resolve; });
  const workspace = {
    id: 'completed-loading-workspace', display_name: '历史会话工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'completed-loading-conversation', display_title: '已结束会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'unknown',
    created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [] });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/unread') && request.method() === 'PUT') {
      const body = request.postDataJSON() as { unread: boolean; unread_origin?: string };
      unreadWrites.push(body);
      return json(route, { ...conversation, unread: body.unread, unread_origin: body.unread ? body.unread_origin ?? 'MANUAL' : null });
    }
    if (path.endsWith('/hydration')) {
      await hydrationGate;
      return json(route, {
        events: {
          events: [
            { id: 'completed-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '历史问题', timestamp: now } },
            { id: 'completed-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'completed-user', content: '历史回复', timestamp: now } },
          ],
          next_cursor: 'completed-agent', history_cursor: null, result: { status: 'COMPLETED' },
        },
        context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
        readiness: { ready: true, execution_status: 'idle' },
      });
    }
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      await conversationGate;
      return json(route, conversation);
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/completed-loading-conversation');
  await expect(page.getByRole('status').filter({ hasText: '正在加载会话' })).toBeVisible();
  await expect(page.getByLabel('发送 Agent 消息')).toHaveCount(0);
  await expect(page.getByText('会话已就绪', { exact: true })).toHaveCount(0);
  await expect(page.locator('.conversation-turn-status')).toHaveCount(0);
  await expect(page.getByText('正在思考', { exact: true })).toHaveCount(0);
  await expect(page.locator('.conversation-live-task-plan')).toHaveCount(0);
  await expect.poll(() => unreadWrites).toEqual([]);

  releaseConversation?.();
  releaseHydration?.();
  await expect(page.getByText('历史回复', { exact: true })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: '正在加载会话' })).toHaveCount(0);
  await expect(page.locator('.conversation-turn-status')).toHaveCount(0);
  await expect(page.locator('.conversation-live-task-plan')).toHaveCount(0);
  await expect.poll(() => unreadWrites).toEqual([]);
});


test('Re-entering a recently loaded conversation reuses its trusted snapshot', async ({ page }) => {
  let authenticated = false;
  let conversationAHydrationReads = 0;
  const workspace = {
    id: 'atomic-loading-workspace', display_name: '原子加载工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversations = [
    {
      id: 'atomic-loading-a', display_title: '原子加载会话 A', title_state: 'MANUAL',
      lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      created_at: now, updated_at: now,
    },
    {
      id: 'atomic-loading-b', display_title: '原子加载会话 B', title_state: 'MANUAL',
      lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      created_at: now, updated_at: now,
    },
  ];
  const hydration = (bindingId: string, content: string) => ({
    events: {
      events: [
        { id: `${bindingId}-user`, event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: `问题 ${bindingId}`, timestamp: now } },
        ...(content ? [{ id: `${bindingId}-agent`, event_type: 'MESSAGE', payload: { source: 'agent', parent_id: `${bindingId}-user`, content, timestamp: now } }] : []),
      ],
      next_cursor: content ? `${bindingId}-agent` : `${bindingId}-user`,
      history_cursor: null,
      result: { status: content ? 'COMPLETED' : 'RUNNING' },
    },
    context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
    readiness: { ready: Boolean(content), execution_status: content ? 'idle' : 'running' },
  });

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/hydration')) {
      const bindingId = path.split('/').at(-2)!;
      if (bindingId === 'atomic-loading-a') {
        conversationAHydrationReads += 1;
        return json(route, hydration(bindingId, '会话 A 的历史回复'));
      }
      return json(route, hydration(bindingId, '会话 B 的回复'));
    }
    if (path.endsWith('/events') || path.endsWith('/input-readiness') || path.endsWith('/context')) {
      return json(route, { error: { code: 'UNEXPECTED_FALLBACK', message: 'hydration 成功后不应读取首屏回退接口' } }, 500);
    }
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/atomic-loading-a');
  await expect(page.getByText('会话 A 的历史回复', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: '原子加载会话 B', exact: true }).click();
  await expect(page.getByText('会话 B 的回复', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '原子加载会话 A', exact: true }).click();

  await expect(page.getByText('会话 A 的历史回复', { exact: true })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: '正在加载会话' })).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(conversationAHydrationReads).toBe(1);
});


test('Re-entering a recently loaded running conversation gates cached progress until incremental hydration completes', async ({ page }) => {
  let authenticated = false;
  let hydrationReads = 0;
  let eventReads = 0;
  let readinessReads = 0;
  let releaseReentry!: () => void;
  const reentryGate = new Promise<void>(resolve => { releaseReentry = resolve; });
  const workspace = {
    id: 'running-hot-cache-workspace', display_name: '运行中热缓存工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversations = [
    {
      id: 'running-hot-a', display_title: '运行中热缓存 A', title_state: 'MANUAL',
      lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'running',
      created_at: now, updated_at: now,
    },
    {
      id: 'running-hot-b', display_title: '运行中热缓存 B', title_state: 'MANUAL',
      lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      created_at: now, updated_at: now,
    },
  ];
  const hydration = (bindingId: string, running: boolean) => ({
    events: {
      events: running ? [
        { id: `${bindingId}-user`, event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '运行中的问题', timestamp: now } },
        { id: `${bindingId}-thought`, event_type: 'THOUGHT', payload: { source: 'agent', parent_id: `${bindingId}-user`, content: '已加载的最新进度', thought: '已加载的最新进度', timestamp: now } },
      ] : [
        { id: `${bindingId}-user`, event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '历史问题', timestamp: now } },
        { id: `${bindingId}-agent`, event_type: 'MESSAGE', payload: { source: 'agent', parent_id: `${bindingId}-user`, content: '历史回复', timestamp: now } },
      ],
      next_cursor: running ? `${bindingId}-thought` : `${bindingId}-agent`,
      history_cursor: null,
      result: { status: running ? 'RUNNING' : 'COMPLETED' },
    },
    context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
    readiness: { ready: !running, execution_status: running ? 'running' : 'idle' },
  });

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/hydration')) {
      hydrationReads += 1;
      const bindingId = path.split('/').at(-2)!;
      const cursor = new URL(request.url()).searchParams.get('cursor');
      if (bindingId === 'running-hot-a' && cursor) {
        await reentryGate;
        return json(route, {
          ...hydration(bindingId, true),
          incremental_from: cursor,
          events: { ...hydration(bindingId, true).events, events: [] },
        });
      }
      return json(route, hydration(bindingId, bindingId === 'running-hot-a'));
    }
    if (path.endsWith('/events')) {
      eventReads += 1;
      return json(route, hydration('running-hot-a', true).events);
    }
    if (path.endsWith('/input-readiness')) { readinessReads += 1; return json(route, { ready: false, execution_status: 'running' }); }
    if (path.endsWith('/context')) return json(route, hydration('running-hot-a', true).context);
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/running-hot-a');
  await expect(page.getByText('已加载的最新进度', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '运行中热缓存 B', exact: true }).click();
  await expect(page.getByText('历史回复', { exact: true })).toBeVisible();
  const readsBeforeReturn = eventReads;

  await page.getByRole('button', { name: '运行中热缓存 A', exact: true }).click();
  await expect.poll(() => hydrationReads).toBe(3);
  await expect(page.getByRole('status').filter({ hasText: '正在加载会话' })).toBeVisible();
  await expect(page.getByText('已加载的最新进度', { exact: true })).toHaveCount(0);
  releaseReentry();
  await expect(page.getByText('已加载的最新进度', { exact: true })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: '正在加载会话' })).toHaveCount(0);
  expect(hydrationReads).toBe(3);
  await expect.poll(() => eventReads).toBeGreaterThan(readsBeforeReturn);
  await page.waitForTimeout(500);
  expect(readinessReads).toBeLessThanOrEqual(1);
});

test('Rapid conversation switching hydrates only the settled selection', async ({ page }) => {
  let authenticated = false;
  const hydrationReads: string[] = [];
  let releaseFirstHydration: (() => void) | undefined;
  const firstHydrationGate = new Promise<void>(resolve => { releaseFirstHydration = resolve; });
  const workspace = {
    id: 'rapid-switch-workspace', display_name: '快速切换工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversations = ['rapid-switch-a', 'rapid-switch-b', 'rapid-switch-c'].map((id, index) => ({
    id, display_title: `快速切换会话 ${String.fromCharCode(65 + index)}`, title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  }));

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/hydration')) {
      const bindingId = path.split('/').at(-2)!;
      hydrationReads.push(bindingId);
      if (bindingId === 'rapid-switch-a') await firstHydrationGate;
      return json(route, {
        events: {
          events: [
            { id: `${bindingId}-user`, event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: `问题 ${bindingId}`, timestamp: now } },
            { id: `${bindingId}-agent`, event_type: 'MESSAGE', payload: { source: 'agent', parent_id: `${bindingId}-user`, content: `回复 ${bindingId}`, timestamp: now } },
          ],
          next_cursor: `${bindingId}-agent`, history_cursor: null, result: { status: 'COMPLETED' },
        },
        context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
        readiness: { ready: true, execution_status: 'idle' },
      });
    }
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/rapid-switch-a');
  await expect.poll(() => hydrationReads).toEqual(['rapid-switch-a']);

  await page.getByRole('button', { name: '快速切换会话 B', exact: true }).click();
  await page.getByRole('button', { name: '快速切换会话 C', exact: true }).click();
  // Changing selection must not cancel-and-replace a still occupied server read.
  await page.waitForTimeout(500);
  expect(hydrationReads).toEqual(['rapid-switch-a']);
  await expect(page.getByText('回复 rapid-switch-a', { exact: true })).toHaveCount(0);
  releaseFirstHydration?.();
  await expect(page.getByText('回复 rapid-switch-c', { exact: true })).toBeVisible();
  expect(hydrationReads).toEqual(['rapid-switch-a', 'rapid-switch-c']);
  await expect(page.getByText('回复 rapid-switch-a', { exact: true })).toHaveCount(0);
});


test('Agent session restores independent Runtime reads when hydration is unavailable', async ({ page }) => {
  let authenticated = false;
  let hydrationReads = 0;
  let fallbackReads = 0;
  const workspace = {
    id: 'hydration-fallback-workspace', display_name: '水合回退工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'hydration-fallback-conversation', display_title: '水合回退会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) {
      hydrationReads += 1;
      return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: '旧 Runtime 不提供 hydration' } }, 404);
    }
    if (path.endsWith('/events')) {
      fallbackReads += 1;
      return json(route, {
        events: [{ id: 'hydration-fallback-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: '__root__', content: '已安全回退到独立读取。', timestamp: now } }],
        next_cursor: 'hydration-fallback-agent', history_cursor: null, result: { status: 'COMPLETED' },
      });
    }
    if (path.endsWith('/input-readiness')) { fallbackReads += 1; return json(route, { ready: true, execution_status: 'idle' }); }
    if (path.endsWith('/context')) { fallbackReads += 1; return json(route, { model_name: 'fallback-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true }); }
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/hydration-fallback-conversation');
  await expect(page.getByText('已安全回退到独立读取。')).toBeVisible();
  await expect(page.getByLabel('发送 Agent 消息')).toBeEditable();
  expect(hydrationReads).toBe(1);
  expect(fallbackReads).toBe(3);
});


test('Foreground recovery reconciles a stale terminal snapshot for a running conversation', async ({ page }) => {
  let authenticated = false;
  let runtimeRunning = false;
  let eventReads = 0;
  const workspace = {
    id: 'foreground-recovery-workspace', display_name: '前台恢复工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'foreground-recovery-conversation', display_title: '后台仍在运行的会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };
  const terminalEvents = {
    events: [
      { id: 'foreground-old-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '上一轮已完成请求', timestamp: now } },
      { id: 'foreground-old-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'foreground-old-user', content: '上一轮回复', timestamp: now } },
    ],
    next_cursor: 'foreground-old-agent', history_cursor: null, result: { status: 'COMPLETED' },
  };
  const runningEvents = {
    events: [
      ...terminalEvents.events,
      { id: 'foreground-running-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'foreground-old-agent', content: '后台继续处理的请求', timestamp: now } },
    ],
    next_cursor: 'foreground-running-user', history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, {
      items: [{ ...conversation, execution_status: runtimeRunning ? 'running' : 'idle' }], next_cursor: null,
    });
    if (path.endsWith('/conversation-activity')) return json(route, {
      running_binding_ids: runtimeRunning ? [conversation.id] : [],
    });
    if (path.endsWith('/hydration')) return json(route, {
      events: terminalEvents,
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: true, execution_status: 'idle' },
    });
    if (path.endsWith('/events')) {
      eventReads += 1;
      return json(route, runtimeRunning ? runningEvents : terminalEvents);
    }
    if (path.endsWith('/input-readiness')) return json(route, {
      ready: !runtimeRunning, execution_status: runtimeRunning ? 'running' : 'idle',
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/foreground-recovery-conversation');
  await expect(page.getByText('上一轮回复', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  const readsBeforeForeground = eventReads;

  runtimeRunning = true;
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
  });

  await expect.poll(() => eventReads).toBeGreaterThan(readsBeforeForeground);
  await expect(page.getByText('后台继续处理的请求', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.locator('[data-conversation-binding-id="foreground-recovery-conversation"] .agent-workspace-conversation-running')).toBeVisible();
});


test('Native terminal readiness overrides a stale activity running projection', async ({ page }) => {
  let authenticated = false;
  const workspace = {
    id: 'terminal-readiness-workspace', display_name: '终态状态工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'terminal-readiness-conversation', display_title: '已完成目标会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const terminalEvents = {
    events: [
      { id: 'terminal-readiness-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '已完成的请求', timestamp: now } },
      { id: 'terminal-readiness-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'terminal-readiness-user', content: '已完成的回复', timestamp: now } },
    ],
    next_cursor: 'terminal-readiness-agent', history_cursor: null, result: { status: 'COMPLETED' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [conversation.id] });
    if (path.endsWith('/hydration')) return json(route, {
      events: terminalEvents,
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: false, execution_status: 'running' },
    });
    if (path.endsWith('/events')) return json(route, terminalEvents);
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/terminal-readiness-conversation');

  await expect(page.getByText('已完成的回复', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0);
  const row = page.locator('[data-conversation-binding-id="terminal-readiness-conversation"]');
  await expect(row.locator('.agent-workspace-conversation-running')).toHaveCount(0);
  await expect(row.locator('.agent-workspace-conversation-unread')).toHaveCount(0);
});

test('Terminal event reconciliation stays silent while formal events catch up', async ({ page }) => {
  let authenticated = false;
  const workspace = {
    id: 'terminal-reconciliation-workspace', display_name: '终态对账工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'terminal-reconciliation-conversation', display_title: '终态对账会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const incompleteEvents = {
    events: [
      { id: 'terminal-reconciliation-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '等待正式回复', timestamp: now } },
    ],
    next_cursor: 'terminal-reconciliation-user', history_cursor: null,
    monitoring: {
      last_event_id: 'terminal-reconciliation-user', last_event_type: 'MESSAGE', last_event_at: now,
      seconds_since_event: 0, stale_after_seconds: 60, possibly_stuck: false, terminal_event_missing: true,
      subagent_count: 0, active_subagents: [],
    },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration') || path.endsWith('/events')) return json(route, path.endsWith('/hydration') ? {
      events: incompleteEvents,
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: true, execution_status: 'finished' },
    } : incompleteEvents);
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'finished' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/terminal-reconciliation-conversation');

  await expect(page.getByText('等待正式回复', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.getByText('运行已结束，正在等待最终结果事件', { exact: true })).toHaveCount(0);
  await expect(page.getByLabel('最终结果事件缺失')).toHaveCount(0);

  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0, { timeout: 12_000 });
  await expect(page.getByLabel('发送 Agent 消息')).toBeEditable();
});

test('Agent session renders a completed long Markdown reply without manual expansion', async ({ page }) => {
  let authenticated = false;
  let eventRequests = 0;
  const workspace = {
    id: 'cache-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversations = ['cache-conversation-a', 'cache-conversation-b'].map((id, index) => ({
    id, display_title: index === 0 ? '缓存会话 A' : '缓存会话 B', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  }));
  const completeEvents = (id: string) => ({
    events: [
      { id: `${id}-user`, event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: `curl --location 'https://example.test/${id}' \\\n--data-urlencoded 'format=json'\n\n第一条含 \`daily\` 的检查\n第二条继续执行\n\n# 检查说明\n\n> 请确认范围\n>\n> 然后继续\n\n$$\nx + y\n$$\n\n1. 检查当前目录\n\n2. 确认检查范围\n\n   - 依赖与版本\n\n   - 配置文件\n\n\`\`\`text\n${'x'.repeat(720)}\n\`\`\`\n\n\`\`\`mermaid\ngraph LR\n  A[开始] --> B[完成]\n\`\`\``, timestamp: now } },
      { id: `${id}-tool`, event_type: 'TOOL_RESULT', payload: { parent_id: `${id}-user`, content: 'x'.repeat(20_000), details: { stdout: 'x'.repeat(20_000) }, timestamp: now } },
      { id: `${id}-assistant`, event_type: 'MESSAGE', payload: { source: 'agent', parent_id: `${id}-tool`, content: `完整回复 ${id}\n\n| 选择 | 项目 | 用途 | Git 地址 |\n| --- | --- | --- | --- |\n| #1 | \`hq-support\` | 同步 Kafka topic | \`https://gitlab.example.test/hq-support\` |\n\n${'完整 Markdown 内容 '.repeat(500)}\n\n${nestedMarkdownSource}`, timestamp: now } },
    ],
    next_cursor: `${id}-head`,
    history_cursor: null,
    result: { status: 'COMPLETED' },
  });

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/events')) {
      eventRequests += 1;
      const id = path.split('/').at(-2)!;
      return json(route, completeEvents(id));
    }
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      const id = path.split('/').at(-1)!;
      return json(route, conversations.find(item => item.id === id));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  // Authenticate outside the workbench, then enter the deep link. This keeps
  // the initial native event read scoped to the conversation under test.
  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/cache-conversation-a');
  await expect(page.getByText('完整回复 cache-conversation-a', { exact: false })).toBeVisible();
  const userContent = page.locator('[data-user-event-id="cache-conversation-a-user"] .conversation-message-content');
  await expect(userContent).toHaveCSS('white-space', 'pre-wrap');
  await expect(userContent.locator('.conversation-markdown')).toHaveCSS('white-space', 'normal');
  await expect(userContent.locator('a')).toHaveAttribute('href', 'https://example.test/cache-conversation-a');
  await expect(userContent).toContainText("\\\n--data-urlencoded 'format=json'");
  const softBreakParagraph = userContent.locator('p').filter({ hasText: '第一条含' });
  await expect(softBreakParagraph).toHaveCSS('white-space', 'pre-line');
  await expect(softBreakParagraph).toContainText('第一条含 daily 的检查\n第二条继续执行');
  await expect(userContent.getByRole('heading', { name: '检查说明' })).toHaveCSS('margin-top', '12px');
  await expect(userContent.locator('blockquote')).toHaveCSS('margin-top', '8px');
  await expect(userContent.locator('.katex-display')).toHaveCSS('margin-top', '8px');
  await expect(userContent.locator('.conversation-formula[data-formula-display="true"]')).toHaveCSS('overflow-x', 'auto');
  const userList = userContent.locator('ol');
  await expect(userList).toHaveCSS('margin-top', '8px');
  await expect(userList).toHaveCSS('padding-left', '0px');
  await expect(userList).toHaveCSS('list-style-position', 'inside');
  await expect(userList.locator('li > p').first()).toHaveCSS('margin-bottom', '0px');
  await expect(userList.locator('ul')).toHaveCSS('margin-top', '4px');
  await expect(userList.locator('ul')).toHaveCSS('padding-left', '24px');
  await expect(userList.locator('ul')).toHaveCSS('list-style-position', 'outside');
  await expect(userContent.locator('.conversation-code-block > pre')).toHaveCSS('overflow-x', 'auto');
  const mermaidHeader = userContent.locator('.conversation-mermaid-header');
  await expect(mermaidHeader).toHaveCSS('flex-wrap', 'wrap');
  await expect(mermaidHeader.locator('.conversation-mermaid-header-actions')).toHaveCSS('flex-wrap', 'wrap');
  await expect(page.getByText('完整 Markdown 内容', { exact: false })).toBeVisible();
  const table = page.locator('.conversation-markdown-table-scroll table');
  await expect(table).toBeVisible();
  await expect(table).toHaveCSS('table-layout', 'fixed');
  await expect(table.getByRole('columnheader', { name: '选择' })).toHaveCSS('overflow-wrap', 'anywhere');
  await expect(table.locator('td').first()).toHaveCSS('overflow-wrap', 'anywhere');
  await expect(page.locator('.conversation-markdown-table-scroll')).toHaveCSS('overflow-x', 'auto');
  const nestedSourceBlock = page.locator('.conversation-code-block').filter({ hasText: '外层源码的后续内容' });
  await expect(nestedSourceBlock).toHaveCount(1);
  await expect(nestedSourceBlock.locator('pre')).toContainText('# 内层标题');
  await expect(nestedSourceBlock.locator('pre')).toContainText('```text');
  await expect(nestedSourceBlock.locator('pre')).toContainText('外层源码的后续内容');
  await expect(page.getByRole('button', { name: '渲染完整消息' })).toHaveCount(0);
  const completedReply = page.locator('.conversation-message.assistant').filter({ hasText: '完整回复 cache-conversation-a' });
  const completedSurface = page.locator('.conversation-surface');
  await completedReply.evaluate(element => { (element as HTMLElement).dataset.focusStabilityMarker = 'stable'; });
  const completedReplyRect = await completedReply.evaluate(element => element.getBoundingClientRect().toJSON());
  const completedScrollTop = await completedSurface.evaluate(element => element.scrollTop);
  const completedEventRequests = eventRequests;
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
  });
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await expect(completedReply).toHaveAttribute('data-focus-stability-marker', 'stable');
  await expect.poll(() => completedReply.evaluate(element => element.getBoundingClientRect().toJSON())).toEqual(completedReplyRect);
  await expect.poll(() => completedSurface.evaluate(element => element.scrollTop)).toBe(completedScrollTop);
  // Focus recovery may reconcile the latest native event window; the completed
  // transcript must stay visually stable regardless of that background read.
  await expect.poll(() => eventRequests).toBeGreaterThanOrEqual(completedEventRequests);
  const composer = page.getByLabel('发送 Agent 消息');
  await expect(composer).toBeEditable();
  await page.getByRole('button', { name: '缓存会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/cache-conversation-b$/);
  await expect(composer).toBeEditable();
  await expect(page.getByText('完整回复 cache-conversation-b', { exact: false })).toBeVisible();

  await page.getByRole('button', { name: '缓存会话 A', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/cache-conversation-a$/);
  await completedSurface.hover();
  const bottomScrollTop = await completedSurface.evaluate(element => element.scrollTop);
  await page.mouse.wheel(0, -600);
  await expect.poll(() => completedSurface.evaluate(element => element.scrollTop)).toBeLessThan(bottomScrollTop);
  const readingScrollTop = await completedSurface.evaluate(element => element.scrollTop);
  await expect(page.getByRole('button', { name: '跳转到最新回复' })).toBeVisible();

  await page.getByRole('button', { name: '缓存会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/cache-conversation-b$/);
  await page.getByRole('button', { name: '缓存会话 A', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/cache-conversation-a$/);
  await expect.poll(() => completedSurface.evaluate(element => element.scrollTop)).toBe(readingScrollTop);
  await expect(page.getByRole('button', { name: '跳转到最新回复' })).toBeVisible();
});

test('Deleting the selected conversation waits for 204 then opens its neighbour', async ({ page }) => {
  let authenticated = false;
  let deleteRequested = false;
  let deleted = false;
  let postDeleteListRequests = 0;
  let releaseDelete: (() => void) | undefined;
  const deleteGate = new Promise<void>(resolve => { releaseDelete = resolve; });
  const workspace = {
    id: 'optimistic-delete-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversations = ['optimistic-delete-a', 'optimistic-delete-b'].map((id, index) => ({
    id, display_title: index === 0 ? '待删除会话' : '下一会话', title_state: 'MANUAL' as const,
    lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: index === 0 ? '2026-09-12T09:31:00Z' : '2026-09-12T09:30:00Z',
    updated_at: now,
  }));

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      if (deleted) postDeleteListRequests += 1;
      return json(route, { items: conversations, next_cursor: null });
    }
    if (path.endsWith('/conversations/optimistic-delete-a') && request.method() === 'DELETE') {
      deleteRequested = true;
      await deleteGate;
      deleted = true;
      return route.fulfill({ status: 204 });
    }
    if (path.endsWith('/events')) {
      const id = path.split('/').at(-2)!;
      return json(route, { events: [], next_cursor: `${id}-head`, history_cursor: null, result: { status: 'COMPLETED' } });
    }
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'delete-model', window_tokens: 128_000, used_tokens: 0, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      const id = path.split('/').at(-1)!;
      return json(route, conversations.find(item => item.id === id));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/optimistic-delete-a');
  await expect(page.getByRole('navigation', { name: '会话页签', exact: true })).toContainText('待删除会话');
  const deletingRow = page.locator('[data-conversation-binding-id="optimistic-delete-a"]');
  await deletingRow.hover();
  await expect(deletingRow.getByRole('button', { name: '归档会话 待删除会话' })).toBeVisible();
  await expect(deletingRow.getByRole('button', { name: '待删除会话', exact: true })).toHaveAttribute('draggable', 'true');
  await expect(deletingRow.locator('.agent-workspace-conversation-select svg')).toBeHidden();
  await deletingRow.click({ button: 'right' });
  await page.getByRole('menuitem', { name: '删除', exact: true }).click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByRole('button', { name: '确认删除', exact: true }).click();

  // The server can return a family 202 even if a child was created after
  // listing. Keep the current entry until the ordinary 204 confirms deletion.
  await expect.poll(() => deleteRequested).toBe(true);
  await expect(page).toHaveURL(/\/agent\/conversations\/optimistic-delete-a$/);
  await expect(deletingRow).toBeVisible();
  releaseDelete?.();
  await expect(page).toHaveURL(/\/agent\/conversations\/optimistic-delete-b$/);
  await expect(page.getByRole('navigation', { name: '会话页签', exact: true })).toContainText('下一会话');
  await expect(page.getByRole('button', { name: '待删除会话', exact: true })).toHaveCount(0);
  await expect(page.getByText('开始一个新的会话', { exact: true })).toHaveCount(0);

  // The first refresh after DELETE can still contain the old page while the
  // server-side list projection catches up. A confirmed deletion stays hidden.
  await expect.poll(() => postDeleteListRequests).toBeGreaterThan(0);
  await expect(page.getByRole('button', { name: '待删除会话', exact: true })).toHaveCount(0);
});

test('Existing conversation composers keep text and attachments isolated', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'composer-scope-workspace', display_name: '输入隔离工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = ['composer-scope-a', 'composer-scope-b'].map((id, index) => ({
    id, display_title: `输入会话 ${String.fromCharCode(65 + index)}`, title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  }));
  const attachmentPath = (bindingId: string) => `/runtime/workspace/project/.uploads/${bindingId}.png`;

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const { pathname: path, searchParams } = new URL(request.url());
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/attachments/uploads') && request.method() === 'POST') {
      const bindingId = path.split('/').at(-3)!;
      return json(route, { upload_id: bindingId, chunk_size: 262_144, uploaded_parts: [] }, 201);
    }
    if (path.endsWith('/parts/0') && request.method() === 'PUT') return route.fulfill({ status: 200 });
    if (path.endsWith('/complete') && request.method() === 'POST') {
      const bindingId = path.split('/').at(-2)!;
      return json(route, {
        filename: `${bindingId}.png`, mime_type: 'image/png', byte_size: previewPng.length,
        path: attachmentPath(bindingId), image_data_url: `data:image/png;base64,${previewPng.toString('base64')}`,
      }, 201);
    }
    if (path.endsWith('/workspace/file') && searchParams.get('include_hidden') === 'true'
      && conversations.some(({ id }) => searchParams.get('binding_id') === id && searchParams.get('path') === attachmentPath(id))) {
      return route.fulfill({ status: 200, contentType: 'image/png', body: previewPng });
    }
    if (path.endsWith('/hydration')) {
      return json(route, {
        events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } },
        context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
        readiness: { ready: true, execution_status: 'idle' },
      });
    }
    if (path.endsWith('/events')) return json(route, { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/composer-scope-a');
  const composer = page.getByLabel('发送 Agent 消息');
  const attachment = (name: string) => page.locator('.agent-composer').getByTitle(`预览附件：${name}.png`);
  const imageA = attachment('composer-scope-a').locator('img');

  await composer.fill('只属于会话 A 的草稿');
  await page.getByLabel('上传附件').setInputFiles({ name: 'composer-scope-a.png', mimeType: 'image/png', buffer: previewPng });
  await expect(imageA).toHaveJSProperty('naturalWidth', 1);

  await page.getByRole('button', { name: '输入会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/composer-scope-b$/);
  await expect(composer).toHaveValue('');
  await expect(page.locator('.agent-composer .agent-attachments')).toHaveCount(0);

  await composer.fill('只属于会话 B 的草稿');
  await page.getByLabel('上传附件').setInputFiles({ name: 'composer-scope-b.png', mimeType: 'image/png', buffer: previewPng });
  await expect(attachment('composer-scope-b')).toBeVisible();

  await page.getByRole('button', { name: '输入会话 A', exact: true }).click();
  await expect(composer).toHaveValue('只属于会话 A 的草稿');
  await expect(imageA).toHaveJSProperty('naturalWidth', 1);
  await expect(attachment('composer-scope-b')).toHaveCount(0);

  // A reload removes the in-memory upload response and forces the file API path.
  await page.reload();
  await expect(composer).toHaveValue('只属于会话 A 的草稿');
  await expect(imageA).toHaveAttribute('src', /\/workspace\/file\?/);
  await expect(imageA).toHaveJSProperty('naturalWidth', 1);

  await page.getByRole('button', { name: '输入会话 B', exact: true }).click();
  await expect(composer).toHaveValue('只属于会话 B 的草稿');
  await expect(attachment('composer-scope-b').locator('img')).toHaveJSProperty('naturalWidth', 1);
  await expect(attachment('composer-scope-a')).toHaveCount(0);
});


test('Sidebar chat tabs stay isolated to their source conversation', async ({ page }) => {
  let authenticated = false;
  let sidebarLookups = 0;
  const workspace = { id: 'sidebar-chat-scope-workspace', display_name: '侧边聊天隔离工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = ['sidebar-chat-scope-a', 'sidebar-chat-scope-b'].map((id, index) => ({
    id, display_title: `侧边聊天会话 ${String.fromCharCode(65 + index)}`, title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  }));

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/hydration')) return json(route, {
      events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
      readiness: { ready: true, execution_status: 'idle' },
    });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/model-providers')) return json(route, [{
      id: 'test-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true }],
    }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.endsWith('/sidebar') && request.method() === 'GET') {
      sidebarLookups += 1;
      return json(route, { error: { code: 'AGENT_SIDEBAR_NOT_FOUND', message: '侧边聊天不存在' } }, 404);
    }
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/sidebar-chat-scope-a');
  await page.locator('.agent-workspace-new-tab-trigger').click();
  await page.locator('.agent-workspace-tab-launcher.active').getByRole('button', { name: '侧边聊天', exact: true }).click();
  await expect(page.getByRole('region', { name: '侧边聊天' })).toBeVisible();
  await expect(page.getByText('向主会话追问', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '打开侧边聊天', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '删除会话', exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: '侧边聊天会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/sidebar-chat-scope-b$/);
  await expect(page.locator('.agent-workspace-drawer')).toHaveClass(/summary-open/);
  await expect(page.getByRole('region', { name: '侧边聊天' })).toHaveCount(0);

  await page.getByRole('button', { name: '侧边聊天会话 A', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/sidebar-chat-scope-a$/);
  await expect(page.locator('.agent-workspace-drawer')).toHaveClass(/tools-open/);
  await expect(page.getByRole('region', { name: '侧边聊天' })).toBeVisible();
  const pane = page.getByRole('region', { name: '侧边聊天' });
  const draft = pane.getByRole('textbox', { name: '发送侧边聊天消息' });
  const lookupsBeforeTyping = sidebarLookups;
  await draft.pressSequentially('draft changes stay local');
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  expect(sidebarLookups).toBe(lookupsBeforeTyping);
  await draft.fill('收起后仍保留的侧边草稿');
  await page.getByRole('button', { name: '侧边聊天会话 B', exact: true }).click();
  await page.getByRole('button', { name: '侧边聊天会话 A', exact: true }).click();
  await expect(draft).toHaveValue('收起后仍保留的侧边草稿');
  const tabs = page.locator('.agent-workspace-tabs > div');
  const count = await tabs.count();
  await page.getByLabel('隐藏工作区工具').click();
  await expect(pane).toBeHidden();
  await expect(page.locator('.agent-workspace-drawer')).toHaveClass(/summary-open/);
  await page.getByRole('button', { name: '侧边聊天会话 B', exact: true }).click();
  await page.getByRole('button', { name: '侧边聊天会话 A', exact: true }).click();
  await expect(page.locator('.agent-workspace-drawer')).toHaveClass(/summary-open/);
  await page.locator('.agent-workspace-new-tab-trigger.has-tabs').click();
  await expect(pane).toBeVisible();
  await expect(tabs).toHaveCount(count);
  // The conversation switch may remount its own pane; the hide operation
  // itself must preserve the current composer and active tab.
  await draft.fill('隐藏期间保留，不创建新聊天');
  await page.getByLabel('隐藏工作区工具').click();
  await page.locator('.agent-workspace-new-tab-trigger.has-tabs').click();
  await expect(draft).toHaveValue('隐藏期间保留，不创建新聊天');
  await expect(page.locator('.agent-workspace-tabs > div.active')).toContainText('侧边聊天');
  await page.getByRole('button', { name: '关闭侧边聊天页签', exact: true }).click();
  await expect(pane).toHaveCount(0);
  await page.locator('.agent-workspace-new-tab-trigger').click();
  await page.locator('.agent-workspace-tab-launcher.active').getByRole('button', { name: '侧边聊天', exact: true }).click();
  await expect(page.getByRole('region', { name: '侧边聊天' }).getByRole('textbox', { name: '发送侧边聊天消息' })).toHaveValue('');
});


test('Workspace top bar shows one button that is "+" without tabs and the tab count with tabs', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'tab-count-workspace', display_name: '页签计数工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = { id: 'tab-count-conversation', display_title: '页签计数会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now };
  const hydration = { events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'test-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true }] }]);
    if (path.endsWith('/hydration')) return json(route, hydration);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });
  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);
  const actions = page.getByLabel('工作台操作');
  const trigger = actions.locator('.agent-workspace-new-tab-trigger');
  await expect(trigger).toHaveCount(1);
  await expect(trigger).toHaveAccessibleName('新建工作区页签');
  await expect(trigger.locator('svg')).toHaveCount(1);
  // The separate "restore tools" button no longer exists.
  await expect(actions.getByRole('button', { name: '显示工作区工具' })).toHaveCount(0);

  await trigger.click();
  await page.getByLabel('隐藏工作区工具').click();
  await expect(trigger).toHaveClass(/has-tabs/);
  await expect(trigger).toHaveText('1');
  await expect(trigger).toHaveAccessibleName('打开工作区工具（1 个页签）');
  await expect(actions.locator('button')).toHaveCount(2);
  await trigger.click();
  await expect(page.locator('.agent-workspace-drawer')).not.toHaveClass(/summary-open/);
});

test('Goal loop follow-up renders as one visible event inside the same turn, not as a user bubble', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'goal-followup-workspace', display_name: '目标追问工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = { id: 'goal-followup-conversation', display_title: '目标追问会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now };
  const missing = '已找到应用级构建历史接口；但 hq-support 的分支仅来自用户说明，未经构建记录验证。';
  const template = 'The goal is NOT yet complete (audit iteration 1).\nOutstanding: ' + missing + '\n\nInspect the real current state of the workspace.';
  const message = (id: string, source: string, parent: string, content: string, extra: Record<string, unknown> = {}) =>
    ({ id, event_type: 'MESSAGE', payload: { source, parent_id: parent, content, timestamp: now, ...extra } });
  const stampFor: Record<string, string> = {};
  const tool = (id: string, parent: string, command: string) => ({ id, event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: parent, action_id: id, tool_call_id: `${id}-call`, tool_name: 'terminal', event_name: 'TerminalAction', summary: command, content: command, timestamp: stampFor[id] ?? now } });
  const toolResult = (id: string, parent: string) => ({ id, event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: parent, action_id: parent, tool_call_id: `${parent}-call`, tool_name: 'terminal', event_name: 'TerminalObservation', content: 'ok', timestamp: stampFor[id] ?? now } });
  const goalState = { id: 'goal-state', event_type: 'STATE', payload: { source: 'environment', parent_id: 'round-1-reply', goal_status: { active: true, status: 'running', iteration: 1, max_iterations: 3, objective: '找到应用对应的测试分支', verdict: { score: 0.8, complete: false, missing } }, timestamp: now } };
  // Round 1: 0s-351s, the Judge follow-up lands at 361s, round 2 ends at 418s (6m58s in total).
  const stamp = (offset: number) => new Date(Date.parse('2026-11-03T10:34:46Z') + offset * 1000).toISOString();
  stampFor['round-1-tool'] = stamp(10); stampFor['round-1-obs'] = stamp(11); stampFor['round-2-tool'] = stamp(365); stampFor['round-2-obs'] = stamp(366);
  const events = [
    message('goal-start', 'user', '__root__', '找到应用对应的测试分支', { timestamp: stamp(0) }),
    tool('round-1-tool', 'goal-start', '第一轮：查询构建历史'), toolResult('round-1-obs', 'round-1-tool'),
    // Not final: the Judge sends another round, so this reply is only progress.
    message('round-1-reply', 'agent', 'round-1-obs', '第一轮结论：已验证五个应用。', { final_reply: false, timestamp: stamp(351) }),
    goalState,
    // Written by OpenHands' Goal loop after a failed audit; the platform marks it.
    message('judge-followup', 'user', 'round-1-reply', template, { timestamp: stamp(361), goal_followup: { iteration: 1, max_iterations: 3, missing } }),
    tool('round-2-tool', 'judge-followup', '第二轮：补充核验依赖库'), toolResult('round-2-obs', 'round-2-tool'),
    message('round-2-reply', 'agent', 'round-2-obs', '第二轮：已补充 hq-support 的构建记录证据。', { final_reply: true, timestamp: stamp(418) }),
    { id: 'goal-done', event_type: 'STATE', payload: { source: 'environment', parent_id: 'round-2-reply', goal_status: { active: false, status: 'complete', iteration: 2, max_iterations: 3, objective: '找到应用对应的测试分支', verdict: { score: 1, complete: true, missing: '' } }, timestamp: now } },
  ];
  const hydration = {
    events: { events, next_cursor: 'round-2-reply', history_cursor: null, result: { status: 'COMPLETED' } },
    context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
    readiness: { ready: true, execution_status: 'idle' },
  };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, []);
    if (path.endsWith('/hydration')) return json(route, hydration);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });
  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);

  const surface = page.locator('.conversation-surface');
  // Only the goal the person typed is a user bubble; the Judge follow-up is not.
  await expect(surface.locator('.conversation-message.user')).toHaveCount(1);
  await expect(surface.locator('.conversation-message.user')).toContainText('找到应用对应的测试分支');
  await expect(surface.getByText('The goal is NOT yet complete')).toHaveCount(0);

  // One light line like a task-list entry (no card); the Outstanding stays folded until opened.
  // The whole goal is one process, so open it first: rounds are events inside it.
  const groups = surface.locator('.conversation-activity-group, .conversation-process-summary');
  await expect(groups).toHaveCount(1);
  // The header is the goal's total time, first event to the final reply.
  await expect(groups.first().locator('summary').first()).toContainText('6分钟58秒');
  if (!(await groups.first().evaluate(element => (element as HTMLDetailsElement).open))) await groups.first().locator('summary').first().click();
  const followup = groups.locator('.conversation-goal-round[data-goal-followup-event-id="judge-followup"]');
  await expect(followup).toBeVisible();
  await expect(followup.locator('summary')).toContainText('目标未达成 · 第 1 轮追问');
  // The round that just ended keeps its own time on the divider.
  await expect(followup.locator('summary')).toContainText('上一轮 5分钟51秒');
  await expect(followup).not.toHaveAttribute('open', '');
  await expect(surface.getByText('Judge 判定')).toHaveCount(0);
  await followup.locator('summary').click();
  await expect(followup.locator('p')).toContainText(missing);
  await expect(followup).not.toContainText('Inspect the real current state');

  // Rounds are inside the one process; only the final reply stays outside it.
  await expect(surface.locator('.conversation-turn')).toHaveCount(1);
  await expect(groups.getByText('第一轮结论：已验证五个应用。')).toBeVisible();
  await expect(groups.getByText('第一轮：查询构建历史').first()).toBeVisible();
  await expect(groups.getByText('第二轮：补充核验依赖库').first()).toBeVisible();
  await expect(surface.locator('.conversation-message.assistant')).toHaveCount(1);
  await expect(surface.locator('.conversation-message.assistant')).toContainText('第二轮：已补充 hq-support 的构建记录证据。');
});

test('A recovered gateway error does not split the process into two blocks', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'reconnect-workspace', display_name: '重连工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = { id: 'reconnect-conversation', display_title: '重连会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now };
  const action = (id: string, parent: string, command: string) => ({ id, event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: parent, action_id: id, tool_call_id: `${id}-call`, tool_name: 'terminal', event_name: 'TerminalAction', summary: command, content: command, timestamp: now } });
  const result = (id: string, parent: string) => ({ id, event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: parent, action_id: parent, tool_call_id: `${parent}-call`, tool_name: 'terminal', event_name: 'TerminalObservation', content: 'ok', timestamp: now } });
  const events = [
    { id: 'user-1', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '继续', timestamp: now } },
    action('act-1', 'user-1', '检查凭据配置'), result('obs-1', 'act-1'),
    // A transient gateway failure that FlowWeave recovers from by resuming.
    { id: 'gateway-error', event_type: 'ERROR', payload: { source: 'environment', source_type: 'ConversationErrorEvent', parent_id: 'obs-1', content: 'BadGatewayError', error_code: 'BadGatewayError', classification: { kind: 'transient', retryable: true }, timestamp: now } },
    // After the resume the new action is parented on the error event.
    action('act-2', 'gateway-error', '重新读取仓库配置'), result('obs-2', 'act-2'),
  ];
  const hydration = { events: { events, next_cursor: 'obs-2', history_cursor: null, result: null }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: false, execution_status: 'running' } };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, []);
    if (path.endsWith('/hydration')) return json(route, hydration);
    if (path.endsWith('/resume') && request.method() === 'POST') return json(route, { accepted: true }, 202);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });
  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);

  const surface = page.locator('.conversation-surface');
  await expect(surface.locator('.conversation-message.user')).toContainText('继续');
  // Both actions belong to one continuous process, in one turn.
  await expect(surface.locator('.conversation-turn')).toHaveCount(1);
  await expect(surface.locator('.conversation-activity-group, .conversation-process-summary')).toHaveCount(1);
  // Exactly one process group holds both rounds of work (not one per round).
  const group = surface.locator('.conversation-activity-group, .conversation-process-summary');
  await expect(group).toHaveCount(1);
  await expect(group.locator('.conversation-activity-row.tool')).toHaveCount(2);
});

test('Goal loop keeps showing progress between rounds instead of settling into a final state', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'goal-gap-workspace', display_name: '目标回合间隙工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = { id: 'goal-gap-conversation', display_title: '目标回合间隙会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now };
  const missing = '尚未验证依赖库分支';
  // Round 1 is over and the Judge's verdict is already written, but the run reads
  // finished/idle and the follow-up has not been sent yet.
  const events = [
    { id: 'goal-start', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '找到测试分支', timestamp: now } },
    { id: 'round-1-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'goal-start', content: '第一轮结论', final_reply: false, timestamp: now } },
    { id: 'goal-audit', event_type: 'STATE', payload: { source: 'environment', parent_id: 'round-1-reply', goal_status: { active: true, status: 'running', iteration: 1, max_iterations: 3, objective: '找到测试分支', verdict: { score: 0.8, complete: false, missing } }, timestamp: now } },
  ];
  const hydration = { events: { events, next_cursor: 'round-1-reply', history_cursor: null, result: { status: 'COMPLETED' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, []);
    if (path.endsWith('/hydration')) return json(route, hydration);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });
  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);

  const surface = page.locator('.conversation-surface');
  // The round's reply is shown, but it is not a final reply and the goal is still going.
  await expect(surface.getByText('第一轮结论')).toBeVisible();
  await expect(surface.locator('.conversation-process-divider')).toHaveCount(0);
  await expect(surface.getByRole('status', { name: /目标进行中 · 第 2 \/ 3 轮/ })).toBeVisible();
});

for (const scenario of [
  { name: 'running', status: 'running', active: true, button: '暂停目标', action: 'STOP' },
  { name: 'paused', status: 'interrupted', active: false, button: '继续目标', action: 'RESUME' },
  // OpenHands cannot resume a goal that hit its round cap, so continuing starts the same objective again.
  { name: 'capped', status: 'capped', active: false, button: '继续目标', action: 'START' },
] as const) {
  test(`Goal status bar offers the right control when the goal is ${scenario.name}`, async ({ page }) => {
    let authenticated = false;
    let control: Record<string, unknown> | undefined;
    const workspace = { id: 'goal-control-workspace', display_name: '目标控制工作区', desired_state: 'RUNNING', updated_at: now };
    const conversation = { id: 'goal-control-conversation', display_title: '目标控制会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now };
    const events = [
      { id: 'goal-start', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '找到测试分支', timestamp: now } },
      { id: 'round-1-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'goal-start', content: '第一轮结论', final_reply: false, timestamp: now } },
      { id: 'goal-state', event_type: 'STATE', payload: { source: 'environment', parent_id: 'round-1-reply', goal_status: { active: scenario.active, status: scenario.status, iteration: 1, max_iterations: 3, objective: '找到测试分支', verdict: { score: 0.8, complete: false, missing: '还缺依赖库' } }, timestamp: now } },
      { id: 'judge-followup', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'round-1-reply', content: 'Outstanding: 还缺依赖库', goal_followup: { iteration: 1, max_iterations: 3, missing: '还缺依赖库' }, timestamp: now } },
      { id: 'round-2-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'judge-followup', content: '第二轮结论', final_reply: !scenario.active, timestamp: now } },
    ];
    const hydration = { events: { events, next_cursor: 'round-2-reply', history_cursor: null, result: { status: scenario.active ? 'RUNNING' : 'COMPLETED' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: !scenario.active, execution_status: scenario.active ? 'running' : 'idle' } };
    await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
    await page.route('**/api/v1/**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
      if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
      if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
      if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
      if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
      if (path.endsWith('/model-providers')) return json(route, []);
      if (path.endsWith('/hydration')) return json(route, hydration);
      if (path.endsWith('/goal') && request.method() === 'POST') { control = request.postDataJSON() as Record<string, unknown>; return json(route, { accepted: true }, 202); }
      if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
      if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
      if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
      if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
      return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
    });
    await page.goto('/');
    await login(page);
    await page.goto(`/agent/conversations/${conversation.id}`);

    const status = page.locator('.conversation-goal-status');
    await expect(status).toBeVisible();
    await status.getByRole('button', { name: scenario.button }).click();
    await expect.poll(() => control?.action).toBe(scenario.action);
    if (scenario.action === 'START') expect(control?.objective).toBe('找到测试分支');
    // A running goal can only be paused; a stopped one can also be removed.
    await expect(status.getByRole('button', { name: '移除目标' })).toHaveCount(scenario.active ? 0 : 1);
  });
}

test('Goal status bar lists the rounds and removing a stopped goal allows a new one', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'goal-rounds-workspace', display_name: '目标轮次工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = { id: 'goal-rounds-conversation', display_title: '目标轮次会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now };
  // Round 1 took 5m51s, the Judge needed 10s, round 2 took 57s.
  const at = (offsetSeconds: number) => new Date(Date.parse('2026-11-03T10:34:46Z') + offsetSeconds * 1000).toISOString();
  const events = [
    { id: 'goal-start', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '找到测试分支', timestamp: at(0) } },
    { id: 'round-1-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'goal-start', content: '第一轮结论', final_reply: false, timestamp: at(351) } },
    { id: 'goal-state', event_type: 'STATE', payload: { source: 'environment', parent_id: 'round-1-reply', goal_status: { active: false, status: 'interrupted', iteration: 1, max_iterations: 3, objective: '找到测试分支', verdict: { score: 0.8, complete: false, missing: '还缺依赖库' } }, timestamp: at(360) } },
    { id: 'judge-followup', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'round-1-reply', content: 'Outstanding', goal_followup: { iteration: 1, max_iterations: 3, missing: '还缺依赖库' }, timestamp: at(361) } },
    { id: 'round-2-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'judge-followup', content: '第二轮结论', final_reply: true, timestamp: at(418) } },
  ];
  const hydration = { events: { events, next_cursor: 'round-2-reply', history_cursor: null, result: { status: 'COMPLETED' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, []);
    if (path.endsWith('/hydration')) return json(route, hydration);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });
  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);

  const status = page.locator('.conversation-goal-status');
  await expect(status).toContainText('目标已暂停');
  // Nothing opens on click: the details appear on hover, as the goal text plus every round.
  const detail = status.getByRole('group', { name: '目标详情' });
  await expect(detail).toBeHidden();
  await status.getByRole('button', { name: /目标已暂停/ }).hover();
  await expect(detail).toBeVisible();
  await expect(detail).toContainText('找到测试分支');
  // The goal message is round 1 and the goal text already jumps to it, so only the
  // follow-ups are rows: a number, then the Judge's Outstanding cut with an ellipsis.
  const rounds = detail.getByRole('listitem');
  await expect(rounds).toHaveCount(1);
  await expect(rounds.nth(0).locator('.conversation-goal-round-number')).toHaveText('1');
  await expect(rounds.nth(0).locator('.conversation-goal-round-text')).toHaveText('还缺依赖库');
  await expect(rounds.nth(0)).not.toContainText('第 1 轮');
  await expect(rounds.nth(0)).toContainText('57秒');
  // The first round's time stays, next to the goal text, without a row of its own.
  await expect(detail.locator('.conversation-goal-detail-objective')).toContainText('首轮 5分51秒');
  await expect(page.getByRole('dialog', { name: '目标轮次' })).toHaveCount(0);

  // The goal text jumps to the goal message; a round jumps to where that round starts.
  const goalMessage = page.locator('[data-conversation-event-id="goal-start"]');
  await detail.getByRole('button', { name: '定位目标消息' }).click();
  await expect(goalMessage).toHaveClass(/conversation-search-target/);
  await status.getByRole('button', { name: /目标已暂停/ }).hover();
  await detail.getByRole('button', { name: '定位第 1 轮追问' }).click();
  await expect(page.locator('[data-conversation-event-id="judge-followup"]')).toHaveClass(/conversation-search-target/);

  // Each control icon is centred inside its square background.
  const control = status.getByRole('button', { name: '移除目标' });
  const box = await control.boundingBox();
  const icon = await control.locator('svg').boundingBox();
  expect(box && icon).toBeTruthy();
  expect(Math.abs((icon!.x + icon!.width / 2) - (box!.x + box!.width / 2))).toBeLessThan(0.75);
  expect(Math.abs((icon!.y + icon!.height / 2) - (box!.y + box!.height / 2))).toBeLessThan(0.75);

  // Removing the stopped goal returns the bar to "set a new goal".
  await status.getByRole('button', { name: '移除目标' }).click();
  await expect(page.locator('.conversation-goal-status')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '目标模式' })).toBeVisible();
});

test('Locating a round of a finished goal opens its folded process and shows that round', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'goal-locate-workspace', display_name: '目标定位工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = { id: 'goal-locate-conversation', display_title: '目标定位会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now };
  const at = (offsetSeconds: number) => new Date(Date.parse('2026-11-03T10:34:46Z') + offsetSeconds * 1000).toISOString();
  const tool = (id: string, parent: string, command: string, offset: number) => ({ id, event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: parent, action_id: id, tool_call_id: `${id}-call`, tool_name: 'terminal', event_name: 'TerminalAction', summary: command, content: command, timestamp: at(offset) } });
  const result = (id: string, parent: string, offset: number) => ({ id, event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: parent, action_id: parent, tool_call_id: `${parent}-call`, tool_name: 'terminal', event_name: 'TerminalObservation', content: 'ok', timestamp: at(offset) } });
  // A long final answer pushes the folded process far above the composer, as in real use.
  const longAnswer = Array.from({ length: 60 }, (_, index) => `结论第 ${index + 1} 行：已核对。`).join('\n\n');
  // Like a real goal: many tool calls in each round (43 process items in all), so the
  // process is tall once opened and the page height changes when it unfolds.
  const manyTools = (round: number, parent: string, from: number) => Array.from({ length: 20 }, (_, index) => {
    const id = `r${round}-tool-${index}`;
    const before: string = index === 0 ? parent : `r${round}-obs-${index - 1}`;
    return [tool(id, before, `第${round}轮：命令 ${index + 1}`, from + index * 2), result(`r${round}-obs-${index}`, id, from + index * 2 + 1)];
  }).flat();
  const events = [
    { id: 'goal-start', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '找到测试分支', timestamp: at(0) } },
    ...manyTools(1, 'goal-start', 10),
    { id: 'round-1-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'r1-obs-19', content: '第一轮结论', final_reply: false, timestamp: at(351) } },
    { id: 'goal-audit', event_type: 'STATE', payload: { source: 'environment', parent_id: 'round-1-reply', goal_status: { active: true, status: 'running', iteration: 1, max_iterations: 3, objective: '找到测试分支', verdict: { score: 0.8, complete: false, missing: '还缺依赖库' } }, timestamp: at(360) } },
    { id: 'judge-followup', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'round-1-reply', content: 'Outstanding', goal_followup: { iteration: 1, max_iterations: 3, missing: '还缺依赖库' }, timestamp: at(361) } },
    ...manyTools(2, 'judge-followup', 365),
    { id: 'round-2-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'r2-obs-19', content: longAnswer, final_reply: true, timestamp: at(418) } },
    { id: 'goal-done', event_type: 'STATE', payload: { source: 'environment', parent_id: 'round-2-reply', goal_status: { active: false, status: 'complete', iteration: 2, max_iterations: 3, objective: '找到测试分支', verdict: { score: 1, complete: true, missing: '' } }, timestamp: at(420) } },
  ];
  const hydration = { events: { events, next_cursor: 'round-2-reply', history_cursor: null, result: { status: 'COMPLETED' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, []);
    if (path.endsWith('/hydration')) return json(route, hydration);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });
  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);

  const surface = page.locator('.conversation-surface');
  const status = page.locator('.conversation-goal-status');
  await expect(status).toContainText('目标已验收通过');
  // The finished goal is folded: its rounds are not on screen until located.
  await expect(surface.locator('[data-goal-followup-event-id="judge-followup"]')).toBeHidden();

  const detail = status.getByRole('group', { name: '目标详情' });
  const locate = async (name: string) => {
    await status.getByRole('button', { name: /目标已验收通过/ }).hover();
    await expect(detail).toBeVisible();
    await status.getByRole('button', { name }).click();
    // A jump closes the card at once, and it stays closed after the pointer leaves.
    await expect(detail).toBeHidden();
    await page.mouse.move(5, 300);
    await expect(detail).toBeHidden();
  };
  // The same sequence a person tries: round 1, round 2, round 1 again, then the goal text.
  // Every jump must land on its target, open the folded process and highlight it.
  const expectLanded = async (selector: string) => {
    const target = page.locator(selector);
    await expect(target).toBeVisible();
    await expect(target).toBeInViewport();
    await expect(target).toHaveClass(/conversation-search-target/);
  };

  await locate('定位目标消息');
  await expectLanded('[data-conversation-event-id="goal-start"]');
  await locate('定位第 1 轮追问');
  await expectLanded('[data-goal-followup-event-id="judge-followup"]');
  await locate('定位目标消息');
  await expectLanded('[data-conversation-event-id="goal-start"]');
  await locate('定位目标消息');
  await expectLanded('[data-conversation-event-id="goal-start"]');
  // A later jump to a round still works once the process is open.
  await locate('定位第 1 轮追问');
  await expectLanded('[data-goal-followup-event-id="judge-followup"]');
});

test('MCP event row shows its server name in full, joined to the icon', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'mcp-name-workspace', display_name: 'MCP 名称工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = { id: 'mcp-name-conversation', display_title: 'MCP 名称会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now };
  // A long server name: it must not be cut with an ellipsis (the old 11em cap did).
  const toolName = 'flowweave-reference-history_read_referenced_conversation';
  const events = [
    { id: 'user-1', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '读取会话', timestamp: now } },
    { id: 'mcp-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'user-1', action_id: 'mcp-action', tool_call_id: 'mcp-call', tool_name: toolName, event_name: 'MCPToolAction', summary: '读取授权会话中的分支映射尝试', content: '读取', timestamp: now } },
    { id: 'mcp-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'mcp-action', action_id: 'mcp-action', tool_call_id: 'mcp-call', tool_name: toolName, event_name: 'MCPToolObservation', content: 'ok', timestamp: now } },
    { id: 'reply-1', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'mcp-result', content: '已读取', final_reply: false, timestamp: now } },
  ];
  const hydration = { events: { events, next_cursor: 'reply-1', history_cursor: null, result: { status: 'RUNNING' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: false, execution_status: 'running' } };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, []);
    if (path.endsWith('/hydration')) return json(route, hydration);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });
  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);

  const row = page.locator('.conversation-tool-detail[data-tool-kind="mcp"]');
  await expect(row).toBeVisible();
  const badge = row.locator(':scope > summary > .conversation-mcp-badge');
  // Icon and name are one unit; the name is complete (not clipped) and uses the tool accent.
  await expect(badge.locator('svg')).toBeVisible();
  const name = badge.locator(':scope > span');
  await expect(name).toHaveText('flowweave-reference-history');
  expect(await name.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
  expect(await name.evaluate(element => getComputedStyle(element).textOverflow)).not.toBe('ellipsis');
  const colors = await badge.evaluate(element => ({
    badge: getComputedStyle(element).color,
    icon: getComputedStyle(element.querySelector('svg')!).color,
    name: getComputedStyle(element.querySelector(':scope > span')!).color,
  }));
  expect(colors.icon).toBe(colors.badge);
  expect(colors.name).toBe(colors.badge);
  // No separate tinted capsule around the name.
  expect(await name.evaluate(element => getComputedStyle(element).backgroundColor)).toBe('rgba(0, 0, 0, 0)');
});

test('Sidebar chat can cancel its first message while it is being created and keeps the text', async ({ page }) => {
  let authenticated = false;
  let cancelled = 0;
  let releaseCreate: (() => void) | undefined;
  const createHeld = new Promise<void>(resolve => { releaseCreate = resolve; });
  const workspace = { id: 'sidebar-reference-workspace', display_name: '侧边引用工作区', desired_state: 'RUNNING', updated_at: now };
  const source = {
    id: 'sidebar-reference-source', display_title: '引用来源会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true,
    execution_status: 'idle', created_at: now, updated_at: now,
  };
  const other = { ...source, id: 'sidebar-reference-other', display_title: '其他引用来源会话' };
  const sidebar = { ...source, id: 'sidebar-reference-draft', display_title: '侧边临时聊天' };
  const selectedText = '这段文字应作为侧边提问的会话引用。';
  const sourceHydration = {
    events: {
      events: [
        { id: 'sidebar-reference-source-event', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: '__root__', content: selectedText, timestamp: now } },
        { id: 'sidebar-reference-followup', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'sidebar-reference-source-event', content: '继续展开', timestamp: now } },
        { id: 'sidebar-reference-latest', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'sidebar-reference-followup', content: Array.from({ length: 240 }, (_, index) => `后续内容 ${index}：这是一段足够长的正式回复，用来确保引用来源已经滚出可视区域。`).join('\n\n'), timestamp: now } },
      ],
      next_cursor: 'sidebar-reference-latest', history_cursor: null, result: { status: 'COMPLETED' },
    },
    context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
    readiness: { ready: true, execution_status: 'idle' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [source, other], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'test-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true, supported_reasoning_efforts: [] }] }]);
    if (path.includes(other.id) && path.endsWith('/hydration')) return json(route, { ...sourceHydration, events: { ...sourceHydration.events, events: [{ id: 'other-reference-event', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: '__root__', content: '另一个会话的正式回复。', timestamp: now } }] } });
    if (path.endsWith('/hydration')) return json(route, path.includes(sidebar.id) ? { ...sourceHydration, events: { ...sourceHydration.events, events: [] } } : sourceHydration);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversation-bootstraps/') && path.endsWith('/cancel')) { cancelled += 1; releaseCreate?.(); return json(route, { cancelled: true }); }
    if (path.endsWith('/sidebar') && request.method() === 'POST') {
      await createHeld;
      return json(route, { error: { code: 'AGENT_MESSAGE_CANCELLED', message: '已取消发送，消息已回到发送框' } }, 409);
    }
    if (path.includes('/sidebars/')) return json(route, { binding_id: sidebar.id, source_binding_id: source.id, expires_at: new Date(Date.now() + 3_600_000).toISOString(), expired: false });
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, path.includes(sidebar.id) ? sidebar : path.includes(other.id) ? other : source);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${source.id}`);
  await page.locator('.agent-workspace-new-tab-trigger').click();
  await page.locator('.agent-workspace-tab-launcher.active').getByRole('button', { name: '侧边聊天', exact: true }).click();
  const sidebarPane = page.getByRole('region', { name: '侧边聊天' });
  const composer = sidebarPane.getByRole('textbox', { name: '发送侧边聊天消息' });
  await composer.fill('请先别发出去');
  await sidebarPane.getByRole('button', { name: '发送侧边聊天消息' }).click();

  // The optimistic message is visible immediately, while the composer transfers
  // the draft out of the editable state until a cancellation restores it.
  await expect(sidebarPane.locator('.conversation-surface').getByText('请先别发出去')).toBeVisible();
  await expect(composer).toHaveValue('');
  await expect(sidebarPane.getByText('正在提交消息')).toBeVisible();
  await sidebarPane.getByRole('button', { name: '取消发送' }).click();

  await expect.poll(() => cancelled).toBe(1);
  await expect(composer).toHaveValue('请先别发出去');
  await expect(sidebarPane.getByText('正在提交消息')).toHaveCount(0);
  await expect(sidebarPane.getByRole('alert')).toHaveCount(0);
  await expect(sidebarPane.getByRole('button', { name: '发送侧边聊天消息' })).toBeEnabled();
});

test('Sidebar chat keeps a selected conversation reference on its first message', async ({ page }) => {
  let authenticated = false;
  let firstMessage: Record<string, unknown> | undefined;
  const workspace = { id: 'sidebar-reference-workspace', display_name: '侧边引用工作区', desired_state: 'RUNNING', updated_at: now };
  const source = {
    id: 'sidebar-reference-source', display_title: '引用来源会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true,
    execution_status: 'idle', created_at: now, updated_at: now,
  };
  const other = { ...source, id: 'sidebar-reference-other', display_title: '其他引用来源会话' };
  const sidebar = { ...source, id: 'sidebar-reference-draft', display_title: '侧边临时聊天' };
  const selectedText = 'SELECT id\nFROM example\nLIMIT 10;';
  const sourceHydration = {
    events: {
      events: [
        { id: 'sidebar-reference-source-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '给出查询示例', timestamp: now } },
        { id: 'sidebar-reference-source-event', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'sidebar-reference-source-user', content: `\`\`\`sql\n${selectedText}\n\`\`\`\n\n${Array.from({ length: 240 }, (_, index) => `后续内容 ${index}：这是一段足够长的正式回复，用来确保引用来源已经滚出可视区域。`).join('\n\n')}`, timestamp: now } },
      ],
      next_cursor: 'sidebar-reference-source-event', history_cursor: null, result: { status: 'COMPLETED' },
    },
    context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
    readiness: { ready: true, execution_status: 'idle' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [source, other], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'test-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true, supported_reasoning_efforts: [] }] }]);
    if (path.includes(other.id) && path.endsWith('/hydration')) return json(route, { ...sourceHydration, events: { ...sourceHydration.events, events: [{ id: 'other-reference-event', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: '__root__', content: '另一个会话的正式回复。', timestamp: now } }] } });
    if (path.endsWith('/hydration')) return json(route, path.includes(sidebar.id) ? { ...sourceHydration, events: { ...sourceHydration.events, events: [] } } : sourceHydration);
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.endsWith('/sidebar') && request.method() === 'POST') {
      firstMessage = request.postDataJSON() as Record<string, unknown>;
      return json(route, { conversation: sidebar, accepted: true, cursor: 'sidebar-reference-first-event', expires_at: new Date(Date.now() + 3_600_000).toISOString() }, 201);
    }
    if (path.includes('/sidebars/')) return json(route, { binding_id: sidebar.id, source_binding_id: source.id, expires_at: new Date(Date.now() + 3_600_000).toISOString(), expired: false });
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, path.includes(sidebar.id) ? sidebar : path.includes(other.id) ? other : source);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${source.id}`);
  await page.locator('.agent-workspace-new-tab-trigger').click();
  await page.locator('.agent-workspace-tab-launcher.active').getByRole('button', { name: '侧边聊天', exact: true }).click();
  const sidebarPane = page.getByRole('region', { name: '侧边聊天' });
  await expect(sidebarPane).toBeVisible();
  await expect(sidebarPane.getByLabel('已添加的会话引用')).toHaveCount(0);
  const sourceMessage = page.locator('[data-conversation-event-id="sidebar-reference-source-event"] pre code');
  await expect(sourceMessage).toContainText(selectedText);
  await sourceMessage.scrollIntoViewIfNeeded();
  await sourceMessage.evaluate(element => {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(element);
    selection?.removeAllRanges();
    selection?.addRange(range);
    const surface = element.closest('.conversation-surface');
    if (!surface) throw new Error('Expected conversation surface');
    surface.dispatchEvent(new PointerEvent('pointerup', { bubbles: true }));
  });
  await page.getByRole('button', { name: '在侧边聊天提问' }).click();

  await expect(sidebarPane.getByLabel('已添加的会话引用')).toContainText('会话引用');
  const sidebarComposer = sidebarPane.getByRole('textbox', { name: '发送侧边聊天消息' });
  await sidebarComposer.fill('请解释这段内容');
  const mainSurface = page.locator('.agent-workbench-main .conversation-surface');
  await mainSurface.evaluate(element => { element.scrollTop = element.scrollHeight; });
  await expect(sourceMessage).not.toBeInViewport();
  await page.getByRole('button', { name: '全屏查看工作区工具', exact: true }).click();
  await sidebarPane.getByRole('button', { name: '定位引用来源会话', exact: true }).click();
  await expect(page.locator('.agent-workspace-drawer')).not.toHaveClass(/fullscreen/);
  await expect(sourceMessage).toBeInViewport();
  await expect(page.locator('.agent-workbench-main .conversation-reference-highlights i').first()).toBeVisible();
  await expect(sidebarComposer).toHaveValue('请解释这段内容');
  await expect(sidebarPane.getByLabel('已添加的会话引用')).toContainText('会话引用');
  await sidebarPane.getByRole('button', { name: '定位引用来源会话', exact: true }).focus();
  await page.keyboard.press('Enter');
  await expect(sourceMessage).toBeInViewport();

  await sidebarPane.getByRole('button', { name: '发送侧边聊天消息' }).click();

  await expect.poll(() => firstMessage).toMatchObject({
    content: '请解释这段内容',
    references: [],
    annotations: [{ anchor_kind: 'CONVERSATION_TEXT', anchor: { source_binding_id: source.id, event_id: 'sidebar-reference-source-event', quote: selectedText }, comment: '' }],
  });
  await expect(sidebarPane.locator('.conversation-message-annotation')).toHaveCount(1);
  await mainSurface.evaluate(element => { element.scrollTop = element.scrollHeight; });
  await expect(sourceMessage).not.toBeInViewport();
  await sidebarPane.locator('.conversation-message-annotation').click();
  await expect(sourceMessage).toBeInViewport();
  await expect(page.locator('.agent-workbench-main .conversation-reference-highlights i').first()).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`/agent/conversations/${source.id}$`));
  await page.screenshot({ path: test.info().outputPath('sidebar-reference-location.png') });
  // Dropped references can point to another binding and contain its title.
  await sidebarComposer.evaluate((element, target) => {
    const dataTransfer = new DataTransfer();
    dataTransfer.setData('application/x-flowweave-conversation-reference', JSON.stringify(target));
    element.dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer }));
  }, { bindingId: other.id, eventId: 'other-reference-event', title: other.display_title });
  await sidebarPane.getByRole('button', { name: '定位引用来源会话', exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/agent/conversations/${other.id}$`));
  await expect(page.locator('[data-conversation-event-id="other-reference-event"]')).toBeInViewport();
  await expect(page.locator('.agent-workbench-main .conversation-reference-highlights i').first()).toBeVisible();
  await expect(sourceMessage).toHaveCount(0);
});

test('Sidebar chat accepts selected and pasted attachments before its first message', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'sidebar-attachments-workspace', display_name: '侧边附件工作区', desired_state: 'RUNNING', updated_at: now };
  const source = {
    id: 'sidebar-attachments-source', display_title: '主会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true,
    execution_status: 'idle', created_at: now, updated_at: now,
  };
  const sidebar = { ...source, id: 'sidebar-attachments-draft', display_title: '侧边临时聊天' };
  const completedUploads: string[] = [];
  const uploadRequests: string[] = [];
  let firstMessage: Record<string, unknown> | undefined;

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [source], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'test-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true, supported_reasoning_efforts: [] }] }]);
    if (path.endsWith('/hydration')) return json(route, { events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/attachments/uploads')) uploadRequests.push(`${request.method()} ${path}`);
    if (path.includes('/attachments/uploads') && request.method() === 'POST' && !path.endsWith('/complete')) return json(route, { upload_id: `sidebar-upload-${completedUploads.length}`, chunk_size: 262_144, uploaded_parts: [] }, 201);
    if (path.includes('/attachments/uploads') && request.method() === 'PUT') return route.fulfill({ status: 200 });
    if (path.includes('/attachments/uploads') && path.endsWith('/complete') && request.method() === 'POST') {
      const filename = completedUploads.length === 0 ? 'selected.txt' : 'pasted.png';
      completedUploads.push(filename);
      return json(route, { filename, mime_type: filename.endsWith('.png') ? 'image/png' : 'text/plain', byte_size: 4, path: `/runtime/workspace/project/uploads/sidebar-attachments-draft-${filename}` }, 201);
    }
    if (path.endsWith('/sidebar') && request.method() === 'POST') {
      firstMessage = request.postDataJSON() as Record<string, unknown>;
      return json(route, { conversation: sidebar, accepted: true, expires_at: new Date(Date.now() + 3_600_000).toISOString() }, 201);
    }
    if (path.includes('/sidebars/')) return json(route, { binding_id: sidebar.id, source_binding_id: source.id, expires_at: new Date(Date.now() + 3_600_000).toISOString(), expired: false });
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, path.endsWith(sidebar.id) ? sidebar : source);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${source.id}`);
  await page.locator('.agent-workspace-new-tab-trigger').click();
  await page.locator('.agent-workspace-tab-launcher.active').getByRole('button', { name: '侧边聊天', exact: true }).click();
  const sidebarPane = page.getByRole('region', { name: '侧边聊天' });
  await expect(sidebarPane.getByLabel('添加附件')).toBeEnabled();
  await sidebarPane.getByLabel('上传侧边聊天附件').setInputFiles({ name: 'selected.txt', mimeType: 'text/plain', buffer: Buffer.from('file') });
  await expect.poll(() => uploadRequests).toHaveLength(3);
  await expect(sidebarPane.getByText('selected.txt', { exact: true })).toBeVisible();
  const sidebarInput = sidebarPane.getByRole('textbox', { name: '发送侧边聊天消息' });
  await expect(sidebarInput.locator('xpath=..')).toHaveClass(/agent-composer-input/);
  await sidebarInput.evaluate(element => {
    const clipboardData = new DataTransfer();
    clipboardData.items.add(new File(['png'], 'pasted.png', { type: 'image/png' }));
    element.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, clipboardData }));
  });
  await expect.poll(() => uploadRequests).toHaveLength(6);
  await expect(sidebarPane.getByText('pasted.png', { exact: true })).toBeVisible();
  await sidebarInput.fill('请分析两个附件');
  await sidebarPane.getByRole('button', { name: '发送侧边聊天消息' }).click();
  await expect(sidebarPane.locator('.conversation-message.user')).toContainText('请分析两个附件');
  await expect.poll(() => firstMessage).toMatchObject({
    content: '请分析两个附件',
    attachments: [{ filename: 'selected.txt' }, { filename: 'pasted.png' }],
  });
  expect(firstMessage).not.toHaveProperty('model_provider_id');
  expect(firstMessage).not.toHaveProperty('model_name');
  expect(firstMessage).not.toHaveProperty('reasoning_effort');
});


for (const delayed of [false, true]) test(`Sidebar chat recognizes its optimistic message and reuses the send button for controls (${delayed ? 'delayed hydration' : 'immediate hydration'})`, async ({ page }) => {
  let authenticated = false;
  let sidebarCreated = false;
  let paused = false;
  let releaseHydration: (() => void) | undefined;
  let sidebarReads = 0;
  let peakReads = 0;
  let shouldDelay = delayed;
  const workspace = { id: 'sidebar-behavior-workspace', display_name: '侧边交互工作区', desired_state: 'RUNNING', updated_at: now };
  const source = {
    id: 'sidebar-behavior-source', display_title: '主会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true,
    execution_status: 'idle', created_at: now, updated_at: now,
  };
  const sidebar = { ...source, id: 'sidebar-behavior-sidebar', display_title: '侧边临时聊天' };
  const sidebarHydration = () => ({
    events: {
      events: sidebarCreated ? [{ id: 'sidebar-first-event', event_type: 'MESSAGE', payload: { source: 'user', content: '你好', timestamp: now } }] : [],
      next_cursor: sidebarCreated ? 'sidebar-first-event' : null, history_cursor: null, result: { status: 'COMPLETED' },
    },
    context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
    readiness: { ready: true, execution_status: paused ? 'paused' : sidebarCreated ? 'running' : 'idle' },
  });

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [source], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'test-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true, supported_reasoning_efforts: [] }] }]);
    if (path.endsWith('/hydration') && path.includes(sidebar.id)) {
      sidebarReads += 1;
      peakReads = Math.max(peakReads, sidebarReads);
      if (shouldDelay) {
        shouldDelay = false;
        await new Promise<void>(resolve => { releaseHydration = resolve; });
      }
      await json(route, sidebarHydration());
      sidebarReads -= 1;
      return;
    }
    if (path.endsWith('/hydration')) return json(route, path.includes(sidebar.id) ? sidebarHydration() : { events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.endsWith('/sidebar') && request.method() === 'POST') {
      sidebarCreated = true;
      return json(route, { conversation: sidebar, accepted: true, cursor: 'sidebar-first-event', expires_at: new Date(Date.now() + 3_600_000).toISOString() }, 201);
    }
    if (path.endsWith('/interrupt') && request.method() === 'POST') {
      paused = true;
      return json(route, { accepted: true });
    }
    if (path.includes('/sidebars/')) return json(route, { binding_id: sidebar.id, source_binding_id: source.id, expires_at: new Date(Date.now() + 3_600_000).toISOString(), expired: false });
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, path.includes(sidebar.id) ? sidebar : source);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${source.id}`);
  await page.locator('.agent-workspace-new-tab-trigger').click();
  await page.locator('.agent-workspace-tab-launcher.active').getByRole('button', { name: '侧边聊天', exact: true }).click();
  const sidebarPane = page.getByRole('region', { name: '侧边聊天' });
  await sidebarPane.getByRole('textbox', { name: '发送侧边聊天消息' }).fill('你好');
  await sidebarPane.getByRole('button', { name: '发送侧边聊天消息' }).click();

  if (delayed) {
    await expect(sidebarPane.getByRole('status').filter({ hasText: '正在加载会话' })).toBeVisible();
    await expect(sidebarPane.getByRole('textbox', { name: '发送侧边聊天消息' })).toBeDisabled();
    await page.evaluate(() => { window.dispatchEvent(new Event('focus')); document.dispatchEvent(new Event('visibilitychange')); });
    await expect.poll(() => Boolean(releaseHydration)).toBe(true);
    releaseHydration!();
  }
  await expect(sidebarPane.locator('.conversation-message.user')).toHaveCount(1);
  await expect(sidebarPane.getByRole('button', { name: '发送侧边聊天消息' })).toHaveCount(0);
  await sidebarPane.getByRole('button', { name: '暂停侧边聊天 Agent' }).click();
  await expect(sidebarPane.getByRole('button', { name: '继续侧边聊天 Agent' })).toBeVisible();
  expect(peakReads).toBe(1);
});


test('Sidebar chat preserves pending creation and drafts while its tools are hidden', async ({ page }) => {
  let authenticated = false;
  let sidebarCreated = false;
  let paused = false;
  let created = 0;
  const deletes: string[] = [];
  let releaseCreation!: () => void;
  const creationGate = new Promise<void>(resolve => { releaseCreation = resolve; });
  const workspace = { id: 'sidebar-behavior-workspace', display_name: '侧边交互工作区', desired_state: 'RUNNING', updated_at: now };
  const source = {
    id: 'sidebar-behavior-source', display_title: '主会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true,
    execution_status: 'idle', created_at: now, updated_at: now,
  };
  const sidebar = { ...source, id: 'sidebar-behavior-sidebar', display_title: '侧边临时聊天' };
  const sidebarHydration = () => ({
    events: {
      events: sidebarCreated ? [{ id: 'sidebar-first-event', event_type: 'MESSAGE', payload: { source: 'user', content: '你好', timestamp: now } }] : [],
      next_cursor: sidebarCreated ? 'sidebar-first-event' : null, history_cursor: null, result: { status: 'COMPLETED' },
    },
    context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
    readiness: { ready: true, execution_status: paused ? 'paused' : sidebarCreated ? 'running' : 'idle' },
  });

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [source], next_cursor: null });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'test-provider', name: '测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'test-model', enabled: true, is_default: true, supported_reasoning_efforts: [] }] }]);
    if (path.endsWith('/hydration')) return json(route, path.includes(sidebar.id) ? sidebarHydration() : { events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } }, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.endsWith('/sidebar') && request.method() === 'POST') {
      created += 1;
      await creationGate;
      sidebarCreated = true;
      return json(route, { conversation: sidebar, accepted: true, cursor: 'sidebar-first-event', expires_at: new Date(Date.now() + 3_600_000).toISOString() }, 201);
    }
    if (path.endsWith('/interrupt') && request.method() === 'POST') {
      paused = true;
      return json(route, { accepted: true });
    }
    if (path.includes('/sidebars/') && request.method() === 'DELETE') { deletes.push(path); return route.fulfill({ status: 204 }); }
    if (path.includes('/sidebars/')) return json(route, { binding_id: sidebar.id, source_binding_id: source.id, expires_at: new Date(Date.now() + 3_600_000).toISOString(), expired: false });
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, path.includes(sidebar.id) ? sidebar : source);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${source.id}`);
  await page.locator('.agent-workspace-new-tab-trigger').click();
  await page.locator('.agent-workspace-tab-launcher.active').getByRole('button', { name: '侧边聊天', exact: true }).click();
  const sidebarPane = page.getByRole('region', { name: '侧边聊天' });
  await sidebarPane.getByRole('textbox', { name: '发送侧边聊天消息' }).fill('你好');
  await sidebarPane.getByRole('button', { name: '发送侧边聊天消息' }).click();

  await expect.poll(() => created).toBe(1);
  await page.getByRole('button', { name: '隐藏工作区工具', exact: true }).click();
  await expect(sidebarPane).toBeHidden();
  releaseCreation();
  await expect(page.locator('.agent-sidebar-conversation .conversation-message.user')).toHaveCount(1);
  // Binding creation arrives while hidden; it must not force the tools open.
  await expect(page.locator('.agent-workspace-drawer')).toHaveClass(/summary-open/);
  await page.locator('.agent-workspace-new-tab-trigger.has-tabs').click();
  await expect(sidebarPane).toBeVisible();
  expect(created).toBe(1);
  expect(deletes).toEqual([]);
  await expect(sidebarPane.getByRole('button', { name: '发送侧边聊天消息' })).toHaveCount(0);
  await sidebarPane.getByRole('button', { name: '暂停侧边聊天 Agent' }).click();
  await expect(sidebarPane.getByRole('button', { name: '继续侧边聊天 Agent' })).toBeVisible();
  const draft = sidebarPane.getByRole('textbox', { name: '发送侧边聊天消息' });
  await draft.fill('未发送的追问');
  await page.getByRole('button', { name: '全屏查看工作区工具', exact: true }).click();
  await page.getByRole('button', { name: '隐藏工作区工具', exact: true }).click();
  await expect(sidebarPane).toBeHidden();
  await page.locator('.agent-workspace-new-tab-trigger.has-tabs').click();
  await expect(draft).toHaveValue('未发送的追问');
  await expect(sidebarPane.getByRole('button', { name: '继续侧边聊天 Agent' })).toBeVisible();
  expect(deletes).toEqual([]);
  expect(created).toBe(1);
  await page.getByRole('button', { name: '隐藏工作区工具', exact: true }).click();
  await page.locator('.agent-workspace-new-tab-trigger').click();
  await page.getByRole('navigation', { name: '工作区页签' }).getByRole('button', { name: '新建工作区页签', exact: true }).click();
  await page.locator('.agent-workspace-tab-launcher.active').getByRole('button', { name: '侧边聊天', exact: true }).click();
  await expect(draft).toHaveValue('未发送的追问');
  await expect(sidebarPane.getByRole('button', { name: '继续侧边聊天 Agent' })).toBeVisible();
  expect(created).toBe(1);
  await page.screenshot({ path: '../../.tmp/ops77/sidebar-chat-preserved.png' });
  await page.getByRole('button', { name: '关闭侧边聊天页签', exact: true }).click();
  await expect(sidebarPane).toHaveCount(0);
  expect(deletes).toEqual([`/api/v1/agent-workspaces/${workspace.id}/sidebars/${sidebar.id}`]);
});


test('Conversation attachments open in a preview dialog before the file sidebar', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'attachment-preview-workspace', display_name: '附件预览工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'attachment-preview-conversation', display_title: '附件预览会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  };
  const attachment = {
    filename: 'requirements.json', mime_type: 'application/json', byte_size: 36,
    path: '/runtime/workspace/project/.uploads/attachment-preview-conversation-object--requirements.json',
  };
  const attachmentContent = JSON.stringify({ description: '弹窗内可直接阅读附件内容' });

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/events') || path.endsWith('/hydration')) {
      const eventPage = {
        events: [
          { id: 'attachment-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '请查看附件', attachments: [attachment], timestamp: now } },
          { id: 'attachment-assistant', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'attachment-user', content: `[查看原始附件](${attachment.path})`, timestamp: now } },
        ],
        next_cursor: 'attachment-assistant', history_cursor: null, result: { status: 'COMPLETED' },
      };
      return json(route, path.endsWith('/hydration') ? { events: eventPage, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } } : eventPage);
    }
    if (path.endsWith('/workspace/file') && url.searchParams.get('path') === attachment.path) {
      if (url.searchParams.get('include_hidden') !== 'true' || url.searchParams.get('binding_id') !== conversation.id) {
        return json(route, { error: { code: 'AGENT_WORKSPACE_PATH_INVALID', message: '文件路径不在工作区范围内' } }, 422);
      }
      const download = url.searchParams.get('download') === 'true';
      return route.fulfill({
        contentType: attachment.mime_type,
        headers: download
          ? { 'Content-Disposition': `attachment; filename="${attachment.filename}"` }
          : { 'X-Preview-Total-Bytes': String(Buffer.byteLength(attachmentContent)) },
        body: attachmentContent,
      });
    }
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [{ kind: 'file', path: attachment.path, name: attachment.filename, size: attachment.byte_size }], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/attachment-preview-conversation');
  const attachmentButton = page.getByRole('button', { name: 'requirements.json application/json · 36 B' });
  const attachmentLink = page.getByRole('link', { name: '查看原始附件' });
  await attachmentLink.click();

  const preview = page.getByRole('dialog', { name: '文件预览' });
  await expect(preview).toBeVisible();
  await expect(preview.getByText('弹窗内可直接阅读附件内容', { exact: false })).toBeVisible({ timeout: 3_000 });
  await expect(preview.getByRole('heading', { name: attachment.filename })).toBeVisible();
  await expect(page.locator('.agent-workspace-drawer')).not.toHaveClass(/tools-open/);
  const downloadEvent = page.waitForEvent('download');
  await preview.getByRole('link', { name: '下载' }).click();
  const download = await downloadEvent;
  expect(download.suggestedFilename()).toBe(attachment.filename);
  expect(await download.failure()).toBeNull();

  await preview.getByRole('button', { name: '全屏预览' }).click();
  await expect(preview).toHaveClass(/fullscreen/);
  await page.keyboard.press('Escape');
  await expect(preview).toBeHidden();

  await attachmentLink.click();
  await expect(preview).toBeVisible();
  await preview.getByRole('button', { name: '在文件标签页打开' }).click();
  await expect(preview).toBeHidden();
  await expect(page.locator('.agent-workspace-drawer')).toHaveClass(/tools-open/);
  await expect(page.getByRole('button', { name: '隐藏隐藏文件和目录' })).toHaveAttribute('aria-pressed', 'true');
  await attachmentButton.click();
  await expect(preview.getByText('弹窗内可直接阅读附件内容', { exact: false })).toBeVisible();
});

test('Workspace file references open in a preview dialog', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'workspace-reference-preview-workspace', display_name: '本地引用预览工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'workspace-reference-preview-conversation', display_title: '本地引用预览会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  };
  const reference = {
    path: '/runtime/workspace/project/designs/batch-plan.md', kind: 'file', display_name: 'batch-plan.md',
  };
  const previewPaths: string[] = [];

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/events') || path.endsWith('/hydration')) {
      const eventPage = {
      events: [{ id: 'workspace-reference-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '请查看本地方案', workspace_references: [reference], timestamp: now } }],
      next_cursor: 'workspace-reference-user', history_cursor: null, result: { status: 'COMPLETED' },
      };
      return json(route, path.endsWith('/hydration') ? { events: eventPage, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } } : eventPage);
    }
    if (path.endsWith('/file') && url.searchParams.get('preview') === 'true') {
      previewPaths.push(url.searchParams.get('path') ?? '');
      return route.fulfill({ status: 200, contentType: 'text/markdown', headers: { 'X-Preview-Total-Bytes': '21' }, body: '# 批次方案\n\n预览成功。' });
    }
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [{ kind: 'file', path: reference.path, name: reference.display_name, size: 21 }], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/workspace-reference-preview-conversation');
  await page.getByRole('button', {
    name: 'batch-plan.md 工作区文件 · 本地路径引用',
  }).click();

  const preview = page.getByRole('dialog', { name: '文件预览' });
  await expect(preview).toBeVisible();
  await expect(preview).toContainText('batch-plan.md');
  await expect(preview).toContainText('预览成功。');
  expect(previewPaths.length).toBeGreaterThan(0);
  expect([...new Set(previewPaths)]).toEqual([reference.path]);
});




test('A delayed message response never renders in another conversation', async ({ page }) => {
  let authenticated = false;
  let releaseSend: (() => void) | undefined;
  let sentBindingId: string | undefined;
  const sendGate = new Promise<void>(resolve => { releaseSend = resolve; });
  const workspace = {
    id: 'send-switch-workspace', display_name: '消息隔离工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversations = ['send-switch-a', 'send-switch-b'].map((id, index) => ({
    id, display_title: index === 0 ? '发送会话 A' : '发送会话 B', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  }));

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/messages') && request.method() === 'POST') {
      const bindingId = path.split('/').at(-2)!;
      sentBindingId ??= bindingId;
      if (bindingId === 'send-switch-a') await sendGate;
      return json(route, { accepted: true, cursor: `${bindingId}-user-sent` });
    }
    if (path.endsWith('/events')) {
      const id = path.split('/').at(-2)!;
      const events = id === 'send-switch-b'
        ? [{ id: `${id}-user`, event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '会话 B 正在处理已有请求', timestamp: now } }]
        : [{ id: `${id}-initial`, event_type: 'MESSAGE', payload: { source: 'agent', parent_id: '__root__', content: `初始消息 ${id}`, timestamp: now } }];
      return json(route, {
        events, next_cursor: events.at(-1)!.id, history_cursor: null, result: { status: 'COMPLETED' },
      });
    }
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) {
      const bindingId = path.split('/').at(-2)!;
      return json(route, bindingId === 'send-switch-b'
        ? { ready: false, execution_status: 'running' }
        : { ready: true, execution_status: 'idle' });
    }
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      const id = path.split('/').at(-1)!;
      return json(route, conversations.find(item => item.id === id));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/send-switch-a');
  await expect(page.getByText('初始消息 send-switch-a')).toBeVisible();

  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('只属于会话 A 的消息');
  await page.getByLabel('发送消息').click();
  await expect(page.locator('.conversation-message.user').filter({ hasText: '只属于会话 A 的消息' })).toBeVisible();
  await expect.poll(() => sentBindingId).toBe('send-switch-a');

  await page.getByRole('button', { name: '发送会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/send-switch-b$/);
  await expect(page.getByText('会话 B 正在处理已有请求')).toBeVisible();
  await expect(page.getByText('正在思考', { exact: true })).toBeVisible();
  await expect(page.getByText('正在提交消息', { exact: true })).toHaveCount(0);
  await expect(page.getByText('只属于会话 A 的消息')).toHaveCount(0);
  await expect(composer).toBeEditable();

  releaseSend?.();
  await expect.poll(() => page.getByText('只属于会话 A 的消息').count()).toBe(0);
  await expect(page.getByText('会话 B 正在处理已有请求')).toBeVisible();
  await expect(page.getByText('正在提交消息', { exact: true })).toHaveCount(0);
});

test('A running-session Enter queues without rendering, while Command or Alt+Enter renders and sends', async ({ page }) => {
  let authenticated = false;
  let sentMessages = 0;
  const workspace = { id: 'queue-semantics-workspace', display_name: '队列语义工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'queue-semantics-conversation', display_title: '运行中会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const events = {
    events: [{ id: 'queue-semantics-active-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '正在处理的任务', timestamp: now } }],
    next_cursor: 'queue-semantics-active-user', history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) return json(route, { events, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true }, readiness: { ready: false, execution_status: 'running' } });
    if (path.endsWith('/messages') && request.method() === 'POST') { sentMessages += 1; return json(route, { accepted: true, cursor: 'queue-semantics-direct-user' }); }
    if (path.endsWith('/events')) return json(route, events);
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [conversation.id] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/queue-semantics-conversation');
  await expect(page.getByText('正在处理的任务')).toBeVisible();

  const composer = page.getByLabel('发送 Agent 消息');
  const message = page.locator('.conversation-message.user').filter({ hasText: '先排队，再调整方向' });
  await composer.fill('先排队，再调整方向');
  await composer.press('Enter');
  await expect(message).toHaveCount(0);
  await expect(page.getByLabel('消息投递队列').getByText('先排队，再调整方向')).toBeVisible();
  expect(sentMessages).toBe(0);

  await composer.press('Alt+Enter');
  await expect(page.getByLabel('消息投递队列').getByText('先排队，再调整方向')).toHaveCount(0);
  await expect(message).toBeVisible();
  await expect.poll(() => sentMessages).toBe(1);
});


test('Agent transcript keeps scroll ownership through streamed output and historical paging', async ({ page }) => {
  let authenticated = false;
  let activeEventRequests = 0;
  let historyRequests = 0;
  let thirdHistoryCompleted = false;
  let releaseFirstHistory: (() => void) | undefined;
  let releaseSecondHistory: (() => void) | undefined;
  let releaseThirdHistory: (() => void) | undefined;
  let agentStream: { send(message: string): void } | undefined;
  const firstHistoryGate = new Promise<void>(resolve => { releaseFirstHistory = resolve; });
  const secondHistoryGate = new Promise<void>(resolve => { releaseSecondHistory = resolve; });
  const thirdHistoryGate = new Promise<void>(resolve => { releaseThirdHistory = resolve; });
  const workspace = {
    id: 'scroll-workspace', display_name: '滚动回归工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversations = [
    {
      id: 'scroll-conversation-a', display_title: '滚动会话 A', title_state: 'MANUAL',
      lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'running',
      created_at: now, updated_at: now,
    },
    {
      id: 'scroll-conversation-b', display_title: '滚动会话 B', title_state: 'MANUAL',
      lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'running',
      created_at: now, updated_at: now,
    },
  ];
  const event = (id: string, eventType: string, payload: Record<string, unknown>) => ({
    id, event_type: eventType, payload: { timestamp: now, ...payload },
  });
  const activeEvents = (id: string, refreshMarker = 0) => id === 'scroll-conversation-a' ? {
    events: [
      event('scroll-a-user', 'MESSAGE', {
        source: 'user', parent_id: '__root__',
        content: `开始当前会话。\n\n${'用于制造真实滚动高度的当前会话内容。 '.repeat(1_000)}`,
      }),
      event('scroll-a-thought', 'THOUGHT', {
        source: 'agent', parent_id: 'scroll-a-user', content: '稳定阅读锚点', thought: '稳定阅读锚点',
        // This backend-only field changes on every reconciliation without
        // changing the visible transcript row.
        refresh_marker: refreshMarker,
      }),
    ],
    next_cursor: 'scroll-a-thought',
    history_cursor: 'scroll-history-1',
    result: { status: 'RUNNING' },
  } : {
    events: [
      event('scroll-b-user', 'MESSAGE', {
        source: 'user', parent_id: '__root__',
        content: `会话 B 的最新内容。\n\n${'会话 B 必须不受会话 A 迟到历史分页影响。 '.repeat(1_000)}`,
      }),
      event('scroll-b-thought', 'THOUGHT', {
        source: 'agent', parent_id: 'scroll-b-user', content: '会话 B 稳定锚点', thought: '会话 B 稳定锚点',
      }),
    ],
    next_cursor: 'scroll-b-thought',
    history_cursor: null,
    result: { status: 'RUNNING' },
  };
  const expectAtLatest = async () => {
    const surface = page.locator('.conversation-surface');
    await expect.poll(() => surface.evaluate(element => {
      return element.scrollHeight - element.scrollTop - element.clientHeight;
    })).toBeLessThanOrEqual(16);
    await expect(page.getByRole('button', { name: /跳转到.*最新回复/ })).toHaveCount(0);
  };
  const visibleAnchor = async () => page.locator('.conversation-surface').evaluate(element => {
    const bounds = element.getBoundingClientRect();
    const candidate = document.elementFromPoint(bounds.left + bounds.width / 2, bounds.top + Math.min(96, bounds.height / 2))
      ?.closest<HTMLElement>('[data-conversation-event-id], .conversation-activity-row');
    return candidate?.dataset.conversationEventId ?? candidate?.textContent?.trim().slice(0, 120) ?? '';
  });

  await page.routeWebSocket('**/agent-workspaces/**/stream', stream => { agentStream = stream; });
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/events')) {
      const bindingId = path.split('/').at(-2)!;
      const historyCursor = url.searchParams.get('history_cursor');
      if (bindingId === 'scroll-conversation-a' && historyCursor === 'scroll-history-1') {
        historyRequests += 1;
        await firstHistoryGate;
        return json(route, {
          events: [event('scroll-history-one', 'MESSAGE', {
            source: 'user', parent_id: '__root__',
            content: `第一历史页。\n\n${'第一历史页的内容。 '.repeat(400)}`,
          })],
          next_cursor: null,
          history_cursor: 'scroll-history-2',
        });
      }
      if (bindingId === 'scroll-conversation-a' && historyCursor === 'scroll-history-2') {
        historyRequests += 1;
        await secondHistoryGate;
        return json(route, {
          events: [event('scroll-history-two', 'MESSAGE', {
            source: 'user', parent_id: '__root__',
            content: `第二历史页。\n\n${'第二历史页的内容。 '.repeat(400)}`,
          })],
          next_cursor: null,
          history_cursor: 'scroll-history-3',
        });
      }
      if (bindingId === 'scroll-conversation-a' && historyCursor === 'scroll-history-3') {
        historyRequests += 1;
        await thirdHistoryGate;
        thirdHistoryCompleted = true;
        return json(route, { error: { code: 'HISTORY_UNAVAILABLE', message: '历史页暂时不可用' } }, 503);
      }
      const refreshMarker = bindingId === 'scroll-conversation-a' ? ++activeEventRequests : 0;
      return json(route, activeEvents(bindingId, refreshMarker));
    }
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/context')) return json(route, { model_name: 'scroll-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/scroll-conversation-a');
  await expect(page.getByText('稳定阅读锚点')).toBeVisible();
  await expect.poll(() => Boolean(agentStream)).toBe(true);
  await expect.poll(() => historyRequests).toBe(1);
  const surface = page.locator('.conversation-surface');
  await surface.hover();
  await page.mouse.wheel(0, 20_000);
  await expectAtLatest();

  // A native refresh can change fields that have no visual representation.
  // It must not write the transcript's bottom offset merely because its event
  // array was reconciled. Wrap this instance only after its initial alignment.
  await surface.evaluate(element => {
    let prototype: object | null = element;
    let descriptor: PropertyDescriptor | undefined;
    while (prototype && !descriptor) {
      descriptor = Object.getOwnPropertyDescriptor(prototype, 'scrollTop');
      prototype = Object.getPrototypeOf(prototype);
    }
    if (!descriptor?.get || !descriptor.set) throw new Error('scrollTop descriptor is unavailable');
    element.dataset.refreshScrollWrites = '0';
    Object.defineProperty(element, 'scrollTop', {
      configurable: true,
      get: () => descriptor!.get!.call(element),
      set: value => {
        const writes = Number(element.dataset.refreshScrollWrites ?? '0') + 1;
        element.dataset.refreshScrollWrites = String(writes);
        descriptor!.set!.call(element, value);
      },
    });
  });
  await expect.poll(() => activeEventRequests).toBe(2);
  await page.waitForTimeout(750);
  expect(activeEventRequests).toBe(2);
  await page.evaluate(() => new Promise<void>(resolve => {
    requestAnimationFrame(() => requestAnimationFrame(resolve));
  }));
  await expect(surface).toHaveAttribute('data-refresh-scroll-writes', '0');
  await surface.evaluate(element => {
    element.dataset.refreshScrollWrites = '0';
    element.querySelector<HTMLElement>('.conversation-turn-status')?.style.setProperty('min-height', '36px');
  });
  await page.evaluate(() => new Promise<void>(resolve => {
    requestAnimationFrame(() => requestAnimationFrame(resolve));
  }));
  await expect(surface).toHaveAttribute('data-refresh-scroll-writes', '0');
  await surface.evaluate(element => { element.dataset.refreshScrollWrites = '0'; });
  agentStream!.send(JSON.stringify({
    type: 'delta', item_id: 'scroll-live-preview', content: '最终回复应等待正式消息后一次性渲染。',
  }));
  await expect(page.getByLabel('正在生成的回复')).toHaveCount(0);
  await page.evaluate(() => new Promise<void>(resolve => {
    requestAnimationFrame(() => requestAnimationFrame(resolve));
  }));
  await expect(surface).toHaveAttribute('data-refresh-scroll-writes', '0');

  await surface.evaluate(element => { element.dataset.refreshScrollWrites = '0'; });
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: event('scroll-tool-one', 'TOOL_CALL', {
      source: 'agent', parent_id: 'scroll-a-user', action_id: 'scroll-tool-one', tool_call_id: 'scroll-call-one',
      tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'git status --short' },
    }),
  }));
  await expect(page.getByText('正在运行 git status --short')).toBeVisible();
  await page.evaluate(() => new Promise<void>(resolve => {
    requestAnimationFrame(() => requestAnimationFrame(resolve));
  }));
  await expect(surface).toHaveAttribute('data-refresh-scroll-writes', '1');
  await expectAtLatest();
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: event('scroll-tool-one-result', 'TOOL_RESULT', {
      source: 'environment', parent_id: 'scroll-tool-one', action_id: 'scroll-tool-one', tool_call_id: 'scroll-call-one',
      tool_name: 'terminal', event_name: 'TerminalObservation', content: 'M ConversationSurface.tsx',
      details: { command: 'git status --short', stdout: 'M ConversationSurface.tsx', exit_code: 0, is_error: false },
    }),
  }));
  const detail = page.locator('.conversation-tool-detail').filter({ hasText: 'git status --short' });
  await expect(detail).toBeVisible();
  await expectAtLatest();
  await detail.locator(':scope > summary').click();
  await expect(detail.getByText('M ConversationSurface.tsx', { exact: true })).toBeVisible();
  await expectAtLatest();
  await detail.locator(':scope > summary').click();
  await expectAtLatest();
  const longFinalReply = Array.from(
    { length: 90 },
    (_, index) => `正式回复第 ${index + 1} 段：这一段用于验证正式 assistant 回复整块插入后仍稳定停在最新内容。`,
  ).join('\n\n');
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: event('scroll-formal-reply', 'MESSAGE', {
      source: 'agent', parent_id: 'scroll-tool-one-result', content: longFinalReply,
    }),
  }));
  await expect(page.getByText('正式回复第 90 段：这一段用于验证正式 assistant 回复整块插入后仍稳定停在最新内容。')).toBeVisible();
  await expect.poll(() => page.locator('.conversation-message.assistant').last().evaluate(reply => {
    const surface = reply.closest<HTMLElement>('.conversation-surface');
    return reply.getBoundingClientRect().height - (surface?.clientHeight ?? 0);
  })).toBeGreaterThan(0);
  await expectAtLatest();

  releaseFirstHistory?.();
  await expect.poll(() => historyRequests).toBe(2);
  await surface.hover();
  await page.mouse.wheel(0, -20_000);
  await expect(page.getByText('第一历史页。', { exact: false })).toBeVisible();
  await expectAtLatest();

  await surface.hover();
  const bottomBeforeReading = await surface.evaluate(element => element.scrollTop);
  await page.mouse.wheel(0, -360);
  await expect.poll(() => surface.evaluate(element => element.scrollTop)).toBeLessThan(bottomBeforeReading);
  await expect(page.getByRole('button', { name: /跳转到.*最新回复/ })).toBeVisible();
  const anchorBeforePrepend = await visibleAnchor();
  const readingPosition = await surface.evaluate(element => element.scrollTop);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: event('scroll-tool-two', 'TOOL_CALL', {
      source: 'agent', parent_id: 'scroll-tool-one-result', action_id: 'scroll-tool-two', tool_call_id: 'scroll-call-two',
      tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'git diff --check' },
    }),
  }));
  await expect(page.locator('.conversation-tool-detail').filter({
    has: page.locator('summary[aria-label="查看执行详情：正在运行 git diff --check"]'),
  })).toBeAttached();
  await expect.poll(() => surface.evaluate(element => element.scrollTop)).toBe(readingPosition);
  await expect.poll(visibleAnchor).toBe(anchorBeforePrepend);

  releaseSecondHistory?.();
  await expect.poll(() => historyRequests).toBe(3);
  await expect.poll(() => surface.evaluate(element => element.scrollTop)).toBe(readingPosition);
  await expect(page.getByText('第二历史页。', { exact: false })).toHaveCount(0);
  await surface.hover();
  await page.mouse.wheel(0, -20_000);
  await expect(page.getByText('第二历史页。', { exact: false })).toBeVisible();
  await expect(page.getByRole('button', { name: /跳转到.*最新回复/ })).toBeVisible();

  await page.getByRole('button', { name: '滚动会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/scroll-conversation-b$/);
  await expect(page.getByText('会话 B 稳定锚点')).toBeVisible();
  await expectAtLatest();
  releaseThirdHistory?.();
  await expect.poll(() => thirdHistoryCompleted).toBe(true);
  await expectAtLatest();
});

test('Agent composer retains each conversation draft and uploaded attachment across navigation and reload', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'draft-workspace', display_name: '草稿工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = ['draft-conversation-a', 'draft-conversation-b'].map((id, index) => ({
    id, display_title: index === 0 ? '草稿会话 A' : '草稿会话 B', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/attachments/uploads') && request.method() === 'POST') return json(route, {
      upload_id: 'draft-attachment-upload', chunk_size: 262_144, uploaded_parts: [],
    }, 201);
    if (path.endsWith('/attachments/uploads/draft-attachment-upload/parts/0') && request.method() === 'PUT') {
      return route.fulfill({ status: 200 });
    }
    if (path.endsWith('/attachments/uploads/draft-attachment-upload/complete') && request.method() === 'POST') return json(route, {
      filename: '保留附件.txt', mime_type: 'text/plain', byte_size: 7, path: '/runtime/workspace/project/uploads/retained.txt',
    }, 201);
    if (path.endsWith('/events')) return json(route, { events: [], next_cursor: null, result: { status: 'COMPLETED' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/draft-conversation-a');
  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('会话 A 的未发送内容');
  await page.getByLabel('上传附件').setInputFiles({ name: '保留附件.txt', mimeType: 'text/plain', buffer: Buffer.from('retained') });
  const draftAttachment = page.locator('.agent-composer .agent-attachments').getByText('保留附件.txt', { exact: true });
  await expect(draftAttachment).toBeVisible();

  await page.getByRole('button', { name: '草稿会话 B', exact: true }).click();
  await expect(composer).toHaveValue('');
  await composer.fill('会话 B 的未发送内容');
  await page.getByRole('button', { name: '草稿会话 A', exact: true }).click();
  await expect(composer).toHaveValue('会话 A 的未发送内容');
  await expect(draftAttachment).toBeVisible();

  // Exercise the fast A -> B -> A path before either debounce timer can
  // settle. The newly selected conversation must not inherit the old draft.
  await page.getByRole('button', { name: '草稿会话 B', exact: true }).click();
  await expect(composer).toHaveValue('会话 B 的未发送内容');
  await page.getByRole('button', { name: '草稿会话 A', exact: true }).click();
  await expect(composer).toHaveValue('会话 A 的未发送内容');

  await page.reload();
  await expect(composer).toHaveValue('会话 A 的未发送内容');
  await expect(draftAttachment).toBeVisible();
  await page.getByRole('button', { name: '草稿会话 B', exact: true }).click();
  await expect(composer).toHaveValue('会话 B 的未发送内容');
  await expect(page.locator('.agent-composer .agent-attachments').getByText('保留附件.txt', { exact: true })).toHaveCount(0);
});


test('Agent composer keeps an uploading attachment visible across conversation switches', async ({ page }) => {
  let authenticated = false;
  let releaseUpload: (() => void) | undefined;
  const uploadPending = new Promise<void>(resolve => { releaseUpload = resolve; });
  let uploadPartRequested = false;
  const workspace = { id: 'pending-upload-workspace', display_name: '进行中上传工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = ['pending-upload-a', 'pending-upload-b'].map((id, index) => ({
    id, display_title: `进行中上传会话 ${String.fromCharCode(65 + index)}`, title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  }));

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/attachments/uploads') && request.method() === 'POST') return json(route, { upload_id: 'pending-upload', chunk_size: 262_144, uploaded_parts: [] }, 201);
    if (path.endsWith('/attachments/uploads/pending-upload/parts/0') && request.method() === 'PUT') {
      uploadPartRequested = true;
      await uploadPending;
      return route.fulfill({ status: 200 });
    }
    if (path.endsWith('/attachments/uploads/pending-upload/complete') && request.method() === 'POST') return json(route, {
      filename: '正在上传.png', mime_type: 'image/png', byte_size: 8, path: '/runtime/workspace/project/uploads/pending-upload-a.png',
    }, 201);
    if (path.endsWith('/events')) return json(route, { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent');
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  const attachment = page.locator('.agent-composer .agent-attachments').getByText('正在上传.png', { exact: true });
  await page.getByLabel('上传附件').setInputFiles({ name: '正在上传.png', mimeType: 'image/png', buffer: Buffer.from([1, 2, 3, 4, 5, 6, 7, 8]) });
  await expect.poll(() => uploadPartRequested).toBe(true);
  await expect(attachment).toBeVisible();

  await page.getByRole('button', { name: '进行中上传会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/pending-upload-b$/);
  await expect(attachment).toHaveCount(0);
  const recoverDraft = page.getByRole('button', { name: '恢复根工作区的未发送草稿' });
  await expect(recoverDraft).toBeVisible();

  releaseUpload?.();
  await expect.poll(() => page.locator('.agent-pending-attachment').count()).toBe(0);
  await recoverDraft.click();
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  await expect(attachment).toBeVisible();
});


test('Empty Agent workspace creates a recoverable draft while editing a new session', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'empty-draft-workspace', display_name: '空工作区', desired_state: 'RUNNING', updated_at: now };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [], next_cursor: null });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent');
  const composer = page.getByLabel('发送 Agent 消息');
  await expect(composer).toBeEditable();
  await composer.fill('空工作区中的未发送草稿');
  const storageValue = await page.evaluate(() => Object.entries(localStorage).find(([key]) => key.startsWith('flowweave:agent-conversation-draft:v2:agent-workspace:empty-draft-workspace:root'))?.[1] ?? '');
  expect(storageValue).toContain('空工作区中的未发送草稿');

  await page.reload();
  const recoverDraft = page.getByRole('button', { name: '恢复根工作区的未发送草稿' });
  await expect(recoverDraft).toBeVisible();
  await recoverDraft.click();
  await expect(composer).toHaveValue('空工作区中的未发送草稿');
});


test('Agent session searches rendered and memory-cached history with result navigation', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'in-conversation-search-workspace', display_name: '会话搜索工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'in-conversation-search-conversation', display_title: '会话内搜索', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };
  const latestEvents = {
    events: [
      { id: 'search-current-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '当前消息也提到定位关键词。', timestamp: now } },
      { id: 'search-current-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'search-current-user', content: '当前回复确认定位关键词。', final_reply: true, timestamp: now } },
    ],
    next_cursor: 'search-current-agent', history_cursor: 'search-history', result: { status: 'COMPLETED' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) return json(route, { events: latestEvents, context: { model_name: 'search-model', window_tokens: 128_000, used_tokens: 2_048, usage_current: true }, readiness: { ready: true, execution_status: 'idle' } });
    if (path.endsWith('/events')) return url.searchParams.get('history_cursor') === 'search-history'
      ? json(route, { events: [{ id: 'search-history-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '尚未渲染的历史也有定位关键词。', timestamp: now } }], next_cursor: 'search-current-agent', history_cursor: null })
      : json(route, latestEvents);
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);
  const search = page.getByRole('search');
  await expect(search.getByLabel('搜索当前会话')).toBeVisible();
  await expect(search).toHaveCSS('box-shadow', /rgba?\(/);
  expect(await page.getByText('尚未渲染的历史也有定位关键词。').count()).toBe(0);
  await page.waitForTimeout(1_800);
  await search.getByLabel('搜索当前会话').fill('定位关键词');
  await search.getByLabel('搜索当前会话').press('Enter');
  await expect(search.getByText('1 个结果，共 3 个结果')).toBeVisible();
  await search.getByRole('button', { name: '上一个搜索结果' }).click();
  await expect(search.getByText('3 个结果，共 3 个结果')).toBeVisible();
  const historyHit = page.locator('[data-conversation-event-id="search-history-user"]');
  await expect(historyHit).toBeVisible();
  await expect(historyHit).toContainText('尚未渲染的历史也有定位关键词。');
  await expect(search.getByText('3 个结果，共 3 个结果')).toBeVisible();
});


test('New conversation draft remains isolated and can be resumed after switching', async ({ page }) => {
  let authenticated = false;
  let uploadedDraftId: string | null = null;
  let discardedDraftId: string | null = null;
  const workspace = { id: 'draft-race-workspace', display_name: '草稿竞态工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = ['draft-race-a', 'draft-race-b', 'draft-race-c'].map((id, index) => ({
    id, display_title: `竞态会话 ${String.fromCharCode(65 + index)}`, title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.includes('/attachments/uploads') && request.method() === 'POST' && !path.endsWith('/complete')) {
      uploadedDraftId = (JSON.parse(request.postData() ?? '{}') as { conversation_id?: string }).conversation_id ?? null;
      return json(route, { upload_id: 'draft-race-upload', chunk_size: 262_144, uploaded_parts: [] }, 201);
    }
    if (path.includes('/attachments/uploads/draft-race-upload') && request.method() === 'PUT') return route.fulfill({ status: 200 });
    if (path.includes('/attachments/uploads/draft-race-upload/complete') && request.method() === 'POST') return json(route, {
      filename: '新会话附件.png', mime_type: 'image/png', byte_size: 9,
      path: `/runtime/workspace/project/uploads/${uploadedDraftId}-attachment--新会话附件.png`,
    }, 201);
    if (path.endsWith('/workspace/file') && new URL(request.url()).searchParams.get('path') === `/runtime/workspace/project/uploads/${uploadedDraftId}-attachment--新会话附件.png`) {
      return route.fulfill({ status: 200, contentType: 'image/png', body: Buffer.from('image-preview') });
    }
    if (path.includes('/draft-attachments/') && request.method() === 'DELETE') {
      discardedDraftId = decodeURIComponent(path.split('/').at(-1)!);
      return route.fulfill({ status: 204, body: '' });
    }
    if (path.endsWith('/events')) return json(route, { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => item.id === path.split('/').at(-1)));
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent');
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  // An unsubmitted draft owns no native Conversation. Even if the previous
  // selected binding is still unwinding, it must remain editable and idle.
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0);
  await expect(page.getByText('正在同步 Agent 状态', { exact: true })).toHaveCount(0);
  await expect(page.getByText('正在提交消息', { exact: true })).toHaveCount(0);
  const composer = page.getByLabel('发送 Agent 消息');
  const recoverDraft = page.getByRole('button', { name: '恢复根工作区的未发送草稿' });
  await expect(recoverDraft).toHaveCount(0);
  await page.getByRole('button', { name: '竞态会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/draft-race-b$/);
  await expect(recoverDraft).toHaveCount(0);
  await page.getByRole('button', { name: '收起工作区 根工作区' }).hover();
  await page.getByRole('button', { name: '在根工作区中新建会话' }).click();
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  const draftAttachment = page.locator('.agent-composer .agent-attachments').getByText('新会话附件.png', { exact: true });
  await page.getByLabel('上传附件').setInputFiles({ name: '新会话附件.png', mimeType: 'image/png', buffer: Buffer.from('new-draft') });
  await expect(draftAttachment).toBeVisible();
  await expect.poll(() => page.evaluate(() => JSON.stringify(Object.entries(localStorage)))).toContain('新会话附件.png');
  await page.reload();
  await expect(recoverDraft).toBeVisible();
  await recoverDraft.click();
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  await expect(composer).toHaveText('');
  await expect(draftAttachment).toBeVisible();
  const restoredImage = page.locator('.agent-composer .agent-attachment-open img');
  await expect(restoredImage).toHaveAttribute('src', /draft_attachment_owner_id=/);
  await draftAttachment.click();
  await expect(page.getByRole('dialog', { name: '文件预览' }).locator('img')).toHaveAttribute('src', /draft_attachment_owner_id=/);
  await page.getByRole('button', { name: '关闭文件预览' }).click();
  await composer.fill('只属于新会话的未发送草稿');

  const mainNavigation = page.getByRole('navigation', { name: '主导航', exact: true });
  await mainNavigation.getByRole('button', { name: '节点中心', exact: true }).click();
  await expect(composer).toHaveCount(0);
  await mainNavigation.getByRole('button', { name: 'AI 工作台', exact: true }).click();
  await expect(page).toHaveURL(/\/agent$/);
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  await expect(composer).toHaveText('只属于新会话的未发送草稿');
  await expect(draftAttachment).toBeVisible();

  await page.getByRole('button', { name: '竞态会话 B', exact: true }).click();
  await page.getByRole('button', { name: '竞态会话 C', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/draft-race-c$/);
  await expect(composer).toHaveText('');
  await expect(draftAttachment).toHaveCount(0);

  await page.getByRole('button', { name: '竞态会话 B', exact: true }).click();
  await expect(composer).toHaveText('');
  await expect(draftAttachment).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => Object.entries(localStorage)
    .filter(([key]) => key.includes('draft-race-workspace:draft-race-'))
    .every(([, value]) => !value.includes('只属于新会话的未发送草稿') && !value.includes('新会话附件.png')))).toBe(true);

  await recoverDraft.click();
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  await expect(composer).toHaveText('只属于新会话的未发送草稿');
  await expect(draftAttachment).toBeVisible();

  await page.getByRole('button', { name: '竞态会话 B', exact: true }).click();
  await page.reload();
  await recoverDraft.click();
  await expect(composer).toHaveText('只属于新会话的未发送草稿');
  await expect(draftAttachment).toBeVisible();

  const draftReference = {
    eventId: 'draft-race-reference-event',
    content: '查看竞态会话 B 的上下文',
    sourceBindingId: 'draft-race-b',
    title: '竞态会话 B',
  };
  await page.evaluate(reference => {
    const key = Object.keys(localStorage).find(item => item.startsWith('flowweave:agent-conversation-draft:v2:agent-workspace:draft-race-workspace:root'));
    if (!key) throw new Error('Expected new-conversation draft recovery');
    const recovery = JSON.parse(localStorage.getItem(key) ?? '{}');
    recovery.references = [reference];
    localStorage.setItem(key, JSON.stringify(recovery));
  }, draftReference);
  await page.reload();
  await recoverDraft.click();
  const resourceTags = page.getByLabel('已添加的附件和会话引用');
  await expect(resourceTags.getByRole('button', { name: '竞态会话 B', exact: true })).toBeVisible();
  await resourceTags.getByRole('button', { name: '竞态会话 B', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/draft-race-b$/);
  await expect(recoverDraft).toBeVisible();
  await recoverDraft.click();
  await expect(composer).toHaveText('只属于新会话的未发送草稿');
  await expect(draftAttachment).toBeVisible();
  await expect(resourceTags.getByRole('button', { name: '竞态会话 B', exact: true })).toBeVisible();

  await page.getByRole('button', { name: '收起工作区 根工作区' }).hover();
  await page.getByRole('button', { name: '在根工作区中新建会话' }).click();
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  await expect(composer).toHaveText('只属于新会话的未发送草稿');
  await expect(composer).toBeFocused();
  await expect(draftAttachment).toBeVisible();
  await expect(recoverDraft).toBeVisible();
  expect(discardedDraftId).toBeNull();
});

test('First message removes the matching recoverable draft from the conversation rail', async ({ page }) => {
  let authenticated = false;
  let createdConversation: Record<string, unknown> | undefined;
  const workspace = { id: 'draft-bootstrap-workspace', display_name: '草稿发送工作区', desired_state: 'RUNNING', updated_at: now };
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: createdConversation ? [createdConversation] : [], next_cursor: null });
    if (path.endsWith('/conversations') && request.method() === 'POST') {
      const payload = JSON.parse(request.postData() ?? '{}') as { conversation_id: string };
      createdConversation = {
        id: payload.conversation_id, display_title: '发送草稿', title_state: 'PENDING', lifecycle: 'ACTIVE',
        model_provider_id: 'draft-bootstrap-provider', model_name: 'draft-bootstrap-model', reasoning_effort: null,
        streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
      };
      return json(route, { conversation: createdConversation, accepted: true, cursor: 'draft-bootstrap-event' }, 201);
    }
    if (/\/conversations\/[^/]+$/.test(path) && request.method() === 'GET') return json(route, createdConversation);
    if (path.endsWith('/events')) return json(route, {
      events: [{ id: 'draft-bootstrap-event', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '发送这个草稿', timestamp: now } }],
      next_cursor: 'draft-bootstrap-event', history_cursor: null, result: { status: 'RUNNING' },
    });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/context')) return json(route, { model_name: 'draft-bootstrap-model', window_tokens: 128_000, used_tokens: 0, usage_current: true });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'draft-bootstrap-provider', name: '草稿模型', connection_state: 'CONNECTED', models: [{ model_name: 'draft-bootstrap-model', enabled: true, is_default: true }] }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  const draftId = '10000000-0000-4000-8000-000000000099';
  await page.evaluate(({ key, value }) => localStorage.setItem(key, JSON.stringify(value)), {
    key: `flowweave:agent-conversation-draft:v2:agent-workspace:${workspace.id}:root`,
    value: {
      draft: { id: draftId, displayName: '根工作区', capabilityVersionIds: [] },
      content: '发送这个草稿', attachments: [], references: [], workspaceReferences: [], annotations: [],
      providerId: 'draft-bootstrap-provider', modelName: 'draft-bootstrap-model', reasoningEffort: null,
    },
  });
  await page.goto('/agent');
  const recoverDraft = page.getByRole('button', { name: '恢复根工作区的未发送草稿' });
  await expect(recoverDraft).toBeVisible();
  await recoverDraft.click();
  await page.getByLabel('发送消息').click();

  await expect.poll(() => createdConversation?.id).toBeTruthy();
  await expect(recoverDraft).toHaveCount(0);
});

test('First message keeps the new conversation visible while its routed read is pending', async ({ page }) => {
  let authenticated = false;
  let created = false;
  let releaseConversationRead: (() => void) | undefined;
  const conversationRead = new Promise<void>(resolve => { releaseConversationRead = resolve; });
  const workspace = { id: 'handoff-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'handoff-conversation', display_title: '无闪烁的新会话', title_state: 'PENDING' as const,
    lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, execution_status: 'running',
    model_provider_id: 'handoff-provider', model_name: 'handoff-model', reasoning_effort: null,
    created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [], next_cursor: null });
    if (path.endsWith('/conversations') && request.method() === 'POST') {
      created = true;
      return json(route, { conversation, accepted: true, cursor: 'handoff-user-event' }, 201);
    }
    if (path.endsWith('/conversations/handoff-conversation') && request.method() === 'GET') {
      await conversationRead;
      return json(route, conversation);
    }
    if (path.endsWith('/events')) return json(route, {
      events: [{ id: 'handoff-user-event', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '首条消息', timestamp: now } }],
      next_cursor: 'handoff-user-event', result: { status: 'RUNNING' },
    });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/context')) return json(route, { model_name: 'handoff-model', window_tokens: 128_000, used_tokens: 0, usage_current: true });
    if (path.endsWith('/model-providers')) return json(route, [{
      id: 'handoff-provider', name: '交接模型', connection_state: 'CONNECTED', models: [{ model_name: 'handoff-model', enabled: true, is_default: true }],
    }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.getByRole('button', { name: 'AI 工作台', exact: true }).click();
  const composer = page.getByLabel('发送 Agent 消息');
  await expect(composer).toBeVisible();
  await composer.fill('首条消息');
  await page.getByLabel('发送消息').click();

  await expect.poll(() => created).toBe(true);
  await expect(page).toHaveURL(/\/agent\/conversations\/handoff-conversation$/);
  // The exact-route request remains blocked. The returned create projection
  // must bridge the URL update, rather than briefly rendering the empty state.
  await expect(page.getByRole('navigation', { name: '会话页签', exact: true })).toContainText('无闪烁的新会话');
  await expect(page.locator('.agent-workbench-empty')).toHaveCount(0);

  releaseConversationRead?.();
});


test('Pending first-message bootstrap stays reopenable and does not steal a later selection', async ({ page }) => {
  let authenticated = false;
  let releaseBootstrap: (() => void) | undefined;
  const bootstrapResponse = new Promise<void>(resolve => { releaseBootstrap = resolve; });
  const workspace = { id: 'bootstrap-selection-workspace', display_name: '首条消息选择工作区', desired_state: 'RUNNING', updated_at: now };
  const existingConversation = {
    id: 'bootstrap-existing', display_title: '保持选中的会话', title_state: 'MANUAL' as const,
    lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    model_provider_id: 'bootstrap-provider', model_name: 'bootstrap-model', reasoning_effort: null,
    created_at: now, updated_at: now,
  };
  const createdConversation = {
    id: 'bootstrap-created', display_title: '延迟创建的会话', title_state: 'PENDING' as const,
    lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'running',
    model_provider_id: 'bootstrap-provider', model_name: 'bootstrap-model', reasoning_effort: null,
    created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [existingConversation], next_cursor: null });
    if (path.endsWith('/conversations') && request.method() === 'POST') {
      await bootstrapResponse;
      return json(route, { conversation: createdConversation, accepted: true, cursor: 'bootstrap-created-event' }, 201);
    }
    if (path.endsWith('/conversations/bootstrap-existing') && request.method() === 'GET') return json(route, existingConversation);
    if (path.endsWith('/conversations/bootstrap-created') && request.method() === 'GET') return json(route, createdConversation);
    if (path.endsWith('/events')) return json(route, {
      events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' },
    });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'bootstrap-model', window_tokens: 128_000, used_tokens: 0, usage_current: true });
    if (path.endsWith('/model-providers')) return json(route, [{
      id: 'bootstrap-provider', name: '首条消息模型', connection_state: 'CONNECTED', models: [{ model_name: 'bootstrap-model', enabled: true, is_default: true }],
    }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent');
  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('等待创建完成的首条消息');
  await page.getByLabel('发送消息').click();

  const pendingDraft = page.getByRole('button', { name: /等待创建完成的首条消息，正在创建会话/ });
  await expect(pendingDraft).toBeVisible();
  await page.getByRole('button', { name: '保持选中的会话', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/bootstrap-existing$/);

  await pendingDraft.click();
  await expect(page).toHaveURL(/\/agent$/);
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();

  await page.getByRole('button', { name: '保持选中的会话', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/bootstrap-existing$/);
  releaseBootstrap?.();
  await expect(page.getByRole('button', { name: '延迟创建的会话', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/agent\/conversations\/bootstrap-existing$/);
});


test('A new conversation stays first after an existing conversation was reordered', async ({ page }) => {
  let authenticated = false;
  let created = false;
  let orderRequests = 0;
  let failOrderRequest = false;
  const workspace = { id: 'new-order-workspace', display_name: '会话排序工作区', desired_state: 'RUNNING', updated_at: now };
  const existing = [
    {
      id: 'new-order-a', display_title: '已有会话 A', title_state: 'MANUAL' as const,
      lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      model_provider_id: 'new-order-provider', model_name: 'new-order-model', reasoning_effort: null,
      created_at: '2026-09-12T09:20:00Z', updated_at: '2026-09-12T09:20:00Z', sort_key: '2',
    },
    {
      id: 'new-order-b', display_title: '已有会话 B', title_state: 'MANUAL' as const,
      lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      model_provider_id: 'new-order-provider', model_name: 'new-order-model', reasoning_effort: null,
      created_at: '2026-09-12T09:10:00Z', updated_at: '2026-09-12T09:10:00Z', sort_key: '1',
    },
  ];
  const createdConversation = {
    id: 'new-order-created', display_title: '最新会话', title_state: 'PENDING' as const,
    lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'running',
    model_provider_id: 'new-order-provider', model_name: 'new-order-model', reasoning_effort: null,
    created_at: '2026-09-12T09:30:00Z', updated_at: '2026-09-12T09:30:00Z', sort_key: '3',
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      return json(route, { items: created ? [createdConversation, ...existing] : existing, next_cursor: null });
    }
    if (path.endsWith('/conversations') && request.method() === 'POST') {
      created = true;
      return json(route, { conversation: createdConversation, accepted: true, cursor: 'new-order-user-event' }, 201);
    }
    if (path.endsWith('/order') && request.method() === 'POST') {
      orderRequests += 1;
      if (failOrderRequest) {
        failOrderRequest = false;
        return json(route, { error: { code: 'AGENT_CONVERSATION_ORDER_DENSE', message: '会话排序暂不可保存，请刷新后重试' } }, 409);
      }
      return json(route, existing[1]);
    }
    if (path.endsWith('/events')) return json(route, {
      events: [], next_cursor: null, history_cursor: null, result: { status: path.includes('new-order-created') ? 'RUNNING' : 'COMPLETED' },
    });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: !path.includes('new-order-created'), execution_status: path.includes('new-order-created') ? 'running' : 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'new-order-model', window_tokens: 128_000, used_tokens: 0, usage_current: true });
    if (path.endsWith('/model-providers')) return json(route, [{
      id: 'new-order-provider', name: '排序测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'new-order-model', enabled: true, is_default: true }],
    }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      const id = path.split('/').at(-1)!;
      return json(route, id === createdConversation.id ? createdConversation : existing.find(item => item.id === id));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.getByRole('button', { name: 'AI 工作台', exact: true }).click();
  const source = page.getByRole('button', { name: '已有会话 B', exact: true });
  const target = page.locator('[data-conversation-binding-id="new-order-a"]');
  await expect(source).toHaveAttribute('draggable', 'true');
  await expect(source).toHaveAttribute('title', '拖入发送框以引用此会话，或拖到其他会话以调整顺序');
  const dataTransfer = await page.evaluateHandle(() => new DataTransfer());
  const targetBounds = await target.boundingBox();
  await source.dispatchEvent('dragstart', { dataTransfer });
  // Some native DnD implementations omit `drop` and report (0, 0) for
  // `dragend`. The most recent valid hover target must still commit the order.
  await target.dispatchEvent('dragover', {
    dataTransfer,
    clientX: targetBounds!.x + targetBounds!.width / 2,
    clientY: targetBounds!.y + 2,
  });
  await source.dispatchEvent('dragend', { dataTransfer, clientX: 0, clientY: 0 });
  await dataTransfer.dispose();
  await expect.poll(() => orderRequests).toBe(1);
  const orderedRows = page.locator('.agent-workspace-group').filter({ hasText: '根工作区' }).locator('[data-conversation-binding-id]');
  await expect.poll(() => orderedRows.evaluateAll(rows => rows.map(row => row.getAttribute('data-conversation-binding-id')))).toEqual([
    'new-order-b', 'new-order-a',
  ]);

  const conversationList = page.locator('.agent-workbench-list');
  await conversationList.evaluate(list => {
    list.dataset.dragScrollCalls = '0';
    list.dataset.dragScrollTop = '0';
    list.dataset.dragScrollPosition = '200';
    list.dataset.dragScrollLastAmount = '0';
    Object.defineProperties(list, {
      clientHeight: { configurable: true, get: () => 400 },
      scrollHeight: { configurable: true, get: () => 1_200 },
      scrollTop: { configurable: true, get: () => Number(list.dataset.dragScrollPosition) },
    });
    list.scrollBy = options => {
      const top = typeof options === 'object' ? options.top ?? 0 : 0;
      const position = Math.max(0, Math.min(800, Number(list.dataset.dragScrollPosition) + top));
      list.dataset.dragScrollCalls = String(Number(list.dataset.dragScrollCalls) + 1);
      list.dataset.dragScrollTop = String(Number(list.dataset.dragScrollTop) + top);
      list.dataset.dragScrollLastAmount = String(top);
      list.dataset.dragScrollPosition = String(position);
    };
  });
  const listBounds = await conversationList.boundingBox();
  const edgeDataTransfer = await page.evaluateHandle(() => new DataTransfer());
  await source.dispatchEvent('dragstart', { dataTransfer: edgeDataTransfer });
  await conversationList.dispatchEvent('dragover', {
    dataTransfer: edgeDataTransfer,
    clientX: listBounds!.x + listBounds!.width / 2,
    clientY: listBounds!.y + 100,
  });
  await expect.poll(() => conversationList.evaluate(list => Number(list.dataset.dragScrollCalls))).toBeGreaterThan(0);
  await expect.poll(() => conversationList.evaluate(list => Number(list.dataset.dragScrollTop))).toBeLessThan(0);
  await expect.poll(() => conversationList.evaluate(list => Math.abs(Number(list.dataset.dragScrollLastAmount)))).toBeLessThan(2);
  await source.dispatchEvent('dragend', { dataTransfer: edgeDataTransfer, clientX: 0, clientY: 0 });
  await edgeDataTransfer.dispose();

  await conversationList.evaluate(list => {
    list.dataset.dragScrollCalls = '0';
    list.dataset.dragScrollTop = '0';
    list.dataset.dragScrollPosition = '200';
  });
  const bottomEdgeDataTransfer = await page.evaluateHandle(() => new DataTransfer());
  await source.dispatchEvent('dragstart', { dataTransfer: bottomEdgeDataTransfer });
  await conversationList.dispatchEvent('dragover', {
    dataTransfer: bottomEdgeDataTransfer,
    clientX: listBounds!.x + listBounds!.width / 2,
    clientY: listBounds!.y + listBounds!.height - 1,
  });
  await expect.poll(() => conversationList.evaluate(list => Number(list.dataset.dragScrollCalls))).toBeGreaterThan(0);
  await expect.poll(() => conversationList.evaluate(list => Number(list.dataset.dragScrollTop))).toBeGreaterThan(0);
  await source.dispatchEvent('dragend', { dataTransfer: bottomEdgeDataTransfer, clientX: 0, clientY: 0 });
  await bottomEdgeDataTransfer.dispose();

  await conversationList.evaluate(list => {
    list.dataset.dragScrollCalls = '0';
    list.dataset.dragScrollPosition = '0';
  });
  const topBoundaryDataTransfer = await page.evaluateHandle(() => new DataTransfer());
  await source.dispatchEvent('dragstart', { dataTransfer: topBoundaryDataTransfer });
  await conversationList.dispatchEvent('dragover', {
    dataTransfer: topBoundaryDataTransfer,
    clientX: listBounds!.x + listBounds!.width / 2,
    clientY: listBounds!.y + 1,
  });
  await page.waitForTimeout(100);
  await expect(conversationList.evaluate(list => Number(list.dataset.dragScrollCalls))).resolves.toBe(0);
  await source.dispatchEvent('dragend', { dataTransfer: topBoundaryDataTransfer, clientX: 0, clientY: 0 });
  await topBoundaryDataTransfer.dispose();

  failOrderRequest = true;
  const retryTargetBounds = await target.boundingBox();
  const retryDataTransfer = await page.evaluateHandle(() => new DataTransfer());
  await source.dispatchEvent('dragstart', { dataTransfer: retryDataTransfer });
  await source.dispatchEvent('dragend', {
    dataTransfer: retryDataTransfer,
    clientX: retryTargetBounds!.x + retryTargetBounds!.width / 2,
    clientY: retryTargetBounds!.y + 2,
  });
  await retryDataTransfer.dispose();
  await expect.poll(() => orderRequests).toBe(2);
  await expect(page.getByLabel('排序暂未保存，点击重试')).toBeVisible();
  await expect.poll(() => orderedRows.evaluateAll(rows => rows.map(row => row.getAttribute('data-conversation-binding-id')))).toEqual([
    'new-order-b', 'new-order-a',
  ]);
  await page.getByLabel('排序暂未保存，点击重试').click();
  await expect.poll(() => orderRequests).toBe(3);
  await expect(page.getByLabel('排序暂未保存，点击重试')).toHaveCount(0);

  await page.locator('[data-workspace-group-id="root"] > header').hover();
  await page.getByRole('button', { name: '在根工作区中新建会话' }).click();
  const composer = page.getByLabel('发送 Agent 消息');
  await source.dragTo(page.locator('.agent-workbench-content'));
  await expect(page.getByRole('button', { name: '移除会话 已有会话 B', exact: true })).toBeVisible();
  expect(orderRequests).toBe(3);
  await page.getByRole('button', { name: '移除会话 已有会话 B', exact: true }).click();
  await composer.fill('创建最新会话');
  await page.getByLabel('发送消息').click();
  await expect.poll(() => created).toBe(true);

  const rootRows = page.locator('.agent-workspace-group').filter({ hasText: '根工作区' }).locator('[data-conversation-binding-id]');
  await expect(rootRows).toHaveCount(3);
  await expect.poll(() => rootRows.evaluateAll(rows => rows.map(row => row.getAttribute('data-conversation-binding-id')))).toEqual([
    'new-order-created', 'new-order-b', 'new-order-a',
  ]);

});


test('Background running conversations stay visible without blocking the conversation list', async ({ page }) => {
  let authenticated = false;
  let releaseActivity: (() => void) | undefined;
  const activityGate = new Promise<void>(resolve => { releaseActivity = resolve; });
  const workspace = {
    id: 'background-activity-workspace', display_name: '后台活动工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const selectedConversation = {
    id: 'selected-idle-conversation', display_title: '当前空闲会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'unknown', created_at: now, updated_at: now,
  };
  const backgroundConversation = {
    id: 'background-running-conversation', display_title: '后台运行会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'unknown', created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversation-activity')) {
      await activityGate;
      return json(route, { running_binding_ids: [backgroundConversation.id] });
    }
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [selectedConversation, backgroundConversation], next_cursor: null });
    if (path.endsWith('/hydration')) return json(route, {
      events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
      readiness: { ready: true, execution_status: 'idle' },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, selectedConversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/selected-idle-conversation');

  const selectedRow = page.locator('[data-conversation-binding-id="selected-idle-conversation"]');
  const backgroundRow = page.locator('[data-conversation-binding-id="background-running-conversation"]');
  await expect(selectedRow).toBeVisible();
  await expect(backgroundRow).toBeVisible();
  await expect(backgroundRow.locator('.agent-workspace-conversation-running')).toHaveCount(0);

  releaseActivity?.();
  const runningIndicator = backgroundRow.locator('.agent-workspace-conversation-running');
  await expect(runningIndicator).toBeVisible();
  await expect(selectedRow.locator('.agent-workspace-conversation-running')).toHaveCount(0);

  await backgroundRow.getByRole('button', { name: '后台运行会话', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/background-running-conversation$/);
  await expect(backgroundRow).toHaveClass(/active/);
  await backgroundRow.hover();
  await expect(runningIndicator).toBeVisible();
});


test('A dropped running-session stream immediately reconciles formal events', async ({ page }) => {
  let authenticated = false;
  let eventsAfterDisconnect = 0;
  let stream: WebSocketRoute | undefined;
  const workspace = {
    id: 'stream-recovery-workspace', display_name: '断流恢复工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'stream-recovery-conversation', display_title: '断流中的运行会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const runningEvents = {
    events: [{ id: 'stream-recovery-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '持续处理这个任务', timestamp: now } }],
    next_cursor: 'stream-recovery-user', history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', route => { stream = route; });
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) return json(route, {
      events: runningEvents,
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: false, execution_status: 'running' },
    });
    if (path.endsWith('/events')) {
      eventsAfterDisconnect += 1;
      return json(route, runningEvents);
    }
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [conversation.id] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/stream-recovery-conversation');
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect.poll(() => stream).toBeTruthy();

  await stream!.close({ code: 1011, reason: 'transient stream failure' });
  await expect(page.getByText('连接恢复中', { exact: true })).toBeVisible();
  await expect.poll(() => eventsAfterDisconnect).toBeGreaterThan(0);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
});


test('A durable final reply cannot be downgraded by the same live event', async ({ page }) => {
  let authenticated = false;
  let stream: WebSocketRoute | undefined;
  const workspace = { id: 'final-reply-queue-workspace', display_name: '最终回复队列工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'final-reply-queue-conversation', display_title: '最终回复队列会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  let events = {
    events: [
      { id: 'final-reply-queue-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '请完成当前回复', timestamp: now } },
      { id: 'final-reply-queue-action', event_type: 'TOOL_CALL', payload: { parent_id: 'final-reply-queue-user', action_id: 'final-reply-queue-action', tool_call_id: 'final-reply-queue-call', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'pwd' }, timestamp: now } },
    ],
    next_cursor: 'final-reply-queue-action', history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', route => { stream = route; });
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [conversation.id] });
    if (path.endsWith('/hydration')) return json(route, {
      events,
      context: { model_name: 'queue-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: false, execution_status: 'running' },
    });
    if (path.endsWith('/events')) return json(route, events);
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/context')) return json(route, { model_name: 'queue-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'queue-provider', name: '队列模型', connection_state: 'CONNECTED', models: [{ model_name: 'queue-model', enabled: true, is_default: true }] }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/final-reply-queue-conversation');
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect.poll(() => stream).toBeTruthy();

  const reply = { id: 'final-reply-queue-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'final-reply-queue-action', content: '当前轮已经完成。', final_reply: false, timestamp: now } };
  stream!.send(JSON.stringify({ type: 'event', event: reply }));

  await expect(page.getByText('当前轮已经完成。')).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();

  events = {
    events: [...events.events, { ...reply, payload: { ...reply.payload, final_reply: true } }],
    next_cursor: reply.id, history_cursor: null, result: { status: 'COMPLETED' },
  };
  stream!.send(JSON.stringify({ type: 'stream_closed', item_id: reply.id }));

  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
});


test('Stream message completion immediately ends only the active conversation visual state', async ({ page }) => {
  let authenticated = false;
  let stream: WebSocketRoute | undefined;
  const workspace = { id: 'message-complete-workspace', display_name: '完成事件工作区', desired_state: 'RUNNING', updated_at: now };
  const activeConversation = {
    id: 'message-complete-active', display_title: '当前完成会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const backgroundConversation = {
    id: 'message-complete-background', display_title: '后台运行会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const runningEvents = {
    events: [
      { id: 'message-complete-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '请完成当前回复', timestamp: now } },
      { id: 'message-complete-plan', event_type: 'TOOL_CALL', payload: { parent_id: 'message-complete-user', action_id: 'message-complete-plan', tool_call_id: 'message-complete-plan-call', tool_name: 'task_tracker', event_name: 'TaskTrackerAction', details: { command: 'plan', task_list: [{ title: '保持底部计划布局', notes: '等待正式终态事件。', status: 'in_progress' }] }, timestamp: now } },
      { id: 'message-complete-plan-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'message-complete-plan', action_id: 'message-complete-plan', tool_call_id: 'message-complete-plan-call', tool_name: 'task_tracker', event_name: 'TaskTrackerObservation', details: { command: 'plan', is_error: false, task_list: [{ title: '保持底部计划布局', notes: '等待正式终态事件。', status: 'in_progress' }] }, timestamp: now } },
    ],
    next_cursor: 'message-complete-plan-result', history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', route => { stream = route; });
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [activeConversation, backgroundConversation], next_cursor: null });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [activeConversation.id, backgroundConversation.id] });
    if (path.endsWith('/hydration')) return json(route, {
      events: runningEvents,
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: false, execution_status: 'running' },
    });
    if (path.endsWith('/events')) return json(route, runningEvents);
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, activeConversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/message-complete-active');
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.getByLabel('任务：0 / 1 已完成')).toBeVisible();
  await expect.poll(() => stream).toBeTruthy();
  await expect(page.locator('[data-conversation-binding-id="message-complete-background"] .agent-workspace-conversation-running')).toBeVisible();

  stream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'message-complete-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'message-complete-plan-result', content: '正式回复结束当前会话运行态。', timestamp: now } },
  }));

  await expect(page.getByText('正式回复结束当前会话运行态。')).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0);
  await expect(page.getByLabel('任务：0 / 1 已完成')).toHaveCount(0);
  await expect(page.locator('[data-conversation-binding-id="message-complete-active"] .agent-workspace-conversation-running')).toHaveCount(0);
  await expect(page.locator('[data-conversation-binding-id="message-complete-background"] .agent-workspace-conversation-running')).toBeVisible();
});


test('Submission reconciliation renders a delayed durable reply for an existing conversation', async ({ page }) => {
  let authenticated = false;
  let accepted = false;
  let latestReadsAfterCompletion = 0;
  const workspace = {
    id: 'completion-reconciliation-workspace', display_name: '完成对账工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'completion-reconciliation-conversation', display_title: '已有会话续聊', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => {});
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) return json(route, {
      events: {
        events: [{ id: 'prior-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '上一轮问题', timestamp: now } }, { id: 'prior-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'prior-user', content: '上一轮回复', timestamp: now } }],
        next_cursor: 'prior-reply', history_cursor: null,
      },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: true, execution_status: 'idle' },
    });
    if (path.endsWith('/messages') && request.method() === 'POST') {
      accepted = true;
      return json(route, { accepted: true, cursor: 'completion-user' });
    }
    if (path.endsWith('/events')) {
      const latestWindow = !new URL(request.url()).searchParams.get('cursor');
      if (accepted && latestWindow) latestReadsAfterCompletion += 1;
      const replyAvailable = latestReadsAfterCompletion >= 3;
      return json(route, {
        events: replyAvailable ? [
          { id: 'completion-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'prior-reply', content: '继续处理这个问题', timestamp: now } },
          { id: 'completion-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'completion-user', content: '完成帧后的正式回复无需刷新即可显示。', timestamp: now } },
        ] : [],
        next_cursor: replyAvailable ? 'completion-reply' : null, history_cursor: null,
      });
    }
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/completion-reconciliation-conversation');
  await expect(page.getByText('上一轮回复')).toBeVisible();

  await page.getByLabel('发送 Agent 消息').fill('继续处理这个问题');
  await page.getByLabel('发送消息').click();
  await expect.poll(() => accepted).toBeTruthy();

  await expect.poll(() => latestReadsAfterCompletion).toBeGreaterThanOrEqual(3);
  await expect(page.getByText('完成帧后的正式回复无需刷新即可显示。')).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
});




test('Terminal Agent error renders its detail and restores older history pages', async ({ page }) => {
  let authenticated = false;
  let historyRequests = 0;
  const workspace = {
    id: 'running-history-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'running-history-conversation', display_title: '终态异常历史会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, execution_status: 'idle', created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/events')) {
      if (url.searchParams.get('history_cursor') === 'compressed-history-page') {
        historyRequests += 1;
        return json(route, {
          events: [{ id: 'compressed-history-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '压缩前仍可见的历史会话', timestamp: now } }],
          next_cursor: null, history_cursor: null,
        });
      }
      return json(route, {
        events: [
          { id: 'compressed-history-condensation', event_type: 'CONDENSATION', payload: { parent_id: 'live-user', summary: '早期会话摘要', forgotten_event_ids: ['old-1'], timestamp: now } },
          { id: 'live-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'compressed-history-condensation', content: '当前仍在处理的请求', timestamp: now } },
          { id: 'terminal-conversation-error', event_type: 'ERROR', payload: { source_type: 'ConversationErrorEvent', parent_id: 'live-user', event_name: 'ConversationErrorEvent', content: 'ConversationErrorEvent: context transport failed after the last tool result.', classification: { kind: 'internal' }, timestamp: now } },
        ],
        next_cursor: 'terminal-conversation-error', history_cursor: 'compressed-history-page', result: { status: 'COMPLETED' },
      });
    }
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/running-history-conversation');
  await expect(page.getByText('当前仍在处理的请求')).toBeVisible();
  await page.locator('summary[aria-label="本轮执行失败"]').click();
  await expect(page.getByLabel('原始错误详情')).toHaveText('ConversationErrorEvent: context transport failed after the last tool result.');
  await page.reload();
  await expect(page.getByText('当前仍在处理的请求')).toBeVisible();
  await page.locator('summary[aria-label="本轮执行失败"]').click();
  await expect(page.getByLabel('原始错误详情')).toHaveText('ConversationErrorEvent: context transport failed after the last tool result.');
  await expect.poll(() => historyRequests).toBeGreaterThan(0);
  await expect(page.getByText('压缩前仍可见的历史会话')).toBeVisible();
  const completedHistoryRequests = historyRequests;
  await page.waitForTimeout(4_750);
  expect(historyRequests).toBe(completedHistoryRequests);
});


test('A normal background conversation completion persists a regular unread marker', async ({ page }) => {
  let authenticated = false;
  let completed = false;
  const unreadWrites: Array<{ id: string; unread: boolean; unread_origin?: string }> = [];
  let backgroundHydrationReads = 0;
  let releaseBackgroundHydration: (() => void) | undefined;
  const backgroundHydration = new Promise<void>(resolve => { releaseBackgroundHydration = resolve; });
  const workspace = { id: 'completed-unread-workspace', display_name: '完成未读工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = [
    {
      id: 'completed-unread-current', display_title: '当前会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
      streaming_callback_ready: true, write_available: true, execution_status: 'idle', unread: false, created_at: now, updated_at: now,
    },
    {
      id: 'completed-unread-background', display_title: '后台完成会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
      streaming_callback_ready: true, write_available: true, execution_status: 'unknown', unread: false, unread_origin: null, created_at: now, updated_at: now,
    },
  ];

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversation-activity')) {
      const conversation = conversations.find(item => item.id === 'completed-unread-background')!;
      if (completed) {
        conversation.unread = true;
        conversation.unread_origin = 'MANUAL';
        conversation.execution_status = 'idle';
        conversation.final_reply_preview = { event_id: 'completed-unread-final', content: '后台预览的最终回复。' };
      }
      return json(route, {
        conversations: completed ? [conversation] : [],
        running_binding_ids: completed ? [] : ['completed-unread-background'],
      });
    }
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/unread') && request.method() === 'PUT') {
      const id = path.split('/').at(-2)!;
      const conversation = conversations.find(item => item.id === id)!;
      const body = request.postDataJSON() as { unread: boolean; unread_origin?: string };
      conversation.unread = body.unread;
      conversation.unread_origin = body.unread ? body.unread_origin ?? 'MANUAL' : null;
      unreadWrites.push({ id, ...body });
      return json(route, conversation);
    }
    if (path.endsWith('/hydration')) {
      const bindingId = path.split('/').at(-2)!;
      if (bindingId === 'completed-unread-background') {
        backgroundHydrationReads += 1;
        await backgroundHydration;
      }
      return json(route, {
        events: {
          events: bindingId === 'completed-unread-background'
            ? [
                { id: 'completed-unread-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '后台预览对应的历史问题。', timestamp: now } },
                { id: 'completed-unread-final', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'completed-unread-user', content: '后台预览的最终回复。', final_reply: true, timestamp: now } },
              ]
            : [],
          next_cursor: bindingId === 'completed-unread-background' ? 'completed-unread-final' : null,
          history_cursor: null,
          result: { status: 'COMPLETED' },
        },
        context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
        readiness: { ready: true, execution_status: 'idle' },
      });
    }
    if (path.endsWith('/events')) return json(route, { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      const id = path.split('/').at(-1)!;
      return json(route, conversations.find(item => item.id === id));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/completed-unread-current');
  const backgroundRow = page.locator('[data-conversation-binding-id="completed-unread-background"]');
  await expect(backgroundRow.locator('.agent-workspace-conversation-running')).toBeVisible();

  completed = true;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));

  await expect(backgroundRow.locator('.agent-workspace-conversation-running')).toHaveCount(0);
  await expect(backgroundRow.getByRole('img', { name: '会话已完成，有未读回复' })).toBeVisible();
  await expect(backgroundRow.locator('.agent-workspace-conversation-alert')).toHaveCount(0);
  await expect.poll(() => backgroundHydrationReads).toBe(1);

  await backgroundRow.getByRole('button', { name: '后台完成会话', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: '正在加载会话' })).toBeVisible();
  await expect(page.getByText('后台预览的最终回复。', { exact: true })).toHaveCount(0);
  expect(backgroundHydrationReads).toBe(1);

  releaseBackgroundHydration?.();
  await expect(page.getByText('后台预览对应的历史问题。', { exact: true })).toBeVisible();
  await expect(page.getByText('后台预览的最终回复。', { exact: true })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: '正在加载会话' })).toHaveCount(0);
  await expect.poll(() => unreadWrites).toEqual([{ id: 'completed-unread-background', unread: false }]);
});


test('Resuming an unread conversation clears its unread marker before it renders as running', async ({ page }) => {
  let authenticated = false;
  let resumed = false;
  const unreadWrites: Array<{ unread: boolean; unread_origin?: string }> = [];
  const workspace = { id: 'resume-unread-workspace', display_name: '继续未读工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'resume-unread-conversation', display_title: '待继续未读会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'paused', unread: true, unread_origin: 'SYSTEM', created_at: now, updated_at: now,
  };
  const events = {
    events: [
      { id: 'resume-unread-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '继续前的任务', timestamp: now } },
    ],
    next_cursor: 'resume-unread-user', history_cursor: null, result: { status: 'PAUSED' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [{ ...conversation, execution_status: resumed ? 'running' : 'paused' }], next_cursor: null });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: resumed ? [conversation.id] : [] });
    if (path.endsWith('/hydration')) return json(route, {
      events: { ...events, result: { status: resumed ? 'RUNNING' : 'PAUSED' } },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: !resumed, execution_status: resumed ? 'running' : 'paused' },
    });
    if (path.endsWith('/resume') && request.method() === 'POST') {
      resumed = true;
      return json(route, { accepted: true, cursor: 'resume-unread-user' });
    }
    if (path.endsWith('/unread') && request.method() === 'PUT') {
      const body = request.postDataJSON() as { unread: boolean; unread_origin?: string };
      conversation.unread = body.unread;
      conversation.unread_origin = body.unread ? body.unread_origin ?? 'MANUAL' : null;
      unreadWrites.push(body);
      return json(route, conversation);
    }
    if (path.endsWith('/events')) return json(route, { ...events, result: { status: resumed ? 'RUNNING' : 'PAUSED' } });
    if (path.endsWith('/input-readiness')) return json(route, { ready: !resumed, execution_status: resumed ? 'running' : 'paused' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/resume-unread-conversation');
  const row = page.locator('[data-conversation-binding-id="resume-unread-conversation"]');
  await expect(page.getByRole('button', { name: '继续当前 Agent' })).toBeVisible();
  await expect(row.getByRole('img', { name: '会话已完成，有未读回复' })).toBeVisible();

  await page.getByRole('button', { name: '继续当前 Agent' }).click();

  await expect.poll(() => unreadWrites).toEqual([{ unread: false }]);
  // The API has accepted the resume; a fresh workspace activity projection is
  // authoritative for the shared sidebar row after this control transition.
  await page.reload();
  await expect(row.locator('.agent-workspace-conversation-running')).toBeVisible();
  await expect(row.locator('.agent-workspace-conversation-unread')).toHaveCount(0);
});


test('Sending a new message clears an unread marker before the conversation renders as running', async ({ page }) => {
  let authenticated = false;
  let sent = false;
  const unreadWrites: Array<{ unread: boolean; unread_origin?: string }> = [];
  const workspace = { id: 'send-unread-workspace', display_name: '发送未读工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'send-unread-conversation', display_title: '异常后待继续会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', unread: true, unread_origin: 'SYSTEM', created_at: now, updated_at: now,
  };
  const events = {
    events: [{ id: 'prior-error', event_type: 'ERROR', payload: { error_code: 'BadGatewayError', content: '上一轮模型服务不可用', timestamp: now } }],
    next_cursor: 'prior-error', history_cursor: null, result: { status: 'ERROR' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [{ ...conversation, execution_status: sent ? 'running' : 'idle' }], next_cursor: null });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: sent ? [conversation.id] : [] });
    if (path.endsWith('/hydration')) return json(route, {
      events: { ...events, result: { status: sent ? 'RUNNING' : 'ERROR' } },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: !sent, execution_status: sent ? 'running' : 'idle' },
    });
    if (path.endsWith('/messages') && request.method() === 'POST') {
      sent = true;
      return json(route, { accepted: true, cursor: 'continued-message' }, 202);
    }
    if (path.endsWith('/unread') && request.method() === 'PUT') {
      const body = request.postDataJSON() as { unread: boolean; unread_origin?: string };
      conversation.unread = body.unread;
      conversation.unread_origin = body.unread ? body.unread_origin ?? 'MANUAL' : null;
      unreadWrites.push(body);
      return json(route, conversation);
    }
    if (path.endsWith('/events')) return json(route, { ...events, result: { status: sent ? 'RUNNING' : 'ERROR' } });
    if (path.endsWith('/input-readiness')) return json(route, { ready: !sent, execution_status: sent ? 'running' : 'idle' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/send-unread-conversation');
  const row = page.locator('[data-conversation-binding-id="send-unread-conversation"]');
  await expect(row.getByRole('img', { name: '会话已完成，有未读回复' })).toBeVisible();

  await page.getByLabel('发送 Agent 消息').fill('请从失败处继续');
  await page.getByRole('button', { name: '发送消息' }).click();

  await expect.poll(() => unreadWrites).toEqual([{ unread: false }]);
  await expect(row.locator('.agent-workspace-conversation-running')).toBeVisible();
  await expect(row.locator('.agent-workspace-conversation-unread')).toHaveCount(0);
});

test('Opening a normal-list unread conversation marks it read while activity preview remains read-only', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'unread-workspace', display_name: '未读工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = ['unread-conversation-a', 'unread-conversation-b'].map((id, index) => ({
    id, display_title: index === 0 ? '未读会话 A' : '未读会话 B', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', unread: false, created_at: now, updated_at: now,
  }));
  const unreadWrites: Array<{ id: string; unread: boolean }> = [];

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
    if (path.endsWith('/unread') && request.method() === 'PUT') {
      const id = path.split('/').at(-2)!;
      const conversation = conversations.find(item => item.id === id)!;
      const body = request.postDataJSON() as { unread: boolean };
      conversation.unread = body.unread;
      unreadWrites.push({ id, unread: body.unread });
      return json(route, conversation);
    }
    if (path.endsWith('/events')) return json(route, { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      const id = path.split('/').at(-1)!;
      return json(route, conversations.find(item => item.id === id));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/unread-conversation-a');
  const conversationA = page.locator('[data-conversation-binding-id="unread-conversation-a"]').getByRole('button', { name: '未读会话 A', exact: true });
  const conversationB = page.locator('[data-conversation-binding-id="unread-conversation-b"]').getByRole('button', { name: '未读会话 B', exact: true });
  const unreadMarker = conversationA.locator('xpath=..').getByRole('img', { name: '会话已完成，有未读回复' });

  await conversationA.click({ button: 'right' });
  await page.getByRole('menuitem', { name: '标记为未读' }).click();
  await expect(unreadMarker).toBeVisible();
  await expect.poll(() => unreadWrites).toEqual([{ id: 'unread-conversation-a', unread: true }]);

  await page.reload();
  await expect(unreadMarker).toBeVisible();

  await conversationB.click();
  await expect(page).toHaveURL(/\/agent\/conversations\/unread-conversation-b$/);
  await expect(unreadMarker).toBeVisible();

  await conversationA.click();
  await expect(page).toHaveURL(/\/agent\/conversations\/unread-conversation-a$/);
  await expect(unreadMarker).toHaveCount(0);
  await expect.poll(() => unreadWrites).toEqual([
    { id: 'unread-conversation-a', unread: true },
    { id: 'unread-conversation-a', unread: false },
  ]);

  await conversationA.click({ button: 'right' });
  await page.getByRole('menuitem', { name: '标记为未读' }).click();
  await expect(unreadMarker).toBeVisible();

  await page.getByRole('button', { name: /查看活动会话/ }).click();
  const activity = page.getByRole('region', { name: '活动会话' });
  const activityConversationA = activity.getByRole('button', { name: '未读会话 A', exact: true });
  await activityConversationA.click();
  await expect(activity).toBeVisible();
  await page.mouse.move(1000, 200);
  await expect(activityConversationA.locator('xpath=..').getByRole('img', { name: '会话已完成，有未读回复' })).toBeVisible();
  await expect.poll(() => unreadWrites).toEqual([
    { id: 'unread-conversation-a', unread: true },
    { id: 'unread-conversation-a', unread: false },
    { id: 'unread-conversation-a', unread: true },
  ]);

  await activityConversationA.click({ button: 'right' });
  await page.getByRole('menuitem', { name: '标记为已读' }).click();
  await expect(activityConversationA).toHaveCount(0);
  await expect.poll(() => unreadWrites).toEqual([
    { id: 'unread-conversation-a', unread: true },
    { id: 'unread-conversation-a', unread: false },
    { id: 'unread-conversation-a', unread: true },
    { id: 'unread-conversation-a', unread: false },
  ]);

  await page.getByRole('button', { name: '返回工作区列表' }).click();
  await conversationA.click({ button: 'right' });
  await page.getByRole('menuitem', { name: '标记为未读' }).click();
  await page.getByRole('button', { name: /查看活动会话/ }).click();
  await expect(activityConversationA).toBeVisible();

  await activityConversationA.dblclick();
  await expect(page).toHaveURL(/\/agent\/conversations\/unread-conversation-a$/);
  await expect(activity).toHaveCount(0);
  await expect(unreadMarker).toHaveCount(0);
  await expect.poll(() => unreadWrites).toEqual([
    { id: 'unread-conversation-a', unread: true },
    { id: 'unread-conversation-a', unread: false },
    { id: 'unread-conversation-a', unread: true },
    { id: 'unread-conversation-a', unread: false },
    { id: 'unread-conversation-a', unread: true },
    { id: 'unread-conversation-a', unread: false },
  ]);
});

test('Opening an unread conversation keeps it read when an older list request finishes later', async ({ page }) => {
  let authenticated = false;
  let listReads = 0;
  let staleListDelivered = false;
  const unreadWrites: Array<{ id: string; unread: boolean }> = [];
  const workspace = { id: 'stale-unread-workspace', display_name: '未读竞态工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = ['stale-unread-conversation-a', 'stale-unread-conversation-b'].map((id, index) => ({
    id, display_title: index === 0 ? '竞态会话 A' : '竞态会话 B', title_state: index === 0 ? 'PENDING' : 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', unread: index === 0, created_at: now, updated_at: now,
  }));

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      listReads += 1;
      const snapshot = structuredClone(conversations);
      if (listReads === 2) {
        await new Promise(resolve => setTimeout(resolve, 2_000));
        staleListDelivered = true;
      }
      return json(route, { items: snapshot, next_cursor: null });
    }
    if (path.endsWith('/unread') && request.method() === 'PUT') {
      const id = path.split('/').at(-2)!;
      const conversation = conversations.find(item => item.id === id)!;
      const { unread } = request.postDataJSON() as { unread: boolean };
      conversation.unread = unread;
      unreadWrites.push({ id, unread });
      return json(route, conversation);
    }
    if (path.endsWith('/events')) return json(route, { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      const id = path.split('/').at(-1)!;
      return json(route, conversations.find(item => item.id === id));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/stale-unread-conversation-b');
  const conversationA = page.getByRole('button', { name: '竞态会话 A', exact: true });
  const conversationB = page.getByRole('button', { name: '竞态会话 B', exact: true });
  const unreadMarker = conversationA.locator('xpath=..').getByRole('img', { name: '会话已完成，有未读回复' });
  await expect(unreadMarker).toBeVisible();
  await expect.poll(() => listReads).toBeGreaterThanOrEqual(2);

  await conversationA.click();
  await expect(page).toHaveURL(/\/agent\/conversations\/stale-unread-conversation-a$/);
  await expect(unreadMarker).toHaveCount(0);
  await expect.poll(() => unreadWrites).toEqual([
    { id: 'stale-unread-conversation-a', unread: false },
  ]);
  await conversationB.click();
  await expect.poll(() => staleListDelivered).toBe(true);
  await expect(unreadMarker).toHaveCount(0);
});

for (const searchOnly of [true, false]) {
test(searchOnly ? 'Native conversation search opens and highlights a formal result' : 'Conversation sidebar opens an activity session without changing its scroll position or groups', async ({ page }) => {
  let authenticated = false;
  const runningConversationPossiblyStuck = true;
  const workspace = { id: 'sidebar-workspace', display_name: '侧栏工作区', desired_state: 'RUNNING', updated_at: now };
  const directory = {
    id: 'sidebar-directory', display_name: '归属工作区',
    current_version: { working_directory: '/runtime/workspace/project/directory' },
  };
  const directories = [
    directory,
    ...Array.from({ length: 18 }, (_, index) => ({
      id: `sidebar-extra-directory-${index}`,
      display_name: `额外工作区 ${index + 1}`,
      current_version: { working_directory: `/runtime/workspace/project/extra-${index}` },
    })),
  ];
  const conversations = [
    {
      id: 'sidebar-root-unread', display_title: '未读根会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
      streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      unread: true, unread_origin: 'SYSTEM',
      created_at: '2026-09-12T09:00:00Z', updated_at: '2026-09-12T09:10:00Z',
    },
    {
      id: 'sidebar-directory-pinned', display_title: '归属工作区会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
      streaming_callback_ready: true, write_available: true, execution_status: 'idle', work_directory_id: directory.id,
      created_at: '2026-09-12T10:03:00Z', updated_at: '2026-09-12T10:03:00Z',
    },
    {
      id: 'sidebar-directory-running', display_title: '运行中目标会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
      streaming_callback_ready: true, write_available: true, execution_status: 'running', work_directory_id: directory.id,
      unread: true, unread_origin: 'SYSTEM',
      created_at: '2026-09-12T09:30:00Z', updated_at: '2026-09-12T09:50:00Z',
    },
    ...['第一条较新会话', '第二条较新会话', '第三条较新会话'].map((display_title, index) => ({
      id: `sidebar-directory-newer-${index}`, display_title, title_state: 'MANUAL' as const, lifecycle: 'ACTIVE' as const,
      streaming_callback_ready: true, write_available: true, execution_status: 'idle', work_directory_id: directory.id,
      created_at: `2026-09-12T10:0${index}:00Z`, updated_at: `2026-09-12T10:0${index}:00Z`,
    })),
    {
      id: 'sidebar-search-target', display_title: '搜索目标会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
      archived_at: searchOnly ? now : null,
      streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      created_at: '2026-09-12T08:30:00Z', updated_at: '2026-09-12T08:30:00Z',
    },
  ];
  const unreadWrites: Array<{ id: string; unread: boolean }> = [];
  const pinnedWrites: Array<{ id: string; pinned: boolean }> = [];
  const workDirectoryRenameWrites: Array<{ id: string; display_name: string }> = [];
  const search = {
    id: 'sidebar-search', query: '精准定位', state: 'SUCCEEDED',
    next_cursor: searchOnly ? 'next-search-page' : null,
    hits: [{
      binding_id: 'sidebar-search-target', event_id: 'sidebar-search-event', title: '搜索目标会话',
      archived_at: searchOnly ? now : null,
      source: 'agent', timestamp: '2026-09-12T08:30:00Z', content: '这是需要精准定位的搜索内容。',
    }],
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversation-activity')) return json(route, {
      running_binding_ids: ['sidebar-directory-running'],
      possibly_stuck_binding_ids: runningConversationPossiblyStuck ? ['sidebar-directory-running'] : [],
      failed_binding_ids: ['sidebar-root-unread'],
    });
    if (path.endsWith('/pinned') && request.method() === 'PUT') {
      const bindingId = path.split('/').at(-2)!;
      const conversation = conversations.find(item => item.id === bindingId)!;
      conversation.pinned = Boolean(request.postDataJSON().pinned);
      pinnedWrites.push({ id: bindingId, pinned: conversation.pinned });
      return json(route, conversation);
    }
    if (path.endsWith('/unread') && request.method() === 'PUT') {
      const bindingId = path.split('/').at(-2)!;
      const conversation = conversations.find(item => item.id === bindingId)!;
      conversation.unread = Boolean(request.postDataJSON().unread);
      conversation.unread_origin = request.postDataJSON().unread_origin
        ?? (conversation.unread ? 'MANUAL' : null);
      unreadWrites.push({ id: bindingId, unread: conversation.unread });
      return json(route, conversation);
    }
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      const workDirectoryId = new URL(request.url()).searchParams.get('work_directory_id');
      return json(route, {
        items: conversations.filter(item => (item.work_directory_id ?? null) === workDirectoryId),
        next_cursor: null,
      });
    }
    if (path.endsWith('/conversations/sidebar-search-target/restore') && request.method() === 'POST') {
      const target = conversations.find(item => item.id === 'sidebar-search-target')!;
      target.archived_at = null;
      return json(route, target);
    }
    if (path.endsWith('/conversation-searches') && request.method() === 'POST') return json(route, search);
    if (path.endsWith('/conversation-searches/sidebar-search')) {
      if (new URL(request.url()).searchParams.has('cursor')) {
        await new Promise(resolve => setTimeout(resolve, 500));
        return json(route, { ...search, hits: Array.from({ length: 12 }, (_, index) => ({ ...search.hits[0], event_id: `next-page-${index}`, title: `下一页结果 ${index}`, content: '精准定位 '.repeat(70) })), next_cursor: null });
      }
      return json(route, search);
    }
    if (path.endsWith('/events')) {
      const bindingId = path.split('/').at(-2)!;
      const eventId = bindingId === 'sidebar-search-target' ? 'sidebar-search-event' : `${bindingId}-event`;
      return json(route, {
        events: [{ id: eventId, event_type: 'MESSAGE', payload: { source: 'agent', parent_id: '__root__', content: bindingId === 'sidebar-search-target' ? '这是需要精准定位的搜索内容。' : `会话 ${bindingId}`, timestamp: now } }],
        next_cursor: null, history_cursor: null, result: { status: bindingId === 'sidebar-directory-running' ? 'RUNNING' : 'COMPLETED' },
      });
    }
    if (path.endsWith(`/work-directories/${directory.id}`) && request.method() === 'PATCH') {
      directory.display_name = String(request.postDataJSON().display_name);
      workDirectoryRenameWrites.push({ id: directory.id, display_name: directory.display_name });
      return json(route, directory);
    }
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: directories,
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      const id = path.split('/').at(-1)!;
      return json(route, conversations.find(item => item.id === id));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/sidebar-root-unread');

  // Verify search directly before the unrelated sidebar layout assertions.
  await page.getByRole('button', { name: '搜索会话' }).click();
  await page.getByLabel('搜索会话内容').fill('精准定位');
  await page.getByLabel('搜索会话内容').press('Enter');
  if (searchOnly) {
    const results = page.locator('.agent-conversation-search-results');
    await expect(results.getByRole('button', { name: /搜索目标会话/ })).toBeVisible();
    await results.evaluate(element => { element.scrollTop = element.scrollHeight; });
    await results.dispatchEvent('wheel', { deltaY: 20 });
    const arc = results.locator('.search-pull-arc');
    const pullRegion = results.locator('.search-pull-more');
    await expect.poll(async () => Number(await arc.getAttribute('data-progress'))).toBeGreaterThan(0);
    const cancelled = await results.evaluate(element => !element.dispatchEvent(new WheelEvent('wheel', { deltaY: -5, cancelable: true, bubbles: true })));
    expect(cancelled).toBe(true);
    await page.waitForTimeout(500);
    await expect.poll(async () => Number(await arc.getAttribute('data-progress'))).toBe(0);
    await expect.poll(async () => pullRegion.evaluate(element => element.getBoundingClientRect().height)).toBe(0);
    await expect(page.locator('.search-pull-more')).not.toBeVisible();
    for (let i = 0; i < 8; i++) await results.dispatchEvent('wheel', { deltaY: 600 });
    await page.waitForTimeout(500);
    await expect(page.locator('.search-orbit-particles')).toHaveCount(0);
    await expect.poll(async () => pullRegion.evaluate(element => element.getBoundingClientRect().height)).toBe(0);
    await results.dispatchEvent('touchstart', { touches: [{ identifier: 1, clientY: 700, clientX: 0 }] });
    for (let i = 0; i < 15; i++) {
      await page.waitForTimeout(55);
      await results.dispatchEvent('touchmove', { touches: [{ identifier: 1, clientY: 670 - i * 30, clientX: 0 }] });
    }
    await expect(arc).toHaveAttribute('data-ready', 'true');
    await expect.poll(async () => pullRegion.evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThan(110);
    await page.waitForTimeout(500);
    await expect(page.locator('.search-orbit-particles')).toHaveCount(0);
    await results.dispatchEvent('touchmove', { touches: [{ identifier: 1, clientY: 330, clientX: 0 }] });
    await expect(arc).toHaveAttribute('data-ready', 'false');
    await expect(arc).toBeVisible();
    await expect(page.locator('.search-orbit-particles')).toHaveCount(0);
    for (let i = 0; i < 5; i++) {
      await page.waitForTimeout(55);
      await results.dispatchEvent('touchmove', { touches: [{ identifier: 1, clientY: 300 - i * 30, clientX: 0 }] });
    }
    await results.dispatchEvent('touchend', { touches: [] });
    await expect(page.locator('.search-orbit-particles path')).toHaveCount(8);
    const readingTop = await results.evaluate(element => element.scrollTop);
    await expect(page.locator('.search-pull-more')).toHaveCount(0);
    await expect(results.getByRole('button', { name: /下一页结果 0 / })).toHaveCount(1);
    await expect.poll(async () => results.evaluate(element => element.scrollTop)).toBe(readingTop);
    expect(await results.evaluate(element => element.scrollHeight - element.clientHeight - element.scrollTop)).toBeGreaterThan(200);
  }
  await page.getByRole('dialog').getByRole('button', { name: /搜索目标会话/ }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/sidebar-search-target$/);
  await expect(page.locator('[data-conversation-event-id="sidebar-search-event"]')).toHaveClass(/conversation-search-target/);
  if (searchOnly) {
    await expect(page.getByRole('button', { name: '恢复会话' })).toBeVisible();
    await page.getByRole('button', { name: '恢复会话' }).click();
    await expect(page.getByRole('alertdialog')).toContainText('其他会话保持归档');
    await page.getByRole('alertdialog').getByRole('button', { name: '恢复并继续', exact: true }).click();
    await expect(page.getByRole('button', { name: '恢复会话' })).toHaveCount(0);
    await expect(page.locator('[data-conversation-binding-id="sidebar-search-target"]')).toBeVisible();
    return;
  }
  await page.goto('/agent/conversations/sidebar-root-unread');

  const sidebarList = page.locator('.agent-workbench-list');
  await expect(sidebarList).toBeVisible();
  const rootGroup = page.locator('.agent-workspace-group').filter({ hasText: '根工作区' });
  const rootCreate = rootGroup.getByRole('button', { name: '在根工作区中新建会话' });
  await expect(rootGroup.getByRole('button', { name: '工作区操作 根工作区' })).toHaveCount(0);
  await expect(rootCreate).toBeVisible();
  const workspaceGroup = page.locator('.agent-workspace-group').filter({ hasText: '归属工作区' });
  const workspaceCreate = workspaceGroup.getByRole('button', { name: '在归属工作区中新建会话' });
  const workspaceActions = workspaceGroup.getByRole('button', { name: '工作区操作 归属工作区' });
  await expect(workspaceCreate).toBeVisible();
  await expect(workspaceActions).toBeVisible();
  const workspaceConversation = page.getByRole('button', { name: '归属工作区会话', exact: true });
  await expect(workspaceGroup.locator('.agent-workspace-group-actions')).toHaveCSS('opacity', '0');
  await workspaceConversation.hover();
  await expect(workspaceGroup.locator('.agent-workspace-group-actions')).toHaveCSS('opacity', '0');
  await expect(workspaceGroup).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(workspaceGroup.locator('header')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await workspaceGroup.locator('header').hover();
  await expect(workspaceGroup.locator('.agent-workspace-group-actions')).toHaveCSS('opacity', '1');
  await expect(workspaceGroup).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(workspaceGroup.locator('header')).toHaveCSS('background-color', 'rgb(229, 242, 233)');
  await workspaceActions.click();
  const workspaceMenu = page.getByRole('menu', { name: '工作区操作菜单：归属工作区' });
  await expect(workspaceMenu.getByRole('menuitem', { name: '编辑' })).toBeVisible();
  const [workspaceActionBounds, workspaceMenuBounds] = await Promise.all([
    workspaceActions.boundingBox(),
    workspaceMenu.boundingBox(),
  ]);
  const workspaceHeaderBounds = await workspaceGroup.locator('header').boundingBox();
  expect(workspaceActionBounds).not.toBeNull();
  expect(workspaceMenuBounds).not.toBeNull();
  expect(workspaceHeaderBounds).not.toBeNull();
  expect(workspaceMenuBounds!.x).toBe(workspaceHeaderBounds!.x);
  expect(workspaceMenuBounds!.y).toBeGreaterThan(workspaceHeaderBounds!.y);
  await expect(workspaceMenu).toHaveCSS('z-index', '1000');
  await expect(workspaceMenu.getByRole('menuitem', { name: '新建会话' })).toHaveCount(0);
  await expect(workspaceMenu.getByRole('menuitem', { name: '删除' })).toBeVisible();
  await workspaceMenu.getByRole('menuitem', { name: '编辑' }).click();
  const editor = page.getByRole('dialog', { name: '编辑工作区' });
  await editor.getByLabel('工作区名称').fill('改名后的工作区');
  await editor.getByRole('button', { name: '保存' }).click();
  await expect.poll(() => workDirectoryRenameWrites).toEqual([{ id: directory.id, display_name: '改名后的工作区' }]);
  await expect(page.locator('.agent-workspace-group').filter({ hasText: '改名后的工作区' }).getByRole('button', { name: '收起工作区 改名后的工作区' })).toBeVisible();
  await sidebarList.evaluate(element => { element.scrollTop = element.scrollHeight; });
  const sidebarScrollTop = await sidebarList.evaluate(element => element.scrollTop);
  expect(sidebarScrollTop).toBeGreaterThan(0);
  await page.reload();
  await expect.poll(() => sidebarList.evaluate(element => element.scrollTop)).toBeGreaterThanOrEqual(sidebarScrollTop);

  const pinnedConversation = page.getByRole('button', { name: '归属工作区会话', exact: true });
  await pinnedConversation.click({ button: 'right' });
  await page.getByRole('menuitem', { name: '置顶' }).click();
  const pinnedSection = page.getByRole('region', { name: '置顶会话' });
  const pinnedSectionToggle = pinnedSection.getByRole('button', { name: '收起置顶会话' });
  await expect(pinnedSection.getByRole('button', { name: '归属工作区会话', exact: true })).toBeVisible();
  await expect(pinnedSectionToggle).toHaveAttribute('aria-expanded', 'true');
  const [pinnedHeaderBounds, pinnedToggleBounds] = await Promise.all([
    pinnedSection.locator('header').boundingBox(),
    pinnedSectionToggle.boundingBox(),
  ]);
  expect(pinnedHeaderBounds).not.toBeNull();
  expect(pinnedToggleBounds).not.toBeNull();
  expect(pinnedToggleBounds!.width).toBe(pinnedHeaderBounds!.width);
  await pinnedSectionToggle.click();
  await expect(pinnedSection.getByRole('button', { name: '归属工作区会话', exact: true })).toBeHidden();
  const expandPinnedSection = pinnedSection.getByRole('button', { name: '展开置顶会话' });
  await expect(expandPinnedSection).toHaveAttribute('aria-expanded', 'false');
  await expandPinnedSection.click();
  await expect(pinnedSection.getByRole('button', { name: '归属工作区会话', exact: true })).toBeVisible();
  await expect.poll(() => pinnedWrites).toEqual([{ id: 'sidebar-directory-pinned', pinned: true }]);
  await expect(page.locator('.agent-workspace-group').filter({ hasText: '改名后的工作区' }).getByRole('button', { name: '归属工作区会话', exact: true })).toHaveCount(0);

  await page.reload();
  const persistedPinnedConversation = page.getByRole('region', { name: '置顶会话' }).getByRole('button', { name: '归属工作区会话', exact: true });
  await expect(persistedPinnedConversation).toBeVisible();
  await persistedPinnedConversation.click({ button: 'right' });
  await page.getByRole('menuitem', { name: '取消置顶' }).click();
  await expect(page.getByRole('region', { name: '置顶会话' })).toHaveCount(0);
  await expect.poll(() => pinnedWrites).toEqual([
    { id: 'sidebar-directory-pinned', pinned: true },
    { id: 'sidebar-directory-pinned', pinned: false },
  ]);
  await expect(page.locator('.agent-workspace-group').filter({ hasText: '改名后的工作区' }).getByRole('button', { name: '归属工作区会话', exact: true })).toBeVisible();

  await page.reload();
  const directoryGroup = page.locator('.agent-workspace-group').filter({ hasText: '改名后的工作区' });
  await directoryGroup.getByRole('button', { name: '收起工作区 改名后的工作区' }).click();
  await expect(directoryGroup.getByRole('button', { name: '展开工作区 改名后的工作区' })).toBeVisible();
  const rootConversation = sidebarList.getByRole('button', { name: '未读根会话', exact: true });
  await rootConversation.click();
  await expect.poll(() => unreadWrites).toEqual([{ id: 'sidebar-root-unread', unread: false }]);
  const runningRowInWorkspaceList = page.locator('[data-conversation-binding-id="sidebar-directory-running"]');
  await expect(runningRowInWorkspaceList).toHaveCount(0);
  const sidebarScrollTopBeforeActivity = await sidebarList.evaluate(element => element.scrollTop);

  await page.getByRole('button', { name: /查看活动会话/ }).click();
  const activity = page.getByRole('region', { name: '活动会话' });
  await expect(activity).toBeVisible();
  await expect.poll(() => activity.locator('[data-conversation-binding-id]').evaluateAll(rows => rows.map(row => row.getAttribute('data-conversation-binding-id')))).toEqual([
    'sidebar-directory-running',
  ]);
  const stalledRow = activity.locator('[data-conversation-binding-id="sidebar-directory-running"]');
  const stalledAlert = stalledRow.getByRole('img', { name: '会话正在运行但后台长时间未产生可确认进展' });
  await expect(stalledAlert).toBeVisible();
  await expect(stalledAlert).toHaveCSS('color', 'rgb(197, 63, 63)');
  await expect(stalledAlert).toHaveClass(/running/);

  const runningConversation = activity.getByRole('button', { name: '运行中目标会话', exact: true });
  await runningConversation.click();
  await expect(page).toHaveURL(/\/agent\/conversations\/sidebar-root-unread$/);
  await expect(activity).toBeVisible();
  await expect(runningConversation).toHaveClass(/active/);
  await expect(page.getByText('会话 sidebar-directory-running', { exact: true })).toBeVisible();

  await runningConversation.dblclick();
  await expect(page).toHaveURL(/\/agent\/conversations\/sidebar-directory-running$/);
  await expect(activity).toHaveCount(0);
  await expect.poll(() => sidebarList.evaluate(element => element.scrollTop)).toBe(sidebarScrollTopBeforeActivity);
  await expect(directoryGroup.getByRole('button', { name: '展开工作区 改名后的工作区' })).toBeVisible();
  await expect(runningRowInWorkspaceList).toHaveCount(0);
  await expect(page.getByText('会话 sidebar-directory-running', { exact: true })).toBeVisible();
  await expect.poll(() => unreadWrites).toEqual([
    { id: 'sidebar-root-unread', unread: false },
    { id: 'sidebar-directory-running', unread: false },
  ]);

  await page.getByRole('button', { name: '搜索会话' }).click();
  await page.getByLabel('搜索会话内容').fill('精准定位');
  await page.getByLabel('搜索会话内容').press('Enter');
  await page.getByRole('dialog').getByRole('button', { name: /搜索目标会话/ }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/sidebar-search-target$/);
  await expect(page.locator('[data-conversation-event-id="sidebar-search-event"]')).toHaveClass(/conversation-search-target/);
});
}

test('Agent session exits the first-screen gate when hydration never settles', async ({ page }) => {
  let authenticated = false;
  let hydrationReads = 0;
  let releaseHydration: (() => void) | undefined;
  const delayedHydration = new Promise<void>(resolve => { releaseHydration = resolve; });
  const workspace = {
    id: 'hydration-timeout-workspace', display_name: '水合超时工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'hydration-timeout-conversation', display_title: '水合响应体超时会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  };
  const hydration = {
    events: {
      events: [
        { id: 'hydration-recovered-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '恢复读取后的问题', timestamp: now } },
        { id: 'hydration-recovered-agent', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'hydration-recovered-user', content: '已重新读取会话。', timestamp: now } },
      ],
      next_cursor: 'hydration-recovered-agent', history_cursor: null, result: { status: 'COMPLETED' },
    },
    context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
    readiness: { ready: true, execution_status: 'idle' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/hydration')) {
      hydrationReads += 1;
      if (hydrationReads === 1) await delayedHydration;
      return json(route, hydration);
    }
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/hydration-timeout-conversation');
  await expect.poll(() => hydrationReads).toBe(1);
  const timeoutAlert = page.getByRole('alert');
  await expect(timeoutAlert).toContainText('会话暂时无法读取', { timeout: 14_000 });
  await expect(timeoutAlert).toContainText('读取会话超时，请重试。');
  await expect(timeoutAlert.getByRole('button', { name: '重新读取会话' })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: '正在加载会话' })).toHaveCount(0);
  expect(hydrationReads).toBe(1);

  await page.clock.install();
  await page.clock.fastForward(8_100);
  await expect(timeoutAlert.getByRole('button', { name: '重新读取会话' })).toBeVisible();
  await timeoutAlert.getByRole('button', { name: '重新读取会话' }).click();
  await expect(page.getByText('已重新读取会话。', { exact: true })).toBeVisible();
  expect(releaseHydration).toBeDefined();
  releaseHydration?.();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(hydrationReads).toBe(2);
});

test('Agent session keeps background activity visible without readiness polling or preview-suppressed unread', async ({ page }) => {
  let authenticated = false;
  let backgroundRunning = true;
  let inputReadinessReads = 0;
  let pinnedConversationReads = 0;
  const activityActiveBindings: Array<string | null> = [];
  const workspace = {
    id: 'activity-regression-workspace', display_name: '活动回归工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const foreground = {
    id: 'activity-foreground', display_title: '当前正式会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };
  const background = {
    id: 'activity-background', display_title: '后台运行会话', title_state: 'MANUAL', lifecycle: 'ACTIVE', pinned: true,
    streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
  };
  const conversations = [foreground, background];

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/pinned-conversations')) {
      pinnedConversationReads += 1;
      return json(route, conversations.filter(item => item.pinned).map(item => item.id === background.id
        ? { ...item, unread: !backgroundRunning, unread_origin: !backgroundRunning ? 'MANUAL' : null }
        : item));
    }
    if (path.endsWith('/conversation-activity')) {
      activityActiveBindings.push(url.searchParams.get('active_binding_id'));
      return json(route, {
        running_binding_ids: backgroundRunning ? [background.id] : [],
        conversations: conversations.map(item => item.id === background.id
          ? { ...item, unread: !backgroundRunning, unread_origin: !backgroundRunning ? 'MANUAL' : null }
          : item),
      });
    }
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, {
      items: conversations.map(item => item.id === background.id
        ? { ...item, execution_status: backgroundRunning ? 'running' : 'idle', unread: !backgroundRunning, unread_origin: !backgroundRunning ? 'MANUAL' : null }
        : item),
      next_cursor: null,
    });
    if (path.endsWith('/hydration')) {
      const bindingId = path.split('/').at(-2)!;
      return json(route, {
        events: { events: [], next_cursor: null, history_cursor: null, result: { status: bindingId === background.id && backgroundRunning ? 'RUNNING' : 'COMPLETED' } },
        context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
        readiness: { ready: bindingId !== background.id || !backgroundRunning, execution_status: bindingId === background.id && backgroundRunning ? 'running' : 'idle' },
      });
    }
    if (path.endsWith('/input-readiness')) {
      inputReadinessReads += 1;
      return json(route, { ready: true, execution_status: 'idle' });
    }
    if (path.endsWith('/events')) return json(route, { events: [], next_cursor: null, history_cursor: null, result: { status: backgroundRunning ? 'RUNNING' : 'COMPLETED' } });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => item.id === path.split('/').at(-1)!));
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${foreground.id}`);
  const backgroundRow = page.getByLabel('置顶会话').locator(`[data-conversation-binding-id="${background.id}"]`);
  await expect(backgroundRow.getByRole('img', { name: '会话正在运行' })).toBeVisible();

  await page.getByRole('button', { name: /查看活动会话/ }).click();
  const activity = page.getByRole('region', { name: '活动会话' });
  await activity.getByRole('button', { name: background.display_title, exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/agent/conversations/${foreground.id}$`));
  await expect.poll(() => activityActiveBindings.at(-1)).toBe(foreground.id);

  // A stable running hydration must not start an exact readiness polling loop.
  await page.waitForTimeout(2_500);
  expect(inputReadinessReads).toBeLessThanOrEqual(1);

  await activity.getByRole('button', { name: '返回工作区列表' }).click();
  backgroundRunning = false;
  // The activity projection owns background-completion unread persistence;
  // the browser must refresh the separate pinned projection as well.
  await page.waitForTimeout(16_000);
  await expect.poll(() => pinnedConversationReads).toBeGreaterThanOrEqual(2);
  await expect(backgroundRow.getByRole('img', { name: '会话已完成，有未读回复' })).toBeVisible();
});

test('Accepted message keeps a historical conversation in creation-time order', async ({ page }) => {
  let authenticated = false;
  let accepted = false;
  const workspace = { id: 'recent-activity-workspace', display_name: '创建时间排序工作区', desired_state: 'RUNNING', updated_at: now };
  const conversations = [
    {
      id: 'recent-activity-current', display_title: '当前会话', title_state: 'MANUAL' as const,
      lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      created_at: '2026-09-12T09:30:00Z', updated_at: '2026-09-12T09:30:00Z', sort_key: '3',
    },
    {
      id: 'recent-activity-middle', display_title: '中间会话', title_state: 'MANUAL' as const,
      lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      created_at: '2026-09-12T09:20:00Z', updated_at: '2026-09-12T09:20:00Z', sort_key: '2',
    },
    {
      id: 'recent-activity-history', display_title: '历史会话', title_state: 'MANUAL' as const,
      lifecycle: 'ACTIVE' as const, streaming_callback_ready: true, write_available: true, execution_status: 'idle',
      created_at: '2026-09-12T09:10:00Z', updated_at: '2026-09-12T09:10:00Z', sort_key: '1',
    },
  ];

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      // Keep returning the original order. The immediate move must not wait
      // for a refreshed server list projection.
      return json(route, { items: conversations, next_cursor: null });
    }
    if (path.endsWith('/messages') && request.method() === 'POST') {
      accepted = true;
      return json(route, { accepted: true, cursor: 'recent-activity-user-event' });
    }
    if (path.endsWith('/hydration')) return json(route, {
      events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } },
      context: { model_name: 'recent-activity-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
      readiness: { ready: true, execution_status: 'idle' },
    });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'idle' });
    if (path.endsWith('/context')) return json(route, { model_name: 'recent-activity-model', window_tokens: 128_000, used_tokens: 0, usage_current: true });
    if (path.endsWith('/model-providers')) return json(route, []);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') {
      return json(route, conversations.find(item => path.endsWith(item.id)));
    }
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/recent-activity-history');
  const composer = page.getByLabel('发送 Agent 消息');
  await expect(composer).toBeVisible();
  await composer.fill('继续历史会话，但不要改变排序');
  await page.getByLabel('发送消息').click();
  await expect.poll(() => accepted).toBe(true);

  const rootRows = page.locator('.agent-workspace-group').filter({ hasText: '根工作区' }).locator('[data-conversation-binding-id]');
  await expect.poll(() => rootRows.evaluateAll(rows => rows.map(row => row.getAttribute('data-conversation-binding-id')))).toEqual([
    'recent-activity-current', 'recent-activity-middle', 'recent-activity-history',
  ]);
});

test('Opening an unsubmitted draft clears a running conversation presentation', async ({ page }) => {
  let authenticated = false;
  const workspace = { id: 'draft-from-running-workspace', display_name: '运行会话草稿隔离', desired_state: 'RUNNING', updated_at: now };
  const runningConversation = {
    id: 'draft-from-running-conversation', display_title: '仍在运行的旧会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const runningEvents = {
    events: [
      { id: 'draft-from-running-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '仍在运行', timestamp: now } },
      { id: 'draft-from-running-thought', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'draft-from-running-user', content: '旧会话过程', timestamp: now } },
    ], next_cursor: 'draft-from-running-thought', history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [runningConversation], next_cursor: null });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [runningConversation.id] });
    if (path.endsWith('/hydration')) return json(route, {
      events: runningEvents,
      context: { model_name: 'draft-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: false, execution_status: 'running' },
    });
    if (path.endsWith('/events')) return json(route, runningEvents);
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' }, },
    });
    if (path.endsWith('/context')) return json(route, { model_name: 'draft-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'draft-provider', name: '草稿模型', connection_state: 'CONNECTED', models: [{ model_name: 'draft-model', enabled: true, is_default: true }] }]);
    if (path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, runningConversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto('/agent/conversations/draft-from-running-conversation');
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await page.getByRole('button', { name: '收起工作区 根工作区' }).hover();
  await page.getByRole('button', { name: '在根工作区中新建会话' }).click();
  await expect(page.getByRole('button', { name: '新会话配置', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0);
  await expect(page.getByText('正在同步 Agent 状态', { exact: true })).toHaveCount(0);
  await expect(page.getByText('正在提交消息', { exact: true })).toHaveCount(0);
  await expect(page.getByLabel('发送 Agent 消息')).toBeEditable();
});

test('Deleting a stale conversation row treats the server-side missing binding as deleted', async ({ page }) => {
  let authenticated = false;
  let deleteRequests = 0;
  const workspace = {
    id: 'stale-delete-workspace', display_name: '删除竞态工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const conversation = {
    id: 'stale-delete-conversation', display_title: '已删除的会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith(`/conversations/${conversation.id}`) && request.method() === 'DELETE') {
      deleteRequests += 1;
      return json(route, { error: { code: 'AGENT_CONVERSATION_NOT_FOUND', message: '会话不存在或已删除' } }, 404);
    }
    if (path.endsWith('/hydration')) return json(route, {
      events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } },
      context: { model_name: 'stale-delete-model', window_tokens: 128_000, used_tokens: 0, usage_current: true },
      readiness: { ready: true, execution_status: 'idle' },
    });
    if (path.endsWith('/conversation-activity')) return json(route, {
      running_binding_ids: [], condensing_binding_ids: [], condensation_failed_binding_ids: [],
      possibly_stuck_binding_ids: [], failed_binding_ids: [],
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);
  const conversationRow = page.locator(`[data-conversation-binding-id="${conversation.id}"]`);
  await expect(conversationRow).toBeVisible();
  await conversationRow.hover();
  await conversationRow.click({ button: 'right' });
  await page.getByRole('menuitem', { name: '删除', exact: true }).click();
  await page.getByRole('button', { name: '确认删除' }).click();

  await expect.poll(() => deleteRequests).toBe(1);
  await expect(page.locator(`[data-conversation-binding-id="${conversation.id}"]`)).toHaveCount(0);
  await expect(page.getByText('会话不存在或已删除')).toHaveCount(0);
});

test('A binding confirmed missing by background event synchronization clears its transcript and stops retries', async ({ page }) => {
  let authenticated = false;
  let releaseEventsRead: (() => void) | undefined;
  let eventReads = 0;
  const eventsRead = new Promise<void>(resolve => { releaseEventsRead = resolve; });
  const workspace = {
    id: 'background-missing-workspace', display_name: '后台删除工作区', desired_state: 'RUNNING', updated_at: now,
  };
  const deleted = {
    id: 'background-missing-conversation', display_title: '已删除但仍缓存的会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'running',
    created_at: now, updated_at: now,
  };
  const survivor = {
    id: 'background-missing-survivor', display_title: '仍存在的会话', title_state: 'MANUAL',
    lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    created_at: now, updated_at: now,
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, user)
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [deleted, survivor], next_cursor: null });
    if (path.endsWith(`/conversations/${deleted.id}`) && request.method() === 'GET') return json(route, deleted);
    if (path.endsWith(`/conversations/${survivor.id}`) && request.method() === 'GET') return json(route, survivor);
    if (path.endsWith('/hydration')) return json(route, {
      events: { events: [{ id: 'deleted-message', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: '__root__', content: '这段缓存的会话正文必须消失', timestamp: now } }], next_cursor: null, history_cursor: null, result: { status: 'RUNNING' } },
      context: { model_name: 'missing-model', window_tokens: 128_000, used_tokens: 1, usage_current: true },
      readiness: { ready: false, execution_status: 'running' },
    });
    if (path.endsWith('/events')) {
      eventReads += 1;
      await eventsRead;
      return json(route, { error: { code: 'AGENT_CONVERSATION_NOT_FOUND', message: '会话不存在或已删除' } }, 404);
    }
    if (path.endsWith('/conversation-activity')) return json(route, {
      running_binding_ids: [], condensing_binding_ids: [], condensation_failed_binding_ids: [],
      possibly_stuck_binding_ids: [], failed_binding_ids: [],
    });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
    });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' },
      working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [],
      runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${deleted.id}`);
  await expect(page.getByText('这段缓存的会话正文必须消失')).toBeVisible();
  await expect.poll(() => eventReads).toBe(1);
  releaseEventsRead?.();
  await expect(page).not.toHaveURL(new RegExp(`/agent/conversations/${deleted.id}$`));
  await expect(page.locator(`[data-conversation-binding-id="${deleted.id}"]`)).toHaveCount(0);
  await expect(page.getByText('这段缓存的会话正文必须消失')).toHaveCount(0);
  // A first-screen query and a recovery query may already be in flight when
  // the authoritative 404 arrives. Once those settle, no delayed callback may
  // restart the deleted binding's event stream.
  await page.waitForTimeout(1_500);
  const readsAfterInflightDrain = eventReads;
  await page.waitForTimeout(2_000);
  expect(eventReads).toBe(readsAfterInflightDrain);
});


test('Pausing immediately updates the controls before the readiness projection catches up', async ({ page }) => {
  let authenticated = false;
  let paused = false;
  let pauseProjectionAvailable = false;
  let resumed = false;
  let stream: WebSocketRoute | undefined;
  const workspace = { id: 'pause-resume-workspace', display_name: '暂停继续工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'pause-resume-conversation', display_title: '暂停继续会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const taskStartedAt = new Date(Date.now() - 3 * 60 * 60 * 1_000).toISOString();
  const events = {
    events: [{ id: 'pause-resume-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '继续前的任务', timestamp: taskStartedAt } }],
    next_cursor: 'pause-resume-user', history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', socket => { stream = socket; });
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const status = resumed ? 'running' : paused && pauseProjectionAvailable ? 'paused' : 'running';
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [{ ...conversation, execution_status: status }], next_cursor: null });
    // The activity catalog may lag the formal pause readiness transition.
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [conversation.id] });
    if (path.endsWith('/hydration')) return json(route, {
      events: { ...events, result: { status: status === 'running' ? 'RUNNING' : 'PAUSED' } },
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: status !== 'running', execution_status: status },
    });
    if (path.endsWith('/interrupt') && request.method() === 'POST') { paused = true; return json(route, { accepted: true }, 202); }
    if (path.endsWith('/resume') && request.method() === 'POST') { resumed = true; return json(route, { accepted: true, cursor: 'pause-resume-user' }, 202); }
    if (path.endsWith('/events')) return json(route, { ...events, result: { status: status === 'running' ? 'RUNNING' : 'PAUSED' } });
    if (path.endsWith('/input-readiness')) return json(route, { ready: status !== 'running', execution_status: status });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect.poll(() => Boolean(stream)).toBe(true);

  await page.getByRole('button', { name: '暂停当前 Agent' }).click();
  await expect(page.getByRole('button', { name: '暂停请求已发送' })).toBeDisabled();
  await expect(page.getByText('正在暂停 Agent', { exact: true })).toBeVisible();
  stream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'pause-interruption', event_type: 'ERROR', payload: { source_type: 'AgentErrorEvent', parent_id: 'pause-resume-user', content: 'Tool call interrupted before completion. The conversation was paused.', timestamp: now } },
  }));
  await expect(page.getByRole('button', { name: '暂停请求已发送' })).toBeDisabled();
  stream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'pause-interrupt', event_type: 'STATE', payload: { source_type: 'InterruptEvent', source: 'user', parent_id: 'pause-interruption', timestamp: now } },
  }));

  pauseProjectionAvailable = true;
  await expect(page.getByRole('button', { name: '继续当前 Agent' })).toBeVisible();
  await expect(page.getByText('正在思考', { exact: true })).toHaveCount(0);
  await page.getByRole('button', { name: '继续当前 Agent' }).click();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  stream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'pause-resume-progress', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'pause-resume-user', content: '恢复后无需刷新即可看到这条进展。', thought: '恢复后无需刷新即可看到这条进展。', timestamp: new Date().toISOString() } },
  }));
  await expect(page.getByText('恢复后无需刷新即可看到这条进展。', { exact: true })).toBeVisible();
  await expect(page.getByText(/已耗时 [0-9]+秒/, { exact: true })).toBeVisible();
  await expect(page.getByText(/已耗时 [0-9]+小时/)).toHaveCount(0);
});


test('Esc requires a second press before pausing the active Agent', async ({ page }) => {
  let authenticated = false;
  let interruptRequests = 0;
  const workspace = { id: 'escape-pause-workspace', display_name: 'Esc 暂停工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'escape-pause-conversation', display_title: 'Esc 暂停会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  const events = {
    events: [{ id: 'escape-pause-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '正在执行 Esc 暂停测试', timestamp: now } }],
    next_cursor: 'escape-pause-user', history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [conversation.id] });
    if (path.endsWith('/hydration')) return json(route, {
      events, context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: false, execution_status: 'running' },
    });
    if (path.endsWith('/interrupt') && request.method() === 'POST') { interruptRequests += 1; return json(route, { accepted: true }, 202); }
    if (path.endsWith('/events')) return json(route, events);
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();

  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: '再次按 Esc 暂停当前 Agent' })).toHaveText('Esc');
  expect(interruptRequests).toBe(0);

  await page.waitForTimeout(1_600);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  expect(interruptRequests).toBe(0);

  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await expect.poll(() => interruptRequests).toBe(1);
});


test('Pausing before the first Agent event immediately replaces the submitting status', async ({ page }) => {
  let authenticated = false;
  let releaseInterrupt: (() => void) | undefined;
  const interruptPending = new Promise<void>(resolve => { releaseInterrupt = resolve; });
  const workspace = { id: 'pause-first-event-workspace', display_name: '首事件暂停工作区', desired_state: 'RUNNING', updated_at: now };
  const conversation = {
    id: 'pause-first-event-conversation', display_title: '首事件暂停会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'running', created_at: now, updated_at: now,
  };
  let firstMessageAccepted = false;
  const events = {
    events: [],
    next_cursor: null, history_cursor: null, result: { status: 'RUNNING' },
  };

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login') && request.method() === 'POST') { authenticated = true; return json(route, user); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: [conversation], next_cursor: null });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [conversation.id] });
    if (path.endsWith('/hydration')) return json(route, {
      events,
      context: { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true },
      readiness: { ready: true, execution_status: firstMessageAccepted ? 'running' : 'idle' },
    });
    if (path.endsWith('/messages') && request.method() === 'POST') {
      firstMessageAccepted = true;
      return json(route, { accepted: true, cursor: 'pause-first-event-user' }, 202);
    }
    if (path.endsWith('/interrupt') && request.method() === 'POST') {
      await interruptPending;
      return json(route, { accepted: true }, 202);
    }
    if (path.endsWith('/events')) return json(route, events);
    if (path.endsWith('/input-readiness')) return json(route, { ready: false, execution_status: 'running' });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/context')) return json(route, { model_name: 'test-model', window_tokens: 128_000, used_tokens: 1_024, usage_current: true });
    if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] });
    if (path.endsWith('/workspace')) return json(route, {
      root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
      work_directory: null, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } },
    });
    if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversation);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });

  await page.goto('/');
  await login(page);
  await page.goto(`/agent/conversations/${conversation.id}`);
  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('尚未出现 Agent 事件的任务');
  await page.getByRole('button', { name: '发送消息' }).click();
  await expect(page.getByText('正在提交消息', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();

  await page.getByRole('button', { name: '暂停当前 Agent' }).click();
  await expect(page.getByRole('button', { name: '暂停请求已发送' })).toBeDisabled();
  await expect(page.getByText('正在暂停 Agent', { exact: true })).toBeVisible();
  await expect(page.getByText('正在提交消息', { exact: true })).toHaveCount(0);

  releaseInterrupt?.();
  await expect(page.getByRole('button', { name: '继续当前 Agent' })).toBeVisible();
});

for (const outcome of ['cancelled', 'dispatched', 'late-scope', 'failed'] as const) {
  test(`Submitting message pause ${outcome} preserves delivery and composer boundaries`, async ({ page }) => {
    test.setTimeout(25_000);
    let authenticated = false;
    let pauseRequests = 0;
    let cancelRequests = 0;
    let releaseMessage!: () => void;
    let releaseCancellation!: () => void;
    const messageGate = new Promise<void>(resolve => { releaseMessage = resolve; });
    const cancellationGate = new Promise<void>(resolve => { releaseCancellation = resolve; });
    const sent: { id?: string; content: string; attachments: unknown[] }[] = [];
    const workspace = { id: 'cancel-submit-workspace', display_name: '提交取消工作区', desired_state: 'RUNNING', updated_at: now };
    const conversations = ['cancel-submit-a', 'cancel-submit-b'].map((id, index) => ({
      id, display_title: `取消测试会话 ${index ? 'B' : 'A'}`, title_state: 'MANUAL', lifecycle: 'ACTIVE',
      streaming_callback_ready: true, write_available: true, execution_status: 'idle', created_at: now, updated_at: now,
    }));
    await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
    await page.route('**/api/v1/**', async route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path.endsWith('/auth/me')) return authenticated ? json(route, user) : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
      if (path.endsWith('/auth/login')) { authenticated = true; return json(route, user); }
      if (path.endsWith('/agent-workspaces/default')) return json(route, workspace);
      if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
      if (path.endsWith('/conversations') && request.method() === 'GET') return json(route, { items: conversations, next_cursor: null });
      if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [] });
      if (path.endsWith('/messages') && request.method() === 'POST') {
        sent.push({ id: request.headers()['idempotency-key'], ...request.postDataJSON() });
        if (sent.length === 1) {
          await messageGate;
          return outcome === 'dispatched'
            ? json(route, { accepted: true, cursor: 'irreversible-event' }, 202)
            : json(route, { error: { code: 'AGENT_MESSAGE_CANCELLED', message: '已取消发送' } }, 409);
        }
        return json(route, { accepted: true, cursor: 'resubmitted-event' }, 202);
      }
      if (path.endsWith('/cancel')) {
        cancelRequests += 1;
        expect(path).toContain(`/messages/${sent[0].id}/cancel`);
        if (outcome === 'late-scope') await cancellationGate;
        if (outcome === 'failed') return json(route, { error: { code: 'EXECUTOR_UNAVAILABLE', message: '取消暂不可用' } }, 503);
        return json(route, { cancelled: outcome !== 'dispatched' });
      }
      if (path.endsWith('/interrupt')) { pauseRequests += 1; return json(route, { accepted: true }, 202); }
      const events = { events: [], next_cursor: null, history_cursor: null };
      const readiness = { ready: true, execution_status: 'idle' };
      const context = { model_name: 'test-model', window_tokens: 128_000, used_tokens: 0 };
      if (path.endsWith('/hydration')) return json(route, { events, readiness, context });
      if (path.endsWith('/events')) return json(route, events);
      if (path.endsWith('/input-readiness')) return json(route, readiness);
      if (path.endsWith('/context')) return json(route, context);
      if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
      if (path.endsWith('/work-directories')) return json(route, { root: { kind: 'ROOT', display_name: '根工作区' }, items: [] });
      if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', working_directory: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, files: [], repositories: [], runtime: {}, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '不可用', note: '' } } });
      if (path.includes('/attachments/uploads') && request.method() === 'POST' && !path.endsWith('/complete')) return json(route, { upload_id: 'cancel-upload', chunk_size: 262_144, uploaded_parts: [] }, 201);
      if (path.includes('/attachments/uploads') && request.method() === 'PUT') return json(route, { uploaded: true });
      if (path.includes('/attachments/uploads') && path.endsWith('/complete')) return json(route, { filename: 'cancel.txt', mime_type: 'text/plain', byte_size: 4, path: '/runtime/workspace/project/uploads/cancel.txt' });
      if (path.endsWith('/model-providers') || path.endsWith('/capabilities') || path.endsWith('/capability-collections')) return json(route, []);
      if (path.includes('/conversations/') && request.method() === 'GET') return json(route, conversations.find(item => path.endsWith(item.id)));
      return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
    });
    await page.goto('/');
    await login(page);
    await page.goto('/agent/conversations/cancel-submit-a');
    const composer = page.getByLabel('发送 Agent 消息');
    await composer.fill('提交中撤回的内容');
    await page.getByLabel('上传附件').setInputFiles({ name: 'cancel.txt', mimeType: 'text/plain', buffer: Buffer.from('data') });
    await expect(page.locator('.agent-composer .agent-attachments').getByText('cancel.txt', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '发送消息', exact: true }).click();
    await expect.poll(() => sent.length).toBe(1);
    await page.getByRole('button', { name: '暂停当前 Agent', exact: true }).click();
    await expect.poll(() => cancelRequests).toBe(1);
    if (outcome === 'late-scope') {
      await page.getByRole('button', { name: '取消测试会话 B', exact: true }).click();
      await composer.fill('B 的新草稿');
      releaseCancellation();
      releaseMessage();
      await expect(composer).toHaveValue('B 的新草稿');
      await page.getByRole('button', { name: '取消测试会话 A', exact: true }).click();
    }
    if (outcome === 'cancelled' || outcome === 'late-scope') {
      await expect(composer).toHaveValue('提交中撤回的内容');
      await expect(page.locator('.agent-composer .agent-attachments').getByText('cancel.txt', { exact: true })).toBeVisible();
      await expect(page.locator('[data-user-event-id^="pending-user:"]')).toHaveCount(0);
      await expect(page.getByRole('button', { name: '发送消息', exact: true })).toBeEnabled();
      expect(pauseRequests).toBe(0);
      releaseMessage();
      await page.getByRole('button', { name: '发送消息', exact: true }).click();
      await expect.poll(() => sent.length).toBe(2);
      expect(sent[1].id).not.toBe(sent[0].id);
      expect(sent[1].content).toBe(sent[0].content);
      expect(sent[1].attachments).toEqual(sent[0].attachments);
    } else if (outcome === 'dispatched') {
      await expect.poll(() => pauseRequests).toBe(1);
      await expect(composer).toHaveValue('');
      releaseMessage();
    } else {
      await expect(page.getByRole('button', { name: '暂停当前 Agent', exact: true })).toBeEnabled();
      await expect(composer).toHaveValue('');
      expect(pauseRequests).toBe(0);
      releaseMessage();
    }
  });
}
