import { filePreviewLanguage, highlightedCode, splitDiffRows, diffChangeStartIndexes, gitDiffLines, gitDiffIsLineEndingOnly, type GitDiffLine, type SplitDiffRow, diffInlineRanges, type DiffTextRange, splitDiffMarks, type SplitDiffMark } from './fileDiffModel';
import { ArrowDown, ArrowUp } from 'lucide-react';
import { Fragment, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type WheelEvent as ReactWheelEvent } from 'react';
import '../pages/agent-workbench.css';

/**
 * Diff payloads contain only source lines (their Git prefix and hunk headers
 * have already been parsed away), so they can use the same safe highlighter as
 * a workspace source preview.  Keep the path at the call site: a Git Diff is
 * repository-relative, while a review Diff is workspace-relative.
 */
export function HighlightedDiffCode({ path, value, ranges }: { path: string; value: string; ranges?: DiffTextRange[] }) {
  const html = useMemo(() => {
    const syntax = highlightedCode(value, filePreviewLanguage(path));
    if (!ranges?.length) return syntax;
    // Walk decoded text nodes rather than slicing syntax HTML: entities and
    // nested highlight.js tokens must keep their original text and structure.
    const template = document.createElement('template');
    template.innerHTML = syntax;
    const walker = document.createTreeWalker(template.content, NodeFilter.SHOW_TEXT);
    const nodes: Text[] = [];
    while (walker.nextNode()) nodes.push(walker.currentNode as Text);
    let offset = 0;
    let rangeIndex = 0;
    for (const node of nodes) {
      const text = node.data;
      const end = offset + text.length;
      const fragment = document.createDocumentFragment();
      let position = 0;
      while (rangeIndex < ranges.length && ranges[rangeIndex].end <= offset) rangeIndex += 1;
      for (let index = rangeIndex; index < ranges.length && ranges[index].start < end; index += 1) {
        const start = Math.max(0, ranges[index].start - offset);
        const stop = Math.min(text.length, ranges[index].end - offset);
        fragment.append(text.slice(position, start));
        const mark = document.createElement('span');
        mark.className = 'agent-diff-inline-change';
        mark.textContent = text.slice(start, stop);
        fragment.append(mark);
        position = stop;
      }
      fragment.append(text.slice(position));
      node.replaceWith(fragment);
      offset = end;
    }
    return template.innerHTML;
  }, [path, value, ranges]);
  return <code dangerouslySetInnerHTML={{ __html: html }}/>;
}


type MeasuredDiffMark = SplitDiffMark & { top: number; bottom: number };
const diffMarkLabels = { addition: '新增', deletion: '删除', modification: '修改', conflict: '冲突' };

const DIFF_ROW_HEIGHT = 21;
const DIFF_ROW_OVERSCAN = 16;

/** Fixed-height row window shared by both panes and unified rendering. */
function useDiffRowWindow(rowCount: number, resetKey: string) {
  const viewportRef = useRef<HTMLDivElement>(null);
  const [viewport, setViewport] = useState({ top: 0, height: 480 });
  useEffect(() => {
    const element = viewportRef.current;
    if (!element) return;
    const measure = () => setViewport(current => current.top === element.scrollTop && current.height === element.clientHeight
      ? current
      : { top: element.scrollTop, height: element.clientHeight });
    measure();
    element.addEventListener('scroll', measure, { passive: true });
    const observer = typeof ResizeObserver === 'undefined' ? undefined : new ResizeObserver(measure);
    observer?.observe(element);
    return () => { element.removeEventListener('scroll', measure); observer?.disconnect(); };
  }, [resetKey]);
  const start = Math.max(0, Math.floor(viewport.top / DIFF_ROW_HEIGHT) - DIFF_ROW_OVERSCAN);
  const end = Math.min(rowCount, Math.ceil((viewport.top + viewport.height) / DIFF_ROW_HEIGHT) + DIFF_ROW_OVERSCAN);
  const scrollToIndex = useCallback((index: number, behavior: ScrollBehavior = 'smooth') => {
    const element = viewportRef.current;
    if (!element) return;
    const top = Math.max(0, Math.min(index * DIFF_ROW_HEIGHT - (element.clientHeight - DIFF_ROW_HEIGHT) / 2,
      rowCount * DIFF_ROW_HEIGHT - element.clientHeight));
    element.scrollTo({ top, behavior });
  }, [rowCount]);
  useLayoutEffect(() => {
    const element = viewportRef.current;
    if (element) element.scrollTop = 0;
  }, [resetKey]);
  return { viewportRef, start, end, scrollToIndex };
}

