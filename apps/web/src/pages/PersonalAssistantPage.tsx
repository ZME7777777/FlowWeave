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
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <defs><linearGradient id="assistant-sprout-body" x1="21" x2="43" y1="22" y2="49" gradientUnits="userSpaceOnUse"><stop stopColor="#c8ebbd"/><stop offset="1" stopColor="#76b98c"/></linearGradient></defs>
      <path className="personal-assistant-avatar-floor" d="M13 57c6-3 32-3 38 0-5 3-33 3-38 0Z"/>
      <g className="personal-assistant-avatar-character">
        <path className="personal-assistant-avatar-leaf left" d="M30 16c-8-1-11-7-9-12 7 1 10 5 10 11Z"/><path className="personal-assistant-avatar-leaf right" d="M34 16c0-6 4-10 10-11 1 6-3 11-10 11Z"/>
        <path className="personal-assistant-avatar-stem" d="M32 18v-5"/>
        <g className="personal-assistant-avatar-arm personal-assistant-avatar-arm-left"><path d="M22 43c-4 1-6 4-5 7"/><circle cx="17.5" cy="50" r="2.5"/></g>
        <g className="personal-assistant-avatar-arm personal-assistant-avatar-arm-right"><path d="M42 43c4 1 6 4 5 7"/><circle cx="46.5" cy="50" r="2.5"/></g>
        <path className="personal-assistant-avatar-body" d="M25 42c1-4 4-6 7-6s6 2 7 6v8c0 5-3 7-7 7s-7-2-7-7Z"/>
        <path className="personal-assistant-avatar-foot left" d="M26 56v2h-5"/><path className="personal-assistant-avatar-foot right" d="M38 56v2h5"/>
        <circle className="personal-assistant-avatar-head" cx="32" cy="30" r="15"/>
        <g className="personal-assistant-avatar-face"><ellipse className="personal-assistant-avatar-eye left" cx="26.5" cy="30" rx="2.2" ry="3.2"/><ellipse className="personal-assistant-avatar-eye right" cx="37.5" cy="30" rx="2.2" ry="3.2"/><path className="personal-assistant-avatar-mouth" d="M29 36c1.8 1.5 4.2 1.5 6 0"/></g>
        <circle className="personal-assistant-avatar-cheek left" cx="22.7" cy="35" r="2.2"/><circle className="personal-assistant-avatar-cheek right" cx="41.3" cy="35" r="2.2"/>
        <path className="personal-assistant-avatar-core-ring" d="M29 48h6"/><circle className="personal-assistant-avatar-core" cx="32" cy="48" r="1.7"/>
      </g>
      <path className="personal-assistant-avatar-spark one" d="m49 22 1 2 2 1-2 1-1 2-1-2-2-1 2-1Z"/>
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
