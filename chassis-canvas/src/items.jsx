// Board items drawn on the canvas next to the cards: sticky notes, free arrows, and connectors between cards.
// Stored in the board_items collection, one doc each, tagged with the view they belong to:
//   {id, kind: 'note'|'arrow'|'link', scope: 'board' | <venture id>, ...shape fields, version, created_at, updated_at}
//   note:  x, y, w, h, text, color      arrow: x1, y1, x2, y2      link: source, target, sourceHandle, targetHandle
import { useEffect, useLayoutEffect, useRef, useState } from './shim/react.js';
import { Handle, NodeResizer, Position, useReactFlow } from './shim/xyflow.js';

export const NOTE_COLORS = ['#FFE58F', '#FFC2D4', '#C3F0B0', '#BFE3FF', '#E2D4FF'];
export const NOTE_SIZE = { w: 220, h: 160 };
const PAD = 24;
const LINK = '#5A6B7E';

// Four connector dots, one per side. They come after a card's own handles so its tree and dependency lines keep using those.
export function Connectors({ on = true }) {
  if (!on) return null;
  return <>{[['c-top', Position.Top], ['c-right', Position.Right], ['c-bottom', Position.Bottom], ['c-left', Position.Left]]
    .map(([id, position]) => <Handle key={id} id={id} type="source" position={position} className="conn-handle nodrag" tabIndex={-1} />)}</>;
}

export function StickyNode({ data, selected }) {
  const [editing, setEditing] = useState(false), [text, setText] = useState(data.text || '');
  const box = useRef(null), wrap = useRef(null), measure = useRef(null);
  const [size, setSize] = useState(15);
  useEffect(() => { if (!editing) setText(data.text || ''); }, [data.text, editing]);
  // Fit the text to the note: the biggest font size at which the whole text fits, refit on resize and as you type.
  useLayoutEffect(() => {
    const el = wrap.current, m = measure.current;
    if (!el || !m) return undefined;
    const fit = () => {
      if (!text.trim()) { setSize(15); return; }
      const room = { w: el.clientWidth - 28, h: el.clientHeight - 24 };
      let lo = 10, hi = 160, best = 10;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        m.style.fontSize = `${mid}px`;
        if (m.scrollHeight <= room.h && m.scrollWidth <= room.w) { best = mid; lo = mid + 1; } else hi = mid - 1;
      }
      setSize(best);
    };
    fit();
    const watch = new ResizeObserver(fit);
    watch.observe(el);
    return () => watch.disconnect();
  }, [text]);
  useEffect(() => { if (editing) box.current?.focus(); }, [editing]);
  function done() { setEditing(false); if (text !== (data.text || '')) data.onChange({ text }); }
  return (
    <div ref={wrap} className={`sticky${selected ? ' on' : ''}`} style={{ background: data.color || NOTE_COLORS[0], '--fit': `${size}px` }}
      onDoubleClick={event => { if (!data.canEdit) return; event.stopPropagation(); setEditing(true); }}>
      <NodeResizer isVisible={Boolean(selected && data.canEdit)} minWidth={120} minHeight={80} lineClassName="sticky-resize" handleClassName="sticky-grip"
        onResizeEnd={(_, size) => data.onChange({ x: size.x, y: size.y, w: size.width, h: size.height })} />
      <p ref={measure} className="sticky-measure" aria-hidden="true">{text}</p>
      {editing ? <textarea ref={box} className="nodrag nopan nowheel" value={text} aria-label="Sticky note text"
        onChange={event => setText(event.target.value)} onBlur={done}
        onKeyDown={event => { event.stopPropagation(); if (event.key === 'Escape') { setText(data.text || ''); setEditing(false); } }} />
        : <p className={text ? '' : 'empty'}>{text || (data.canEdit ? 'Double-click to write' : '')}</p>}
      {selected && data.canEdit && !editing ? <div className="sticky-tools nodrag nopan">
        {NOTE_COLORS.map(color => <button key={color} type="button" className={`dot-btn${color === data.color ? ' on' : ''}`} style={{ background: color }}
          aria-label="Note color" onClick={event => { event.stopPropagation(); data.onChange({ color }); }} />)}
        <button type="button" className="x-btn" aria-label="Delete note" onClick={event => { event.stopPropagation(); data.onRemove(); }}>✕</button>
      </div> : null}
      <Connectors />
    </div>
  );
}

