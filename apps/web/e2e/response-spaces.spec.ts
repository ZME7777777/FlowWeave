import { expect, test } from '@playwright/test';

test('response space loads real projections, preserves drafts and saves roles with current version', async ({ page }) => {
  test.setTimeout(35_000);
  let version = 1;
  const writes: Array<{ role: string; version: number }> = [];
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname.replace(/^.*\/api\/v1/, '');
    let body: unknown = [];
    if (pathname === '/auth/me') body = { id: 'response-user', username: 'tester', role: 'USER', can_use_agent_sessions: true };
    else if (pathname === '/response-spaces') body = [{ id: 'space-a', name: '真实响应空间', status: 'PAUSED', row_version: version }];
    else if (pathname === '/response-spaces/space-a/feishu-connection') body = { configured: false };
    else if (pathname === '/response-spaces/space-a/triggers') body = [];
    else if (pathname === '/response-spaces/space-a/issues') body = { items: [], next_after_number: null };
    else if (pathname === '/response-spaces/space-a/events') body = { items: [], next_cursor: null };
    else if (pathname === '/response-spaces/space-a/triage-sessions') body = { items: [], next_offset: null };
    else if (pathname === '/model-providers') body = [{ id: 'provider-a', name: '已配置供应商', available_for_nodes: true, models: [{ model_name: 'test-model', enabled: true, supported_reasoning_efforts: ['high'] }] }];
    else if (pathname.includes('/configuration/')) {
      const role = pathname.split('/').at(-1)!;
      if (request.method() === 'PUT') {
        const payload = request.postDataJSON();
        writes.push({ role, version: payload.expected_row_version });
        if (payload.expected_row_version !== version) return route.fulfill({ status: 409, contentType: 'application/json', body: JSON.stringify({ error: { code: 'VERSION_CONFLICT', message: '版本冲突' } }) });
        version += 1;
        body = { row_version: version };
      } else body = { configuration: { model_provider_id: 'provider-a', model_name: 'test-model', instructions: role === 'triage' ? '原始分诊要求' : '原始处理要求', capability_version_ids: [], credential_ids: [] }, row_version: version };
    }
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  });
  await page.goto('/');
  await page.getByRole('button', { name: '响应空间', exact: true }).click();
  await expect(page.getByRole('heading', { name: '真实响应空间', exact: true })).toBeVisible();
  await page.getByRole('button', { name: '分诊 Agent', exact: true }).click();
  await page.getByRole('textbox', { name: '分诊要求', exact: true }).fill('新的分诊草稿');
  await page.getByRole('button', { name: '处理 Agent', exact: true }).click();
  await page.getByRole('textbox', { name: '处理要求', exact: true }).fill('新的处理草稿');
  await page.getByRole('button', { name: '分诊 Agent', exact: true }).click();
  await expect(page.getByRole('textbox', { name: '分诊要求', exact: true })).toHaveValue('新的分诊草稿');
  await page.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect(page.getByText('配置已保存', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '处理 Agent', exact: true }).click();
  await expect(page.getByRole('textbox', { name: '处理要求', exact: true })).toHaveValue('新的处理草稿');
  await page.getByRole('button', { name: '保存配置', exact: true }).click();
  await expect.poll(() => writes.length).toBe(2);
  expect(writes).toEqual([{ role: 'triage', version: 1 }, { role: 'handler', version: 2 }]);
});

test('linked events open independently and load subsequent source events', async ({ page }) => {
  test.setTimeout(35_000);
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url());
    const pathname = url.pathname.replace(/^.*\/api\/v1/, '');
    let body: unknown = [];
    if (pathname === '/auth/me') body = { id: 'response-user', username: 'tester', role: 'USER', can_use_agent_sessions: true };
    else if (pathname === '/response-spaces') body = [{ id: 'space-a', name: '验收空间', status: 'PAUSED', row_version: 1 }];
    else if (pathname.endsWith('/feishu-connection')) body = { configured: false };
    else if (pathname === '/response-spaces/space-a/issues') body = { items: [{ id: 'issue-a', issue_number: 1, title: '连接池异常', status: 'OPEN', evidence_version: 2 }], next_after_number: null };
    else if (pathname === '/response-spaces/space-a/issues/issue-a/events') {
      const second = url.searchParams.get('offset') === '1';
      body = { items: [{ id: second ? 'event-b' : 'event-a', content: second ? '第二条来源消息' : '第一条来源消息', trigger_id: 'trigger-a', triage_state: 'DECIDED' }], total: 2, next_offset: second ? null : 1 };
    } else if (pathname === '/response-spaces/space-a/events') body = { items: [], next_cursor: null };
    else if (pathname.endsWith('/triage-sessions')) body = { items: [], next_offset: null };
    else if (pathname.endsWith('/configuration/triage') || pathname.endsWith('/configuration/handler')) body = { configuration: {}, row_version: 1 };
    else if (pathname.endsWith('/events/event-b/original')) body = { original_payload: { text: '第二条原始消息正文' } };
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  });
  await page.goto('/');
  await page.getByRole('button', { name: '响应空间', exact: true }).click();
  await page.getByRole('button', { name: '2 条事件', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '关联事件', exact: true });
  await expect(dialog).toBeVisible();
  await expect(page.getByRole('button', { name: '返回问题库', exact: true })).toHaveCount(0);
  await dialog.getByRole('button', { name: '加载更多', exact: true }).click();
  await expect(dialog.getByText('第二条来源消息', { exact: true })).toBeVisible();
  await dialog.getByText('第二条来源消息', { exact: true }).click();
  await dialog.locator('details').filter({ hasText: '第二条来源消息' }).getByRole('button', { name: '查看原始事件', exact: true }).click();
  await expect(page.getByRole('dialog', { name: '原始事件', exact: true })).toContainText('第二条原始消息正文');
});
