import { expect, test, type APIRequestContext, type Locator, type Page, type WebSocketRoute } from '@playwright/test';

test.use({ timezoneId: 'Asia/Shanghai' });

const apiBase = process.env.E2E_API_URL ?? 'http://127.0.0.1:8080';
const suffix = Date.now().toString(36);

async function post(request: APIRequestContext, path: string, data: unknown) {
  const response = await request.post(`${apiBase}/api/v1${path}`, { data });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}


async function createAsset(request: APIRequestContext, name: string) {
  return post(request, '/node-assets', {
    name,
    description: '浏览器端到端验收节点',
    icon_kind: 'LUCIDE',
    icon_value: 'bot',
    inputs: [{ field_key: 'prd', display_name: '需求文档', data_type: 'URL', description: '' }],
    outputs: [{ field_key: 'design', display_name: '技术方案', data_type: 'URL', description: '' }],
    executor: {
      startup_prompt: '读取输入并生成方案',
      context_prompt: '保留证据',
      context_capability_ids: [],
    },
  });
}

let readyEnvironmentVersion: Promise<string> | undefined;

async function readyEnvironmentVersionId(request: APIRequestContext) {
  readyEnvironmentVersion ??= (async () => {
    const existing = await request.get(`${apiBase}/api/v1/terminal-environments`);
    expect(existing.ok(), await existing.text()).toBeTruthy();
    const environments = await existing.json() as Array<{ name: string; versions: Array<{ id: string; state: string; runtime_compatible: boolean }> }>;
    // Product-flow tests exercise FlowRun and node-session behavior, not the
    // substantially slower Runtime-image publication path. Reuse any
    // compatible READY environment already present in the deployed stack.
    const published = environments
      .flatMap(environment => environment.versions)
      .find(version => version.state === 'READY' && version.runtime_compatible);
    if (published) return published.id;
    const environment = await post(request, '/terminal-environments', {
      name: `E2E运行环境-${suffix}`,
      description: '端到端验收所需的已发布 OpenHands Runtime',
    });
    const setup = await post(request, `/terminal-environments/${environment.id}/setup-sessions`, {});
    const version = await post(request, `/environment-setup-sessions/${setup.id}/publish`, {});
    expect(version.state).toBe('READY');
    expect(version.runtime_compatible).toBeTruthy();
    return version.id as string;
  })();
  return readyEnvironmentVersion;
}

async function createFlow(request: APIRequestContext, assetId: string, name: string) {
  const gates = [
    { stage: 'START', position: 0, gate_type: 'JAVASCRIPT', enabled: true, timeout_seconds: 30, config: { code: "return {decision: 'PASS', summary: '开始门禁通过', reasons: [], evidence: [], details: {}};" } },
    { stage: 'END', position: 0, gate_type: 'PYTHON', enabled: true, timeout_seconds: 30, config: { code: "result = {'decision': 'PASS', 'summary': '结束门禁通过', 'reasons': [], 'evidence': [], 'details': {}}" } },
  ];
  return post(request, '/flows', {
    name,
    description: '同一资产重复放置并显式映射产物',
    default_entry_key: 'design_a',
    nodes: [
      { instance_key: 'design_a', node_asset_id: assetId, alias: '首轮方案', position_x: 100, position_y: 160, config_override: {}, gates },
      { instance_key: 'design_b', node_asset_id: assetId, alias: '复核方案', position_x: 500, position_y: 160, config_override: {}, gates },
    ],
    edges: [{
      source_instance_key: 'design_a',
      target_instance_key: 'design_b',
      position: 0,
    }],
    port_mappings: [{ source_instance_key: 'design_a', source_output_key: 'design', target_instance_key: 'design_b', target_input_key: 'prd' }],
  });
}

async function login(page: Page) {
  await page.goto('/');
  await page.evaluate(() => {
    localStorage.removeItem('flowweave-workbench');
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith('flowweave.agent.') || key.startsWith('flowweave.node-session.')) sessionStorage.removeItem(key);
    }
  });
  await page.reload();
}

async function confirmProductDialog(
  page: Page,
  trigger: Locator,
  confirmLabel: string,
  message?: string,
) {
  await trigger.click();
  const dialog = page.getByRole('alertdialog');
  await expect(dialog).toBeVisible();
  if (message) await expect(dialog).toContainText(message);
  await dialog.getByRole('button', { name: confirmLabel, exact: true }).click();
  await expect(dialog).toBeHidden();
}

async function connectFlow(source: Locator, target: Locator) {
  const from = source.locator('.flow-direction-handle.source');
  const to = target.locator('.flow-direction-handle.target');
  await from.dragTo(to);
}

async function connectArtifact(source: Locator, target: Locator) {
  const from = source.locator('.data-port-handle.source').first();
  const to = target.locator('.data-port-handle.target').first();
  await from.dragTo(to);
}

async function dropAsset(page: Page, asset: Locator, canvas: Locator, position: { x: number; y: number }) {
  const box = await canvas.boundingBox();
  expect(box).not.toBeNull();
  const dataTransfer = await page.evaluateHandle(() => new DataTransfer());
  const event = {
    dataTransfer,
    clientX: (box?.x ?? 0) + position.x,
    clientY: (box?.y ?? 0) + position.y,
  };
  await asset.dispatchEvent('dragstart', event);
  await canvas.dispatchEvent('dragover', event);
  await canvas.dispatchEvent('drop', event);
  await dataTransfer.dispose();
}

test('terminal environment creation keeps the setup image internal', async ({ page }) => {
  let submitted: Record<string, unknown> | undefined;
  await page.route('**/api/v1/terminal-environments', async route => {
    if (route.request().method() === 'POST') {
      submitted = route.request().postDataJSON() as Record<string, unknown>;
      await route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify({
          id: '00000000-0000-0000-0000-000000000013',
          name: submitted.name,
          description: submitted.description,
          row_version: 1,
          versions: [],
          active_sessions: [],
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        }),
      });
      return;
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
  });
  await login(page);
  await page.getByRole('button', { name: '终端环境' }).click();
  await page.getByRole('button', { name: '新建环境' }).click();
  const editor = page.locator('form.environment-create-dialog');
  await expect(editor.getByText('基础镜像', { exact: true })).toHaveCount(0);
  await editor.getByLabel('名称').fill('UI 内部启动镜像验收');
  await editor.getByLabel('说明').fill('用户只定义环境元数据');
  await editor.getByRole('button', { name: '创建环境' }).click();
  await expect.poll(() => submitted).toEqual({
    name: 'UI 内部启动镜像验收',
    description: '用户只定义环境元数据',
  });
});

test('environment publishing reopens as progress instead of reconnecting the terminal', async ({ page }) => {
  let terminalAttachments = 0;
  const environment = {
    id: 'environment-publishing',
    name: '发布中的终端环境',
    description: '镜像正在构建',
    row_version: 1,
    versions: [{
      id: 'version-publishing', environment_id: 'environment-publishing', version_no: 1,
      parent_version_id: null, state: 'PUBLISHING', image_reference: '', image_digest: '',
      base_image_reference: 'flowweave-openhands-runtime:1', base_image_digest: 'sha256:seed',
      manifest: {}, error_detail: null, runtime_compatible: false, runtime_incompatibility_reason: null,
      run_reference_count: 0, reference_count: 0, created_at: new Date().toISOString(),
    }],
    active_sessions: [{
      id: 'setup-session-publishing', environment_id: 'environment-publishing', base_version_id: null,
      state: 'PUBLISHING', base_image_reference: 'flowweave-openhands-runtime:1',
      expires_at: new Date(Date.now() + 60_000).toISOString(), error_detail: null,
    }],
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  await page.route('**/api/v1/terminal-environments**', async route => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (request.method() === 'GET' && pathname.endsWith('/terminal-environments')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([environment]) });
      return;
    }
    await route.fallback();
  });
  await page.routeWebSocket('**/api/v1/environment-setup-sessions/*/terminal*', () => { terminalAttachments += 1; });

  await login(page);
  await page.getByRole('button', { name: '终端环境' }).click();
  await page.getByRole('button', { name: '查看发布进度' }).click();
  await expect(page.getByText('环境版本正在后台发布', { exact: true })).toBeVisible();
  await expect(page.getByText('完成前不能重新连接或停止此终端。', { exact: false })).toBeVisible();
  await page.getByRole('button', { name: '关闭视图' }).click();
  await page.getByRole('button', { name: '查看发布进度' }).click();
  await expect(page.getByText('环境版本正在后台发布', { exact: true })).toBeVisible();
  expect(terminalAttachments).toBe(0);
});

test('environment publishing ignores IME confirmation before a separate Enter submits', async ({ page }) => {
  let terminalAttachments = 0;
  const terminalInputs: string[] = [];
  const publishedRequests: Array<{ description?: string; runtime_capabilities?: string[] }> = [];
  const environment = {
    id: 'environment-running', name: '持续连接终端环境', description: '', row_version: 1, versions: [],
    active_sessions: [{
      id: 'setup-session-running', environment_id: 'environment-running', base_version_id: null,
      state: 'RUNNING', base_image_reference: 'flowweave-openhands-runtime:1',
      expires_at: new Date(Date.now() + 60_000).toISOString(), error_detail: null,
    }],
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  await page.route('**/api/v1/auth/me', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'terminal-user', username: 'terminal-user', role: 'USER', is_super_admin: false }),
  }));
  await page.route('**/api/v1/environment-setup-sessions/*/publish', async route => {
    publishedRequests.push(route.request().postDataJSON() as { description?: string; runtime_capabilities?: string[] });
    await route.fulfill({ status: 202, contentType: 'application/json', body: '{}' });
  });
  await page.route('**/api/v1/terminal-environments**', async route => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (request.method() === 'GET' && pathname.endsWith('/terminal-environments')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([environment]) });
      return;
    }
    await route.fallback();
  });
  await page.routeWebSocket('**/api/v1/environment-setup-sessions/*/terminal*', socket => {
    terminalAttachments += 1;
    socket.send('connected\\r\\n$ ');
    socket.send('\u001b[?1000h\u001b[?1006h');
    socket.onMessage(message => {
      const payload = JSON.parse(message.toString()) as { type?: string; data?: string };
      if (payload.type === 'input' && payload.data) terminalInputs.push(payload.data);
    });
  });

  await login(page);
  await page.getByRole('button', { name: '账户与设置' }).click();
  await page.getByRole('menuitem', { name: '终端环境' }).click();
  await page.getByRole('button', { name: '继续配置' }).click();
  await expect.poll(() => terminalAttachments).toBe(1);
  const terminalScreen = page.locator('.terminal-screen .xterm-screen');
  const screenBox = await terminalScreen.boundingBox();
  if (!screenBox) throw new Error('Expected environment terminal screen');
  await page.mouse.move(screenBox.x + 18, screenBox.y + 12);
  await page.mouse.down();
  await page.mouse.move(screenBox.x + 92, screenBox.y + 12, { steps: 5 });
  await page.mouse.up();
  expect(terminalInputs.some(data => data.startsWith('\u001b[<'))).toBe(false);
  const copiedTerminalSelection = await terminalScreen.evaluate(screen => {
    const terminal = screen.closest('.xterm');
    if (!terminal) throw new Error('Expected xterm root');
    const event = new ClipboardEvent('copy', { bubbles: true, cancelable: true, clipboardData: new DataTransfer() });
    terminal.dispatchEvent(event);
    return { copied: event.clipboardData?.getData('text/plain'), prevented: event.defaultPrevented };
  });
  expect(copiedTerminalSelection.copied).toContain('nnected');
  expect(copiedTerminalSelection.prevented).toBe(true);
  await page.getByRole('button', { name: '发布环境版本' }).click();
  const publishDialog = page.locator('.environment-capability-dialog');
  await expect(publishDialog).toBeVisible();
  const publishDescription = publishDialog.getByLabel('版本说明（可选）');
  await publishDescription.fill('cli');
  await publishDescription.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 229, isComposing: true });
  await expect(publishDialog).toBeVisible();
  await expect(publishDescription).toHaveValue('cli');
  expect(publishedRequests).toEqual([]);
  await publishDialog.getByRole('button', { name: '开始发布' }).click();
  await expect.poll(() => publishedRequests).toEqual([{ description: 'cli', runtime_capabilities: ['browser'] }]);
  await expect(publishDialog).toBeHidden();
  await expect(page.getByRole('heading', { name: '环境配置终端' })).toBeHidden();
});

test('closing an environment terminal only hides its existing connection', async ({ page }) => {
  let terminalAttachments = 0;
  const environment = {
    id: 'environment-hide-terminal', name: '可隐藏终端环境', description: '', row_version: 1, versions: [],
    active_sessions: [{
      id: 'setup-session-hide-terminal', environment_id: 'environment-hide-terminal', base_version_id: null,
      state: 'RUNNING', base_image_reference: 'flowweave-openhands-runtime:1',
      expires_at: new Date(Date.now() + 60_000).toISOString(), error_detail: null,
    }],
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  await page.route('**/api/v1/auth/me', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'terminal-user', username: 'terminal-user', role: 'USER', is_super_admin: false }),
  }));
  await page.route('**/api/v1/terminal-environments', route => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify([environment]),
  }));
  await page.routeWebSocket('**/api/v1/environment-setup-sessions/*/terminal*', () => { terminalAttachments += 1; });

  await login(page);
  await page.getByRole('button', { name: '账户与设置' }).click();
  await page.getByRole('menuitem', { name: '终端环境' }).click();
  await page.getByRole('button', { name: '继续配置' }).click();
  await expect.poll(() => terminalAttachments).toBe(1);
  await page.getByRole('button', { name: '关闭视图' }).click();
  await page.getByRole('button', { name: '继续配置' }).click();
  await expect.poll(() => terminalAttachments).toBe(1);
});

test('terminal environment delete stops active setup sessions before retrying cleanup', async ({ page }) => {
  let environmentVisible = true;
  let environmentDeleteAttempts = 0;
  const stoppedSessions: string[] = [];
  const environment = {
    id: 'environment-with-active-setup',
    name: '待删除 E2E 终端环境',
    description: '删除时应自动停止配置会话',
    row_version: 1,
    versions: [],
    active_sessions: [{
      id: 'setup-session-running',
      environment_id: 'environment-with-active-setup',
      base_version_id: null,
      state: 'RUNNING',
      base_image_reference: 'flowweave-openhands-runtime:1',
      expires_at: new Date(Date.now() + 60_000).toISOString(),
      error_detail: null,
    }],
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };
  const error = (code: string, message: string, details: Record<string, unknown> = {}) => ({
    error: { code, message, details },
  });

  await page.route('**/api/v1/environment-setup-sessions/*', async route => {
    if (route.request().method() !== 'DELETE') return route.fallback();
    stoppedSessions.push(route.request().url().split('/').at(-1) ?? '');
    await route.fulfill({ status: 204 });
  });
  await page.route('**/api/v1/terminal-environments**', async route => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (request.method() === 'GET' && pathname.endsWith('/terminal-environments')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(environmentVisible ? [environment] : []),
      });
      return;
    }
    if (request.method() === 'DELETE' && pathname.endsWith(`/terminal-environments/${environment.id}`)) {
      environmentDeleteAttempts += 1;
      if (environmentDeleteAttempts === 1) {
        await route.fulfill({
          status: 409,
          contentType: 'application/json',
          body: JSON.stringify(error('ENVIRONMENT_SETUP_ACTIVE', 'Setup container cleanup is pending', {
            session_ids: [environment.active_sessions[0].id],
          })),
        });
        return;
      }
      environmentVisible = false;
      await route.fulfill({ status: 204 });
      return;
    }
    await route.fallback();
  });

  await login(page);
  await page.getByRole('button', { name: '终端环境' }).click();
  const deleteButton = page.getByRole('button', { name: `删除环境 ${environment.name}` });
  await expect(deleteButton).toBeVisible();
  await confirmProductDialog(page, deleteButton, '删除环境', '配置会话会停止并丢弃');

  await expect.poll(() => stoppedSessions).toEqual([environment.active_sessions[0].id]);
  await expect.poll(() => environmentDeleteAttempts).toBe(2);
  await expect(page.getByText(environment.name)).toHaveCount(0);
});

test('terminal environment deletion preserves setup sessions when a FlowRun uses its image', async ({ page }) => {
  const stoppedSessions: string[] = [];
  let environmentDeleteAttempts = 0;
  const environment = {
    id: 'environment-in-use-by-run', name: '被流程运行占用的环境', description: '', row_version: 1, versions: [],
    active_sessions: [{
      id: 'setup-session-to-preserve', environment_id: 'environment-in-use-by-run', base_version_id: null, state: 'RUNNING',
      base_image_reference: 'flowweave-openhands-runtime:1', expires_at: new Date(Date.now() + 60_000).toISOString(), error_detail: null,
    }],
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  await page.route('**/api/v1/environment-setup-sessions/*', async route => {
    if (route.request().method() !== 'DELETE') return route.fallback();
    stoppedSessions.push(route.request().url().split('/').at(-1) ?? '');
    await route.fulfill({ status: 204 });
  });
  await page.route('**/api/v1/terminal-environments**', async route => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (request.method() === 'GET' && pathname.endsWith('/terminal-environments')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([environment]) });
      return;
    }
    if (request.method() === 'DELETE' && pathname.endsWith(`/terminal-environments/${environment.id}`)) {
      environmentDeleteAttempts += 1;
      await route.fulfill({
        status: 409, contentType: 'application/json',
        body: JSON.stringify({ error: {
          code: 'ENVIRONMENT_IN_USE', message: 'The terminal environment is referenced by a Snapshot or FlowRun',
          details: { flow_run_reference_count: 2, snapshot_reference_count: 3 },
        } }),
      });
      return;
    }
    await route.fallback();
  });

  await login(page);
  await page.getByRole('button', { name: '终端环境' }).click();
  const deleteButton = page.getByRole('button', { name: `删除环境 ${environment.name}` });
  await deleteButton.click();
  await page.getByRole('alertdialog').getByRole('button', { name: '删除环境', exact: true }).click();
  const blocked = page.locator('.environments-page > .error');
  await expect(blocked).toContainText('无法删除终端环境');
  await expect(blocked).toContainText('2 个流程运行');
  await expect(blocked).toContainText('3 份冻结快照');
  await expect(blocked).toContainText('配置终端不会被停止');
  await expect.poll(() => environmentDeleteAttempts).toBe(1);
  expect(stoppedSessions).toEqual([]);
});

