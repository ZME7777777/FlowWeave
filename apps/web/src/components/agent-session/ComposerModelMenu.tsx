import { Check, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { ViewportPopover } from '../ViewportPopover';
import { useEscapeClose } from '../useEscapeClose';
import type { ModelProvider, ProviderModel } from '../../types';

export function ComposerModelMenu({
  providers, providerId, modelName, models, efforts, effort, disabled, onSelect, onEffortChange,
}: {
  providers: ModelProvider[]; providerId: string; modelName: string; models: ProviderModel[]; efforts: string[];
  effort: string; disabled: boolean; onSelect: (providerId: string, modelName: string) => void;
  onEffortChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [panel, setPanel] = useState<'root' | 'effort'>('root');
  const [sliderValue, setSliderValue] = useState(effort || 'high');
  const [hoverProviderId, setHoverProviderId] = useState('');
  const hoverTimer = useRef<number | undefined>(undefined);
  const menu = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const popover = useRef<HTMLDivElement>(null);
  const cancelHover = () => { window.clearTimeout(hoverTimer.current); hoverTimer.current = undefined; };
  const hoverProvider = (id: string) => { cancelHover(); hoverTimer.current = window.setTimeout(() => setHoverProviderId(id), 220); };
  useEffect(() => cancelHover, []);
  const reset = () => { cancelHover(); setPanel('root'); setHoverProviderId(''); setSliderValue(effort || 'high'); };
  const close = () => { setOpen(false); reset(); trigger.current?.focus(); };
  useEscapeClose(close, open);
  useEffect(() => {
    if (disabled) { setOpen(false); reset(); }
  }, [disabled]);
  useEffect(() => setSliderValue(effort || 'high'), [effort]);
  useEffect(() => {
    if (!open) return;
    const closeOnOutsidePointer = (event: PointerEvent) => {
      if (event.target instanceof Node && !menu.current?.contains(event.target) && !popover.current?.contains(event.target)) close();
    };
    document.addEventListener('pointerdown', closeOnOutsidePointer);
    return () => document.removeEventListener('pointerdown', closeOnOutsidePointer);
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const selected = popover.current?.querySelector<HTMLButtonElement>('[aria-selected="true"]');
    (selected ?? popover.current?.querySelector<HTMLButtonElement>('button:not(:disabled)'))?.focus();
  }, [open, panel]);
  const currentProvider = providers.find(provider => provider.id === providerId)?.name ?? '选择供应商';
  const compactSummary = [currentProvider, modelName || '选择模型', effort ? reasoningEffortLabel(effort) : '默认'].join(' ');
  const displayEfforts = efforts.length > 0 ? efforts : ['low', 'medium', 'high'];
  const effortDisabled = disabled || !providerId || efforts.length === 0;
  const sliderIndex = Math.max(0, displayEfforts.indexOf(sliderValue));
  const shownProviderId = hoverProviderId || providerId;
  const shownProvider = providers.find(provider => provider.id === shownProviderId);
  const shownModels = (shownProviderId === providerId && models.length ? models : shownProvider?.models ?? []).filter(model => model.enabled);
  const target = { providerId, modelName };
  const choose = (nextProviderId: string, nextModelName: string) => {
    if (nextProviderId !== providerId || nextModelName !== modelName) onSelect(nextProviderId, nextModelName);
    close();
  };
  return <div ref={menu} className="agent-composer-model-menu">
    <button ref={trigger} type="button" className="agent-composer-model-trigger" aria-label={`打开模型与推理设置：${compactSummary}`} aria-expanded={open} disabled={disabled} onClick={() => { setOpen(current => !current); reset(); }}><span className="agent-composer-model-summary"><span>{compactSummary}</span></span><ChevronDown size={14}/></button>
    {open && <ViewportPopover ref={popover} anchor={() => trigger.current} align="end" placement="top" heightLimit={360} className={`agent-composer-model-popover${panel === 'root' ? ' cascade' : ''}`} aria-label={panel === 'root' ? '模型与推理设置' : '选择思考程度'} onKeyDown={event => {
      const buttons = [...event.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')];
      const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : event.key === 'ArrowDown' ? (index + 1) % buttons.length : event.key === 'ArrowUp' ? (index - 1 + buttons.length) % buttons.length : undefined;
      if (next !== undefined) { event.preventDefault(); buttons[next]?.focus(); }
      if (event.key === 'Tab') setOpen(false);
    }}>{panel === 'root' ? <>
      <div className="agent-model-cascade" onMouseLeave={() => { cancelHover(); setHoverProviderId(''); }}>
        <div className="agent-model-cascade-providers" role="listbox" aria-label="供应商">{providers.map(provider => {
          const active = provider.id === shownProviderId;
          return <button type="button" role="option" key={provider.id} aria-selected={provider.id === target.providerId} aria-label={`供应商 ${provider.name}`} className={`agent-model-picker-option${active ? ' hovered' : ''}${provider.id === target.providerId ? ' selected' : ''}`} onMouseEnter={() => hoverProvider(provider.id)} onFocus={() => { cancelHover(); setHoverProviderId(provider.id); }} onClick={() => { cancelHover(); setHoverProviderId(provider.id); }}><span>{provider.name}{provider.is_primary && <small className="agent-model-primary">主要</small>}</span><ChevronRight size={14}/></button>;
        })}{!providers.length && <p className="agent-model-picker-empty">暂无可用供应商</p>}</div>
        <div className="agent-model-cascade-models" role="listbox" aria-label="模型" onMouseEnter={cancelHover}>{shownModels.map(model => {
          const selected = target.providerId === shownProviderId && target.modelName === model.model_name;
          return <button type="button" role="option" key={model.model_name} aria-selected={selected} aria-label={`模型 ${model.model_name}`} className={`agent-model-picker-option${selected ? ' selected' : ''}`} onClick={() => choose(shownProviderId, model.model_name)}><span>{model.model_name}</span>{selected && <Check size={15}/>}</button>;
        })}{shownProvider && !shownModels.length && <p className="agent-model-picker-empty">该供应商没有可用模型</p>}</div>
      </div>
      <section className="agent-model-slider-section" aria-label="思考程度">
        <div className="agent-model-slider-control" data-value={sliderValue}>
          <div className="agent-model-slider-dots" aria-hidden="true">{displayEfforts.map((value, index) => <i key={value} className={index === sliderIndex ? 'active' : ''}/>)}</div>
          <input type="range" aria-label="思考程度" aria-valuetext={reasoningEffortLabel(displayEfforts[sliderIndex])} min="0" max={displayEfforts.length - 1} step="1" value={sliderIndex} disabled={effortDisabled} className="agent-model-slider" onChange={event => { if (!effortDisabled) setSliderValue(displayEfforts[Number(event.currentTarget.value)]); }} onPointerUp={() => { if (!effortDisabled && sliderValue !== effort) onEffortChange(sliderValue); }} onKeyUp={() => { if (!effortDisabled && sliderValue !== effort) onEffortChange(sliderValue); }}/>
        </div>
      </section>
      <footer className="agent-model-picker-footer"><span>设置仅作用于当前会话。</span></footer>
    </> : null}</ViewportPopover>}
  </div>;
}

function reasoningEffortLabel(value: string): string {
  return {
    low: '低', medium: '中', high: '高', xhigh: '很高', max: '最高', ultra: '极高',
  }[value] ?? value;
}
