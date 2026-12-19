import assert from 'node:assert/strict';
import { mkdtemp, readFile, stat, writeFile } from 'node:fs/promises';
import { once } from 'node:events';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import test from 'node:test';

const entry = new URL('../bin/talos.mjs', import.meta.url);

async function configured() {
  const directory = await mkdtemp(join(tmpdir(), 'flowweave-cli-'));
  return join(directory, 'config.json');
}

function invokeWith(config, args, options = {}) {
  return spawnSync(process.execPath, [entry.pathname, ...args], {
    encoding: 'utf8',
    input: options.input,
    env: { ...process.env, TALOS_CONFIG_PATH: config },
  });
}

function invoke(config, ...args) { return invokeWith(config, args); }

test('原生子会话保留父范围、提交身份和正式历史游标，控制不创建消息', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const message = { submission_id: '11111111-1111-4111-8111-111111111111', content: '继续检查' };
  const sent = invoke(config, 'child', 'send', 'parent-1', 'child-1', '--data', JSON.stringify(message), '--dry-run');
  assert.equal(sent.status, 0, sent.stderr);
  assert.deepEqual(JSON.parse(sent.stdout), {
    method: 'POST', payload: message,
    url: 'https://example.test/flowweave/api/v1/agent-session-children/parent-1/child-1/messages',
  });
  const events = invoke(config, 'child', 'events', 'parent-1', 'child-1', '-q', 'history_cursor=native/page+1', '--dry-run');
  assert.equal(events.status, 0, events.stderr);
  assert.equal(new URL(JSON.parse(events.stdout).url).searchParams.get('history_cursor'), 'native/page+1');
  for (const operation of ['interrupt', 'resume', 'condense']) {
    const result = invoke(config, 'child', operation, 'parent-1', 'child-1', '--dry-run');
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout), {
      method: 'POST', payload: { operation },
      url: 'https://example.test/flowweave/api/v1/agent-session-children/parent-1/child-1/control',
    });
  }
  for (const args of [['get'], ['get', 'parent-1'], ['list', 'parent-1', 'child-1'], ['create', 'parent-1', 'child-1']]) {
    assert.equal(invoke(config, 'child', ...args, '--dry-run').status, 2);
  }
});

test('技能批量同步在两类宿主中保留版本列表和作用域，手工未读使用普通来源', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const payload = { capability_version_ids: ['version-2', 'version-3'] };
  const targets = [
    { args: ['agent', 'capabilities-register', 'workspace-1', 'binding-1'], path: '/agent-workspaces/workspace-1/conversations/binding-1/capabilities/batch' },
    { args: ['run', 'capabilities-register', 'run-1', '--attempt', 'attempt-1', '--binding', 'binding-1'], path: '/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/binding-1/capabilities/batch' },
    { args: ['child', 'capabilities-register', 'parent-1', 'child-1'], path: '/agent-session-children/parent-1/child-1/capabilities/batch' },
  ];
  for (const { args, path } of targets) {
    const result = invoke(config, ...args, '--data', JSON.stringify(payload), '--dry-run');
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout), {
      method: 'POST', payload, url: `https://example.test/flowweave/api/v1${path}`,
    });
  }
  const missingScope = invoke(config, 'run', 'capabilities-register', 'run-1', '--binding', 'binding-1', '--dry-run');
  assert.equal(missingScope.status, 2);
  for (const args of [['agent', 'unread', 'workspace-1', 'binding-1'], ['child', 'unread', 'parent-1', 'child-1']]) {
    const result = invoke(config, ...args, '--dry-run');
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(JSON.parse(result.stdout).payload, { unread: true, unread_origin: 'MANUAL' });
  }
});

test('会话历史查询保留部署前缀、正式游标和页内过滤参数', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const result = invoke(config, 'agent', 'history', 'workspace-1', 'binding-1',
    '-q', 'history_cursor=native/page+1', '-q', 'query=接口设计',
    '-q', 'max_content_chars=4000', '--dry-run');
  assert.equal(result.status, 0, result.stderr);
  const request = JSON.parse(result.stdout);
  const url = new URL(request.url);
  assert.equal(request.method, 'GET');
  assert.equal(url.pathname, '/flowweave/api/v1/agent-workspaces/workspace-1/conversations/binding-1/history');
  assert.equal(url.searchParams.get('history_cursor'), 'native/page+1');
  assert.equal(url.searchParams.get('query'), '接口设计');
  assert.equal(url.searchParams.get('max_content_chars'), '4000');
  const missing = invoke(config, 'agent', 'history', 'workspace-1', '--dry-run');
  assert.notEqual(missing.status, 0);
  assert.match(missing.stderr, /binding ID/);
});

