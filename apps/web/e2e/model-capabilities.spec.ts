import { expect, test } from '@playwright/test';
import type { ModelCapability } from '../src/types';

test('shows providers and edits global vision in compact model rows', async ({ page }) => {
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
    if (path.endsWith('/model-providers')) return route.fulfill({ json: [
      { id: 'gateway-a', name: '团队网关', models: [{ model_name: 'vendor/gpt-5.6-terra', enabled: true }, { model_name: 'deepseek-chat', enabled: true }] },
      { id: 'gateway-b', name: '备用网关', models: [{ model_name: 'vendor/gpt-5.6-terra', enabled: false }] },
    ] });
    return route.fulfill({ json: [] });
  });

  await page.goto('/');
  await page.getByRole('button', { name: '账户与设置' }).click();
  await page.getByRole('menuitem', { name: '模型能力', exact: true }).click();
  const list = page.getByRole('table', { name: '模型能力列表' });
  const terra = list.getByRole('row').filter({ has: page.getByRole('rowheader', { name: 'vendor/gpt-5.6-terra' }) });
  await expect(terra.getByText('团队网关、备用网关（停用）')).toBeVisible();
  await expect(list.getByRole('button', { name: 'deepseek-chat 的视觉能力：仅文本' })).toBeVisible();
  const search = page.getByRole('textbox', { name: '搜索模型能力' });
  await search.fill('备用');
  await expect(list.getByRole('rowheader', { name: 'deepseek-chat' })).toHaveCount(0);
  await expect(terra).toBeVisible();

  const vision = terra.getByRole('button', { name: /的视觉能力/ });
  const menu = page.getByRole('listbox', { name: /的视觉能力/ });
  await vision.focus();
  await page.keyboard.press('ArrowDown');
  await expect(menu.getByRole('option', { name: '使用默认（支持图片）' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(vision).toBeFocused();
  await vision.click();
  await search.click();
  await expect(menu).toHaveCount(0);
  await vision.click();
  await page.keyboard.press('End');
  await page.keyboard.press('Enter');
  await expect(vision).toHaveAccessibleName('vendor/gpt-5.6-terra 的视觉能力：仅文本');
  await expect(terra.getByText('手动设置')).toBeVisible();
  await page.getByRole('button', { name: '节点中心', exact: true }).click();
  await page.getByRole('button', { name: '模型能力', exact: true }).click();
  await expect(search).toHaveValue('备用');
  await vision.click();
  await menu.getByRole('option', { name: '使用默认（支持图片）' }).click();
  await expect(vision).toHaveAccessibleName('vendor/gpt-5.6-terra 的视觉能力：支持图片');
  await expect(terra.getByText('默认', { exact: true })).toBeVisible();
  expect(writes).toEqual([
    { model_name: 'vendor/gpt-5.6-terra', supports_vision: false },
    { model_name: 'vendor/gpt-5.6-terra', supports_vision: null },
  ]);

  admin = false;
  await page.reload();
  await page.getByRole('button', { name: '账户与设置' }).click();
  await expect(page.getByRole('menuitem', { name: '供应商配置', exact: true })).toBeVisible();
  await expect(page.getByRole('menuitem', { name: '模型能力', exact: true })).toHaveCount(0);
  await expect(list).toHaveCount(0);
});
