#!/usr/bin/env node

import { chmod, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { basename, dirname, resolve } from 'node:path';
import { homedir } from 'node:os';
import { createInterface } from 'node:readline/promises';
import WebSocket from 'ws';

const API_PREFIX = '/api/v1';
const CONFIG_PATH = process.env.TALOS_CONFIG_PATH || process.env.FLOWWEAVE_CONFIG_PATH
  || `${process.env.XDG_CONFIG_HOME || `${homedir()}/.config`}/talos/config.json`;
const LEGACY_CONFIG_PATH = `${process.env.XDG_CONFIG_HOME || `${homedir()}/.config`}/flowweave/config.json`;
const AUTH_PATH = process.env.TALOS_AUTH_PATH || process.env.FLOWWEAVE_AUTH_PATH || `${dirname(CONFIG_PATH)}/auth.json`;
const SESSION_COOKIE = 'flowweave_session';

class CliError extends Error {}

function usage() {
  return `用法：talos <命令> [选项]

配置与发现：
  config init --base-url <URL> [--force]    设置平台基础 URL
  config show                               显示当前配置
  config migrate [--from FILE] [--force]      迁移旧基础 URL 配置，随后重新登录
  auth <login|status|logout>                 登录、检查或退出平台用户会话
  health [--ready]                          健康检查
  openapi [--paths]                         查看在线 OpenAPI 契约

通用完整接口：
  api <get|post|put|patch|delete> <PATH> [--data JSON|--data-file FILE]
  upload <post|put|patch> <PATH> --file name=FILE [--form name=value]
  ws <PATH> [--message TEXT|--message-json JSON] [--max-messages N]

页面域原子操作：
  node <list|get|create|update|delete> [ID] [--data JSON|--data-file FILE]
  node-directory <list|create|delete|delete-many> [ID] [--id ID ...]
  capability <list|configurable|validate|commit|import|download|marketplace|marketplace-preview|marketplace-resolve|plugin-resolution|plugin-publish|market-sources|market-sources-update|market-skills|market-plugins|market-skill-validate> ...
  event-trigger <list|get|create|version> ...
  environment <list|get|create|update|delete|setup|publish|stop|version-delete> ...
  credential <list|create|update|delete|delete-many> ...
  flow <list|get|create|update|validate|delete> ...
  run <list|get|start|delete|runtime|replace|pause|resume|cancel|complete|events|node|node-copy|node-delete|pin|unpin|stepwise-draft|stepwise-start|workspace-details|workspace-directory|workspace-git-repositories|workspace-git-log|workspace-git-commit|workspace-git-diff|workspace-entry-create|workspace-delete|work-directory-delete|hydration|head|automatic-config-export|automatic-config-import|reconcile-runtime-completion> ...
  schedule <list|templates|occurrences|create|pause|resume|trigger|delete> ...
  case <list|get|create|update|delete|path|session-config|pause|resume|stage-templates|artifact-materials|material-upload|material-file|stage-state|stage-bind|attach-flow-run|stage-rerun|observe|proposal-create|proposal-execute|plan-create|plan-execute|plan-retry|start|round|round-retry|conversation-delete> ...
  model <list|create|update|delete|discover|usage|test|oauth-start|oauth-poll|oauth-status|oauth-revoke> ...
  agent <default|workspace|runtime|runtime-replace|conversations|pinned-conversations|conversation-management|conversation-management-delete|schedules|schedule-create|schedule-update|schedule-pause|schedule-resume|schedule-trigger|schedule-delete|schedule-occurrences|conversation|create|send|interrupt|resume|pin|unpin|sidebar-create|sidebar|sidebar-close|work-directories|work-directory-create|work-directory-delete|workspace-details|workspace-directory|workspace-git-repositories|workspace-git-log|workspace-git-commit|workspace-git-diff|workspace-entry-create|file-delete|history|hydration|head> ...
  agent <activity|capabilities-register|credentials|credentials-sync|readiness|context|pending-question|condense|archive|restore|read|unread|sidebar-current|schedule-conversations|schedule-occurrence-delete|management-workspaces|work-directory-archive|work-directory-restore> ...
  child <list|get|events|hydration|readiness|context|send|interrupt|resume|condense|model|capabilities-register|credentials|credentials-sync|read|unread|pending-confirmation|confirm> <parent-binding-id> [child-binding-id] ...
  run <capabilities-register|readiness|context|condense|stepwise-runtime-ports|stepwise-config-export|stepwise-config-import> ...
  model <primary|unprimary> <provider-id>
  case <copy|export|import|conclusion-confirm|conclusion-reject> ...

所有写入操作都可加 --dry-run 仅查看最终请求。运行 talos <命令> --help 查看该命令说明。`;
}

function optionValues(args, name) {
  const values = [];
  for (let index = 0; index < args.length; index += 1) {
    if (args[index] === name) {
      if (index + 1 >= args.length) throw new CliError(`${name} 缺少值`);
      values.push(args[index + 1]);
      index += 1;
    }
  }
  return values;
}

function option(args, name) {
  return optionValues(args, name).at(-1);
}

function flag(args, name) {
  return args.includes(name);
}

function positional(args) {
  const values = [];
  for (let index = 0; index < args.length; index += 1) {
    if (args[index].startsWith('--') || args[index] === '-H' || args[index] === '-q') {
      if (!['--dry-run', '--raw', '--ready', '--paths', '--force', '--password-stdin'].includes(args[index])) index += 1;
    } else {
      values.push(args[index]);
    }
  }
  return values;
}

function normalizeBaseUrl(value) {
  let url;
  try { url = new URL(value.trim()); } catch { throw new CliError('--base-url 必须是绝对 HTTP(S) URL'); }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new CliError('--base-url 只能是无凭据、无查询参数、无片段的 HTTP(S) URL');
  }
  return url.toString().replace(/\/$/, '');
}

async function loadConfig(path = CONFIG_PATH) {
  let data;
  try { data = JSON.parse(await readFile(path, 'utf8')); } catch {
    throw new CliError(`尚未配置 Talos。请执行：talos config init --base-url <URL>（${path}）`);
  }
  if (typeof data?.base_url !== 'string') throw new CliError(`配置 ${path} 未定义 base_url`);
  return { baseUrl: normalizeBaseUrl(data.base_url) };
}

async function saveConfig(baseUrl, force) {
  try { await readFile(CONFIG_PATH); if (!force) throw new CliError(`配置已存在于 ${CONFIG_PATH}；传入 --force 可覆盖`); }
  catch (error) { if (error instanceof CliError) throw error; }
  const value = normalizeBaseUrl(baseUrl);
  await mkdir(dirname(CONFIG_PATH), { recursive: true, mode: 0o700 });
  await writeFile(CONFIG_PATH, `${JSON.stringify({ base_url: value }, null, 2)}\n`, { mode: 0o600 });
  return value;
}

async function loadAuth(baseUrl) {
  let data;
  try {
    data = JSON.parse(await readFile(AUTH_PATH, 'utf8'));
  } catch (error) {
    if (error?.code === 'ENOENT') {
      throw new CliError(`尚未登录 Talos。请执行：talos auth login（${AUTH_PATH}）`);
    }
    throw new CliError(`无法读取 Talos 登录会话 ${AUTH_PATH}：${error.message}`);
  }
  if (typeof data?.base_url !== 'string' || typeof data?.session_token !== 'string' || !data.session_token) {
    throw new CliError(`登录会话 ${AUTH_PATH} 格式无效；请重新执行 talos auth login`);
  }
  if (normalizeBaseUrl(data.base_url) !== baseUrl) {
    throw new CliError(`登录会话属于其他 Talos 地址；请对 ${baseUrl} 重新执行 talos auth login`);
  }
  return data.session_token;
}

