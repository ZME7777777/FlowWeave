import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState, type PointerEvent, type RefObject } from 'react';
import { CalendarClock, Folder, Home, MessageSquareText, Orbit, Plus } from 'lucide-react';
import sproutAvatar from '../assets/personal-assistant-sprout.svg';
import { personalAssistantSessionGateway } from '../api/agent-session-gateway';
import { api } from '../api/client';
import { AgentSessionWorkbench } from '../components/agent-session/AgentSessionWorkbench';
import { personalAssistantSessionHost } from '../components/agent-session/session-host';
import './personal-assistant.css';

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

const FLOATING_ASSISTANT_POSITION_KEY = 'flowweave.personal-assistant.avatar-position.v1';
const FLOATING_ASSISTANT_SIZE = 164;
const FLOATING_ASSISTANT_INSET = 12;

type AvatarPosition = { x: number; y: number };

function clampAvatarPosition(position: AvatarPosition, container: HTMLElement): AvatarPosition {
  return {
    x: Math.max(FLOATING_ASSISTANT_INSET, Math.min(position.x, container.clientWidth - FLOATING_ASSISTANT_SIZE - FLOATING_ASSISTANT_INSET)),
    y: Math.max(FLOATING_ASSISTANT_INSET, Math.min(position.y, container.clientHeight - FLOATING_ASSISTANT_SIZE - FLOATING_ASSISTANT_INSET)),
  };
}

function FloatingAssistantAvatar({ containerRef }: { containerRef: RefObject<HTMLElement | null> }) {
  const [position, setPosition] = useState<AvatarPosition>();
  const [dragging, setDragging] = useState(false);
  const drag = useRef<{ pointerId: number; clientX: number; clientY: number; position: AvatarPosition } | undefined>(undefined);
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    let saved: AvatarPosition | undefined;
    try {
      const value = JSON.parse(window.localStorage.getItem(FLOATING_ASSISTANT_POSITION_KEY) ?? 'null');
      if (typeof value?.x === 'number' && typeof value?.y === 'number') saved = value;
    } catch { /* Ignore a malformed device-local presentation preference. */ }
    setPosition(clampAvatarPosition(saved ?? { x: container.clientWidth - FLOATING_ASSISTANT_SIZE - 30, y: container.clientHeight - FLOATING_ASSISTANT_SIZE - 30 }, container));
    const resize = () => setPosition(current => current && clampAvatarPosition(current, container));
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, [containerRef]);
  const updatePosition = (next: AvatarPosition) => {
    const container = containerRef.current;
    if (!container) return;
    const clamped = clampAvatarPosition(next, container);
    setPosition(clamped);
    return clamped;
  };
  const startDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (!event.isPrimary || !position) return;
    drag.current = { pointerId: event.pointerId, clientX: event.clientX, clientY: event.clientY, position };
    event.currentTarget.setPointerCapture(event.pointerId);
    event.preventDefault();
    setDragging(true);
  };
  const moveDrag = (event: PointerEvent<HTMLDivElement>) => {
    const active = drag.current;
    if (!active || active.pointerId !== event.pointerId) return;
    updatePosition({ x: active.position.x + event.clientX - active.clientX, y: active.position.y + event.clientY - active.clientY });
  };
  const finishDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.pointerId !== event.pointerId) return;
    const next = updatePosition({ x: drag.current.position.x + event.clientX - drag.current.clientX, y: drag.current.position.y + event.clientY - drag.current.clientY });
    if (next) window.localStorage.setItem(FLOATING_ASSISTANT_POSITION_KEY, JSON.stringify(next));
    drag.current = undefined;
    setDragging(false);
  };
  if (!position) return null;
  return <div className={`personal-assistant-floating-avatar${dragging ? ' is-dragging' : ''}`} role="group" aria-label="智能助手，可拖动调整位置" style={{ transform: `translate(${position.x}px, ${position.y}px)` }} onPointerDown={startDrag} onPointerMove={moveDrag} onPointerUp={finishDrag} onPointerCancel={finishDrag}>
    <img src={sproutAvatar} alt="智能助手" draggable={false}/>
  </div>;
}

/** The assistant rail differs only in its date grouping; the session UI is shared. */
export function PersonalAssistantPage({ onNavigate }: PersonalAssistantPageProps) {
  const pageRef = useRef<HTMLElement>(null);
  const conversations = useQuery({
    queryKey: ['personal-assistant', 'date-conversations'],
    queryFn: api.personalAssistantConversationGroups,
  });
  const selectedId = personalAssistantSessionHost.bindingIdFromPathname(window.location.pathname);
  return <main ref={pageRef} className="personal-assistant-page" aria-label="个人助手">
    <nav className="agent-workbench-app-nav personal-assistant-nav" aria-label="个人助手导航">
      <button type="button" aria-label="主页" title="主页" onClick={() => onNavigate('/agent', false, { standaloneAgentReturnTarget: 'root' })}><Home size={17}/></button>
      <button type="button" className="active" aria-current="page" aria-label="个人助手" title="个人助手"><Orbit size={18}/></button>
      <button type="button" aria-label="定时任务" title="定时任务" onClick={() => onNavigate('/agent/schedules')}><CalendarClock size={17}/></button>
      <button type="button" aria-label="会话管理" title="会话管理" onClick={() => onNavigate('/agent', false, { standaloneAgentReturnTarget: 'root' })}><MessageSquareText size={17}/></button>
    </nav>
    <aside className="personal-assistant-rail" aria-label="按日期浏览个人助手会话">
      <header className="personal-assistant-rail-header"><button type="button" className="personal-assistant-create" aria-label="新建个人助手会话" title="新建会话" onClick={() => onNavigate('/agent/assistant')}><Plus size={15}/></button></header>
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
    <FloatingAssistantAvatar containerRef={pageRef}/>
  </main>;
}
