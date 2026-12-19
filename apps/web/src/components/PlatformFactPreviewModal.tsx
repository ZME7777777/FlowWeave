import { AlertCircle, Download, X } from 'lucide-react';
import { useEffect, type ReactNode } from 'react';
import type { PlatformFact } from './ConversationSurface';
import './platform-fact-preview-modal.css';

interface PlatformFactPreviewModalProps {
  fact: PlatformFact;
  title: string;
  detail?: string;
  onClose: () => void;
}

export function PlatformFactPreviewModal({ fact, title, detail, onClose }: PlatformFactPreviewModalProps) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    const onPointer = (event: PointerEvent) => {
      const target = event.target as HTMLElement;
      if (target.classList.contains('platform-fact-preview-modal-overlay')) onClose();
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onPointer, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onPointer, true);
    };
  }, [onClose]);

  const jsonContent = JSON.stringify(fact, null, 2);
  const blob = new Blob([jsonContent], { type: 'application/json' });
  const downloadUrl = URL.createObjectURL(blob);
  const filename = `${fact.fact_type || 'platform_fact'}.json`;

  let content: ReactNode;
  try {
    content = <pre className="platform-fact-preview-content">{jsonContent}</pre>;
  } catch {
    content = <p className="platform-fact-preview-state error">
      <AlertCircle size={20}/>无法解析平台事实数据
    </p>;
  }

  return <div className="platform-fact-preview-modal-overlay">
    <main className="platform-fact-preview-modal">
      <header>
        <div>
          <span>PLATFORM FACT</span>
          <h1>{title}</h1>
          {detail && <p>{detail}</p>}
        </div>
        <div className="platform-fact-preview-actions">
          <a href={downloadUrl} download={filename}>
            <Download size={16}/>下载
          </a>
          <button type="button" onClick={onClose} aria-label="关闭">
            <X size={18}/>
          </button>
        </div>
      </header>
      <section aria-label={`平台事实预览：${title}`}>{content}</section>
    </main>
  </div>;
}