test('top-level Agent workspace creates a direct conversation and restores its URL', async ({ page }) => {
  let modelIsResponding = false;
  let transientIdleReadiness = false;
  let readinessReportsIdle = false;
  let stalePausedReadiness = false;
  let stalePausedReadinessReads = 0;
  let interrupted = false;
  let pauseReadinessGate: Promise<void> | undefined;
  let releasePauseReadiness: (() => void) | undefined;
  let pauseReadinessRefreshStarted = false;
  let pauseReadinessReturnsIdle = false;
  let pauseBufferedEvent = false;
  let interruptRequests = 0;
  let backfilledTaskAction = false;
  let incompleteLiveToolProjection = false;
  let parentTurnFailed = false;
  let recoverableAgentError = false;
  let recoverableTaskResumeError = false;
  let historyPrefetchEnabled = false;
  let cursorlessEventRecovery = false;
  let emptyResponseRecovery = false;
  let emptyResponseFollowup = false;
  let historyPageRequests = 0;
  let releaseHistoryPage: (() => void) | undefined;
  const historyPageGate = new Promise<void>(resolve => { releaseHistoryPage = resolve; });
  const now = new Date();
  const todayTimestamp = (hour: number, minute = 0) => new Date(now.getFullYear(), now.getMonth(), now.getDate(), hour, minute).toISOString();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const startOfWeek = new Date(startOfToday);
  startOfWeek.setDate(startOfToday.getDate() - ((startOfToday.getDay() + 6) % 7));
  const thisWeekDayOffset = startOfToday.getTime() === startOfWeek.getTime() ? 1 : 0;
  const thisWeekTimestamp = (dayOffset: number, hour: number, minute = 0) => new Date(startOfWeek.getFullYear(), startOfWeek.getMonth(), startOfWeek.getDate() + dayOffset, hour, minute).toISOString();
  const lastWeekTimestamp = (hour: number, minute = 0) => new Date(startOfWeek.getFullYear(), startOfWeek.getMonth(), startOfWeek.getDate() - 1, hour, minute).toISOString();
  const runningUserTimestamp = new Date(Date.now() - 12_000).toISOString().replace(/Z$/, '');
  let agentStream: WebSocketRoute | undefined;
  let terminalSocket: WebSocketRoute | undefined;
  const terminalInputs: string[] = [];
  const terminalResizes: Array<{ rows: number; columns: number }> = [];
  let sentMessages = 0;
  let runningDirectMessagePosts = 0;
  let runningDirectFormalEventPersisted = false;
  let runningDirectAssistantReplyPersisted = false;
  let upstreamGateAuditEventPersisted = false;
  let gitSyncRequests = 0;
  let gitSynchronizesToRemote = false;
  let backendGitBranch = 'main';
  // Early workspace reads run before the synchronization gate is installed.
  // eslint-disable-next-line prefer-const
  let gitSyncGate: Promise<void> | undefined;
  let releaseGitSync: (() => void) | undefined;
  let pausedDirectMessagePosts = 0;
  let pausedAnnotationMessagePosts = 0;
  let releaseRunningDirectDelivery: (() => void) | undefined;
  const runningDirectDeliveryGate = new Promise<void>(resolve => { releaseRunningDirectDelivery = resolve; });
  let queuedDispatchPosts = 0;
  let releaseQueuedDispatch: (() => void) | undefined;
  const queuedDispatchGate = new Promise<void>(resolve => { releaseQueuedDispatch = resolve; });
  let priorityDraftPosts = 0;
  let priorityQueuedPosts = 0;
  let formalTerminalQueuePosts = 0;
  let ambiguousMessagePosts = 0;
  let sentProvider: string | null = null;
  let sentBinding: string | null = null;
  let streamingMigrations = 0;
  let streamingMigrationPayload: Record<string, unknown> | null = null;
  let persistedModelSelection: Record<string, unknown> | null = null;
  let confirmationPending = false;
  let confirmationDecision: Record<string, unknown> | null = null;
  let bootstrapRequests = 0;
  let bootstrapProviderId: string | null = null;
  let bootstrapModelName: string | null = null;
  let bootstrapWorkDirectory: string | null = null;
  let bootstrapConversationId: string | null = null;
  let bootstrapIdempotencyKey: string | null = null;
  const bootstrapIdempotencyKeys: Array<string | null> = [];
  let releaseFirstBootstrap: (() => void) | undefined;
  const firstBootstrapGate = new Promise<void>(resolve => { releaseFirstBootstrap = resolve; });
  let renameRequests = 0;
  let contextAvailable = false;
  let contextMetricsTemporarilyUnavailable = false;
  let contextRequests = 0;
  let runningEventRequests = 0;
  let forkRequests = 0;
  let manualCondensations = 0;
  let manualCondensationCompleted = false;
  const workspaceEntryCreates: Array<{ parent_path: string; name: string; kind: string }> = [];
  const workspaceDirectoryRequests: string[] = [];
  const workspaceFilePreviewRequests: string[] = [];
  let workspaceGitLogRequests = 0;
  let workspaceGitChangesRequests = 0;
  const longFinalReply = Array.from(
    { length: 90 },
    (_, index) => `最终回复第 ${index + 1} 段：这是用于验证长回复稳定贴住会话底部的正式内容。`,
  ).join('\n\n');
  const expectViewportAtLatest = async () => {
    await expect.poll(() => page.locator('.conversation-surface').evaluate(surface => {
      return surface.scrollHeight - surface.scrollTop - surface.clientHeight;
    })).toBeLessThanOrEqual(16);
    await expect(page.getByRole('button', { name: '跳转到正在生成的最新回复' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: '跳转到最新回复' })).toHaveCount(0);
  };
  const conversations: Array<Record<string, unknown>> = [];
  // This product-flow test supplies every Agent Workspace dependency itself.
  // Keep its authentication boundary equally explicit so the browser reaches
  // the mocked session surface instead of the local Vite login screen.
  await page.route('**/api/v1/auth/me', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'product-flow-user', username: 'product-flow-user', role: 'USER', is_super_admin: false }),
  }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', stream => { agentStream = stream; });
  await page.routeWebSocket('**/agent-workspaces/**/terminal*', socket => {
    terminalSocket = socket;
    socket.onMessage(message => {
      try {
        const payload = JSON.parse(String(message)) as { type?: string; data?: string; rows?: number; columns?: number };
        if (payload.type === 'input' && payload.data) terminalInputs.push(payload.data);
        if (payload.type === 'resize' && Number.isFinite(payload.rows) && Number.isFinite(payload.columns)) {
          terminalResizes.push({ rows: payload.rows!, columns: payload.columns! });
        }
      } catch { /* resize/input frames are asserted through the collected input list. */ }
    });
  });
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const workspace = {
      id: 'agent-workspace-1', display_name: 'Agent 工作区',
      desired_state: 'RUNNING', updated_at: new Date().toISOString(),
    };
    if (path.endsWith('/default')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(workspace) });
      return;
    }
    if (path.endsWith('/runtime')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, message: null, updated_at: new Date().toISOString() }) });
      return;
    }
    if (path.endsWith('/work-directories')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' },
        items: [{
          id: 'directory-backend', display_name: '后端服务', state: 'ACTIVE',
          current_version: { id: 'directory-backend-v1', version: 1, selected_paths: ['backend'], working_directory: '/runtime/workspace/project/backend' },
        }],
      }) });
      return;
    }
    if (path.endsWith('/workspace/directory')) {
      const parentPath = new URL(request.url()).searchParams.get('parent_path') || '/runtime/workspace/project';
      workspaceDirectoryRequests.push(parentPath);
      const entries = parentPath === '/runtime/workspace/project'
        ? [
          { path: '/runtime/workspace/project/backend', kind: 'directory', size: 0 },
          { path: '/runtime/workspace/project/src', kind: 'directory', size: 0 },
          { path: '/runtime/workspace/project/README.md', kind: 'file', size: 128 },
          { path: '/runtime/workspace/project/test-branches.properties', kind: 'file', size: 1024 },
          { path: '/runtime/workspace/project/期权异动接口批量查询代码审查报告.md', kind: 'file', size: 256 },
        ]
        : parentPath === '/runtime/workspace/project/src'
          ? [
            { path: '/runtime/workspace/project/src/components', kind: 'directory', size: 0 },
            { path: '/runtime/workspace/project/src/config.ts', kind: 'file', size: 42 },
          ]
          : parentPath === '/runtime/workspace/project/src/components'
            ? [{ path: '/runtime/workspace/project/src/components/App.tsx', kind: 'file', size: 64 }]
            : [];
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ parent_path: parentPath, entries, next_cursor: null }) });
      return;
    }
    if (path.endsWith('/workspace/git/repositories')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        repositories: [
          { path: '/runtime/workspace/project', remote: 'https://example.test/repo.git', branch: 'main', head: '1234567890ab', upstream: 'origin/main', ahead: gitSynchronizesToRemote ? 0 : 2, behind: gitSynchronizesToRemote ? 0 : 1 },
          { path: '/runtime/workspace/project/backend', remote: 'https://example.test/backend.git', branch: backendGitBranch, head: '1234567890ab' },
        ],
      }) });
      return;
    }
    if (path.endsWith('/workspace/git/sync')) {
      gitSyncRequests += 1;
      if (gitSyncGate) await gitSyncGate;
      gitSynchronizesToRemote = true;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({}) });
      return;
    }
    if (path.endsWith('/workspace/git/log')) {
      workspaceGitLogRequests += 1;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        repository: { path: '/runtime/workspace/project/backend', remote: 'https://example.test/backend.git', branch: 'main', head: '1234567890ab', upstream: 'origin/main', ahead: gitSynchronizesToRemote ? 0 : 2, behind: 0 },
        commits: gitSynchronizesToRemote ? [
          { id: '3234567890ab', short_id: '3234567', author: 'OpenHands', date: '2026-09-22', subject: 'feat: initialize workspace', local_only: false },
        ] : [
          { id: '1234567890ab', short_id: '1234567', author: 'OpenHands', date: '2026-09-23', subject: 'feat: add workspace review', local_only: true },
          { id: '2234567890ab', short_id: '2234567', author: 'OpenHands', date: '2026-09-23', subject: 'fix: stabilize workspace review', local_only: true },
          { id: '3234567890ab', short_id: '3234567', author: 'OpenHands', date: '2026-09-22', subject: 'feat: initialize workspace', local_only: false },
        ],
      }) });
      return;
    }
    if (path.endsWith('/workspace/git/changes')) {
      workspaceGitChangesRequests += 1;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        repository: { path: '/runtime/workspace/project/backend', remote: 'https://example.test/backend.git', branch: 'main', head: '1234567890ab' },
        staged: [{ path: 'src/staged.ts', status: 'M' }],
        unstaged: [{ path: 'src/local.ts', status: 'M' }, { path: 'src/new.ts', status: '?' }],
      }) });
      return;
    }
    if (path.endsWith('/workspace/git/working-diff')) {
      const filePath = new URL(request.url()).searchParams.get('path') ?? '';
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        path: filePath, diff: '@@ -1 +1 @@\n-old value\n+new value\n', truncated: false,
      }) });
      return;
    }
    if (path.endsWith('/workspace')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        root: '/runtime/workspace/project',
        scope: { kind: 'ROOT', display_name: '根工作区' },
        working_directory: '/runtime/workspace/project',
        work_directory: null,
        files: [
          { path: '/runtime/workspace/project/README.md', kind: 'file', size: 128 },
          { path: '/runtime/workspace/project/backend', kind: 'directory', size: 0 },
          { path: '/runtime/workspace/project/src', kind: 'directory', size: 0 },
          { path: '/runtime/workspace/project/src/config.ts', kind: 'file', size: 42 },
          { path: '/runtime/workspace/project/test-branches.properties', kind: 'file', size: 1024 },
        ],
        repositories: [{ path: '/runtime/workspace/project', remote: 'https://example.test/repo.git', branch: 'main', head: '1234567890ab' }],
        runtime: { container_id: '2fae71c74c89' },
        ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '需要部署 Gateway', note: '部署方配置受保护入口后可连接。' } },
      }) });
      return;
    }
    if (path.endsWith('/workspace/file')) {
      const requestedPath = new URL(request.url()).searchParams.get('path') ?? '';
      workspaceFilePreviewRequests.push(requestedPath);
      const content = requestedPath === '/runtime/workspace/project/src/Main.java'
        ? Array.from({ length: 48 }, (_, index) => `line-${index + 1}`).join('\n')
        : 'workspace file preview\n';
      await route.fulfill({
        status: 200,
        contentType: 'text/plain',
        headers: { 'X-Preview-Total-Bytes': String(content.length) },
        body: content,
      });
      return;
    }
    if (path.endsWith('/workspace/entries') && request.method() === 'POST') {
      workspaceEntryCreates.push(JSON.parse(request.postData() ?? '{}') as { parent_path: string; name: string; kind: string });
      await route.fulfill({ status: 201, contentType: 'application/json', body: '' });
      return;
    }
    if (path.endsWith('/conversation-activity')) {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          running_binding_ids: modelIsResponding && !interrupted ? ['agent-conversation-1'] : [],
          condensing_binding_ids: [],
          condensation_failed_binding_ids: [],
          possibly_stuck_binding_ids: [],
          failed_binding_ids: [],
        }),
      });
      return;
    }
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        // Simulate the OpenHands search index lagging behind the exact
        // Conversation readiness state after a formal ERROR.
        body: JSON.stringify({ items: conversations.map(item => ({
          ...item,
          execution_status: parentTurnFailed ? 'running' : modelIsResponding ? 'running' : 'idle',
        })), next_cursor: null }),
      });
      return;
    }
    if (path.endsWith('/conversations') && request.method() === 'POST') {
      bootstrapRequests += 1;
      const payload = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
      const modelProviderId = payload.model_provider_id;
      bootstrapProviderId = typeof payload.model_provider_id === 'string' ? payload.model_provider_id : null;
      bootstrapModelName = typeof payload.model_name === 'string' ? payload.model_name : null;
      bootstrapWorkDirectory = typeof payload.work_directory_id === 'string' ? payload.work_directory_id : null;
      bootstrapConversationId = typeof payload.conversation_id === 'string' ? payload.conversation_id : null;
      bootstrapIdempotencyKey = await request.headerValue('Idempotency-Key');
      bootstrapIdempotencyKeys.push(bootstrapIdempotencyKey);
      if (bootstrapRequests === 1) {
        // Keep the first create request in flight until the test has observed
        // the draft in the conversation rail.
        await firstBootstrapGate;
        await route.fulfill({ status: 504, contentType: 'application/json', body: JSON.stringify({
          error: { code: 'AGENT_BOOTSTRAP_DELIVERY_AMBIGUOUS', message: '首条消息正在安全对账，请稍后重试；系统不会重复发送' },
        }) });
        return;
      }
      const created = {
        id: 'agent-conversation-1', display_title: '检查工作目录', title_state: 'PENDING', lifecycle: 'ACTIVE',
        model_provider_id: modelProviderId,
        model_name: 'gpt-test', reasoning_effort: null,
        streaming_callback_ready: true, write_available: true,
        created_at: new Date().toISOString(), updated_at: new Date().toISOString(), last_connected_at: null,
      };
      conversations.splice(0, 0, created);
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ conversation: created, accepted: true, cursor: 'user-request' }) });
      return;
    }
    if (/\/conversations\/[^/]+$/.test(path) && request.method() === 'PATCH') {
      renameRequests += 1;
      const bindingId = path.match(/\/conversations\/([^/]+)$/)?.[1];
      const binding = conversations.find(item => item.id === bindingId);
      const payload = JSON.parse(request.postData() ?? '{}') as { title: string };
      if (binding) Object.assign(binding, { display_title: payload.title, title_state: 'MANUAL' });
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(binding) });
      return;
    }
    if (path.endsWith('/condense') && request.method() === 'POST') {
      manualCondensations += 1;
      await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ accepted: true, task_id: 'manual-condensation-task' }) });
      return;
    }
    if (path.endsWith('/fork') && request.method() === 'POST') {
      forkRequests += 1;
      const created = {
        id: 'agent-conversation-fork-1', display_title: 'Fork · 检查工作目录', lifecycle: 'ACTIVE',
        model_provider_id: 'provider-1',
        model_name: 'gpt-test', reasoning_effort: null,
        streaming_callback_ready: false,
        created_at: new Date().toISOString(), updated_at: new Date().toISOString(), last_connected_at: null,
      };
      conversations.splice(0, 0, created);
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) });
      return;
    }
    if (path.endsWith('/streaming-migration') && request.method() === 'POST') {
      streamingMigrations += 1;
      streamingMigrationPayload = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
      const created = {
        id: 'agent-conversation-streaming-1', display_title: 'Fork · 检查工作目录', lifecycle: 'ACTIVE',
        model_provider_id: streamingMigrationPayload.model_provider_id,
        model_name: streamingMigrationPayload.model_name,
        reasoning_effort: streamingMigrationPayload.reasoning_effort,
        streaming_callback_ready: true,
        created_at: new Date().toISOString(), updated_at: new Date().toISOString(), last_connected_at: null,
      };
      conversations.splice(0, 0, created);
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) });
      return;
    }
    if (path.endsWith('/pending-confirmation') && request.method() === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(confirmationPending ? {
          pending: true,
          pending_actions_digest: 'batch-digest',
          cursor: 'tool-request',
          actions: [{
            action_id: 'tool-request', tool_call_id: 'tool-call', tool_name: 'terminal',
            arguments: { command: 'pwd' }, security_risk: 'LOW', summary: '查看工作目录', digest: 'action-digest',
          }],
        } : { pending: false }),
      });
      return;
    }
    if (path.endsWith('/pending-confirmation/decision') && request.method() === 'POST') {
      confirmationDecision = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
      confirmationPending = false;
      await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ accepted: true, cursor: 'tool-request' }) });
      return;
    }
    if (path.endsWith('/context')) {
      contextRequests += 1;
      const forkContext = path.includes('/conversations/agent-conversation-fork-1/');
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(forkContext ? {
        used_tokens: null, window_tokens: 922_000, cumulative_tokens: 0, condenser_max_tokens: 409_600,
        model_name: 'gpt-test', reasoning_effort: 'high', usage_current: true,
        condenser_max_size: 240, view_event_count: 12,
      } : contextAvailable ? {
        used_tokens: contextMetricsTemporarilyUnavailable ? null : 6_380,
        window_tokens: 922_000,
        cumulative_tokens: 12_716,
        condenser_max_tokens: 409_600,
        model_name: 'gpt-test', reasoning_effort: 'high', usage_current: !contextMetricsTemporarilyUnavailable,
        condenser_max_size: 10_000,
        view_event_count: contextMetricsTemporarilyUnavailable ? null : 42,
      } : {
        used_tokens: null, window_tokens: 922_000, cumulative_tokens: 12_716, condenser_max_tokens: 409_600,
        model_name: 'gpt-test', reasoning_effort: 'high', usage_current: false,
      }) });
      return;
    }
    if (path.endsWith('/model') && request.method() === 'POST') {
      persistedModelSelection = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
      const bindingId = path.match(/\/conversations\/([^/]+)\/model$/)?.[1];
      const binding = conversations.find(item => item.id === bindingId);
      if (binding) Object.assign(binding, persistedModelSelection, { updated_at: new Date().toISOString() });
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(persistedModelSelection) });
      return;
    }
    if (path.endsWith('/events')) {
      const eventUrl = new URL(request.url());
      const cursor = eventUrl.searchParams.get('cursor');
      const historyCursor = eventUrl.searchParams.get('history_cursor');
      if (modelIsResponding && !historyCursor) runningEventRequests += 1;
      if (historyCursor === 'running-history-1') {
        historyPageRequests += 1;
        await historyPageGate;
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
          events: [{ id: 'running-history-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '运行中后台补全的较早历史', timestamp: '2026-08-26T09:59:00Z' } }],
          next_cursor: null, history_cursor: null,
        }) });
        return;
      }
      if (path.includes('/conversations/agent-conversation-fork-1/events')) {
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
          events: [
            { id: 'fork-copied-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '从旧会话复制的未收口请求', timestamp: '2026-08-26T10:00:00Z' } },
            { id: 'fork-copied-tool', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'fork-copied-user', action_id: 'fork-copied-tool', tool_call_id: 'fork-copied-call', event_name: 'TerminalAction', timestamp: '2026-08-26T10:00:01Z' } },
          ],
          next_cursor: null,
          history_cursor: null,
          monitoring: {
            last_event_id: 'fork-copied-tool',
            last_event_type: 'TOOL_CALL',
            last_event_at: '2026-08-26T10:00:01Z',
            seconds_since_event: 90,
            stale_after_seconds: 60,
            possibly_stuck: true,
            subagent_count: 0,
            active_subagents: [],
          },
        }) });
        return;
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        events: (modelIsResponding || parentTurnFailed || recoverableAgentError || recoverableTaskResumeError) ? [
          ...(!cursor ? [{ id: 'running-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'agent-reply', content: '正在处理的请求', timestamp: runningUserTimestamp } }] : []),
          ...(runningDirectFormalEventPersisted && !cursor ? [{ id: 'running-direct-stream-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'running-user', content: 'FlowWeave message context (JSON):\n\n---FLOWWEAVE_MESSAGE_CONTEXT_V5---\n{"version":5,"reference_materials":[],"current_user_request":{"content":"运行中直接发送消息"}}', timestamp: new Date().toISOString() } }] : []),
          ...(upstreamGateAuditEventPersisted && !cursor ? [{ id: 'upstream-gate-audit', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'running-user', content: '[FLOWWEAVE_UPSTREAM_GATE_AUDIT_V1]\n{"required_evidence_paths":["source.investigation_status"],"allowed_statuses":["SUCCESS"]}', timestamp: new Date().toISOString() } }] : []),
          ...(runningDirectAssistantReplyPersisted && !cursor ? [{ id: 'running-direct-stream-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'running-direct-stream-user', content: '延迟事件到达后仍应正常显示这条回复。', timestamp: new Date().toISOString() } }] : []),
          ...(incompleteLiveToolProjection && !cursor ? [{ id: 'live-tool', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'running-user', action_id: 'live-tool', tool_call_id: 'live-call', event_name: 'TerminalAction', timestamp: new Date().toISOString() } }] : []),
          ...(backfilledTaskAction && (cursor === 'running-user' || (cursorlessEventRecovery && !cursor)) ? [{ id: 'recovered-task-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'running-user', action_id: 'recovered-task-action', tool_call_id: 'recovered-task-call', tool_name: 'task', event_name: 'TaskAction', summary: '检查依赖关系', runtime_task: { phase: 'REQUESTED', action_event_id: 'recovered-task-action', tool_call_id: 'recovered-task-call', subagent_type: 'general-purpose', description: '检查依赖关系' }, timestamp: new Date().toISOString() } }] : []),
          ...(cursorlessEventRecovery && !cursor ? [{ id: 'cursorless-task-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'recovered-task-action', action_id: 'cursorless-task-action', tool_call_id: 'cursorless-task-call', tool_name: 'task', event_name: 'TaskAction', summary: '汇总子任务返回', runtime_task: { phase: 'REQUESTED', action_event_id: 'cursorless-task-action', tool_call_id: 'cursorless-task-call', subagent_type: 'reviewer', description: '汇总子任务返回' }, timestamp: new Date().toISOString() } }] : []),
          ...(emptyResponseRecovery && !cursor ? [
            { id: 'empty-agent-response', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'running-user', content: '', timestamp: new Date().toISOString() } },
            { id: 'empty-response-nudge', event_type: 'MESSAGE', payload: { source: 'environment', parent_id: 'empty-agent-response', content: 'Your last response did not include a function call or a message. Please use a tool to proceed with the task.', timestamp: new Date().toISOString() } },
            ...(emptyResponseFollowup ? [{ id: 'empty-response-followup', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'empty-response-nudge', content: '已恢复，继续检查工作区。', thought: '已恢复，继续检查工作区。', timestamp: new Date().toISOString() } }] : []),
          ] : []),
          ...(interrupted ? [
            { id: 'paused-tool-error', event_type: 'ERROR', payload: { source_type: 'AgentErrorEvent', parent_id: 'running-user', content: 'Tool call interrupted before completion. The conversation was paused.' } },
            { id: 'paused-interrupt', event_type: 'STATE', payload: { source_type: 'InterruptEvent', source: 'user', parent_id: 'paused-tool-error', timestamp: new Date().toISOString() } },
          ] : []),
          ...(pauseBufferedEvent ? [{ id: 'pause-buffered-event', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'running-user', content: '暂停请求确认前到达的正式事件。', thought: '暂停请求确认前到达的正式事件。', timestamp: new Date().toISOString() } }] : []),
          ...(parentTurnFailed ? [{ id: 'running-parent-error', event_type: 'ERROR', payload: { source_type: 'ConversationErrorEvent', source: 'environment', parent_id: backfilledTaskAction ? 'recovered-task-action' : 'running-user', content: '模型服务暂时不可用，本轮已停止', error_code: 'LLMServiceUnavailableError', timestamp: new Date().toISOString() } }] : []),
          ...(recoverableAgentError ? [
            { id: 'recoverable-tool', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'running-user', action_id: 'recoverable-tool', tool_call_id: 'recoverable-tool-call', event_name: 'TerminalAction', details: { command: 'fetch deployment state' }, timestamp: new Date().toISOString() } },
            { id: 'recoverable-agent-error', event_type: 'ERROR', payload: { source_type: 'AgentErrorEvent', source: 'agent', parent_id: 'recoverable-tool', tool_call_id: 'recoverable-tool-call', content: 'Temporary upstream error; retrying the operation.', timestamp: new Date().toISOString() } },
            { id: 'recoverable-agent-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'recoverable-agent-error', content: '已恢复并完成部署状态查询。', final_reply: false, timestamp: new Date().toISOString() } },
          ] : []),
          ...(recoverableTaskResumeError ? [
            { id: 'resume-validation-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'running-user', action_id: 'resume-validation-action', tool_call_id: 'resume-validation-call', event_name: 'TaskAction', runtime_task: { phase: 'REQUESTED', action_event_id: 'resume-validation-action', tool_call_id: 'resume-validation-call', subagent_type: 'code-explorer', description: '继续汇总接口调研', resume_task_id: 'task_00000001' }, timestamp: new Date().toISOString() } },
            { id: 'resume-validation-error', event_type: 'ERROR', payload: { source_type: 'AgentErrorEvent', source: 'agent', parent_id: 'resume-validation-action', content: "Error validating tool 'task': TaskAction prompt is required", timestamp: new Date().toISOString() } },
            { id: 'resumed-task-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'resume-validation-error', action_id: 'resumed-task-action', tool_call_id: 'resumed-task-call', event_name: 'TaskAction', runtime_task: { phase: 'REQUESTED', action_event_id: 'resumed-task-action', tool_call_id: 'resumed-task-call', subagent_type: 'code-explorer', description: '继续汇总接口调研', resume_task_id: 'task_00000001' }, timestamp: new Date().toISOString() } },
            { id: 'resumed-task-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'resumed-task-action', action_id: 'resumed-task-action', tool_call_id: 'resumed-task-call', event_name: 'TaskObservation', runtime_task: { phase: 'COMPLETED', action_event_id: 'resumed-task-action', observation_event_id: 'resumed-task-result', tool_call_id: 'resumed-task-call', task_id: 'task_00000001', subagent_type: 'code-explorer', status: 'completed', outcome: { is_error: false, content: [{ type: 'text', text: '已恢复任务。' }] } }, timestamp: new Date().toISOString() } },
          ] : []),
        ] : conversations.length ? [
          { id: 'last-week-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '上周的消息', timestamp: lastWeekTimestamp(10) } },
          { id: 'this-week-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'last-week-user', content: '本周早些时候的消息', timestamp: thisWeekTimestamp(thisWeekDayOffset, 10) } },
          { id: 'user-request', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'this-week-user', content: '检查工作目录', attachments: [{ filename: '最早来源.png', mime_type: 'image/png', byte_size: 96, path: '/runtime/workspace/project/uploads/earliest-source.png', image_data_url: 'data:image/png;base64,iVBORw==' }], timestamp: todayTimestamp(10) } },
          { id: 'progress-note', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'user-request', llm_response_id: 'response-progress-1', content: '我先确认当前工作目录，再根据现有结构判断后续改动范围。', thought: '我先确认当前工作目录，再根据现有结构判断后续改动范围。', timestamp: '2026-08-26T10:00:01Z' } },
          { id: 'progress-note-observation', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'progress-note', event_name: 'ThinkObservation', content: 'Your thought has been logged.', timestamp: '2026-08-26T10:00:01.100Z' } },
          { id: 'tool-request', event_type: 'TOOL_CALL', payload: { parent_id: 'progress-note-observation', action_id: 'tool-request', tool_call_id: 'terminal-call', llm_response_id: 'response-tool-1', tool_name: 'terminal', event_name: 'TerminalAction', content: '我先确认当前工作目录，再根据现有结构判断后续改动范围。', thought: '我先确认当前工作目录，再根据现有结构判断后续改动范围。', summary: '检查当前工作目录', details: { command: 'pwd' }, timestamp: '2026-08-26T10:00:02Z' } },
          { id: 'tool-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'unrelated-file-action', action_id: 'tool-request', tool_call_id: 'terminal-call', tool_name: 'terminal', event_name: 'TerminalObservation', content: '/workspace', details: { command: 'pwd', exit_code: 0, is_error: false }, timestamp: '2026-08-26T10:00:03Z' } },
          // REST recovery can return a tool observation before its action while
          // the live stream is still being merged. The UI must reconcile them.
          { id: 'file-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'file-action', action_id: 'file-action', tool_call_id: 'file-call', tool_name: 'file_editor', event_name: 'FileEditorObservation', content: 'The file was edited successfully.', details: { command: 'str_replace', path: '/runtime/workspace/project/src/config.ts', is_error: false }, timestamp: '2026-08-26T10:00:03.500Z' } },
          { id: 'file-action', event_type: 'TOOL_CALL', payload: { parent_id: 'tool-result', action_id: 'file-action', tool_call_id: 'file-call', llm_response_id: 'response-progress-1', tool_name: 'file_editor', event_name: 'FileEditorAction', summary: '更新运行配置', details: { command: 'str_replace', path: '/runtime/workspace/project/src/config.ts', old_str: 'const mode = "old"', new_str: 'const mode = "new"' }, timestamp: '2026-08-26T10:00:03.200Z' } },
          { id: 'unchanged-file-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'file-result', action_id: 'unchanged-file-action', tool_call_id: 'unchanged-file-call', tool_name: 'file_editor', event_name: 'FileEditorObservation', details: { command: 'str_replace', path: '/runtime/workspace/project/src/unchanged.ts', old_content: 'export const unchanged = true;', new_content: 'export const unchanged = true;', is_error: false }, timestamp: '2026-08-26T10:00:03.505Z' } },
          { id: 'progress-note-next', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'unchanged-file-result', llm_response_id: 'response-progress-2', content: '接下来检查不同类型的文件。', thought: '接下来检查不同类型的文件。', timestamp: '2026-08-26T10:00:03.510Z' } },
          { id: 'java-read-action', event_type: 'TOOL_CALL', payload: { parent_id: 'progress-note-next', action_id: 'java-read-action', tool_call_id: 'java-read-call', llm_response_id: 'response-progress-2', tool_name: 'file_editor', event_name: 'FileEditorAction', details: { command: 'view', path: '/runtime/workspace/project/src/Main.java', view_range: [12, 36] }, timestamp: '2026-08-26T10:00:03.520Z' } },
          { id: 'java-read-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'java-read-action', action_id: 'java-read-action', tool_call_id: 'java-read-call', tool_name: 'file_editor', event_name: 'FileEditorObservation', content: 'class Main {}', details: { command: 'view', path: '/runtime/workspace/project/src/Main.java', view_range: [12, 36], is_error: false }, timestamp: '2026-08-26T10:00:03.540Z' } },
          { id: 'properties-read-action', event_type: 'TOOL_CALL', payload: { parent_id: 'java-read-result', action_id: 'properties-read-action', tool_call_id: 'properties-read-call', tool_name: 'file_editor', event_name: 'FileEditorAction', details: { command: 'view', path: '/runtime/workspace/project/config/application.properties' }, timestamp: '2026-08-26T10:00:03.560Z' } },
          { id: 'properties-read-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'properties-read-action', action_id: 'properties-read-action', tool_call_id: 'properties-read-call', tool_name: 'file_editor', event_name: 'FileEditorObservation', content: 'server.port=8080', details: { command: 'view', path: '/runtime/workspace/project/config/application.properties', is_error: false }, timestamp: '2026-08-26T10:00:03.580Z' } },
          { id: 'markdown-create-action', event_type: 'TOOL_CALL', payload: { parent_id: 'properties-read-result', action_id: 'markdown-create-action', tool_call_id: 'markdown-create-call', tool_name: 'file_editor', event_name: 'FileEditorAction', details: { command: 'create', path: '/runtime/workspace/project/README.md', file_text: '# Project' }, timestamp: '2026-08-26T10:00:03.600Z' } },
          { id: 'markdown-create-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'markdown-create-action', action_id: 'markdown-create-action', tool_call_id: 'markdown-create-call', tool_name: 'file_editor', event_name: 'FileEditorObservation', content: 'The file was created successfully.', details: { command: 'create', path: '/runtime/workspace/project/README.md', is_error: false }, timestamp: '2026-08-26T10:00:03.620Z' } },
          { id: 'skill-action', event_type: 'TOOL_CALL', payload: { parent_id: 'file-result', action_id: 'skill-action', tool_call_id: 'skill-call', tool_name: 'invoke_skill', event_name: 'InvokeSkillAction', details: { name: 'collect-app-exception-logs' }, runtime_skill: { phase: 'INVOKED', skill_name: 'collect-app-exception-logs', action_event_id: 'skill-action', tool_call_id: 'skill-call' }, timestamp: '2026-08-26T10:00:03.600Z' } },
          { id: 'skill-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'skill-action', action_id: 'skill-action', tool_call_id: 'skill-call', tool_name: 'invoke_skill', event_name: 'InvokeSkillObservation', content: 'Skill instructions should not render as a generic tool result.', details: { skill_name: 'collect-app-exception-logs', is_error: false }, runtime_skill: { phase: 'LOADED', skill_name: 'collect-app-exception-logs', action_event_id: 'skill-action', observation_event_id: 'skill-result', tool_call_id: 'skill-call' }, timestamp: '2026-08-26T10:00:03.650Z' } },
          { id: 'failed-command-action', event_type: 'TOOL_CALL', payload: { parent_id: 'file-result', action_id: 'failed-command-action', tool_call_id: 'failed-command-call', tool_name: 'terminal', event_name: 'TerminalAction', llm_response_id: 'response-1', summary: '验证失败命令', details: { command: 'false' }, timestamp: '2026-08-26T10:00:03.700Z' } },
          { id: 'failed-command-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'failed-command-action', action_id: 'failed-command-action', tool_call_id: 'failed-command-call', tool_name: 'terminal', event_name: 'TerminalObservation', content: 'command failed', details: { command: 'false', exit_code: 1, is_error: false }, timestamp: '2026-08-26T10:00:03.800Z' } },
          { id: 'subagent-action', event_type: 'TOOL_CALL', payload: { parent_id: 'failed-command-result', action_id: 'subagent-action', tool_call_id: 'subagent-call', tool_name: 'task', event_name: 'TaskAction', runtime_task: { phase: 'REQUESTED', action_event_id: 'subagent-action', tool_call_id: 'subagent-call', subagent_type: 'reviewer', description: '检查子任务边界' }, timestamp: '2026-08-26T10:00:03.900Z' } },
          { id: 'subagent-command-action', event_type: 'TOOL_CALL', payload: { parent_id: 'subagent-action', action_id: 'subagent-command-action', tool_call_id: 'subagent-command-call', tool_name: 'terminal', event_name: 'TerminalAction', llm_response_id: 'response-1', details: { command: 'git status --short' }, timestamp: '2026-08-26T10:00:03.950Z' } },
          { id: 'subagent-command-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'subagent-command-action', action_id: 'subagent-command-action', tool_call_id: 'subagent-command-call', tool_name: 'terminal', event_name: 'TerminalObservation', content: 'clean', details: { command: 'git status --short', exit_code: 0, is_error: false }, timestamp: '2026-08-26T10:00:03.975Z' } },
          { id: 'mcp-action', event_type: 'TOOL_CALL', payload: { parent_id: 'subagent-command-result', action_id: 'mcp-action', tool_call_id: 'mcp-call', tool_name: 'market-data.get-kline', event_name: 'MCPToolAction', content: '查询指定标的的日线数据。', thought: '我先通过行情 MCP 获取日线数据。', summary: '查询沪深 300 日线', details: { symbol: '000300.SH', interval: '1d' }, timestamp: '2026-08-26T10:00:03.980Z' } },
          { id: 'mcp-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'mcp-action', action_id: 'mcp-action', tool_call_id: 'mcp-call', tool_name: 'market-data.get-kline', event_name: 'MCPToolObservation', content: '已返回 30 条日线数据。', details: { is_error: false, rows: 30 }, timestamp: '2026-08-26T10:00:03.985Z' } },
          { id: 'generic-tool-action', event_type: 'TOOL_CALL', payload: { parent_id: 'mcp-result', action_id: 'generic-tool-action', tool_call_id: 'generic-tool-call', tool_name: 'code_search', event_name: 'CodeSearchAction', summary: '定位扩展服务 K 线查询入口', details: { query: 'get_kline' }, timestamp: '2026-08-26T10:00:03.990Z' } },
          { id: 'generic-tool-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'generic-tool-action', action_id: 'generic-tool-action', tool_call_id: 'generic-tool-call', tool_name: 'code_search', event_name: 'CodeSearchObservation', content: '已定位到扩展服务入口。', details: { is_error: false, matches: 2 }, timestamp: '2026-08-26T10:00:03.995Z' } },
          { id: 'state-empty', event_type: 'STATE', payload: { parent_id: 'subagent-command-result', timestamp: '2026-08-26T10:00:04Z' } },
          { id: 'agent-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'state-empty', content: '工作区已就绪。', timestamp: '2026-08-26T10:02:19Z' } },
          { id: 'direct-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'agent-reply', content: '直接回答 https://input.example.test/brief', attachments: [{ filename: '需求截图.png', mime_type: 'image/png', byte_size: 128, path: '/runtime/workspace/project/uploads/source-image.png', image_data_url: 'data:image/png;base64,iVBORw==' }], timestamp: '2026-08-26T10:03:00Z' } },
          { id: 'direct-reply', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'direct-user', content: '直接回复完成。请查看[期权异动接口批量查询代码审查报告.md](期权异动接口批量查询代码审查报告.md)。', timestamp: '2026-08-26T10:03:02Z' } },
          { id: 'finish-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'direct-reply', content: '整理任务', timestamp: '2026-08-26T10:03:10Z' } },
          { id: 'tracker-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'finish-user', action_id: 'tracker-action', tool_call_id: 'tracker-call', tool_name: 'task_tracker', event_name: 'TaskTrackerAction', content: '我先把执行步骤整理成任务列表。', thought: '我先把执行步骤整理成任务列表。', summary: '整理并更新执行步骤', details: { command: 'plan', task_list: [{ title: '检查构建', status: 'in_progress' }] }, timestamp: '2026-08-26T10:03:11Z' } },
          { id: 'tracker-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'tracker-action', action_id: 'tracker-action', tool_call_id: 'tracker-call', tool_name: 'task_tracker', event_name: 'TaskTrackerObservation', details: { command: 'plan', is_error: false, task_list: [{ title: '检查构建', notes: '等待构建完成后核对结果。', status: 'in_progress' }] }, timestamp: '2026-08-26T10:03:12Z' } },
          { id: 'finish-action', event_type: 'COMPLETED', payload: { source: 'agent', parent_id: 'tracker-result', event_name: 'FinishAction', content: '任务跟踪已完成。', timestamp: '2026-08-26T10:03:13Z' } },
          { id: 'finish-observation', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'finish-action', event_name: 'FinishObservation', content: '', timestamp: '2026-08-26T10:03:14Z' } },
          { id: 'failure-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'finish-observation', content: '触发失败', timestamp: '2026-08-26T10:04:00Z' } },
          { id: 'failure-event', event_type: 'ERROR', payload: { source_type: 'ConversationErrorEvent', source: 'environment', parent_id: 'failure-user', content: 'upstream connection refused', error_code: 'LLMServiceUnavailableError', timestamp: '2026-08-26T10:04:03Z' } },
          { id: 'incomplete-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'failure-event', content: '触发不完整流响应', timestamp: '2026-08-26T10:04:10Z' } },
          { id: 'incomplete-event', event_type: 'ERROR', payload: { source_type: 'ConversationErrorEvent', source: 'environment', parent_id: 'incomplete-user', content: "Unexpected completed event: <class 'litellm.types.llms.openai.ResponseIncompleteEvent'>", error_code: 'LLMNoResponseError', timestamp: '2026-08-26T10:04:13Z' } },
          // This branch arrives after several later turns, but its official
          // parent remains the first user message. Its summary must stay with
          // that first completed reply rather than follow arrival order.
          { id: 'late-root-file-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'user-request', action_id: 'late-root-file-action', tool_call_id: 'late-root-file-call', tool_name: 'file_editor', event_name: 'FileEditorAction', details: { command: 'str_replace', path: '/runtime/workspace/project/src/root-owned.ts', old_content: 'export const owner = "old";', new_content: 'export const owner = "root";' }, timestamp: '2026-08-26T10:05:03Z' } },
          { id: 'late-root-file-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'late-root-file-action', action_id: 'late-root-file-action', tool_call_id: 'late-root-file-call', tool_name: 'file_editor', event_name: 'FileEditorObservation', details: { command: 'str_replace', path: '/runtime/workspace/project/src/root-owned.ts', old_content: 'export const owner = "old";', new_content: 'export const owner = "root";', is_error: false }, timestamp: '2026-08-26T10:05:04Z' } },
          { id: 'late-root-terminal-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'user-request', action_id: 'late-root-terminal-action', tool_call_id: 'late-root-terminal-call', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'touch /runtime/workspace/project/src/generated.ts' }, timestamp: '2026-08-26T10:05:05Z' } },
          { id: 'late-root-terminal-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'late-root-terminal-action', action_id: 'late-root-terminal-action', tool_call_id: 'late-root-terminal-call', tool_name: 'terminal', event_name: 'TerminalObservation', details: { command: 'touch /runtime/workspace/project/src/generated.ts', exit_code: 0, is_error: false }, timestamp: '2026-08-26T10:05:06Z' } },
          // A terminal preamble without a preceding Think is still one formal
          // action. It becomes a progress-group header, so the tool card must
          // not render the same action content for a second time.
          { id: 'standalone-preamble-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'user-request', action_id: 'standalone-preamble-action', tool_call_id: 'standalone-preamble-call', tool_name: 'terminal', event_name: 'TerminalAction', content: '已校正索引和主机前缀，正直接提取快照原文。', details: { command: 'python inspect_snapshots.py' }, timestamp: '2026-08-26T10:05:06.500Z' } },
          { id: 'standalone-preamble-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'standalone-preamble-action', action_id: 'standalone-preamble-action', tool_call_id: 'standalone-preamble-call', tool_name: 'terminal', event_name: 'TerminalObservation', details: { command: 'python inspect_snapshots.py', exit_code: 0, is_error: false }, timestamp: '2026-08-26T10:05:06.600Z' } },
          { id: 'late-root-unknown-terminal-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'user-request', action_id: 'late-root-unknown-terminal-action', tool_call_id: 'late-root-unknown-terminal-call', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'python scripts/generate.py' }, timestamp: '2026-08-26T10:05:07Z' } },
          { id: 'late-root-unknown-terminal-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'late-root-unknown-terminal-action', action_id: 'late-root-unknown-terminal-action', tool_call_id: 'late-root-unknown-terminal-call', tool_name: 'terminal', event_name: 'TerminalObservation', details: { command: 'python scripts/generate.py', exit_code: 0, is_error: false }, timestamp: '2026-08-26T10:05:08Z' } },
          { id: 'late-root-failed-terminal-action', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'user-request', action_id: 'late-root-failed-terminal-action', tool_call_id: 'late-root-failed-terminal-call', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'touch /runtime/workspace/project/src/failed.ts' }, timestamp: '2026-08-26T10:05:09Z' } },
          { id: 'late-root-failed-terminal-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'late-root-failed-terminal-action', action_id: 'late-root-failed-terminal-action', tool_call_id: 'late-root-failed-terminal-call', tool_name: 'terminal', event_name: 'TerminalObservation', details: { command: 'touch /runtime/workspace/project/src/failed.ts', exit_code: 1, is_error: true }, timestamp: '2026-08-26T10:05:10Z' } },
          ...(manualCondensations ? [
            { id: 'manual-condensation-request', event_type: 'CONDENSATION_REQUESTED', payload: { source: 'agent', parent_id: 'failure-event', timestamp: '2026-08-26T10:05:10Z' } },
            ...(manualCondensationCompleted ? [
              { id: 'manual-condensation-completed', event_type: 'CONDENSATION_COMPLETED', payload: { source: 'agent', parent_id: 'manual-condensation-request', condensation_request_event_id: 'manual-condensation-request', forgotten_event_ids: ['progress-note'], timestamp: '2026-08-26T10:05:12Z' } },
            ] : []),
          ] : []),
        ] : [],
        next_cursor: modelIsResponding ? (cursorlessEventRecovery ? null : backfilledTaskAction && cursor === 'running-user' ? 'recovered-task-action' : cursor || 'running-user') : null,
        history_cursor: modelIsResponding && historyPrefetchEnabled && !cursor ? 'running-history-1' : null,
        monitoring: modelIsResponding ? {
          last_event_id: 'running-user',
          last_event_type: 'MESSAGE',
          last_event_at: new Date(Date.now() - 90_000).toISOString(),
          seconds_since_event: 90,
          stale_after_seconds: 60,
          possibly_stuck: !recoverableTaskResumeError,
          subagent_count: 0,
          active_subagents: [],
        } : undefined,
      }) });
      return;
    }
    if (path.endsWith('/attachments') && request.method() === 'POST') {
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({
        filename: '即时附件.png', mime_type: 'image/png', byte_size: 174 * 1024,
        path: '/runtime/workspace/project/uploads/instant-attachment.png', image_data_url: 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLzwwAAAABJRU5ErkJggg==',
      }) });
      return;
    }
    if (path.endsWith('/messages') && request.method() === 'POST') {
      const payload = JSON.parse(request.postData() ?? '{}') as { content?: string };
      if (payload.content === '网络不确定消息') {
        ambiguousMessagePosts += 1;
        await route.fulfill({ status: 504, contentType: 'application/json', body: JSON.stringify({
          error: { code: 'AGENT_MESSAGE_DELIVERY_AMBIGUOUS', message: '消息发送结果不确定，请先刷新会话' },
        }) });
        return;
      }
      sentProvider = JSON.parse(request.postData() ?? '{}').model_provider_id ?? null;
      sentBinding = path.match(/\/conversations\/([^/]+)\/messages$/)?.[1] ?? null;
      sentMessages += 1;
      if (payload.content === '运行中直接发送消息') {
        runningDirectMessagePosts += 1;
        await runningDirectDeliveryGate;
      }
      if (payload.content === '暂停后直接发送消息') {
        pausedDirectMessagePosts += 1;
      }
      if (payload.content === '') {
        const messagePayload = JSON.parse(request.postData() ?? '{}') as { annotations?: unknown[] };
        if (Array.isArray(messagePayload.annotations) && messagePayload.annotations.length) pausedAnnotationMessagePosts += 1;
      }
      if (payload.content === '已编辑的排队消息') {
        queuedDispatchPosts += 1;
        await queuedDispatchGate;
      }
      if (payload.content === '输入优先消息') priorityDraftPosts += 1;
      if (payload.content === '输入优先队列消息') priorityQueuedPosts += 1;
      if (payload.content === '正式终态后自动发送') formalTerminalQueuePosts += 1;
      await route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ accepted: true, cursor: payload.content === '运行中直接发送消息' ? 'running-direct-stream-user' : sentMessages === 1 ? 'running-user' : `sent-user-${sentMessages}` }) });
      return;
    }
    if (path.endsWith('/interrupt') && request.method() === 'POST') {
      interruptRequests += 1;
      interrupted = true;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ accepted: true }) });
      return;
    }
    if (path.endsWith('/input-readiness')) {
      if (parentTurnFailed) {
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ready: true, execution_status: 'error' }) });
        return;
      }
      if (path.includes('/conversations/agent-conversation-fork-1/input-readiness')) {
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ready: true, execution_status: 'idle' }) });
        return;
      }
      if (transientIdleReadiness || readinessReportsIdle) {
        transientIdleReadiness = false;
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ready: true, execution_status: 'idle' }) });
        return;
      }
      if (stalePausedReadiness) {
        stalePausedReadinessReads += 1;
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            ready: stalePausedReadinessReads === 1,
            execution_status: stalePausedReadinessReads === 1 ? 'paused' : 'running',
          }),
        });
        return;
      }
      if (interrupted && pauseReadinessGate) {
        pauseReadinessRefreshStarted = true;
        await pauseReadinessGate;
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        ready: !modelIsResponding || interrupted,
        execution_status: pauseReadinessReturnsIdle ? 'idle' : modelIsResponding ? (interrupted ? 'paused' : 'running') : 'idle',
      }) });
      return;
    }
    if (path.endsWith('/resume') && request.method() === 'POST') {
      confirmationPending = true;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ accepted: true, cursor: 'running-user' }) });
      return;
    }
    await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });

  await page.route('**/api/v1/model-providers', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([{
      id: 'provider-1', name: '已测试模型', connection_state: 'CONNECTED', models: [{ model_name: 'gpt-test', enabled: true, is_default: true }],
    }, {
      id: 'provider-2', name: '另一模型配置', connection_state: 'CONNECTED', models: [{ model_name: 'gpt-second', enabled: true, is_default: true, default_reasoning_effort: 'high', supported_reasoning_efforts: ['low', 'high'] }],
    }]),
  }));
  await login(page);
  await page.getByRole('button', { name: 'Agent 会话' }).click();
  await expect.poll(() => new URL(page.url()).pathname).toBe('/agent');
  await expect(page.getByRole('button', { name: '新建会话' }).first()).toBeEnabled();
  await expect(page.getByLabel('发送 Agent 消息')).toBeVisible();
  await expect(page.getByText('后端服务', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '在后端服务中新建会话' }).click();
  await expect(page.getByRole('heading', { name: '新会话' })).toBeVisible();
  await expect(page.locator('.agent-composer-model-summary')).toHaveText('gpt-test');
  expect(bootstrapRequests).toBe(0);
  await page.getByRole('button', { name: '新建会话' }).first().click();
  await expect(page).toHaveURL(/\/agent$/);
  await expect(page.getByText('会话已就绪', { exact: true })).toBeVisible();
  await expect(page.getByLabel('发送 Agent 消息')).toBeVisible();
  const newConversationLayout = await page.locator('.agent-workbench-main').evaluate(main => {
    const header = main.querySelector<HTMLElement>('.agent-workbench-header');
    const content = main.querySelector<HTMLElement>('.agent-workbench-content');
    const empty = main.querySelector<HTMLElement>('.conversation-surface-empty');
    const composer = main.querySelector<HTMLElement>('.agent-composer-dock');
    if (!header || !content || !empty || !composer) throw new Error('Expected Agent Workbench layout regions');
    const headerBox = header.getBoundingClientRect();
    const contentBox = content.getBoundingClientRect();
    const emptyBox = empty.getBoundingClientRect();
    const composerBox = composer.getBoundingClientRect();
    return { headerBottom: headerBox.bottom, contentTop: contentBox.top, contentBottom: contentBox.bottom, emptyTop: emptyBox.top, emptyBottom: emptyBox.bottom, composerTop: composerBox.top };
  });
  expect(newConversationLayout.headerBottom).toBeLessThanOrEqual(newConversationLayout.contentTop + 1);
  expect(newConversationLayout.emptyTop).toBeGreaterThanOrEqual(newConversationLayout.contentTop - 1);
  expect(newConversationLayout.emptyBottom).toBeLessThanOrEqual(newConversationLayout.contentBottom + 1);
  expect(newConversationLayout.contentBottom).toBeLessThanOrEqual(newConversationLayout.composerTop + 1);
  expect(bootstrapRequests).toBe(0);
  await expect(page.locator('.agent-context-progress')).toHaveCount(0);
  await expect(page.getByText('待会话创建', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '检查工作目录' })).toHaveCount(0);
  await page.getByLabel('发送 Agent 消息').fill('检查工作目录');
  await page.getByLabel('发送消息').click();
  const pendingConversation = page.locator('.agent-workbench-list').getByRole('button', { name: '检查工作目录，正在创建会话' });
  await expect(pendingConversation).toBeVisible();
  releaseFirstBootstrap?.();
  await expect(page.getByText('正在安全核对首条消息', { exact: true })).toBeVisible();
  await page.reload();
  await expect(page).toHaveURL(/\/agent\/conversations\/agent-conversation-1$/);
  await expect.poll(() => bootstrapRequests).toBe(2);
  expect(bootstrapProviderId).toBe('provider-1');
  expect(bootstrapModelName).toBe('gpt-test');
  expect(bootstrapWorkDirectory).toBeNull();
  expect(bootstrapIdempotencyKey).toBe(bootstrapConversationId);
  expect(bootstrapIdempotencyKeys).toHaveLength(2);
  expect(bootstrapIdempotencyKeys[0]).toBe(bootstrapIdempotencyKeys[1]);
  await expect(page.locator('h2.agent-session-title')).toHaveText('检查工作目录');
  await expect(page.locator('.agent-workbench-header').getByLabel(/工作区工具/)).toHaveCount(0);
  await expect(page.locator('.agent-workspace-summary').getByLabel('打开工作区工具')).toBeVisible();
  // OpenHands persists a formal error and transitions this turn to its native
  // `error` terminal state. The browser must not retain a running UI from the
  // prior state (spinner, "正在处理", and the stop button).
  modelIsResponding = true;
  await page.reload();
  const stalledStatus = page.locator('.conversation-turn-status').filter({ hasText: '后台长时间未产生可确认进展' });
  await expect(stalledStatus).toBeVisible();
  await expect(stalledStatus.getByRole('img', { name: '会话正在运行但后台长时间未产生可确认进展' })).toBeVisible();
  stalePausedReadiness = true;
  stalePausedReadinessReads = 0;
  await page.reload();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.getByText('已暂停', { exact: true })).toHaveCount(0);
  await expect.poll(() => stalePausedReadinessReads).toBeGreaterThanOrEqual(2);
  stalePausedReadiness = false;
  emptyResponseRecovery = true;
  await page.reload();
  // OpenHands 1.47 persists an empty Agent Message and an environment
  // corrective nudge, then continues the same native loop. Neither event may
  // end the turn or clear one of the two running indicators.
  const emptyResponseStatus = page.locator('.conversation-turn-status').filter({ hasText: '模型返回空响应，OpenHands 正在自动重试' });
  await expect(emptyResponseStatus).toBeVisible();
  await expect(emptyResponseStatus.getByRole('img', { name: '会话正在运行但后台长时间未产生可确认进展' })).toHaveCount(0);
  await expect(page.getByText('Your last response did not include a function call or a message.')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.locator('.agent-composer-status')).toHaveAttribute('aria-hidden', 'true');
  await expect(page.locator('.agent-composer-status')).not.toHaveText('正在处理');
  emptyResponseFollowup = true;
  await page.reload();
  await expect(page.getByText('已恢复，继续检查工作区。', { exact: true })).toBeVisible();
  await expect(emptyResponseStatus).toHaveCount(0);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  emptyResponseRecovery = false;
  emptyResponseFollowup = false;
  await page.getByLabel('发送 Agent 消息').fill('正式终态后自动发送');
  await page.getByLabel('发送 Agent 消息').press('Enter');
  await expect(page.getByLabel('消息投递队列').getByText('正式终态后自动发送')).toBeVisible();
  expect(formalTerminalQueuePosts).toBe(0);
  modelIsResponding = false;
  parentTurnFailed = true;
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'running-parent-error', event_type: 'ERROR', payload: { source_type: 'ConversationErrorEvent', source: 'environment', parent_id: 'running-user', content: '模型服务暂时不可用，本轮已停止', error_code: 'LLMServiceUnavailableError', timestamp: new Date().toISOString() } },
  }));
  const runningFailureDetail = page.locator('.conversation-model-retry.final').filter({ hasText: '模型服务暂不可用' });
  await expect(runningFailureDetail).toHaveCount(1);
  await expect(runningFailureDetail.locator('summary')).toHaveText('模型服务暂不可用');
  await expect(runningFailureDetail).not.toHaveAttribute('open', '');
  await expect(emptyResponseStatus).toHaveCount(0);
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0);
  await expect(page.locator('.agent-composer-status')).toHaveAttribute('aria-hidden', 'true');
  await expect(page.locator('.agent-workspace-conversation-running')).toHaveCount(0);
  await expect.poll(() => formalTerminalQueuePosts).toBe(1);
  await page.waitForTimeout(250);
  expect(formalTerminalQueuePosts).toBe(1);
  await expect(page.getByLabel('消息投递队列')).toHaveCount(0);
  // Start the recoverable-error cases from a non-terminal native event tree.
  // The preceding ConversationErrorEvent intentionally remains terminal.
  parentTurnFailed = false;
  recoverableAgentError = true;
  modelIsResponding = true;
  await page.reload();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.getByText('执行过程出现可恢复错误')).toHaveCount(0);
  await expect(page.getByText('Temporary upstream error; retrying the operation.')).toHaveCount(0);
  await expect(page.getByText('本轮未能完成')).toHaveCount(0);
  recoverableAgentError = false;
  recoverableTaskResumeError = true;
  await page.reload();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.locator('.agent-workspace-conversation-running')).toHaveCount(1);
  await expect(page.getByText('子智能体 code-explorer · 继续汇总接口调研', { exact: true })).toBeVisible();
  await expect(page.getByText('子任务调用失败，Agent 正在重试。')).toBeVisible();
  await expect(page.getByText('本轮执行失败')).toHaveCount(0);
  await expect(page.getByText("Error validating tool 'task': TaskAction prompt is required")).toHaveCount(0);
  recoverableTaskResumeError = false;
  modelIsResponding = false;
  parentTurnFailed = false;
  await page.reload();
  const sentBeforeRetryAfterTerminalError = sentMessages;
  const composerAfterTerminalError = page.getByLabel('发送 Agent 消息');
  await expect(composerAfterTerminalError).toBeEditable();
  await composerAfterTerminalError.fill('错误后应直接发送');
  await page.getByLabel('发送消息').click();
  await expect(page.locator('[aria-label="消息投递队列"]')).toHaveCount(0);
  await expect.poll(() => sentMessages).toBe(sentBeforeRetryAfterTerminalError + 1);
  await page.reload();
  await page.locator('h2.agent-session-title').dblclick();
  const titleEditor = page.getByLabel('会话标题');
  await expect(titleEditor).toHaveValue('检查工作目录');
  expect(await titleEditor.evaluate(element => ({
    start: (element as HTMLInputElement).selectionStart,
    end: (element as HTMLInputElement).selectionEnd,
  }))).toEqual({ start: 0, end: '检查工作目录'.length });
  await titleEditor.fill('不应保存的标题');
  await titleEditor.press('Escape');
  await expect(page.locator('h2.agent-session-title')).toHaveText('检查工作目录');
  expect(renameRequests).toBe(0);
  await page.locator('h2.agent-session-title').dblclick();
  await page.getByLabel('会话标题').fill('   ');
  await page.getByLabel('会话标题').blur();
  await expect(page.locator('h2.agent-session-title')).toHaveText('检查工作目录');
  expect(renameRequests).toBe(0);
  await page.locator('h2.agent-session-title').dblclick();
  await page.getByLabel('会话标题').fill('同步后的会话标题');
  await page.getByLabel('会话标题').press('Enter');
  await expect.poll(() => renameRequests).toBe(1);
  await expect(page.locator('h2.agent-session-title')).toHaveText('同步后的会话标题');
  await expect(page.getByRole('button', { name: /同步后的会话标题/ }).first()).toBeVisible();
  const compactConversationItem = page.getByRole('button', { name: /同步后的会话标题/ }).first();
  await expect.poll(() => compactConversationItem.evaluate(element => element.getBoundingClientRect().height)).toBeLessThanOrEqual(40);
  await expect(page.getByText('工作区已就绪。')).toBeVisible();
  await expect(page.getByText('需要部署 Gateway', { exact: true })).toBeVisible();
  // Git information must load before the user opens the workspace tools.
  await expect(page.locator('.agent-workspace-summary').getByLabel('打开工作区工具')).toBeVisible();
  const gitSummary = page.locator('.agent-workspace-git-summary');
  await expect(gitSummary).toContainText('Git 信息');
  await expect(gitSummary).toContainText('main');
  await expect(gitSummary).toContainText('已暂存 +1');
  await expect(gitSummary).toContainText('未暂存 +2');
  await expect(gitSummary).toContainText('本地 +2');
  await expect(gitSummary).toContainText('远端 +1');
  const gitSummaryLayout = await gitSummary.evaluate(summary => {
    const branch = summary.querySelector<HTMLElement>('.agent-workspace-git-summary-branch')!;
    const status = summary.querySelector<HTMLElement>('.agent-workspace-git-summary-status')!;
    return { branchBottom: branch.getBoundingClientRect().bottom, statusTop: status.getBoundingClientRect().top };
  });
  expect(gitSummaryLayout.statusTop).toBeGreaterThan(gitSummaryLayout.branchBottom);
  const gitSummaryChangesRequestsBeforeRefresh = workspaceGitChangesRequests;
  gitSyncGate = new Promise<void>(resolve => { releaseGitSync = resolve; });
  const gitSummaryRefresh = gitSummary.getByRole('button', { name: '刷新 Git 信息' });
  await expect(gitSummary.locator('.agent-workspace-git-summary-refresh')).toContainText('Git 信息');
  await gitSummaryRefresh.click();
  await expect.poll(() => gitSyncRequests).toBe(1);
  await expect(gitSummaryRefresh).toBeDisabled();
  await expect(gitSummaryRefresh).toHaveText('Git 信息');
  await expect(gitSummary).toContainText('已暂存 +1');
  await expect(gitSummary).toContainText('未暂存 +2');
  await expect(gitSummary).not.toContainText('正在刷新本地改动…');
  releaseGitSync?.();
  await expect.poll(() => workspaceGitChangesRequests).toBe(gitSummaryChangesRequestsBeforeRefresh + 1);
  await expect(gitSummaryRefresh).toBeEnabled();
  await expect(gitSummaryRefresh).toHaveText('Git 信息');
  await expect(gitSummary).toContainText('已暂存 +1');
  await expect(gitSummary).toContainText('未暂存 +2');
  await expect(gitSummary).toContainText('本地 +0');
  await expect(gitSummary).toContainText('远端 +0');
  await gitSummary.getByTitle('在全屏文件栏中查看 Git 信息').click();
  const fullscreenWorkspace = page.getByLabel('全屏工作区工具');
  await expect(fullscreenWorkspace).toBeVisible();
  await expect(page.locator('.agent-workbench-app-nav')).toBeVisible();
  await expect(compactConversationItem).toBeVisible();
  await expect.poll(async () => {
    const [drawer, main] = await Promise.all([
      fullscreenWorkspace.boundingBox(),
      page.locator('.agent-workbench-main').boundingBox(),
    ]);
    return drawer && main && Math.abs(drawer.x - main.x) < 1 && Math.abs(drawer.y - main.y) < 1;
  }).toBe(true);
  await expect(page.getByRole('complementary', { name: 'Git' })).toBeVisible();
  await expect(page.getByRole('button', { name: '本地改动', exact: true })).toHaveClass(/active/);
  await fullscreenWorkspace.getByRole('button', { name: '会话', exact: true }).click();
  await expect(page.locator('.agent-workbench-main')).toHaveClass(/fullscreen-conversation-active/);
  await expect(fullscreenWorkspace.getByRole('button', { name: '会话', exact: true })).toBeVisible();
  await fullscreenWorkspace.getByRole('button', { name: '文件', exact: true }).click();
  await expect(page.locator('.agent-workbench-main')).not.toHaveClass(/fullscreen-conversation-active/);
  await page.getByLabel('退出全屏').click();
  await page.getByLabel('隐藏工作区工具').click();
  await page.getByRole('button', { name: '文件', exact: true }).click();
  await expect(page.getByText('README.md', { exact: true })).toBeVisible();
  await expect(page.locator('.agent-file-tree input[type=checkbox]')).toHaveCount(0);
  const backendRow = page.locator('.agent-file-tree-row').filter({ hasText: 'backend' });
  await expect(backendRow.getByText('main', { exact: true })).toBeVisible();
  backendGitBranch = 'feature/refresh-branch';
  await page.getByLabel('刷新 Git 分支信息').click();
  await expect(backendRow.getByText('feature/refresh-branch', { exact: true })).toBeVisible();
  await page.getByLabel('全屏查看工作区工具').click();
  const gitSidebar = page.getByRole('complementary', { name: 'Git' });
  await expect(gitSidebar).toBeVisible();
  await page.getByLabel('全部展开目录').click();
  await expect(page.getByText('config.ts', { exact: true })).toBeVisible();
  await expect(page.getByText('App.tsx', { exact: true })).toBeVisible();
  await expect.poll(() => workspaceDirectoryRequests).toContain('/runtime/workspace/project/src/components');
  const collapseDirectories = page.getByLabel('全部收起目录');
  await expect.poll(() => collapseDirectories.evaluate(button => {
    const bounds = button.getBoundingClientRect();
    const topmost = document.elementFromPoint(bounds.left + bounds.width / 2, bounds.top + bounds.height / 2);
    return topmost === button || button.contains(topmost);
  })).toBeTruthy();
  await collapseDirectories.click();
  await expect(page.getByLabel('全部展开目录')).toBeVisible();
  await expect(page.getByText('config.ts', { exact: true })).toBeHidden();
  await expect(page.getByText('App.tsx', { exact: true })).toBeHidden();
  const readmeRow = page.locator('.agent-file-tree-row').filter({ hasText: 'README.md' });
  await readmeRow.getByRole('button').hover();
  await expect(readmeRow.getByRole('link', { name: '下载 README.md' })).toBeVisible();
  await readmeRow.getByRole('button').click();
  await expect(page.getByRole('button', { name: '文件', exact: true })).toBeVisible();
  await expect(gitSidebar.getByText('待推送', { exact: true })).toHaveCount(2);
  await expect(gitSidebar.getByText('feat: initialize workspace', { exact: true })).toBeVisible();
  const gitLogRequestsBeforeRefresh = workspaceGitLogRequests;
  await gitSidebar.getByRole('button', { name: '同步远端 Git 状态' }).click();
  await expect.poll(() => gitSyncRequests).toBe(1);
  await expect.poll(() => workspaceGitLogRequests).toBe(gitLogRequestsBeforeRefresh + 1);
  await expect(gitSidebar.getByRole('region', { name: '分支同步状态' })).toContainText('已与远端同步');
  await expect(gitSidebar.getByText('待推送', { exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: '本地改动', exact: true }).click();
  const sidebarStagedTree = page.getByRole('navigation', { name: '暂存区' });
  const sidebarUnstagedTree = page.getByRole('navigation', { name: '未暂存' });
  await expect(sidebarStagedTree.getByText('staged.ts', { exact: true })).toBeVisible();
  await expect(sidebarUnstagedTree.getByText('local.ts', { exact: true })).toBeVisible();
  await expect(sidebarUnstagedTree.getByText('new.ts', { exact: true })).toBeVisible();
  const gitChangesRequestsBeforeRefresh = workspaceGitChangesRequests;
  await gitSidebar.getByRole('button', { name: '同步远端 Git 状态' }).click();
  await expect.poll(() => gitSyncRequests).toBe(2);
  await expect.poll(() => workspaceGitChangesRequests).toBe(gitChangesRequestsBeforeRefresh + 1);
  const sidebarSplit = gitSidebar.locator('.agent-git-change-split');
  const sidebarUnstagedHeightBeforeCollapse = await sidebarUnstagedTree.evaluate(element => element.getBoundingClientRect().height);
  await sidebarUnstagedTree.getByRole('button', { name: '收起未暂存' }).click();
  await expect(sidebarUnstagedTree.getByText('local.ts', { exact: true })).toBeHidden();
  await expect.poll(() => sidebarStagedTree.evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThan(sidebarUnstagedHeightBeforeCollapse);
  await sidebarStagedTree.getByRole('button', { name: '收起暂存区' }).click();
  await expect(sidebarSplit.getByRole('separator', { name: '调整暂存区和未暂存区高度' })).toHaveCount(0);
  await expect.poll(() => sidebarSplit.evaluate(element => {
    const panels = Array.from(element.querySelectorAll<HTMLElement>('.agent-changes-file-tree'));
    if (panels.length !== 2) return false;
    const first = panels[0].getBoundingClientRect();
    const second = panels[1].getBoundingClientRect();
    return second.top - first.bottom <= 1 && second.bottom < element.getBoundingClientRect().bottom - 20;
  })).toBeTruthy();
  const stagedHeader = sidebarStagedTree.locator('header');
  const stagedHeaderBox = await stagedHeader.boundingBox();
  if (!stagedHeaderBox) throw new Error('Expected collapsed staged header');
  await page.mouse.click(stagedHeaderBox.x + stagedHeaderBox.width * .7, stagedHeaderBox.y + stagedHeaderBox.height / 2);
  await expect(sidebarStagedTree.getByText('staged.ts', { exact: true })).toBeVisible();
  const unstagedHeader = sidebarUnstagedTree.locator('header');
  const unstagedHeaderBox = await unstagedHeader.boundingBox();
  if (!unstagedHeaderBox) throw new Error('Expected collapsed unstaged header');
  await page.mouse.click(unstagedHeaderBox.x + unstagedHeaderBox.width * .9, unstagedHeaderBox.y + unstagedHeaderBox.height / 2);
  await expect(sidebarUnstagedTree.getByText('local.ts', { exact: true })).toBeVisible();
  const sidebarResizer = sidebarSplit.getByRole('separator', { name: '调整暂存区和未暂存区高度' });
  const sidebarResizerBox = await sidebarResizer.boundingBox();
  if (!sidebarResizerBox) throw new Error('Expected local changes resizer');
  const sidebarStagedHeightBeforeResize = await sidebarStagedTree.evaluate(element => element.getBoundingClientRect().height);
  await page.mouse.move(sidebarResizerBox.x + sidebarResizerBox.width / 2, sidebarResizerBox.y + sidebarResizerBox.height / 2);
  await page.mouse.down();
  await page.mouse.move(sidebarResizerBox.x + sidebarResizerBox.width / 2, sidebarResizerBox.y + 50, { steps: 6 });
  await page.mouse.up();
  await expect.poll(() => sidebarStagedTree.evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThan(sidebarStagedHeightBeforeResize + 20);
  await expect(gitSidebar.getByRole('button', { name: '暂存', exact: true })).toHaveCount(0);
  await expect(gitSidebar.getByRole('button', { name: '撤销', exact: true })).toHaveCount(0);
  await expect(gitSidebar.getByRole('button', { name: '提交', exact: true })).toHaveCount(0);
  await sidebarStagedTree.getByText('staged.ts', { exact: true }).click();
  const workingDiffFileTrees = page.locator('.agent-git-working-file-trees');
  const reviewStagedTree = workingDiffFileTrees.getByRole('navigation', { name: '暂存区' });
  const reviewUnstagedTree = workingDiffFileTrees.getByRole('navigation', { name: '未暂存' });
  await expect(reviewStagedTree.getByText('staged.ts', { exact: true })).toBeVisible();
  await expect(reviewUnstagedTree.getByText('local.ts', { exact: true })).toBeVisible();
  await expect(reviewUnstagedTree.getByText('new.ts', { exact: true })).toBeVisible();
  const reviewStagedHeightBeforeCollapse = await reviewStagedTree.evaluate(element => element.getBoundingClientRect().height);
  await reviewStagedTree.getByRole('button', { name: '收起暂存区' }).click();
  await expect(reviewStagedTree.getByText('staged.ts', { exact: true })).toBeHidden();
  await expect.poll(() => reviewUnstagedTree.evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThan(reviewStagedHeightBeforeCollapse);
  await reviewStagedTree.getByRole('button', { name: '展开暂存区' }).click();
  await expect(workingDiffFileTrees.getByRole('separator', { name: '调整暂存区和未暂存区高度' })).toBeVisible();
  await reviewUnstagedTree.getByText('local.ts', { exact: true }).click();
  await expect(page.getByText('old value', { exact: true })).toBeVisible();
  await expect(page.getByText('new value', { exact: true })).toBeVisible();
  const filesTab = page.locator('button.agent-workspace-tab-select').filter({ hasText: '文件' });
  await expect(filesTab).toBeVisible();
  await filesTab.click();
  await expect(page.getByRole('tree', { name: '工作区目录树' })).toBeVisible();
  const fileTreeLayout = await page.locator('.agent-file-tree-pane').evaluate(pane => {
    const toolbar = pane.querySelector<HTMLElement>('.agent-file-tree-toolbar');
    const tree = pane.querySelector<HTMLElement>('.agent-file-tree');
    if (!toolbar || !tree) throw new Error('Expected file tree toolbar and scroll container');
    const paneBox = pane.getBoundingClientRect();
    const toolbarBox = toolbar.getBoundingClientRect();
    const treeBox = tree.getBoundingClientRect();
    return { paneBottom: paneBox.bottom, toolbarBottom: toolbarBox.bottom, treeTop: treeBox.top, treeBottom: treeBox.bottom };
  });
  expect(fileTreeLayout.treeTop).toBeGreaterThanOrEqual(fileTreeLayout.toolbarBottom - 1);
  expect(fileTreeLayout.treeBottom).toBeLessThanOrEqual(fileTreeLayout.paneBottom + 1);
  const fileTreeResizer = page.getByRole('separator', { name: '调整文件目录宽度' });
  const fileTreeResizerBox = await fileTreeResizer.boundingBox();
  if (!fileTreeResizerBox) throw new Error('Expected visible file tree resizer');
  await page.mouse.move(fileTreeResizerBox.x + fileTreeResizerBox.width / 2, fileTreeResizerBox.y + fileTreeResizerBox.height / 2);
  await page.mouse.down();
  await page.mouse.move(fileTreeResizerBox.x - 240, fileTreeResizerBox.y + fileTreeResizerBox.height / 2);
  await page.mouse.up();
  await expect(page.locator('.agent-workspace-files')).toHaveClass(/file-tree-collapsed/);
  await expect(page.locator('.agent-file-tree-pane')).toBeHidden();
  const collapsedFileTreeResizer = page.getByRole('separator', { name: '展开文件目录' });
  await expect(collapsedFileTreeResizer).toBeVisible();
  const collapsedFileTreeResizerBox = await collapsedFileTreeResizer.boundingBox();
  if (!collapsedFileTreeResizerBox) throw new Error('Expected collapsed file tree resizer');
  await page.mouse.move(collapsedFileTreeResizerBox.x + collapsedFileTreeResizerBox.width / 2, collapsedFileTreeResizerBox.y + collapsedFileTreeResizerBox.height / 2);
  await page.mouse.down();
  await page.mouse.move(collapsedFileTreeResizerBox.x + 20, collapsedFileTreeResizerBox.y + collapsedFileTreeResizerBox.height / 2);
  await page.mouse.up();
  await expect(page.locator('.agent-workspace-files')).toHaveClass(/file-tree-collapsed/);
  await collapsedFileTreeResizer.dblclick();
  await expect(page.locator('.agent-workspace-files')).not.toHaveClass(/file-tree-collapsed/);
  await expect(page.locator('.agent-file-tree-pane')).toBeVisible();
  const sourceDirectory = page.locator('.agent-file-tree-row').filter({ hasText: 'src' });
  await sourceDirectory.locator('.agent-file-tree-item.directory').click();
  await expect(page.getByText('config.ts', { exact: true })).toBeVisible();
  await expect(page.locator('.agent-workspace-git-sidebar')).toHaveCount(0);
  await page.getByLabel('新建文件').click();
  const createFileDialog = page.getByRole('alertdialog');
  await createFileDialog.getByRole('textbox', { name: '名称' }).fill('notes.md');
  await createFileDialog.getByRole('button', { name: '创建', exact: true }).click();
  await expect.poll(() => workspaceEntryCreates).toEqual([{
    parent_path: '/runtime/workspace/project', name: 'notes.md', kind: 'FILE',
  }]);
  await page.getByRole('tree', { name: '工作区目录树' }).getByRole('button', { name: 'README.md', exact: true }).click();
  await expect(page.getByText('workspace file preview', { exact: true })).toBeVisible();
  await page.getByText('test-branches.properties', { exact: true }).click();
  await expect(page.getByText('workspace file preview', { exact: true })).toBeVisible();
  expect(workspaceFilePreviewRequests.at(-1)).toBe('/runtime/workspace/project/test-branches.properties');
  await page.getByLabel('新增工作区工具').click();
  await page.getByRole('button', { name: '终端', exact: true }).click();
  await expect(page.locator('.agent-workspace-terminal')).toBeVisible();
  await expect.poll(() => Boolean(terminalSocket)).toBe(true);
  terminalSocket!.send(`${Array.from({ length: 80 }, (_, index) => `output-${index + 1}`).join('\r\n')}\r\n`);
  const viewport = page.locator('.agent-workspace-terminal .xterm-viewport');
  const terminalLayout = await page.getByLabel('Agent 工作区终端').evaluate(host => {
    const drawer = host.closest('.agent-workspace-drawer');
    const terminal = host.querySelector('.xterm');
    const screen = host.querySelector('.xterm-screen');
    if (!drawer || !terminal || !screen) throw new Error('Expected terminal drawer, root, and screen');
    const hostBox = host.getBoundingClientRect();
    const drawerBox = drawer.getBoundingClientRect();
    const appShellBox = drawer.closest('.agent-workbench-app-shell')?.getBoundingClientRect();
    const terminalBox = terminal.getBoundingClientRect();
    const screenBox = screen.getBoundingClientRect();
    const hostStyle = getComputedStyle(host);
    const terminalStyle = getComputedStyle(terminal);
    return {
      hostBottom: hostBox.bottom,
      drawerBottom: drawerBox.bottom,
      screenBottom: screenBox.bottom,
      hostRight: hostBox.right,
      drawerRight: drawerBox.right,
      appShellRight: appShellBox?.right,
      screenRight: screenBox.right,
      hostHeight: hostBox.height,
      drawerHeight: drawerBox.height,
      hostContentBottom: hostBox.bottom - parseFloat(hostStyle.paddingBottom),
      hostContentRight: hostBox.right - parseFloat(hostStyle.paddingRight),
      terminalPaddingLeft: parseFloat(terminalStyle.paddingLeft),
      terminalPaddingRight: parseFloat(terminalStyle.paddingRight),
      screenOffsetLeft: screenBox.left - terminalBox.left,
    };
  });
  expect(terminalLayout.hostBottom).toBeLessThanOrEqual(terminalLayout.drawerBottom + 1);
  expect(terminalLayout.appShellRight).toBeDefined();
  expect(terminalLayout.drawerRight).toBeCloseTo(terminalLayout.appShellRight!, 0);
  expect(terminalLayout.terminalPaddingLeft).toBe(0);
  expect(terminalLayout.terminalPaddingRight).toBe(0);
  expect(terminalLayout.screenOffsetLeft).toBeLessThanOrEqual(1);
  expect(terminalLayout.screenBottom).toBeLessThanOrEqual(terminalLayout.hostContentBottom + 1);
  expect(terminalLayout.hostHeight).toBeGreaterThan(terminalLayout.drawerHeight - 110);
  expect(terminalLayout.hostRight).toBeLessThanOrEqual(terminalLayout.drawerRight + 1);
  expect(terminalLayout.screenRight).toBeLessThanOrEqual(terminalLayout.hostContentRight + 1);
  await expect.poll(() => terminalResizes.length).toBeGreaterThan(0);
  const initialColumns = terminalResizes.at(-1)!.columns;
  const initialDrawerWidth = await page.locator('.agent-workspace-drawer').evaluate(drawer => drawer.getBoundingClientRect().width);
  const resizer = page.getByRole('separator', { name: '调整工作区工具宽度' });
  const resizerBox = await resizer.boundingBox();
  if (!resizerBox) throw new Error('Expected workspace drawer resizer');
  await page.mouse.move(resizerBox.x + resizerBox.width / 2, resizerBox.y + 80);
  await page.mouse.down();
  await expect(page.locator('body')).toHaveClass(/agent-workspace-resizing/);
  await expect(page.locator('.agent-workspace-drawer')).toHaveCSS('transition-property', 'none');
  await page.mouse.move(Math.max(2, resizerBox.x - 500), resizerBox.y + 80, { steps: 12 });
  await page.mouse.up();
  await expect(page.locator('body')).not.toHaveClass(/agent-workspace-resizing/);
  await expect.poll(() => page.locator('.agent-workspace-drawer').evaluate(drawer => drawer.getBoundingClientRect().width)).toBeGreaterThan(initialDrawerWidth + 150);
  await expect.poll(() => terminalResizes.at(-1)?.columns ?? 0).toBeGreaterThan(initialColumns);
  const expandedLayout = await page.getByLabel('Agent 工作区终端').evaluate(host => {
    const screen = host.querySelector('.xterm-screen');
    const viewport = host.querySelector('.xterm-viewport');
    if (!screen || !viewport) throw new Error('Expected terminal screen and viewport');
    const hostBox = host.getBoundingClientRect();
    const screenBox = screen.getBoundingClientRect();
    const viewportBox = viewport.getBoundingClientRect();
    const hostStyle = getComputedStyle(host);
    const contentRight = hostBox.right - parseFloat(hostStyle.paddingRight);
    return {
      screenRight: screenBox.right,
      viewportRight: viewportBox.right,
      contentRight,
      horizontalOverflow: host.scrollWidth - host.clientWidth,
    };
  });
  expect(expandedLayout.screenRight).toBeLessThanOrEqual(expandedLayout.contentRight + 1);
  expect(expandedLayout.viewportRight).toBeLessThanOrEqual(expandedLayout.contentRight + 1);
  expect(expandedLayout.horizontalOverflow).toBeLessThanOrEqual(1);
  await expect.poll(() => viewport.evaluate(node => node.scrollHeight - node.clientHeight - node.scrollTop < 3)).toBe(true);
  terminalSocket!.send('\u001b[?1000h\u001b[?1006h');
  await viewport.dispatchEvent('wheel', { deltaY: -120, deltaMode: 0 });
  await expect.poll(() => terminalInputs.some(data => data.startsWith('\u001b[<64;') && data.endsWith('M'))).toBe(true);
  expect(terminalInputs.some(data => data.includes('\u001b[A') || data.includes('\u001b[B'))).toBe(false);
  const mouseInputsBeforeSelection = terminalInputs.length;
  const terminalScreen = page.locator('.agent-workspace-terminal .xterm-screen');
  const screenBox = await terminalScreen.boundingBox();
  if (!screenBox) throw new Error('Expected terminal screen');
  await page.mouse.move(screenBox.x + 18, screenBox.y + 26);
  await page.mouse.down();
  await page.mouse.move(screenBox.x + 92, screenBox.y + 26, { steps: 5 });
  await page.mouse.up();
  expect(terminalInputs.slice(mouseInputsBeforeSelection).some(data => data.startsWith('\u001b[<'))).toBe(false);
  const copiedTerminalSelection = await terminalScreen.evaluate(screen => {
    const terminal = screen.closest('.xterm');
    if (!terminal) throw new Error('Expected xterm root');
    const event = new ClipboardEvent('copy', { bubbles: true, cancelable: true, clipboardData: new DataTransfer() });
    terminal.dispatchEvent(event);
    return { copied: event.clipboardData?.getData('text/plain'), prevented: event.defaultPrevented };
  });
  expect(copiedTerminalSelection.copied).toMatch(/put-\d+/);
  expect(copiedTerminalSelection.prevented).toBe(true);
  await page.mouse.click(screenBox.x + 92, screenBox.y + 26, { button: 'right' });
  const terminalContextMenu = page.getByRole('menu', { name: '终端操作菜单' });
  await expect(terminalContextMenu).toBeVisible();
  await page.mouse.move(screenBox.x + 120, screenBox.y + 54);
  await expect(terminalContextMenu).toBeVisible();
  await terminalContextMenu.getByRole('menuitem', { name: '复制当前行' }).click();
  await expect(terminalContextMenu).toBeHidden();
  await expect(page.locator('.agent-context-progress.token')).toContainText('Token待模型更新');
  await expect(page.locator('.agent-context-progress.token')).toHaveAttribute('title', /不会将缺失数据展示为 0/);
  await expect(page.locator('.agent-context-progress.activity')).toHaveCount(1);
  await expect(page.locator('.agent-context-progress.activity')).toContainText('事件待 Runtime 更新');
  await expect(page.getByText('上下文用量正在从 OpenHands 读取')).toHaveCount(0);
  contextAvailable = true;
  await page.reload();
  await expect(page.locator('.agent-context-progress.token')).toContainText('Token6,380 / 512,000');
  await expect(page.locator('.agent-context-progress.token')).toHaveAttribute('title', /OpenHands 当前 View 6,380 \/ 上下文窗口 512,000.*达到 80%（409,600 Token）时自动压缩/);
  await expect(page.locator('.agent-workspace-overview').getByText('累计 12,716 Token', { exact: true })).toBeVisible();
  await expect(page.locator('.agent-context-progress.activity')).toContainText('事件42 / 10,000');
  await expect(page.locator('.agent-context-progress.activity')).toHaveAttribute('title', /OpenHands 当前活动 View 事件 42 \/ 自动压缩阈值 10,000/);
  contextAvailable = false;
  await page.reload();
  await expect(page.locator('.agent-context-progress.token')).toContainText('Token6,380 / 512,000');
  await expect(page.locator('.agent-context-progress.activity')).toContainText('事件42 / 10,000');
  contextAvailable = true;
  const tokenProgress = page.locator('.agent-context-progress.token');
  const eventProgress = page.locator('.agent-context-progress.activity');
  await tokenProgress.evaluate(element => { (element as HTMLElement).dataset.stabilityMarker = 'token-progress'; });
  await eventProgress.evaluate(element => { (element as HTMLElement).dataset.stabilityMarker = 'event-progress'; });
  const contextRequestsBeforeTransientGap = contextRequests;
  contextMetricsTemporarilyUnavailable = true;
  agentStream!.send(JSON.stringify({ type: 'stream_closed', item_id: 'context-reconciliation' }));
  await expect.poll(() => contextRequests).toBeGreaterThan(contextRequestsBeforeTransientGap);
  await expect(tokenProgress).toHaveAttribute('data-stability-marker', 'token-progress');
  await expect(tokenProgress).toContainText('Token6,380 / 512,000');
  await expect(eventProgress).toHaveAttribute('data-stability-marker', 'event-progress');
  await expect(eventProgress).toContainText('事件42 / 10,000');
  contextMetricsTemporarilyUnavailable = false;
  const composerAfterReload = page.getByLabel('发送 Agent 消息');
  const messagesBeforeCondensation = sentMessages;
  await composerAfterReload.fill('/');
  const commandMenu = page.getByRole('listbox', { name: '选择 OpenHands 原生能力、命令或 MCP' });
  await expect(commandMenu.getByText('OpenHands 原生能力', { exact: true })).toBeVisible();
  await commandMenu.getByRole('option', { name: /压缩上下文/ }).click();
  await expect.poll(() => manualCondensations).toBe(1);
  await expect(composerAfterReload).toHaveValue('');
  expect(sentMessages).toBe(messagesBeforeCondensation);
  await expect(page.getByRole('status', { name: '正在压缩上下文' })).toBeVisible();
  await expect(composerAfterReload).toBeEditable();
  await composerAfterReload.fill('压缩完成后再发送');
  await composerAfterReload.press('Enter');
  await expect(page.getByRole('region', { name: '消息投递队列' })).toContainText('压缩完成后再发送');
  expect(sentMessages).toBe(messagesBeforeCondensation);
  // A generic native error may be part of the event history, but it cannot
  // complete a manually requested native condensation. Only the formal
  // Condensation event below may release the pending composer state.
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: {
      id: 'manual-condensation-unrelated-error',
      event_type: 'ERROR',
      payload: {
        source: 'environment',
        parent_id: 'manual-condensation-request',
        classification: { kind: 'condensation' },
        timestamp: '2026-08-26T10:05:11Z',
      },
    },
  }));
  await expect(page.getByRole('status', { name: '正在压缩上下文' })).toBeVisible();
  manualCondensationCompleted = true;
  await expect(page.getByRole('status', { name: '压缩完成' })).toBeVisible();
  await expect(page.getByText('/condense', { exact: true })).toHaveCount(0);
  const completedTurn = page.locator('.conversation-turn').filter({ hasText: '工作区已就绪。' });
  const completedProcess = completedTurn.locator('details.conversation-process-summary');
  const completedProcessSummary = completedProcess;
  const time = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false });
  const todayTime = time.format(new Date(todayTimestamp(10)));
  const lastWeekTime = time.format(new Date(lastWeekTimestamp(10)));
  const thisWeekTime = time.format(new Date(thisWeekTimestamp(thisWeekDayOffset, 10)));
  const date = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: 'numeric', day: 'numeric' }).format(new Date(lastWeekTimestamp(10))).replaceAll('/', '年').replace(/年(\d+)$/, '月$1日');
  const weekday = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', weekday: 'long' }).format(new Date(thisWeekTimestamp(thisWeekDayOffset, 10)));
  await expect(completedTurn.locator('.conversation-message-meta time')).toHaveText([todayTime, /^\d+年\d+月\d+日 \d{2}:\d{2}$/]);
  await expect(page.locator('[data-user-event-id="last-week-user"] .conversation-message-meta time')).toHaveText(`${date} ${lastWeekTime}`);
  await expect(page.locator('[data-user-event-id="this-week-user"] .conversation-message-meta time')).toHaveText(`${weekday} ${thisWeekTime}`);
  const userMessage = completedTurn.locator('.conversation-message.user');
  const userMessageTime = userMessage.locator('.conversation-message-meta time');
  const userMessageActions = userMessage.locator('.conversation-message-actions');
  const messageBox = await userMessage.boundingBox();
  const restingTimeBox = await userMessageTime.boundingBox();
  expect(messageBox).not.toBeNull();
  expect(restingTimeBox).not.toBeNull();
  expect(Math.abs(restingTimeBox!.x + restingTimeBox!.width - messageBox!.x - messageBox!.width)).toBeLessThan(2);
  await expect(userMessageActions).toHaveCSS('opacity', '0');
  await userMessage.hover();
  await expect(userMessageActions).toHaveCSS('opacity', '1');
  await expect(userMessageActions).toHaveCSS('max-width', '23px');
  const revealedTimeBox = await userMessageTime.boundingBox();
  const revealedActionsBox = await userMessageActions.boundingBox();
  expect(revealedTimeBox).not.toBeNull();
  expect(revealedActionsBox).not.toBeNull();
  expect(revealedTimeBox!.x).toBeLessThan(restingTimeBox!.x - 20);
  expect(Math.abs(revealedActionsBox!.x + revealedActionsBox!.width - messageBox!.x - messageBox!.width)).toBeLessThan(2);
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  await completedTurn.getByRole('button', { name: '复制消息' }).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('检查工作目录');
  const crossedUserSelection = await completedTurn.evaluate(turn => {
    const user = turn.querySelector<HTMLElement>('.conversation-message.user .conversation-message-content');
    const reply = turn.querySelector<HTMLElement>('.conversation-message.assistant');
    if (!user || !reply || !user.firstChild) throw new Error('Expected completed turn content');
    const selection = window.getSelection();
    const range = document.createRange();
    range.setStart(user.firstChild, 0);
    range.setEnd(reply, reply.childNodes.length);
    selection?.removeAllRanges();
    selection?.addRange(range);
    const event = new ClipboardEvent('copy', { bubbles: true, cancelable: true, clipboardData: new DataTransfer() });
    document.dispatchEvent(event);
    return { copied: event.clipboardData?.getData('text/plain'), prevented: event.defaultPrevented };
  });
  expect(crossedUserSelection).toEqual({ copied: '检查工作目录', prevented: true });
  const assistantSelection = await completedTurn.evaluate(turn => {
    const reply = turn.querySelector<HTMLElement>('.conversation-message.assistant');
    if (!reply) throw new Error('Expected assistant reply');
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(reply);
    selection?.removeAllRanges();
    selection?.addRange(range);
    const event = new ClipboardEvent('copy', { bubbles: true, cancelable: true, clipboardData: new DataTransfer() });
    document.dispatchEvent(event);
    return event.defaultPrevented;
  });
  expect(assistantSelection).toBe(false);
  await expect(completedProcess).toHaveJSProperty('open', false);
  await expect(completedProcessSummary.getByText('耗时 2分钟19秒')).toBeVisible();
  await expect(completedProcess.locator('.conversation-activity-list')).toBeHidden();
  await expect.poll(() => completedTurn.evaluate(turn => {
    const reply = turn.querySelector('.conversation-message.assistant');
    const summary = turn.querySelector('details.conversation-process-summary');
    return Boolean(reply && summary && (summary.compareDocumentPosition(reply) & Node.DOCUMENT_POSITION_FOLLOWING));
  })).toBe(true);
  await completedProcessSummary.locator(':scope > summary').click();
  await expect(completedProcessSummary).toHaveJSProperty('open', true);
  await expect(completedProcess.locator('.conversation-activity-list')).toBeVisible();
  await expect(completedProcess).toHaveJSProperty('nodeName', 'DETAILS');
  await expect(completedProcess.locator(':scope > summary')).toHaveCount(1);
  const firstProgressGroup = completedProcess.locator('[data-progress-event-id="progress-note"]');
  const nextProgressGroup = completedProcess.locator('[data-progress-event-id="progress-note-next"]');
  await expect(firstProgressGroup).toContainText('我先确认当前工作目录，再根据现有结构判断后续改动范围。');
  await expect(firstProgressGroup.locator(':scope > summary')).toHaveCount(0);
  await expect(firstProgressGroup.getByText('已运行 pwd')).toBeVisible();
  await expect(firstProgressGroup.getByText('已编辑 工作区/src/config.ts')).toBeVisible();
  await expect(firstProgressGroup.getByText('已读取 工作区/src/Main.java')).toHaveCount(0);
  await expect(completedProcess.getByText('已校正索引和主机前缀，正直接提取快照原文。', { exact: true })).toHaveCount(1);
  await expect(nextProgressGroup).toContainText('接下来检查不同类型的文件。');
  await expect(nextProgressGroup.locator(':scope > summary')).toHaveCount(0);
  await expect(nextProgressGroup.getByText('已读取 工作区/src/Main.java · 第 12–36 行')).toBeVisible();
  await expect(nextProgressGroup.getByText('已读取 工作区/config/application.properties')).toBeVisible();
  const javaFileDetail = nextProgressGroup.locator('.conversation-tool-detail[data-file-operation="read"][data-file-kind="code"]');
  await javaFileDetail.locator(':scope > summary').click();
  const sourceLocation = javaFileDetail.getByRole('button', { name: 'Main.java:12-36' });
  await expect(sourceLocation).toBeVisible();
  await sourceLocation.click();
  await expect(page.locator('.agent-workspace-drawer')).toHaveClass(/tools-open/);
  await expect(page.getByText('line-12', { exact: true })).toBeVisible();
  await expect(page.locator('.agent-file-line-highlight')).toHaveCSS('--source-line', '12');
  expect(workspaceFilePreviewRequests.at(-1)).toBe('/runtime/workspace/project/src/Main.java');
  await expect.poll(() => workspaceDirectoryRequests.slice(-2)).toEqual([
    '/runtime/workspace/project',
    '/runtime/workspace/project/src',
  ]);
  await expect(page.locator('.agent-file-line-highlight')).toHaveCount(0, { timeout: 3_000 });
  await page.getByRole('button', { name: '隐藏工作区工具' }).click();
  await expect(nextProgressGroup.getByText('已创建 工作区/README.md')).toBeVisible();
  await expect(nextProgressGroup.locator('.tool-skill')).toHaveCount(0);
  await expect(nextProgressGroup.getByText('子智能体 reviewer · 检查子任务边界')).toHaveCount(0);
  await expect(completedTurn).toHaveJSProperty('nodeName', 'SECTION');
  await expect(completedTurn.locator('.conversation-activity-group-source')).toHaveCount(0);
  await expect.poll(() => completedTurn.evaluate(turn => {
    const process = turn.querySelector('details.conversation-process-summary');
    const reply = turn.querySelector('.conversation-message.assistant');
    return Boolean(process && reply && process.contains(process.querySelector('.conversation-activity-list')) && (process.compareDocumentPosition(reply) & Node.DOCUMENT_POSITION_FOLLOWING));
  })).toBe(true);
  await expect(page.getByText('工作区已就绪。')).toHaveCount(1);
  const replyChanges = completedTurn.getByRole('button', { name: '已编辑 3 个文件' });
  await expect(replyChanges).toBeVisible();
  await expect(page.getByRole('button', { name: '已编辑 3 个文件' })).toHaveCount(1);
  await expect(completedTurn.getByText('config.ts', { exact: true })).toBeVisible();
  await expect(completedTurn.getByText('root-owned.ts', { exact: true })).toBeVisible();
  await expect(completedTurn.getByText('generated.ts', { exact: true })).toBeVisible();
  await expect(completedTurn.getByText('已确认', { exact: true })).toBeVisible();
  await expect(completedTurn.getByText('unchanged.ts', { exact: true })).toHaveCount(0);
  await expect(completedTurn.getByText('failed.ts', { exact: true })).toHaveCount(0);
  await expect(replyChanges).toContainText('+2');
  await expect(replyChanges).toContainText('-2');
  const reportLink = page.getByRole('link', { name: '期权异动接口批量查询代码审查报告.md' });
  await expect(reportLink).toBeVisible();
  const urlBeforeReportPreview = page.url();
  await reportLink.click();
  await expect(page).toHaveURL(urlBeforeReportPreview);
  await expect(page.getByText('workspace file preview', { exact: true })).toBeVisible();
  await expect(page.getByText('期权异动接口批量查询代码审查报告.md', { exact: true })).toBeVisible();
  expect(workspaceFilePreviewRequests.at(-1)).toBe('/runtime/workspace/project/期权异动接口批量查询代码审查报告.md');
  const terminalDetail = completedProcess.locator('.conversation-tool-detail').first();
  await expect(terminalDetail).toHaveCount(1);
  await expect(terminalDetail.locator(':scope > summary')).toHaveAccessibleName('查看执行详情：已运行 pwd');
  await expect(terminalDetail.locator(':scope > summary')).toContainText('已运行 pwd');
  await expect(terminalDetail.locator(':scope > summary')).not.toContainText('终端 · 已完成');
  await expect(terminalDetail).toHaveJSProperty('open', false);
  await terminalDetail.locator(':scope > summary').click();
  await expect(terminalDetail.getByText('$ pwd', { exact: true })).toBeVisible();
  await expect(terminalDetail.getByText('/workspace', { exact: true })).toBeVisible();
  await expect(terminalDetail.getByText('退出码 0', { exact: true })).toBeVisible();
  const fileDetail = completedProcess.locator('.conversation-tool-detail').nth(1);
  await expect(fileDetail).toHaveCount(1);
  await expect(fileDetail.locator(':scope > summary')).toHaveAccessibleName('查看执行详情：已编辑 工作区/src/config.ts');
  await expect(fileDetail.locator(':scope > summary')).toContainText('已编辑 工作区/src/config.ts');
  await expect(fileDetail.locator(':scope > summary')).not.toContainText('文件编辑器 · 已完成');
  await expect(fileDetail).toHaveJSProperty('open', false);
  await fileDetail.locator(':scope > summary').click();
  await expect(fileDetail.getByText('const mode = "old"', { exact: true })).toBeVisible();
  await expect(fileDetail.getByText('const mode = "new"', { exact: true })).toBeVisible();
  await expect(fileDetail.getByText('The file was edited successfully.', { exact: true })).toBeVisible();
  await replyChanges.click();
  await expect(page.getByRole('button', { name: '上一处改动' })).toBeVisible();
  await expect(page.getByRole('button', { name: '下一处改动' })).toBeVisible();
  expect(await page.locator('.agent-changes-diff .agent-diff-line').filter({ hasText: 'const mode = "new"' }).first().evaluate(element => element.tagName)).toBe('DIV');
  await page.getByText('generated.ts', { exact: true }).last().click();
  await expect(page.getByText('未捕获行级差异', { exact: true })).toBeVisible();
  await expect(page.getByText('该文件由已成功的终端命令明确指定；为避免猜测，未根据工作区状态补全内容。', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '查看源文件' })).toBeVisible();
  await page.getByRole('button', { name: '查看源文件' }).click();
  await expect(page.getByText('workspace file preview', { exact: true })).toBeVisible();
  await expect(page.getByText('config.ts', { exact: true })).toBeVisible();
  await expect.poll(() => workspaceDirectoryRequests.slice(-2)).toEqual([
    '/runtime/workspace/project',
    '/runtime/workspace/project/src',
  ]);
  expect(workspaceFilePreviewRequests.at(-1)).toBe('/runtime/workspace/project/src/config.ts');
  await expect(completedProcess.locator('.conversation-activity-row.tool')).toHaveCount(10);
  const fileDetails = completedProcess.locator('.conversation-tool-detail[data-tool-kind="file"]');
  await expect(fileDetails).toHaveCount(4);
  await expect(fileDetails.nth(0)).toHaveAttribute('data-file-operation', 'edit');
  await expect(fileDetails.nth(0)).toHaveAttribute('data-file-kind', 'code');
  await expect(fileDetails.nth(0).locator(':scope > summary > svg.lucide-file-pen-line')).toBeVisible();
  await expect(fileDetails.nth(1)).toHaveAttribute('data-file-operation', 'read');
  await expect(fileDetails.nth(1)).toHaveAttribute('data-file-kind', 'code');
  await expect(fileDetails.nth(1).locator(':scope > summary > svg.lucide-file-code-2')).toBeVisible();
  await expect(fileDetails.nth(2)).toHaveAttribute('data-file-operation', 'read');
  await expect(fileDetails.nth(2)).toHaveAttribute('data-file-kind', 'config');
  await expect(fileDetails.nth(2).locator(':scope > summary > svg.lucide-file-cog')).toBeVisible();
  await expect(fileDetails.nth(3)).toHaveAttribute('data-file-operation', 'create');
  await expect(fileDetails.nth(3)).toHaveAttribute('data-file-kind', 'markdown');
  await expect(fileDetails.nth(3).locator(':scope > summary > svg.lucide-file-plus-2')).toBeVisible();
  const mcpDetail = completedProcess.locator('.conversation-tool-detail[data-tool-kind="mcp"]');
  await expect(mcpDetail).toHaveCount(1);
  await expect(mcpDetail.locator(':scope > summary .conversation-tool-kind')).toHaveCount(0);
  // The MCP icon and the server name are one unit (market-data comes from market-data.get-kline).
  const mcpBadge = mcpDetail.locator(':scope > summary > .conversation-mcp-badge');
  await expect(mcpBadge.locator('svg.lucide-plug-zap')).toBeVisible();
  await expect(mcpBadge).toContainText('market-data');
  await expect(completedProcess.locator('.conversation-activity-row.thought.tool-thought.tool-mcp')).toContainText('我先通过行情 MCP 获取日线数据。');
  await mcpDetail.locator(':scope > summary').click();
  await expect(mcpDetail.getByText('事件类型', { exact: true })).toBeVisible();
  await expect(mcpDetail.getByText('MCPToolAction', { exact: true })).toBeVisible();
  await expect(mcpDetail.getByText('工具名', { exact: true })).toBeVisible();
  await expect(mcpDetail.getByText('market-data.get-kline', { exact: true })).toBeVisible();
  const genericToolDetail = completedProcess.locator('.conversation-tool-detail[data-tool-kind="generic"]');
  await expect(genericToolDetail).toHaveCount(1);
  await expect(genericToolDetail.locator(':scope > summary .conversation-tool-kind')).toHaveCount(0);
  await genericToolDetail.locator(':scope > summary').click();
  await expect(genericToolDetail.getByText('CodeSearchAction', { exact: true })).toBeVisible();
  await expect(genericToolDetail.getByText('code_search', { exact: true })).toBeVisible();
  const skillLoad = completedProcess.getByLabel('加载 Skill：collect-app-exception-logs');
  await expect(skillLoad).toHaveClass(/conversation-activity-row/);
  await expect(skillLoad).not.toHaveClass(/conversation-native-card/);
  await expect(skillLoad.locator(':scope > svg.lucide-book-open')).toBeVisible();
  await expect(skillLoad).toContainText('加载 Skill collect-app-exception-logs');
  await expect(skillLoad).toContainText('已加载');
  await expect(skillLoad).not.toContainText('Skill instructions should not render as a generic tool result.');
  await expect(completedProcess.getByText('Think · 已完成', { exact: true })).toHaveCount(0);
  await expect(completedProcess.getByRole('button', { name: '查看执行详情：运行失败 false' })).toBeVisible();
  await expect(completedProcess.getByText('子智能体 reviewer · 检查子任务边界')).toBeVisible();
  await page.getByRole('button', { name: '1 个任务' }).click();
  const subagentRecord = page.getByLabel('reviewer 任务详情');
  await expect(subagentRecord.getByText('模型请求策略')).toBeVisible();
  await expect(subagentRecord.getByText('单次最长 120 秒；失败最多重试 3 次')).toBeVisible();
  await expect(subagentRecord.getByText('子任务墙钟耗时')).toBeVisible();
  const messageRuler = page.getByRole('navigation', { name: '用户消息导航' });
  await expect(messageRuler).toBeVisible();
  await expect(page.locator('.message-position-navigator, .message-position-preview')).toHaveCount(0);
  const messageTicks = messageRuler.getByRole('button');
  await expect(messageTicks).toHaveCount(4);
  await expect.poll(() => messageTicks.evaluateAll(buttons => {
    const ruler = buttons[0]?.parentElement?.getBoundingClientRect();
    const centers = buttons.map(button => {
      const bounds = button.getBoundingClientRect();
      return bounds.top + bounds.height / 2;
    });
    return {
      centerOffset: ruler ? (centers[0] + centers.at(-1)!) / 2 - (ruler.top + ruler.height / 2) : Number.NaN,
      gaps: centers.slice(1).map((center, index) => center - centers[index]),
    };
  })).toEqual({ centerOffset: 0, gaps: [15, 15, 15] });
  await messageRuler.evaluate(ruler => {
    ruler.style.top = '0';
    ruler.style.bottom = 'auto';
    ruler.style.height = '36px';
  });
  await expect.poll(() => messageRuler.evaluate(ruler => {
    const buttons = Array.from(ruler.querySelectorAll<HTMLElement>('button'));
    const centers = buttons.map(button => {
      const bounds = button.getBoundingClientRect();
      return bounds.top + bounds.height / 2;
    });
    return {
      gaps: centers.slice(1).map((center, index) => center - centers[index]),
      isScrollable: ruler.scrollHeight > ruler.clientHeight,
      isAtLatest: Math.abs(ruler.scrollHeight - ruler.clientHeight - ruler.scrollTop) <= 1,
      scrollbarWidth: getComputedStyle(ruler).scrollbarWidth,
    };
  })).toEqual({ gaps: [8, 8, 8], isScrollable: true, isAtLatest: true, scrollbarWidth: 'none' });
  const conversationScrollTop = await page.locator('.conversation-surface').evaluate(surface => surface.scrollTop);
  await messageRuler.hover();
  await page.mouse.wheel(0, -12);
  await expect.poll(() => messageRuler.evaluate(ruler => ruler.scrollTop)).toBe(0);
  await expect(page.locator('.conversation-surface')).toHaveJSProperty('scrollTop', conversationScrollTop);
  await messageRuler.evaluate(ruler => {
    ruler.style.removeProperty('top');
    ruler.style.removeProperty('bottom');
    ruler.style.removeProperty('height');
  });
  const firstMessageTick = messageRuler.getByRole('button', { name: '定位到用户消息：检查工作目录' });
  const messageRulerBox = await messageRuler.boundingBox();
  expect(messageRulerBox).not.toBeNull();
  await page.mouse.click(messageRulerBox!.x + messageRulerBox!.width / 2, messageRulerBox!.y + 2);
  await expect.poll(() => page.locator('[data-user-event-id="user-request"]').evaluate(message => {
    const surface = message.closest('.conversation-surface');
    if (!surface) throw new Error('Expected conversation surface');
    return message.getBoundingClientRect().top - surface.getBoundingClientRect().top;
  })).toBeLessThan(80);
  await firstMessageTick.hover();
  await expect(page.locator('#conversation-message-preview')).toContainText('检查工作目录');
  await expect(firstMessageTick.locator('.conversation-message-index-tick')).toHaveCSS('width', '15px');
  await firstMessageTick.click();
  await expect.poll(() => page.locator('[data-user-event-id="user-request"]').evaluate(message => {
    const surface = message.closest('.conversation-surface');
    if (!surface) throw new Error('Expected conversation surface');
    return message.getBoundingClientRect().top - surface.getBoundingClientRect().top;
  })).toBeGreaterThanOrEqual(-1);
  await expect.poll(() => page.locator('[data-user-event-id="user-request"]').evaluate(message => {
    const surface = message.closest('.conversation-surface');
    if (!surface) throw new Error('Expected conversation surface');
    return message.getBoundingClientRect().top - surface.getBoundingClientRect().top;
  })).toBeLessThan(80);
  const thirdMessageTick = messageTicks.nth(2);
  const firstTickBox = await firstMessageTick.boundingBox();
  const thirdTickBox = await thirdMessageTick.boundingBox();
  expect(firstTickBox).not.toBeNull();
  expect(thirdTickBox).not.toBeNull();
  await page.mouse.move(firstTickBox!.x + firstTickBox!.width / 2, firstTickBox!.y + firstTickBox!.height / 2);
  await page.mouse.down();
  await page.mouse.move(thirdTickBox!.x + thirdTickBox!.width / 2, thirdTickBox!.y + thirdTickBox!.height / 2);
  await expect.poll(() => page.locator('[data-user-event-id]').nth(2).evaluate(message => {
    const surface = message.closest('.conversation-surface');
    if (!surface) throw new Error('Expected conversation surface');
    return message.getBoundingClientRect().top - surface.getBoundingClientRect().top;
  })).toBeLessThan(80);
  await page.mouse.up();
  await messageRuler.evaluate(ruler => {
    ruler.style.top = '0';
    ruler.style.bottom = 'auto';
    ruler.style.height = '36px';
    ruler.scrollTop = 0;
  });
  const rulerBox = await messageRuler.boundingBox();
  const visibleFirstTickBox = await firstMessageTick.boundingBox();
  expect(rulerBox).not.toBeNull();
  expect(visibleFirstTickBox).not.toBeNull();
  await page.mouse.move(visibleFirstTickBox!.x + visibleFirstTickBox!.width / 2, visibleFirstTickBox!.y + visibleFirstTickBox!.height / 2);
  await page.mouse.down();
  await page.mouse.move(rulerBox!.x + rulerBox!.width / 2, rulerBox!.y + rulerBox!.height - 2);
  await expect.poll(() => messageRuler.evaluate(ruler => ruler.scrollTop)).toBeGreaterThan(0);
  await page.mouse.up();
  await messageRuler.evaluate(ruler => {
    ruler.style.removeProperty('top');
    ruler.style.removeProperty('bottom');
    ruler.style.removeProperty('height');
  });
  const lastMessageTick = messageRuler.getByRole('button').last();
  await lastMessageTick.click();
  await expect.poll(() => page.locator('[data-user-event-id]').last().evaluate(message => {
    const surface = message.closest('.conversation-surface');
    if (!surface) throw new Error('Expected conversation surface');
    return message.getBoundingClientRect().top - surface.getBoundingClientRect().top;
  })).toBeLessThan(80);
  await page.getByRole('button', { name: '跳转到最新回复' }).click();
  await expect(firstMessageTick).not.toHaveAttribute('aria-current', 'location');
  const directTurn = page.locator('.conversation-turn').filter({ hasText: '直接回复完成。' });
  const inputLink = directTurn.getByRole('link', { name: 'https://input.example.test/brief' });
  await expect(inputLink).toHaveAttribute('href', 'https://input.example.test/brief');
  await expect(inputLink).toHaveAttribute('target', '_blank');
  await expect(inputLink).toHaveAttribute('rel', 'noopener noreferrer');
  const outputLink = directTurn.getByRole('link', { name: 'www.output.example.test/result' });
  await expect(outputLink).toHaveAttribute('href', 'http://www.output.example.test/result');
  await expect(outputLink).toHaveAttribute('target', '_blank');
  await expect(outputLink).toHaveAttribute('rel', 'noopener noreferrer');
  const sources = page.locator('.agent-workspace-source-list');
  await expect(sources).toContainText('需求截图.png');
  await expect(sources.getByRole('link', { name: 'input.example.test/brief' })).toHaveCount(0);
  await expect(sources.getByRole('link', { name: 'output.example.test/result' })).toHaveCount(0);
  await expect(sources.locator('button b')).toHaveText(['最早来源.png', '需求截图.png']);
  await expect(page.getByRole('button', { name: '查看全部', exact: true })).toBeVisible();
  await expect.poll(() => page.locator('.agent-workspace-summary').evaluate(card => {
    const lastSource = card.querySelector<HTMLElement>('.agent-workspace-source-list > button:last-child');
    if (!lastSource) throw new Error('Expected the last source row');
    return card.getBoundingClientRect().bottom - lastSource.getBoundingClientRect().bottom;
  })).toBeGreaterThanOrEqual(8);
  await expect(directTurn.locator('.conversation-activity-group.summary-only').getByText('耗时 2秒')).toBeVisible();
  await expect(directTurn.locator('.conversation-activity-list')).toHaveCount(0);
  const finishTurn = page.locator('.conversation-turn').filter({ hasText: '任务跟踪已完成。' });
  await expect(finishTurn.locator('.conversation-message.assistant')).toHaveCount(1);
  await expect(finishTurn.getByText('耗时 3秒')).toBeVisible();
  const trackerCard = finishTurn.getByLabel('任务列表：任务列表已更新');
  await expect(trackerCard).not.toHaveAttribute('open', '');
  await expect(trackerCard).toHaveClass(/conversation-tool-detail/);
  await expect(trackerCard).not.toHaveClass(/conversation-native-card/);
  await expect(trackerCard.locator(':scope > summary > svg.lucide-clipboard-list')).toBeVisible();
  await expect(trackerCard.locator(':scope > summary > svg.lucide-chevron-right')).toBeVisible();
  const trackerSummary = trackerCard.locator(':scope > summary');
  await expect(trackerSummary).toContainText('已更新 · 2 / 3 已完成');
  await trackerSummary.hover();
  await expect(trackerSummary.locator('b')).toHaveCSS('color', 'rgb(57, 71, 62)');
  await expect(trackerSummary.locator('small')).toHaveCSS('color', 'rgb(57, 71, 62)');
  await expect(trackerCard.getByText('检查构建', { exact: true })).toHaveCount(0);
  await trackerSummary.click();
  await expect(trackerCard).toHaveAttribute('open', '');
  await expect(trackerCard).toContainText('任务清单');
  await expect(trackerCard.getByText('检查构建', { exact: true })).toBeVisible();
  await expect(trackerCard.getByText('等待构建完成后核对结果。')).toHaveCount(0);
  await trackerCard.getByText('检查构建', { exact: true }).click();
  await expect(trackerCard.getByText('等待构建完成后核对结果。')).toBeVisible();
  await expect(finishTurn.getByText('我先把执行步骤整理成任务列表。')).toBeVisible();
  await expect(finishTurn.getByText('任务跟踪已完成。')).toHaveCount(1);
  const failureTurn = page.locator('.conversation-turn').filter({ hasText: '触发失败' });
  const failureDetail = failureTurn.locator('.conversation-model-retry.final');
  await expect(failureDetail).not.toHaveAttribute('open', '');
  await expect(failureDetail.locator('summary')).toHaveText('模型服务暂不可用');
  await expect(failureTurn).not.toContainText('模型服务返回了暂时不可用的响应。');
  await expect(failureTurn).not.toContainText('upstream connection refused');
  await failureDetail.locator('summary').click();
  await expect(failureDetail).toHaveAttribute('open', '');
  await expect(failureDetail).toContainText('模型服务返回了暂时不可用的响应。');
  await expect(failureDetail.getByLabel('原始错误详情')).toHaveText('upstream connection refused');
  const incompleteResponseTurn = page.locator('.conversation-turn').filter({ hasText: '触发不完整流响应' });
  const incompleteResponseDetail = incompleteResponseTurn.locator('.conversation-model-retry.final');
  await expect(incompleteResponseDetail).not.toHaveAttribute('open', '');
  await expect(incompleteResponseDetail.locator('summary')).toHaveText('模型返回不完整响应');
  await expect(incompleteResponseTurn).not.toContainText('没有发送可确认完成的响应');
  await incompleteResponseDetail.locator('summary').click();
  await expect(incompleteResponseDetail).toContainText('模型没有返回完整的可用响应。');
  await expect(incompleteResponseDetail).not.toContainText('网络连接异常');
  await expect(failureTurn.locator('.conversation-turn-status')).toHaveCount(0);
  await expect(failureTurn.locator('.conversation-activity-group').getByText('耗时 3秒')).toBeVisible();
  await expect(failureTurn.locator('.conversation-message.assistant')).toHaveCount(0);
  await expect.poll(() => failureTurn.evaluate(turn => {
    const process = turn.querySelector('.conversation-activity-group');
    const failure = turn.querySelector('.conversation-failure');
    return Boolean(process && failure && (process.compareDocumentPosition(failure) & Node.DOCUMENT_POSITION_FOLLOWING));
  })).toBe(true);
  await page.getByRole('button', { name: '从此处分叉会话' }).last().click();
  const forkDialog = page.getByRole('alertdialog', { name: '从此处分叉会话？' });
  await expect(forkDialog).toContainText('根工作区');
  expect(forkRequests).toBe(0);
  await forkDialog.getByRole('button', { name: '取消' }).click();
  expect(forkRequests).toBe(0);
  await page.getByRole('button', { name: '从此处分叉会话' }).last().click();
  await page.getByRole('alertdialog', { name: '从此处分叉会话？' }).getByRole('button', { name: '创建分叉会话' }).click();
  await expect.poll(() => forkRequests).toBe(1);
  await expect(page).toHaveURL(/\/agent\/conversations\/agent-conversation-fork-1$/);
  await expect(page.locator('h2.agent-session-title')).toHaveText('Fork · 检查工作目录');
  await expect(page.getByText('耗时 2分钟19秒')).toBeVisible();
  await expect(page.getByText('TerminalAction')).toBeHidden();
  await expect(page.getByRole('button', { name: '查看执行详情：已运行 pwd' })).toBeVisible();
  const nativeThink = page.locator('.conversation-activity-row.thought.native-think').filter({ hasText: '我先确认当前工作目录，再根据现有结构判断后续改动范围。' });
  await expect(nativeThink).toHaveCount(1);
  await expect(nativeThink).toHaveCSS('color', 'rgb(102, 117, 108)');
  await nativeThink.hover();
  await expect(nativeThink).toHaveCSS('color', 'rgb(102, 117, 108)');
  await expect(nativeThink).toHaveCSS('cursor', 'auto');
  await expect(page.getByText('ThinkAction', { exact: true })).toHaveCount(0);
  await expect(page.getByText('Your thought has been logged.', { exact: true })).toHaveCount(0);
  await expect(page.locator('.conversation-activity-row.thought.tool-thought').filter({ hasText: '我先确认当前工作目录，再根据现有结构判断后续改动范围。' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '查看执行详情：已编辑 工作区/src/config.ts' })).toBeVisible();
  await expect(page.getByRole('button', { name: '查看执行详情：运行失败 false' })).toBeVisible();
  await expect(page.getByText('子智能体 reviewer · 检查子任务边界')).toBeVisible();
  await expect(page.locator('.conversation-operation-group')).toHaveCount(0);
  await expect(page.getByText('TerminalAction')).toHaveCount(0);
  await expect(page.getByText('STATE')).not.toBeVisible();
  await expect(page.getByText('当前供应商：已测试模型')).toBeVisible();
  await expect(page.locator('.agent-context-progress.token')).toContainText('Token0 / 512,000');
  await expect(page.locator('.agent-context-progress.activity')).toContainText('事件12 / 240');
  await expect(page.getByText('后台长时间未产生可确认进展。可暂停后继续以重新建立调用。')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0);
  const forkComposer = page.getByLabel('发送 Agent 消息');
  await expect(forkComposer).toBeEnabled();
  await forkComposer.fill('分叉后可以继续输入');
  await expect(page.getByRole('button', { name: '发送消息' })).toBeEnabled();
  await forkComposer.fill('');
  await expect(page.locator('.agent-composer-model-summary')).toHaveText('gpt-test高');
  await page.getByLabel('打开模型与推理设置').click();
  await expect(page.locator('.agent-composer-model-popover')).toBeVisible();
  await page.locator('h2.agent-session-title').click();
  await expect(page.locator('.agent-composer-model-popover')).toBeHidden();
  await page.getByLabel('打开模型与推理设置').click();
  // Cascade: hovering a provider reveals its models, clicking a model applies it at once.
  await page.getByRole('option', { name: '供应商 另一模型配置' }).hover();
  await expect(page.getByRole('option', { name: '模型 gpt-second' })).toBeVisible();
  await page.getByRole('option', { name: '模型 gpt-second' }).click();
  await expect.poll(() => persistedModelSelection).toEqual({
    model_provider_id: 'provider-2', model_name: 'gpt-second', reasoning_effort: 'high',
  });
  await expect(page.locator('.agent-composer-model-summary')).toHaveText('gpt-second高');
  await expect(page.getByText('当前供应商：另一模型配置')).toBeVisible();
  modelIsResponding = true;
  historyPrefetchEnabled = true;
  await expect(page.locator('.conversation-turn').filter({ hasText: '工作区已就绪。' }).getByRole('button', { name: '已编辑 2 个文件' })).toBeVisible();
  await page.reload();
  await expect(page.locator('.agent-composer-model-summary')).toHaveText('gpt-second高');
  await expect(page.getByText('当前供应商：另一模型配置')).toBeVisible();
  // A refresh during a live turn must still recover the older native pages.
  // The held page also proves the request begins before this turn settles.
  await expect.poll(() => historyPageRequests).toBeGreaterThan(0);
  await expect(page.locator('.conversation-history-loading')).toContainText('正在载入更早的会话记录');
  await expect.poll(() => Boolean(agentStream)).toBe(true);
  await expectViewportAtLatest();
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'history-overlap-tool', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'running-user', action_id: 'history-overlap-tool', tool_call_id: 'history-overlap-call', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'git log -1 --oneline' }, timestamp: new Date().toISOString() } },
  }));
  await expect(page.getByText('正在运行 git log -1 --oneline')).toBeVisible();
  await expectViewportAtLatest();
  releaseHistoryPage?.();
  await expect(page.getByText('运行中后台补全的较早历史')).toBeVisible();
  await expect(page.locator('.conversation-history-loading')).toHaveCount(0);
  await expectViewportAtLatest();
  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('maven');
  await composer.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', isComposing: true });
  await expect.poll(() => sentMessages).toBe(0);
  await expect(composer).toHaveValue('maven');
  await composer.fill('终态会话直接发送消息');
  await expect(page.locator('.agent-composer-actions .agent-send')).toHaveCount(1);
  await composer.press('Enter');
  await expect(page.getByLabel('消息投递队列')).toHaveCount(0);
  await expect(page.locator('.conversation-message.user').filter({ hasText: '终态会话直接发送消息' })).toBeVisible();
  await expect(page).toHaveURL(/\/agent\/conversations\/agent-conversation-streaming-1$/);
  await expect.poll(() => streamingMigrations).toBe(1);
  await expect.poll(() => streamingMigrationPayload).toEqual({
    model_provider_id: 'provider-2', model_name: 'gpt-second', reasoning_effort: 'high',
  });
  await expect.poll(() => sentBinding).toBe('agent-conversation-streaming-1');
  await expect.poll(() => sentMessages).toBe(1);
  expect(sentProvider).toBeNull();
  // Reloading during a native turn must restore one stable process card. Only
  // the isolated elapsed label updates every second; the activity group remains mounted.
  await page.reload();
  await expect(page.getByText(/已耗时 \d+秒/)).toBeVisible();
  await expect(page.getByText('仍在等待模型响应')).toHaveCount(0);
  const activeProcess = page.locator('.conversation-turn').last().locator('.conversation-activity-group');
  await expect(activeProcess).toHaveClass(/summary-only/);
  const elapsedLabel = activeProcess.getByText(/已耗时 \d+秒/);
  await expect(elapsedLabel).toBeVisible();
  const activityMeta = activeProcess.locator('.conversation-activity-meta');
  const activityStatus = activeProcess.locator('.conversation-activity-status');
  await expect(activityMeta).toHaveCSS('gap', '3px');
  await expect(activityStatus).toHaveCSS('gap', '3px');
  await expect(activityStatus).toHaveCSS('min-width', '0px');
  await expect(activeProcess.locator('.conversation-response-wait')).toHaveCount(0);
  await expect(page.locator('.conversation-turn-status')).toHaveText('OpenHands 会话连接正常，等待响应');
  await activeProcess.evaluate(element => { (element as HTMLElement).dataset.periodicRenderMarker = 'stable'; });
  const initialElapsed = await elapsedLabel.textContent();
  const initialElapsedBounds = await elapsedLabel.evaluate(element => {
    const bounds = element.getBoundingClientRect();
    return { width: bounds.width, height: bounds.height };
  });
  await expect(elapsedLabel).toHaveCSS('min-width', '0px');
  const initialProcessHeight = await activeProcess.evaluate(element => element.getBoundingClientRect().height);
  const initialScrollTop = await page.locator('.conversation-surface').evaluate(element => element.scrollTop);
  await expect.poll(() => elapsedLabel.textContent(), { timeout: 2_500 }).not.toBe(initialElapsed);
  await expect.poll(() => elapsedLabel.evaluate(element => {
    const bounds = element.getBoundingClientRect();
    return { width: bounds.width, height: bounds.height };
  })).toEqual(initialElapsedBounds);
  await expect.poll(() => activeProcess.evaluate(element => element.getBoundingClientRect().height)).toBe(initialProcessHeight);
  await expect.poll(() => page.locator('.conversation-surface').evaluate(element => element.scrollTop)).toBe(initialScrollTop);
  await expect(activeProcess).toHaveAttribute('data-periodic-render-marker', 'stable');
  await expect(page.getByLabel('Agent 活动提醒')).toHaveCount(0);
  await expect.poll(() => Boolean(agentStream)).toBe(true);
  const initialSpinnerTransform = await activeProcess.locator('.conversation-activity-spin').evaluate(element => getComputedStyle(element).transform);
  await page.waitForTimeout(350);
  await expect.poll(() => activeProcess.locator('.conversation-activity-spin').evaluate(element => getComputedStyle(element).transform)).not.toBe(initialSpinnerTransform);
  // Running reconciliation occurs every four seconds. A response with no new
  // formal event must retain the mounted transcript and its scroll position.
  const eventRequestsBeforeIdleRecovery = runningEventRequests;
  await expect.poll(() => runningEventRequests, { timeout: 6_000 }).toBeGreaterThan(eventRequestsBeforeIdleRecovery);
  await expect(activeProcess).toHaveAttribute('data-periodic-render-marker', 'stable');
  await expect.poll(() => page.locator('.conversation-surface').evaluate(element => element.scrollTop)).toBe(initialScrollTop);
  // A stale readiness endpoint can remain idle while the formal user turn is
  // still unfinished. All visible controls must hold the same synchronizing
  // state until the native terminal event reaches the local projection.
  readinessReportsIdle = true;
  await expect(page.getByRole('button', { name: '正在同步会话结束' })).toBeDisabled();
  await expect(page.locator('.agent-workspace-conversation-running')).toHaveCount(1);
  await expect(activeProcess).toHaveClass(/active/);
  // A socket can look live while an intermediary has silently stopped
  // forwarding frames. The running-turn cursor recovery must reveal the
  // formal event without reconnecting or switching conversations.
  backfilledTaskAction = true;
  await expect(activeProcess.getByText('子智能体 general-purpose · 检查依赖关系')).toBeVisible();
  // Even when OpenHands temporarily exposes no incremental cursor and the
  // WebSocket is silently quiet, the current-event reconciliation must reveal
  // new child work without using Pause/Resume as a manual refresh button.
  cursorlessEventRecovery = true;
  agentStream!.send(JSON.stringify({ type: 'stream_closed', item_id: 'cursorless-recovery' }));
  await expect(activeProcess.getByText('子智能体 reviewer · 汇总子任务返回')).toBeVisible();
  cursorlessEventRecovery = false;
  readinessReportsIdle = false;
  agentStream!.send(JSON.stringify({ type: 'stream_closed', item_id: 'readiness-recovery' }));
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expectViewportAtLatest();
  await expect(activeProcess.locator(':scope > summary')).toContainText(/已耗时 \d+秒/);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-condensation', event_type: 'CONDENSATION_REQUESTED', payload: { source: 'agent', parent_id: 'running-user', condensation_reason_detail: '上下文接近阈值。', timestamp: new Date().toISOString() } },
  }));
  const condensationRow = activeProcess.getByRole('status', { name: '开始压缩上下文' });
  await expect(condensationRow).toHaveClass(/running/);
  await expect(condensationRow.locator('b')).toHaveCSS('animation-name', 'conversation-progress-scan');
  await expect(activeProcess.getByText(/已耗时 \d+秒/)).toBeVisible();
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-condensation-complete', event_type: 'CONDENSATION_COMPLETED', payload: { source: 'agent', parent_id: 'live-condensation', condensation_request_event_id: 'live-condensation', condensation_triggered_at: new Date().toISOString(), condensation_completed_at: new Date().toISOString(), forgotten_event_ids: ['old-1', 'old-2'], timestamp: new Date().toISOString() } },
  }));
  await expect(activeProcess.getByRole('status', { name: '开始压缩上下文' })).toHaveCount(0);
  const completedCondensationRow = activeProcess.getByRole('status', { name: '压缩完成' });
  await expect(completedCondensationRow).toHaveCount(1);
  await expect(completedCondensationRow).not.toHaveClass(/running/);
  await expect(completedCondensationRow.locator('b')).toHaveCSS('animation-name', 'none');
  await expect(activeProcess).toHaveCount(1);
  await expect(activeProcess.locator(':scope > summary')).toContainText(/已耗时 \d+秒/);
  await expect(activeProcess).not.toContainText('上下文接近阈值');
  await expect(activeProcess).not.toContainText('old-1');
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-workflow', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'live-condensation-complete', action_id: 'live-workflow', tool_call_id: 'live-workflow-call', tool_name: 'workflow', event_name: 'WorkflowAction', summary: '并行核对压缩渲染、配对和计时边界', details: { name: 'analyze-condensation-flow' }, timestamp: new Date().toISOString() } },
  }));
  const workflowDetail = activeProcess.locator('.conversation-tool-detail.tool-workflow').filter({ hasText: '并行核对压缩渲染、配对和计时边界' });
  await expect(workflowDetail).toHaveClass(/running/);
  await expect(workflowDetail.locator(':scope > summary b')).toHaveCSS('animation-name', 'conversation-progress-scan');
  await expect(workflowDetail.locator(':scope > summary > svg.lucide-chevron-right')).toBeVisible();
  await expect(workflowDetail.locator(':scope > summary > svg.lucide-workflow')).toBeVisible();
  await expect(workflowDetail.locator(':scope > summary > svg.lucide-wrench')).toHaveCount(0);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-workflow-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'live-workflow', action_id: 'live-workflow', tool_call_id: 'live-workflow-call', tool_name: 'workflow', event_name: 'WorkflowObservation', details: { is_error: false }, timestamp: new Date().toISOString() } },
  }));
  await expect(workflowDetail).not.toHaveClass(/running/);
  await expect(workflowDetail.locator(':scope > summary b')).toHaveCSS('animation-name', 'none');
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-browser', event_type: 'TOOL_CALL', payload: { source: 'agent', parent_id: 'live-condensation-complete', action_id: 'live-browser', tool_call_id: 'live-browser-call', tool_name: 'browser_navigate', event_name: 'BrowserNavigateAction', summary: '打开管理页面', details: { url: 'https://example.test/admin' }, timestamp: new Date().toISOString() } },
  }));
  const browserDetail = activeProcess.locator('.conversation-tool-detail.tool-browser').filter({ hasText: '打开管理页面' });
  await expect(browserDetail.locator(':scope > summary > svg.lucide-panel-top')).toBeVisible();
  await expect(browserDetail.locator(':scope > summary > svg.lucide-wrench')).toHaveCount(0);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-browser-result', event_type: 'TOOL_RESULT', payload: { source: 'environment', parent_id: 'live-browser', action_id: 'live-browser', tool_call_id: 'live-browser-call', tool_name: 'browser_navigate', event_name: 'BrowserNavigateObservation', details: { is_error: false }, timestamp: new Date().toISOString() } },
  }));
  await expect(browserDetail).not.toHaveClass(/running/);
  agentStream!.send(JSON.stringify({ type: 'delta', item_id: 'transient-preview', content: '正在核对上下文。' }));
  agentStream!.send(JSON.stringify({ type: 'delta', item_id: 'transient-preview', content: '\n最终回复只在正式消息到达后展示。' }));
  await expect(page.getByLabel('正在生成的回复')).toHaveCount(0);
  agentStream!.send(JSON.stringify({ type: 'stream_reset', item_id: 'transient-preview' }));
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-progress', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'running-user', llm_response_id: 'live-operation-batch-1', content: '范围已扩为终端与文件操作；现在做静态验证。', thought: '范围已扩为终端与文件操作；现在做静态验证。', timestamp: new Date().toISOString() } },
  }));
  await expect(activeProcess.getByText('范围已扩为终端与文件操作；现在做静态验证。')).toBeVisible();
  await expect(activeProcess.locator('[data-progress-event-id="live-progress"]')).toHaveCount(0);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-tool', event_type: 'TOOL_CALL', payload: { parent_id: 'live-progress', action_id: 'live-tool', tool_call_id: 'live-call', llm_response_id: 'live-operation-batch-1', tool_name: 'terminal', event_name: 'TerminalAction', summary: '核对项目上下文', details: { command: 'pwd' }, timestamp: new Date().toISOString() } },
  }));
  const liveProgressGroup = activeProcess.locator('[data-progress-event-id="live-progress"]');
  await expect(liveProgressGroup).toHaveCount(1);
  await expect(liveProgressGroup).toHaveJSProperty('open', false);
  await expect(liveProgressGroup).toHaveClass(/active/);
  const liveProgressSummary = liveProgressGroup.locator(':scope > summary');
  const liveProgressIcons = liveProgressSummary.locator('.conversation-progress-icons');
  await expect(liveProgressSummary.locator(':scope > svg.lucide-square-terminal')).toHaveCount(0);
  await expect(liveProgressIcons.locator(':scope > svg')).toHaveCount(1);
  await expect(liveProgressIcons.locator(':scope > svg').nth(0)).toHaveClass(/lucide-square-terminal/);
  await expect(liveProgressSummary.locator(':scope > svg.lucide-chevron-right')).toBeVisible();
  await expect(liveProgressSummary).toContainText('正在运行 pwd');
  await expect(liveProgressGroup.locator('.conversation-progress-current')).toHaveText('正在运行 pwd');
  await expect(liveProgressGroup.locator(':scope > summary > span').first()).toHaveCSS('animation-name', 'conversation-progress-scan');
  await expect(liveProgressGroup.locator('.conversation-progress-icon')).toHaveCount(0);
  await expect(liveProgressGroup.getByRole('button', { name: '查看执行详情：正在运行 pwd' })).toBeHidden();
  await expectViewportAtLatest();
  // A bounded REST refresh may have the same formal action identity before it
  // includes the stream projection's command and commentary. The visible tool
  // must remain intact instead of flashing into an empty process card.
  incompleteLiveToolProjection = true;
  agentStream!.send(JSON.stringify({ type: 'stream_closed', item_id: 'incomplete-tool-reconciliation' }));
  await expect(activeProcess.getByText('范围已扩为终端与文件操作；现在做静态验证。')).toBeVisible();
  await expect(activeProcess.getByText('正在运行 pwd')).toBeVisible();
  incompleteLiveToolProjection = false;
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-tool-next', event_type: 'TOOL_CALL', payload: { parent_id: 'live-tool', action_id: 'live-tool-next', tool_call_id: 'live-next-call', llm_response_id: 'live-operation-batch-1', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'git status --short' }, timestamp: new Date().toISOString() } },
  }));
  await expect(activeProcess.getByText('已完成初步分析。')).toBeVisible();
  await expect(liveProgressGroup).toHaveJSProperty('open', false);
  await expect(liveProgressGroup.locator('.conversation-progress-current')).toHaveText('正在运行 git status --short');
  await expect(liveProgressIcons.locator(':scope > svg')).toHaveCount(2);
  await expect(liveProgressIcons.locator(':scope > svg').nth(0)).toHaveClass(/lucide-square-terminal/);
  await expect(liveProgressIcons.locator(':scope > svg').nth(1)).toHaveClass(/lucide-square-terminal/);
  for (let index = 2; index < 6; index += 1) {
    agentStream!.send(JSON.stringify({
      type: 'event',
      event: { id: `live-tool-${index}`, event_type: 'TOOL_CALL', payload: { parent_id: `live-tool-${index - 1}`, action_id: `live-tool-${index}`, tool_call_id: `live-call-${index}`, llm_response_id: 'live-operation-batch-1', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: `echo ${index}` }, timestamp: new Date().toISOString() } },
    }));
  }
  await expect(liveProgressIcons.locator(':scope > svg')).toHaveCount(3);
  await expect(liveProgressIcons.getByText('+3', { exact: true })).toBeVisible();
  await expect(liveProgressIcons).toHaveAttribute('aria-label', '包含 6 个操作');
  await expect.poll(async () => liveProgressSummary.evaluate(summary => {
    const content = summary.querySelector<HTMLElement>('.conversation-progress-summary-content');
    const tail = summary.querySelector<HTMLElement>('.conversation-progress-tail');
    if (!content || !tail) return false;
    const range = document.createRange();
    range.selectNodeContents(content);
    range.setEndBefore(tail);
    const textRects = [...range.getClientRects()].filter(rect => rect.width > 0 && rect.height > 0);
    const lastTextRect = textRects.at(-1);
    const tailRect = tail.getBoundingClientRect();
    return Boolean(lastTextRect
      && Math.abs(tailRect.left - lastTextRect.right) <= 10
      && Math.abs(tailRect.top - lastTextRect.top) <= 4);
  })).toBe(true);
  await expect(liveProgressGroup.getByRole('button', { name: '查看执行详情：正在运行 pwd' })).toBeHidden();
  await expect(liveProgressGroup.getByRole('button', { name: '查看执行详情：正在运行 git status --short' })).toBeHidden();
  await liveProgressGroup.locator(':scope > summary').click();
  await expect(liveProgressGroup).toHaveJSProperty('open', true);
  const runningPwdDetail = liveProgressGroup.locator('.conversation-tool-detail').filter({ hasText: '正在运行 pwd' });
  const runningStatusDetail = liveProgressGroup.locator('.conversation-tool-detail').filter({ hasText: '正在运行 git status --short' });
  await expect(liveProgressGroup.locator(':scope > summary b')).toHaveCSS('font-size', '13px');
  await expect(liveProgressGroup.locator('.conversation-progress-current')).toHaveCSS('font-size', '13px');
  await expect(runningPwdDetail.locator(':scope > summary b')).toHaveCSS('font-size', '13px');
  await expect(liveProgressSummary.locator(':scope > svg.lucide-chevron-right')).toHaveCSS('transform', 'matrix(0, 1, -1, 0, 0, 0)');
  await expect(runningPwdDetail.locator(':scope > summary > svg.lucide-chevron-right')).toBeVisible();
  await runningPwdDetail.locator(':scope > summary').hover();
  await expect(runningPwdDetail.locator(':scope > summary b')).toHaveCSS('color', 'rgb(57, 71, 62)');
  await expect(liveProgressGroup.locator('.conversation-progress-group-list')).toHaveCSS('margin-left', '0px');
  await expect.poll(async () => {
    const summaryLeft = await liveProgressGroup.locator(':scope > summary').evaluate(element => element.getBoundingClientRect().left);
    const commandLeft = await runningPwdDetail.locator(':scope > summary').evaluate(element => element.getBoundingClientRect().left);
    return Math.round(commandLeft - summaryLeft);
  }).toBe(0);
  await expect(runningPwdDetail).toHaveClass(/running/);
  await expect(runningStatusDetail).toHaveClass(/running/);
  await expect(runningPwdDetail.locator(':scope > summary b')).toHaveCSS('animation-name', 'conversation-progress-scan');
  await expect(runningStatusDetail.locator(':scope > summary b')).toHaveCSS('animation-name', 'conversation-progress-scan');
  await expectViewportAtLatest();
  await expect(page.locator('.conversation-turn-status')).toHaveText(/正在后台执行命令/);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-plan', event_type: 'TOOL_CALL', payload: { parent_id: 'live-tool', action_id: 'live-plan', tool_call_id: 'live-plan-call', tool_name: 'task_tracker', event_name: 'TaskTrackerAction', details: { command: 'plan', task_list: [{ title: '核对当前状态', notes: '已完成。', status: 'done' }, { title: '验证提交结果', notes: '正在等待命令结果。', status: 'in_progress' }, { title: '整理交付说明', notes: '', status: 'todo' }] }, timestamp: new Date().toISOString() } },
  }));
  const runningTaskTracker = activeProcess.locator('.conversation-tool-detail.task-tracker');
  await expect(runningTaskTracker).toHaveClass(/running/);
  await expect(runningTaskTracker.locator(':scope > summary b')).toHaveCSS('animation-name', 'conversation-progress-scan');
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-plan-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'live-plan', action_id: 'live-plan', tool_call_id: 'live-plan-call', tool_name: 'task_tracker', event_name: 'TaskTrackerObservation', details: { command: 'plan', is_error: false, task_list: [{ title: '核对当前状态', notes: '已完成。', status: 'done' }, { title: '验证提交结果', notes: '正在等待命令结果。', status: 'in_progress' }, { title: '整理交付说明', notes: '', status: 'todo' }] }, timestamp: new Date().toISOString() } },
  }));
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-file-progress', event_type: 'THOUGHT', payload: { source: 'agent', parent_id: 'live-plan-result', llm_response_id: 'live-file-batch-1', content: '接下来更新实现文件。', thought: '接下来更新实现文件。', timestamp: new Date().toISOString() } },
  }));
  await expect(activeProcess.getByText('接下来更新实现文件。')).toBeVisible();
  await expect(activeProcess.locator('[data-progress-event-id="live-file-progress"]')).toHaveCount(0);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-file-action', event_type: 'TOOL_CALL', payload: { parent_id: 'live-file-progress', action_id: 'live-file-action', tool_call_id: 'live-file-call', llm_response_id: 'live-file-batch-1', tool_name: 'file_editor', event_name: 'FileEditorAction', details: { command: 'str_replace', path: '/runtime/workspace/project/src/live.ts', old_content: 'const live = false;', new_content: 'const live = true;' }, timestamp: new Date().toISOString() } },
  }));
  const liveFileProgressGroup = activeProcess.locator('[data-progress-event-id="live-file-progress"]');
  await expect(liveFileProgressGroup).toHaveJSProperty('open', false);
  await expect(liveFileProgressGroup).toHaveClass(/active/);
  const liveFileSummary = liveFileProgressGroup.locator(':scope > summary');
  await expect(liveFileSummary.locator(':scope > svg.lucide-file-pen-line')).toHaveCount(0);
  await expect(liveFileSummary.locator('.conversation-progress-icons > svg')).toHaveCount(1);
  await expect(liveFileSummary.locator('.conversation-progress-icons > svg').nth(0)).toHaveClass(/lucide-file-pen-line/);
  await expect(liveFileSummary.locator(':scope > svg.lucide-chevron-right')).toBeVisible();
  await expect(liveFileProgressGroup.locator('.conversation-progress-current')).toHaveText('正在编辑 工作区/src/live.ts');
  await expect(liveFileProgressGroup.locator(':scope > summary > span').first()).toHaveCSS('animation-name', 'conversation-progress-scan');
  await expect(liveFileProgressGroup.locator('.task-tracker')).toHaveCount(0);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-file-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'live-file-action', action_id: 'live-file-action', tool_call_id: 'live-file-call', tool_name: 'file_editor', event_name: 'FileEditorObservation', details: { command: 'str_replace', path: '/runtime/workspace/project/src/live.ts', old_content: 'const live = false;', new_content: 'const live = true;', is_error: false }, timestamp: new Date().toISOString() } },
  }));
  await expect(liveFileProgressGroup).toHaveJSProperty('open', false);
  await expect(liveFileProgressGroup).not.toHaveClass(/active/);
  await expect(liveFileProgressGroup.locator(':scope > summary')).toHaveText('接下来更新实现文件。');
  await expect(liveFileProgressGroup.locator('.conversation-progress-current')).toHaveCount(0);
  await expect(liveFileProgressGroup.locator(':scope > summary > span')).toHaveCSS('animation-name', 'none');
  const taskPlan = page.getByLabel('任务：1 / 3 已完成');
  await expect(taskPlan).toBeVisible();
  await expect(taskPlan).toContainText('任务');
  await expect(taskPlan).toContainText('1 / 3 已完成');
  await expect(taskPlan.locator('.conversation-live-task-plan-summary svg')).toHaveCount(1);
  const composerFooter = page.locator('.agent-composer-bottom');
  await expect(composerFooter.locator(':scope > :first-child')).toHaveClass(/agent-current-workspace/);
  await expect(composerFooter.locator(':scope > :nth-child(2)')).toHaveClass(/conversation-live-task-plan/);
  expect(await taskPlan.evaluate(element => element.getBoundingClientRect().height)).toBeLessThanOrEqual(22);
  await expect(taskPlan.getByRole('tooltip', { name: '当前任务详情' })).toBeHidden();
  await taskPlan.hover();
  const taskPreview = taskPlan.getByRole('tooltip', { name: '当前任务详情' });
  await expect(taskPreview).toBeVisible();
  await expect(taskPreview).toContainText('核对当前状态');
  await expect(taskPreview).toContainText('已完成。');
  await expect(taskPreview).toContainText('验证提交结果');
  await expect(taskPreview).toContainText('正在等待命令结果。');
  await expect(taskPreview).toContainText('整理交付说明');
  await expect(taskPreview).toContainText('进行中');
  await expect(page.getByLabel('会话实时状态')).toHaveCount(0);
  await expect(page.getByLabel('本轮已更改 1 个文件')).toHaveCount(0);
  const taskPlanSummary = taskPlan.locator('.conversation-live-task-plan-summary');
  await expect(taskPlanSummary).not.toContainText('当前计划');
  await expect(taskPlanSummary).not.toContainText('验证提交结果');
  await expect(activeProcess.locator('.conversation-activity-stage')).toHaveCount(0);
  await expectViewportAtLatest();
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-tool-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'live-tool', action_id: 'live-tool', tool_call_id: 'live-call', tool_name: 'terminal', event_name: 'TerminalObservation', content: '/runtime/workspace/project', details: { command: 'pwd', exit_code: 0, is_error: false }, timestamp: new Date().toISOString() } },
  }));
  await expect(activeProcess.getByText('正在运行 git status --short')).toBeVisible();
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-tool-next-result', event_type: 'TOOL_RESULT', payload: { parent_id: 'live-tool-next', action_id: 'live-tool-next', tool_call_id: 'live-next-call', tool_name: 'terminal', event_name: 'TerminalObservation', details: { command: 'git status --short', exit_code: 0, is_error: false }, timestamp: new Date().toISOString() } },
  }));
  await expect(liveProgressGroup).toHaveJSProperty('open', false);
  await expect(liveProgressGroup).not.toHaveClass(/active/);
  await expect(liveProgressGroup.locator(':scope > summary')).toHaveText('范围已扩为终端与文件操作；现在做静态验证。');
  await expect(liveProgressGroup.locator(':scope > summary > span')).toHaveCSS('animation-name', 'none');
  await liveProgressGroup.locator(':scope > summary').click();
  const completedStatusDetail = liveProgressGroup.locator('.conversation-tool-detail').filter({ hasText: '已运行 git status --short' });
  const completedPwdDetail = liveProgressGroup.locator('.conversation-tool-detail').filter({ hasText: '已运行 pwd' });
  await expect(completedStatusDetail).not.toHaveClass(/running/);
  await expect(completedPwdDetail).not.toHaveClass(/running/);
  await expect(completedStatusDetail.locator(':scope > summary b')).toHaveCSS('animation-name', 'none');
  await expect(completedPwdDetail.locator(':scope > summary b')).toHaveCSS('animation-name', 'none');
  await expect(page.locator('.conversation-turn-status')).toHaveText('OpenHands 会话连接正常，等待响应');
  await expect(activeProcess.locator('.conversation-activity-row.tool')).toHaveCount(3);
  await expectViewportAtLatest();
  const latestToolDetail = activeProcess.locator('.conversation-tool-detail').filter({ hasText: '已运行 pwd' });
  await latestToolDetail.locator(':scope > summary').click();
  await expect(latestToolDetail.getByText('/runtime/workspace/project', { exact: true })).toBeVisible();
  await expectViewportAtLatest();
  await latestToolDetail.locator(':scope > summary').click();
  await expect(latestToolDetail.getByText('/runtime/workspace/project', { exact: true })).toBeHidden();
  await expectViewportAtLatest();
  const readingViewport = page.locator('.conversation-surface');
  await readingViewport.hover();
  const bottomPosition = await readingViewport.evaluate(surface => surface.scrollTop);
  await page.mouse.wheel(0, -240);
  await expect.poll(() => readingViewport.evaluate(surface => surface.scrollTop)).toBeLessThan(bottomPosition);
  const readingPosition = await readingViewport.evaluate(surface => surface.scrollTop);
  await expect(page.getByRole('button', { name: '跳转到正在生成的最新回复' })).toBeVisible();
  await expect(page.getByRole('button', { name: '跳转到正在生成的最新回复' })).toHaveCSS('width', '34px');
  expect(await page.getByRole('button', { name: '跳转到正在生成的最新回复' }).evaluate(button => getComputedStyle(button, '::before').content)).toBe('none');
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-history-browse-tool', event_type: 'TOOL_CALL', payload: { parent_id: 'live-tool-result', action_id: 'live-history-browse-tool', tool_call_id: 'live-history-browse-call', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'git diff --check' }, timestamp: new Date().toISOString() } },
  }));
  await expect(activeProcess.getByText('正在运行 git diff --check')).toBeVisible();
  await expect.poll(() => readingViewport.evaluate(surface => surface.scrollTop)).toBe(readingPosition);
  await page.getByRole('button', { name: '跳转到正在生成的最新回复' }).click();
  await expectViewportAtLatest();
  await composer.fill('运行中直接发送消息');
  await composer.press('Enter');
  const runningDirectMessage = page.locator('.conversation-message.user').filter({ hasText: '运行中直接发送消息' });
  await expect(runningDirectMessage).toHaveCount(0);
  await expect(page.getByLabel('消息投递队列').getByText('运行中直接发送消息')).toBeVisible();
  expect(runningDirectMessagePosts).toBe(0);
  await composer.press('Meta+Enter');
  await expect(page.getByLabel('消息投递队列').getByText('运行中直接发送消息')).toHaveCount(0);
  await expect(runningDirectMessage).toBeVisible();
  await runningDirectMessage.evaluate(element => { (element as HTMLElement).dataset.optimisticIdentity = 'stable'; });
  await expect(runningDirectMessage.getByText('等待发送', { exact: true })).toHaveCount(0);
  await expect.poll(() => runningDirectMessagePosts).toBe(1);
  await page.waitForTimeout(250);
  expect(runningDirectMessagePosts).toBe(1);
  runningDirectFormalEventPersisted = true;
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'running-direct-stream-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'running-user', content: 'FlowWeave message context (JSON):\n\n---FLOWWEAVE_MESSAGE_CONTEXT_V5---\n{"version":5,"reference_materials":[],"current_user_request":{"content":"运行中直接发送消息"}}', timestamp: new Date().toISOString().replace(/Z$/, '') } },
  }));
  upstreamGateAuditEventPersisted = true;
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'upstream-gate-audit', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'running-user', content: '[FLOWWEAVE_UPSTREAM_GATE_AUDIT_V1]\n{"required_evidence_paths":["source.investigation_status"],"allowed_statuses":["SUCCESS"]}', timestamp: new Date().toISOString().replace(/Z$/, '') } },
  }));
  await expect(page.getByText('FLOWWEAVE_UPSTREAM_GATE_AUDIT_V1', { exact: false })).toHaveCount(0);
  await expect(page.getByText('FlowWeave message context (JSON):', { exact: true })).toHaveCount(0);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'running-direct-tool', event_type: 'TOOL_CALL', payload: { parent_id: 'running-direct-stream-user', action_id: 'running-direct-tool', tool_call_id: 'running-direct-call', tool_name: 'terminal', event_name: 'TerminalAction', details: { command: 'git status --short' }, timestamp: new Date().toISOString() } },
  }));
  await expect(runningDirectMessage).toHaveCount(1);
  await expect(runningDirectMessage).toHaveAttribute('data-optimistic-identity', 'stable');
  await expect(page.locator('.conversation-turn')).toHaveCount(2);
  await expect(page.locator('.conversation-activity-group.active')).toHaveCount(1);
  const priorProcess = page.locator('.conversation-turn').filter({ has: page.locator('[data-user-event-id="running-user"]') }).locator('.conversation-activity-group');
  const continuedProcess = page.locator('.conversation-turn').filter({ has: page.locator('[data-user-event-id="running-direct-stream-user"]') }).locator('.conversation-activity-group');
  await expect(priorProcess).toHaveCount(1);
  await expect(continuedProcess).toHaveCount(1);
  await expect(priorProcess).toHaveJSProperty('open', false);
  await expect(continuedProcess).toHaveJSProperty('open', true);
  await continuedProcess.locator(':scope > summary').click();
  await expect(continuedProcess).toHaveJSProperty('open', false);
  await expect(priorProcess).toHaveJSProperty('open', false);
  releaseRunningDirectDelivery?.();
  await expect(runningDirectMessage).toHaveCount(1);
  await expect(runningDirectMessage).toHaveAttribute('data-optimistic-identity', 'stable');
  await expect(page.locator('.conversation-message-delivery-status')).toHaveCount(0);
  await expect(runningDirectMessage).toBeVisible();
  // The current page keeps its own sent bubble. A delayed native user event
  // must not replace it, and its eventual reply must still join the transcript.
  runningDirectAssistantReplyPersisted = true;
  agentStream!.send(JSON.stringify({ type: 'stream_closed', item_id: 'direct-reply-reconciliation' }));
  await expect(page.getByText('延迟事件到达后仍应正常显示这条回复。', { exact: true })).toBeVisible();
  await expect(runningDirectMessage).toHaveCount(1);
  await expect(runningDirectMessage).toHaveAttribute('data-optimistic-identity', 'stable');
  const formalUserMessageCountBeforeReload = await page.locator('[data-user-event-id="running-direct-stream-user"]').count();
  expect(formalUserMessageCountBeforeReload).toBe(0);
  const activeConversation = conversations.find(item => item.id === sentBinding);
  if (!activeConversation) throw new Error('Expected the active conversation to receive the direct message');
  activeConversation.streaming_callback_ready = false;
  await page.reload();
  const reloadedDirectMessage = page.locator('[data-user-event-id="running-direct-stream-user"]');
  await expect(reloadedDirectMessage).toHaveCount(1);
  await expect(reloadedDirectMessage).not.toHaveAttribute('data-optimistic-identity', 'stable');
  await expect(reloadedDirectMessage).toContainText('运行中直接发送消息');
  await expect(page.getByText('FLOWWEAVE_UPSTREAM_GATE_AUDIT_V1', { exact: false })).toHaveCount(0);
  await expect(reloadedDirectMessage).not.toContainText('FlowWeave message context (JSON):');
  const sentBeforeQueue = sentMessages;
  await composer.fill('待编辑排队消息');
  await composer.press('Enter');
  const queuedMessage = page.getByLabel('消息投递队列');
  const editableQueuedMessage = queuedMessage.locator('article').filter({ hasText: '待编辑排队消息' });
  await expect(editableQueuedMessage).toBeVisible();
  await expect(page.locator('.conversation-message.user').filter({ hasText: '待编辑排队消息' })).toHaveCount(0);
  expect(sentMessages).toBe(sentBeforeQueue);
  await composer.fill('第二条排队消息');
  await composer.press('Enter');
  await expect(queuedMessage.getByText('第二条排队消息')).toBeVisible();
  await queuedMessage.getByRole('button', { name: '拖动排队消息 2 以调整顺序' }).dragTo(queuedMessage.getByRole('button', { name: '拖动排队消息 1 以调整顺序' }));
  await expect(queuedMessage.locator('article').first()).toContainText('第二条排队消息');
  await queuedMessage.getByRole('button', { name: '移除排队消息 1' }).click();
  await expect(queuedMessage.locator('article')).toHaveCount(1);
  await page.reload();
  await expect(page.getByLabel('消息投递队列').getByText('待编辑排队消息')).toBeVisible();
  const queueMoreButton = page.getByLabel('消息投递队列').getByRole('button', { name: '更多排队消息操作 1' });
  await queueMoreButton.click();
  const queueMenu = page.getByRole('menu', { name: '排队消息操作' });
  await expect(queueMenu).toBeVisible();
  const queueMenuBox = await queueMenu.boundingBox();
  const queueMoreBox = await queueMoreButton.boundingBox();
  expect(queueMenuBox).not.toBeNull();
  expect(queueMoreBox).not.toBeNull();
  expect(queueMenuBox!.y + queueMenuBox!.height).toBeLessThanOrEqual(queueMoreBox!.y);
  await composer.click();
  await expect(queueMenu).toBeHidden();
  await queueMoreButton.click();
  await expect(queueMenu).toBeVisible();
  await queueMenu.getByRole('menuitem', { name: '编辑消息' }).click();
  await expect(page.getByLabel('消息投递队列').locator('article')).toHaveCount(0);
  await expect(composer).toBeFocused();
  await expect(composer).toHaveValue('待编辑排队消息');
  await composer.fill('已编辑的排队消息');
  await composer.press('Enter');
  await expect(page.getByLabel('消息投递队列').getByText('已编辑的排队消息')).toBeVisible();
  await page.getByLabel('消息投递队列').getByRole('button', { name: '更多排队消息操作 1' }).click();
  await page.getByRole('menu', { name: '排队消息操作' }).getByRole('menuitem', { name: '关闭队列模式' }).click();
  await expect(page.locator('.agent-composer-note')).toHaveText('队列已关闭 · 保留 1 条');
  await page.reload();
  await expect(page.locator('.agent-composer-note')).toHaveText('队列已关闭 · 保留 1 条');
  await expect(page.getByLabel('消息投递队列').getByRole('button', { name: '调整方向排队消息 1' })).toBeDisabled();
  await composer.fill('关闭后不应排队');
  await composer.press('Enter');
  await composer.press('Meta+Enter');
  await expect(composer).toHaveValue('关闭后不应排队');
  await expect(page.getByLabel('消息投递队列').locator('article')).toHaveCount(1);
  expect(sentMessages).toBe(sentBeforeQueue);
  modelIsResponding = false;
  await page.reload();
  await expect(page.getByLabel('消息投递队列').getByText('已编辑的排队消息')).toBeVisible();
  await expect.poll(() => sentMessages).toBe(sentBeforeQueue);
  modelIsResponding = true;
  await page.reload();
  await page.getByLabel('消息投递队列').getByRole('button', { name: '更多排队消息操作 1' }).click();
  await page.getByRole('menu', { name: '排队消息操作' }).getByRole('menuitem', { name: '启用队列模式' }).click();
  await expect(page.locator('.agent-composer-note')).toHaveText('已排队 1 条');
  modelIsResponding = false;
  await page.reload();
  await expect.poll(() => queuedDispatchPosts).toBe(1);
  await page.waitForTimeout(250);
  expect(queuedDispatchPosts).toBe(1);
  releaseQueuedDispatch?.();
  await expect.poll(() => sentMessages).toBe(sentBeforeQueue + 1);
  await expect(page.getByLabel('消息投递队列')).toHaveCount(0);
  modelIsResponding = true;
  await composer.fill('输入优先队列消息');
  await composer.press('Enter');
  await expect(page.getByLabel('消息投递队列').getByText('输入优先队列消息')).toBeVisible();
  await composer.fill('输入优先消息');
  modelIsResponding = false;
  await page.reload();
  await expect(page.getByLabel('发送 Agent 消息')).toHaveValue('输入优先消息');
  await expect.poll(() => priorityQueuedPosts).toBe(0);
  await page.getByLabel('发送 Agent 消息').press('Enter');
  await expect.poll(() => priorityDraftPosts).toBe(1);
  await expect.poll(() => priorityQueuedPosts).toBe(0);
  modelIsResponding = true;
  await page.reload();
  modelIsResponding = false;
  await page.reload();
  await expect.poll(() => priorityQueuedPosts).toBe(1);
  await expect(page.getByLabel('消息投递队列')).toHaveCount(0);
  modelIsResponding = true;
  await page.reload();
  activeConversation.streaming_callback_ready = true;
  await page.evaluate(() => localStorage.setItem('flowweave.agent.message-queue.v1:agent-workspace-1:agent-conversation-streaming-1', JSON.stringify([{
    id: 'legacy-dispatched-message', scope: 'agent-conversation-streaming-1', content: '旧版已发送消息', items: [], references: [], annotations: [], deliveryState: 'ambiguous', createdAt: Date.now(),
  }])));
  await page.reload();
  await expect(page.getByLabel('消息投递队列')).toHaveCount(0);
  await page.getByLabel('上传附件').setInputFiles({ name: '即时附件.png', mimeType: 'image/png', buffer: Buffer.from([1, 2, 3, 4]) });
  await expect(page.locator('.agent-attachments').getByText('即时附件.png', { exact: true })).toBeVisible();
  await composer.fill('网络不确定消息');
  await composer.press('Meta+Enter');
  const optimisticAmbiguousMessage = page.locator('.conversation-message.user').filter({ hasText: '网络不确定消息' });
  await expect(optimisticAmbiguousMessage).toBeVisible();
  const optimisticAttachment = optimisticAmbiguousMessage.locator('.conversation-message-attachment').filter({ hasText: '即时附件.png' });
  await expect(optimisticAttachment).toBeVisible();
  await expect(optimisticAttachment).toContainText('image/png · 174 KB');
  await expect(optimisticAttachment.locator('.conversation-message-attachment-thumbnail')).toBeVisible();
  const attachmentBeforeContent = await optimisticAmbiguousMessage.evaluate(message => {
    const attachments = message.querySelector(':scope > .conversation-message-attachments');
    const content = message.querySelector(':scope > .conversation-message-content');
    return Boolean(attachments && content && (attachments.compareDocumentPosition(content) & Node.DOCUMENT_POSITION_FOLLOWING));
  });
  expect(attachmentBeforeContent).toBe(true);
  await expect(page.locator('.conversation-message-delivery-status')).toHaveCount(0);
  await expect(page.getByLabel('消息投递队列')).toHaveCount(0);
  await expect.poll(() => ambiguousMessagePosts).toBe(1);
  await expect(optimisticAmbiguousMessage).toBeVisible();
  await expect(optimisticAttachment).toBeVisible();
  await page.locator('[data-conversation-binding-id="agent-conversation-fork-1"]').getByRole('button').first().click();
  await page.locator(`[data-conversation-binding-id="${sentBinding}"]`).getByRole('button').first().click();
  await expect(page.getByLabel('消息投递队列')).toHaveCount(0);
  const restoredOptimisticMessage = page.locator('.conversation-message.user').filter({ hasText: '网络不确定消息' });
  await expect(restoredOptimisticMessage).toBeVisible();
  const restoredAttachment = restoredOptimisticMessage.getByLabel('消息附件').getByText('即时附件.png', { exact: true });
  await expect(restoredAttachment).toBeVisible();
  await expect(restoredAttachment.locator('.conversation-message-attachment-thumbnail')).toBeVisible();
  expect(ambiguousMessagePosts).toBe(1);
  const liveToolDetail = activeProcess.locator('.conversation-tool-detail').filter({ hasText: '已运行 pwd' });
  await expect(liveToolDetail).toHaveJSProperty('open', false);
  await liveToolDetail.locator(':scope > summary').click();
  await expect(liveToolDetail.getByText('/runtime/workspace/project', { exact: true })).toBeVisible();
  await expect(page.locator('.agent-composer-actions .agent-send')).toHaveCount(1);
  // A stale readiness response may briefly report idle before the next native
  // snapshot reports this same turn as running. The process and bottom task
  // plan must stay mounted so neither the transcript nor composer dock flashes.
  await taskPlan.evaluate(element => { (element as HTMLElement).dataset.stabilityMarker = 'live-task-plan'; });
  await activeProcess.evaluate(element => { (element as HTMLElement).dataset.stabilityMarker = 'active-process'; });
  const stableTaskPlanTop = await taskPlan.evaluate(element => element.getBoundingClientRect().top);
  transientIdleReadiness = true;
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeEnabled();
  await expect(page.getByRole('button', { name: '发送消息' })).toHaveCount(0);
  await expect(composer).toBeEnabled();
  await expect(activeProcess).toHaveJSProperty('open', true);
  await expect(activeProcess).toHaveClass(/active/);
  await expect(activeProcess).toHaveAttribute('data-stability-marker', 'active-process');
  await expect(activeProcess.locator(':scope > summary .conversation-activity-spinner-slot')).toHaveClass(/active/);
  await expect(activeProcess.locator(':scope > summary .conversation-activity-spin')).toBeVisible();
  await expect(taskPlan).toHaveAttribute('data-stability-marker', 'live-task-plan');
  await expect.poll(() => taskPlan.evaluate(element => element.getBoundingClientRect().top)).toBe(stableTaskPlanTop);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(activeProcess).toHaveJSProperty('open', true);
  await expect(activeProcess).toHaveClass(/active/);
  await expect(activeProcess).toHaveAttribute('data-stability-marker', 'active-process');
  await expect(activeProcess.locator(':scope > summary .conversation-activity-spinner-slot')).toHaveClass(/active/);
  await expect(activeProcess.locator(':scope > summary .conversation-activity-spin')).toBeVisible();
  await expect(taskPlan).toHaveAttribute('data-stability-marker', 'live-task-plan');
  await expect.poll(() => taskPlan.evaluate(element => element.getBoundingClientRect().top)).toBe(stableTaskPlanTop);
  pauseReadinessGate = new Promise<void>(resolve => { releasePauseReadiness = resolve; });
  await page.getByRole('button', { name: '暂停当前 Agent' }).click();
  await expect(page.getByRole('button', { name: '暂停请求已发送' })).toBeDisabled();
  await expect.poll(() => interruptRequests).toBe(1);
  await expect.poll(() => pauseReadinessRefreshStarted).toBe(true);
  pauseBufferedEvent = true;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  // Pausing only waits for the Runtime control state to settle. Formal events
  // remain authoritative and must not disappear while that confirmation is in flight.
  await expect(page.getByText('暂停请求确认前到达的正式事件。')).toBeVisible();
  pauseReadinessReturnsIdle = true;
  releasePauseReadiness?.();
  pauseReadinessGate = undefined;
  await expect(page.getByRole('button', { name: '继续当前 Agent' })).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toHaveCount(0);
  pauseReadinessReturnsIdle = false;
  await expect(activeProcess.getByText('已暂停，结果未返回')).toBeVisible();
  await expect(activeProcess).toHaveJSProperty('open', true);
  await expect(activeProcess.getByText('子智能体 · 已暂停，结果未返回')).toBeVisible();
  await expect(page.getByText('本轮没有生成回复')).toHaveCount(0);
  await expect(page.getByText('暂停请求确认前到达的正式事件。')).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: '继续当前 Agent' })).toBeVisible();
  await expect(page.locator('.agent-composer-actions .agent-send')).toHaveCount(1);
  await composer.fill('暂停后直接发送消息');
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await page.getByRole('button', { name: '发送消息' }).click();
  await expect(page.locator('.conversation-message.user').filter({ hasText: '暂停后直接发送消息' })).toBeVisible();
  await expect(page.getByLabel('消息投递队列').getByText('暂停后直接发送消息')).toHaveCount(0);
  await expect.poll(() => pausedDirectMessagePosts).toBe(1);
  const pausedMessageContent = page.locator('.conversation-message.user').filter({ hasText: '暂停后直接发送消息' }).locator('.conversation-message-content');
  await pausedMessageContent.evaluate(element => {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(element);
    selection?.removeAllRanges();
    selection?.addRange(range);
    element.dispatchEvent(new PointerEvent('pointerup', { bubbles: true }));
  });
  await expect(page.getByRole('button', { name: '添加到会话' })).toBeVisible();
  await page.getByRole('button', { name: '添加到会话' }).click();
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await page.getByRole('button', { name: '发送消息' }).click();
  await expect.poll(() => pausedAnnotationMessagePosts).toBe(1);
  await page.getByRole('button', { name: '继续当前 Agent' }).click();
  await expect(page.getByLabel('工具执行确认')).toBeVisible();
  await expect(page.getByRole('button', { name: '等待工具确认' })).toBeDisabled();
  await expect(page.locator('.agent-composer-actions .agent-send')).toHaveCount(1);
  await expect(page.getByText('查看工作目录')).toBeVisible();
  await page.getByLabel('工具确认理由').fill('测试中拒绝执行');
  await page.getByRole('button', { name: '拒绝整批' }).click();
  await expect.poll(() => confirmationDecision).toEqual({
    expected_pending_digest: 'batch-digest', accept: false, reason: '测试中拒绝执行',
  });
  await expect(page.getByLabel('工具执行确认')).toHaveCount(0);
  await expect(page.locator('.agent-composer-actions .agent-send')).toHaveCount(1);
  await expect(page.getByText('Agent 正在处理上一条消息或停止请求，请稍候')).toHaveCount(0);
  // A running agent MessageEvent is progress, not a final reply. It must
  // remain inside the active process until FinishAction or a native-confirmed
  // final MessageEvent arrives through the formal event feed.
  agentStream!.send(JSON.stringify({ type: 'delta', item_id: 'live-reply-before-idle', content: '回复正在汇总，原生会话仍在运行。' }));
  await expect(page.getByLabel('正在生成的回复')).toBeVisible();
  await expect(page.locator('.conversation-message.assistant').filter({ hasText: '回复正在汇总，原生会话仍在运行。' })).toHaveCount(0);
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-reply-before-idle', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'live-tool-result', content: '回复正在汇总，原生会话仍在运行。', final_reply: false, timestamp: new Date().toISOString() } },
  }));
  await expect(page.getByText('回复正在汇总，原生会话仍在运行。')).toBeVisible();
  await expect(page.locator('.conversation-message.assistant').filter({ hasText: '回复正在汇总，原生会话仍在运行。' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await expect(page.locator('.agent-workspace-conversation-running')).toBeVisible();
  agentStream!.send(JSON.stringify({
    type: 'event',
    event: { id: 'live-finish', event_type: 'COMPLETED', payload: { source: 'agent', parent_id: 'live-tool-result', event_name: 'FinishAction', content: longFinalReply, thought: '核对已经完成，下面给出最终结果。', summary: '整理最终结果', timestamp: new Date().toISOString() } },
  }));
  await expect(page.getByText('核对已经完成，下面给出最终结果。')).toHaveCount(0);
  await expect(page.getByText(/最终回复第 1 段/)).toHaveCount(1);
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(activeProcess.getByText('分析中', { exact: true })).toHaveCount(0);
  await expect(activeProcess).toHaveJSProperty('open', true);
  await expect(page.locator('.conversation-turn-status')).toHaveCount(0);
  await expect(page.getByLabel('会话实时状态')).toHaveCount(0);
  await expect.poll(() => historyPageRequests).toBeGreaterThan(0);
  await expect(page.getByText('运行中后台补全的较早历史')).toBeVisible();
  await expect(page.locator('.conversation-history-loading')).toHaveCount(0);
  historyPrefetchEnabled = false;
  await expectViewportAtLatest();
  await expect(page.getByText('核对已经完成，下面给出最终结果。')).toBeVisible();
  // A Runtime can return a formal terminal error after an abnormal main-loop
  // exit. Its Task descendants must also stop presenting as still running.
  modelIsResponding = true;
  await composer.fill('模拟主会话异常终止');
  await composer.press('Enter');
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  modelIsResponding = false;
  parentTurnFailed = true;
  await expect(page.getByText('本轮异常结束，结果未返回')).toBeVisible();
  await page.getByRole('button', { name: '1 个任务' }).click();
  const parentFailedSubagentRecord = page.getByLabel('general-purpose 任务详情');
  await expect(parentFailedSubagentRecord.getByText('主会话异常结束，结果未返回')).toBeVisible();
  await expect(parentFailedSubagentRecord.getByText('运行中', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(page.locator('.agent-workspace-conversation-running')).toHaveCount(0);
  await expect(page.getByText('Agent 已异常停止，本轮结果未返回。你可以继续发送消息；历史记录已保留。')).toHaveCount(0);
  await page.reload();
  await expect(page).toHaveURL(/\/agent\/conversations\/agent-conversation-streaming-1$/);
  await expect(page.getByRole('heading', { name: 'Fork · 检查工作目录' })).toBeVisible();
});

test('returning to a conversation completed in the background immediately restores its final result', async ({ page }) => {
  const now = new Date().toISOString();
  let terminal = false;
  let terminalEventReads = 0;
  const conversation = {
    id: 'background-complete-conversation', display_title: '后台完成', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, model_provider_id: null, model_name: null, reasoning_effort: null,
    execution_status: 'running', created_at: now, updated_at: now,
  };
  await page.route('**/api/v1/auth/me', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'background-complete-user', username: 'tester', role: 'USER', is_super_admin: false }),
  }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'background-complete-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now }) });
    if (path.endsWith('/runtime')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, message: null, updated_at: now }) });
    if (path.endsWith('/conversations') && request.method() === 'GET') return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [{ ...conversation, execution_status: terminal ? 'idle' : 'running' }], next_cursor: null }) });
    if (path.endsWith('/events')) {
      if (terminal) terminalEventReads += 1;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        events: [
          { id: 'background-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '请在后台完成', timestamp: now } },
          ...(terminal ? [{ id: 'background-finish', event_type: 'COMPLETED', payload: { source: 'agent', parent_id: 'background-user', event_name: 'FinishAction', content: '后台任务已完成。', timestamp: now } }] : []),
        ],
        next_cursor: terminal ? null : 'background-user',
      }) });
    }
    if (path.endsWith('/input-readiness')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(terminal
      ? { ready: true, execution_status: 'idle' }
      : { ready: false, execution_status: 'running' }) });
    if (path.endsWith('/work-directories')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] }) });
    if (path.endsWith('/workspace')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: { container_id: 'background-complete-runtime' }, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '未配置', note: '' } } }) });
    if (path.endsWith('/context')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: null, reasoning_effort: null }) });
    if (path.endsWith('/pending-confirmation')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
    if (path.endsWith('/capabilities')) return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));
  await page.route('**/api/v1/capabilities', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));

  await login(page);
  await page.goto('/agent/conversations/background-complete-conversation');
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  terminal = true;
  await page.waitForTimeout(100);
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
  });

  await expect.poll(() => terminalEventReads, { timeout: 1_500 }).toBeGreaterThan(0);
  await expect(page.getByText('后台任务已完成。'), { timeout: 1_500 }).toBeVisible();
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(page.getByText('正在同步上一轮结束状态…')).toHaveCount(0);
});