function DiffRowsSpacer({ rows }: { rows: number }) {
  return rows > 0 ? <div className="agent-diff-virtual-spacer" aria-hidden="true" style={{ height: rows * DIFF_ROW_HEIGHT }}/> : null;
}

export function VirtualUnifiedDiff({ lines, path, inlineRanges, changeIndexes, resetKey, rootRef, onWheelCapture, onDoubleClick, onReachEnd }: {
  lines: GitDiffLine[] | Array<{ kind: 'context' | 'addition' | 'deletion'; text: string; oldLine?: number; newLine?: number }>;
  path: string;
  inlineRanges: Map<number, DiffTextRange[]>;
  changeIndexes: number[];
  resetKey: string;
  rootRef: React.RefObject<HTMLElement | null>;
  onWheelCapture?: (event: ReactWheelEvent<HTMLElement>) => void;
  onDoubleClick?: (line: number) => void;
  onReachEnd?: () => void;
}) {
  const { viewportRef, start, end, scrollToIndex } = useDiffRowWindow(lines.length, resetKey);
  const navigationIndex = useRef<number | null>(null);
  useEffect(() => {
    const element = rootRef.current;
    if (!element) return;
    const navigate = (event: Event) => {
      const index = Number((event as CustomEvent<number>).detail);
      if (Number.isFinite(index)) {
        navigationIndex.current = index;
        scrollToIndex(index, 'auto');
      }
    };
    element.addEventListener('diff-navigate', navigate);
    return () => element.removeEventListener('diff-navigate', navigate);
  }, [rootRef, scrollToIndex]);
  useLayoutEffect(() => {
    const index = navigationIndex.current;
    if (index === null) return;
    const target = rootRef.current?.querySelector<HTMLElement>(`[data-diff-change-index="${index}"]`);
    if (!target) return;
    navigationIndex.current = null;
    target.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }, [end, rootRef, start]);
  return <div ref={viewportRef} className="agent-diff-unified agent-diff-virtual-viewport" onWheelCapture={onWheelCapture} onScroll={event => {
    const element = event.currentTarget;
    if (element.scrollHeight - element.scrollTop - element.clientHeight < 900) onReachEnd?.();
  }}>
    <DiffRowsSpacer rows={start}/>
    {lines.slice(start, end).map((line, offset) => {
      const index = start + offset;
      return <div className={`agent-diff-line ${line.kind}`} data-diff-change-index={changeIndexes.includes(index) ? index : undefined} key={`${line.oldLine ?? ''}:${line.newLine ?? ''}:${index}`} onDoubleClick={() => onDoubleClick?.(index)}><i>{line.oldLine ?? line.newLine ?? ''}</i><strong>{line.kind === 'addition' ? '+' : line.kind === 'deletion' ? '-' : ' '}</strong><HighlightedDiffCode path={path} value={line.text || ' '} ranges={inlineRanges.get(index)}/></div>;
    })}
    <DiffRowsSpacer rows={lines.length - end}/>
    <div className="agent-diff-scroll-end-spacer" aria-hidden="true"/>
  </div>;
}