async function authServer() {
  const child = spawn(process.execPath, [new URL('./auth-server.mjs', import.meta.url).pathname], {
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  const [chunk] = await once(child.stdout, 'data');
  const port = Number(String(chunk).trim());
  assert.ok(Number.isInteger(port) && port > 0);
  return { child, baseUrl: `http://127.0.0.1:${port}/flowweave` };
}

test('配置基础 URL 并显示配置', async () => {
  const config = await configured();
  const initialized = invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  assert.equal(initialized.status, 0, initialized.stderr);
  assert.deepEqual(JSON.parse(initialized.stdout).base_url, 'https://example.test/flowweave');
  assert.deepEqual(JSON.parse(await readFile(config, 'utf8')), { base_url: 'https://example.test/flowweave' });
  const shown = invoke(config, 'config', 'show');
  assert.equal(shown.status, 0, shown.stderr);
  assert.equal(JSON.parse(shown.stdout).config_path, config);
});

test('节点、运行和 WebSocket 原子命令在 dry-run 中生成带部署前缀的地址', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const node = invoke(config, 'node', 'create', '--data', '{"name":"审查"}', '--dry-run');
  assert.equal(node.status, 0, node.stderr);
  assert.deepEqual(JSON.parse(node.stdout), {
    method: 'POST', payload: { name: '审查' }, url: 'https://example.test/flowweave/api/v1/node-assets',
  });
  const run = invoke(config, 'run', 'start', '--flow', 'flow-1', '--environment-version', 'version-1', '--data', '{"request_source":"cli"}', '--dry-run');
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(run.stdout), {
    method: 'POST',
    payload: { environment_version_id: 'version-1', request_source: 'cli' },
    url: 'https://example.test/flowweave/api/v1/flows/flow-1/runs',
  });
  const websocket = invoke(config, 'ws', '/agent-workspaces/default/runtime/stream', '--max-messages', '1', '--dry-run');
  assert.equal(websocket.status, 0, websocket.stderr);
  assert.equal(JSON.parse(websocket.stdout).url, 'wss://example.test/flowweave/api/v1/agent-workspaces/default/runtime/stream');
});

test('环境配置会话和通用上传 dry-run 保留可读请求体', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const setup = invoke(config, 'environment', 'setup', 'environment-1', '--dry-run');
  assert.equal(setup.status, 0, setup.stderr);
  assert.deepEqual(JSON.parse(setup.stdout).payload, {});
  const upload = invoke(config, 'upload', 'post', '/flow-runs/run-1/artifacts/upload', '--form', 'label=报告', '--file', 'file=./report.txt', '--dry-run');
  assert.equal(upload.status, 0, upload.stderr);
  assert.deepEqual(JSON.parse(upload.stdout).payload.fields, { label: '报告' });
  assert.deepEqual(JSON.parse(upload.stdout).payload.files.map(({ field, filename }) => ({ field, filename })), [{ field: 'file', filename: 'report.txt' }]);
});


test('能力、环境版本、流程与运行原子命令映射正确', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const environment = invoke(config, 'environment', 'version-delete', 'environment-1', '--version', 'version-1', '--dry-run');
  assert.equal(environment.status, 0, environment.stderr);
  assert.equal(JSON.parse(environment.stdout).url, 'https://example.test/flowweave/api/v1/terminal-environments/environment-1/versions/version-1');
  const flow = invoke(config, 'flow', 'validate', 'flow-1', '--dry-run');
  assert.equal(flow.status, 0, flow.stderr);
  assert.equal(JSON.parse(flow.stdout).url, 'https://example.test/flowweave/api/v1/flows/flow-1/validate');
  const events = invoke(config, 'run', 'events', 'run-1', '--dry-run');
  assert.equal(events.status, 0, events.stderr);
  assert.equal(JSON.parse(events.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/events');
});

test('维护快捷命令保留删除目标和环境版本说明', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const directory = invoke(config, 'node-directory', 'delete', 'directory-1', '--dry-run');
  assert.equal(directory.status, 0, directory.stderr);
  assert.equal(JSON.parse(directory.stdout).url, 'https://example.test/flowweave/api/v1/node-directories/directory-1');
  const directories = invoke(config, 'node-directory', 'delete-many', '--id', 'directory-1', '--id', 'directory-2', '--dry-run');
  assert.equal(directories.status, 0, directories.stderr);
  assert.deepEqual(JSON.parse(directories.stdout), {
    method: 'DELETE',
    payload: { ids: ['directory-1', 'directory-2'] },
    url: 'https://example.test/flowweave/api/v1/node-directories',
  });
  const credentials = invoke(config, 'credential', 'delete-many', '--id', 'credential-1', '--id', 'credential-2', '--dry-run');
  assert.equal(credentials.status, 0, credentials.stderr);
  assert.deepEqual(JSON.parse(credentials.stdout).payload, { ids: ['credential-1', 'credential-2'] });
  const publish = invoke(config, 'environment', 'publish', 'setup-1', '--description', '更新 Python 依赖', '--dry-run');
  assert.equal(publish.status, 0, publish.stderr);
  assert.deepEqual(JSON.parse(publish.stdout).payload, { description: '更新 Python 依赖' });
  const file = invoke(config, 'agent', 'file-delete', 'workspace-1', '--path', '/runtime/workspace/user-1/report.md', '--path', '/runtime/workspace/user-1/output', '--binding', 'binding-1', '--work-directory', 'directory-1', '--dry-run');
  assert.equal(file.status, 0, file.stderr);
  assert.deepEqual(JSON.parse(file.stdout), {
    method: 'DELETE',
    payload: { paths: ['/runtime/workspace/user-1/report.md', '/runtime/workspace/user-1/output'] },
    url: 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/workspace/entries?binding_id=binding-1&work_directory_id=directory-1',
  });
  const runFiles = invoke(config, 'run', 'workspace-delete', 'run-1', '--attempt', 'attempt-1', '--path', '/runtime/workspace/record-1/result.txt', '--path', '/runtime/workspace/record-1/cache', '--binding', 'binding-1', '--work-directory', 'directory-1', '--dry-run');
  assert.equal(runFiles.status, 0, runFiles.stderr);
  assert.deepEqual(JSON.parse(runFiles.stdout), {
    method: 'DELETE',
    payload: { paths: ['/runtime/workspace/record-1/result.txt', '/runtime/workspace/record-1/cache'] },
    url: 'https://example.test/flowweave/api/v1/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/workspace/entries?binding_id=binding-1&work_directory_id=directory-1',
  });
  const runDirectory = invoke(config, 'run', 'work-directory-delete', 'run-1', '--attempt', 'attempt-1', '--work-directory', 'directory-1', '--dry-run');
  assert.equal(runDirectory.status, 0, runDirectory.stderr);
  assert.deepEqual(JSON.parse(runDirectory.stdout), {
    method: 'DELETE',
    payload: null,
    url: 'https://example.test/flowweave/api/v1/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/work-directories/directory-1',
  });
});

