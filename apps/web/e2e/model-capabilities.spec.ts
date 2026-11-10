import { expect, test } from '@playwright/test';
import type { ModelCapability } from '../src/types';

test('manages a model vision override in its own retained settings tab', async ({ page }) => {
  let admin = true;
  const models: ModelCapability[] = [
    { model_name: 'deepseek-chat', supports_vision: false, default_supports_vision: false, customized: false },
    { model_name: 'vendor/gpt-5.6-terra', supports_vision: true, default_supports_vision: true, customized: false },
  ];
  const writes: { model_name: string; supports_vision: boolean | null }[] = [];
  await page.route('**/api/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/auth/me')) {
      return route.fulfill({ json: {
        id: 'model-capabilities-admin', username: 'operator',
        role: admin ? 'SUPER_ADMIN' : 'USER', is_super_admin: admin,
      } });
    }
    if (path.endsWith('/model-capabilities/vision') && route.request().method() === 'PUT') {
      const write = route.request().postDataJSON() as typeof writes[number];
      writes.push(write);
      const model = models.find(item => item.model_name === write.model_name)!;
      model.customized = write.supports_vision !== null;
      model.supports_vision = write.supports_vision ?? model.default_supports_vision;
      return route.fulfill({ json: model });
    }
    if (path.endsWith('/model-capabilities')) return route.fulfill({ json: models });
    return route.fulfill({ json: [] });
  });

  await page.goto('/');
  await page.getByRole('button', { name: '账户与设置' }).click();
  await page.getByRole('menuitem', { name: '模型能力', exact: true }).click();
  const list = page.getByRole('complementary', { name: '模型能力列表' });
  const detail = page.getByRole('main', { name: '模型能力详情' });
  await expect(list.getByText('仅支持文本输入')).toBeVisible();
  const search = list.getByRole('textbox', { name: '搜索模型能力' });
  await search.fill('terra');
  await expect(list.getByRole('button', { name: '查看 deepseek-chat' })).toHaveCount(0);
  await expect(detail.getByRole('heading', { name: 'vendor/gpt-5.6-terra' })).toBeVisible();

  const disable = detail.getByRole('button', { name: '不支持', exact: true });
  await disable.click();
  await expect(disable).toHaveAttribute('aria-pressed', 'true');
  await expect(detail.getByText('仅支持文本输入')).toBeVisible();
  await page.getByRole('button', { name: '节点中心', exact: true }).click();
  await page.getByRole('button', { name: '模型能力', exact: true }).click();
  await expect(search).toHaveValue('terra');
  const reset = detail.getByRole('button', { name: '使用默认' });
  await reset.click();
  await expect(reset).toHaveAttribute('aria-pressed', 'true');
  expect(writes).toEqual([
    { model_name: 'vendor/gpt-5.6-terra', supports_vision: false },
    { model_name: 'vendor/gpt-5.6-terra', supports_vision: null },
  ]);

  admin = false;
  await page.reload();
  await page.getByRole('button', { name: '账户与设置' }).click();
  await expect(page.getByRole('menuitem', { name: '供应商配置', exact: true })).toBeVisible();
  await expect(page.getByRole('menuitem', { name: '模型能力', exact: true })).toHaveCount(0);
  await expect(detail).toHaveCount(0);
});
