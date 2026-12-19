import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BrainCircuit, ExternalLink, Library, MessageCircleMore, Save, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { LaunchOptionMenu } from '../components/LaunchOptionMenu';
import type { PersonalAssistantProfile } from '../types';
import './personal-assistant-settings.css';

type Panel = 'basic' | 'memories';

const panels: Array<{ id: Panel; label: string; description: string }> = [
  { id: 'basic', label: '基础配置', description: '供应商、模型与思考程度' },
  { id: 'memories', label: '记忆库', description: '浏览和语义检索' },
];

/** The profile response also carries read-only projections (workspace and
 * work directory identities). The write endpoint forbids them, so a save must
 * send only the fields the user can actually change. */
function profileWritePayload(draft: PersonalAssistantProfile) {
  return {
    default_model_provider_id: draft.default_model_provider_id || null,
    default_model_name: draft.default_model_name || null,
    default_reasoning_effort: draft.default_reasoning_effort || null,
    capability_version_ids: draft.capability_version_ids,
    credential_ids: draft.credential_ids,
  };
}

export function PersonalAssistantSettingsPage({ onNavigate }: { onNavigate: (path: string) => void }) {
  const queryClient = useQueryClient();
  const profile = useQuery({ queryKey: ['personal-assistant', 'profile'], queryFn: api.personalAssistantProfile });
  const providers = useQuery({ queryKey: ['model-providers'], queryFn: api.providers });
  const [panel, setPanel] = useState<Panel>('basic');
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
    mutationFn: () => api.updatePersonalAssistantProfile(draft ? profileWritePayload(draft) : {}),
    onSuccess: value => {
      // The write endpoint returns the editable projection only; keep the
      // read-only evaluation status until the next full profile refresh.
      const merged = { ...value, evaluation_status: value.evaluation_status ?? draft?.evaluation_status ?? null };
      setDraft(merged);
      queryClient.setQueryData(['personal-assistant', 'profile'], merged);
    },
  });
  const historicalBackfill = useMutation({ mutationFn: api.backfillPersonalAssistantEvents });
  const update = (value: Partial<PersonalAssistantProfile>) => setDraft(current => current ? { ...current, ...value } : current);
  const selectedProvider = providers.data?.find(item => item.id === draft?.default_model_provider_id);
  const models = selectedProvider?.models.filter(item => item.enabled) ?? [];

  return <main className="personal-assistant-settings" aria-label="记忆管理">
    <aside className="personal-assistant-settings-nav" aria-label="记忆管理设置">
      <header><BrainCircuit size={18}/><div><b>记忆管理</b><small>仅影响当前账户</small></div></header>
      {panels.map(item => <button type="button" key={item.id} className={panel === item.id ? 'active' : ''} onClick={() => setPanel(item.id)}><b>{item.label}</b><small>{item.description}</small></button>)}
      <footer><button type="button" className="ghost" onClick={() => onNavigate('/agent/assistant')}><MessageCircleMore size={14}/>打开个人助手</button></footer>
    </aside>
    <section className="personal-assistant-settings-content">
      {profile.isLoading && <p className="personal-assistant-settings-status">正在读取个人配置…</p>}
      {profile.isError && <p className="error">无法读取记忆管理配置。</p>}
      {draft && panel === 'basic' && <><header className="personal-assistant-settings-header"><div><span className="eyebrow">BASIC SETTINGS</span><h1>基础配置</h1><p>设置新建个人助手会话和记忆评估使用的默认模型。</p></div><button type="button" className="primary" disabled={save.isPending} onClick={() => save.mutate()}><Save size={14}/>{save.isPending ? '保存中…' : '保存'}</button></header>
        {draft.evaluation_status?.configuration_error && <div className="personal-assistant-evaluation-alert is-error" role="alert">
          <b>记忆评估的模型配置无效</b>
          <p>后台主动消息评估已暂停：{draft.evaluation_status.error_code}（已尝试 {draft.evaluation_status.attempts} 次）。请在下方更新默认模型供应商和模型并保存，评估会自动恢复。</p>
        </div>}
        {!draft.evaluation_status?.configuration_error && draft.evaluation_status?.error_code && <div className="personal-assistant-evaluation-alert" role="status">
          <b>记忆评估暂时失败</b>
          <p>{draft.evaluation_status.error_code}（已尝试 {draft.evaluation_status.attempts} 次），系统会自动重试；若持续出现，请检查默认模型的连通性。</p>
        </div>}
        <div className="personal-assistant-settings-form">
        <label>默认模型供应商<LaunchOptionMenu label="个人助手默认模型供应商" value={draft.default_model_provider_id ?? ''} placeholder="请选择供应商" options={(providers.data ?? []).filter(item => item.available_for_nodes).map(item => ({ value: item.id, label: item.name }))} onChange={default_model_provider_id => update({ default_model_provider_id, default_model_name: null, default_reasoning_effort: null })}/></label>
        <label>默认模型<LaunchOptionMenu label="个人助手默认模型" value={draft.default_model_name ?? ''} placeholder="在供应商中选择模型" disabled={!selectedProvider} options={models.map(item => ({ value: item.model_name, label: item.model_name }))} onChange={default_model_name => { const model = models.find(item => item.model_name === default_model_name); update({ default_model_name, default_reasoning_effort: model?.default_reasoning_effort ?? null }); }}/></label>
        <label>思考程度<LaunchOptionMenu label="个人助手默认思考程度" value={draft.default_reasoning_effort ?? ''} placeholder="使用模型默认值" options={[{ value: '', label: '使用模型默认值' }, ...((models.find(item => item.model_name === draft.default_model_name)?.supported_reasoning_efforts ?? []).map(value => ({ value, label: value })))]} onChange={value => update({ default_reasoning_effort: value || null })}/></label>
        {save.error && <p className="error">{save.error.message}</p>}
      </div></>}
      {panel === 'memories' && <><header className="personal-assistant-settings-header"><div><span className="eyebrow">MEMORY LIBRARY</span><h1>记忆库</h1><p>记忆由 Hindsight 从正式会话派生。搜索只在当前账户的记忆范围内进行。</p></div><div><button type="button" className="ghost" disabled={historicalBackfill.isPending} onClick={() => historicalBackfill.mutate()}>{historicalBackfill.isPending ? '正在分析…' : '分析历史会话'}</button>{historicalBackfill.isSuccess && <p className="personal-assistant-settings-status">已加入 {historicalBackfill.data.queued} 条历史会话，系统将逐步评估。</p>}{historicalBackfill.isError && <p className="error">{historicalBackfill.error.message}</p>}</div></header><div className="personal-assistant-memory-toolbar"><label><Search size={15}/><input aria-label="搜索个人记忆" value={memoryQuery} placeholder="问一个问题，或输入关键词…" onChange={event => setMemoryQuery(event.target.value)}/></label><LaunchOptionMenu label="记忆类型" value={memoryType} options={[{ value: '', label: '全部类型' }, { value: 'world', label: '事实' }, { value: 'experience', label: '经历' }, { value: 'observation', label: '归纳观察' }]} onChange={setMemoryType}/><button type="button" className={`ghost${semantic ? ' active' : ''}`} onClick={() => setSemantic(value => !value)}>语义检索</button></div><div className="personal-assistant-memory-results">
        {memories.isLoading && <p className="personal-assistant-settings-status">正在读取记忆…</p>}{memories.isError && <p className="error">记忆暂时不可用。</p>}
        {memories.data?.items.map(memory => <article key={memory.id}><header><span>{memory.type}</span><span className={memory.state === 'valid' ? 'valid' : 'invalid'}>{memory.state === 'valid' ? '有效' : '已失效'}</span></header><p>{memory.text}</p>{memory.entities.length > 0 && <small>{memory.entities.join(' · ')}</small>}{memory.binding_id && <button type="button" className="link" onClick={() => onNavigate(`/agent/assistant/conversations/${encodeURIComponent(memory.binding_id!)}`)}>查看来源会话 <ExternalLink size={12}/></button>}</article>)}
        {memories.data && memories.data.items.length === 0 && <p className="personal-assistant-settings-status">当前筛选条件下没有记忆。</p>}
      </div></>}
    </section>
  </main>;
}
