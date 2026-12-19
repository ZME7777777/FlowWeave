const historyKeys: Record<string, string> = {
  flowweaveFlowRun: 'talosFlowRun',
  flowweaveReturn: 'talosReturn',
  flowweavePendingReturn: 'talosPendingReturn',
  flowweaveNodeSession: 'talosNodeSession',
};

function migrateMetadata(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(migrateMetadata);
  if (!value || typeof value !== 'object') return value;
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [historyKeys[key] ?? key, migrateMetadata(item)]));
}

/** Move device preferences and scoped drafts without replacing existing Talos state. */
export function migrateLegacyBrandState(): void {
  for (const kind of ['localStorage', 'sessionStorage'] as const) {
    try {
      const storage = window[kind];
      for (const key of Object.keys(storage)) {
        if (!/^flowweave(?:[.:-]|$)/.test(key)) continue;
        const target = key.replace(/^flowweave/, 'talos');
        const original = storage.getItem(key);
        if (original === null) continue;
        let migrated = original;
        if (key.startsWith('flowweave.context-tabs.')) {
          try { migrated = JSON.stringify(migrateMetadata(JSON.parse(original))); } catch { /* Keep malformed snapshots unchanged. */ }
        }
        if (storage.getItem(target) === null) storage.setItem(target, migrated);
        storage.removeItem(key);
      }
    } catch { /* Preserve remaining legacy values if storage is blocked or full. */ }
  }
  try {
    const state = window.history.state;
    if (state && Object.keys(state).some(key => key in historyKeys)) {
      window.history.replaceState(migrateMetadata(state), '', window.location.href);
    }
  } catch { /* An unavailable history store must not prevent startup. */ }
}

if (typeof window !== 'undefined') migrateLegacyBrandState();