async function saveAuth(baseUrl, sessionToken) {
  await mkdir(dirname(AUTH_PATH), { recursive: true, mode: 0o700 });
  await writeFile(AUTH_PATH, `${JSON.stringify({ base_url: baseUrl, session_token: sessionToken }, null, 2)}\n`, { mode: 0o600 });
  await chmod(AUTH_PATH, 0o600);
}

async function clearAuth() {
  await rm(AUTH_PATH, { force: true });
}

function parseJson(value, source) {
  try { return JSON.parse(value); } catch (error) { throw new CliError(`${source} 必须是合法 JSON：${error.message}`); }
}

async function payload(args) {
  const inline = option(args, '--data');
  const file = option(args, '--data-file');
  if (inline && file) throw new CliError('--data 与 --data-file 只能使用其中一个');
  if (file) return parseJson(await readFile(resolve(file), 'utf8'), '--data-file');
  return inline ? parseJson(inline, '--data') : undefined;
}

function pairs(values, separator, label) {
  return values.map((value) => {
    const index = value.indexOf(separator);
    if (index <= 0) throw new CliError(`${label} 必须使用 name${separator}value 形式`);
    return [value.slice(0, index), value.slice(index + 1)];
  });
}

function pathUrl(baseUrl, path, { raw = false, query = [] } = {}) {
  if (!path.startsWith('/') || /^https?:/i.test(path) || path.includes('#')) {
    throw new CliError('PATH 必须是以 / 开头的相对平台路径，不能是完整 URL');
  }
  const url = new URL(baseUrl);
  const apiPath = raw || path.startsWith(`${API_PREFIX}/`) ? path : `${API_PREFIX}${path}`;
  url.pathname = `${url.pathname.replace(/\/$/, '')}${apiPath}`;
  for (const [name, value] of query) url.searchParams.append(name, value);
  return url;
}

function headers(args) { return Object.fromEntries(pairs(optionValues(args, '-H').concat(optionValues(args, '--header')), ':', '--header').map(([name, value]) => [name.trim(), value.trim()])); }

function requireIdempotencyKey(args, command) {
  const key = Object.entries(headers(args)).find(([name]) => name.toLowerCase() === 'idempotency-key')?.[1]?.trim();
  if (!key) throw new CliError(`${command} 需要 -H 'Idempotency-Key: <uuid>'`);
  return key;
}
function queries(args) { return pairs(optionValues(args, '-q').concat(optionValues(args, '--query')), '=', '--query'); }

function sessionTokenFrom(response) {
  const values = typeof response.headers.getSetCookie === 'function'
    ? response.headers.getSetCookie()
    : [response.headers.get('set-cookie')].filter(Boolean);
  for (const value of values) {
    const match = new RegExp(`(?:^|;\\s*)${SESSION_COOKIE}=([^;]+)`).exec(value);
    if (match) return match[1];
  }
  throw new CliError('登录响应没有返回 Talos 会话 Cookie');
}

async function request(method, path, args, {
  raw = false, body, form, query = [], authenticated = true, captureSession = false,
} = {}) {
  const { baseUrl } = await loadConfig();
  const url = pathUrl(baseUrl, path, { raw, query: [...queries(args), ...query] });
  const requestBody = body === undefined ? await payload(args) : body;
  if (flag(args, '--dry-run')) return { method, url: url.toString(), payload: requestBody ?? form ?? null };
  const suppliedHeaders = headers(args);
  if (Object.keys(suppliedHeaders).some((name) => name.toLowerCase() === 'cookie')) {
    throw new CliError('不要用 --header 传入 Cookie；请执行 talos auth login');
  }
  const requestHeaders = { Accept: 'application/json', ...suppliedHeaders };
  if (authenticated) requestHeaders.Cookie = `${SESSION_COOKIE}=${await loadAuth(baseUrl)}`;
  let encoded;
  if (form) { encoded = form; } else if (requestBody !== undefined) { encoded = JSON.stringify(requestBody); requestHeaders['Content-Type'] ||= 'application/json'; }
  let response;
  try { response = await fetch(url, { method, headers: requestHeaders, body: encoded }); } catch (error) { throw new CliError(`无法连接 Talos ${url}：${error.message}`); }
  const text = await response.text();
  let value;
  try { value = text ? JSON.parse(text) : { status: response.status }; } catch { value = { status: response.status, body: text }; }
  if (!response.ok) throw new CliError(`HTTP ${response.status}: ${JSON.stringify(value)}`);
  return captureSession ? { value, sessionToken: sessionTokenFrom(response), baseUrl } : value;
}

async function download(path, output, args) {
  const { baseUrl } = await loadConfig();
  const url = pathUrl(baseUrl, path, { query: queries(args) });
  if (flag(args, '--dry-run')) return { method: 'GET', url: url.toString(), output };
  const suppliedHeaders = headers(args);
  if (Object.keys(suppliedHeaders).some((name) => name.toLowerCase() === 'cookie')) {
    throw new CliError('不要用 --header 传入 Cookie；请执行 talos auth login');
  }
  const response = await fetch(url, {
    headers: { Accept: 'application/zip', ...suppliedHeaders, Cookie: `${SESSION_COOKIE}=${await loadAuth(baseUrl)}` },
  });
  if (!response.ok) {
    const text = await response.text();
    let value;
    try { value = text ? JSON.parse(text) : { status: response.status }; } catch { value = { status: response.status, body: text }; }
    throw new CliError(`HTTP ${response.status}: ${JSON.stringify(value)}`);
  }
  await mkdir(dirname(output), { recursive: true, mode: 0o700 });
  await writeFile(output, Buffer.from(await response.arrayBuffer()), { flag: 'wx', mode: 0o600 });
  return { downloaded: true, output, url: url.toString() };
}

async function promptText(label) {
  if (!process.stdin.isTTY) throw new CliError(`${label.replace(/[:：]\s*$/, '')} 缺少值`);
  const reader = createInterface({ input: process.stdin, output: process.stderr });
  try { return (await reader.question(label)).trim(); } finally { reader.close(); }
}

async function promptSecret(label) {
  if (!process.stdin.isTTY || typeof process.stdin.setRawMode !== 'function') {
    throw new CliError('非交互环境请使用 --password-stdin 从标准输入传入密码');
  }
  process.stderr.write(label);
  const wasRaw = process.stdin.isRaw;
  process.stdin.setRawMode(true);
  process.stdin.resume();
  process.stdin.setEncoding('utf8');
  return new Promise((resolveSecret, reject) => {
    let value = '';
    const finish = (error) => {
      process.stdin.off('data', onData);
      process.stdin.setRawMode(Boolean(wasRaw));
      process.stdin.pause();
      process.stderr.write('\n');
      if (error) reject(error); else resolveSecret(value);
    };
    const onData = (chunk) => {
      for (const character of chunk) {
        if (character === '\u0003') return finish(new CliError('已取消登录'));
        if (character === '\r' || character === '\n') return finish();
        if (character === '\u007f' || character === '\b') {
          if (value) { value = value.slice(0, -1); process.stderr.write('\b \b'); }
        } else {
          value += character;
          process.stderr.write('•');
        }
      }
    };
    process.stdin.on('data', onData);
  });
}

async function passwordFrom(args) {
  if (!flag(args, '--password-stdin')) return promptSecret('密码：');
  let value = '';
  for await (const chunk of process.stdin) value += String(chunk);
  return value.replace(/\r?\n$/, '');
}

