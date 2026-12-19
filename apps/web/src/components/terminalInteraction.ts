import type { Terminal } from '@xterm/xterm';

/** Keep browser text selection available even when tmux enables mouse reporting. */
export function attachTerminalInteraction(terminal: Terminal, host: HTMLElement) {
  const document = host.ownerDocument;
  const screen = host.querySelector<HTMLElement>('.xterm-screen');
  const isMac = /^(Macintosh|MacIntel|MacPPC|Mac68K)$/.test(navigator.platform);
  terminal.options.macOptionClickForcesSelection = true;
  let disposed = false;
  let selectionRevision = 0;
  const selection = terminal.onSelectionChange(() => { selectionRevision += 1; });

  const forceNativeSelection = (event: MouseEvent) => {
    if (event.button !== 0 || terminal.modes.mouseTrackingMode === 'none') return;
    // Use xterm's supported force-selection modifiers, preserving its word/line,
    // wide-character, wrapped-line and edge-scroll selection behavior. Only the
    // left press is adapted; wheel and right-click handlers retain their meaning.
    Object.defineProperty(event, isMac ? 'altKey' : 'shiftKey', { value: true });
    terminal.focus();
  };
  screen?.addEventListener('mousedown', forceNativeSelection, true);

  const clearCopiedSelection = (revision: number) => {
    if (!disposed && selectionRevision === revision) terminal.clearSelection();
  };
  const copy = async (value = terminal.getSelection()) => {
    if (!value || disposed) return;
    const revision = selectionRevision;
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      if (disposed) return;
      // Clipboard API can be unavailable on a LAN HTTP origin. Keep a native
      // copy fallback and restore terminal focus without scrolling the page.
      const active = document.activeElement as HTMLElement | null;
      const textarea = document.createElement('textarea');
      textarea.value = value;
      textarea.readOnly = true;
      textarea.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
      document.body.append(textarea);
      try {
        textarea.select();
        if (!document.execCommand('copy')) return;
      } finally {
        textarea.remove();
        if (active?.isConnected) active.focus({ preventScroll: true });
      }
    }
    clearCopiedSelection(revision);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key.toLowerCase() !== 'c' || event.altKey || !(event.metaKey || event.ctrlKey) || !terminal.hasSelection()) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    void copy().catch(() => undefined);
  };
  const onCopy = (event: ClipboardEvent) => {
    if (!terminal.hasSelection() || !event.clipboardData) return;
    event.clipboardData.setData('text/plain', terminal.getSelection());
    event.preventDefault();
    event.stopImmediatePropagation();
    terminal.clearSelection();
  };
  host.addEventListener('keydown', onKeyDown, true);
  host.addEventListener('copy', onCopy, true);

  return {
    copy,
    dispose() {
      disposed = true;
      selection.dispose();
      screen?.removeEventListener('mousedown', forceNativeSelection, true);
      host.removeEventListener('keydown', onKeyDown, true);
      host.removeEventListener('copy', onCopy, true);
    },
  };
}
