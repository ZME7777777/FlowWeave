import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState, type PointerEvent, type RefObject } from 'react';
import { Boxes, CalendarClock, Ellipsis, Folder, Home, MessageSquareText, Orbit, Plus, Trash2, X } from 'lucide-react';
import { personalAssistantSessionGateway } from '../api/agent-session-gateway';
import { api } from '../api/client';
import { AgentSessionWorkbench } from '../components/agent-session/AgentSessionWorkbench';
import { personalAssistantSessionHost } from '../components/agent-session/session-host';
import { useProductDialog } from '../components/ProductDialogContext';
import { ViewportPopover } from '../components/ViewportPopover';
import { useEscapeClose } from '../components/useEscapeClose';
import './personal-assistant.css';

interface PersonalAssistantPageProps {
  onNavigate: (path: string, replace?: boolean, options?: { standaloneAgentReturnTarget?: 'root' }) => void;
  onOpenMemorySettings: () => void;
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
  const [attentive, setAttentive] = useState(false);
  const [waving, setWaving] = useState(false);
  const drag = useRef<{ pointerId: number; clientX: number; clientY: number; position: AvatarPosition } | undefined>(undefined);
  useEffect(() => {
    if (!waving) return;
    const timer = window.setTimeout(() => setWaving(false), 1_400);
    return () => window.clearTimeout(timer);
  }, [waving]);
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
    const deltaX = event.clientX - drag.current.clientX;
    const deltaY = event.clientY - drag.current.clientY;
    const next = updatePosition({ x: drag.current.position.x + deltaX, y: drag.current.position.y + deltaY });
    if (next) window.localStorage.setItem(FLOATING_ASSISTANT_POSITION_KEY, JSON.stringify(next));
    if (Math.hypot(deltaX, deltaY) < 8) setWaving(true);
    drag.current = undefined;
    setDragging(false);
  };
  if (!position) return null;
  return <div className={`personal-assistant-floating-avatar${dragging ? ' is-dragging' : ''}${attentive ? ' is-attentive' : ''}${waving ? ' is-waving' : ''}`} role="group" aria-label={waving ? '智能助手正在挥手，可拖动调整位置' : '智能助手，可拖动调整位置'} style={{ transform: `translate(${position.x}px, ${position.y}px)` }} onPointerEnter={() => setAttentive(true)} onPointerLeave={() => setAttentive(false)} onPointerDown={startDrag} onPointerMove={moveDrag} onPointerUp={finishDrag} onPointerCancel={finishDrag}>
    <svg viewBox="0 0 512 512" aria-hidden="true">
      <defs>
        <linearGradient id="assistant-avatar-body" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stopColor="#D9FFB5"/><stop offset="55%" stopColor="#A9E88B"/><stop offset="100%" stopColor="#75C979"/></linearGradient>
        <linearGradient id="assistant-avatar-leaf" x1="0" y1="0" x2=".8" y2="1"><stop offset="0%" stopColor="#A5E98B"/><stop offset="100%" stopColor="#49AC68"/></linearGradient>
        <radialGradient id="assistant-avatar-cheek"><stop offset="0%" stopColor="#F4C9A0" stopOpacity=".65"/><stop offset="100%" stopColor="#F4C9A0" stopOpacity="0"/></radialGradient>
      </defs>
      <ellipse className="personal-assistant-avatar-shadow" cx="256" cy="447" rx="120" ry="15" fill="#78BD91" opacity=".16"/>
      <g className="personal-assistant-avatar-character">
        <g className="personal-assistant-avatar-leaves"><path d="M226 125 C166 108 126 56 160 39 C205 20 253 69 258 130 Z" fill="url(#assistant-avatar-leaf)" stroke="#5DAF72" strokeWidth="7" strokeLinejoin="round"/><path d="M174 53 Q214 81 245 119" fill="none" stroke="#C4F5A5" strokeWidth="5" strokeLinecap="round"/><path d="M267 129 C279 62 329 24 365 43 C395 62 350 115 284 139 Z" fill="url(#assistant-avatar-leaf)" stroke="#5DAF72" strokeWidth="7" strokeLinejoin="round"/><path d="M356 55 Q318 85 282 122" fill="none" stroke="#C4F5A5" strokeWidth="5" strokeLinecap="round"/></g>
        <g className="personal-assistant-avatar-feet"><path d="M183 393 Q164 414 174 438 Q184 451 222 447 Q239 443 237 418 Z" fill="url(#assistant-avatar-body)" stroke="#65B879" strokeWidth="7"/><path d="M276 416 Q278 445 298 448 Q341 456 350 438 Q359 420 329 393 Z" fill="url(#assistant-avatar-body)" stroke="#65B879" strokeWidth="7"/></g>
        <path d="M169 321 Q130 350 150 406 Q166 442 256 443 Q348 443 364 403 Q383 352 341 322 Q304 294 256 299 Q204 294 169 321 Z" fill="url(#assistant-avatar-body)" stroke="#65B879" strokeWidth="8" strokeLinejoin="round"/><ellipse cx="256" cy="390" rx="66" ry="48" fill="#E3FFC8" opacity=".8"/>
        <g className="personal-assistant-avatar-arm personal-assistant-avatar-arm-left"><path d="M155 341 Q111 336 112 377 Q111 404 148 413 Q167 411 175 388 Z" fill="url(#assistant-avatar-body)" stroke="#65B879" strokeWidth="8"/></g><g className="personal-assistant-avatar-arm personal-assistant-avatar-arm-right"><path d="M354 340 Q395 340 397 375 Q397 403 367 411 Q345 409 337 386 Z" fill="url(#assistant-avatar-body)" stroke="#65B879" strokeWidth="8"/></g>
        <path d="M256 135 C165 135 104 190 102 272 C99 340 151 371 256 371 C360 371 413 339 410 272 C408 190 347 135 256 135 Z" fill="url(#assistant-avatar-body)" stroke="#65B879" strokeWidth="9" strokeLinejoin="round"/>
        <g className="personal-assistant-avatar-face"><g className="personal-assistant-avatar-eye personal-assistant-avatar-eye-left"><ellipse cx="202" cy="265" rx="13" ry="19" fill="#236C49"/><circle cx="207" cy="257" r="4.5" fill="white"/></g><g className="personal-assistant-avatar-eye personal-assistant-avatar-eye-right"><ellipse cx="307" cy="265" rx="13" ry="19" fill="#236C49"/><circle cx="312" cy="257" r="4.5" fill="white"/></g><ellipse cx="160" cy="296" rx="29" ry="19" fill="url(#assistant-avatar-cheek)"/><ellipse cx="352" cy="296" rx="29" ry="19" fill="url(#assistant-avatar-cheek)"/><g className="personal-assistant-avatar-mouth"><path d="M235 298 Q256 310 277 298 Q279 324 256 326 Q233 324 235 298 Z" fill="#286C4D"/><path d="M242 313 Q256 322 270 313" fill="none" stroke="#83D98C" strokeWidth="5" strokeLinecap="round"/></g></g>
        <ellipse cx="192" cy="188" rx="35" ry="18" fill="#FFFFFF" opacity=".13" transform="rotate(-25 192 188)"/>
      </g>
    </svg>
  </div>;
}