async function auth(args) {
  const [action] = positional(args);
  if (action === 'login') {
    if (flag(args, '--dry-run')) throw new CliError('auth login 不支持 --dry-run，避免密码进入输出');
    const username = (option(args, '--username') || await promptText('用户名：')).trim();
    const password = await passwordFrom(args);
    if (!username || !password) throw new CliError('用户名和密码不能为空');
    const result = await request('POST', '/auth/login', args, {
      body: { username, password }, authenticated: false, captureSession: true,
    });
    await saveAuth(result.baseUrl, result.sessionToken);
    return { authenticated: true, auth_path: AUTH_PATH, user: result.value };
  }
  if (action === 'status') {
    const user = await request('GET', '/auth/me', args);
    return { authenticated: true, auth_path: AUTH_PATH, user };
  }
  if (action === 'logout') {
    await request('POST', '/auth/logout', args, { body: {} });
    await clearAuth();
    return { authenticated: false, auth_path: AUTH_PATH };
  }
  throw new CliError('auth 支持 login|status|logout');
}

async function objectPayload(args, defaults = {}) {
  const value = await payload(args);
  if (value === undefined) return defaults;
  if (value === null || Array.isArray(value) || typeof value !== 'object') {
    throw new CliError('--data 请求体必须是 JSON 对象');
  }
  return { ...value, ...defaults };
}

function openapiPaths(document) {
  if (!document || typeof document !== 'object' || !document.paths || typeof document.paths !== 'object') {
    throw new CliError('OpenAPI 文档不包含 paths 对象');
  }
  const methods = new Set(['get', 'post', 'put', 'patch', 'delete']);
  return Object.entries(document.paths)
    .flatMap(([path, operations]) => (operations && typeof operations === 'object'
      ? Object.keys(operations)
        .filter((method) => methods.has(method.toLowerCase()))
        .map((method) => ({ method: method.toUpperCase(), path }))
      : []))
    .sort((left, right) => left.path.localeCompare(right.path) || left.method.localeCompare(right.method));
}

function print(value) { process.stdout.write(`${JSON.stringify(value, null, 2)}\n`); }

const resourceRoutes = {
  node: '/node-assets',
  'node-directory': '/node-directories',
  flow: '/flows',
  environment: '/terminal-environments',
};

async function crud(command, args) {
  const [action, id] = positional(args);
  const route = resourceRoutes[command];
  const methods = { list: 'GET', get: 'GET', create: 'POST', update: 'PUT', delete: 'DELETE' };
  if (!methods[action]) throw new CliError(`${command} 支持 list|get|create|update|delete`);
  if (['get', 'update', 'delete'].includes(action) && !id) throw new CliError(`${command} ${action} 必须提供 ID`);
  if (['list', 'create'].includes(action) && id) throw new CliError(`${command} ${action} 不接受 ID`);
  return request(methods[action], id ? `${route}/${id}` : route, args);
}

async function nodeDirectory(args) {
  const [action, id] = positional(args);
  if (action === 'list') return request('GET', '/node-directories', args);
  if (action === 'create') return request('POST', '/node-directories', args);
  if (action === 'delete') {
    if (!id) throw new CliError('node-directory delete 必须提供目录 ID');
    return request('DELETE', `/node-directories/${id}`, args);
  }
  if (action === 'delete-many') {
    const ids = optionValues(args, '--id');
    if (!ids.length) throw new CliError('node-directory delete-many 至少需要一个 --id');
    return request('DELETE', '/node-directories', args, { body: { ids } });
  }
  throw new CliError('node-directory 支持 list|create|delete|delete-many');
}

async function capability(args) {
  const [action, id] = positional(args);
  if (action === 'list') return request('GET', '/capabilities', args);
  if (action === 'configurable') return request('GET', '/user-configurable-capabilities', args);
  if (action === 'market-sources') return request('GET', '/market-sources', args);
  if (action === 'market-sources-update') return request('PUT', '/market-sources', args);
  if (action === 'market-skill-validate') return request('POST', '/market-skill-imports/validate', args);
  if (action === 'market-skills' || action === 'market-plugins') {
    if (!id) throw new CliError(`capability ${action} 需要市场来源 ID`);
    return request('GET', `/market-sources/${id}/${action === 'market-skills' ? 'skills' : 'plugins'}`, args);
  }
  if (action === 'download') {
    if (!id) throw new CliError('capability download 需要能力 ID');
    const output = option(args, '--output');
    if (!output) throw new CliError('capability download 需要 --output <ZIP 文件>');
    return download(`/capabilities/${id}/package`, resolve(output), args);
  }
  if (action === 'marketplace') {
    if (id) throw new CliError('capability marketplace 不接受 ID');
    return request('GET', '/plugin-marketplace-catalogs/openhands', args);
  }
  if (action === 'marketplace-preview') {
    if (id) throw new CliError('capability marketplace-preview 不接受 ID');
    return request('POST', '/plugin-marketplace-catalogs/preview', args);
  }
  if (action === 'marketplace-resolve') {
    if (id) throw new CliError('capability marketplace-resolve 不接受 ID');
    return request('POST', '/plugin-source-resolutions/marketplace', args);
  }
  if (action === 'plugin-resolution') {
    if (!id) throw new CliError('capability plugin-resolution 需要 resolution ID');
    return request('GET', `/plugin-source-resolutions/${id}`, args);
  }
  if (action === 'plugin-publish') {
    if (!id) throw new CliError('capability plugin-publish 需要 resolution ID');
    return request('POST', `/plugin-source-resolutions/${id}/publish`, args);
  }
  if (action === 'validate' || action === 'import') {
    const type = option(args, '--type');
    const source = option(args, '--file');
    if (!type || !source) throw new CliError(`capability ${action} 需要 --type 和 --file`);
    const file = resolve(source);
    const content = await readFile(file);
    const body = { capability_type: type, filename: basename(file), content_base64: content.toString('base64') };
    if (type === 'HOOK') {
      const name = option(args, '--hook-name');
      const event = option(args, '--hook-event');
      const mode = option(args, '--hook-mode');
      if (!name || !event || !mode) {
        throw new CliError('HOOK 导入需要 --hook-name、--hook-event 和 --hook-mode');
      }
      if (!['pre_tool_use', 'post_tool_use', 'user_prompt_submit', 'session_start', 'session_end', 'stop'].includes(event)) {
        throw new CliError('--hook-event 必须是 OpenHands 支持的生命周期事件');
      }
      if (!['PROMPT', 'SCRIPT'].includes(mode)) {
        throw new CliError('--hook-mode 必须是 PROMPT 或 SCRIPT');
      }
      Object.assign(body, {
        hook_name: name,
        hook_description: option(args, '--hook-description') || '',
        hook_event: event,
        hook_matcher: option(args, '--hook-matcher') || '*',
        hook_mode: mode,
      });
    }
    if (flag(args, '--platform-managed') && type !== 'MCP') throw new CliError('--platform-managed 仅适用于 MCP');
    const validated = await request('POST', '/capability-imports/validate', args, {
      body, query: flag(args, '--platform-managed') ? [['platform_managed', 'true']] : [],
    });
    if (action === 'validate' || flag(args, '--dry-run')) return validated;
    return request('POST', '/capability-imports', args, { body: { import_token: validated.import_token } });
  }
  if (action === 'commit') {
    const token = option(args, '--import-token') || id;
    if (!token) throw new CliError('capability commit 需要 --import-token');
    return request('POST', '/capability-imports', args, { body: { import_token: token } });
  }
  throw new CliError('capability 支持 list|configurable|validate|commit|import|download|marketplace|marketplace-preview|marketplace-resolve|plugin-resolution|plugin-publish|market-sources|market-sources-update|market-skills|market-plugins|market-skill-validate');
}

