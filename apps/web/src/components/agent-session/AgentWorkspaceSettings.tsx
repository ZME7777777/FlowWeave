import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Edit2, GitBranch, KeyRound, LoaderCircle, Plus, RefreshCw, Trash2, X } from 'lucide-react';
import { api } from '../../api/client';

type GitBindingDraft = { repository_url: string; token: string };

export function AgentWorkspaceSettings({ workspaceId }: { workspaceId: string }) {
  const client = useQueryClient();
  const queryKey = ['agent-workspace-git-settings', workspaceId];
  const query = useQuery({ queryKey, queryFn: () => api.agentGitIdentity(workspaceId), refetchOnMount: 'always', refetchOnWindowFocus: true, retry: false });
  const synchronize = useMutation({
    mutationFn: () => api.synchronizeAgentGitIdentity(workspaceId),
    onSuccess: data => client.setQueryData(queryKey, data),
  });
  const gitCredentialQueryKey = ['agent-workspace-git-credential-bindings', workspaceId];
  const gitCredentialQuery = useQuery({ queryKey: gitCredentialQueryKey, queryFn: () => api.agentGitCredentialBindings(workspaceId), retry: false });
  const [drafts, setDrafts] = useState<GitBindingDraft[] | null>(null);
  const [lastSaveSuccess, setLastSaveSuccess] = useState(false);
  const bindings = drafts ?? gitCredentialQuery.data?.map(({ repository_url }) => ({ repository_url, token: '' })) ?? [];
  const savedUrls = new Set(gitCredentialQuery.data?.map(({ repository_url }) => repository_url));
  const saveBindings = useMutation({
    mutationFn: () => api.replaceAgentGitCredentialBindings(workspaceId, bindings),
    onSuccess: data => { client.setQueryData(gitCredentialQueryKey, data); setDrafts(null); setLastSaveSuccess(true); },
    onError: () => setLastSaveSuccess(false),
  });
  const setBinding = (index: number, patch: Partial<GitBindingDraft>) => { setDrafts(bindings.map((item, itemIndex) => itemIndex === index ? { ...item, ...patch } : item)); setLastSaveSuccess(false); };
  const addBinding = () => { setDrafts([...bindings, { repository_url: '', token: '' }]); setLastSaveSuccess(false); };
  const removeBinding = (index: number) => { setDrafts(bindings.filter((_item, itemIndex) => itemIndex !== index)); setLastSaveSuccess(false); };
  const cancelEdit = () => { setDrafts(null); setLastSaveSuccess(false); };
  const startEdit = () => { setDrafts(gitCredentialQuery.data?.map(({ repository_url }) => ({ repository_url, token: '' })) ?? []); setLastSaveSuccess(false); };
  const actual = query.data?.configured ? query.data : undefined;
  const busy = query.isFetching || synchronize.isPending || saveBindings.isPending;
  const editing = drafts !== null;
  const hasChanges = editing && (drafts.length !== (gitCredentialQuery.data?.length ?? 0) || drafts.some((d, i) => d.repository_url !== gitCredentialQuery.data?.[i]?.repository_url || d.token !== ''));
  return <section className="agent-workspace-settings" aria-label="工作区设置">
    <header><h2>设置</h2></header>
    <div className="agent-workspace-settings-layout">
      <nav aria-label="设置分类"><button type="button" aria-current="page"><GitBranch size={16}/>Git 配置</button></nav>
      <main>
        <h3>Git 配置</h3>
        <p>显示当前用户根目录的实际 Git 默认身份。该身份会用于根目录下的 Git 子仓库；子仓库自身配置优先。</p>
        <div className="agent-git-settings-status"><b>{query.isFetching ? '正在读取目录' : query.isError ? '读取失败' : actual ? '已配置 · 目录实读' : '未配置'}</b><button type="button" className="ghost" disabled={busy} onClick={() => void query.refetch()}><RefreshCw size={14}/>重新读取</button></div>
        {query.isError && <p role="alert">无法读取 Git 配置，请重试。</p>}
        {synchronize.isPending && <p role="status"><LoaderCircle size={14} className="conversation-activity-spin"/>正在同步当前用户身份并验证目录配置…</p>}
        <label>作者<input aria-label="Git 作者" value={actual?.author ?? ''} readOnly placeholder="目录未配置作者"/></label>
        <label>邮箱<input aria-label="Git 邮箱" value={actual?.email ?? ''} readOnly placeholder="目录未配置邮箱"/></label>
        <footer>{!actual && !query.isError && <button type="button" className="primary" disabled={busy} onClick={() => synchronize.mutate()}><GitBranch size={14}/>同步当前用户身份</button>}{synchronize.isSuccess && actual && <span role="status">已同步并从目录确认</span>}</footer>
        {synchronize.isError && <p role="alert">同步失败：{synchronize.error.message}</p>}
        <section className={`agent-git-credential-settings${editing ? ' editing' : ''}`} aria-labelledby="git-remote-auth-title">
          <div className="agent-git-credential-head">
            <div><h4 id="git-remote-auth-title"><KeyRound size={14}/>远端认证</h4><p>为 Git 服务器地址保存 Token；同一服务器下的仓库自动使用该 Token。</p></div>
            {!editing && <button type="button" className="secondary" disabled={busy || gitCredentialQuery.isError} onClick={startEdit}><Edit2 size={13}/>编辑</button>}
          </div>
          {gitCredentialQuery.isError && <p role="alert">无法读取远端认证，请重试。</p>}
          {lastSaveSuccess && !editing && <p className="agent-git-credential-banner success" role="status"><Check size={14}/>已保存，用户根目录下的仓库将自动使用该认证。</p>}
          {saveBindings.isError && <p className="agent-git-credential-banner error" role="alert"><X size={14}/>保存失败，未做任何更改：{saveBindings.error.message}</p>}
          {!editing && !gitCredentialQuery.isError && bindings.length === 0 && <p className="agent-git-credential-empty">尚未配置远端认证。</p>}
          {!editing && bindings.map(binding => <div className="agent-git-credential-binding saved" key={binding.repository_url}>
            <span className="agent-git-credential-url">{binding.repository_url}</span>
            <span className="agent-git-credential-token">Token ••••••••</span>
            <span className="agent-git-credential-state"><Check size={12}/>已保存</span>
          </div>)}
          {editing && bindings.map((binding, index) => <div className="agent-git-credential-binding" key={index}>
            <label>Git 服务器地址<input value={binding.repository_url} onChange={event => setBinding(index, { repository_url: event.target.value })} placeholder="http://gitlab.inzwc.com" disabled={saveBindings.isPending} /></label>
            <label>Token<input type="password" autoComplete="new-password" value={binding.token} onChange={event => setBinding(index, { token: event.target.value })} placeholder={savedUrls.has(binding.repository_url) ? '已保存，留空则保持不变' : '粘贴 Access Token'} disabled={saveBindings.isPending} /></label>
            <button type="button" className="ghost danger" aria-label="移除远端认证" onClick={() => removeBinding(index)} disabled={saveBindings.isPending}><Trash2 size={14}/>移除</button>
          </div>)}
          {editing && <footer>
            <button type="button" className="secondary" onClick={addBinding} disabled={saveBindings.isPending}><Plus size={14}/>添加 Git 地址</button>
            <span className="agent-git-credential-dirty">{hasChanges ? '有未保存的修改' : '无修改'}</span>
            <button type="button" className="ghost" onClick={cancelEdit} disabled={saveBindings.isPending}>取消</button>
            <button type="button" className="primary" onClick={() => saveBindings.mutate()} disabled={saveBindings.isPending || !hasChanges || bindings.some(item => !item.repository_url || (!item.token && !savedUrls.has(item.repository_url)))}>{saveBindings.isPending ? <><LoaderCircle size={14} className="conversation-activity-spin"/>正在保存…</> : <><KeyRound size={14}/>保存远端认证</>}</button>
          </footer>}
        </section>
      </main>
    </div>
  </section>;
}
