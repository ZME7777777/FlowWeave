import { expect, type Locator, type Page } from '@playwright/test';

export const terminalSelectionOutput = '\x1b[2J\x1b[Halpha beta gamma 中文内容\r\nsecond line selection\r\n$ \x1b[?1000h\x1b[?1006h';

export async function prepareTerminalClipboard(page: Page, platform: 'MacIntel' | 'Win32') {
  await page.addInitScript(platform => {
    Object.defineProperty(navigator, 'platform', { value: platform });
    const state = { text: '', fail: false, delay: false, finish: undefined as (() => void) | undefined, fallback: false };
    Object.assign(window, { terminalClipboard: state });
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async (text: string) => {
      if (state.fail) throw new Error('Clipboard permission denied');
      if (state.delay) await new Promise<void>(resolve => { state.finish = resolve; });
      state.text = text;
    } } });
    document.execCommand = command => {
      if (command !== 'copy' || !state.fallback) return false;
      state.text = (document.activeElement as HTMLTextAreaElement).value;
      return true;
    };
  }, platform);
}

type ClipboardState = { text: string; fail: boolean; delay: boolean; finish?: () => void; fallback: boolean };

export async function exerciseTerminalSelection(page: Page, screen: Locator, dimensions: () => { cols: number; rows: number }, inputs: string[]) {
  await expect(screen.locator('.xterm-rows')).toContainText('alpha beta gamma 中文内容');
  const box = (await screen.boundingBox())!;
  const cell = (column: number, row = 0) => ({ x: box.x + (column + 0.15) * box.width / dimensions().cols, y: box.y + (row + 0.5) * box.height / dimensions().rows });
  const click = async (column: number, row = 0, clickCount = 1) => {
    const point = cell(column, row);
    await page.mouse.click(point.x, point.y, { clickCount });
  };
  const selected = screen.locator('.xterm-selection > div');
  const clipboard = () => page.evaluate(() => (window as unknown as { terminalClipboard: ClipboardState }).terminalClipboard.text.replace(/\r\n/g, '\n'));
  const copy = async (expected: string, shortcut = 'Meta+c') => {
    await page.keyboard.press(shortcut);
    await expect.poll(clipboard).toBe(expected);
    await expect(selected).toHaveCount(0);
  };
  const drag = async (start: number, end: number, endRow = 0) => {
    await page.mouse.move(cell(start).x, cell(start).y);
    await page.mouse.down();
    const target = cell(end, endRow);
    await page.mouse.move(target.x, target.y, { steps: 12 });
    await page.mouse.up();
  };

  await drag(0, 5);
  await copy('alpha');
  await drag(10, 6);
  await copy('beta', 'Control+c');
  await click(7, 0, 2);
  await copy('beta');
  await click(7, 0, 3);
  await copy('alpha beta gamma 中文内容');
  await click(7, 0, 2);
  await page.mouse.move(cell(7).x, cell(7).y);
  await page.mouse.down({ clickCount: 2 });
  await page.mouse.move(cell(14).x, cell(14).y, { steps: 8 });
  await page.mouse.up();
  await copy('beta gamma');
  await drag(0, 6, 1);
  await copy('alpha beta gamma 中文内容\nsecond');
  await drag(17, 25);
  await copy('中文内容');

  // Native browser copy and the HTTP-origin fallback both clear the selection.
  await click(7, 0, 2);
  const copied = await screen.evaluate(element => {
    const event = new ClipboardEvent('copy', { bubbles: true, cancelable: true, clipboardData: new DataTransfer() });
    element.dispatchEvent(event);
    return event.clipboardData?.getData('text/plain');
  });
  expect(copied).toBe('beta');
  await expect(selected).toHaveCount(0);
  await page.evaluate(() => { const state = (window as unknown as { terminalClipboard: ClipboardState }).terminalClipboard; state.fail = true; state.fallback = true; });
  await click(2, 0, 2);
  await copy('alpha');
  await page.evaluate(() => { (window as unknown as { terminalClipboard: ClipboardState }).terminalClipboard.fallback = false; });
  await click(7, 0, 2);
  await page.keyboard.press('Meta+c');
  await expect(selected).not.toHaveCount(0);
  expect(await clipboard()).toBe('alpha');

  // A slow successful copy must not erase a newer selection.
  await page.evaluate(() => { const state = (window as unknown as { terminalClipboard: ClipboardState }).terminalClipboard; state.fail = false; state.delay = true; });
  await page.keyboard.press('Meta+c');
  await click(2, 0, 2);
  await page.evaluate(() => { (window as unknown as { terminalClipboard: ClipboardState }).terminalClipboard.finish?.(); });
  await expect.poll(clipboard).toBe('beta');
  await expect(selected).not.toHaveCount(0);
  await page.evaluate(() => { (window as unknown as { terminalClipboard: ClipboardState }).terminalClipboard.delay = false; });
  await copy('alpha');
  await page.keyboard.press('Control+c');
  await expect.poll(() => inputs.includes('\x03')).toBe(true);
  expect(inputs.some(input => input.startsWith('\x1b[<'))).toBe(false);
}