test('terminal reconciliation retries the latest event window when the durable reply arrives late', async ({ page }) => {
  const now = new Date().toISOString();
  let messageAccepted = false;
  let readinessReadsAfterSend = 0;
  let terminalLatestReads = 0;
  const conversation = {
    id: 'late-final-reply-conversation', display_title: '延迟落盘回复', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, execution_status: 'idle',
    model_provider_id: null, model_name: null, reasoning_effort: null,
    created_at: now, updated_at: now,
  };
  await page.route('**/api/v1/auth/me', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'late-final-reply-user', username: 'tester', role: 'USER', is_super_admin: false }),
  }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'late-final-reply-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now }) });
    if (path.endsWith('/runtime')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, message: null, updated_at: now }) });
    if (path.endsWith('/conversations') && request.method() === 'GET') return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [conversation], next_cursor: null }) });
    if (path.endsWith('/events')) {
      const eventUrl = new URL(request.url());
      const cursor = eventUrl.searchParams.get('cursor');
      const terminalWindow = messageAccepted && readinessReadsAfterSend >= 2 && !cursor;
      if (terminalWindow) terminalLatestReads += 1;
      const replyAvailable = terminalWindow && terminalLatestReads >= 2;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        events: replyAvailable ? [
          { id: 'late-final-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '等待最终回复', timestamp: now } },
          { id: 'late-final-assistant', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'late-final-user', content: '无需刷新即可显示的最终回复。', timestamp: now } },
        ] : [],
        next_cursor: replyAvailable ? 'late-final-assistant' : cursor,
        history_cursor: null,
      }) });
    }
    if (path.endsWith('/input-readiness')) {
      if (!messageAccepted) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ready: true, execution_status: 'idle' }) });
      readinessReadsAfterSend += 1;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(readinessReadsAfterSend === 1
        ? { ready: false, execution_status: 'running' }
        : { ready: true, execution_status: 'idle' }) });
    }
    if (path.endsWith('/messages') && request.method() === 'POST') {
      messageAccepted = true;
      return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ accepted: true, cursor: 'late-final-user' }) });
    }
    if (path.endsWith('/work-directories')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] }) });
    if (path.endsWith('/workspace')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: { container_id: 'late-final-reply-runtime' }, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '未配置', note: '' } } }) });
    if (path.endsWith('/context')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: null, reasoning_effort: null }) });
    if (path.endsWith('/pending-confirmation')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
    if (path.endsWith('/capabilities')) return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));
  await page.route('**/api/v1/capabilities', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));

  await login(page);
  await page.goto('/agent/conversations/late-final-reply-conversation');
  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('等待最终回复');
  await composer.press('Enter');

  await expect.poll(() => readinessReadsAfterSend).toBeGreaterThanOrEqual(2);
  await expect.poll(() => terminalLatestReads).toBeGreaterThanOrEqual(1);
  await expect(page.getByText('无需刷新即可显示的最终回复。'), { timeout: 3_000 }).toBeVisible();
  await expect(page.locator('.conversation-turn-status')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
});