function SplitDiffScrollRail({ side, viewportId, height, scrollHeight, scrollTop, marks, onScrollTo }: {
  side: 'before' | 'after';
  viewportId: string;
  height: number;
  scrollHeight: number;
  scrollTop: number;
  marks: MeasuredDiffMark[];
  onScrollTo: (top: number) => void;
}) {
  const thumbRef = useRef<HTMLDivElement>(null);
  const dragOffset = useRef(0);
  const maxTop = Math.max(0, scrollHeight - height);
  const thumbHeight = Math.min(height, Math.max(24, height * height / (scrollHeight || 1)));
  const travel = height - thumbHeight;
  const thumbTop = maxTop > 0 ? Math.min(1, scrollTop / maxTop) * travel : 0;
  const dragTo = (y: number, track: HTMLDivElement) => {
    if (travel > 0) onScrollTo((y - track.getBoundingClientRect().top - dragOffset.current) / travel * maxTop);
  };
  return <div className={`agent-diff-scroll-rail ${side}`} onWheel={event => {
    event.stopPropagation();
    const scale = event.deltaMode === 1 ? 18 : event.deltaMode === 2 ? height : 1;
    onScrollTo(scrollTop + event.deltaY * scale);
  }}>
    <div className="agent-diff-scroll-track" onPointerDown={event => {
      if (event.button !== 0 || travel <= 0) return;
      event.preventDefault();
      const track = event.currentTarget;
      const onThumb = event.target === thumbRef.current;
      dragOffset.current = onThumb ? event.clientY - track.getBoundingClientRect().top - thumbTop : thumbHeight / 2;
      track.setPointerCapture(event.pointerId);
      thumbRef.current?.focus({ preventScroll: true });
      if (!onThumb) dragTo(event.clientY, track);
    }} onPointerMove={event => {
      if (event.currentTarget.hasPointerCapture(event.pointerId)) dragTo(event.clientY, event.currentTarget);
    }}>
      {maxTop > 0 && <div ref={thumbRef} className="agent-diff-scroll-thumb" role="scrollbar" tabIndex={0}
        aria-label={side === 'before' ? '修改前垂直滚动' : '修改后垂直滚动'}
        aria-controls={viewportId} aria-orientation="vertical" aria-valuemin={0} aria-valuemax={Math.round(maxTop)}
        aria-valuenow={Math.round(Math.min(maxTop, scrollTop))}
        style={{ top: thumbTop, height: thumbHeight }} onKeyDown={event => {
          const targets: Record<string, number> = {
            ArrowUp: scrollTop - 18, ArrowDown: scrollTop + 18,
            PageUp: scrollTop - height, PageDown: scrollTop + height, Home: 0, End: maxTop,
          };
          if (!Object.hasOwn(targets, event.key)) return;
          event.preventDefault();
          event.stopPropagation();
          onScrollTo(targets[event.key]);
        }}/>}
    </div>
    <div className="agent-diff-scroll-marks">
      {marks.map(mark => {
        const center = (mark.top + mark.bottom) / 2;
        const size = Math.min(height, Math.max(3, (mark.bottom - mark.top) / scrollHeight * height));
        const top = Math.max(0, Math.min(height - size, center / scrollHeight * height - size / 2));
        const label = `定位${diffMarkLabels[mark.kind]}`;
        return <button type="button" key={mark.start} className={`agent-diff-scroll-mark ${mark.kind}`}
          title={label} aria-label={label} style={{ top, height: size }}
          onClick={() => onScrollTo(center - height / 2)}/>;
      })}
    </div>
  </div>;
}

