import { expect, test } from '@playwright/test';

test('personal assistant keeps its own daily conversation shell and configuration entry', async ({ page }) => {
  let authenticated = false;
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/me')) {
      return route.fulfill({ status: authenticated ? 200 : 401, contentType: 'application/json', body: JSON.stringify(authenticated
        ? { id: 'assistant-user', username: 'assistant-user', role: 'USER', can_use_agent_sessions: true }
        : { error: { code: 'AUTHENTICATION_REQUIRED', message: '请先登录' } }) });
    }
    if (path.endsWith('/auth/login')) {
      authenticated = true;
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ id: 'assistant-user', username: 'assistant-user', role: 'USER', can_use_agent_sessions: true }) });
    }
    return route.fulfill({ contentType: 'application/json', body: '{}' });
  });

  await page.goto('/agent/assistant');
  await page.getByLabel('账号').fill('assistant-user');
  await page.getByLabel('密码').fill('password');
  await page.getByRole('button', { name: '进入工作空间' }).click();

  await expect(page).toHaveURL(/\/agent\/assistant$/);
  await expect(page.getByRole('main', { name: '个人助手' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '今天' })).toBeVisible();
  await expect(page.getByLabel('向个人助手发送消息')).toBeDisabled();

  await page.getByRole('button', { name: '个人助手操作' }).click();
  await page.getByRole('menuitem', { name: /助手配置/ }).click();
  await expect(page.getByRole('dialog', { name: '助手配置' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: '助手配置' })).toHaveCount(0);
});
