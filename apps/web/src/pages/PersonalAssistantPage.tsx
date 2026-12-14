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
    <svg viewBox="0 0 120 140" aria-hidden="true">
      <defs><linearGradient id="assistant-avatar-jacket" x1="38" x2="82" y1="70" y2="110" gradientUnits="userSpaceOnUse"><stop stopColor="#69aa82"/><stop offset="1" stopColor="#36765c"/></linearGradient><linearGradient id="assistant-avatar-hair" x1="42" x2="76" y1="22" y2="65" gradientUnits="userSpaceOnUse"><stop stopColor="#405b50"/><stop offset="1" stopColor="#25453a"/></linearGradient></defs>
      <path className="personal-assistant-avatar-floor" d="M22 128c12-8 64-8 76 0-10 7-66 7-76 0Z"/>
      <g className="personal-assistant-avatar-character">
        <path className="personal-assistant-avatar-backpack" d="M32 76c-8 3-10 18-7 27l10-2Z"/>
        <g className="personal-assistant-avatar-arm personal-assistant-avatar-arm-left"><path d="M40 80c-9 3-13 11-12 21l9 2c1-7 4-11 9-14Z"/><circle cx="32.5" cy="103" r="5"/></g>
        <g className="personal-assistant-avatar-arm personal-assistant-avatar-arm-right"><path d="M80 80c9 3 13 11 12 21l-9 2c-1-7-4-11-9-14Z"/><circle cx="87.5" cy="103" r="5"/></g>
        <path className="personal-assistant-avatar-leg left" d="M48 105h11l-2 18H46Z"/><path className="personal-assistant-avatar-leg right" d="M61 105h11l3 18H64Z"/>
        <path className="personal-assistant-avatar-shoe left" d="M44 121h14v7H43c-2-2-1-5 1-7Z"/><path className="personal-assistant-avatar-shoe right" d="M63 121h14c2 2 3 5 1 7H63Z"/>
        <path className="personal-assistant-avatar-jacket" d="M39 82c2-10 10-15 21-15s19 5 21 15v25H39Z"/>
        <path className="personal-assistant-avatar-collar" d="m50 69 10 8 10-8 5 10-15 8-15-8Z"/>
        <path className="personal-assistant-avatar-badge" d="M56 88h8v8h-8Z"/><circle className="personal-assistant-avatar-badge-light" cx="60" cy="92" r="2"/>
        <path className="personal-assistant-avatar-neck" d="M54 60h12v11c-3 3-9 3-12 0Z"/>
        <path className="personal-assistant-avatar-head" d="M39 38c0-16 8-25 21-25s21 9 21 25v10c0 15-8 23-21 23s-21-8-21-23Z"/>
        <path className="personal-assistant-avatar-hair" d="M38 43V35c0-16 8-25 22-25 14 0 22 9 22 25v9l-6-2v-8c-7 2-16-1-21-8-4 8-11 11-17 11Z"/>
        <path className="personal-assistant-avatar-fringe" d="M41 32c5-2 9-7 11-13 5 7 13 10 24 10-7 7-21 9-35 3Z"/>
        <g className="personal-assistant-avatar-face"><path className="personal-assistant-avatar-eye left" d="M47 45c2-2 5-2 7 0"/><path className="personal-assistant-avatar-eye right" d="M66 45c2-2 5-2 7 0"/><path className="personal-assistant-avatar-mouth" d="M55 57c3 2 7 2 10 0"/></g>
        <circle className="personal-assistant-avatar-cheek left" cx="46" cy="54" r="3"/><circle className="personal-assistant-avatar-cheek right" cx="74" cy="54" r="3"/>
        <path className="personal-assistant-avatar-headset" d="M37 43v7m46-7v7"/><circle className="personal-assistant-avatar-headset-light" cx="38" cy="51" r="2"/>
      </g>
      <path className="personal-assistant-avatar-spark one" d="m93 32 2 4 4 2-4 2-2 4-2-4-4-2 4-2Z"/><path className="personal-assistant-avatar-spark two" d="m25 59 1 2 2 1-2 1-1 2-1-2-2-1 2-1Z"/>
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
