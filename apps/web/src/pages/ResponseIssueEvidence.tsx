import { useEffect, useRef, useState } from 'react';
import { api, responseEvidenceApi } from '../api/client';

type Evidence = { id: string; version: number; title: string; change_kind: string; source_event_id: string | null; requires_attention: boolean; attention_version: number | null; detail_json: Record<string, unknown>; created_at: string };

/** Read-only projection of immutable evidence; original events remain independently stored. */
export function ResponseIssueEvidence({ spaceId, issueId }: { spaceId: string; issueId: string }) {
  const [entries, setEntries] = useState<Evidence[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [originals, setOriginals] = useState<Record<string, unknown>>({});
  const generation = useRef(0);
  useEffect(() => {
    const current = ++generation.current;
    setEntries([]); setNext(null); setOriginals({}); setPending(true); setError('');
    void responseEvidenceApi.list(spaceId, issueId, 0).then(page => {
      if (generation.current !== current) return;
      setEntries(page.items); setNext(page.next_after_version);
    }).catch(reason => { if (generation.current === current) setError(reason instanceof Error ? reason.message : '证据读取失败'); })
      .finally(() => { if (generation.current === current) setPending(false); });
    return () => { generation.current += 1; };
  }, [spaceId, issueId]);
  return <section aria-label="证据链"><h4>证据链</h4>
    {error && <p role="alert">{error}</p>}
    {entries.map(entry => <article className="rs-evidence" key={entry.id}><div>
      <b>v{entry.version} · {entry.title}</b>
      <p>{entry.change_kind} · {new Date(entry.created_at).toLocaleString()}</p>
      <pre>{JSON.stringify(entry.detail_json, null, 2)}</pre>
      {entry.source_event_id && <details onToggle={event => {
        if (!event.currentTarget.open || originals[entry.id] !== undefined) return;
        const current = generation.current;
        void api.responseOriginalEvent(spaceId, entry.source_event_id!).then(value => {
          if (generation.current === current) setOriginals(values => ({ ...values, [entry.id]: value.original_payload }));
        }).catch(reason => { if (generation.current === current) setError(reason instanceof Error ? reason.message : '原始事件读取失败'); });
      }}><summary>原始事件</summary>{originals[entry.id] !== undefined ? <pre>{JSON.stringify(originals[entry.id], null, 2)}</pre> : <span role="status">正在读取原始事件…</span>}</details>}
    </div></article>)}
    {pending && <p role="status">正在读取证据…</p>}
    {!pending && !error && entries.length === 0 && <p>暂无证据。</p>}
    {next !== null && <button type="button" className="secondary" disabled={pending} onClick={async () => {
      if (pending) return;
      const current = generation.current; setPending(true); setError('');
      try {
        const page = await responseEvidenceApi.list(spaceId, issueId, next);
        if (generation.current !== current) return;
        setEntries(values => [...values, ...page.items.filter(item => !values.some(existing => existing.id === item.id))]);
        setNext(page.next_after_version);
      } catch (reason) { if (generation.current === current) setError(reason instanceof Error ? reason.message : '证据读取失败'); }
      finally { if (generation.current === current) setPending(false); }
    }}>加载更多证据</button>}
  </section>;
}