async function eventTrigger(args) {
  const [action, key] = positional(args);
  if (action === 'list') {
    if (key) throw new CliError('event-trigger list 不接受 trigger key');
    return request('GET', '/event-triggers', args);
  }
  if (action === 'create') {
    if (key) throw new CliError('event-trigger create 不接受 trigger key；请在请求体提供 trigger_key');
    return request('POST', '/event-triggers', args);
  }
  if (!key) throw new CliError(`event-trigger ${action || ''} 需要 trigger key`);
  if (action === 'get') return request('GET', `/event-triggers/${key}`, args);
  if (action === 'version') return request('POST', `/event-triggers/${key}/versions`, args);
  throw new CliError('event-trigger 支持 list|get|create|version');
}

async function environment(args) {
  const [action, id] = positional(args);
  if (['list', 'get', 'create', 'update', 'delete'].includes(action)) return crud('environment', args);
  if (action === 'setup') { if (!id) throw new CliError('environment setup 需要环境 ID'); return request('POST', `/terminal-environments/${id}/setup-sessions`, args, { body: await objectPayload(args) }); }
  if (action === 'publish') {
    if (!id) throw new CliError('environment publish 需要 Setup Session ID');
    const description = option(args, '--description');
    return request('POST', `/environment-setup-sessions/${id}/publish`, args, {
      body: await objectPayload(args, description === undefined ? {} : { description }),
    });
  }
  if (action === 'stop') { if (!id) throw new CliError('environment stop 需要 Setup Session ID'); return request('DELETE', `/environment-setup-sessions/${id}`, args); }
  if (action === 'version-delete') {
    const versionId = option(args, '--version');
    if (!id || !versionId) throw new CliError('environment version-delete 需要环境 ID 和 --version');
    return request('DELETE', `/terminal-environments/${id}/versions/${versionId}`, args);
  }
  throw new CliError('environment 支持 list|get|create|update|delete|setup|publish|stop|version-delete');
}

async function credential(args) {
  const [action, id] = positional(args);
  if (action === 'list') return request('GET', '/website-credentials', args);
  if (action === 'create') return request('POST', '/website-credentials', args);
  if (action === 'delete-many') {
    const ids = optionValues(args, '--id');
    if (!ids.length) throw new CliError('credential delete-many 至少需要一个 --id');
    return request('DELETE', '/website-credentials', args, { body: { ids } });
  }
  if (!id) throw new CliError(`credential ${action || ''} 需要认证 ID`);
  if (action === 'update') return request('PUT', `/website-credentials/${id}`, args);
  if (action === 'delete') return request('DELETE', `/website-credentials/${id}`, args);
  throw new CliError('credential 支持 list|create|update|delete|delete-many');
}

async function flow(args) {
  const [action, id] = positional(args);
  if (['list', 'get', 'create', 'update', 'delete'].includes(action)) return crud('flow', args);
  if (action === 'validate') { if (!id) throw new CliError('flow validate 需要流程 ID'); return request('POST', `/flows/${id}/validate`, args, { body: {} }); }
  throw new CliError('flow 支持 list|get|create|update|validate|delete');
}

function workspaceScope(args) {
  const bindingId = option(args, '--binding');
  const workDirectoryId = option(args, '--work-directory');
  return [
    ...(bindingId ? [['binding_id', bindingId]] : []),
    ...(workDirectoryId ? [['work_directory_id', workDirectoryId]] : []),
  ];
}

function workspaceDirectoryQuery(args) {
  const parentPath = option(args, '--parent-path');
  const cursor = option(args, '--cursor');
  const limit = option(args, '--limit');
  const query = workspaceScope(args);
  if (parentPath) query.push(['parent_path', parentPath]);
  if (cursor) query.push(['cursor', cursor]);
  if (limit !== undefined) {
    const value = Number(limit);
    if (!Number.isSafeInteger(value) || value < 1 || value > 250) {
      throw new CliError('workspace-directory 的 --limit 必须为 1 到 250 的整数');
    }
    query.push(['limit', String(value)]);
  }
  return query;
}

function workspaceDetailsQuery(args) {
  return [
    ...workspaceScope(args),
    ...(flag(args, '--full-index') ? [['full_index', 'true']] : []),
  ];
}

function workspaceGitQuery(args, { commit = false, path = false } = {}) {
  const repositoryPath = option(args, '--repository-path');
  if (!repositoryPath) throw new CliError('工作区 Git 操作需要 --repository-path');
  const query = [['repository_path', repositoryPath], ...workspaceScope(args)];
  if (commit) {
    const value = option(args, '--commit');
    if (!value) throw new CliError('工作区 Git 提交操作需要 --commit');
    query.push(['commit', value]);
  }
  if (path) {
    const value = option(args, '--path');
    if (!value) throw new CliError('工作区 Git Diff 操作需要 --path');
    query.push(['path', value]);
  }
  return query;
}