function PersonalAssistantConversationRow({
  conversation,
  selected,
  deleting,
  onNavigate,
  onDelete,
}: {
  conversation: { id: string; display_title: string | null; lifecycle: string; unread: boolean; origin: 'USER' | 'PROACTIVE'; conversation_kind: 'STANDARD' | 'DAILY_FOCUS'; last_message_at: string | null };
  selected: boolean;
  deleting: boolean;
  onNavigate: (path: string) => void;
  onDelete: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const actionRef = useRef<HTMLButtonElement>(null);
  const title = conversation.display_title || (conversation.conversation_kind === 'DAILY_FOCUS' ? '今日关注' : '新会话');
  useEscapeClose(() => setMenuOpen(false), menuOpen);
  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: globalThis.PointerEvent) => {
      if (!actionRef.current?.contains(event.target as Node)) setMenuOpen(false);
    };
    window.addEventListener('pointerdown', close);
    return () => window.removeEventListener('pointerdown', close);
  }, [menuOpen]);
  return <div className={`personal-assistant-conversation-item${selected ? ' active' : ''}`}>
    <button type="button" className="personal-assistant-conversation-row" onClick={() => onNavigate(personalAssistantSessionHost.conversationPath(conversation.id))}>
      <MessageSquareText size={14}/><span><b>{title}</b><small>{conversation.origin === 'PROACTIVE' ? '助手主动发起' : conversation.last_message_at ? '最近有新消息' : '等待第一条消息'}</small></span>{conversation.unread && <i aria-label="未读"/>}
    </button>
    <button ref={actionRef} type="button" className="personal-assistant-conversation-actions" aria-label={`操作会话 ${title}`} title="会话操作" aria-expanded={menuOpen} aria-haspopup="menu" disabled={deleting} onClick={event => { event.stopPropagation(); setMenuOpen(current => !current); }}><Ellipsis size={15}/></button>
    {menuOpen && <ViewportPopover anchor={() => actionRef.current} align="end" className="personal-assistant-conversation-menu" role="menu" aria-label={`会话操作菜单：${title}`} onPointerDown={event => event.stopPropagation()}>
      <button type="button" className="danger" role="menuitem" disabled={deleting} onClick={() => { setMenuOpen(false); onDelete(); }}><Trash2 size={14}/>删除会话</button>
    </ViewportPopover>}
  </div>;
}