/** Both vertical rails control one native viewport; the bottom bar moves only code. */
export function SharedSplitDiff({ before, after, resetKey, marks, rootRef, onReachEnd }: {
  before: ReactNode[]; after: ReactNode[]; resetKey: string; marks: SplitDiffMark[]; rootRef?: React.RefObject<HTMLElement | null>; onReachEnd?: () => void;
}) {
  const viewportId = useId();
  const splitRootRef = useRef<HTMLDivElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const beforeRef = useRef<HTMLDivElement>(null);
  const scrollbarRef = useRef<HTMLDivElement>(null);
  const [scrollbarWidth, setScrollbarWidth] = useState(0);
  const [scrollTop, setScrollTop] = useState(0);
  const [layout, setLayout] = useState<{ height: number; scrollHeight: number; marks: MeasuredDiffMark[] }>({ height: 0, scrollHeight: 0, marks: [] });
  const rowCount = Math.max(before.length, after.length);
  const [rowWindow, setRowWindow] = useState({ start: 0, end: Math.min(rowCount, 64) });
  const navigationIndex = useRef<number | null>(null);
  const scrollTo = (top: number) => {
    const viewport = viewportRef.current;
    if (viewport) viewport.scrollTop = Math.max(0, Math.min(top, viewport.scrollHeight - viewport.clientHeight));
  };
  const applyOffset = useCallback((scrollLeft: number) => {
    viewportRef.current?.querySelectorAll<HTMLElement>('.agent-diff-split-code-content').forEach(content => {
      content.style.setProperty('--agent-diff-code-offset', `-${scrollLeft}px`);
    });
  }, []);
  const measureScrollbar = useCallback(() => {
    const viewport = viewportRef.current;
    const scrollbar = scrollbarRef.current;
    if (!viewport || !scrollbar) return;
    const lines = viewport.querySelectorAll<HTMLElement>('.agent-diff-line:not(.empty)');
    // The gutter is deliberately fixed while only the code cell moves.  The
    // scroll range must therefore be calculated from each code cell's actual
    // visible width, not from the entire half-pane; otherwise it reaches its
    // end one gutter-width before a long line is fully revealed.
    let maxOffset = 0;
    for (const line of lines) {
      const code = line.querySelector<HTMLElement>('code');
      if (!code) continue;
      const visibleCodeWidth = Math.max(0, line.clientWidth - code.offsetLeft);
      maxOffset = Math.max(maxOffset, code.scrollWidth - visibleCodeWidth);
    }
    setScrollbarWidth(Math.ceil(scrollbar.clientWidth + maxOffset));
  }, []);
  useLayoutEffect(() => {
    const viewport = viewportRef.current;
    const scrollbar = scrollbarRef.current;
    if (!viewport || !scrollbar) return;
    viewport.scrollTop = 0;
    scrollbar.scrollLeft = 0;
    applyOffset(0);
  }, [applyOffset, resetKey]);
  const updateRowWindow = useCallback(() => {
    const viewport = viewportRef.current;
    if (!viewport) return;
    const start = Math.max(0, Math.floor(viewport.scrollTop / DIFF_ROW_HEIGHT) - DIFF_ROW_OVERSCAN);
    const end = Math.min(rowCount, Math.ceil((viewport.scrollTop + viewport.clientHeight) / DIFF_ROW_HEIGHT) + DIFF_ROW_OVERSCAN);
    setRowWindow(current => current.start === start && current.end === end ? current : { start, end });
  }, [rowCount]);
  useEffect(() => {
    const navigate = (event: Event) => {
      const index = Number((event as CustomEvent<number>).detail);
      const viewport = viewportRef.current;
      if (!viewport || !Number.isFinite(index)) return;
      navigationIndex.current = index;
      viewport.scrollTop = Math.max(0, index * DIFF_ROW_HEIGHT - (viewport.clientHeight - DIFF_ROW_HEIGHT) / 2);
      updateRowWindow();
    };
    const root = rootRef?.current ?? splitRootRef.current;
    root?.addEventListener('diff-navigate', navigate);
    return () => root?.removeEventListener('diff-navigate', navigate);
  }, [rootRef, updateRowWindow, resetKey]);
  useLayoutEffect(() => {
    const viewport = viewportRef.current;
    const scrollbar = scrollbarRef.current;
    const before = beforeRef.current;
    if (!viewport || !scrollbar || !before) return;
    const measure = () => {
      const height = viewport.clientHeight;
      if (!height) return;
      updateRowWindow();
      measureScrollbar();
      setScrollTop(viewport.scrollTop);
      setLayout({ height, scrollHeight: viewport.scrollHeight, marks: marks.map(mark => ({
        ...mark,
        top: 32 + mark.start * DIFF_ROW_HEIGHT,
        bottom: 32 + (mark.end + 1) * DIFF_ROW_HEIGHT,
      })) });
      const targetIndex = navigationIndex.current;
      if (targetIndex !== null) {
        const target = Array.from(before.children).find(child => (child as HTMLElement).dataset.diffChangeIndex === String(targetIndex)) as HTMLElement | undefined;
        if (target) {
          navigationIndex.current = null;
          target.scrollIntoView({ block: 'center', behavior: 'smooth' });
        }
      }
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(viewport);
    observer.observe(scrollbar);
    observer.observe(before);
    return () => observer.disconnect();
  }, [marks, measureScrollbar, resetKey, updateRowWindow]);
  const scrollSplitCode = (event: ReactWheelEvent<HTMLDivElement>) => {
    const viewport = viewportRef.current;
    const scrollbar = scrollbarRef.current;
    if (!viewport || !scrollbar) return;
    const horizontalDelta = event.deltaX || (event.shiftKey ? event.deltaY : 0);
    if (horizontalDelta) {
      event.preventDefault();
      event.stopPropagation();
      const maxLeft = Math.max(0, scrollbar.scrollWidth - scrollbar.clientWidth);
      scrollbar.scrollLeft = Math.min(maxLeft, Math.max(0, scrollbar.scrollLeft + horizontalDelta));
      applyOffset(scrollbar.scrollLeft);
      return;
    }
    const maxTop = Math.max(0, viewport.scrollHeight - viewport.clientHeight);
    const reachesVerticalBoundary = (event.deltaY < 0 && viewport.scrollTop <= 0)
      || (event.deltaY > 0 && viewport.scrollTop >= maxTop - 1);
    event.stopPropagation();
    if (reachesVerticalBoundary) {
      event.preventDefault();
      viewport.scrollTop = Math.min(maxTop, Math.max(0, viewport.scrollTop + event.deltaY));
    }
  };
  const beforeRows = before.slice(rowWindow.start, rowWindow.end).map((node, index) => <Fragment key={rowWindow.start + index}>{node}</Fragment>);
  const afterRows = after.slice(rowWindow.start, rowWindow.end).map((node, index) => <Fragment key={rowWindow.start + index}>{node}</Fragment>);
  return <div ref={splitRootRef} className="agent-diff-split">
    <div className="agent-diff-split-body">
      <SplitDiffScrollRail side="before" viewportId={viewportId} {...layout} scrollTop={scrollTop} onScrollTo={scrollTo}/>
      <div id={viewportId} ref={viewportRef} className="agent-diff-split-viewport" onWheelCapture={scrollSplitCode}
        onScroll={event => {
          const element = event.currentTarget;
          setScrollTop(element.scrollTop);
          updateRowWindow();
          if (element.scrollHeight - element.scrollTop - element.clientHeight < 900) onReachEnd?.();
        }}>
        <div className="agent-diff-split-content" style={{ height: rowCount * DIFF_ROW_HEIGHT + 32 }}>
          <div className="agent-diff-before agent-diff-split-pane"><header>修改前</header><div ref={beforeRef} className="agent-diff-split-code-content"><DiffRowsSpacer rows={rowWindow.start}/>{beforeRows}<DiffRowsSpacer rows={rowCount - rowWindow.end}/></div></div>
          <div className="agent-diff-split-pane"><header>修改后</header><div className="agent-diff-split-code-content"><DiffRowsSpacer rows={rowWindow.start}/>{afterRows}<DiffRowsSpacer rows={rowCount - rowWindow.end}/></div></div>
        </div>
        <div className="agent-diff-scroll-end-spacer" aria-hidden="true"/>
      </div>
      <SplitDiffScrollRail side="after" viewportId={viewportId} {...layout} scrollTop={scrollTop} onScrollTo={scrollTo}/>
    </div>
    <div ref={scrollbarRef} className="agent-diff-split-scrollbar" aria-label="同步查看两侧被截断的代码" onScroll={event => applyOffset(event.currentTarget.scrollLeft)}><div style={{ width: scrollbarWidth }}/></div>
  </div>;
}

export function DiffChangeNavigation({ rootRef, resetKey, changeIndexes }: { rootRef: React.RefObject<HTMLElement | null>; resetKey: string; changeIndexes: number[] }) {
  const activeChange = useRef(-1);
  useEffect(() => { activeChange.current = -1; }, [resetKey]);
  const move = (direction: -1 | 1) => {
    if (!changeIndexes.length) return;
    activeChange.current = (activeChange.current + direction + changeIndexes.length) % changeIndexes.length;
    const target = rootRef.current?.querySelector<HTMLElement>(`[data-diff-change-index="${changeIndexes[activeChange.current]}"]`);
    if (!target) {
      rootRef.current?.dispatchEvent(new CustomEvent('diff-navigate', { detail: changeIndexes[activeChange.current] }));
      requestAnimationFrame(() => rootRef.current?.querySelector<HTMLElement>(`[data-diff-change-index="${changeIndexes[activeChange.current]}"]`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }));
      return;
    }
    target?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  };
  return <div className="agent-diff-change-navigation" aria-label="改动位置导航">
    <button type="button" aria-label="上一处改动" title="上一处改动" disabled={!changeIndexes.length} onClick={() => move(-1)}><ArrowUp size={14}/></button>
    <button type="button" aria-label="下一处改动" title="下一处改动" disabled={!changeIndexes.length} onClick={() => move(1)}><ArrowDown size={14}/></button>
  </div>;
}