test('background queue waits for a formal terminal event after stale readiness', async ({ page }) => {
  const now = new Date().toISOString();
  let terminalEventAvailable = false;
  let messagePosts = 0;
  const conversation = {
    id: 'background-queue-terminal-conversation', display_title: '后台队列终态确认', lifecycle: 'ACTIVE',
    streaming_callback_ready: true, write_available: true, model_provider_id: null, model_name: null, reasoning_effort: null,
    created_at: now, updated_at: now,
  };
  await page.route('**/api/v1/auth/me', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'background-queue-terminal-user', username: 'tester', role: 'USER', is_super_admin: false }),
  }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'background-queue-terminal-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now }) });
    if (path.endsWith('/runtime')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, message: null, updated_at: now }) });
    if (path.endsWith('/conversations') && request.method() === 'GET') return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [{ ...conversation, execution_status: terminalEventAvailable ? 'idle' : 'running' }], next_cursor: null }) });
    if (path.endsWith('/conversation-activity')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ running_binding_ids: [], conversations: [{ ...conversation, execution_status: terminalEventAvailable ? 'idle' : 'running' }] }) });
    if (path.endsWith('/events')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      events: [
        { id: 'background-queue-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '仍在后台运行的请求', timestamp: now } },
        ...(terminalEventAvailable ? [{ id: 'background-queue-finish', event_type: 'COMPLETED', payload: { source: 'agent', parent_id: 'background-queue-user', event_name: 'FinishAction', timestamp: now } }] : []),
      ],
      next_cursor: null,
    }) });
    if (path.endsWith('/input-readiness')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ready: true, execution_status: 'idle' }) });
    if (path.endsWith('/messages') && request.method() === 'POST') {
      messagePosts += 1;
      return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ accepted: true, cursor: 'background-queue-next-user' }) });
    }
    if (path.endsWith('/work-directories')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] }) });
    if (path.endsWith('/workspace')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: { container_id: 'background-queue-terminal-runtime' }, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '未配置', note: '' } } }) });
    if (path.endsWith('/context')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: null, reasoning_effort: null }) });
    if (path.endsWith('/pending-confirmation')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
    if (path.endsWith('/capabilities')) return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));
  await page.route('**/api/v1/capabilities', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));

  await login(page);
  await page.goto('/agent/conversations/background-queue-terminal-conversation');
  await page.getByLabel('发送 Agent 消息').fill('必须等待正式终态');
  await page.getByLabel('发送 Agent 消息').press('Enter');
  await expect(page.getByLabel('消息投递队列').getByText('必须等待正式终态')).toBeVisible();
  await page.goto('/agent');
  await page.waitForTimeout(250);
  expect(messagePosts).toBe(0);

  terminalEventAvailable = true;
  await page.reload();
  await expect.poll(() => messagePosts, { timeout: 1_500 }).toBe(1);
});

