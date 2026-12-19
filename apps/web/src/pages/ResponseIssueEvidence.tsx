import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';

type Evidence = { id: string; version: number; title: string; change_kind: string; source_event_id: string | null; requires_attention: boolean; attention_version: number | null; detail_json: Record<string, unknown>; created_at: string };

/** Read-only projection of immutable evidence; original events remain independently stored. */
export function ResponseIssueEvidence({ spaceId, issueId }: { spaceId: string; issueId: string }) {
  const [entries, setEntries] = useState<Evidence[]>([]);
  const [query, setQuery] = useState('');
  const [pageNumber, setPageNumber] = useState(1);
  const [total, setTotal] = useState(0);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [originals, setOriginals] = useState<Record<string, unknown>>({});
  const generation = useRef(0);
  useEffect(() => {
    const current = ++generation.current;
    setPending(true); setError('');
    void api.responseListPage({ resource: 'evidence', space_id: spaceId, issue_id: issueId, query, offset: (pageNumber - 1) * 20, limit: 20 }).then(page => {
      if (generation.current !== current) return;
      setEntries(page.items as Evidence[]); setTotal(page.total);
    }).catch(reason => { if (generation.current === current) setError(reason instanceof Error ? reason.message : '证据读取失败'); })
      .finally(() => { if (generation.current === current) setPending(false); });
    return () => { generation.current += 1; };
  }, [spaceId, issueId, query, pageNumber]);
  return <section aria-label="证据链"><h4>证据链</h4><label className="rs-search rs-list-search"><input aria-label="搜索证据" placeholder="搜索证据" value={query} onChange={event => { setQuery(event.target.value); setPageNumber(1); }}/></label>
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
    <div className="rs-pagination"><span>共 {total} 条</span><button type="button" className="secondary" disabled={pending || pageNumber <= 1} onClick={() => setPageNumber(value => value - 1)}>上一页</button><span>{pageNumber} / {Math.max(1, Math.ceil(total / 20))}</span><button type="button" className="secondary" disabled={pending || pageNumber * 20 >= total} onClick={() => setPageNumber(value => value + 1)}>下一页</button></div>
  </section>;
}
