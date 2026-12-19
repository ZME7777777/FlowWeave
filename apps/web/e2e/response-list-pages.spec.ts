import { expect, test } from '@playwright/test';

test('event center searches on server, pages and restores tab query', async ({ page }) => {
  const reads: Array<{ resource: string; query: string; offset: number }> = [];
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^.*\/api\/v1/, '');
    let body: unknown = [];
    if (path === '/auth/me') body = { id: 'tester', username: 'tester', role: 'SUPER_ADMIN', can_use_agent_sessions: true };
    else if (path === '/response-spaces/list-page') {
      const resource = url.searchParams.get('resource') ?? '';
      const query = url.searchParams.get('query') ?? '';
      const offset = Number(url.searchParams.get('offset') ?? 0);
      reads.push({ resource, query, offset });
      if (resource === 'spaces') body = { items: [{ id: 'space-a', name: '验收空间', status: 'PAUSED', row_version: 1 }], total: 1, next_offset: null };
      else if (resource === 'issues') body = { items: [{ id: `issue-${offset}`, issue_number: offset + 1, title: `${query || '全部'}问题-${offset}`, status: 'OPEN', evidence_version: 1, event_count: 2 }], total: 41, next_offset: offset + 20 < 41 ? offset + 20 : null };
      else body = { items: [], total: 0, next_offset: null };
    } else if (path.endsWith('/feishu-connection')) body = { configured: false };
    else if (path.includes('/configuration/')) body = { configuration: {}, row_version: 1 };
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  });
  await page.goto('/');
  await page.getByRole('button', { name: '事件中心', exact: true }).click();
  const search = page.getByRole('textbox', { name: '搜索问题库', exact: true });
  await expect(search).toBeVisible();
  await search.fill('数据库');
  await expect(page.getByText('数据库问题-0', { exact: true })).toBeVisible();
  const pager = page.getByLabel('问题库分页', { exact: true });
  await pager.getByRole('button', { name: '下一页' }).click();
  await expect(page.getByText('数据库问题-20', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '事件池', exact: true }).click();
  await expect(page.getByRole('textbox', { name: '搜索事件池', exact: true })).toBeVisible();
  await page.getByRole('button', { name: /^问题库/ }).click();
  await expect(search).toHaveValue('数据库');
  await expect(page.getByText('数据库问题-20', { exact: true })).toBeVisible();
  await search.fill('超时');
  await expect(page.getByText('超时问题-0', { exact: true })).toBeVisible();
  expect(reads).toContainEqual({ resource: 'issues', query: '数据库', offset: 20 });
  expect(reads).toContainEqual({ resource: 'issues', query: '超时', offset: 0 });
  await expect(page.locator('.rs-rail > footer').getByRole('button', { name: '监听机器人' })).toBeVisible();
});