async function run(args) {
  const [action, id] = positional(args);
  if (action === 'list') return request('GET', '/flow-runs', args);
  if (action === 'start') {
    const flowId = option(args, '--flow'); const environmentVersion = option(args, '--environment-version');
    if (!flowId || !environmentVersion) throw new CliError('run start 需要 --flow 和 --environment-version');
    const body = await objectPayload(args, {
      environment_version_id: environmentVersion,
      ...(option(args, '--name') ? { name: option(args, '--name') } : {}),
    });
    return request('POST', `/flows/${flowId}/runs`, args, { body });
  }
  if (action === 'reconcile-runtime-completion') {
    if (!id) throw new CliError('run reconcile-runtime-completion 需要 Attempt ID');
    return request('POST', `/node-attempts/${id}/reconcile-runtime-completion`, args, { body: await objectPayload(args) });
  }
  if (!id) throw new CliError(`run ${action || ''} 需要 FlowRun ID`);
  if (action === 'stepwise-runtime-ports') {
    return request('PUT', `/flow-runs/${id}/stepwise-runtime-ports`, args);
  }
  if (action === 'stepwise-config-export' || action === 'stepwise-config-import') {
    const operation = action === 'stepwise-config-export' ? 'config-exports' : 'config-imports';
    return request('POST', `/flow-runs/${id}/stepwise-runs/${operation}`, args);
  }
  if (action === 'automatic-config-export') {
    return request('POST', `/flow-runs/${id}/automatic-runs/config-exports`, args, { body: await objectPayload(args) });
  }
  if (action === 'automatic-config-import') {
    return request('POST', `/flow-runs/${id}/automatic-runs/config-imports`, args, { body: await objectPayload(args) });
  }
  if (action === 'node' || action === 'node-copy' || action === 'node-delete') {
    const nodeRunId = option(args, '--node');
    if (!nodeRunId) throw new CliError(`run ${action} 需要 --node <node-run-id>`);
    const path = `/flow-runs/${id}/nodes/${nodeRunId}`;
    if (action === 'node') return request('GET', path, args);
    if (action === 'node-copy') return request('POST', `${path}/copy`, args, { body: await objectPayload(args) });
    return request('DELETE', path, args);
  }
  if (action === 'stepwise-draft' || action === 'stepwise-start') {
    const nodeKey = option(args, '--node-key');
    if (!nodeKey) throw new CliError(`run ${action} 需要 --node-key <flow-node-key>`);
    const path = `/flow-runs/${id}/stepwise-node-drafts/${nodeKey}`;
    if (action === 'stepwise-draft') return request('PUT', path, args, { body: await objectPayload(args) });
    requireIdempotencyKey(args, 'run stepwise-start');
    return request('POST', `${path}/start`, args, { body: await objectPayload(args) });
  }
  const attemptId = option(args, '--attempt');
  const workspaceBase = attemptId
    ? `/flow-runs/${id}/node-attempts/${attemptId}/agent-sessions`
    : null;
  if (action === 'pin' || action === 'unpin') {
    if (!workspaceBase) throw new CliError(`run ${action} 需要 --attempt <attempt-id>`);
    const bindingId = option(args, '--binding');
    if (!bindingId) throw new CliError(`run ${action} 需要 --binding <binding-id>`);
    return request('PUT', `${workspaceBase}/${bindingId}/pinned`, args, {
      body: { pinned: action === 'pin' },
    });
  }
  if (['workspace-details', 'workspace-directory', 'workspace-git-repositories', 'workspace-git-log', 'workspace-git-commit', 'workspace-git-diff', 'workspace-entry-create'].includes(action)) {
    if (!workspaceBase) throw new CliError(`run ${action} 需要 --attempt <attempt-id>`);
    if (action === 'workspace-details') {
      return request('GET', `${workspaceBase}/workspace`, args, { query: workspaceDetailsQuery(args) });
    }
    if (action === 'workspace-directory') {
      return request('GET', `${workspaceBase}/workspace/directory`, args, { query: workspaceDirectoryQuery(args) });
    }
    if (action === 'workspace-git-repositories') {
      return request('GET', `${workspaceBase}/workspace/git/repositories`, args, { query: workspaceScope(args) });
    }
    if (action === 'workspace-git-log') {
      return request('GET', `${workspaceBase}/workspace/git/log`, args, { query: workspaceGitQuery(args) });
    }
    if (action === 'workspace-git-commit') {
      return request('GET', `${workspaceBase}/workspace/git/commit`, args, { query: workspaceGitQuery(args, { commit: true }) });
    }
    if (action === 'workspace-git-diff') {
      return request('GET', `${workspaceBase}/workspace/git/diff`, args, { query: workspaceGitQuery(args, { commit: true, path: true }) });
    }
    if (action === 'workspace-entry-create') {
      return request('POST', `${workspaceBase}/workspace/entries`, args, { body: await objectPayload(args), query: workspaceScope(args) });
    }
  }
  if (['hydration', 'head', 'readiness', 'context', 'condense', 'capabilities-register'].includes(action)) {
    if (!workspaceBase) throw new CliError(`run ${action} 需要 --attempt <attempt-id>`);
    const bindingId = option(args, '--binding');
    if (!bindingId) throw new CliError(`run ${action} 需要 --binding <binding-id>`);
    const route = {
      hydration: ['GET', 'hydration'],
      head: ['GET', 'head'],
      readiness: ['GET', 'input-readiness'],
      context: ['GET', 'context'],
      condense: ['POST', 'condense'],
      'capabilities-register': ['POST', 'capabilities/batch'],
    }[action];
    return request(route[0], `${workspaceBase}/${bindingId}/${route[1]}`, args);
  }
  if (action === 'workspace-delete') {
    const paths = optionValues(args, '--path');
    if (!attemptId || !paths.length) {
      throw new CliError('run workspace-delete 需要 FlowRun ID、--attempt 和至少一个 --path');
    }
    return request('DELETE', `/flow-runs/${id}/node-attempts/${attemptId}/agent-sessions/workspace/entries`, args, {
      body: { paths },
      query: workspaceScope(args),
    });
  }
  if (action === 'work-directory-delete') {
    const attemptId = option(args, '--attempt');
    const workDirectoryId = option(args, '--work-directory');
    if (!attemptId || !workDirectoryId) {
      throw new CliError('run work-directory-delete 需要 FlowRun ID、--attempt 和 --work-directory');
    }
    return request('DELETE', `/flow-runs/${id}/node-attempts/${attemptId}/agent-sessions/work-directories/${workDirectoryId}`, args);
  }
  if (action === 'get') return request('GET', `/flow-runs/${id}`, args);
  if (action === 'delete') return request('DELETE', `/flow-runs/${id}`, args);
  if (action === 'runtime') return request('GET', `/flow-runs/${id}/runtime`, args);
  if (action === 'replace') return request('POST', `/flow-runs/${id}/runtime/replacements`, args);
  if (action === 'pause' || action === 'resume') {
    const body = await objectPayload(args);
    if (!Number.isInteger(body.expected_generation) || !Number.isInteger(body.expected_session_row_version)) {
      throw new CliError(`run ${action} 需要 --data 或 --data-file，且必须包含整数 expected_generation 和 expected_session_row_version`);
    }
    return request('POST', `/flow-runs/${id}/runtime/${action}`, args, { body });
  }
  if (action === 'cancel') return request('POST', `/flow-runs/${id}/cancel`, args, { body: {} });
  if (action === 'complete') return request('POST', `/flow-runs/${id}/complete`, args, { body: {} });
  if (action === 'events') return request('GET', `/flow-runs/${id}/events`, args);
  throw new CliError('run 支持 list|get|start|delete|runtime|replace|pause|resume|cancel|complete|events|node|node-copy|node-delete|pin|unpin|stepwise-draft|stepwise-start|workspace-details|workspace-directory|workspace-git-repositories|workspace-git-log|workspace-git-commit|workspace-git-diff|workspace-entry-create|workspace-delete|work-directory-delete|hydration|head|readiness|context|condense|capabilities-register|stepwise-runtime-ports|stepwise-config-export|stepwise-config-import|automatic-config-export|automatic-config-import|reconcile-runtime-completion');
}

async function schedule(args) {
  const [action, id] = positional(args);
  if (action === 'list') {
    if (id) throw new CliError('schedule list 不接受 ID');
    return request('GET', '/flow-run-schedules', args);
  }
  if (action === 'templates') {
    if (id) throw new CliError('schedule templates 不接受 ID');
    return request('GET', '/flow-run-schedule-templates', args);
  }
  if (action === 'create') {
    if (id) throw new CliError('schedule create 不接受 ID');
    return request('POST', '/flow-run-schedules', args);
  }
  if (!id) throw new CliError(`schedule ${action || ''} 需要调度 ID`);
  if (action === 'occurrences') {
    const page = option(args, '--page');
    const pageSize = option(args, '--page-size');
    const query = [];
    if (page !== undefined) {
      const value = Number(page);
      if (!Number.isSafeInteger(value) || value < 1) throw new CliError('schedule occurrences 的 --page 必须为正整数');
      query.push(['page', String(value)]);
    }
    if (pageSize !== undefined) {
      const value = Number(pageSize);
      if (!Number.isSafeInteger(value) || value < 1 || value > 100) throw new CliError('schedule occurrences 的 --page-size 必须为 1 到 100 的整数');
      query.push(['page_size', String(value)]);
    }
    return request('GET', `/flow-run-schedules/${id}/occurrences`, args, { query });
  }
  if (action === 'pause' || action === 'resume') {
    const expected = Number(option(args, '--expected-row-version'));
    if (!Number.isSafeInteger(expected) || expected < 1) {
      throw new CliError(`schedule ${action} 需要正整数 --expected-row-version`);
    }
    return request('PUT', `/flow-run-schedules/${id}/state`, args, {
      body: { expected_row_version: expected, status: action === 'pause' ? 'PAUSED' : 'ACTIVE' },
    });
  }
  if (action === 'trigger') return request('POST', `/flow-run-schedules/${id}/trigger`, args, { body: {} });
  if (action === 'delete') return request('DELETE', `/flow-run-schedules/${id}`, args);
  throw new CliError('schedule 支持 list|templates|occurrences|create|pause|resume|trigger|delete');
}