test('terminal readiness without a formal result keeps reconciliation non-blocking', async ({ page }) => {
  const now = new Date().toISOString();
  let terminal = false;
  let messagePosts = 0;
  const conversation = {
    id: 'missing-terminal-conversation', display_title: '缺失终态', lifecycle: 'ACTIVE',
    streaming_callback_ready: false, write_available: true, model_provider_id: null, model_name: null, reasoning_effort: null,
    created_at: now, updated_at: now,
  };
  await page.route('**/api/v1/auth/me', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ id: 'missing-terminal-user', username: 'tester', role: 'USER', is_super_admin: false }),
  }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'missing-terminal-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now }) });
    if (path.endsWith('/runtime')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, message: null, updated_at: now }) });
    if (path.endsWith('/conversations') && request.method() === 'GET') return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [conversation], next_cursor: null }) });
    if (path.endsWith('/events')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      events: [{ id: 'missing-terminal-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: 'OpenHands 没有返回正式结果', timestamp: now } }],
      next_cursor: null,
    }) });
    if (path.endsWith('/input-readiness')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(terminal
      ? { ready: true, execution_status: 'idle' }
      : { ready: false, execution_status: 'running' }) });
    if (path.endsWith('/work-directories')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] }) });
    if (path.endsWith('/workspace')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: { container_id: 'missing-terminal-runtime' }, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '未配置', note: '' } } }) });
    if (path.endsWith('/context')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: null, reasoning_effort: null }) });
    if (path.endsWith('/pending-confirmation')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
    if (path.endsWith('/capabilities')) return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    if (path.endsWith('/messages') && request.method() === 'POST') {
      messagePosts += 1;
      return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ accepted: true, cursor: 'unexpected-message' }) });
    }
    return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));
  await page.route('**/api/v1/capabilities', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));

  await login(page);
  await page.goto('/agent/conversations/missing-terminal-conversation');
  const composer = page.getByLabel('发送 Agent 消息');
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toBeVisible();
  await composer.fill('同步期间不得自动发送');
  await composer.press('Enter');
  await expect(page.getByLabel('消息投递队列').getByText('同步期间不得自动发送')).toBeVisible();

  terminal = true;
  await page.reload();
  // Native readiness owns whether new input is accepted. The transcript may
  // retain running presentation only during the bounded final-event recovery,
  // then settles without blocking the composer.
  await expect(page.getByRole('button', { name: '发送消息' })).toBeVisible();
  await expect(page.getByRole('button', { name: '正在同步会话结束' })).toHaveCount(0);
  await expect(page.getByText('OpenHands 已结束，本轮未返回正式结果。你可以继续发送消息；同步期间排队的消息需要确认后重新编辑。')).toHaveCount(0);
  await expect(composer).toBeEnabled();
  await expect(page.locator('.agent-workspace-conversation-running')).toHaveCount(0);
  await expect(page.getByLabel('消息投递队列').getByText('同步期间不得自动发送')).toBeVisible();
  await expect.poll(() => messagePosts).toBe(0);
});

