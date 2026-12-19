import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';
import { responseSpaceSessionGateway } from '../api/agent-session-gateway';
import { AgentSessionWorkbench } from '../components/agent-session/AgentSessionWorkbench';
import { responseSpaceSessionHost } from '../components/agent-session/session-host';

export function ResponseSpaceSessionPage({ spaceId, bindingId, onNavigate, onReturn }: {
  spaceId: string;
  bindingId: string;
  onNavigate: (path: string, replace?: boolean) => void;
  onReturn: () => void;
}) {
  const locator = useQuery({ queryKey: ['response-space-session', spaceId, bindingId], queryFn: () => api.responseSessionLocator(spaceId, bindingId) });
  const workspaceId = locator.data?.workspace_id;
  const gateway = useMemo(() => ({
    ...responseSpaceSessionGateway,
    api: { ...responseSpaceSessionGateway.api, defaultHost: () => {
      if (!workspaceId) return Promise.reject(new Error('响应会话工作区尚未就绪'));
      return api.agentWorkspace(workspaceId);
    } },
  }), [workspaceId]);
  if (locator.isLoading) return <section className="auth-loading" role="status"><span>正在加载响应会话…</span></section>;
  if (!locator.data || locator.error) return <section className="empty"><b>无法加载响应会话</b><button className="secondary" onClick={onReturn}>返回响应空间</button></section>;
  const host = responseSpaceSessionHost(spaceId);
  return <AgentSessionWorkbench gateway={gateway} host={host} scopeWorkDirectoryId={locator.data.work_directory_id} hostHeading={locator.data.role === 'triage' ? '分诊 Agent' : '问题处理 Agent'} onNavigate={onNavigate} onReturnToSource={onReturn} />;
}