async function model(args) {
  const [action, id] = positional(args);
  if (action === 'list') return request('GET', '/model-providers', args);
  if (action === 'create') return request('POST', '/model-providers', args);
  if (action === 'discover') {
    return id
      ? request('POST', `/model-providers/${id}/discover-models`, args)
      : request('POST', '/model-providers/discover-models', args);
  }
  if (!id) throw new CliError(`model ${action || ''} 需要模型供应商 ID`);
  if (action === 'primary') return request('POST', `/model-providers/${id}/primary`, args);
  if (action === 'unprimary') return request('DELETE', `/model-providers/${id}/primary`, args);
  if (action === 'usage') return request('GET', `/model-providers/${id}/usage`, args);
  if (action === 'update') return request('PUT', `/model-providers/${id}`, args);
  if (action === 'delete') return request('DELETE', `/model-providers/${id}`, args);
  if (action === 'test') return request('POST', `/model-providers/${id}/test`, args);
  if (action === 'oauth-start') return request('POST', `/model-providers/${id}/oauth/device/start`, args, { body: await objectPayload(args) });
  if (action === 'oauth-poll') return request('POST', `/model-providers/${id}/oauth/device/poll`, args, { body: await objectPayload(args) });
  if (action === 'oauth-status') return request('GET', `/model-providers/${id}/oauth/status`, args);
  if (action === 'oauth-revoke') return request('DELETE', `/model-providers/${id}/oauth`, args);
  throw new CliError('model 支持 list|create|update|delete|discover|usage|test|oauth-start|oauth-poll|oauth-status|oauth-revoke|primary|unprimary');
}

async function agent(args) {
  const [action, workspace, binding] = positional(args);
  if (action === 'default') return request('GET', '/agent-workspaces/default', args);
  if (!workspace) throw new CliError(`agent ${action || ''} 需要 workspace ID`);
  const base = `/agent-workspaces/${workspace}`;
  if (action === 'workspace') return request('GET', base, args);
  if (action === 'runtime') return request('GET', `${base}/runtime`, args);
  if (action === 'runtime-replace') {
    requireIdempotencyKey(args, 'agent runtime-replace');
    return request('POST', `${base}/runtime/replacements`, args, { body: {} });
  }
  if (action === 'conversations') return request('GET', `${base}/conversations`, args);
  if (action === 'activity') return request('GET', `${base}/conversation-activity`, args);
  if (action === 'management-workspaces') return request('GET', `${base}/conversation-management/workspaces`, args);
  if (action === 'pinned-conversations') return request('GET', `${base}/pinned-conversations`, args);
  if (action === 'conversation-management') {
    const workDirectoryId = option(args, '--work-directory');
    return request('GET', `${base}/conversation-management`, args, {
      query: workDirectoryId ? [['work_directory_id', workDirectoryId]] : [],
    });
  }
  if (action === 'conversation-management-delete') {
    const bindingIds = optionValues(args, '--id');
    if (!bindingIds.length) throw new CliError('agent conversation-management-delete 至少需要一个 --id');
    const workDirectoryId = option(args, '--work-directory');
    return request('POST', `${base}/conversation-management/delete`, args, {
      body: { binding_ids: bindingIds },
      query: workDirectoryId ? [['work_directory_id', workDirectoryId]] : [],
    });
  }
  if (action === 'schedules') {
    if (binding) throw new CliError('agent schedules 不接受调度 ID');
    return request('GET', `${base}/conversation-schedules`, args);
  }
  if (action === 'schedule-create') {
    if (binding) throw new CliError('agent schedule-create 不接受调度 ID');
    return request('POST', `${base}/conversation-schedules`, args);
  }
  if (action.startsWith('schedule-')) {
    if (!binding) throw new CliError(`agent ${action} 需要调度 ID`);
    const scheduleBase = `${base}/conversation-schedules/${binding}`;
    if (action === 'schedule-occurrences') return request('GET', `${scheduleBase}/occurrences`, args);
    if (action === 'schedule-conversations') return request('GET', `${scheduleBase}/run-conversations`, args);
    if (action === 'schedule-occurrence-delete') {
      const occurrence = option(args, '--occurrence');
      if (!occurrence) throw new CliError('agent schedule-occurrence-delete 需要 --occurrence <occurrence-id>');
      return request('DELETE', `${scheduleBase}/occurrences/${occurrence}`, args);
    }
    if (action === 'schedule-update') {
      const body = await objectPayload(args);
      if (!Number.isSafeInteger(body.expected_row_version) || body.expected_row_version < 1) {
        throw new CliError('agent schedule-update 需要 --data 或 --data-file，且必须包含正整数 expected_row_version');
      }
      return request('PUT', scheduleBase, args, { body });
    }
    if (action === 'schedule-pause' || action === 'schedule-resume') {
      const expected = Number(option(args, '--expected-row-version'));
      if (!Number.isSafeInteger(expected) || expected < 1) {
        throw new CliError(`agent ${action} 需要正整数 --expected-row-version`);
      }
      return request('PUT', `${scheduleBase}/state`, args, {
        body: { expected_row_version: expected, status: action === 'schedule-pause' ? 'PAUSED' : 'ACTIVE' },
      });
    }
    if (action === 'schedule-trigger') return request('POST', `${scheduleBase}/trigger`, args, { body: {} });
    if (action === 'schedule-delete') return request('DELETE', scheduleBase, args);
  }
  if (action === 'work-directories') return request('GET', `${base}/work-directories`, args);
  if (action === 'work-directory-create') {
    return request('POST', `${base}/work-directories`, args);
  }
  if (action === 'work-directory-delete') {
    if (!binding) throw new CliError('agent work-directory-delete 需要工作目录 ID');
    return request('DELETE', `${base}/work-directories/${binding}`, args);
  }
  if (action === 'work-directory-archive' || action === 'work-directory-restore') {
    if (!binding) throw new CliError(`agent ${action} 需要工作目录 ID`);
    const operation = action === 'work-directory-archive' ? 'archive' : 'restore';
    return request('POST', `${base}/work-directories/${binding}/${operation}`, args);
  }
  if (action === 'workspace-details') {
    return request('GET', `${base}/workspace`, args, { query: workspaceDetailsQuery(args) });
  }
  if (action === 'workspace-directory') {
    return request('GET', `${base}/workspace/directory`, args, { query: workspaceDirectoryQuery(args) });
  }
  if (action === 'workspace-git-repositories') {
    return request('GET', `${base}/workspace/git/repositories`, args, { query: workspaceScope(args) });
  }
  if (action === 'workspace-git-log') {
    return request('GET', `${base}/workspace/git/log`, args, { query: workspaceGitQuery(args) });
  }
  if (action === 'workspace-git-commit') {
    return request('GET', `${base}/workspace/git/commit`, args, { query: workspaceGitQuery(args, { commit: true }) });
  }
  if (action === 'workspace-git-diff') {
    return request('GET', `${base}/workspace/git/diff`, args, { query: workspaceGitQuery(args, { commit: true, path: true }) });
  }
  if (action === 'workspace-entry-create') {
    return request('POST', `${base}/workspace/entries`, args, { body: await objectPayload(args), query: workspaceScope(args) });
  }
  if (action === 'file-delete') {
    const paths = optionValues(args, '--path');
    if (!paths.length) throw new CliError('agent file-delete 至少需要一个 --path <runtime-path>');
    return request('DELETE', `${base}/workspace/entries`, args, {
      body: { paths },
      query: workspaceScope(args),
    });
  }
  if (action === 'create') return request('POST', `${base}/conversations`, args);
  if (action === 'sidebar-create') {
    if (!binding) throw new CliError('agent sidebar-create 需要源会话 binding ID');
    requireIdempotencyKey(args, 'agent sidebar-create');
    return request('POST', `${base}/conversations/${binding}/sidebar`, args, { body: await objectPayload(args) });
  }
  if (!binding) throw new CliError(`agent ${action || ''} 需要会话 binding ID`);
  if (action === 'pin' || action === 'unpin') {
    return request('PUT', `${base}/conversations/${binding}/pinned`, args, {
      body: { pinned: action === 'pin' },
    });
  }
  if (action === 'sidebar') return request('GET', `${base}/sidebars/${binding}`, args);
  if (action === 'sidebar-current') return request('GET', `${base}/conversations/${binding}/sidebar`, args);
  if (action === 'sidebar-close') return request('DELETE', `${base}/sidebars/${binding}`, args);
  if (action === 'conversation') return request('GET', `${base}/conversations/${binding}`, args);
  if (action === 'history' || action === 'hydration' || action === 'head') return request('GET', `${base}/conversations/${binding}/${action}`, args);
  const conversationRoutes = {
    'capabilities-register': ['POST', 'capabilities/batch'],
    credentials: ['GET', 'credential-sync'],
    'credentials-sync': ['POST', 'credential-sync'],
    readiness: ['GET', 'input-readiness'],
    context: ['GET', 'context'],
    'pending-question': ['GET', 'pending-question'],
    condense: ['POST', 'condense'],
    archive: ['POST', 'archive'],
    restore: ['POST', 'restore'],
  };
  if (Object.hasOwn(conversationRoutes, action)) {
    const [method, suffix] = conversationRoutes[action];
    return request(method, `${base}/conversations/${binding}/${suffix}`, args);
  }
  if (action === 'read' || action === 'unread') {
    return request('PUT', `${base}/conversations/${binding}/unread`, args, {
      body: { unread: action === 'unread', unread_origin: 'MANUAL' },
    });
  }
  if (action === 'send') return request('POST', `${base}/conversations/${binding}/messages`, args);
  if (action === 'interrupt') return request('POST', `${base}/conversations/${binding}/interrupt`, args, { body: {} });
  if (action === 'resume') return request('POST', `${base}/conversations/${binding}/resume`, args, { body: {} });
  throw new CliError('agent 子命令无效；运行 talos agent --help 查看支持的操作');
}

