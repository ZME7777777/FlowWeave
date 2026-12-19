import { expect, test } from '@playwright/test';

test('personal assistant settings expose private profile and memory library', async ({ page }) => {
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
    if (path.endsWith('/personal-assistant/profile')) {
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ default_model_provider_id: null, default_model_name: null, default_reasoning_effort: null, capability_version_ids: [], credential_ids: [] }) });
    }
    if (path.endsWith('/personal-assistant/memories')) {
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [], total: 0 }) });
    }
    if (path.endsWith('/personal-assistant/events/historical-backfill')) {
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ queued: 12 }) });
    }
    if (path.endsWith('/model-providers')) return route.fulfill({ contentType: 'application/json', body: '[]' });
    if (path.endsWith('/cases')) return route.fulfill({ contentType: 'application/json', body: '[]' });
    return route.fulfill({ contentType: 'application/json', body: '{}' });
  });

  await page.goto('/');
  await page.getByLabel('账号').fill('assistant-user');
  await page.getByLabel('密码').fill('password');
  await page.getByRole('button', { name: '进入工作空间' }).click();

  await page.getByRole('button', { name: '账户与设置' }).click();
  await page.getByRole('menuitem', { name: '记忆管理' }).click();
  await expect(page.getByRole('main', { name: '记忆管理' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '基础配置' })).toBeVisible();
  await expect(page.getByRole('button', { name: '主动消息' })).toHaveCount(0);
  await page.getByRole('button', { name: '记忆库' }).click();
  await expect(page.getByRole('heading', { name: '记忆库' })).toBeVisible();
  await expect(page.getByLabel('搜索个人记忆')).toBeVisible();
  await page.getByRole('button', { name: '分析历史会话' }).click();
  await expect(page.getByText('已加入 12 条历史会话，系统将逐步评估。')).toBeVisible();
});
