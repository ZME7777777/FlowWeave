import { expect, test, type Page, type Route } from '@playwright/test';

const now = '2026-11-18T00:00:00Z';
const events = [
  { id: 'user-1', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '第一轮问题', timestamp: now } },
  { id: 'reply-1', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'user-1', content: '作为分叉起点的回复', timestamp: now } },
  { id: 'user-2', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'reply-1', content: '后续问题', timestamp: now } },
  { id: 'reply-2', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'user-2', content: '后续回复', timestamp: now } },
];

async function json(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

async function openForkWorkspace(page: Page, workDirectoryId?: string) {
  let authenticated = false;
  let includeForkInList = false;
  let completeFork!: () => void;
  const forkGate = new Promise<void>(resolve => { completeFork = resolve; });
  let completeOtherFork!: () => void;
  const otherForkGate = new Promise<void>(resolve => { completeOtherFork = resolve; });
  const writes: { bindingId: string; eventId: string }[] = [];
  const source = {
    id: 'source-conversation', display_title: '原会话', title_state: 'MANUAL', lifecycle: 'ACTIVE',
    work_directory_id: workDirectoryId, streaming_callback_ready: true, write_available: true,
    model_provider_id: 'provider-1', model_name: 'model-1', created_at: now, updated_at: now,
  };
  const other = { ...source, id: 'other-conversation', display_title: '其他会话' };
  const fork = { ...source, id: 'fork-conversation', display_title: 'Fork · 原会话' };
  const otherFork = { ...other, id: 'other-fork-conversation', display_title: 'Fork · 其他会话' };
  let failure = false;
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/auth/me')) return authenticated
      ? json(route, { id: 'fork-user', username: 'fork-user', role: 'USER', can_use_agent_sessions: true })
      : json(route, { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }, 401);
    if (path.endsWith('/auth/login')) { authenticated = true; return json(route, { id: 'fork-user', username: 'fork-user', role: 'USER', can_use_agent_sessions: true }); }
    if (path.endsWith('/agent-workspaces/default')) return json(route, { id: 'fork-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now });
    if (path.endsWith('/runtime')) return json(route, { state: 'ACTIVE', write_available: true, updated_at: now });
    if (path.endsWith('/work-directories')) return json(route, {
      root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' },
      items: [{ id: 'existing-directory', display_name: '已有项目目录', current_version: { working_directory: '/runtime/workspace/project/existing-directory' } }],
    });
    if (path.endsWith('/conversations')) {
      const directory = url.searchParams.get('work_directory_id') ?? undefined;
      return json(route, { items: directory === workDirectoryId ? [...(includeForkInList ? [fork] : []), source, other] : [], next_cursor: null });
    }
    if (path.endsWith('/fork')) {
      const bindingId = path.split('/').at(-2)!;
      writes.push({ bindingId, eventId: request.postDataJSON().event_id });
      await (bindingId === other.id ? otherForkGate : forkGate);
      return failure && bindingId === source.id
        ? json(route, { error: { code: 'AGENT_CHILD_PARENT_FORK_UNSUPPORTED', message: '当前子会话父能力不能复制到分叉会话' } }, 409)
        : json(route, bindingId === other.id ? otherFork : fork, 201);
    }
    if (path.endsWith('/hydration')) return json(route, {
      events: { events: path.includes('/fork-conversation/') ? events.slice(0, 2) : events, next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } },
      context: {}, readiness: { ready: true, execution_status: 'finished' },
    });
    if (path.endsWith('/events')) return json(route, { events: path.includes('/fork-conversation/') ? events.slice(0, 2) : events, next_cursor: null, history_cursor: null });
    if (path.endsWith('/input-readiness')) return json(route, { ready: true, execution_status: 'finished' });
    if (path.endsWith('/conversation-activity')) return json(route, { running_binding_ids: [] });
    if (path.endsWith('/pinned-conversations')) return json(route, []);
    if (path.endsWith('/session-configuration')) return json(route, { capability_version_ids: [], credential_ids: [] });
    if (path.endsWith('/pending-confirmation')) return json(route, { pending: false });
    if (path.endsWith('/workspace')) return json(route, { root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', files: [], repositories: [], runtime: {}, ide: { gateway: { supported: false } } });
    if (path.endsWith('/model-providers')) return json(route, [{ id: 'provider-1', name: '测试供应商', connection_state: 'CONNECTED', available_for_nodes: true, models: [{ model_name: 'model-1', enabled: true, is_default: true }] }]);
    if (path.endsWith('/website-credentials') || path.endsWith('/capabilities') || path.endsWith('/user-configurable-capabilities') || path.endsWith('/capability-collections')) return json(route, []);
    if (/\/conversations\/[^/]+$/.test(path)) return json(route, path.endsWith('/other-fork-conversation') ? otherFork : path.endsWith('/fork-conversation') ? fork : path.endsWith('/other-conversation') ? other : source);
    return json(route, { error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }, 404);
  });
  await page.goto('/', { waitUntil: 'domcontentloaded' });
  await page.getByLabel('账号').fill('fork-user');
  await page.getByLabel('密码').fill('test-password');
  await page.getByRole('button', { name: '进入工作空间' }).click();
  await page.getByRole('button', { name: 'AI 工作台', exact: true }).click();
  await page.getByRole('button', { name: '原会话', exact: true }).click();
  await expect(page.getByText('作为分叉起点的回复', { exact: true })).toBeVisible();
  return {
    writes,
    resolve: () => completeFork(),
    resolveOther: () => completeOtherFork(),
    fail: () => { failure = true; completeFork(); },
    publish: () => { includeForkInList = true; },
  };
}

async function startFork(page: Page) {
  await page.getByRole('button', { name: '从此处分叉会话', exact: true }).first().click();
  await page.getByRole('alertdialog').getByRole('button', { name: '创建分叉会话', exact: true }).click();
}

for (const directory of [undefined, 'existing-directory']) {
  test(`fork immediately creates a disabled record in ${directory ?? 'root'} and promotes it only on success`, async ({ page }, testInfo) => {
    const server = await openForkWorkspace(page, directory);
    if (directory) {
      await page.getByRole('button', { name: '收起工作区 已有项目目录', exact: true }).click();
      await page.getByRole('button', { name: '主页', exact: true }).click();
    }
    await startFork(page);
    const pending = page.getByRole('button', { name: 'Fork · 原会话，正在创建分叉会话', exact: true });
    await expect(pending).toBeVisible();
    await expect(pending).toBeDisabled();
    await expect(pending).toHaveCSS('opacity', '0.55');
    await expect(pending.locator('..')).toHaveAttribute('aria-busy', 'true');
    await expect(pending.locator('..')).not.toHaveAttribute('data-conversation-binding-id');
    await page.screenshot({ path: testInfo.outputPath('fork-pending.png') });
    const group = page.locator(`[data-workspace-group-id="${directory ?? 'root'}"]`);
    await expect(group.getByRole('button', { name: 'Fork · 原会话，正在创建分叉会话', exact: true })).toBeVisible();
    await expect(page).toHaveURL(/\/agent\/conversations\/source-conversation$/);
    await page.getByRole('button', { name: '从此处分叉会话', exact: true }).first().click();
    await expect(page.getByRole('alertdialog')).toHaveCount(0);
    expect(server.writes).toEqual([{ bindingId: 'source-conversation', eventId: 'reply-1' }]);
    // A stale list response must not make the successfully created row vanish.
    server.resolve();
    await expect(page).toHaveURL(/\/agent\/conversations\/fork-conversation$/);
    await expect(pending).toHaveCount(0);
    await expect(group.getByRole('button', { name: 'Fork · 原会话', exact: true })).toBeEnabled();
    await expect(page.locator('[data-conversation-binding-id="fork-conversation"]')).toHaveCount(1);
    await expect(page.getByText('后续回复', { exact: true })).toHaveCount(0);
    server.publish();
    await page.reload();
    await expect(page.locator('[data-conversation-binding-id="fork-conversation"]')).toHaveCount(1);
  });
}

test('fork failure keeps a disabled dismissible record and reports the backend reason', async ({ page }) => {
  const server = await openForkWorkspace(page);
  await startFork(page);
  server.fail();
  await expect(page.getByRole('button', { name: 'Fork · 原会话，分叉创建失败', exact: true })).toBeDisabled();
  await expect(page.getByText('当前子会话父能力不能复制到分叉会话', { exact: true })).toBeVisible();
  await expect(page.locator('[data-fork-request-id]')).toHaveAttribute('aria-busy', 'false');
  await expect(page).toHaveURL(/\/agent\/conversations\/source-conversation$/);
  await page.getByRole('button', { name: '移除失败的分叉记录 Fork · 原会话', exact: true }).click();
  await expect(page.locator('[data-fork-request-id]')).toHaveCount(0);
  await expect(page.locator('[data-conversation-binding-id="fork-conversation"]')).toHaveCount(0);
});

test('a delayed fork success does not navigate away from another selected conversation', async ({ page }) => {
  const server = await openForkWorkspace(page);
  await startFork(page);
  await page.getByRole('button', { name: '其他会话', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/other-conversation$/);
  server.resolve();
  await expect(page.getByRole('button', { name: 'Fork · 原会话', exact: true })).toBeEnabled();
  await expect(page).toHaveURL(/\/agent\/conversations\/other-conversation$/);
  expect(server.writes).toEqual([{ bindingId: 'source-conversation', eventId: 'reply-1' }]);
});

test('a delayed fork error does not appear in another selected conversation', async ({ page }) => {
  const server = await openForkWorkspace(page);
  await startFork(page);
  await page.getByRole('button', { name: '其他会话', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/other-conversation$/);
  server.fail();
  await expect(page.getByRole('button', { name: 'Fork · 原会话，分叉创建失败', exact: true })).toBeDisabled();
  await expect(page.getByText('当前子会话父能力不能复制到分叉会话', { exact: true })).toHaveCount(0);
  await expect(page).toHaveURL(/\/agent\/conversations\/other-conversation$/);
});

test('cancelling fork confirmation creates neither a placeholder nor a request', async ({ page }) => {
  const server = await openForkWorkspace(page);
  await page.getByRole('button', { name: '从此处分叉会话', exact: true }).first().click();
  await page.getByRole('alertdialog').getByRole('button', { name: '取消', exact: true }).click();
  await expect(page.locator('[data-fork-request-id]')).toHaveCount(0);
  expect(server.writes).toEqual([]);
  await startFork(page);
  await expect(page.getByRole('button', { name: 'Fork · 原会话，正在创建分叉会话', exact: true })).toBeVisible();
  server.resolve();
  await expect(page).toHaveURL(/\/agent\/conversations\/fork-conversation$/);
});

test('fork locks each source conversation independently across replies and selection changes', async ({ page }) => {
  const server = await openForkWorkspace(page);
  await startFork(page);
  await page.getByRole('button', { name: '其他会话', exact: true }).click();
  await startFork(page);
  await expect(page.getByRole('button', { name: 'Fork · 原会话，正在创建分叉会话', exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Fork · 其他会话，正在创建分叉会话', exact: true })).toBeDisabled();
  const forkButtons = page.getByRole('button', { name: '从此处分叉会话', exact: true });
  await expect(forkButtons).toHaveCount(2);
  await forkButtons.last().click();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  await page.getByRole('button', { name: '原会话', exact: true }).click();
  await forkButtons.last().click();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  expect(server.writes).toEqual([
    { bindingId: 'source-conversation', eventId: 'reply-1' },
    { bindingId: 'other-conversation', eventId: 'reply-1' },
  ]);
  // Completing B only releases B's lock; A still rejects duplicate clicks.
  server.resolveOther();
  await expect(page.getByRole('button', { name: 'Fork · 其他会话', exact: true })).toBeEnabled();
  await forkButtons.last().click();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  expect(server.writes).toHaveLength(2);
  await expect(page).toHaveURL(/\/agent\/conversations\/source-conversation$/);
  server.resolve();
  await expect(page).toHaveURL(/\/agent\/conversations\/fork-conversation$/);
  await expect(page.locator('[data-fork-request-id]')).toHaveCount(0);
  // Completing A permits another explicit fork from the original source.
  await page.getByRole('button', { name: '原会话', exact: true }).click();
  await forkButtons.first().click();
  await expect(page.getByRole('alertdialog')).toBeVisible();
  await page.getByRole('alertdialog').getByRole('button', { name: '取消', exact: true }).click();
});

test('a failed fork releases its source lock for another explicit attempt', async ({ page }) => {
  const server = await openForkWorkspace(page);
  await startFork(page);
  server.fail();
  await expect(page.getByRole('button', { name: 'Fork · 原会话，分叉创建失败', exact: true })).toBeDisabled();
  await startFork(page);
  await expect.poll(() => server.writes.length).toBe(2);
  await expect(page.getByRole('button', { name: 'Fork · 原会话，分叉创建失败', exact: true })).toHaveCount(2);
});