test('批量维护命令拒绝缺少精确删除目标', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  for (const args of [
    ['node-directory', 'delete-many', '--dry-run'],
    ['agent', 'file-delete', 'workspace-1', '--dry-run'],
    ['run', 'workspace-delete', 'run-1', '--attempt', 'attempt-1', '--dry-run'],
    ['run', 'work-directory-delete', 'run-1', '--attempt', 'attempt-1', '--dry-run'],
  ]) {
    const result = invoke(config, ...args);
    assert.equal(result.status, 2);
  }
});

test('新增 FlowRun 与模型快捷命令保持公开 API 形状', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const node = invoke(config, 'run', 'node', 'run-1', '--node', 'node-run-1', '--dry-run');
  assert.equal(node.status, 0, node.stderr);
  assert.deepEqual(JSON.parse(node.stdout), {
    method: 'GET', payload: null,
    url: 'https://example.test/flowweave/api/v1/flow-runs/run-1/nodes/node-run-1',
  });
  const copied = invoke(config, 'run', 'node-copy', 'run-1', '--node', 'node-run-1', '--data', '{"name":"再试一次"}', '--dry-run');
  assert.equal(copied.status, 0, copied.stderr);
  assert.deepEqual(JSON.parse(copied.stdout), {
    method: 'POST', payload: { name: '再试一次' },
    url: 'https://example.test/flowweave/api/v1/flow-runs/run-1/nodes/node-run-1/copy',
  });
  const deleted = invoke(config, 'run', 'node-delete', 'run-1', '--node', 'node-run-1', '--dry-run');
  assert.equal(deleted.status, 0, deleted.stderr);
  assert.equal(JSON.parse(deleted.stdout).method, 'DELETE');
  const paused = invoke(config, 'run', 'pause', 'run-1', '--data', '{"expected_generation":2,"expected_session_row_version":9}', '--dry-run');
  assert.equal(paused.status, 0, paused.stderr);
  assert.deepEqual(JSON.parse(paused.stdout), {
    method: 'POST', payload: { expected_generation: 2, expected_session_row_version: 9 },
    url: 'https://example.test/flowweave/api/v1/flow-runs/run-1/runtime/pause',
  });
  const resumed = invoke(config, 'run', 'resume', 'run-1', '--data', '{"expected_generation":2,"expected_session_row_version":10}', '--dry-run');
  assert.equal(resumed.status, 0, resumed.stderr);
  assert.equal(JSON.parse(resumed.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/runtime/resume');
  const usage = invoke(config, 'model', 'usage', 'provider-1', '--dry-run');
  assert.equal(usage.status, 0, usage.stderr);
  assert.deepEqual(JSON.parse(usage.stdout), {
    method: 'GET', payload: null,
    url: 'https://example.test/flowweave/api/v1/model-providers/provider-1/usage',
  });
});

test('运行时生命周期命令拒绝缺失或无效 fencing 字段', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  for (const args of [
    ['run', 'pause', 'run-1', '--dry-run'],
    ['run', 'resume', 'run-1', '--data', '{"expected_generation":1}', '--dry-run'],
    ['run', 'pause', 'run-1', '--data', '{"expected_generation":"1","expected_session_row_version":2}', '--dry-run'],
    ['run', 'node', 'run-1', '--dry-run'],
  ]) {
    const result = invoke(config, ...args);
    assert.equal(result.status, 2);
  }
});

test('用户登录会话用于 HTTP 与 WebSocket，退出后从本地清除', async () => {
  const server = await authServer();
  const config = await configured();
  const authPath = join(dirname(config), 'auth.json');
  try {
    assert.equal(invoke(config, 'config', 'init', '--base-url', server.baseUrl).status, 0);
    const rejectedDryRun = invokeWith(config, ['auth', 'login', '--username', 'flowweave', '--password-stdin', '--dry-run'], {
      input: 'correct-password\n',
    });
    assert.equal(rejectedDryRun.status, 2);
    assert.doesNotMatch(`${rejectedDryRun.stdout}${rejectedDryRun.stderr}`, /correct-password/);
    const login = invokeWith(config, ['auth', 'login', '--username', 'flowweave', '--password-stdin'], {
      input: 'correct-password\n',
    });
    assert.equal(login.status, 0, login.stderr);
    assert.equal(JSON.parse(login.stdout).user.username, 'flowweave');
    assert.doesNotMatch(login.stdout, /correct-password|session-secret/);
    assert.deepEqual(JSON.parse(await readFile(authPath, 'utf8')), {
      base_url: server.baseUrl,
      session_token: 'session-secret',
    });
    assert.equal((await stat(authPath)).mode & 0o777, 0o600);

    const status = invoke(config, 'auth', 'status');
    assert.equal(status.status, 0, status.stderr);
    assert.equal(JSON.parse(status.stdout).authenticated, true);
    const api = invoke(config, 'api', 'get', '/flows');
    assert.equal(api.status, 0, api.stderr);
    assert.deepEqual(JSON.parse(api.stdout), [{ id: 'flow-1' }]);
    const websocket = invoke(config, 'ws', '/authenticated-stream', '--max-messages', '1');
    assert.equal(websocket.status, 0, websocket.stderr);
    assert.match(websocket.stdout, /authenticated-websocket/);

    assert.equal(invoke(config, 'config', 'init', '--base-url', `${server.baseUrl}/other`, '--force').status, 0);
    const wrongPlatform = invoke(config, 'auth', 'status');
    assert.equal(wrongPlatform.status, 2);
    assert.match(wrongPlatform.stderr, /属于其他 Talos 地址/);
    assert.doesNotMatch(wrongPlatform.stderr, /session-secret/);
    assert.equal(invoke(config, 'config', 'init', '--base-url', server.baseUrl, '--force').status, 0);

    const logout = invoke(config, 'auth', 'logout');
    assert.equal(logout.status, 0, logout.stderr);
    assert.equal(JSON.parse(logout.stdout).authenticated, false);
    await assert.rejects(readFile(authPath, 'utf8'), { code: 'ENOENT' });
  } finally {
    server.child.kill('SIGTERM');
    await once(server.child, 'exit');
  }
});