async function child(args) {
  const [action, parentId, childId] = positional(args);
  if (!parentId) throw new CliError(`child ${action || ''} 需要父会话 binding ID`);
  const base = `/agent-session-children/${parentId}`;
  if (action === 'list') {
    if (childId) throw new CliError('child list 不接受子会话 ID');
    return request('GET', base, args);
  }
  if (!childId) throw new CliError(`child ${action || ''} 需要子会话 binding ID`);
  const path = `${base}/${childId}`;
  if (['interrupt', 'resume', 'condense'].includes(action)) {
    return request('POST', `${path}/control`, args, { body: { operation: action } });
  }
  if (action === 'read' || action === 'unread') {
    return request('PUT', `${path}/unread`, args, {
      body: { unread: action === 'unread', unread_origin: 'MANUAL' },
    });
  }
  const routes = {
    get: ['GET', ''],
    events: ['GET', '/events'],
    hydration: ['GET', '/hydration'],
    readiness: ['GET', '/input-readiness'],
    context: ['GET', '/context'],
    send: ['POST', '/messages'],
    model: ['POST', '/model'],
    'capabilities-register': ['POST', '/capabilities/batch'],
    credentials: ['GET', '/credentials'],
    'credentials-sync': ['POST', '/credentials/sync'],
    'pending-confirmation': ['GET', '/pending-confirmation'],
    confirm: ['POST', '/pending-confirmation/decision'],
  };
  if (!Object.hasOwn(routes, action)) throw new CliError('child 子命令无效；运行 talos child --help 查看支持的操作');
  const route = routes[action];
  return request(route[0], `${path}${route[1]}`, args);
}

async function upload(args) {
  const [method, path] = positional(args);
  if (!['post', 'put', 'patch'].includes(method) || !path) throw new CliError('upload 用法：upload <post|put|patch> <PATH> --file name=FILE');
  const fields = pairs(optionValues(args, '--form'), '=', '--form');
  const files = pairs(optionValues(args, '--file'), '=', '--file');
  if (!fields.length && !files.length) throw new CliError('upload 至少需要一个 --form 或 --file 参数');
  const summary = {
    fields: Object.fromEntries(fields),
    files: files.map(([name, file]) => ({ field: name, path: resolve(file), filename: basename(file) })),
  };
  if (flag(args, '--dry-run')) return request(method.toUpperCase(), path, args, { body: summary });
  const form = new FormData();
  for (const [name, value] of fields) form.append(name, value);
  for (const [name, file] of files) form.append(name, new Blob([await readFile(resolve(file))]), basename(file));
  return request(method.toUpperCase(), path, args, { form });
}

async function websocket(args) {
  const [path] = positional(args);
  if (!path) throw new CliError('ws 需要 PATH');
  if (headers(args) && Object.keys(headers(args)).length) {
    throw new CliError('ws 暂不支持自定义请求头；当前 Talos WebSocket 接口无需此项');
  }
  const { baseUrl } = await loadConfig();
  const url = pathUrl(baseUrl, path, { query: queries(args) });
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  const maxMessages = Number(option(args, '--max-messages') || 0);
  if (!Number.isInteger(maxMessages) || maxMessages < 0) throw new CliError('--max-messages 必须是大于或等于零的整数');
  let message = option(args, '--message');
  const messageJson = option(args, '--message-json');
  if (message && messageJson) throw new CliError('--message 与 --message-json 只能使用其中一个');
  if (messageJson) message = JSON.stringify(parseJson(messageJson, '--message-json'));
  if (flag(args, '--dry-run')) return { url: url.toString(), message: message || null, max_messages: maxMessages };
  const sessionToken = await loadAuth(baseUrl);
  await new Promise((resolve, reject) => {
    let received = 0;
    let settled = false;
    const finish = (error) => {
      if (settled) return;
      settled = true;
      if (error) reject(error); else resolve();
    };
    const socket = new WebSocket(url, { headers: { Cookie: `${SESSION_COOKIE}=${sessionToken}` } });
    socket.addEventListener('open', () => { if (message) socket.send(message); });
    socket.addEventListener('message', (event) => {
      const text = String(event.data);
      try { print(JSON.parse(text)); } catch { process.stdout.write(`${text}\n`); }
      received += 1;
      if (maxMessages && received >= maxMessages) socket.close(1000, 'message limit reached');
    });
    socket.addEventListener('error', () => finish(new CliError(`无法连接 Talos WebSocket ${url}`)));
    socket.addEventListener('close', () => finish());
    process.once('SIGINT', () => socket.close(1000, 'interrupted'));
  });
  return { status: 'closed', messages: maxMessages || undefined };
}