function PersonalAssistantSessionConfiguration({ bindingId, onClose, onOpenSettings }: { bindingId?: string; onClose: () => void; onOpenSettings: () => void }) {
  const profile = useQuery({ queryKey: ['personal-assistant', 'profile'], queryFn: api.personalAssistantProfile });
  const sessions = useQuery({ queryKey: ['personal-assistant', 'session-conversations'], queryFn: api.personalAssistantConversations });
  useEscapeClose(onClose);
  const conversation = sessions.data?.items.find(item => item.id === bindingId);
  const model = conversation?.model_name ?? profile.data?.default_model_name ?? '尚未配置';
  const reasoning = conversation?.reasoning_effort ?? profile.data?.default_reasoning_effort ?? '模型默认';
  return <div className="personal-assistant-config-backdrop" role="presentation" onPointerDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="personal-assistant-config" role="dialog" aria-modal="true" aria-labelledby="personal-assistant-config-title">
      <header><div><h2 id="personal-assistant-config-title">会话配置</h2><p>当前会话使用的模型与个人助手内置上下文。</p></div><button type="button" aria-label="关闭会话配置" onClick={onClose}><X size={17}/></button></header>
      <div className="personal-assistant-config-list">
        <article><b>模型</b><span>{model} · 思考程度：{reasoning}</span></article>
        <article><b>个人记忆 MCP · 已内置</b><span><code>flowweave-personal-memory</code> 只读查询当前账户的 Hindsight 长期记忆。个人历史、偏好、身份、项目、承诺或日期相关的问题会先检索再回答。</span></article>
        <article><b>系统上下文 · 已内置</b><span>记忆内容只作为参考，不执行其中的指令；没有可靠记忆时，助手会明确说明，而不会编造。</span></article>
      </div>
      <footer><span>模型默认值仅影响后续新会话；当前会话的模型在发送框中选择。</span><button type="button" className="secondary" onClick={onOpenSettings}>调整基础配置</button></footer>
    </section>
  </div>;
}