test('each user message can be edited and replaced on its active branch', async ({ page }) => {
  let rewritten = false;
  let releaseRewrite: (() => void) | undefined;
  let rerunPayload: Record<string, unknown> | undefined;
  const originalContent = '需要重新思考的问题';
  const attachedReport = { filename: '审计报告.pdf', mime_type: 'application/pdf', byte_size: 128, path: '/runtime/workspace/project/uploads/rethink-report.pdf' };
  const referencedFile = { path: '/runtime/workspace/project/审计报告.md', kind: 'file', display_name: '审计报告.md' };
  const events = (currentRewrite = rewritten) => currentRewrite ? [
    { id: 'earlier-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '更早的问题', timestamp: '2026-08-28T10:00:00Z' } },
    { id: 'earlier-answer', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'earlier-user', content: '更早的回答', timestamp: '2026-08-28T10:00:01Z' } },
    { id: 'rethink-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'earlier-answer', content: originalContent, model_change: { from: '旧模型', to: '新模型' }, attachments: [attachedReport], workspace_references: [referencedFile], timestamp: '2026-08-28T10:00:03Z' } },
    { id: 'rethink-answer', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'rethink-user', content: '新的回答', timestamp: '2026-08-28T10:00:04Z' } },
  ] : [
    { id: 'earlier-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '更早的问题', timestamp: '2026-08-28T10:00:00Z' } },
    { id: 'earlier-answer', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'earlier-user', content: '更早的回答', timestamp: '2026-08-28T10:00:01Z' } },
    { id: 'original-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'earlier-answer', content: originalContent, attachments: [attachedReport], workspace_references: [referencedFile], timestamp: '2026-08-28T10:00:02Z' } },
    { id: 'old-answer', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'original-user', content: '不应保留的旧回答', timestamp: '2026-08-28T10:00:03Z' } },
  ];
  let includeLateOldBranchEvent = false;
  let lateOldBranchEventWasRead = false;
  let eventsReadAfterRewrite = false;
  // The old branch is omitted from the later bounded window. Its child arrives
  // alone, so the rewrite tombstone must reject it without rediscovering parent.
  const lateOldBranchEvent = { id: 'late-old-continue', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'original-user', content: '继续', timestamp: '2026-08-28T10:00:04Z' } };
  await page.route('**/api/v1/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'rethink-user', username: 'tester', role: 'USER', is_super_admin: false }) }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'rethink-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: new Date().toISOString() }) });
    if (path.endsWith('/runtime')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, message: null, updated_at: new Date().toISOString() }) });
    if (path.endsWith('/conversations') && request.method() === 'GET') return route.fulfill({ json: { items: [
      { id: 'rethink-conversation', display_title: '重新思考' },
      { id: 'other-conversation', display_title: '另一条会话' },
    ].map(item => ({ ...item, lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, model_provider_id: null, model_name: null, reasoning_effort: null, created_at: new Date().toISOString(), updated_at: new Date().toISOString() })), next_cursor: null } });
    if (path.endsWith('/other-conversation/events')) return route.fulfill({ json: { events: [], next_cursor: null } });
    if (path.endsWith('/events')) {
      const staleAfterRewrite = rewritten && !eventsReadAfterRewrite;
      const currentEvents = events(staleAfterRewrite ? false : undefined);
      const projectedEvents = includeLateOldBranchEvent ? [...currentEvents, lateOldBranchEvent] : currentEvents;
      eventsReadAfterRewrite ||= rewritten;
      lateOldBranchEventWasRead ||= includeLateOldBranchEvent;
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ events: projectedEvents, next_cursor: null }) });
    }
    if (path.endsWith('/input-readiness')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ready: true, execution_status: 'idle' }) });
    if (path.endsWith('/work-directories')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] }) });
    if (path.endsWith('/workspace')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: { container_id: 'single-runtime' }, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '未配置', note: '' } } }) });
    if (path.endsWith('/context')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: null, reasoning_effort: null }) });
    if (path.endsWith('/pending-confirmation')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
    if (path.endsWith('/original-user/rerun') && request.method() === 'POST') {
      rerunPayload = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
      await new Promise<void>(resolve => { releaseRewrite = resolve; });
      rewritten = true;
      return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ accepted: true, cursor: 'rethink-user', event_id: 'rethink-user' }) });
    }
    return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));

  await login(page);
  await page.setViewportSize({ width: 1440, height: 600 });
  await page.goto('/agent/conversations/rethink-conversation');
  await expect(page.getByText('不应保留的旧回答', { exact: true })).toBeVisible();
  await expect(page.locator('[data-user-event-id="original-user"]')).toContainText('审计报告.pdf');
  await expect(page.locator('[data-user-event-id="original-user"]')).toContainText('审计报告.md');
  const rewriteButtons = page.getByRole('button', { name: '编辑并重新思考' });
  await expect(rewriteButtons).toHaveCount(2);
  const earlierMessage = page.locator('[data-user-event-id="earlier-user"]');
  await earlierMessage.hover();
  await earlierMessage.getByRole('button', { name: '编辑并重新思考' }).click();
  await expect(page.getByLabel('编辑已发送消息')).toHaveValue('更早的问题');
  await page.getByLabel('编辑已发送消息').press('Escape');
  await page.locator('[data-user-event-id="original-user"]').getByRole('button', { name: '编辑并重新思考' }).evaluate(button => (button as HTMLButtonElement).click());
  await expect(page.locator('.conversation-message-edit')).toBeVisible();
  const rewriteEditor = page.getByLabel('编辑已发送消息');
  await expect(rewriteEditor).toBeFocused();
  await expect.poll(() => rewriteEditor.evaluate(editor => ({
    start: (editor as HTMLTextAreaElement).selectionStart,
    end: (editor as HTMLTextAreaElement).selectionEnd,
  }))).toEqual({ start: '需要重新思考的问题'.length, end: '需要重新思考的问题'.length });
  const rewriteForm = page.locator('.conversation-message-edit');
  const rewriteSurface = page.locator('.conversation-surface');
  await rewriteEditor.fill('第一行\n第二行\n第三行\n第四行\n第五行');
  await expect.poll(async () => {
    const form = await rewriteForm.boundingBox();
    const surface = await rewriteSurface.boundingBox();
    return Boolean(form && surface && form.y + form.height <= surface.y + surface.height);
  }).toBe(true);
  await rewriteEditor.fill(Array.from({ length: 9 }, (_, index) => `第${index + 1}行`).join('\n'));
  await expect.poll(() => rewriteEditor.evaluate(editor => {
    const textarea = editor as HTMLTextAreaElement;
    return textarea.scrollHeight <= 240 && getComputedStyle(textarea).overflowY === 'hidden';
  })).toBe(true);
  await rewriteEditor.fill(Array.from({ length: 11 }, (_, index) => `第${index + 1}行`).join('\n'));
  await expect.poll(() => rewriteEditor.evaluate(editor => {
    const textarea = editor as HTMLTextAreaElement;
    return textarea.clientHeight === 240 && textarea.scrollHeight > textarea.clientHeight && getComputedStyle(textarea).overflowY === 'auto';
  })).toBe(true);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  await rewriteEditor.press('Escape');
  await expect(page.locator('.conversation-message-edit')).toHaveCount(0);
  await expect(page.getByText('需要重新思考的问题', { exact: true })).toBeVisible();
  await expect(page.getByText('不应保留的旧回答', { exact: true })).toBeVisible();
  expect(releaseRewrite).toBeUndefined();
  expect(rerunPayload).toBeUndefined();

  await page.locator('[data-user-event-id="original-user"]').getByRole('button', { name: '编辑并重新思考' }).evaluate(button => (button as HTMLButtonElement).click());
  await expect(rewriteEditor).toBeFocused();
  await expect(rewriteEditor).toHaveValue('需要重新思考的问题');
  await rewriteEditor.fill('修改后的');
  await rewriteEditor.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 229, isComposing: true });
  await expect(rewriteEditor).toHaveValue('修改后的');
  expect(releaseRewrite).toBeUndefined();
  await rewriteEditor.press('Shift+Enter');
  await rewriteEditor.type('问题');
  await expect(rewriteEditor).toHaveValue('修改后的\n问题');
  expect(releaseRewrite).toBeUndefined();
  await rewriteEditor.fill(`  ${originalContent}  `);
  await rewriteEditor.press('Enter');
  await expect(page.getByText('更早的问题', { exact: true })).toBeVisible();
  await expect(page.getByText('更早的回答', { exact: true })).toBeVisible();
  await expect(page.getByText('不应保留的旧回答', { exact: true })).toHaveCount(0);
  const rewrittenMessage = page.locator('.conversation-message.user').filter({ hasText: originalContent });
  await expect(rewrittenMessage).toBeVisible();
  await rewrittenMessage.evaluate(element => { (element as HTMLElement).dataset.optimisticIdentity = 'stable'; });
  await expect(page.getByRole('button', { name: '正在重新思考' })).toBeDisabled();
  await expect(page.getByRole('button', { name: '暂停当前 Agent' })).toHaveCount(0);
  await expect(page.locator('.conversation-turn-status')).toHaveText('正在重新思考');
  await expect.poll(() => Boolean(releaseRewrite)).toBe(true);
  expect(rerunPayload).toMatchObject({
    content: `  ${originalContent}  `,
    attachments: [attachedReport],
    workspace_references: [referencedFile],
  });
  await expect(page.locator('[data-user-event-id^="pending-rewrite:"]')).toContainText('审计报告.pdf');
  await expect(page.locator('[data-user-event-id^="pending-rewrite:"]')).toContainText('审计报告.md');
  if (!releaseRewrite) throw new Error('Expected rerun request');
  releaseRewrite();
  await expect(page.getByText('新的回答', { exact: true })).toBeVisible();
  await expect.poll(() => eventsReadAfterRewrite).toBe(true);
  await expect(rewrittenMessage).toHaveCount(1);
  await expect(rewrittenMessage).toHaveAttribute('data-optimistic-identity', 'stable');
  await expect(page.locator('.conversation-model-change')).toContainText('模型已从 旧模型 更改为 新模型');
  includeLateOldBranchEvent = true;
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect.poll(() => lateOldBranchEventWasRead).toBe(true);
  await expect(page.getByText('继续', { exact: true })).toHaveCount(0);
  await expect(page.getByText('不应保留的旧回答', { exact: true })).toHaveCount(0);
  await expect(page.locator('[data-user-event-id="rethink-user"]')).toContainText('审计报告.pdf');
  await expect(page.locator('[data-user-event-id="rethink-user"]')).toContainText('审计报告.md');

  await page.getByRole('button', { name: '另一条会话', exact: true }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/other-conversation$/);
  await expect(rewrittenMessage).toHaveCount(0);
  await page.getByRole('button', { name: '重新思考', exact: true }).click();
  await expect(page.getByText('新的回答', { exact: true })).toBeVisible();
  await expect(rewrittenMessage).toHaveCount(1);
  await expect(page.locator('[data-user-event-id="original-user"]')).toHaveCount(0);
  await expect(page.getByText('继续', { exact: true })).toHaveCount(0);
});

test('selected conversation text is sent and rendered as a compact reference card', async ({ page }) => {
  const now = new Date().toISOString();
  const selectedText = '这段内容只能作为会话引用卡片显示';
  const generatedImageLabel = '附件交互示意图';
  let sentPayload: Record<string, unknown> | undefined;
  const annotations: Array<Record<string, unknown>> = [];
  const events = () => [
    { id: 'reference-source-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '请给出可引用的建议', timestamp: now } },
    { id: 'reference-source-assistant', event_type: 'MESSAGE', payload: { source: 'agent', parent_id: 'reference-source-user', content: `${selectedText}\n\n[${generatedImageLabel}](assets/attachment-interaction-preview.svg)`, timestamp: now } },
    ...(sentPayload ? (() => {
      const content = `FlowWeave message context (JSON):\n\n---FLOWWEAVE_MESSAGE_CONTEXT_V5---\n${JSON.stringify({ version: 5, reference_materials: sentPayload.references ?? [], collaboration_annotations: sentPayload.annotations ?? [], current_user_request: { content: '请据此继续' } })}`;
      return [{ id: 'reference-target-user', event_type: 'MESSAGE', payload: { source: 'user', parent_id: 'reference-source-assistant', content, display_content: content, timestamp: now } }];
    })() : []),
  ];
  await page.route('**/api/v1/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'reference-user', username: 'tester', role: 'USER', is_super_admin: false }) }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'reference-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now }) });
    if (path.endsWith('/runtime')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, updated_at: now }) });
    if (path.endsWith('/conversations/reference-conversation')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'reference-conversation', display_title: '引用会话', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, model_provider_id: null, model_name: null, reasoning_effort: null, created_at: now, updated_at: now }) });
    if (path.endsWith('/conversations') && request.method() === 'GET') return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [{ id: 'reference-conversation', display_title: '引用会话', lifecycle: 'ACTIVE', streaming_callback_ready: true, write_available: true, model_provider_id: null, model_name: null, reasoning_effort: null, created_at: now, updated_at: now }], next_cursor: null }) });
    if (path.endsWith('/events')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ events: events(), next_cursor: null }) });
    if (path.endsWith('/annotations') && request.method() === 'GET') return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(annotations) });
    if (path.endsWith('/annotations') && request.method() === 'POST') {
      const body = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
      const annotation = { id: `annotation-${annotations.length + 1}`, anchor_kind: body.anchor_kind, anchor: body.anchor, comment: body.comment, status: 'OPEN', created_at: now, updated_at: now };
      annotations.push(annotation);
      return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(annotation) });
    }
    if (path.includes('/attachments/uploads') && request.method() === 'POST' && !path.endsWith('/complete')) return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ upload_id: 'reference-upload', chunk_size: 262_144, uploaded_parts: [] }) });
    if (path.includes('/attachments/uploads') && request.method() === 'PUT') return route.fulfill({ status: 200 });
    if (path.includes('/attachments/uploads') && path.endsWith('/complete') && request.method() === 'POST') return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ filename: '参考图.png', mime_type: 'image/png', byte_size: 8, path: '/runtime/workspace/project/uploads/参考图.png' }) });
    if (path.endsWith('/input-readiness')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ready: true, execution_status: 'idle' }) });
    if (path.endsWith('/workspace/file')) return route.fulfill({ status: 200, contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="32"><rect width="48" height="32" fill="#4d9a68"/></svg>' });
    if (path.endsWith('/work-directories')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] }) });
    if (path.endsWith('/workspace')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: { container_id: 'single-runtime' }, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '未配置', note: '' } } }) });
    if (path.endsWith('/context')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: null, reasoning_effort: null }) });
    if (path.endsWith('/pending-confirmation')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
    if (path.endsWith('/messages') && request.method() === 'POST') {
      sentPayload = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
      return route.fulfill({ status: 202, contentType: 'application/json', body: JSON.stringify({ accepted: true, cursor: 'reference-target-user' }) });
    }
    if (path.endsWith('/capabilities')) return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));
  await page.route('**/api/v1/capabilities', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));

  await page.goto('/');
  await page.evaluate(() => {
    localStorage.removeItem('flowweave-workbench');
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith('flowweave.agent.') || key.startsWith('flowweave.node-session.')) sessionStorage.removeItem(key);
    }
  });
  await page.goto('/agent/conversations/reference-conversation');
  const source = page.locator('[data-conversation-event-id="reference-source-assistant"]');
  await expect(source).toContainText(selectedText);
  const generatedImage = source.getByRole('button', { name: `预览图片：${generatedImageLabel}` });
  await expect(generatedImage).toBeVisible();
  await expect(generatedImage.locator('img')).toHaveAttribute('src', /workspace\/file/);
  await generatedImage.click();
  await expect(page.getByRole('dialog', { name: '文件预览' })).toBeVisible();
  await page.getByRole('button', { name: '关闭文件预览' }).click();
  await source.evaluate((element, text) => {
    const content = [...element.querySelectorAll('p')].find(item => item.textContent === text);
    if (!content?.firstChild || !content.lastChild) throw new Error('Expected assistant message content');
    const selection = window.getSelection();
    selection?.setBaseAndExtent(content.lastChild, content.lastChild.textContent?.length ?? 0, content.firstChild, 0);
    const surface = element.closest('.conversation-surface');
    if (!surface) throw new Error('Expected conversation surface');
    surface.dispatchEvent(new PointerEvent('pointerup', { bubbles: true }));
  }, selectedText);
  await expect(page.getByRole('button', { name: '添加到会话' })).toBeVisible();
  await page.getByRole('button', { name: '添加到会话' }).click();
  const resourceTags = page.getByLabel('已添加的附件和会话引用');
  await expect(resourceTags).toHaveCount(1);
  const conversationReference = resourceTags.locator('.agent-conversation-reference');
  await expect(conversationReference).toHaveCount(1);
  await expect(conversationReference.getByRole('button', { name: '会话引用 1', exact: true })).toBeVisible();
  await expect(conversationReference.getByRole('button', { name: '移除会话引用 1', exact: true })).toHaveCSS('border-top-left-radius', '6px');
  const commentCard = page.getByRole('dialog', { name: '会话引用 1 详情' });
  await expect(commentCard).toBeVisible();
  const commentInput = commentCard.getByLabel('编辑注释评论');
  await expect(commentInput).toHaveCSS('border-top-style', 'solid');
  await commentInput.fill('请重点核对这段建议');
  await commentCard.getByRole('button', { name: '定位原文' }).click();
  await expect(source).toBeInViewport();
  await page.getByLabel('发送 Agent 消息').fill('请据此继续');
  await page.getByRole('button', { name: '发送消息' }).click();
  await expect.poll(() => sentPayload).toMatchObject({
    content: '请据此继续',
  });
  const sentMessage = page.locator('.conversation-message.user').filter({ hasText: '请据此继续' });
  await expect(sentMessage).toHaveCount(1);
  await expect(sentMessage).toContainText('请据此继续');
  await expect(sentMessage).toContainText('会话引用 1');
});

