import { BrainCircuit, CalendarClock, Ellipsis, Folder, Home, MessageSquareText, Orbit, Send, Settings } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { ViewportPopover } from '../components/ViewportPopover';
import { useEscapeClose } from '../components/useEscapeClose';
import './personal-assistant.css';

interface PersonalAssistantPageProps {
  onNavigate: (path: string, replace?: boolean) => void;
}

function todayLabel() {
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: 'long', day: 'numeric', weekday: 'short',
  }).format(new Date());
}

/**
 * Product shell for the user-scoped personal assistant. It deliberately does
 * not query normal Agent Workspace bindings: the personal-assistant host and
 * daily-conversation API do not exist yet, and presenting those as assistant
 * history would break the product's isolation boundary.
 */
export function PersonalAssistantPage({ onNavigate }: PersonalAssistantPageProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [configurationOpen, setConfigurationOpen] = useState(false);
  const menu = useRef<HTMLDivElement>(null);
  const menuPopover = useRef<HTMLDivElement>(null);
  useEscapeClose(() => setMenuOpen(false), menuOpen);
  useEscapeClose(() => setConfigurationOpen(false), configurationOpen);

  useEffect(() => {
    if (!menuOpen) return;
    const closeOnOutsidePointer = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!menu.current?.contains(target) && !menuPopover.current?.contains(target)) setMenuOpen(false);
    };
    document.addEventListener('pointerdown', closeOnOutsidePointer, true);
    return () => document.removeEventListener('pointerdown', closeOnOutsidePointer, true);
  }, [menuOpen]);

  return <main className="personal-assistant-page" aria-label="个人助手">
    <nav className="agent-workbench-app-nav personal-assistant-nav" aria-label="个人助手导航">
      <button type="button" aria-label="主页" title="主页" onClick={() => onNavigate('/agent')}><Home size={17}/></button>
      <button type="button" className="active" aria-current="page" aria-label="个人助手" title="个人助手"><Orbit size={18}/></button>
      <button type="button" aria-label="定时任务" title="定时任务" onClick={() => onNavigate('/agent/schedules')}><CalendarClock size={17}/></button>
      <button type="button" aria-label="会话管理" title="会话管理" onClick={() => onNavigate('/agent')}><MessageSquareText size={17}/></button>
    </nav>

    <aside className="personal-assistant-rail" aria-label="按日期浏览个人助手会话">
      <h1 className="personal-assistant-visually-hidden">个人助手</h1>
      <div className="personal-assistant-days">
        <section className="personal-assistant-day-group" aria-labelledby="personal-assistant-today">
          <h2 id="personal-assistant-today"><button type="button" className="personal-assistant-day-toggle" aria-expanded="true"><Folder size={14}/><span>今天</span></button></h2>
          <button type="button" className="personal-assistant-conversation-row active" aria-label={`今天的会话，${todayLabel()}`}>
            <MessageSquareText size={14}/>
            <span><b>{todayLabel()}</b><small>首次服务端消息后开始</small></span>
          </button>
        </section>
      </div>
    </aside>

    <section className="personal-assistant-conversation" aria-labelledby="personal-assistant-title">
      <header className="personal-assistant-header">
        <div><span className="eyebrow">TODAY</span><h2 id="personal-assistant-title">{todayLabel()}</h2></div>
        <div ref={menu} className="personal-assistant-actions">
          <button type="button" className="personal-assistant-menu-trigger" aria-label="个人助手操作" aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => setMenuOpen(open => !open)}><Ellipsis size={18}/></button>
          {menuOpen && <ViewportPopover ref={menuPopover} anchor={() => menu.current?.querySelector('button')} align="end" gap={6} className="personal-assistant-menu" role="menu" aria-label="个人助手操作">
            <button type="button" role="menuitem" onClick={() => { setMenuOpen(false); setConfigurationOpen(true); }}><Settings size={15}/><span><b>助手配置</b><small>会话、模型与主动提醒策略</small></span></button>
          </ViewportPopover>}
        </div>
      </header>
      <div className="personal-assistant-empty">
        <span className="personal-assistant-avatar"><BrainCircuit size={23}/></span>
        <div>
          <h3>个人助手正在准备中</h3>
          <p>它会在每天的独立会话中整理你的上下文、待办和需要关注的信息。</p>
          <p className="personal-assistant-boundary">个人助手的用户级会话、长期记忆和主动触达将在服务端接入后启用。</p>
        </div>
      </div>
      <form className="personal-assistant-composer" onSubmit={event => event.preventDefault()}>
        <textarea aria-label="向个人助手发送消息" disabled placeholder="个人助手服务接入后，可以在这里继续今天的会话" rows={1}/>
        <button type="submit" disabled aria-label="发送消息"><Send size={17}/></button>
      </form>
      {configurationOpen && <div className="personal-assistant-config-backdrop" role="presentation" onPointerDown={event => { if (event.target === event.currentTarget) setConfigurationOpen(false); }}>
        <section className="personal-assistant-config" role="dialog" aria-modal="true" aria-labelledby="personal-assistant-config-title">
          <header><div><span className="eyebrow">CONFIGURATION</span><h2 id="personal-assistant-config-title">助手配置</h2></div><button type="button" aria-label="关闭助手配置" onClick={() => setConfigurationOpen(false)}>×</button></header>
          <div className="personal-assistant-config-list">
            <article><b>会话</b><span>每天创建一条独立会话，历史日期默认只读。</span></article>
            <article><b>模型与供应商</b><span>将使用用户级模型配置；具体选择将在个人助手服务接入后保存。</span></article>
            <article><b>主动消息</b><span>助手根据长期记忆和当天会话判断提醒时机，默认不使用固定推送时间。</span></article>
          </div>
          <footer><span>配置保存与用户隔离由个人助手服务端提供。</span><button type="button" className="primary" onClick={() => setConfigurationOpen(false)}>知道了</button></footer>
        </section>
      </div>}
    </section>
  </main>;
}
