import { useQuery } from '@tanstack/react-query';
import { CalendarClock, Folder, Home, MessageSquareText, Orbit, Plus } from 'lucide-react';
import { personalAssistantSessionGateway } from '../api/agent-session-gateway';
import { api } from '../api/client';
import { AgentSessionWorkbench } from '../components/agent-session/AgentSessionWorkbench';
import { personalAssistantSessionHost } from '../components/agent-session/session-host';
import './personal-assistant.css';
import './personal-assistant-avatar.css';

interface PersonalAssistantPageProps {
  onNavigate: (path: string, replace?: boolean, options?: { standaloneAgentReturnTarget?: 'root' }) => void;
}

function dateLabel(value: string) {
  const formatter = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' });
  const today = formatter.format(new Date());
  if (value === today) return '今天';
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  if (value === formatter.format(yesterday)) return '昨天';
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: 'long', day: 'numeric', weekday: 'short',
  }).format(new Date(`${value}T12:00:00+08:00`));
}

function AssistantAvatar() {
  return <span className="personal-assistant-avatar" role="img" aria-label="智能助手正在待命">
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <defs><linearGradient id="assistant-avatar-card" x1="10" x2="55" y1="8" y2="59" gradientUnits="userSpaceOnUse"><stop stopColor="#eff8f1"/><stop offset="1" stopColor="#cbe7da"/></linearGradient><linearGradient id="assistant-avatar-shell" x1="19" x2="45" y1="13" y2="48" gradientUnits="userSpaceOnUse"><stop stopColor="#fafffc"/><stop offset="1" stopColor="#b7d8c6"/></linearGradient><linearGradient id="assistant-avatar-visor" x1="22" x2="42" y1="27" y2="38" gradientUnits="userSpaceOnUse"><stop stopColor="#1b5540"/><stop offset="1" stopColor="#307a5a"/></linearGradient></defs>
      <circle className="personal-assistant-avatar-field" cx="32" cy="32" r="29"/>
      <g className="personal-assistant-avatar-companion">
        <path className="personal-assistant-avatar-orbit" d="M11.5 32c0-11.3 9.2-20.5 20.5-20.5S52.5 20.7 52.5 32"/>
        <path className="personal-assistant-avatar-ear left" d="M19.7 27.5h-4.5c-2.4 0-3.6 2.1-2.7 4.2l1.2 2.7c.5 1.2 1.6 2 2.9 2h3.1Z"/>
        <path className="personal-assistant-avatar-ear right" d="M44.3 27.5h4.5c2.4 0 3.6 2.1 2.7 4.2l-1.2 2.7c-.5 1.2-1.6 2-2.9 2h-3.1Z"/>
        <path className="personal-assistant-avatar-head" d="M18.3 28c0-11.4 5.4-17 13.7-17s13.7 5.6 13.7 17v7.1c0 9.3-5.6 15.1-13.7 15.1s-13.7-5.8-13.7-15.1Z"/>
        <path className="personal-assistant-avatar-crown" d="M23 17.6c2-3.9 5.2-6 9-6s7 2.1 9 6l-3.2 2.1H26.2Z"/>
        <path className="personal-assistant-avatar-visor" d="M21.6 28.2c2.4-2.1 5.8-3.1 10.4-3.1s8 .9 10.4 3.1v7.1c-2.4 2.2-5.8 3.2-10.4 3.2s-8-.9-10.4-3.2Z"/>
        <g className="personal-assistant-avatar-eyes"><path d="M25.4 32.3h3.2"/><path d="M35.4 32.3h3.2"/></g>
        <path className="personal-assistant-avatar-smile" d="M28.2 42c1.2.9 2.5 1.3 3.8 1.3s2.6-.4 3.8-1.3"/>
        <path className="personal-assistant-avatar-body" d="M20.3 57.6c1.5-6.2 5.7-9.4 11.7-9.4s10.2 3.2 11.7 9.4"/>
        <path className="personal-assistant-avatar-core" d="M29 52.7h6v4.2h-6Z"/>
      </g>
      <circle className="personal-assistant-avatar-spark" cx="48" cy="16" r="2"/>
    </svg>
  </span>;
}

/** The assistant rail differs only in its date grouping; the session UI is shared. */
export function PersonalAssistantPage({ onNavigate }: PersonalAssistantPageProps) {
  const conversations = useQuery({
    queryKey: ['personal-assistant', 'date-conversations'],
    queryFn: api.personalAssistantConversationGroups,
  });
  const selectedId = personalAssistantSessionHost.bindingIdFromPathname(window.location.pathname);
  return <main className="personal-assistant-page" aria-label="个人助手">
    <nav className="agent-workbench-app-nav personal-assistant-nav" aria-label="个人助手导航">
      <button type="button" aria-label="主页" title="主页" onClick={() => onNavigate('/agent', false, { standaloneAgentReturnTarget: 'root' })}><Home size={17}/></button>
      <button type="button" className="active" aria-current="page" aria-label="个人助手" title="个人助手"><Orbit size={18}/></button>
      <button type="button" aria-label="定时任务" title="定时任务" onClick={() => onNavigate('/agent/schedules')}><CalendarClock size={17}/></button>
      <button type="button" aria-label="会话管理" title="会话管理" onClick={() => onNavigate('/agent', false, { standaloneAgentReturnTarget: 'root' })}><MessageSquareText size={17}/></button>
    </nav>
    <aside className="personal-assistant-rail" aria-label="按日期浏览个人助手会话">
      <header className="personal-assistant-rail-header"><AssistantAvatar/><button type="button" className="personal-assistant-create" aria-label="新建个人助手会话" title="新建会话" onClick={() => onNavigate('/agent/assistant')}><Plus size={15}/></button></header>
      <div className="personal-assistant-days">
        {conversations.isLoading && <p className="personal-assistant-status">正在加载会话…</p>}
        {conversations.isError && <p className="personal-assistant-status">会话列表暂时不可用。</p>}
        {conversations.data?.groups.map(group => <section className="personal-assistant-day-group" key={group.date} aria-labelledby={`personal-assistant-day-${group.date}`}>
          <h2 id={`personal-assistant-day-${group.date}`}><span className="personal-assistant-day-toggle"><Folder size={14}/><span>{dateLabel(group.date)}</span></span></h2>
          {group.conversations.map(conversation => <button type="button" key={conversation.id} className={`personal-assistant-conversation-row${selectedId === conversation.id ? ' active' : ''}`} onClick={() => onNavigate(personalAssistantSessionHost.conversationPath(conversation.id))}>
            <MessageSquareText size={14}/><span><b>{conversation.display_title || (conversation.conversation_kind === 'DAILY_FOCUS' ? '今日关注' : '新会话')}</b><small>{conversation.origin === 'PROACTIVE' ? '助手主动发起' : conversation.last_message_at ? '最近有新消息' : '等待第一条消息'}</small></span>{conversation.unread && <i aria-label="未读"/>}
          </button>)}
        </section>)}
      </div>
    </aside>
    <section className="personal-assistant-workbench">
      <AgentSessionWorkbench embedded gateway={personalAssistantSessionGateway} host={personalAssistantSessionHost} onNavigate={onNavigate}/>
    </section>
  </main>;
}