// Where an arrow node sits and how big it is, from its two ends.
export function arrowBox(item) {
  const x = Math.min(item.x1, item.x2) - PAD, y = Math.min(item.y1, item.y2) - PAD;
  return { x, y, w: Math.abs(item.x2 - item.x1) + PAD * 2, h: Math.abs(item.y2 - item.y1) + PAD * 2 };
}

export function ArrowNode({ data, selected, positionAbsoluteX, positionAbsoluteY }) {
  const flow = useReactFlow();
  const [ends, setEnds] = useState(null);
  const item = ends || data.item;
  const box = arrowBox(item);
  // while the node itself is dragged, draw from where it is now
  const ox = positionAbsoluteX ?? box.x, oy = positionAbsoluteY ?? box.y;
  const shift = ends ? { x: 0, y: 0 } : { x: ox - box.x, y: oy - box.y };
  const a = { x: item.x1 - box.x, y: item.y1 - box.y }, b = { x: item.x2 - box.x, y: item.y2 - box.y };
  function grab(which, event) {
    event.stopPropagation(); event.preventDefault();
    const base = { x1: data.item.x1 + shift.x, y1: data.item.y1 + shift.y, x2: data.item.x2 + shift.x, y2: data.item.y2 + shift.y };
    let last = base;
    const move = e => { const p = flow.screenToFlowPosition({ x: e.clientX, y: e.clientY });
      last = which === 1 ? { ...base, x1: p.x, y1: p.y } : { ...base, x2: p.x, y2: p.y }; setEnds(last); };
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
      setEnds(null); data.onChange(last); };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  }
  const id = `arrowhead-${data.id}`;
  return (
    <div className={`free-arrow${selected ? ' on' : ''}`} style={{ width: box.w, height: box.h }}>
      <svg width={box.w} height={box.h}>
        <defs><marker id={id} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M0 0 L10 5 L0 10 z" fill="currentColor" /></marker></defs>
        <line className="hit" x1={a.x} y1={a.y} x2={b.x} y2={b.y} />
        <line className="shaft" x1={a.x} y1={a.y} x2={b.x} y2={b.y} markerEnd={`url(#${id})`} />
      </svg>
      {selected && data.canEdit ? <>
        <span className="arrow-end nodrag nopan" style={{ left: a.x, top: a.y }} onPointerDown={event => grab(1, event)} />
        <span className="arrow-end nodrag nopan" style={{ left: b.x, top: b.y }} onPointerDown={event => grab(2, event)} />
        <button type="button" className="x-btn arrow-x nodrag nopan" style={{ left: (a.x + b.x) / 2, top: (a.y + b.y) / 2 }}
          aria-label="Delete arrow" onClick={event => { event.stopPropagation(); data.onRemove(); }}>✕</button>
      </> : null}
    </div>
  );
}

// Nodes and edges for the items in one view.
export function itemGraph(items, scope, nodeIds, act) {
  const nodes = [], edges = [];
  for (const item of items) {
    if (item.scope !== scope) continue;
    if (item.kind === 'note') nodes.push({ id: `note:${item.id}`, type: 'sticky', position: { x: item.x, y: item.y },
      width: item.w || NOTE_SIZE.w, height: item.h || NOTE_SIZE.h, style: { width: item.w || NOTE_SIZE.w, height: item.h || NOTE_SIZE.h },
      draggable: act.canEdit, zIndex: 2,
      data: { id: item.id, item, text: item.text, color: item.color, canEdit: act.canEdit, board: true,
        onChange: changes => act.update(item, changes), onRemove: () => act.remove(item) } });
    if (item.kind === 'arrow') { const box = arrowBox(item);
      nodes.push({ id: `arrow:${item.id}`, type: 'arrow', position: { x: box.x, y: box.y }, draggable: act.canEdit, zIndex: 3,
        data: { id: item.id, item, canEdit: act.canEdit, board: true,
          onChange: changes => act.update(item, changes), onRemove: () => act.remove(item) } }); }
  }
  const ids = new Set([...nodeIds, ...nodes.map(n => n.id)]);
  for (const item of items) {
    if (item.scope !== scope || item.kind !== 'link' || !ids.has(item.source) || !ids.has(item.target)) continue;
    edges.push({ id: `link:${item.id}`, source: item.source, target: item.target, sourceHandle: item.sourceHandle || 'c-right',
      targetHandle: item.targetHandle || 'c-left', type: 'default', zIndex: 1, data: { board: true, item },
      markerEnd: { type: 'arrowclosed', width: 18, height: 18, color: LINK },
      style: { stroke: LINK, strokeWidth: 2.5 } });
  }
  return { nodes, edges };
}
