import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { GitBranch, KeyRound, LoaderCircle, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { api } from '../../api/client';
import type { AgentWorkspaceGitCredentialBinding } from '../../types';

type GitBindingDraft = Pick<AgentWorkspaceGitCredentialBinding, 'repository_url' | 'credential_id' | 'token_username'>;

export function AgentWorkspaceSettings({ workspaceId }: { workspaceId: string }) {
  const client = useQueryClient();
  const queryKey = ['agent-workspace-git-settings', workspaceId];
  const query = useQuery({ queryKey, queryFn: () => api.agentGitIdentity(workspaceId), refetchOnMount: 'always', refetchOnWindowFocus: true, retry: false });
  const synchronize = useMutation({
    mutationFn: () => api.synchronizeAgentGitIdentity(workspaceId),
    onSuccess: data => client.setQueryData(queryKey, data),
  });
  const credentialQuery = useQuery({ queryKey: ['website-credentials'], queryFn: api.websiteCredentials, retry: false });
  const gitCredentialQueryKey = ['agent-workspace-git-credential-bindings', workspaceId];
  const gitCredentialQuery = useQuery({ queryKey: gitCredentialQueryKey, queryFn: () => api.agentGitCredentialBindings(workspaceId), retry: false });
  const [drafts, setDrafts] = useState<GitBindingDraft[] | null>(null);
  const bindings = drafts ?? gitCredentialQuery.data?.map(({ repository_url, credential_id, token_username }) => ({ repository_url, credential_id, token_username })) ?? [];
  const saveBindings = useMutation({
    mutationFn: () => api.replaceAgentGitCredentialBindings(workspaceId, bindings),
    onSuccess: data => { client.setQueryData(gitCredentialQueryKey, data); setDrafts(null); },
  });
  const supportedCredentials = (credentialQuery.data ?? []).filter(item => item.auth_type === 'TOKEN' || item.auth_type === 'USERNAME_PASSWORD');
  const setBinding = (index: number, patch: Partial<GitBindingDraft>) => setDrafts(bindings.map((item, itemIndex) => itemIndex === index ? { ...item, ...patch } : item));
  const addBinding = () => setDrafts([...bindings, { repository_url: '', credential_id: supportedCredentials[0]?.id ?? '', token_username: 'git' }]);
  const removeBinding = (index: number) => setDrafts(bindings.filter((_item, itemIndex) => itemIndex !== index));
  const actual = query.data?.configured ? query.data : undefined;
  const busy = query.isFetching || synchronize.isPending || saveBindings.isPending;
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
        <section className="agent-git-credential-settings" aria-labelledby="git-remote-auth-title">
          <div><h4 id="git-remote-auth-title"><KeyRound size={14}/>远端认证</h4><p>为 Git HTTP(S) 地址选择认证管理中的 Token。保存后，Agent 可直接运行普通 Git 命令。</p></div>
          {gitCredentialQuery.isError && <p role="alert">无法读取远端认证，请重试。</p>}
          {credentialQuery.isError && <p role="alert">无法读取认证管理，请重试。</p>}
          {bindings.map((binding, index) => <div className="agent-git-credential-binding" key={`${binding.repository_url}-${index}`}>
            <label>Git 地址<input value={binding.repository_url} onChange={event => setBinding(index, { repository_url: event.target.value })} placeholder="https://gitlab.example.com/group/repo.git" /></label>
            <div className="agent-git-credential-options" role="radiogroup" aria-label="选择认证">
              {supportedCredentials.map(credential => <button type="button" role="radio" aria-checked={binding.credential_id === credential.id} className={binding.credential_id === credential.id ? 'selected' : ''} key={credential.id} onClick={() => setBinding(index, { credential_id: credential.id })}>{credential.name}<small>{credential.target_host}{credential.target_path}</small></button>)}
              {!supportedCredentials.length && <p>请先在认证管理中创建 Token 或用户名密码认证。</p>}
            </div>
            <label>Token 用户名<input value={binding.token_username} onChange={event => setBinding(index, { token_username: event.target.value })} placeholder="git" /></label>
            <button type="button" className="ghost danger" aria-label="移除远端认证" onClick={() => removeBinding(index)} disabled={busy}><Trash2 size={14}/>移除</button>
          </div>)}
          <footer><button type="button" className="secondary" onClick={addBinding} disabled={busy || !supportedCredentials.length}><Plus size={14}/>添加 Git 地址</button><button type="button" className="primary" onClick={() => saveBindings.mutate()} disabled={busy || drafts === null || bindings.some(item => !item.repository_url || !item.credential_id)}><KeyRound size={14}/>保存远端认证</button></footer>
          {saveBindings.isError && <p role="alert">保存失败：{saveBindings.error.message}</p>}
          {saveBindings.isSuccess && <p role="status">远端认证已保存；现有会话请在会话配置中同步认证后生效。</p>}
        </section>
      </main>
    </div>
  </section>;
}