/** Native unified patches share the same renderer in Git and capability reviews. */
export function FileDiff({ path, patch, unavailable = false }: { path: string; patch: string; unavailable?: boolean }) {
  const [mode, setMode] = useState<'unified' | 'split'>('split');
  const rootRef = useRef<HTMLElement>(null);
  const lines = useMemo(() => gitDiffLines(patch), [patch]);
  const rows = useMemo(() => splitDiffRows(lines, (previous, next) => previous.hunk !== next.hunk), [lines]);
  const lineEndingOnly = useMemo(() => gitDiffIsLineEndingOnly(lines), [lines]);
  const marks = useMemo(() => splitDiffMarks(rows), [rows]);
  const inlineRanges = useMemo(() => diffInlineRanges(rows), [rows]);
  const changes = diffChangeStartIndexes(lines);
  const resetKey = `${path}:${patch}`;
  const render = (entry: SplitDiffRow<GitDiffLine>['before'], side: 'before' | 'after', index: number) => {
    if (!entry) return <div key={index} className="agent-diff-line empty" aria-hidden="true"/>;
    return <div key={index} className={`agent-diff-line ${entry.line.kind}`} data-diff-change-index={changes.includes(entry.index) ? entry.index : undefined}><i>{(side === 'before' ? entry.line.oldLine : entry.line.newLine) ?? ''}</i><HighlightedDiffCode path={path} value={entry.line.text || ' '} ranges={inlineRanges.get(entry.index)}/></div>;
  };
  return <section className="agent-git-file-diff-review capability-file-diff" ref={rootRef}>
    <header><span>上一版本 → 当前版本{lineEndingOnly && <small>仅行尾格式变化（CRLF/LF）</small>}</span><div className="agent-changes-diff-actions"><DiffChangeNavigation rootRef={rootRef} resetKey={resetKey} changeIndexes={changes}/><div className="agent-diff-mode"><button type="button" className={mode === 'unified' ? 'active' : ''} onClick={() => setMode('unified')}>统一</button><button type="button" className={mode === 'split' ? 'active' : ''} onClick={() => setMode('split')}>并排</button></div></div></header>
    {unavailable ? <div className="capability-package-empty">二进制或大文件不支持行级对比，可下载两版查看。</div> : !lines.length ? <div className="capability-package-empty">文件内容相同</div> : mode === 'unified'
      ? <VirtualUnifiedDiff lines={lines} path={path} inlineRanges={inlineRanges} changeIndexes={changes} resetKey={resetKey} rootRef={rootRef}/>
      : <SharedSplitDiff rootRef={rootRef} resetKey={resetKey} marks={marks} before={rows.map((row, index) => render(row.before, 'before', index))} after={rows.map((row, index) => render(row.after, 'after', index))}/>}
  </section>;
}