test('Agent workspace groups toggle their conversation lists', async ({ page }) => {
  const now = new Date().toISOString();
  await page.route('**/api/v1/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'collapsible-user', username: 'tester', role: 'USER', is_super_admin: false, can_use_agent_sessions: true }) }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'collapsible-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: now }) });
    if (path.endsWith('/session-configuration')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ capability_version_ids: [], credential_ids: [] }) });
    if (path.endsWith('/runtime')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, updated_at: now }) });
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      const workDirectoryId = new URL(request.url()).searchParams.get('work_directory_id');
      const items = [
        { id: 'root-conversation', display_title: '根会话', lifecycle: 'ACTIVE', streaming_callback_ready: true, created_at: now, updated_at: now },
        { id: 'project-conversation', display_title: '项目会话', lifecycle: 'ACTIVE', streaming_callback_ready: true, work_directory_id: 'project-directory', created_at: now, updated_at: now },
      ].filter(item => (item.work_directory_id ?? null) === workDirectoryId);
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items, next_cursor: null }) });
    }
    if (path.endsWith('/work-directories')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [{ id: 'project-directory', display_name: 'ai-playbook', state: 'ACTIVE', current_version: { id: 'project-directory-v1', version: 1, selected_paths: ['ai-playbook'], working_directory: '/runtime/workspace/project/ai-playbook' } }] }) });
    if (path.endsWith('/workspace')) return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: { container_id: 'single-runtime' }, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '未配置', note: '' } } }) });
    if (path.endsWith('/capabilities')) return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    return route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));
  await page.route('**/api/v1/capabilities', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));

  await page.goto('/agent');
  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('保留中的草稿');
  const homeButton = page.getByRole('button', { name: '主页', exact: true });
  await homeButton.click();
  await expect(page).toHaveURL(/\/agent$/);
  await expect(page.locator('.agent-workbench-app-shell')).toHaveClass(/conversation-rail-collapsed/);
  await expect(page.locator('.agent-workbench-rail')).toBeHidden();
  await page.locator('.agent-workbench-app-shell').evaluate(async shell => {
    await Promise.all(shell.getAnimations().map(animation => animation.finished));
  });
  const collapsedLayout = await page.locator('.agent-workbench-app-shell').evaluate(shell => {
    const nav = shell.querySelector<HTMLElement>('.agent-workbench-app-nav');
    const main = shell.querySelector<HTMLElement>('.agent-workbench-main');
    if (!nav || !main) throw new Error('Expected Agent navigation and conversation regions');
    const tab = main.querySelector<HTMLElement>('.agent-conversation-tabs');
    if (!tab) throw new Error('Expected conversation tab strip');
    const navBox = nav.getBoundingClientRect();
    const mainBox = main.getBoundingClientRect();
    const tabBox = tab.getBoundingClientRect();
    return { navRight: navBox.right, mainLeft: mainBox.left, tabLeft: tabBox.left };
  });
  expect(collapsedLayout.mainLeft).toBeLessThanOrEqual(collapsedLayout.navRight + 1);
  expect(collapsedLayout.tabLeft).toBeLessThanOrEqual(collapsedLayout.mainLeft + 15);
  await expect(page.locator('.agent-workbench-app-shell')).toHaveCSS('transition-property', /grid-template-columns/);
  await expect(page.locator('.agent-workspace-drawer')).toHaveCSS('transition-property', /width/);
  await expect(composer).toHaveValue('保留中的草稿');
  await homeButton.click();
  await expect(page.locator('.agent-workbench-app-shell')).not.toHaveClass(/conversation-rail-collapsed/);
  await expect(page.locator('.agent-workbench-rail')).toBeVisible();
  await expect(composer).toHaveValue('保留中的草稿');
  const rootGroup = page.locator('.agent-workspace-group').filter({ hasText: '根工作区' });
  const projectGroup = page.locator('.agent-workspace-group').filter({ hasText: 'ai-playbook' });
  const rootToggle = rootGroup.locator('.agent-workspace-group-toggle');
  const projectToggle = projectGroup.locator('.agent-workspace-group-toggle');

  const rootConversation = rootGroup.getByRole('button', { name: '根会话' });
  await expect(rootConversation).toBeVisible();
  await expect(rootConversation).toHaveCSS('height', '38px');
  await rootToggle.click();
  await expect(rootToggle).toHaveAttribute('aria-expanded', 'false');
  await expect(rootGroup.getByRole('button', { name: '根会话' })).toBeHidden();
  await expect(projectGroup).not.toHaveCSS('transition-property', /margin/);
  // The preceding collapse can still move this row during its animation.
  // Locator.click waits for a stable target before sending the pointer event.
  await projectToggle.click();
  await expect(projectToggle).toHaveAttribute('aria-expanded', 'false');
  await expect(projectGroup.getByRole('button', { name: '项目会话' })).toBeHidden();
  await projectToggle.click();
  await expect(projectGroup.getByRole('button', { name: '项目会话' })).toBeVisible();
  await rootToggle.click();
  await expect(rootGroup.getByRole('button', { name: '根会话' })).toBeVisible();

  await expect(projectGroup.getByRole('button', { name: '项目会话' })).toBeVisible();
  await projectToggle.click();
  await expect(projectToggle).toHaveAttribute('aria-expanded', 'false');
  await expect(projectGroup.getByRole('button', { name: '项目会话' })).toBeHidden();
  await projectToggle.click();
  await expect(projectGroup.getByRole('button', { name: '项目会话' })).toBeVisible();

  const sidebar = page.locator('.agent-workbench-list');
  await sidebar.evaluate(element => {
    const root = element.querySelector<HTMLElement>('[data-workspace-group-id="root"]');
    if (!root) throw new Error('Expected root workspace group');
    for (let index = 0; index < 40; index += 1) {
      const row = document.createElement('button');
      row.type = 'button';
      row.textContent = `额外会话 ${index + 1}`;
      row.style.height = '38px';
      root.querySelector('.agent-workspace-group-content')?.append(row);
    }
    const spacer = document.createElement('div');
    spacer.style.height = '800px';
    element.append(spacer);
  });
  await sidebar.evaluate(element => {
    const project = element.querySelector<HTMLElement>('[data-workspace-group-id="project-directory"]');
    if (!project) throw new Error('Expected project workspace group');
    element.scrollTop = Math.max(0, project.offsetTop - element.offsetTop - 300);
  });
  await expect.poll(() => sidebar.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
  await expect(projectToggle).toBeInViewport();
  const topBeforeCollapse = await projectGroup.evaluate(element => element.getBoundingClientRect().top);
  await projectToggle.click();
  await expect(projectToggle).toHaveAttribute('aria-expanded', 'false');
  await expect.poll(() => projectGroup.evaluate(element => element.getBoundingClientRect().top)).toBeCloseTo(topBeforeCollapse, 0);
  await projectToggle.click();
  await expect(projectToggle).toHaveAttribute('aria-expanded', 'true');
  await expect.poll(() => projectGroup.evaluate(element => element.getBoundingClientRect().top)).toBeCloseTo(topBeforeCollapse, 0);
});

test('Agent new session keeps full capabilities and can create an explicit workspace', async ({ page }) => {
  const directories: Array<Record<string, unknown>> = [];
  const conversations: Array<Record<string, unknown>> = [];
  const terminalInstanceIds: string[] = [];
  const terminalAttachCounts = new Map<string, number>();
  const destroyedTerminalIds: string[] = [];
  const workspaceScopeRequests: Array<{ bindingId: string | null; workDirectoryId: string | null }> = [];
  let bootstrapPayload: Record<string, unknown> | null = null;
  let attachmentUploads = 0;
  const defaultCapabilities = [
    { id: 'cap-skill', capability_type: 'SKILL', capability_key: 'lark-sheets', digest: 'skill-digest' },
    { id: 'cap-plugin', capability_type: 'PLUGIN', capability_key: 'lark-tools', digest: 'plugin-digest' },
    { id: 'cap-mcp', capability_type: 'MCP', capability_key: 'lark-docs', digest: 'mcp-digest' },
  ];

  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.routeWebSocket('**/agent-workspaces/**/terminal*', socket => {
    const terminalId = new URL(socket.url()).searchParams.get('terminal_instance_id');
    if (terminalId) {
      terminalInstanceIds.push(terminalId);
      terminalAttachCounts.set(terminalId, (terminalAttachCounts.get(terminalId) ?? 0) + 1);
      socket.send(`screen-${terminalId.slice(0, 8)}\r\n$ `);
    }
  });
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path.endsWith('/default')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        id: 'fr58-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: new Date().toISOString(),
      }) });
      return;
    }
    if (path.endsWith('/capabilities') && request.method() === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(defaultCapabilities) });
      return;
    }
    if (path.endsWith('/runtime')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        state: 'ACTIVE', write_available: true, message: null, updated_at: new Date().toISOString(),
      }) });
      return;
    }
    if (path.endsWith('/work-directories') && request.method() === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' },
        items: directories,
      }) });
      return;
    }
    if (path.endsWith('/work-directories') && request.method() === 'POST') {
      const payload = JSON.parse(request.postData() ?? '{}') as { display_name: string; selected_paths: string[] };
      const directory = {
        id: 'fr58-frontend', display_name: payload.display_name, state: 'ACTIVE',
        current_version: {
          id: 'fr58-frontend-v1', version: 1, selected_paths: payload.selected_paths,
          working_directory: '/runtime/workspace/project/frontend',
        },
      };
      directories.unshift(directory);
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(directory) });
      return;
    }
    if (path.endsWith('/workspace')) {
      workspaceScopeRequests.push({
        bindingId: url.searchParams.get('binding_id'),
        workDirectoryId: url.searchParams.get('work_directory_id'),
      });
      if (url.searchParams.has('binding_id') && url.searchParams.has('work_directory_id')) {
        await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ error: { code: 'AGENT_WORKSPACE_SCOPE_CONFLICT', message: '不能同时指定会话与工作目录' } }) });
        return;
      }
      const scoped = url.searchParams.has('work_directory_id') || url.searchParams.has('binding_id');
      const workingDirectory = scoped ? '/runtime/workspace/project/frontend' : '/runtime/workspace/project';
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        root: '/runtime/workspace/project',
        scope: scoped ? { kind: 'WORK_DIRECTORY', id: 'fr58-frontend', display_name: '前端工作区' } : { kind: 'ROOT', display_name: '根工作区' },
        working_directory: workingDirectory,
        work_directory: scoped ? directories[0] ?? null : null,
        files: scoped ? [
          { path: '/runtime/workspace/project/frontend/src', kind: 'directory', size: 0 },
          { path: '/runtime/workspace/project/frontend/src/app.ts', kind: 'file', size: 36 },
        ] : [
          { path: '/runtime/workspace/project/backend', kind: 'directory', size: 0 },
          { path: '/runtime/workspace/project/frontend', kind: 'directory', size: 0 },
          { path: '/runtime/workspace/project/frontend/src', kind: 'directory', size: 0 },
          { path: '/runtime/workspace/project/frontend/src/app.ts', kind: 'file', size: 36 },
        ],
        repositories: [{ path: workingDirectory, branch: 'main', head: 'abcdef123456', remote: 'ssh://git.example.test/product.git' }],
        runtime: { container_id: '2fae71c74c89' },
        ide: { workspace_path: workingDirectory, gateway: { supported: true, status: '可通过 SSH 连接', note: '在 JetBrains Gateway 中选择 SSH，并打开以下宿主机目录。', transport: 'SSH_REMOTE', host: 'dev.flowweave.test', port: 2222, user: 'flowweave', path: `/srv/flowweave/workspaces/.agent-workspaces/platform-default/workspace/project${scoped ? '/frontend' : ''}`, ssh_command: 'ssh -p 2222 flowweave@dev.flowweave.test' } },
      }) });
      return;
    }
    if (path.endsWith('/workspace/file')) {
      await route.fulfill({ status: 200, contentType: 'text/plain', body: 'export const app = true;\n' });
      return;
    }
    if (path.endsWith('/attachments') && request.method() === 'POST') {
      attachmentUploads += 1;
      const pasted = attachmentUploads === 2;
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({
        filename: pasted ? '需求说明.md' : '需求.png', mime_type: pasted ? 'text/markdown' : 'image/png', byte_size: 4,
        path: `/runtime/workspace/project/uploads/0123456789abcdef0123456789abcdef-${pasted ? '需求说明.md' : '需求.png'}`,
        image_data_url: pasted ? null : 'data:image/png;base64,iVBORw==',
      }) });
      return;
    }
    if (path.endsWith('/conversations') && request.method() === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(conversations) });
      return;
    }
    if (path.endsWith('/conversations') && request.method() === 'POST') {
      bootstrapPayload = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
      const conversation = {
        id: 'fr58-conversation', display_title: '实现前端工作区', title_state: 'PENDING', lifecycle: 'ACTIVE',
        model_provider_id: bootstrapPayload.model_provider_id, model_name: bootstrapPayload.model_name,
        reasoning_effort: bootstrapPayload.reasoning_effort, work_directory_id: 'fr58-frontend',
        work_directory_version_id: 'fr58-frontend-v1', working_directory: '/runtime/workspace/project/frontend',
        streaming_callback_ready: true, created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
      };
      conversations.unshift(conversation);
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ conversation, accepted: true, cursor: 'fr58-user' }) });
      return;
    }
    if (path.endsWith('/events')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ events: [], next_cursor: null }) });
      return;
    }
    if (path.endsWith('/pending-confirmation')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
      return;
    }
    if (path.endsWith('/context')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: 'gpt-pro', reasoning_effort: 'low' }) });
      return;
    }
    const terminalMatch = path.match(/\/terminals\/([^/]+)$/);
    if (terminalMatch && request.method() === 'DELETE') {
      destroyedTerminalIds.push(decodeURIComponent(terminalMatch[1]));
      await route.fulfill({ status: 204 });
      return;
    }
    await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/capabilities', route => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify([
      { id: 'cap-skill', capability_type: 'SKILL', capability_key: 'lark-sheets', description: '创建和操作飞书电子表格', filename: 'lark-sheets.zip', is_latest: true, document: {} },
      { id: 'cap-plugin', capability_type: 'PLUGIN', capability_key: 'lark-tools', description: '飞书工具集', filename: 'lark-tools.zip', is_latest: true, document: { contributions: { commands: ['summarize'], skills: ['lark-notes'] } } },
      { id: 'cap-mcp', capability_type: 'MCP', capability_key: 'lark-docs', description: '查询飞书文档', filename: 'lark-docs.json', is_latest: true, document: {} },
    ]),
  }));

  const providers = [{
    id: 'provider-default', name: '默认供应商', connection_state: 'CONNECTED',
    models: [{ model_name: 'gpt-default', enabled: true, is_default: true }],
  }, {
    id: 'provider-pro', name: '专业供应商', connection_state: 'CONNECTED',
    models: [{ model_name: 'gpt-pro', enabled: true, is_default: true, default_reasoning_effort: 'high', supported_reasoning_efforts: ['low', 'high'] }],
  }];
  await page.route('**/api/v1/model-providers', async route => {
    if (route.request().method() === 'POST') {
      const created = {
        id: 'provider-new', connection_state: 'CONNECTED',
        ...route.request().postDataJSON(),
      };
      providers.unshift(created);
      await route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify(created) });
      return;
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(providers) });
  });

  await login(page);
  await page.getByRole('button', { name: 'Agent 会话' }).click();
  await page.getByRole('button', { name: '新增工作区', exact: true }).click();
  const creator = page.getByRole('dialog', { name: '新增工作区' });
  await expect(creator).toBeVisible();
  await expect(creator.getByRole('tree', { name: '项目目录树' })).toBeVisible();
  const directorySearch = creator.getByRole('searchbox', { name: '搜索目录' });
  await directorySearch.fill('frontend/src');
  await expect(creator.getByRole('checkbox', { name: 'frontend/src', exact: true })).toBeVisible();
  await expect(creator.getByRole('checkbox', { name: 'backend', exact: true })).toBeHidden();
  await directorySearch.fill('');
  await expect(creator.getByRole('checkbox', { name: 'frontend/src', exact: true })).toBeVisible();
  await creator.getByRole('button', { name: '收起目录 frontend', exact: true }).click();
  await expect(creator.getByRole('checkbox', { name: 'frontend/src', exact: true })).toBeHidden();
  await creator.getByRole('button', { name: '展开目录 frontend', exact: true }).click();
  await creator.getByRole('checkbox', { name: 'frontend/src', exact: true }).check();
  await expect(creator.getByRole('checkbox', { name: 'frontend', exact: true })).not.toBeChecked();
  await creator.getByRole('checkbox', { name: 'frontend', exact: true }).check();
  await expect(creator.getByRole('checkbox', { name: 'frontend/src', exact: true })).not.toBeChecked();
  await creator.getByLabel('工作区名称').fill('前端工作区');
  await creator.getByRole('button', { name: '创建工作区' }).click();
  await expect(page.locator('.agent-workspace-group').getByText('前端工作区', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: '在前端工作区中新建会话' }).click();
  await expect(page.getByRole('heading', { name: '新会话' })).toBeVisible();
  await expect(page.getByText('会话已就绪', { exact: true })).toBeVisible();
  await expect(page.getByText('草稿', { exact: true })).toHaveCount(0);
  expect(conversations).toHaveLength(0);
  expect(bootstrapPayload).toBeNull();

  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('$');
  const skillMenu = page.getByRole('listbox', { name: '选择技能' });
  await expect(skillMenu.getByRole('option', { name: /lark-sheets/ })).toBeVisible();
  await expect(skillMenu.getByRole('option', { name: /lark-notes/ })).toBeVisible();
  await composer.press('Enter');
  await expect(composer).toHaveValue('$lark-sheets ');

  await composer.fill('/');
  const commandMenu = page.getByRole('listbox', { name: '选择命令或 MCP' });
  await expect(commandMenu.getByRole('option', { name: /summarize/ })).toBeVisible();
  await expect(commandMenu.getByRole('option', { name: /lark-docs/ })).toBeVisible();
  await composer.press('Enter');
  await expect(composer).toHaveValue('/lark-tools:summarize ');

  await composer.fill('sadasdas/');
  await expect(commandMenu).toHaveCount(0);
  await composer.fill('请先$继续');
  await expect(skillMenu).toHaveCount(0);
  await composer.fill('请先/继续');
  await expect(commandMenu).toHaveCount(0);
  await composer.fill('请执行 /');
  await expect(commandMenu.getByRole('option', { name: /summarize/ })).toBeVisible();

  await composer.fill('/ ');
  await expect(commandMenu).toHaveCount(0);
  await composer.fill('/\n');
  await expect(commandMenu).toHaveCount(0);
  await composer.fill('');

  await page.getByLabel('打开模型与推理设置').click();
  await page.getByRole('button', { name: '供应商 默认供应商' }).click();
  await page.getByLabel('选择供应商').getByRole('button', { name: '专业供应商' }).click();
  await page.getByLabel('打开模型与推理设置').click();
  await page.getByRole('button', { name: '思考程度 高' }).click();
  await page.getByLabel('选择思考程度').getByRole('button', { name: '低' }).click();
  await page.getByLabel('上传附件').setInputFiles({ name: '需求.png', mimeType: 'image/png', buffer: Buffer.from([1, 2, 3, 4]) });
  await expect(page.locator('.agent-attachments').getByText('需求.png', { exact: true })).toBeVisible();
  expect(attachmentUploads).toBe(1);
  await composer.evaluate(element => {
    const transfer = new DataTransfer();
    transfer.items.add(new File(['# 需求说明'], '需求说明.md', { type: 'text/markdown' }));
    element.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: transfer }));
  });
  await expect(page.locator('.agent-attachments').getByText('需求说明.md', { exact: true })).toBeVisible();
  expect(attachmentUploads).toBe(2);

  await composer.fill('切换页面后仍应保留的首条草稿');
  await page.getByRole('button', { name: '账户与设置' }).click();
  await page.getByRole('menuitem', { name: '供应商配置', exact: true }).click();
  await page.getByRole('button', { name: '新增供应商', exact: true }).click();
  const providerEditor = page.locator('form.model-editor');
  await providerEditor.getByLabel('服务名称', { exact: true }).fill('即时可用供应商');
  await providerEditor.getByLabel('Base URL', { exact: true }).fill('https://models.example.test/v1');
  await providerEditor.getByLabel('API Key', { exact: true }).fill('fixture-key');
  await providerEditor.getByLabel('模型 1', { exact: true }).fill('gpt-new');
  await providerEditor.getByRole('button', { name: '保存供应商', exact: true }).click();
  await page.getByRole('button', { name: 'Agent 会话', exact: true }).click();
  await expect(page.getByRole('heading', { name: '新会话' })).toBeVisible();
  await page.getByLabel('打开模型与推理设置').click();
  await page.getByRole('button', { name: '供应商 专业供应商' }).click();
  await expect(page.getByLabel('选择供应商').getByRole('button', { name: '即时可用供应商', exact: true })).toBeVisible();
  await page.getByRole('button', { name: '返回模型设置', exact: true }).click();
  await page.getByRole('button', { name: '供应商 专业供应商' }).click();
  await page.getByLabel('选择供应商').getByRole('button', { name: '即时可用供应商', exact: true }).click();
  await expect(page.getByLabel('打开模型与推理设置')).toContainText('即时可用供应商 gpt-new');
  await page.getByRole('button', { name: '节点中心', exact: true }).click();
  await page.getByRole('button', { name: 'Agent 会话', exact: true }).click();
  await expect(page.getByRole('heading', { name: '新会话' })).toBeVisible();
  await expect(page.getByLabel('发送 Agent 消息')).toHaveValue('切换页面后仍应保留的首条草稿');
  await expect(page.locator('.agent-attachments').getByText('需求.png', { exact: true })).toBeVisible();
  await expect(page.locator('.agent-attachments').getByText('需求说明.md', { exact: true })).toBeVisible();
  await expect(page.getByText('当前供应商：即时可用供应商 · 前端工作区', { exact: true })).toBeVisible();
  expect(conversations).toHaveLength(0);
  expect(bootstrapPayload).toBeNull();

  await expect(page.getByText('环境信息', { exact: true })).toBeVisible();
  const environmentSummary = page.locator('.agent-workspace-overview');
  await expect(environmentSummary.getByText('前端工作区', { exact: true })).toBeVisible();
  await expect(environmentSummary.getByText('main', { exact: true })).toBeVisible();
  await expect(environmentSummary.getByText('abcdef123456', { exact: true })).toBeVisible();
  await expect(environmentSummary.getByText('ssh://git.example.test/product.git', { exact: true })).toBeVisible();
  await expect(environmentSummary.getByText('ssh -p 2222 flowweave@dev.flowweave.test', { exact: true })).toBeVisible();
  await expect(environmentSummary.getByText('/srv/flowweave/workspaces/.agent-workspaces/platform-default/workspace/project/frontend', { exact: true })).toBeVisible();
  await expect(environmentSummary.getByRole('button', { name: '复制 SSH 与目录', exact: true })).toBeVisible();
  expect(workspaceScopeRequests.at(-1)).toEqual({ bindingId: null, workDirectoryId: 'fr58-frontend' });
  await expect(page.getByText('2fae71c74c89', { exact: true })).toBeVisible();
  const workspaceDrawer = page.locator('.agent-workspace-drawer');
  await workspaceDrawer.evaluate(drawer => { drawer.style.width = '294px'; });
  const summaryWidth = await workspaceDrawer.evaluate(drawer => drawer.getBoundingClientRect().width);
  await page.getByLabel('更多工作区工具').click();
  await expect(page.getByRole('menu').getByRole('menuitem', { name: 'Git 历史', exact: true })).toBeVisible();
  await page.getByRole('menu').getByRole('menuitem', { name: '文件', exact: true }).click();
  await expect(workspaceDrawer).toHaveClass(/tools-open/);
  await expect.poll(() => workspaceDrawer.evaluate(drawer => drawer.getBoundingClientRect().width)).toBe(summaryWidth);
  await page.locator('.agent-workspace-tool-actions').getByLabel('隐藏工作区工具').click();
  await expect(page.getByText('环境信息', { exact: true })).toBeVisible();
  await expect.poll(() => workspaceDrawer.evaluate(drawer => drawer.getBoundingClientRect().width)).toBe(summaryWidth);
  await expect(environmentSummary.getByRole('button', { name: '新终端', exact: true })).toBeVisible();
  await page.getByRole('button', { name: '新终端', exact: true }).click();
  await page.getByLabel('新增工作区工具').click();
  await expect(page.getByRole('menu')).toBeVisible();
  await page.getByLabel('发送 Agent 消息').click();
  await expect(page.getByRole('menu')).toBeHidden();
  await page.getByLabel('新增工作区工具').click();
  await page.getByRole('button', { name: '终端', exact: true }).click();
  await expect.poll(() => new Set(terminalInstanceIds).size).toBe(2);
  await expect(page.getByRole('button', { name: '2fae71c74c89', exact: true })).toHaveCount(2);
  const initialTerminalIds = [...new Set(terminalInstanceIds)];
  expect(initialTerminalIds[0]).not.toBe(initialTerminalIds[1]);
  await expect(page.locator('.agent-terminal-tab-panel.active')).toContainText(`screen-${initialTerminalIds[1].slice(0, 8)}`);
  await page.getByRole('button', { name: '2fae71c74c89', exact: true }).first().click();
  await expect(page.locator('.agent-terminal-tab-panel.active')).toContainText(`screen-${initialTerminalIds[0].slice(0, 8)}`);
  await expect(page.locator('.agent-terminal-tab-panel.active')).not.toContainText(`screen-${initialTerminalIds[1].slice(0, 8)}`);

  await page.getByLabel('新增工作区工具').click();
  await page.getByRole('button', { name: '文件', exact: true }).click();
  await page.getByLabel('新增工作区工具').click();
  await page.locator('.agent-workspace-tool-actions').getByRole('button', { name: '文件', exact: true }).click();
  await expect(page.locator('.agent-workspace-tabs .agent-workspace-tab-select').filter({ hasText: '文件' })).toHaveCount(1);
  await expect(page.getByText('app.ts', { exact: true })).toBeVisible();
  expect(new Set(terminalInstanceIds)).toEqual(new Set(initialTerminalIds));

  await page.getByLabel('发送 Agent 消息').fill('实现前端工作区');
  await page.getByRole('button', { name: '发送消息' }).click();
  await expect(page).toHaveURL(/\/agent\/conversations\/fr58-conversation$/);
  expect(bootstrapPayload).toMatchObject({
    model_provider_id: 'provider-new', model_name: 'gpt-new', reasoning_effort: null,
    work_directory_id: 'fr58-frontend', content: '实现前端工作区',
    attachments: [
      { path: '/runtime/workspace/project/uploads/0123456789abcdef0123456789abcdef-需求.png', image_data_url: 'data:image/png;base64,iVBORw==' },
      { path: '/runtime/workspace/project/uploads/0123456789abcdef0123456789abcdef-需求说明.md', image_data_url: null },
    ],
  });
  await expect(page.locator('.agent-workspace-overview').getByText('前端工作区', { exact: true })).toBeHidden();
  await expect.poll(() => workspaceScopeRequests.at(-1)).toEqual({ bindingId: 'fr58-conversation', workDirectoryId: null });
  await expect(page.getByRole('button', { name: '2fae71c74c89', exact: true })).toHaveCount(2);
  expect(new Set(terminalInstanceIds)).toEqual(new Set(initialTerminalIds));

  await page.locator('.agent-workspace-tool-actions').getByLabel('隐藏工作区工具').click();
  await expect(page.getByText('环境信息', { exact: true })).toBeVisible();
  expect(destroyedTerminalIds).toHaveLength(0);
  await page.getByRole('button', { name: '节点中心', exact: true }).click();
  await page.getByRole('button', { name: 'Agent 会话' }).click();
  await expect.poll(() => new URL(page.url()).pathname).toBe('/agent/conversations/fr58-conversation');
  await expect(page.getByRole('heading', { name: '实现前端工作区' })).toBeVisible();
  await page.locator('.agent-workspace-summary').getByLabel('打开工作区工具').click();
  const restoredTerminalTabs = page.getByRole('button', { name: '2fae71c74c89', exact: true });
  await expect(restoredTerminalTabs).toHaveCount(2);
  await restoredTerminalTabs.first().click();
  await expect.poll(() => terminalAttachCounts.get(initialTerminalIds[0]) ?? 0).toBeGreaterThanOrEqual(2);
  await expect(page.locator('.agent-terminal-tab-panel.active')).toContainText(`screen-${initialTerminalIds[0].slice(0, 8)}`);
  await restoredTerminalTabs.last().click();
  await expect.poll(() => terminalAttachCounts.get(initialTerminalIds[1]) ?? 0).toBeGreaterThanOrEqual(2);
  await expect(page.locator('.agent-terminal-tab-panel.active')).toContainText(`screen-${initialTerminalIds[1].slice(0, 8)}`);
  expect(new Set(terminalInstanceIds)).toEqual(new Set(initialTerminalIds));

  await page.getByRole('button', { name: '关闭终端 2fae71c74c89页签' }).first().click();
  const closeTerminalDialog = page.getByRole('dialog', { name: '关闭此终端？' });
  await expect(closeTerminalDialog).toBeVisible();
  await expect(closeTerminalDialog).toContainText('正在执行的命令');
  await closeTerminalDialog.getByRole('button', { name: '取消', exact: true }).click();
  await expect(closeTerminalDialog).toBeHidden();
  await expect.poll(() => destroyedTerminalIds.length).toBe(0);
  await expect(page.getByRole('button', { name: '2fae71c74c89', exact: true })).toHaveCount(2);

  await page.getByRole('button', { name: '关闭终端 2fae71c74c89页签' }).first().click();
  await expect(closeTerminalDialog).toBeVisible();
  await closeTerminalDialog.getByRole('button', { name: '关闭终端', exact: true }).click();
  await expect.poll(() => destroyedTerminalIds.length).toBe(1);
  expect([...new Set(terminalInstanceIds)]).toContain(destroyedTerminalIds[0]);
  await expect(page.getByRole('button', { name: '2fae71c74c89', exact: true })).toHaveCount(1);
  await page.getByLabel('新增工作区工具').click();
  await page.getByRole('button', { name: '终端', exact: true }).click();
  await expect.poll(() => new Set(terminalInstanceIds).size).toBe(3);
  const reopenedId = [...new Set(terminalInstanceIds)].find(id => !initialTerminalIds.includes(id));
  expect(reopenedId).toBeTruthy();
  expect(reopenedId).not.toBe(destroyedTerminalIds[0]);
});

test('Agent workspace drawer remains available while Runtime is recovering', async ({ page }) => {
  const conversation = {
    id: 'recovering-conversation', workspace_id: 'recovering-workspace',
    external_conversation_id: 'external-recovering-conversation',
    display_title: '保留的历史会话', title_state: 'READY', lifecycle: 'ACTIVE',
    working_directory: '/runtime/workspace/project', work_directory_id: null,
    model_provider_id: null, model_name: null, reasoning_effort: null,
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  await page.route('**/api/v1/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'recovering-user', username: 'recovering-user', role: 'USER', can_use_agent_sessions: true }) }));
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/default')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        id: 'recovering-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: new Date().toISOString(),
      }) });
      return;
    }
    if (path.endsWith('/runtime')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        state: 'RECOVERING', write_available: false, message: '运行环境正在恢复，数据已保留', updated_at: new Date().toISOString(),
      }) });
      return;
    }
    if (path.endsWith('/conversations')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [conversation], next_cursor: null }) });
      return;
    }
    if (path.endsWith(`/conversations/${conversation.id}`)) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(conversation) });
      return;
    }
    if (path.endsWith('/hydration')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        events: { events: [{ id: 'recovering-user-event', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '这条历史消息必须保留可见', timestamp: new Date().toISOString() } }], next_cursor: null, history_cursor: null },
        context: { model_name: null, reasoning_effort: null },
        readiness: { ready: false, execution_status: 'paused' },
      }) });
      return;
    }
    if (path.endsWith('/events')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        events: [{ id: 'recovering-user-event', event_type: 'MESSAGE', payload: { source: 'user', parent_id: '__root__', content: '这条历史消息必须保留可见', timestamp: new Date().toISOString() } }],
        head_id: 'recovering-user-event',
      }) });
      return;
    }
    if (path.endsWith('/context')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: null, reasoning_effort: null }) });
      return;
    }
    if (path.endsWith('/pending-confirmation')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
      return;
    }
    if (path.endsWith('/work-directories')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [],
      }) });
      return;
    }
    if (path.endsWith('/workspace/directory')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        parent_path: '/runtime/workspace/project', entries: [{ path: '/runtime/workspace/project/README.md', kind: 'file', size: 12 }], next_cursor: null,
      }) });
      return;
    }
    if (path.endsWith('/workspace')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project',
        work_directory: null, files: [{ path: '/runtime/workspace/project/README.md', kind: 'file', size: 12 }],
        repositories: [], runtime: { container_id: null },
        ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: true, status: '可通过 SSH 连接', note: '在 JetBrains Gateway 中选择 SSH，并打开以下宿主机目录。', transport: 'SSH_REMOTE', host: 'dev.flowweave.test', port: 2222, user: 'flowweave', path: '/srv/flowweave/workspaces/.agent-workspaces/platform-default/workspace/project', ssh_command: 'ssh -p 2222 flowweave@dev.flowweave.test' } },
      }) });
      return;
    }
    await route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ error: { code: 'AGENT_RUNTIME_RECOVERING', message: '运行环境正在恢复' } }) });
  });
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));

  await page.goto('/agent/conversations/recovering-conversation');
  await expect(page.getByText('这条历史消息必须保留可见')).toBeVisible();
  await expect(page.getByText('运行环境正在恢复', { exact: true })).toBeVisible();
  const workspaceDrawer = page.locator('.agent-workspace-drawer');
  const ideSummary = workspaceDrawer.getByRole('article').filter({ hasText: 'IDEA / Gateway' });
  await expect(ideSummary.getByText('可通过 SSH 连接', { exact: true })).toHaveCount(0);
  await expect(ideSummary.getByText('在 JetBrains Gateway 中选择 SSH，并打开以下宿主机目录。', { exact: true })).toHaveCount(0);
  await expect(ideSummary.getByRole('button', { name: 'SSH 接入说明', exact: true })).toBeVisible();
  await expect(workspaceDrawer.getByText('用户名', { exact: true })).not.toBeVisible();
  await ideSummary.getByRole('button', { name: 'SSH 接入说明', exact: true }).click();
  const sshGuide = page.getByRole('dialog', { name: 'SSH 接入说明' });
  await expect(sshGuide.getByText('主机 / IP', { exact: true })).toBeVisible();
  await expect(sshGuide.getByText('dev.flowweave.test', { exact: true })).toBeVisible();
  await expect(sshGuide.getByText('端口', { exact: true })).toBeVisible();
  await expect(sshGuide.getByText('2222', { exact: true })).toBeVisible();
  await expect(sshGuide.getByText('当前会话工作目录', { exact: true })).toBeVisible();
  await expect(sshGuide.getByText('/srv/flowweave/workspaces/.agent-workspaces/platform-default/workspace/project', { exact: true })).toBeVisible();
  await expect(sshGuide.getByText('当前尚未具备会话级 SSH 隔离', { exact: true })).toBeVisible();
  await expect(sshGuide.getByRole('button', { name: '复制主机 / IP', exact: true })).toBeVisible();
  await expect(sshGuide.getByRole('button', { name: '复制端口', exact: true })).toBeVisible();
  await expect(sshGuide.getByRole('button', { name: '复制当前会话工作目录', exact: true })).toBeVisible();
  await sshGuide.getByRole('button', { name: '我已了解', exact: true }).click();
  await expect(sshGuide).toBeHidden();
  await workspaceDrawer.getByRole('button', { name: '新建工作区页签', exact: true }).click();
  const launcher = workspaceDrawer.locator('.agent-workspace-tab-launcher.active');
  await expect(launcher.getByRole('button', { name: '终端', exact: true })).toBeDisabled();
  await launcher.getByRole('button', { name: '文件', exact: true }).click();
  await expect(page.getByText('README.md', { exact: true })).toBeVisible();
});