async function caseSpace(args) {
  const [action, id, sub] = positional(args);
  const base = '/cases';
  const need = (value, what) => { if (!value) throw new CliError(`case ${action} 需要${what}`); return value; };
  const version = (name) => {
    const value = Number(option(args, name));
    if (!Number.isSafeInteger(value) || value < 1) throw new CliError(`case ${action} 需要正整数 ${name}`);
    return value;
  };
  if (action === 'list') return request('GET', base, args);
  if (action === 'create') return request('POST', base, args);
  if (action === 'export') return request('POST', `${base}/export`, args);
  if (action === 'import') return request('POST', `${base}/import`, args);
  need(id, '场景 ID');
  const c = `${base}/${id}`;
  if (action === 'get') return request('GET', c, args);
  if (action === 'copy') return request('POST', `${c}/copy`, args);
  if (action === 'conclusion-confirm' || action === 'conclusion-reject') {
    const operation = action === 'conclusion-confirm' ? 'confirm' : 'reject';
    return request('POST', `${c}/conclusion/${operation}`, args);
  }
  if (action === 'update') return request('PUT', c, args);
  if (action === 'delete') return request('DELETE', c, args);
  if (action === 'path') return request('PUT', `${c}/path`, args);
  if (action === 'session-config') return request('PUT', `${c}/session-config`, args);
  if (action === 'pause' || action === 'resume') {
    return request('PUT', `${c}/coordination-state`, args, {
      body: { expected_row_version: version('--expected-row-version'), state: action === 'pause' ? 'PAUSED' : 'ACTIVE' },
    });
  }
  if (action === 'stage-templates') return request('GET', `${c}/stage-templates`, args);
  if (action === 'artifact-materials') {
    const query = [];
    for (const [flagName, name] of [['--offset', 'offset'], ['--limit', 'limit']]) {
      const value = option(args, flagName);
      if (value !== undefined) {
        const n = Number(value);
        if (!Number.isSafeInteger(n) || n < 0 || (name === 'limit' && (n < 1 || n > 50))) throw new CliError(`case artifact-materials 的 ${flagName} 不合法（offset≥0，limit 1–50）`);
        query.push([name, String(n)]);
      }
    }
    return request('GET', `${c}/artifact-materials`, args, { query });
  }
  if (action === 'material-upload') {
    const file = need(option(args, '--file'), ' --file <本地文件>');
    const expected = version('--expected-row-version');
    const summary = { path: resolve(file), filename: basename(file) };
    if (flag(args, '--dry-run')) return request('POST', `${c}/materials`, args, { body: summary, query: [['expected_row_version', String(expected)]] });
    const form = new FormData();
    form.append('file', new Blob([await readFile(resolve(file))]), basename(file));
    return request('POST', `${c}/materials`, args, { form, query: [['expected_row_version', String(expected)]] });
  }
  if (action === 'material-file') {
    return request('GET', `${c}/materials/file`, args, {
      raw: false, query: [['value', need(option(args, '--value'), ' --value <资料引用>')], ...(flag(args, '--download') ? [['download', 'true']] : [])],
    });
  }
  if (action === 'attach-flow-run') return request('POST', `${c}/flow-runs`, args);
  if (action === 'observe') return request('POST', `${c}/observation-projection`, args, { body: {} });
  if (action === 'proposal-create') return request('POST', `${c}/decision-proposals`, args);
  if (action === 'plan-create') return request('POST', `${c}/control-plans`, args);
  if (action === 'start') {
    requireIdempotencyKey(args, 'case start');
    // The single start entry: raises the Case start event for the coordinator Agent.
    return request('POST', `${c}/start`, args);
  }
  if (action === 'conversation-delete') {
    const binding = option(args, '--binding-id');
    return request('DELETE', `${c}/control-conversation`, args, { query: binding ? [['binding_id', binding]] : [] });
  }
  if (['stage-state', 'stage-bind', 'stage-rerun'].includes(action)) {
    need(sub, '阶段 ID（case ' + action + ' <case-id> <stage-id>）');
    const route = { 'stage-state': ['PUT', 'state'], 'stage-bind': ['PUT', 'flow-run'], 'stage-rerun': ['POST', 'rerun'] }[action];
    return request(route[0], `${c}/stages/${sub}/${route[1]}`, args);
  }
  if (action === 'proposal-execute') return request('POST', `${c}/decision-proposals/${need(sub, '提案 ID')}/execute`, args, { body: {} });
  if (action === 'plan-execute') return request('POST', `${c}/control-plans/${need(sub, '计划 ID')}/execute`, args, { body: {} });
  if (action === 'plan-retry') return request('POST', `${c}/control-plans/${need(sub, '计划 ID')}/retry`, args, { body: {} });
  if (action === 'round') return request('GET', `${c}/control-rounds/${need(sub, '轮次 ID')}`, args);
  if (action === 'round-retry') return request('POST', `${c}/control-rounds/${need(sub, '轮次 ID')}/retry`, args, { body: {} });
  throw new CliError('case 支持 list|get|create|copy|export|import|update|delete|path|session-config|pause|resume|conclusion-confirm|conclusion-reject|stage-templates|artifact-materials|material-upload|material-file|stage-state|stage-bind|attach-flow-run|stage-rerun|observe|proposal-create|proposal-execute|plan-create|plan-execute|plan-retry|start|round|round-retry|conversation-delete');
}

async function main(argv) {
  const [command, ...args] = argv;
  if (!command || flag(args, '--help') || command === '--help') { process.stdout.write(`${usage()}\n`); return; }
  let result;
  if (command === 'config') {
    const [action] = positional(args);
    if (action === 'init') { const baseUrl = option(args, '--base-url'); if (!baseUrl) throw new CliError('config init 需要 --base-url'); result = { config_path: CONFIG_PATH, base_url: await saveConfig(baseUrl, flag(args, '--force')) }; }
    else if (action === 'migrate') {
      const source = resolve(option(args, '--from') || LEGACY_CONFIG_PATH);
      if (source === resolve(CONFIG_PATH)) throw new CliError('迁移来源与目标配置不能相同');
      const { baseUrl } = await loadConfig(source);
      await saveConfig(baseUrl, flag(args, '--force'));
      result = { config_path: CONFIG_PATH, source_path: source, base_url: baseUrl, login_required: true };
    }
    else if (action === 'show') { const { baseUrl } = await loadConfig(); result = { config_path: CONFIG_PATH, base_url: baseUrl }; }
    else throw new CliError('config 支持 init|show|migrate');
  } else if (command === 'auth') result = auth(args);
  else if (command === 'health') result = request('GET', flag(args, '--ready') ? '/health/ready' : '/health', args, { raw: true, authenticated: false });
  else if (command === 'openapi') { result = request('GET', '/openapi.json', args, { raw: true }); if (flag(args, '--paths')) result = openapiPaths(await result); }
  else if (command === 'api') { const [method, path] = positional(args); if (!method || !path) throw new CliError('api 用法：api <method> <PATH>'); result = request(method.toUpperCase(), path, args, { raw: flag(args, '--raw') }); }
  else if (command === 'upload') result = upload(args);
  else if (command === 'ws') result = websocket(args);
  else if (command === 'node') result = crud(command, args);
  else if (command === 'node-directory') result = nodeDirectory(args);
  else if (command === 'capability') result = capability(args);
  else if (command === 'event-trigger') result = eventTrigger(args);
  else if (command === 'environment') result = environment(args);
  else if (command === 'credential') result = credential(args);
  else if (command === 'flow') result = flow(args);
  else if (command === 'run') result = run(args);
  else if (command === 'schedule') result = schedule(args);
  else if (command === 'case') result = caseSpace(args);
  else if (command === 'model') result = model(args);
  else if (command === 'agent') result = agent(args);
  else if (command === 'child') result = child(args);
  else throw new CliError(`未知命令：${command}`);
  print(await result);
}

main(process.argv.slice(2)).catch((error) => { process.stderr.write(`talos: error: ${error.message}\n`); process.exitCode = 2; });
