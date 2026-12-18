import { useState } from 'react';
import { ChevronDown, ChevronRight, Plus } from 'lucide-react';

import type { IssueEvidence } from './response-evidence-mock';

export function ResponseEvidenceChain({ value, issueId, service, source, onChange }: { value: IssueEvidence; issueId: string; service: string; source: string; onChange: (value: IssueEvidence) => void }) {
  const [expanded, setExpanded] = useState<string[]>([]);
  const [onlyPending, setOnlyPending] = useState(false);
  const latest = value.entries.at(-1)?.version ?? 0;
  const pending = value.entries.filter(e => e.version > value.reviewed).length;
  const append = () => {
    const version = latest + 1;
    onChange({ ...value, entries: [...value.entries, { id: `${issueId}-EV-${String(version).padStart(3, '0')}`, version, kind: '新增线索', title: `新增实例报告相同异常 · 线索 ${version}`, source, time: new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date()), raw: `[ERROR] ${service}: instance-${String(version).padStart(2, '0')} 报告相同异常，请结合已有证据检查影响范围。`, relation: `补充 v${latest}：新增受影响实例，保留所有历史证据。` }] });
  };
  return <section className="rs-chain" aria-label="问题证据链"><header><div><h4>证据链 <span className="rs-badge">最新 v{latest}</span></h4><small>{value.reviewed ? `Agent 已评估到 v${value.reviewed}` : 'Agent 尚未评估'} · {pending} 项变化待评估</small></div><button type="button" className="secondary" onClick={append}><Plus size={13}/>模拟追加证据</button></header><div className="rs-chain-toolbar"><label><input type="checkbox" checked={onlyPending} onChange={e => setOnlyPending(e.target.checked)}/>仅看待评估</label><span>新证据按版本追加，原始记录保留</span></div><ol>{[...value.entries].reverse().filter(e => !onlyPending || e.version > value.reviewed).map(e => {
    const open = expanded.includes(e.id);
    const status = e.version <= value.reviewed ? '已评估' : e.version <= value.delivered ? '已交付 · 待评估' : '待交付';
    return <li key={e.id} className={e.version > value.reviewed ? 'pending' : ''}><span className="rs-chain-node"/><article><div className="rs-chain-meta"><b>v{e.version}</b><span>{e.kind}</span><time>{e.time}</time><span className={`rs-badge ${e.version <= value.reviewed ? 'green' : ''}`}>{status}</span></div><h5>{e.title}</h5><p>{e.relation}</p><div className="rs-chain-source">{e.source} · {e.id}</div><button type="button" className="rs-chain-expand" aria-expanded={open} aria-controls={`evidence-${e.id}`} onClick={() => setExpanded(current => open ? current.filter(id => id !== e.id) : [...current, e.id])}>{open ? <ChevronDown size={13}/> : <ChevronRight size={13}/>}原始证据</button>{open && <pre id={`evidence-${e.id}`}>{e.raw}</pre>}</article></li>;
  })}</ol>{onlyPending && !pending && <p className="rs-subtle">当前没有待评估的证据。</p>}</section>;
}