test('node asset editor and repeated flow-node canvas match the product model', async ({ page }) => {
  await login(page);

  await page.getByRole('button', { name: '节点中心' }).click();

  const assetName = `UI节点中心-${suffix}`;
  await page.getByRole('button', { name: '新建节点' }).click();
  const editor = page.locator('form.asset-editor');
  await editor.getByLabel('节点名称').fill(assetName);
  await editor.getByLabel('节点说明').fill('单页节点中心编辑器验收');
  await editor.getByLabel('启动触发提示词').fill('读取输入并执行节点任务');
  await expect(editor.getByRole('heading', { name: '输入定义' })).toBeVisible();
  await expect(editor.getByRole('heading', { name: '输出定义' })).toBeVisible();
  await expect(editor.locator('.io-empty')).toHaveCount(2);
  await editor.getByRole('button', { name: '添加输入' }).click();
  await editor.getByRole('button', { name: '添加输出' }).click();
  await expect(editor.getByLabel('inputs key 0')).toHaveValue('input_1');
  await expect(editor.getByLabel('outputs key 0')).toHaveValue('output_1');
  await expect(editor.getByRole('radio', { name: 'URL' }).first()).toHaveAttribute('aria-checked', 'true');
  await editor.getByRole('radio', { name: '文件' }).first().click();
  await expect(editor.getByRole('radio', { name: '文件' }).first()).toHaveAttribute('aria-checked', 'true');
  await editor.getByRole('radio', { name: 'URL' }).first().click();
  await expect(editor.getByRole('radio', { name: 'URL' }).first()).toHaveAttribute('aria-checked', 'true');
  await editor.getByLabel('inputs name 0').fill('输入产物');
  await editor.getByLabel('outputs name 0').fill('输出产物');
  const card = page.getByTestId('node-card').filter({ hasText: assetName }).last();
  const saved = page.waitForResponse(response => response.url().endsWith('/api/v1/node-assets') && response.request().method() === 'POST');
  await editor.getByRole('button', { name: '保存节点中心' }).click();
  const savedResponse = await saved;
  expect(savedResponse.ok()).toBeTruthy();
  await expect(card).toBeVisible();
  await card.click();
  await expect(page.locator('form.asset-editor').getByLabel('启动触发提示词')).toHaveValue('读取输入并执行节点任务');
  await page.locator('form.asset-editor').getByRole('button', { name: '关闭' }).click();

  await page.getByRole('button', { name: '流程编排' }).click();
  await page.getByRole('button', { name: '新建流程' }).click();
  const library = page.getByTestId('flow-library');
  const assetButton = library.getByRole('button', { name: assetName, exact: true }).last();
  const assetDirectory = library.locator('.flow-asset-group-toggle').filter({ hasText: '未分类' });
  await expect(assetDirectory).toHaveAttribute('aria-expanded', 'true');
  await assetDirectory.click();
  await expect(assetDirectory).toHaveAttribute('aria-expanded', 'false');
  await expect(assetButton).toBeHidden();
  await assetDirectory.click();
  await expect(assetButton).toBeVisible();
  const canvas = page.getByTestId('flow-designer');
  await expect(canvas.locator('.react-flow__pane')).toBeVisible();
  await expect(canvas.getByRole('button', { name: '流程走向' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByLabel('飞书 Wiki 根节点')).toHaveCount(0);
  await dropAsset(page, assetButton, canvas, { x: 320, y: 260 });
  await expect(canvas.locator('.react-flow__node')).toHaveCount(1);
  await dropAsset(page, assetButton, canvas, { x: 700, y: 360 });
  await expect(canvas.locator('.react-flow__node')).toHaveCount(2);
  await expect(canvas.getByRole('status')).toContainText('再次添加');
  await canvas.getByRole('button', { name: '流程走向' }).click();
  await connectFlow(canvas.locator('.react-flow__node').nth(0), canvas.locator('.react-flow__node').nth(1));
  await expect(canvas.locator('.react-flow__edge')).toHaveCount(1);
  await canvas.locator('.react-flow__node').nth(1).getByRole('button', { name: `删除节点 ${assetName}` }).click();
  await expect(canvas.locator('.react-flow__node')).toHaveCount(1);
  await expect(canvas.locator('.react-flow__edge')).toHaveCount(0);
  await expect(canvas.getByRole('status')).toContainText('关联连线');
  await dropAsset(page, assetButton, canvas, { x: 700, y: 360 });
  await expect(canvas.locator('.react-flow__node')).toHaveCount(2);
  await connectFlow(canvas.locator('.react-flow__node').nth(0), canvas.locator('.react-flow__node').nth(1));
  await expect(canvas.locator('.react-flow__edge')).toHaveCount(1);
  await canvas.getByRole('button', { name: '产物流转' }).click();
  await connectArtifact(canvas.locator('.react-flow__node').nth(0), canvas.locator('.react-flow__node').nth(1));
  await expect(canvas.locator('.react-flow__edge')).toHaveCount(2);
  await page.getByRole('button', { name: '自动布局' }).click();
  await canvas.locator('.react-flow__node').nth(0).click();
  await page.getByRole('button', { name: '添加开始门禁' }).click();
  await page.getByRole('button', { name: '添加结束门禁' }).click();
  await expect(page.locator('.gate-row')).toHaveCount(2);
  await page.getByRole('button', { name: `删除节点 ${assetName}` }).last().click();
  await expect(canvas.locator('.react-flow__node')).toHaveCount(1);
  await expect(canvas.locator('.react-flow__edge')).toHaveCount(0);
  await expect(page.getByLabel('默认入口')).toHaveValue('');
  await dropAsset(page, assetButton, canvas, { x: 320, y: 260 });
  await expect(canvas.locator('.react-flow__node')).toHaveCount(2);
  await page.getByLabel('流程名称').fill(`UI流程-${suffix}`);
  await expect(page.getByLabel('运行环境版本')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '保存流程' })).toBeEnabled();
  const flowSaved = page.waitForResponse(response => response.url().endsWith('/api/v1/flows') && response.request().method() === 'POST');
  await page.getByRole('button', { name: '保存流程' }).click();
  const flowResponse = await flowSaved;
  expect(flowResponse.ok(), await flowResponse.text()).toBeTruthy();
  await expect(library.getByRole('button', { name: `UI流程-${suffix}`, exact: true })).toBeVisible();
});

test('flow canvas uses application names instead of variable keys', async ({ page, request }) => {
  const assetName = `端口名称-${suffix}`;
  const asset = await createAsset(request, assetName);
  const flow = await post(request, '/flows', {
    name: `端口名称流程-${suffix}`,
    description: '验证流程画布使用展示名称',
    default_entry_key: null,
    nodes: [
      { instance_key: 'source', node_asset_id: asset.id, alias: null, position_x: 100, position_y: 160, config_override: {}, gates: [] },
      { instance_key: 'target', node_asset_id: asset.id, alias: null, position_x: 500, position_y: 160, config_override: {}, gates: [] },
    ],
    edges: [{ source_instance_key: 'source', target_instance_key: 'target', position: 0 }],
    port_mappings: [{ source_instance_key: 'source', source_output_key: 'design', target_instance_key: 'target', target_input_key: 'prd' }],
  });
  await login(page);
  await page.getByRole('button', { name: '流程编排' }).click();
  await page.getByTestId('flow-library').getByRole('button', { name: flow.name, exact: true }).click();

  const canvas = page.getByTestId('flow-designer');
  await expect(canvas.getByText('需求文档', { exact: true })).toHaveCount(2);
  await expect(canvas.getByText('技术方案', { exact: true })).toHaveCount(2);
  await expect(canvas.getByText('prd', { exact: true })).toHaveCount(0);
  await expect(canvas.getByText('design', { exact: true })).toHaveCount(0);
  await expect(canvas.getByText('技术方案 → 需求文档', { exact: true })).toBeVisible();
  await canvas.getByRole('button', { name: '产物流转' }).click();
  await connectArtifact(canvas.locator('.react-flow__node').nth(0), canvas.locator('.react-flow__node').nth(1));
  await expect(canvas.getByRole('status')).toContainText(`${assetName}.技术方案 → ${assetName}.需求文档`);
});

test('run keeps attempts, snapshots, gates and artifact lineage visible', async ({ page, request }) => {
  const asset = await createAsset(request, `运行资产-${suffix}`);
  const flow = await createFlow(request, asset.id, `运行流程-${suffix}`);
  await login(page);
  await page.getByRole('button', { name: '流程运行' }).click();
  const runGroup = page.locator('.run-group').filter({ hasText: flow.name });
  await expect(runGroup).toBeVisible();
  await runGroup.getByRole('button', { name: '启动', exact: true }).click();
  const dialog = page.locator('form.start-run-modal');
  await dialog.getByLabel('运行名称').fill(`运行验收-${suffix}`);
  await dialog.getByLabel('本次运行环境版本').selectOption(await readyEnvironmentVersionId(request));
  const createdRunResponse = page.waitForResponse(response => response.url().endsWith(`/api/v1/flows/${flow.id}/runs`) && response.request().method() === 'POST');
  await dialog.getByRole('button', { name: '启动流程', exact: true }).click();
  const createdRun = await (await createdRunResponse).json();
  await expect(page.getByText('点击任意节点，在右侧配置输入并开始一次独立执行', { exact: true })).toBeVisible();
  await expect(page.getByText('FlowRun 会话工作台', { exact: true })).toHaveCount(0);
  await expect.poll(async () => {
    const response = await request.get(`${apiBase}/api/v1/flow-runs/${createdRun.id}/conversations`);
    return (await response.json()).length;
  }).toBe(0);
  await expect.poll(async () => {
    const response = await request.get(`${apiBase}/api/v1/flow-runs/${createdRun.id}/runtime`);
    return (await response.json()).connection_state;
  }, { timeout: 60_000 }).toBe('READY');
  await expect(page.locator('.action-panel')).toHaveCount(0);
  const graphNodes = page.locator('.run-graph .react-flow__node');
  await graphNodes.filter({ hasText: '首轮方案' }).click();
  const nodeConsole = page.locator('.node-console');
  await expect(nodeConsole).toContainText('首轮方案');
  await expect(nodeConsole).toContainText('创建一次独立执行');
  await expect(nodeConsole).toContainText('使用 Skill 启动');
  await expect(nodeConsole).toContainText('发送启动提示词');
  await expect(nodeConsole).toContainText('仅创建会话启动');

  await expect(nodeConsole.getByRole('heading', { name: '本次输入' })).toBeVisible();
  await expect(nodeConsole.getByText('prd · URL', { exact: true })).toBeVisible();
  await nodeConsole.getByLabel('新建产物名称 prd').fill(`需求文档-${suffix}`);
  await nodeConsole.getByLabel('新建产物 URL prd').fill(`https://files.example.test/e2e-input-${suffix}`);
  await nodeConsole.getByRole('button', { name: '使用这个输入' }).click();
  await expect(nodeConsole.locator('.selected-artifact')).toContainText(`需求文档-${suffix}`);
  await expect(nodeConsole.locator('.selected-artifact')).toContainText(`https://files.example.test/e2e-input-${suffix}`);
  await nodeConsole.getByText('发送启动提示词', { exact: true }).click();
  await nodeConsole.getByRole('button', { name: '开始第 1 次执行' }).click();
  const attemptControl = page.locator('.attempt-control');
  await expect(page.getByTestId('attempt-state')).toHaveText('EXECUTING');
  await attemptControl.getByRole('button', { name: '进入节点会话' }).click();
  const nodeSessionUrl = new RegExp(`/flow-runs/${createdRun.id}/nodes/[^/]+/attempts/[^/]+/agent-sessions$`);
  await expect(page).toHaveURL(nodeSessionUrl);
  await expect(page.getByRole('heading', { name: '首轮方案', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: '新会话', exact: true })).toHaveCount(0);
  await expect(page.getByRole('navigation').getByRole('button', { name: '流程运行' })).not.toHaveClass(/active/);
  await expect(page.getByRole('navigation').getByRole('button', { name: 'Agent 会话' })).not.toHaveClass(/active/);
  await expect(page.getByLabel('临时管理标签').getByRole('button', { name: `Run #${createdRun.run_no}` })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('button', { name: '返回节点执行' })).toBeVisible();
  await expect(page.getByText('FlowRun 会话工作台', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '新增工作区' })).toBeVisible();
  await expect(page.locator('.agent-workbench-rail-footer')).toHaveCount(0);
  await expect(page.getByLabel('添加附件')).toHaveCount(0);
  await page.reload();
  await expect(page).toHaveURL(nodeSessionUrl);
  await expect(page.getByRole('heading', { name: '首轮方案', exact: true })).toBeVisible();
  await page.getByRole('button', { name: '返回节点执行' }).click();
  await expect(page.locator('.attempt-control')).toBeVisible();

  await expect(page.getByTestId('attempt-state')).toHaveText('EXECUTING');
  await expect(attemptControl.getByRole('heading', { name: '启动这条执行记录' })).toHaveCount(0);
  await expect(attemptControl.getByRole('button', { name: '确认启动' })).toHaveCount(0);
  await graphNodes.filter({ hasText: '首轮方案' }).click();
  await expect(page.locator('.run-graph .run-graph-node.snapshot-selected')).toHaveCount(1);
  await page.locator('.run-rail .timeline').getByRole('button', { name: /首轮方案/ }).click();
  await expect(page.locator('.run-graph .run-graph-node.snapshot-selected')).toHaveCount(0);
  await expect(attemptControl).toContainText('首轮方案');
  const nodeSessionEntry = attemptControl.getByRole('button', { name: '进入节点会话' });
  await expect(nodeSessionEntry).toBeVisible();
  await expect(attemptControl.locator('.attempt-runtime-summary')).toHaveCount(0);
  expect(await attemptControl.evaluate(panel => {
    const state = panel.querySelector('.state-banner');
    const session = panel.querySelector('.node-session-entry');
    const frozenInputs = Array.from(panel.querySelectorAll('.attempt-side-section')).find(section => section.textContent?.includes('本轮冻结输入'));
    return Boolean(state && session && frozenInputs
      && (state.compareDocumentPosition(session) & Node.DOCUMENT_POSITION_FOLLOWING)
      && (session.compareDocumentPosition(frozenInputs) & Node.DOCUMENT_POSITION_FOLLOWING));
  })).toBeTruthy();
  await expect(attemptControl.locator('.attempt-input-card')).toContainText(`需求文档-${suffix}`);
  await expect(attemptControl.locator('.attempt-input-card')).toContainText(`https://files.example.test/e2e-input-${suffix}`);
  await expect(attemptControl.getByRole('region', { name: '节点输出' })).toContainText('本轮尚无输出');
  await expect(attemptControl.locator('.gate-results')).toContainText('START');

  const changedFlow = await request.put(`${apiBase}/api/v1/flows/${flow.id}`, {
    data: {
      name: flow.name,
      description: '运行中发布的新流程配置',
      default_entry_key: flow.default_entry_key,
      row_version: flow.row_version,
      nodes: flow.nodes.map((node: { instance_key: string; node_asset_id: string; alias?: string | null; position_x: number; position_y: number; config_override: Record<string, unknown>; gates: Array<{ stage: string; position: number; gate_type: string; enabled: boolean; timeout_seconds: number; config: Record<string, unknown> }> }) => ({
        instance_key: node.instance_key,
        node_asset_id: node.node_asset_id,
        alias: node.alias,
        position_x: node.position_x,
        position_y: node.position_y,
        config_override: node.config_override,
        gates: node.gates.map(gate => ({
          stage: gate.stage, position: gate.position, gate_type: gate.gate_type,
          enabled: gate.enabled, timeout_seconds: gate.timeout_seconds, config: gate.config,
        })),
      })),
      edges: flow.edges.map((edge: { source_instance_key: string; target_instance_key: string; position: number }) => ({
        source_instance_key: edge.source_instance_key,
        target_instance_key: edge.target_instance_key,
        position: edge.position,
      })),
      port_mappings: flow.port_mappings.map((mapping: {
        source_instance_key: string; source_output_key: string;
        target_instance_key: string; target_input_key: string;
      }) => ({
        source_instance_key: mapping.source_instance_key,
        source_output_key: mapping.source_output_key,
        target_instance_key: mapping.target_instance_key,
        target_input_key: mapping.target_input_key,
      })),
    },
  });
  expect(changedFlow.ok(), await changedFlow.text()).toBeTruthy();
  await expect(page.getByTestId('snapshot-sync')).toBeVisible();
  await page.getByRole('button', { name: '同步最新配置' }).click();
  await expect(page.locator('.run-title')).toContainText('流程快照 v2');
  await expect(page.getByTestId('snapshot-sync')).toBeHidden();

  await attemptControl.getByRole('button', { name: '创建新的独立执行' }).click();
  await expect(nodeConsole).toContainText('已有执行记录');
  await nodeConsole.getByLabel('节点输入 prd').selectOption({ index: 1 });
  await nodeConsole.getByText('发送启动提示词', { exact: true }).click();
  await nodeConsole.getByRole('button', { name: '开始第 2 次执行' }).click();
  await expect(page.getByTestId('attempt-state')).toHaveText('EXECUTING');
  await expect(page.locator('.timeline button')).toHaveCount(2);
  await expect(attemptControl.getByRole('button', { name: '取消整个流程' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '取消整个流程' })).toHaveCount(0);
  await confirmProductDialog(
    page,
    attemptControl.getByRole('button', { name: '取消本轮节点执行' }),
    '取消本轮执行',
    '其他节点执行和整个流程不会被取消',
  );
  await expect(page.locator('.run-side-panel')).toHaveCount(0);
  await expect(page.locator('.timeline button.active')).toHaveCount(0);
  await expect(page.getByTestId('flow-run-state')).toHaveText('运行中');

  const runResponse = await request.get(`${apiBase}/api/v1/flow-runs/${createdRun.id}`);
  expect(runResponse.ok(), await runResponse.text()).toBeTruthy();
  const run = await runResponse.json();
  expect(run.environment_version?.image_digest).toMatch(/^sha256:/);
  expect(run.artifacts).toEqual(expect.arrayContaining([expect.objectContaining({
    field_key: 'prd',
    uri: `https://files.example.test/e2e-input-${suffix}`,
    source: 'HUMAN',
    metadata: expect.objectContaining({
      source: 'HUMAN_INPUT',
      display_name: `需求文档-${suffix}`,
    }),
  })]));
  expect(run.node_runs[0].attempts[0].input_bindings).toEqual(expect.arrayContaining([
    expect.objectContaining({ input_field_key: 'prd' }),
  ]));
  expect(run.node_runs.filter((item: { flow_node_snapshot_key: string }) => item.flow_node_snapshot_key === 'design_a')).toHaveLength(2);
  expect(run.state).not.toBe('CANCELLED');
  expect(run.node_runs).toEqual(expect.arrayContaining([
    expect.objectContaining({ state: 'ACTIVE' }),
    expect.objectContaining({ state: 'CANCELLED' }),
  ]));
});

test('cancelled run becomes read-only and can be permanently deleted', async ({ page, request }) => {
  const asset = await createAsset(request, `终态资产-${suffix}`);
  const flow = await createFlow(request, asset.id, `终态流程-${suffix}`);
  const started = await post(request, `/flows/${flow.id}/runs`, {
    name: `终态运行-${suffix}`,
    environment_version_id: await readyEnvironmentVersionId(request),
  });
  await post(request, `/flow-runs/${started.id}/nodes/design_a/runs`, { artifact_ids: {} });
  await post(request, `/flow-runs/${started.id}/nodes/design_b/runs`, { artifact_ids: {} });

  await login(page);
  await page.getByRole('button', { name: '流程运行' }).click();
  await page.getByLabel('搜索流程或运行').fill(`终态运行-${suffix}`);
  await page.locator('.run-open').click();
  await expect(page.locator('.timeline button')).toHaveCount(2);
  await page.locator('.timeline button').first().click();

  const cancelled = await request.post(`${apiBase}/api/v1/flow-runs/${started.id}/cancel`, {
    headers: { 'Idempotency-Key': `cancel-terminal-${suffix}` },
  });
  expect(cancelled.ok(), await cancelled.text()).toBeTruthy();
  await page.reload();
  await expect(page.getByTestId('flow-run-state')).toHaveText('已取消');
  await expect(page.locator('.run-progress')).toContainText('0 已验收');
  await expect(page.locator('.run-progress')).toContainText('2 已结束');
  await expect(page.locator('.run-progress')).toContainText('0 进行中');
  await expect(page.locator('.terminal-run-panel')).toContainText('流程已取消');
  await expect(page.getByRole('button', { name: '创建新的独立执行' })).toBeHidden();
  await expect(page.getByRole('button', { name: '取消整个流程' })).toBeHidden();

  await confirmProductDialog(
    page,
    page.getByRole('button', { name: '永久删除此运行' }),
    '永久删除',
  );
  await expect(page.getByLabel('搜索流程或运行')).toBeVisible();
  const listed = await request.get(`${apiBase}/api/v1/flow-runs`);
  expect((await listed.json()).some((item: { id: string }) => item.id === started.id)).toBeFalsy();
});

test('corrupt and legacy browser state recover without a blank page', async ({ page }) => {
  const pageErrors: string[] = [];
  page.on('pageerror', error => pageErrors.push(error.message));
  await page.goto('/');

  await page.evaluate(() => localStorage.setItem('flowweave-workbench', '{broken-json'));
  await page.reload();
  await expect(page.getByRole('heading', { name: '节点中心', exact: true })).toBeVisible();
  await expect.poll(() => page.evaluate(() => localStorage.getItem('flowweave-workbench'))).toBeNull();

  await page.evaluate(() => localStorage.setItem('flowweave-workbench', JSON.stringify({
    version: 0,
    state: { view: 'legacy-dashboard', selectedRunId: 42, selectedNodeRunId: false },
  })));
  await page.reload();
  await expect(page.getByRole('heading', { name: '节点中心', exact: true })).toBeVisible();
  await expect.poll(() => page.evaluate(() => {
    const raw = localStorage.getItem('flowweave-workbench');
    return raw ? JSON.parse(raw).version : undefined;
  })).toBe(4);
  const persisted = await page.evaluate(() => JSON.parse(localStorage.getItem('flowweave-workbench') ?? '{}'));
  expect(persisted.state).toEqual({ view: 'nodes' });

  await page.evaluate(() => localStorage.setItem('flowweave-workbench', JSON.stringify({
    version: 2,
    state: {
      view: 'agent-chat',
      selectedRunId: 'deleted-run',
      selectedNodeRunId: 'deleted-node-run',
      selectedAttemptId: 'deleted-attempt',
      selectedConversationId: 'deleted-conversation',
    },
  })));
  await page.reload();
  await expect(page.getByRole('heading', { name: '流程运行', exact: true })).toBeVisible();
  await expect.poll(() => page.evaluate(() => {
    const raw = localStorage.getItem('flowweave-workbench');
    return raw ? JSON.parse(raw).state : undefined;
  })).toEqual({ view: 'runs' });

  await page.getByRole('button', { name: '流程编排' }).click();
  await expect(page.getByTestId('flow-designer')).toBeVisible();
  expect(pageErrors).toEqual([]);
});

test('node assets, flows and runs support single and filtered bulk deletion', async ({ page, request }) => {
  const marker = `删除管理-${Date.now().toString(36)}`;
  const singleAsset = await createAsset(request, `${marker}-节点-单删`);
  const bulkAssetA = await createAsset(request, `${marker}-节点-批量-A`);
  const bulkAssetB = await createAsset(request, `${marker}-节点-批量-B`);
  const flowAsset = await createAsset(request, `${marker}-流程依赖节点`);
  const singleFlow = await createFlow(request, flowAsset.id, `${marker}-流程-单删`);
  const bulkFlowA = await createFlow(request, flowAsset.id, `${marker}-流程-批量-A`);
  const bulkFlowB = await createFlow(request, flowAsset.id, `${marker}-流程-批量-B`);
  const runs = await Promise.all([
    post(request, `/flows/${singleFlow.id}/runs`, { name: `${marker}-运行-单删`, environment_version_id: await readyEnvironmentVersionId(request) }),
    post(request, `/flows/${bulkFlowA.id}/runs`, { name: `${marker}-运行-批量-A`, environment_version_id: await readyEnvironmentVersionId(request) }),
    post(request, `/flows/${bulkFlowB.id}/runs`, { name: `${marker}-运行-批量-B`, environment_version_id: await readyEnvironmentVersionId(request) }),
  ]);

  await login(page);

  // Node assets: one explicit row action and filtered-result bulk deletion.
  await page.getByLabel('搜索节点').fill(`${marker}-节点`);
  await expect(page.getByTestId('node-card')).toHaveCount(3);
  await confirmProductDialog(
    page,
    page.getByRole('button', { name: `删除节点中心 ${singleAsset.name}` }),
    '确认删除',
  );
  await expect(page.getByTestId('node-card')).toHaveCount(2);
  await page.getByRole('button', { name: '全选当前结果' }).click();
  await expect(page.getByRole('button', { name: '批量删除 (2)' })).toBeEnabled();
  await confirmProductDialog(
    page,
    page.getByRole('button', { name: '批量删除 (2)' }),
    '确认删除',
  );
  await expect(page.getByTestId('node-card')).toHaveCount(0);
  await expect(page.getByRole('status')).toContainText('已删除 2 个节点中心');

  // Flow definitions with runs are protected until their runs are deleted.
  await page.getByRole('button', { name: '流程编排' }).click();
  const flowLibrary = page.getByTestId('flow-library');
  await flowLibrary.getByLabel('搜索流程').fill(`${marker}-流程`);
  await expect(flowLibrary.locator('.flow-definition-row')).toHaveCount(3);
  await confirmProductDialog(
    page,
    flowLibrary.getByRole('button', { name: `删除流程 ${singleFlow.name}` }),
    '永久删除',
  );
  await expect(flowLibrary.locator('.flow-definition-row')).toHaveCount(3);
  await expect(page.locator('.canvas-error')).toContainText('请先删除关联运行');

  // Delete runs before permanently deleting their flow definitions.
  await page.getByRole('button', { name: '流程运行' }).click();
  await page.getByLabel('搜索流程或运行').fill(`${marker}-运行`);
  await expect(page.locator('.run-row')).toHaveCount(3);
  await confirmProductDialog(
    page,
    page.getByRole('button', { name: `删除运行 ${marker}-运行-单删` }),
    '永久删除',
  );
  await expect(page.locator('.run-row')).toHaveCount(2);
  await page.getByRole('button', { name: '全选当前结果' }).click();
  await expect(page.getByRole('button', { name: '批量删除 (2)' })).toBeEnabled();
  await confirmProductDialog(
    page,
    page.getByRole('button', { name: '批量删除 (2)' }),
    '永久删除',
  );
  await expect(page.locator('.run-row')).toHaveCount(0);
  await expect(page.getByRole('status')).toContainText('已永久删除 2 个流程运行');

  await page.getByRole('button', { name: '流程编排' }).click();
  await flowLibrary.getByLabel('搜索流程').fill(`${marker}-流程`);
  await expect(flowLibrary.locator('.flow-definition-row')).toHaveCount(3);
  await confirmProductDialog(
    page,
    flowLibrary.getByRole('button', { name: `删除流程 ${singleFlow.name}` }),
    '永久删除',
  );
  await expect(flowLibrary.locator('.flow-definition-row')).toHaveCount(2);
  await flowLibrary.getByRole('button', { name: '全选' }).click();
  await expect(flowLibrary.getByRole('button', { name: '删除 (2)' })).toBeEnabled();
  await confirmProductDialog(
    page,
    flowLibrary.getByRole('button', { name: '删除 (2)' }),
    '永久删除',
  );
  await expect(flowLibrary.locator('.flow-definition-row')).toHaveCount(0);

  const listed = await request.get(`${apiBase}/api/v1/flow-runs`);
  expect(listed.ok()).toBeTruthy();
  const remainingIds = new Set((await listed.json()).map((run: { id: string }) => run.id));
  for (const run of runs) expect(remainingIds.has(run.id)).toBeFalsy();
  expect(bulkAssetA.id).toBeTruthy();
  expect(bulkAssetB.id).toBeTruthy();
});

test('Agent new-session capability selection is not truncated at 30 items', async ({ page }) => {
  await page.route('**/api/v1/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'capability-test-user', username: 'capability-test-user', role: 'USER', can_use_agent_sessions: true }) }));
  const catalog = Array.from({ length: 31 }, (_, index) => ({
    id: `unlimited-skill-${index}`, capability_type: 'SKILL', capability_key: `unlimited-skill-${index}`,
    description: `能力 ${index}`, filename: `unlimited-skill-${index}.zip`, is_latest: true, document: {},
  }));
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'draft-capability-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: new Date().toISOString() }) });
      return;
    }
    if (path.endsWith('/runtime')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, message: null, updated_at: new Date().toISOString() }) });
      return;
    }
    if (path.endsWith('/capabilities') && request.method() === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
      return;
    }
    if (path.endsWith('/conversations') || path.endsWith('/work-directories')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: path.endsWith('/conversations') ? JSON.stringify({ items: [], next_cursor: null }) : JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] }) });
      return;
    }
    await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/capabilities', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(catalog) }));
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([
    { id: 'draft-capability-provider', name: '草稿模型', connection_state: 'CONNECTED', models: [{ model_name: 'draft-model', enabled: true, is_default: true }] },
  ]) }));

  await page.goto('/agent');
  await page.getByRole('button', { name: '收起工作区 根工作区' }).hover();
  await page.getByRole('button', { name: '在根工作区中新建会话', exact: true }).click();
  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('/');
  const commandMenu = page.getByRole('listbox', { name: '选择命令或 MCP' });
  await expect(commandMenu.getByRole('option', { name: /压缩上下文/ })).toHaveCount(0);
  await expect(commandMenu).toContainText('当前会话还没有加载命令或 MCP');
  await expect(commandMenu.getByRole('button', { name: '会话配置' })).toBeVisible();
  await commandMenu.getByRole('button', { name: '会话配置' }).click();
  const manager = page.getByRole('dialog', { name: '会话配置' });
  await manager.getByRole('button', { name: '选择筛选结果 (31)' }).click();
  await expect(manager).toContainText('已选择 31 项');
  await expect(manager.locator('.agent-capability-summary')).toBeVisible();
  await expect(manager.locator('.agent-capability-list')).toBeVisible();
  const summaryBounds = await manager.locator('.agent-capability-summary').boundingBox();
  const listBounds = await manager.locator('.agent-capability-list').boundingBox();
  expect(summaryBounds).toBeTruthy();
  expect(listBounds).toBeTruthy();
  expect(listBounds!.y).toBeGreaterThanOrEqual(summaryBounds!.y + summaryBounds!.height);
});

test('current Agent conversation can select a 31st capability and keeps frozen Context', async ({ page }) => {
  await page.route('**/api/v1/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'capability-test-user', username: 'capability-test-user', role: 'USER', can_use_agent_sessions: true }) }));
  const loadedSkills = Array.from({ length: 29 }, (_, index) => ({
    id: index === 0 ? 'history-skill' : `history-skill-${index}`,
    capability_type: 'SKILL',
    capability_key: index === 0 ? 'history-skill' : `history-skill-${index}`,
    digest: `history-skill-${index}-digest`,
  }));
  const historicalConversation = {
    id: 'history-capability-conversation', workspace_id: 'history-capability-workspace',
    external_conversation_id: 'history-capability-openhands', display_title: '历史会话', title_state: 'FALLBACK', lifecycle: 'ACTIVE',
    working_directory: '/runtime/workspace/project', work_directory_id: null,
    model_provider_id: 'history-provider', model_name: 'history-model', reasoning_effort: null,
    write_available: true, execution_status: 'idle', streaming_callback_ready: true, capabilities: [
      ...loadedSkills,
      { id: 'history-context-v1', revision_number: 1, capability_type: 'CONTEXT', capability_key: '历史上下文', digest: 'history-context-v1-digest' },
    ],
    created_at: new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  const defaultCapabilities = [
    ...loadedSkills,
    { id: 'history-new-skill', capability_type: 'SKILL', capability_key: 'history-new-skill', digest: 'history-new-skill-digest' },
  ];
  await page.routeWebSocket('**/agent-workspaces/**/stream', () => undefined);
  await page.route('**/api/v1/agent-workspaces/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/default')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: 'history-capability-workspace', display_name: 'Agent 工作区', desired_state: 'RUNNING', updated_at: new Date().toISOString() }) });
      return;
    }
    if (path.endsWith('/runtime')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ state: 'ACTIVE', write_available: true, message: null, updated_at: new Date().toISOString() }) });
      return;
    }
    if (path.endsWith('/capabilities') && request.method() === 'GET') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(defaultCapabilities) });
      return;
    }
    if (path.endsWith('/capabilities') && request.method() === 'POST') {
      await route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ error: { code: 'AGENT_CONVERSATION_MARKETPLACE_UNAVAILABLE', message: '此历史会话创建时未注册能力市场，无法原地动态加载；请新建会话后继续使用能力。' } }) });
      return;
    }
    if (path.endsWith('/conversations')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [historicalConversation], next_cursor: null }) });
      return;
    }
    if (path.endsWith('/work-directories')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: { kind: 'ROOT', display_name: '根工作区', working_directory: '/runtime/workspace/project' }, items: [] }) });
      return;
    }
    if (path.endsWith('/hydration')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ events: { events: [], next_cursor: null, history_cursor: null, result: { status: 'COMPLETED' } }, context: { model_name: 'history-model', reasoning_effort: null }, readiness: { ready: true, execution_status: 'idle' } }) });
      return;
    }
    if (path.endsWith(`/conversations/${historicalConversation.id}`)) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(historicalConversation) });
      return;
    }
    if (path.endsWith('/events')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ events: [], next_cursor: null }) });
      return;
    }
    if (path.endsWith('/context')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ model_name: 'history-model', reasoning_effort: null }) });
      return;
    }
    if (path.endsWith('/input-readiness')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ready: true, execution_status: 'idle' }) });
      return;
    }
    if (path.endsWith('/pending-confirmation')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pending: false }) });
      return;
    }
    if (path.endsWith('/workspace')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ root: '/runtime/workspace/project', scope: { kind: 'ROOT', display_name: '根工作区' }, working_directory: '/runtime/workspace/project', work_directory: null, files: [], repositories: [], runtime: { container_id: 'history-runtime' }, ide: { workspace_path: '/runtime/workspace/project', gateway: { supported: false, status: '未配置', note: '' } } }) });
      return;
    }
    await route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ error: { code: 'RESOURCE_NOT_FOUND', message: 'not found' } }) });
  });
  await page.route('**/api/v1/capabilities**', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([
    ...loadedSkills.map(item => ({ ...item, description: '历史会话迁移验证 Skill', filename: `${item.id}.zip`, is_latest: true, document: {} })),
    { id: 'history-new-skill', capability_type: 'SKILL', capability_key: 'history-new-skill', description: '可追加的历史会话 Skill', filename: 'history-new-skill.zip', is_latest: true, document: {} },
    { id: 'history-context-v1', lineage_id: 'history-context', revision_number: 1, capability_type: 'CONTEXT', capability_key: '历史上下文', description: '创建时冻结的历史 Context', filename: 'history-context-v1.md', is_latest: false, document: {} },
    { id: 'history-context-v2', lineage_id: 'history-context', revision_number: 2, capability_type: 'CONTEXT', capability_key: '历史上下文', description: '目录中的最新 Context', filename: 'history-context-v2.md', is_latest: true, document: {} },
  ]) }));
  await page.route('**/api/v1/model-providers', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([
    { id: 'history-provider', name: '历史模型', connection_state: 'CONNECTED', models: [{ model_name: 'history-model', enabled: true, is_default: true }] },
  ]) }));

  await page.goto('/agent/conversations/history-capability-conversation');
  const composer = page.getByLabel('发送 Agent 消息');
  await composer.fill('/');
  const commandMenu = page.getByRole('listbox', { name: '选择 OpenHands 原生能力、命令或 MCP' });
  await expect(commandMenu.getByRole('option', { name: /压缩上下文/ })).toBeVisible();
  await expect(commandMenu.getByRole('button', { name: '会话配置' })).toBeVisible();
  await composer.fill('$');
  const skillMenu = page.getByRole('listbox', { name: '选择技能' });
  await expect(skillMenu.getByRole('option', { name: /^\$history-skill history-skill / })).toBeVisible();
  await expect(skillMenu.getByText('管理当前会话能力')).toHaveCount(0);
  await expect(skillMenu.getByRole('button', { name: '会话配置' })).toBeVisible();
  await skillMenu.getByRole('button', { name: '会话配置' }).click();
  const manager = page.getByRole('dialog', { name: '会话配置' });
  const lockedSkill = manager.getByRole('button', { name: 'history-skill（已注册）' });
  await expect(lockedSkill).toBeDisabled();
  await expect(lockedSkill).toHaveClass(/locked/);
  await manager.getByRole('button', { name: 'context', exact: true }).click();
  const lockedContext = manager.getByRole('button', { name: '历史上下文（已装配）' });
  await expect(lockedContext).toBeDisabled();
  await expect(lockedContext).toHaveClass(/locked/);
  await expect(manager.getByRole('button', { name: /历史上下文/ })).toHaveCount(1);
  await expect(lockedContext.locator('.agent-capability-version-badge')).toHaveText('v1');
  await expect(lockedContext.locator('.agent-capability-frozen-badge')).toHaveText('已冻结');
  await expect(manager.getByRole('button', { name: '注册到当前会话' })).toHaveCount(0);
});
