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