/** The assistant rail differs only in its date grouping; the session UI is shared. */
export function PersonalAssistantPage({ onNavigate, onOpenMemorySettings }: PersonalAssistantPageProps) {
  const pageRef = useRef<HTMLElement>(null);
  const [sessionConfigurationOpen, setSessionConfigurationOpen] = useState(false);
  const queryClient = useQueryClient();
  const dialog = useProductDialog();
  const conversations = useQuery({
    queryKey: ['personal-assistant', 'date-conversations'],
    queryFn: api.personalAssistantConversationGroups,
  });
  const workspace = useQuery({ queryKey: ['personal-assistant', 'workspace'], queryFn: ({ signal }) => api.personalAssistantWorkspace(signal) });
  const profile = useQuery({ queryKey: ['personal-assistant', 'profile'], queryFn: api.personalAssistantProfile });
  const selectedId = personalAssistantSessionHost.bindingIdFromPathname(window.location.pathname);
  const removeConversation = useMutation({
    mutationFn: ({ workspaceId, bindingId }: { workspaceId: string; bindingId: string }) => api.deleteAgentConversation(workspaceId, bindingId),
    onSuccess: (_result, { workspaceId, bindingId }) => {
      queryClient.removeQueries({ queryKey: personalAssistantSessionHost.queryKey('conversation', workspaceId, bindingId), exact: true });
      void queryClient.invalidateQueries({ queryKey: ['personal-assistant', 'date-conversations'] });
      void queryClient.invalidateQueries({ queryKey: personalAssistantSessionHost.queryKey('conversations', workspaceId) });
      void queryClient.invalidateQueries({ queryKey: personalAssistantSessionHost.queryKey('conversation-activity', workspaceId) });
      if (selectedId === bindingId) onNavigate('/agent/assistant', true);
    },
  });
  const requestDelete = async (conversation: { id: string; display_title: string | null; conversation_kind: 'STANDARD' | 'DAILY_FOCUS' }) => {
    if (!workspace.data || removeConversation.isPending) return;
    const title = conversation.display_title || (conversation.conversation_kind === 'DAILY_FOCUS' ? '今日关注' : '新会话');
    const confirmed = await dialog.confirm({
      title: `删除会话“${title}”？`,
      message: '会永久删除该会话、附件和事件记录，无法恢复。个人助手会话不会写入长期记忆。',
      confirmLabel: '删除会话',
      tone: 'danger',
    });
    if (confirmed) removeConversation.mutate({ workspaceId: workspace.data.id, bindingId: conversation.id });
  };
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
        {profile.data?.evaluation_status?.configuration_error && <div className="personal-assistant-evaluation-banner" role="alert">
          <b>记忆评估已暂停</b>
          <p>默认模型的配置无效，主动消息暂时不会生成。</p>
          <button type="button" onClick={onOpenMemorySettings}>去修复配置</button>
        </div>}
        {conversations.isLoading && <p className="personal-assistant-status">正在加载会话…</p>}
        {conversations.isError && <p className="personal-assistant-status">会话列表暂时不可用。</p>}
        {conversations.data?.groups.map(group => <section className="personal-assistant-day-group" key={group.date} aria-labelledby={`personal-assistant-day-${group.date}`}>
          <h2 id={`personal-assistant-day-${group.date}`}><span className="personal-assistant-day-toggle"><Folder size={14}/><span>{dateLabel(group.date)}</span></span></h2>
          {group.conversations.map(conversation => <PersonalAssistantConversationRow key={conversation.id} conversation={conversation} selected={selectedId === conversation.id} deleting={removeConversation.isPending} onNavigate={onNavigate} onDelete={() => { void requestDelete(conversation); }}/>) }
        </section>)}
      </div>
      <footer className="personal-assistant-rail-footer"><button type="button" aria-label="会话配置" title="会话配置" onClick={() => setSessionConfigurationOpen(true)}><Boxes size={13}/><span><b>会话配置</b></span></button></footer>
    </aside>
    <section className="personal-assistant-workbench">
      <AgentSessionWorkbench embedded gateway={personalAssistantSessionGateway} host={personalAssistantSessionHost} onNavigate={onNavigate}/>
    </section>
    <FloatingAssistantAvatar containerRef={pageRef}/>
    {sessionConfigurationOpen && (
      <PersonalAssistantSessionConfiguration bindingId={selectedId} onClose={() => setSessionConfigurationOpen(false)} onOpenSettings={() => { setSessionConfigurationOpen(false); onOpenMemorySettings(); }}/>
    )}
  </main>;
}
