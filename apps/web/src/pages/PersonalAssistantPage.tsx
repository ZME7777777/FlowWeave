import { useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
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
  const [focus, setFocus] = useState<'center' | 'left' | 'right'>('center');
  const [waving, setWaving] = useState(false);
  useEffect(() => {
    if (!waving) return;
    const timer = window.setTimeout(() => setWaving(false), 1400);
    return () => window.clearTimeout(timer);
  }, [waving]);
  return <button type="button" className={`personal-assistant-avatar is-looking-${focus}${waving ? ' is-waving' : ''}`} aria-label="智能助手正在待命，点击打招呼" onPointerMove={event => {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    const position = (event.clientX - left) / width;
    setFocus(position < .3 ? 'left' : position > .7 ? 'right' : 'center');
  }} onPointerLeave={() => setFocus('center')} onClick={() => setWaving(true)}>
    <svg viewBox="0 0 80 80" aria-hidden="true">
      <defs>
        <linearGradient id="assistant-sprout-head" x1="18" x2="61" y1="20" y2="53" gradientUnits="userSpaceOnUse"><stop stopColor="#d8f7bd"/><stop offset="1" stopColor="#8bd68e"/></linearGradient>
        <linearGradient id="assistant-sprout-leaf" x1="24" x2="54" y1="3" y2="25" gradientUnits="userSpaceOnUse"><stop stopColor="#91e49b"/><stop offset="1" stopColor="#53b676"/></linearGradient>
      </defs>
      <g className="personal-assistant-avatar-character">
        <path className="personal-assistant-avatar-leaf left" d="M38 19C25 18 18 8 21 2c12 1 18 8 19 17Z"/><path className="personal-assistant-avatar-leaf right" d="M42 19c1-10 8-16 19-17 3 8-5 16-19 17Z"/>
        <path className="personal-assistant-avatar-head" d="M40 16c15 0 25 10 25 24 0 12-9 19-25 19S15 52 15 40c0-14 10-24 25-24Z"/>
        <g className="personal-assistant-avatar-arm personal-assistant-avatar-arm-left"><path d="M25 55c-7 1-9 7-7 10"/><circle cx="18" cy="66" r="3.4"/></g>
        <g className="personal-assistant-avatar-arm personal-assistant-avatar-arm-right"><path d="M55 55c7 1 9 7 7 10"/><circle cx="62" cy="66" r="3.4"/></g>
        <path className="personal-assistant-avatar-body" d="M29 55c2-3 5-4 11-4s9 1 11 4v11c0 6-4 9-11 9s-11-3-11-9Z"/>
        <path className="personal-assistant-avatar-foot left" d="M34 73v3h-7"/><path className="personal-assistant-avatar-foot right" d="M46 73v3h7"/>
        <g className="personal-assistant-avatar-face"><ellipse className="personal-assistant-avatar-eye left" cx="31.5" cy="39" rx="2.8" ry="4.25"/><ellipse className="personal-assistant-avatar-eye right" cx="48.5" cy="39" rx="2.8" ry="4.25"/><path className="personal-assistant-avatar-mouth" d="M36 47c2.3 2.4 5.7 2.4 8 0"/></g>
        <circle className="personal-assistant-avatar-cheek left" cx="25" cy="46" r="3.3"/><circle className="personal-assistant-avatar-cheek right" cx="55" cy="46" r="3.3"/>
        <path className="personal-assistant-avatar-heart" d="M40 65.5c-5-3-6-7.5-3.5-9.2 1.6-1.1 3.1-.3 3.5 1 1-1.7 3.1-2.1 4.6-.8 2.1 1.8.5 6.1-4.6 9Z"/>
      </g>
    </svg>
  </button>;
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