test('周期调度快捷命令保持母版、执行详情、创建、fencing、触发和删除契约', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const templates = invoke(config, 'schedule', 'templates', '--dry-run');
  assert.equal(templates.status, 0, templates.stderr);
  assert.equal(JSON.parse(templates.stdout).url, 'https://example.test/flowweave/api/v1/flow-run-schedule-templates');
  const occurrences = invoke(config, 'schedule', 'occurrences', 'schedule-1', '--page', '2', '--page-size', '25', '--dry-run');
  assert.equal(occurrences.status, 0, occurrences.stderr);
  assert.equal(JSON.parse(occurrences.stdout).url, 'https://example.test/flowweave/api/v1/flow-run-schedules/schedule-1/occurrences?page=2&page_size=25');
  const created = invoke(config, 'schedule', 'create', '--data', '{"name":"每小时复核","source_flow_run_id":"run-1","cron_expression":"0 * * * *"}', '--dry-run');
  assert.equal(created.status, 0, created.stderr);
  assert.deepEqual(JSON.parse(created.stdout), {
    method: 'POST', payload: { name: '每小时复核', source_flow_run_id: 'run-1', cron_expression: '0 * * * *' },
    url: 'https://example.test/flowweave/api/v1/flow-run-schedules',
  });
  const paused = invoke(config, 'schedule', 'pause', 'schedule-1', '--expected-row-version', '3', '--dry-run');
  assert.equal(paused.status, 0, paused.stderr);
  assert.deepEqual(JSON.parse(paused.stdout), {
    method: 'PUT', payload: { expected_row_version: 3, status: 'PAUSED' },
    url: 'https://example.test/flowweave/api/v1/flow-run-schedules/schedule-1/state',
  });
  const resumed = invoke(config, 'schedule', 'resume', 'schedule-1', '--expected-row-version', '4', '--dry-run');
  assert.equal(resumed.status, 0, resumed.stderr);
  assert.equal(JSON.parse(resumed.stdout).payload.status, 'ACTIVE');
  const triggered = invoke(config, 'schedule', 'trigger', 'schedule-1', '--dry-run');
  assert.equal(triggered.status, 0, triggered.stderr);
  assert.equal(JSON.parse(triggered.stdout).url, 'https://example.test/flowweave/api/v1/flow-run-schedules/schedule-1/trigger');
  const deleted = invoke(config, 'schedule', 'delete', 'schedule-1', '--dry-run');
  assert.equal(deleted.status, 0, deleted.stderr);
  assert.equal(JSON.parse(deleted.stdout).method, 'DELETE');
  assert.equal(invoke(config, 'schedule', 'pause', 'schedule-1', '--dry-run').status, 2);
  assert.equal(invoke(config, 'schedule', 'occurrences', 'schedule-1', '--page-size', '101', '--dry-run').status, 2);
});

