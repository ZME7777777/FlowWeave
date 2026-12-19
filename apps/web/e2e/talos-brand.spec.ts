import { expect, test } from '@playwright/test';

test('Talos branding covers login, navigation, favicon and logout without changing account identity', async ({ page }) => {
  let authenticated = false;
  const user = { id: 'brand-admin', username: 'existing-admin', role: 'SUPER_ADMIN', is_super_admin: true, can_use_agent_sessions: true };
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/login')) authenticated = true;
    if (path.endsWith('/auth/logout')) {
      authenticated = false;
      return route.fulfill({ status: 204 });
    }
    if (path.endsWith('/auth/me') || path.endsWith('/auth/login')) {
      return route.fulfill({ status: authenticated ? 200 : 401, contentType: 'application/json', body: JSON.stringify(authenticated ? user : { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }) });
    }
    return route.fulfill({ contentType: 'application/json', body: '[]' });
  });
  await page.goto('/');
  await expect(page).toHaveTitle('Talos');
  await expect(page.getByRole('heading', { name: '登录 Talos' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Talos 产品介绍' })).toBeVisible();
  await expect(page.getByText('AI COLLABORATION PLATFORM', { exact: true })).toBeVisible();
  await expect(page.locator('body')).not.toContainText(/flowweave/i);
  const icon = await page.locator('link[rel="icon"]').getAttribute('href');
  expect(icon).toContain('talos-mark.svg');
  expect((await page.request.get(icon!)).ok()).toBeTruthy();
  await page.getByLabel('账号').fill(user.username);
  await page.getByLabel('密码').fill('test-password');
  await page.getByRole('button', { name: '进入工作空间' }).click();
  await expect(page.getByRole('button', { name: '重新加载当前页面数据' })).toHaveText('Talos');
  await expect(page.getByRole('button', { name: '账户与设置' })).toContainText(user.username);
  await expect(page.locator('body')).not.toContainText(/flowweave/i);
  await page.getByRole('button', { name: '账户与设置' }).click();
  await page.getByRole('menuitem', { name: '退出登录' }).click();
  await expect(page.getByRole('heading', { name: '登录 Talos' })).toBeVisible();
});


test('Talos preserves legacy device preferences, scoped drafts and history without overwriting current state', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => {
    localStorage.setItem('flowweave.preferences.fixture', 'legacy preference');
    localStorage.setItem('talos.preferences.fixture', 'current preference');
    sessionStorage.setItem('flowweave:agent-sidebar-draft:v1:w:b', JSON.stringify({ text: 'flowweave is user content', scope: 'w:b' }));
    sessionStorage.setItem('flowweave.context-tabs.v2:fixture', JSON.stringify([{ state: { flowweaveFlowRun: { runId: 'run-1' } } }]));
    history.replaceState({ flowweaveFlowRun: { runId: 'run-1' } }, '', location.href);
  });
  await page.evaluate(async () => { const migration = await import('/src/legacyBrandMigration.ts'); migration.migrateLegacyBrandState(); });
  const snapshot = await page.evaluate(() => ({
    current: localStorage.getItem('talos.preferences.fixture'),
    old: localStorage.getItem('flowweave.preferences.fixture'),
    draft: JSON.parse(sessionStorage.getItem('talos:agent-sidebar-draft:v1:w:b') ?? 'null'),
    tabs: JSON.parse(sessionStorage.getItem('talos.context-tabs.v2:fixture') ?? 'null'),
    state: history.state,
  }));
  expect(snapshot.current).toBe('current preference');
  expect(snapshot.old).toBeNull();
  expect(snapshot.draft).toEqual({ text: 'flowweave is user content', scope: 'w:b' });
  expect(snapshot.tabs[0].state.talosFlowRun.runId).toBe('run-1');
  expect(snapshot.state.talosFlowRun.runId).toBe('run-1');
});
