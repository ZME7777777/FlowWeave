import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BrainCircuit, ExternalLink, Library, MessageCircleMore, Save, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { LaunchOptionMenu } from '../components/LaunchOptionMenu';
import type { PersonalAssistantProfile } from '../types';
import './personal-assistant-settings.css';

type Panel = 'assistant' | 'proactive' | 'memories';

const panels: Array<{ id: Panel; label: string; description: string }> = [
  { id: 'assistant', label: '助手', description: '模型与工作方式' },
  { id: 'proactive', label: '主动消息', description: '频率与安静时段' },
  { id: 'memories', label: '记忆库', description: '浏览和语义检索' },
];

export function PersonalAssistantSettingsPage({ onNavigate }: { onNavigate: (path: string) => void }) {
  const queryClient = useQueryClient();
  const profile = useQuery({ queryKey: ['personal-assistant', 'profile'], queryFn: api.personalAssistantProfile });
  const providers = useQuery({ queryKey: ['model-providers'], queryFn: api.providers });
  const [panel, setPanel] = useState<Panel>('assistant');
  const [draft, setDraft] = useState<PersonalAssistantProfile | null>(null);
  const [memoryQuery, setMemoryQuery] = useState('');
  const [semantic, setSemantic] = useState(true);
  const [memoryType, setMemoryType] = useState('');
  const memories = useQuery({
    queryKey: ['personal-assistant', 'memories', memoryQuery, semantic, memoryType],
    queryFn: () => api.personalAssistantMemories({ query: memoryQuery || undefined, semantic: semantic && Boolean(memoryQuery), fact_type: memoryType as 'world' | 'experience' | 'observation' || undefined }),
  });
  useEffect(() => { if (profile.data) setDraft(profile.data); }, [profile.data]);
  const save = useMutation({
    mutationFn: () => api.updatePersonalAssistantProfile(draft ?? {}),
    onSuccess: value => { setDraft(value); queryClient.setQueryData(['personal-assistant', 'profile'], value); },
  });
  const update = (value: Partial<PersonalAssistantProfile>) => setDraft(current => current ? { ...current, ...value } : current);
  const selectedProvider = providers.data?.find(item => item.id === draft?.default_model_provider_id);
  const models = selectedProvider?.models.filter(item => item.enabled) ?? [];

  return <main className="personal-assistant-settings" aria-label="个人助手与记忆">
    <aside className="personal-assistant-settings-nav" aria-label="个人助手设置">
      <header><BrainCircuit size={18}/><div><b>个人助手与记忆</b><small>仅影响当前账户</small></div></header>
      {panels.map(item => <button type="button" key={item.id} className={panel === item.id ? 'active' : ''} onClick={() => setPanel(item.id)}><b>{item.label}</b><small>{item.description}</small></button>)}
      <footer><button type="button" className="ghost" onClick={() => onNavigate('/agent/assistant')}><MessageCircleMore size={14}/>打开个人助手</button></footer>
    </aside>
    <section className="personal-assistant-settings-content">
      {profile.isLoading && <p className="personal-assistant-settings-status">正在读取个人配置…</p>}
      {profile.isError && <p className="error">无法读取个人助手配置。</p>}
      {draft && panel === 'assistant' && <><header className="personal-assistant-settings-header"><div><span className="eyebrow">ASSISTANT</span><h1>助手配置</h1><p>会话选择模型仍在发送框完成。这里设置新建个人助手会话的默认值。</p></div><button type="button" className="primary" disabled={save.isPending} onClick={() => save.mutate()}><Save size={14}/>{save.isPending ? '保存中…' : '保存'}</button></header><div className="personal-assistant-settings-form">
        <label>默认模型供应商<LaunchOptionMenu label="个人助手默认模型供应商" value={draft.default_model_provider_id ?? ''} placeholder="请选择供应商" options={(providers.data ?? []).filter(item => item.available_for_nodes).map(item => ({ value: item.id, label: item.name }))} onChange={default_model_provider_id => update({ default_model_provider_id, default_model_name: null, default_reasoning_effort: null })}/></label>
        <label>默认模型<LaunchOptionMenu label="个人助手默认模型" value={draft.default_model_name ?? ''} placeholder="在供应商中选择模型" disabled={!selectedProvider} options={models.map(item => ({ value: item.model_name, label: item.model_name }))} onChange={default_model_name => { const model = models.find(item => item.model_name === default_model_name); update({ default_model_name, default_reasoning_effort: model?.default_reasoning_effort ?? null }); }}/></label>
        <label>思考程度<LaunchOptionMenu label="个人助手默认思考程度" value={draft.default_reasoning_effort ?? ''} placeholder="使用模型默认值" options={[{ value: '', label: '使用模型默认值' }, ...((models.find(item => item.model_name === draft.default_model_name)?.supported_reasoning_efforts ?? []).map(value => ({ value, label: value })))]} onChange={value => update({ default_reasoning_effort: value || null })}/></label>
        <label className="personal-assistant-settings-wide">补充指令<textarea aria-label="个人助手补充指令" value={draft.instructions} maxLength={20_000} placeholder="例如：偏好简洁的中文提醒，重要事项先给结论。" onChange={event => update({ instructions: event.target.value })}/></label>
        {save.error && <p className="error">{save.error.message}</p>}
      </div></>}
      {draft && panel === 'proactive' && <><header className="personal-assistant-settings-header"><div><span className="eyebrow">OUTREACH POLICY</span><h1>主动消息</h1><p>助手只能提交建议；平台按你的策略、安静时段和频率限制后才投递。</p></div><button type="button" className="primary" disabled={save.isPending} onClick={() => save.mutate()}><Save size={14}/>{save.isPending ? '保存中…' : '保存'}</button></header><div className="personal-assistant-settings-form">
        <label>主动模式<LaunchOptionMenu label="主动消息模式" value={draft.proactive_mode} options={[{ value: 'OFF', label: '关闭' }, { value: 'SUGGEST_ONLY', label: '只生成建议，不发消息' }, { value: 'IMPORTANT_ONLY', label: '仅重要事项' }, { value: 'AUTOMATIC', label: '按策略自动投递' }]} onChange={proactive_mode => update({ proactive_mode: proactive_mode as PersonalAssistantProfile['proactive_mode'] })}/></label>
        <label>每日上限<input aria-label="每日主动消息上限" type="number" min="0" max="20" value={draft.daily_message_limit} onChange={event => update({ daily_message_limit: Math.max(0, Number(event.target.value)) })}/></label>
        <label>最短间隔（分钟）<input aria-label="主动消息最短间隔" type="number" min="0" max="1440" value={draft.minimum_interval_minutes} onChange={event => update({ minimum_interval_minutes: Math.max(0, Number(event.target.value)) })}/></label>
      </div></>}
      {panel === 'memories' && <><header className="personal-assistant-settings-header"><div><span className="eyebrow">MEMORY LIBRARY</span><h1>记忆库</h1><p>记忆由 Hindsight 从正式会话派生。搜索只在当前账户的记忆范围内进行。</p></div></header><div className="personal-assistant-memory-toolbar"><label><Search size={15}/><input aria-label="搜索个人记忆" value={memoryQuery} placeholder="问一个问题，或输入关键词…" onChange={event => setMemoryQuery(event.target.value)}/></label><LaunchOptionMenu label="记忆类型" value={memoryType} options={[{ value: '', label: '全部类型' }, { value: 'world', label: '事实' }, { value: 'experience', label: '经历' }, { value: 'observation', label: '归纳观察' }]} onChange={setMemoryType}/><button type="button" className={`ghost${semantic ? ' active' : ''}`} onClick={() => setSemantic(value => !value)}>语义检索</button></div><div className="personal-assistant-memory-results">
        {memories.isLoading && <p className="personal-assistant-settings-status">正在读取记忆…</p>}{memories.isError && <p className="error">记忆暂时不可用。</p>}
        {memories.data?.items.map(memory => <article key={memory.id}><header><span>{memory.type}</span><span className={memory.state === 'valid' ? 'valid' : 'invalid'}>{memory.state === 'valid' ? '有效' : '已失效'}</span></header><p>{memory.text}</p>{memory.entities.length > 0 && <small>{memory.entities.join(' · ')}</small>}{memory.binding_id && <button type="button" className="link" onClick={() => onNavigate(`/agent/assistant/conversations/${encodeURIComponent(memory.binding_id!)}`)}>查看来源会话 <ExternalLink size={12}/></button>}</article>)}
        {memories.data && memories.data.items.length === 0 && <p className="personal-assistant-settings-status">当前筛选条件下没有记忆。</p>}
      </div></>}
    </section>
  </main>;
}