test('Agent 会话定时快捷命令使用 Workspace 范围并保留并发版本', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const listed = invoke(config, 'agent', 'schedules', 'workspace-1', '--dry-run');
  assert.equal(listed.status, 0, listed.stderr);
  assert.equal(JSON.parse(listed.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/conversation-schedules');
  const automation = {
    name: '每日检查', prompt: '检查状态', cron_expression: '0 9 * * 1-5',
    workspace_mode: 'AUTOMATION', conversation_mode: 'NEW',
    model_provider_id: 'provider-1', model_name: 'gpt-5',
    capability_version_ids: ['skill-1'], credential_ids: [],
  };
  const created = invoke(config, 'agent', 'schedule-create', 'workspace-1', '--data', JSON.stringify(automation), '--dry-run');
  assert.equal(created.status, 0, created.stderr);
  assert.deepEqual(JSON.parse(created.stdout), {
    method: 'POST',
    payload: automation,
    url: 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/conversation-schedules',
  });
  const { workspace_mode, ...update } = automation;
  const updated = invoke(config, 'agent', 'schedule-update', 'workspace-1', 'schedule-1', '--data', JSON.stringify({ ...update, expected_row_version: 2 }), '--dry-run');
  assert.equal(updated.status, 0, updated.stderr);
  assert.equal(JSON.parse(updated.stdout).method, 'PUT');
  assert.equal(JSON.parse(updated.stdout).payload.expected_row_version, 2);
  assert.equal(JSON.parse(updated.stdout).payload.workspace_mode, undefined);
  const paused = invoke(config, 'agent', 'schedule-pause', 'workspace-1', 'schedule-1', '--expected-row-version', '3', '--dry-run');
  assert.equal(paused.status, 0, paused.stderr);
  assert.deepEqual(JSON.parse(paused.stdout), {
    method: 'PUT',
    payload: { expected_row_version: 3, status: 'PAUSED' },
    url: 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/conversation-schedules/schedule-1/state',
  });
  const occurrences = invoke(config, 'agent', 'schedule-occurrences', 'workspace-1', 'schedule-1', '--dry-run');
  assert.equal(occurrences.status, 0, occurrences.stderr);
  assert.equal(JSON.parse(occurrences.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/conversation-schedules/schedule-1/occurrences');
  const triggered = invoke(config, 'agent', 'schedule-trigger', 'workspace-1', 'schedule-1', '--dry-run');
  assert.equal(triggered.status, 0, triggered.stderr);
  assert.equal(JSON.parse(triggered.stdout).method, 'POST');
  const deleted = invoke(config, 'agent', 'schedule-delete', 'workspace-1', 'schedule-1', '--dry-run');
  assert.equal(deleted.status, 0, deleted.stderr);
  assert.equal(JSON.parse(deleted.stdout).method, 'DELETE');
  assert.equal(invoke(config, 'agent', 'schedule-pause', 'workspace-1', 'schedule-1', '--dry-run').status, 2);
  assert.equal(invoke(config, 'agent', 'schedule-update', 'workspace-1', 'schedule-1', '--data', '{"expected_row_version":0}', '--dry-run').status, 2);
});

test('能力快捷命令映射 OpenHands Marketplace 的冻结浏览、解析与发布', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const catalog = invoke(config, 'capability', 'marketplace', '--dry-run');
  assert.equal(catalog.status, 0, catalog.stderr);
  assert.equal(JSON.parse(catalog.stdout).url, 'https://example.test/flowweave/api/v1/plugin-marketplace-catalogs/openhands');
  const resolution = invoke(config, 'capability', 'marketplace-resolve', '--data', '{"marketplace_source_url":"https://github.com/OpenHands/extensions.git","marketplace_commit":"0123456789012345678901234567890123456789","plugin_name":"demo"}', '--dry-run');
  assert.equal(resolution.status, 0, resolution.stderr);
  assert.equal(JSON.parse(resolution.stdout).url, 'https://example.test/flowweave/api/v1/plugin-source-resolutions/marketplace');
  const publish = invoke(config, 'capability', 'plugin-publish', 'resolution-1', '--data', '{"expected_state_version":1}', '--dry-run');
  assert.equal(publish.status, 0, publish.stderr);
  assert.equal(JSON.parse(publish.stdout).url, 'https://example.test/flowweave/api/v1/plugin-source-resolutions/resolution-1/publish');
});

test('事件触发器与受控 Hook 导入快捷命令保留公开契约', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const listed = invoke(config, 'event-trigger', 'list', '--dry-run');
  assert.equal(listed.status, 0, listed.stderr);
  assert.equal(JSON.parse(listed.stdout).url, 'https://example.test/flowweave/api/v1/event-triggers');
  const created = invoke(config, 'event-trigger', 'create', '--data', '{"trigger_key":"notify.failure","name":"失败通知","actions":[{"action_type":"NOTIFY"}]}', '--dry-run');
  assert.equal(created.status, 0, created.stderr);
  assert.equal(JSON.parse(created.stdout).method, 'POST');
  const version = invoke(config, 'event-trigger', 'version', 'notify.failure', '--data', '{"trigger_key":"notify.failure","name":"失败通知 v2","actions":[{"action_type":"NOTIFY"}]}', '--dry-run');
  assert.equal(version.status, 0, version.stderr);
  assert.equal(JSON.parse(version.stdout).url, 'https://example.test/flowweave/api/v1/event-triggers/notify.failure/versions');
  const hook = invoke(config, 'capability', 'validate', '--type', 'HOOK', '--file', './package.json', '--hook-name', '审查工具调用', '--hook-event', 'pre_tool_use', '--hook-matcher', 'terminal', '--hook-mode', 'PROMPT', '--dry-run');
  assert.equal(hook.status, 0, hook.stderr);
  const hookPayload = JSON.parse(hook.stdout).payload;
  assert.equal(hookPayload.capability_type, 'HOOK');
  assert.equal(hookPayload.filename, 'package.json');
  assert.ok(hookPayload.content_base64);
  assert.deepEqual({ hook_name: hookPayload.hook_name, hook_description: hookPayload.hook_description, hook_event: hookPayload.hook_event, hook_matcher: hookPayload.hook_matcher, hook_mode: hookPayload.hook_mode }, { hook_name: '审查工具调用', hook_description: '', hook_event: 'pre_tool_use', hook_matcher: 'terminal', hook_mode: 'PROMPT' });
  assert.equal(invoke(config, 'capability', 'validate', '--type', 'HOOK', '--file', './package.json', '--hook-name', '缺参数', '--dry-run').status, 2);
});

test('工作区历史、会话水合与连续记录配置快捷命令映射新增公开接口', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');

  const directory = invoke(config, 'agent', 'workspace-directory', 'workspace-1', '--binding', 'binding-1', '--work-directory', 'directory-1', '--parent-path', '/project', '--cursor', 'next', '--limit', '25', '--dry-run');
  assert.equal(directory.status, 0, directory.stderr);
  assert.equal(JSON.parse(directory.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/workspace/directory?binding_id=binding-1&work_directory_id=directory-1&parent_path=%2Fproject&cursor=next&limit=25');
  const details = invoke(config, 'agent', 'workspace-details', 'workspace-1', '--binding', 'binding-1', '--full-index', '--dry-run');
  assert.equal(details.status, 0, details.stderr);
  assert.equal(JSON.parse(details.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/workspace?binding_id=binding-1&full_index=true');
  const gitDiff = invoke(config, 'agent', 'workspace-git-diff', 'workspace-1', '--repository-path', '/project', '--commit', 'abc123', '--path', 'src/index.ts', '--binding', 'binding-1', '--dry-run');
  assert.equal(gitDiff.status, 0, gitDiff.stderr);
  assert.equal(JSON.parse(gitDiff.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/workspace/git/diff?repository_path=%2Fproject&binding_id=binding-1&commit=abc123&path=src%2Findex.ts');
  const created = invoke(config, 'agent', 'workspace-entry-create', 'workspace-1', '--data', '{"parent_path":"/project","name":"notes.md","kind":"FILE"}', '--work-directory', 'directory-1', '--dry-run');
  assert.equal(created.status, 0, created.stderr);
  assert.deepEqual(JSON.parse(created.stdout), {
    method: 'POST',
    payload: { parent_path: '/project', name: 'notes.md', kind: 'FILE' },
    url: 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/workspace/entries?work_directory_id=directory-1',
  });
  for (const action of ['hydration', 'head']) {
    const result = invoke(config, 'agent', action, 'workspace-1', 'binding-1', '--dry-run');
    assert.equal(result.status, 0, result.stderr);
    assert.equal(JSON.parse(result.stdout).url, `https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/conversations/binding-1/${action}`);
  }

  const nodeDirectory = invoke(config, 'run', 'workspace-directory', 'run-1', '--attempt', 'attempt-1', '--parent-path', '/project', '--limit', '20', '--dry-run');
  assert.equal(nodeDirectory.status, 0, nodeDirectory.stderr);
  assert.equal(JSON.parse(nodeDirectory.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/workspace/directory?parent_path=%2Fproject&limit=20');
  const nodeDetails = invoke(config, 'run', 'workspace-details', 'run-1', '--attempt', 'attempt-1', '--work-directory', 'directory-1', '--full-index', '--dry-run');
  assert.equal(nodeDetails.status, 0, nodeDetails.stderr);
  assert.equal(JSON.parse(nodeDetails.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/workspace?work_directory_id=directory-1&full_index=true');
  const nodeHistory = invoke(config, 'run', 'workspace-git-log', 'run-1', '--attempt', 'attempt-1', '--repository-path', '/project', '--dry-run');
  assert.equal(nodeHistory.status, 0, nodeHistory.stderr);
  assert.equal(JSON.parse(nodeHistory.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/workspace/git/log?repository_path=%2Fproject');
  const nodeEntry = invoke(config, 'run', 'workspace-entry-create', 'run-1', '--attempt', 'attempt-1', '--data', '{"parent_path":"/project","name":"tmp","kind":"DIRECTORY"}', '--dry-run');
  assert.equal(nodeEntry.status, 0, nodeEntry.stderr);
  assert.equal(JSON.parse(nodeEntry.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/workspace/entries');
  const nodeHead = invoke(config, 'run', 'head', 'run-1', '--attempt', 'attempt-1', '--binding', 'binding-1', '--dry-run');
  assert.equal(nodeHead.status, 0, nodeHead.stderr);
  assert.equal(JSON.parse(nodeHead.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/binding-1/head');

  const exported = invoke(config, 'run', 'automatic-config-export', 'run-1', '--data', '{"record_ids":["record-1"]}', '--dry-run');
  assert.equal(exported.status, 0, exported.stderr);
  assert.equal(JSON.parse(exported.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/automatic-runs/config-exports');
  const imported = invoke(config, 'run', 'automatic-config-import', 'run-1', '--data', '{"format":"flowweave.continuous-record-config","version":1,"records":[{"start_node_key":"start"}]}', '--dry-run');
  assert.equal(imported.status, 0, imported.stderr);
  assert.equal(JSON.parse(imported.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/automatic-runs/config-imports');
  const reconciled = invoke(config, 'run', 'reconcile-runtime-completion', 'attempt-1', '--data', '{"expected_state_version":3}', '--dry-run');
  assert.equal(reconciled.status, 0, reconciled.stderr);
  assert.deepEqual(JSON.parse(reconciled.stdout), {
    method: 'POST',
    payload: { expected_state_version: 3 },
    url: 'https://example.test/flowweave/api/v1/node-attempts/attempt-1/reconcile-runtime-completion',
  });

  assert.equal(invoke(config, 'agent', 'workspace-directory', 'workspace-1', '--limit', '251', '--dry-run').status, 2);
  assert.equal(invoke(config, 'run', 'workspace-git-diff', 'run-1', '--attempt', 'attempt-1', '--repository-path', '/project', '--dry-run').status, 2);
  assert.equal(invoke(config, 'run', 'hydration', 'run-1', '--attempt', 'attempt-1', '--dry-run').status, 2);
  assert.equal(invoke(config, 'run', 'head', 'run-1', '--binding', 'binding-1', '--dry-run').status, 2);
});

test('new runtime, sidebar, and stepwise draft shortcuts preserve contract paths and idempotency boundaries', async () => {
  const config = await configured();
  const initialized = invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  assert.equal(initialized.status, 0, initialized.stderr);
  const runtime = invoke(config, 'agent', 'runtime-replace', 'workspace-1', '-H', 'Idempotency-Key: replacement-1', '--dry-run');
  assert.equal(runtime.status, 0, runtime.stderr);
  assert.deepEqual(JSON.parse(runtime.stdout), {
    method: 'POST',
    payload: {},
    url: 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/runtime/replacements',
  });

  const sidebar = invoke(config, 'agent', 'sidebar-create', 'workspace-1', 'binding-1', '-H', 'Idempotency-Key: sidebar-1', '--data', '{"conversation_id":"conversation-1","model_provider_id":"provider-1","model_name":"model-1","content":"Inspect this event"}', '--dry-run');
  assert.equal(sidebar.status, 0, sidebar.stderr);
  assert.equal(JSON.parse(sidebar.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/conversations/binding-1/sidebar');
  const sidebarRead = invoke(config, 'agent', 'sidebar', 'workspace-1', 'sidebar-binding-1', '--dry-run');
  assert.equal(sidebarRead.status, 0, sidebarRead.stderr);
  assert.equal(JSON.parse(sidebarRead.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/sidebars/sidebar-binding-1');
  const sidebarClose = invoke(config, 'agent', 'sidebar-close', 'workspace-1', 'sidebar-binding-1', '--dry-run');
  assert.equal(sidebarClose.status, 0, sidebarClose.stderr);
  assert.equal(JSON.parse(sidebarClose.stdout).method, 'DELETE');

  const draft = invoke(config, 'run', 'stepwise-draft', 'run-1', '--node-key', 'review', '--data', '{"expected_row_version":4,"startup_mode":"PROMPT"}', '--dry-run');
  assert.equal(draft.status, 0, draft.stderr);
  assert.deepEqual(JSON.parse(draft.stdout), {
    method: 'PUT',
    payload: { expected_row_version: 4, startup_mode: 'PROMPT' },
    url: 'https://example.test/flowweave/api/v1/flow-runs/run-1/stepwise-node-drafts/review',
  });
  const start = invoke(config, 'run', 'stepwise-start', 'run-1', '--node-key', 'review', '-H', 'Idempotency-Key: start-1', '--data', '{"expected_row_version":4}', '--dry-run');
  assert.equal(start.status, 0, start.stderr);
  assert.equal(JSON.parse(start.stdout).url, 'https://example.test/flowweave/api/v1/flow-runs/run-1/stepwise-node-drafts/review/start');

  assert.equal(invoke(config, 'agent', 'runtime-replace', 'workspace-1', '--dry-run').status, 2);
  assert.equal(invoke(config, 'agent', 'sidebar-create', 'workspace-1', 'binding-1', '--data', '{}', '--dry-run').status, 2);
  assert.equal(invoke(config, 'run', 'stepwise-start', 'run-1', '--node-key', 'review', '--data', '{"expected_row_version":4}', '--dry-run').status, 2);
  assert.equal(invoke(config, 'run', 'stepwise-draft', 'run-1', '--dry-run').status, 2);
});

test('会话管理、置顶与 Skill 下载快捷命令映射最新公开接口', async () => {
  const config = await configured();
  const initialized = invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  assert.equal(initialized.status, 0, initialized.stderr);

  const management = invoke(config, 'agent', 'conversation-management', 'workspace-1', '--work-directory', 'directory-1', '--dry-run');
  assert.equal(management.status, 0, management.stderr);
  assert.equal(JSON.parse(management.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/conversation-management?work_directory_id=directory-1');
  const deleted = invoke(config, 'agent', 'conversation-management-delete', 'workspace-1', '--id', 'binding-1', '--id', 'binding-2', '--dry-run');
  assert.equal(deleted.status, 0, deleted.stderr);
  assert.deepEqual(JSON.parse(deleted.stdout), {
    method: 'POST',
    payload: { binding_ids: ['binding-1', 'binding-2'] },
    url: 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/conversation-management/delete',
  });
  const pinned = invoke(config, 'agent', 'pinned-conversations', 'workspace-1', '--dry-run');
  assert.equal(pinned.status, 0, pinned.stderr);
  assert.equal(JSON.parse(pinned.stdout).url, 'https://example.test/flowweave/api/v1/agent-workspaces/workspace-1/pinned-conversations');
  const pin = invoke(config, 'agent', 'pin', 'workspace-1', 'binding-1', '--dry-run');
  assert.equal(pin.status, 0, pin.stderr);
  assert.deepEqual(JSON.parse(pin.stdout).payload, { pinned: true });
  const unpin = invoke(config, 'run', 'unpin', 'run-1', '--attempt', 'attempt-1', '--binding', 'binding-1', '--dry-run');
  assert.equal(unpin.status, 0, unpin.stderr);
  assert.deepEqual(JSON.parse(unpin.stdout), {
    method: 'PUT',
    payload: { pinned: false },
    url: 'https://example.test/flowweave/api/v1/flow-runs/run-1/node-attempts/attempt-1/agent-sessions/binding-1/pinned',
  });
  const download = invoke(config, 'capability', 'download', 'capability-1', '--output', './skill.zip', '--dry-run');
  assert.equal(download.status, 0, download.stderr);
  assert.deepEqual(JSON.parse(download.stdout), {
    method: 'GET',
    output: `${process.cwd()}/skill.zip`,
    url: 'https://example.test/flowweave/api/v1/capabilities/capability-1/package',
  });

  assert.equal(invoke(config, 'agent', 'conversation-management-delete', 'workspace-1', '--dry-run').status, 2);
  assert.equal(invoke(config, 'capability', 'download', 'capability-1', '--dry-run').status, 2);
  assert.equal(invoke(config, 'run', 'pin', 'run-1', '--attempt', 'attempt-1', '--dry-run').status, 2);
});

test('场景空间快捷命令保持路径、CAS、阶段动作与协调会话契约', async () => {
  const config = await configured();
  invoke(config, 'config', 'init', '--base-url', 'https://example.test/flowweave');
  const dry = (...argv) => { const r = invoke(config, 'case', ...argv, '--dry-run'); assert.equal(r.status, 0, r.stderr); return JSON.parse(r.stdout); };
  const api = 'https://example.test/flowweave/api/v1/cases';
  assert.equal(dry('list').url, api);
  assert.equal(dry('get', 'c1').url, `${api}/c1`);
  assert.deepEqual(dry('pause', 'c1', '--expected-row-version', '5'), {
    method: 'PUT', payload: { expected_row_version: 5, state: 'PAUSED' }, url: `${api}/c1/coordination-state`,
  });
  assert.equal(dry('resume', 'c1', '--expected-row-version', '6').payload.state, 'ACTIVE');
  assert.equal(dry('stage-rerun', 'c1', 's1').url, `${api}/c1/stages/s1/rerun`);
  assert.throws(() => dry('stage-start', 'c1', 's1'), /case 支持/);
  assert.throws(() => dry('stage-launch', 'c1', 's1'), /case 支持/);
  assert.equal(dry('plan-retry', 'c1', 'p1').url, `${api}/c1/control-plans/p1/retry`);
  assert.equal(dry('round', 'c1', 'r1').url, `${api}/c1/control-rounds/r1`);
  assert.equal(dry('artifact-materials', 'c1', '--offset', '20', '--limit', '10').url, `${api}/c1/artifact-materials?offset=20&limit=10`);
  assert.equal(dry('conversation-delete', 'c1', '--binding-id', 'b1').url, `${api}/c1/control-conversation?binding_id=b1`);
  assert.equal(invoke(config, 'case', 'pause', 'c1', '--dry-run').status, 2);
  assert.equal(invoke(config, 'case', 'start', 'c1', '--data', '{}', '--dry-run').status, 2);
  const started = dry('start', 'c1', '--data', '{"session":"CURRENT","expected_row_version":3}', '-H', 'Idempotency-Key: k1');
  assert.equal(started.method, 'POST');
  assert.equal(started.url, `${api}/c1/start`);
  assert.equal(invoke(config, 'case', 'artifact-materials', 'c1', '--limit', '51', '--dry-run').status, 2);
});


test('Talos 配置迁移保留真实部署前缀，不复制认证且拒绝隐式覆盖', async () => {
  const source = await configured();
  const target = await configured();
  await writeFile(source, JSON.stringify({ base_url: 'https://example.test/flowweave' }));
  await writeFile(join(dirname(source), 'auth.json'), JSON.stringify({ session_token: 'do-not-copy' }));
  const result = invoke(target, 'config', 'migrate', '--from', source);
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(JSON.parse(result.stdout), {
    config_path: target, source_path: source,
    base_url: 'https://example.test/flowweave', login_required: true,
  });
  assert.equal(JSON.parse(await readFile(target, 'utf8')).base_url, 'https://example.test/flowweave');
  await assert.rejects(readFile(join(dirname(target), 'auth.json')), { code: 'ENOENT' });
  assert.equal((await stat(target)).mode & 0o777, 0o600);
  assert.equal(invoke(target, 'config', 'migrate', '--from', source).status, 2);
  assert.equal(invoke(target, 'config', 'migrate', '--from', target, '--force').status, 2);
  await writeFile(source, JSON.stringify({ base_url: 'https://example.test/talos' }));
  assert.equal(invoke(target, 'config', 'migrate', '--from', source, '--force').status, 0);
  assert.equal(JSON.parse(await readFile(target, 'utf8')).base_url, 'https://example.test/talos');
  await writeFile(source, JSON.stringify({ base_url: 'https://name:credential@example.test' }));
  assert.equal(invoke(target, 'config', 'migrate', '--from', source, '--force').status, 2);
  assert.equal(JSON.parse(await readFile(target, 'utf8')).base_url, 'https://example.test/talos');
});

test('Talos 新变量优先，旧变量仍可显式指向现有配置', async () => {
  const legacy = await configured();
  const current = await configured();
  await writeFile(legacy, JSON.stringify({ base_url: 'https://legacy.test/flowweave' }));
  await writeFile(current, JSON.stringify({ base_url: 'https://current.test/talos' }));
  const run = env => spawnSync(process.execPath, [entry.pathname, 'config', 'show'], {
    encoding: 'utf8', env: { ...process.env, TALOS_CONFIG_PATH: '', FLOWWEAVE_CONFIG_PATH: legacy, ...env },
  });
  const compatible = run({});
  assert.equal(compatible.status, 0, compatible.stderr);
  assert.equal(JSON.parse(compatible.stdout).base_url, 'https://legacy.test/flowweave');
  const preferred = run({ TALOS_CONFIG_PATH: current });
  assert.equal(preferred.status, 0, preferred.stderr);
  assert.equal(JSON.parse(preferred.stdout).base_url, 'https://current.test/talos');
});
