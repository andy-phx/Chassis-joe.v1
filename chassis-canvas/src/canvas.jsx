import { useEffect, useRef, useState } from './shim/react.js';
import { Background, Controls, MiniMap, ReactFlow, ReactFlowProvider, useEdgesState, useNodesInitialized, useNodesState, useReactFlow, Panel } from './shim/xyflow.js';
import { ArrowNode, NOTE_COLORS, NOTE_SIZE, StickyNode, arrowBox, itemGraph } from './items.jsx';
import { CardNode, MiniNode, VentureNode } from './nodes.jsx';
import { growOverview } from './tree.js';
import { place, roundViewport } from './place.js';
import { flickedOff } from './records.js';

const NO_ITEMS = [];
const nodeTypes = { venture: VentureNode, card: CardNode, mini: MiniNode, sticky: StickyNode, arrow: ArrowNode };
const FIT_PADDING = { top: '24px', left: '24px', right: '210px', bottom: '150px' };

function rememberZoom(zoom) {
  document.querySelector('[data-testid="command-canvas"]')?.style.setProperty('--canvas-zoom', String(zoom || 1));
}

function fit(flow) {
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const phone = matchMedia('(max-width: 375px)').matches;
  const padding = phone ? { top: '12px', left: '12px', right: '12px', bottom: '12px' } : FIT_PADDING;
  flow.fitView({ duration: reduce ? 0 : 250, padding, minZoom: phone ? 0.5 : 0.1, maxZoom: phone ? 1 : 0.9 });
  rememberZoom(flow.getViewport().zoom);
}

function styleEdge(edge) {
  const blocking = Boolean(edge.data?.blocking);
  const parent = edge.data?.kind === 'parent';
  return { ...edge, type: 'smoothstep',
    style: { stroke: blocking ? 'var(--red)' : parent ? 'var(--slate)' : 'var(--cyan)', strokeWidth: blocking ? 2.5 : 2,
      strokeDasharray: parent ? undefined : '6 6' },
    labelStyle: { fill: 'var(--red)', fontWeight: 600 },
    labelBgStyle: { fill: 'var(--panel)', fillOpacity: 0.92 }, labelBgPadding: [4, 2], labelBgBorderRadius: 4 };
}

function bind(node, actions) {
  return { ...node, data: { ...node.data, writes: actions.current.writes, canEdit: actions.current.canEdit,
    onOpen: id => actions.current.onOpen(id),
    onHide: node.data?.tree ? undefined : id => actions.current.onHide?.(id),
    onToggle: id => actions.current.onToggle?.(id),
    onAdd: actions.current.onAdd ? record => actions.current.onAdd(record) : undefined,
    onEdit: record => actions.current.canEdit && actions.current.onEdit(record),
    onHover: (record, rect) => actions.current.onHover(record, rect),
    onClear: () => actions.current.onClear() } };
}

function Surface({ model, layout, writes, canEdit, onLayout, onOpen, onEdit, onHover, onClear, onHide, onLink, onToggle, onAdd, fitSignal, onPausedMove,
  items = NO_ITEMS, scope = 'board', onItemAdd, onItemUpdate, onItemRemove }) {
  const flow = useReactFlow();
  const pressedCard = useRef(null);
  const actions = useRef({});
  actions.current = { onOpen, onEdit, onHover, onClear, onHide, onToggle, onAdd, writes, canEdit };
  const dragging = useRef(new Set()), clickTimer = useRef(0);
  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);
  const measured = useNodesInitialized();
  const framed = useRef(false);
  const [tool, setTool] = useState(null), [draft, setDraft] = useState(null);
  const itemActs = useRef({});
  itemActs.current = { canEdit, update: (item, changes) => onItemUpdate?.(item, changes), remove: item => onItemRemove?.(item) };
  const fitted = useRef(0);
  useEffect(() => {
    let placed = place(model.nodes, model.edges, layout.positions || {}), extra = [];
    if (model.tree) { const grown = growOverview(placed, model.tree.ventures, model.tree.expanded); placed = grown.nodes; extra = grown.edges; }
    const board = itemGraph(items, scope, placed.map(node => node.id), { canEdit,
      update: (item, changes) => itemActs.current.update(item, changes), remove: item => itemActs.current.remove(item) });
    if (draft) board.nodes.push({ id: 'arrow:draft', type: 'arrow', position: { x: arrowBox(draft).x, y: arrowBox(draft).y }, draggable: false, selectable: false,
      zIndex: 3, data: { id: 'draft', item: draft, canEdit: false, board: true, onChange() {}, onRemove() {} } });
    const next = [...placed.map(node => bind(node, actions)), ...board.nodes];
    setNodes(current => {
      const at = Object.fromEntries(current.map(node => [node.id, node]));
      // keep the measured size so React Flow does not hide the node (visibility:hidden) until it re-measures;
      // keep the position only for the card being dragged, so open trees can push their neighbours aside
      return next.map(node => at[node.id] ? { ...node, measured: at[node.id].measured,
        selected: at[node.id].selected, position: dragging.current.has(node.id) ? at[node.id].position : node.position } : node);
    });
    setEdges(current => { const was = Object.fromEntries(current.map(edge => [edge.id, edge.selected]));
      return [...[...model.edges, ...extra].map(styleEdge), ...board.edges.map(edge => ({ ...edge, selected: was[edge.id] }))]; });
  }, [model, layout.positions, writes, canEdit, setNodes, setEdges, items, scope, draft]);
  // Delete or Backspace removes selected notes, arrows and connectors (never cards).
  useEffect(() => {
    function onKey(event) {
      if (!['Delete', 'Backspace'].includes(event.key) || !canEdit) return;
      if (event.target.closest?.('input, textarea, select, [contenteditable="true"]')) return;
      const gone = [...flow.getNodes().filter(n => n.selected && n.data?.board && n.data.item).map(n => n.data.item),
        ...flow.getEdges().filter(e => e.selected && e.data?.board).map(e => e.data.item)];
      if (!gone.length) return;
      event.preventDefault();
      gone.forEach(item => onItemRemove?.(item));
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [canEdit, flow, onItemRemove]);
  function addNote() {
    const pane = document.querySelector('[data-testid="command-canvas"] .react-flow')?.getBoundingClientRect();
    const mid = pane ? flow.screenToFlowPosition({ x: pane.left + pane.width / 2, y: pane.top + pane.height / 2 }) : { x: 0, y: 0 };
    const jitter = Math.round(Math.random() * 40 - 20);
    onItemAdd?.({ kind: 'note', x: Math.round(mid.x - NOTE_SIZE.w / 2 + jitter), y: Math.round(mid.y - NOTE_SIZE.h / 2 + jitter),
      w: NOTE_SIZE.w, h: NOTE_SIZE.h, text: '', color: NOTE_COLORS[0] });
  }
  // Arrow tool: the next left drag on empty space draws an arrow.
  function drawArrow(event) {
    if (tool !== 'arrow' || event.button !== 0 || !event.target.closest('.react-flow__pane') || event.target.closest('.react-flow__node')) return false;
    event.preventDefault(); event.stopPropagation();
    if (event.type !== 'pointerdown') return true;
    const start = flow.screenToFlowPosition({ x: event.clientX, y: event.clientY });
    let last = { x1: start.x, y1: start.y, x2: start.x, y2: start.y };
    const move = e => { const p = flow.screenToFlowPosition({ x: e.clientX, y: e.clientY }); last = { ...last, x2: p.x, y2: p.y }; setDraft(last); };
    const up = () => {
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); window.removeEventListener('pointercancel', up);
      setDraft(null); setTool(null);
      if (Math.hypot(last.x2 - last.x1, last.y2 - last.y1) > 12) onItemAdd?.({ kind: 'arrow', ...Object.fromEntries(Object.entries(last).map(([k, v]) => [k, Math.round(v)])) });
    };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up); window.addEventListener('pointercancel', up);
    return true;
  }
  function connect(connection) {
    const linkish = [connection.sourceHandle, connection.targetHandle].some(h => String(h || '').startsWith('c-'));
    if (!linkish) { onLink?.(connection); return; }
    if (!canEdit || connection.source === connection.target) return;
    const side = (h, fallback) => String(h || '').startsWith('c-') ? h : fallback;
    onItemAdd?.({ kind: 'link', source: connection.source, target: connection.target,
      sourceHandle: side(connection.sourceHandle, 'c-right'), targetHandle: side(connection.targetHandle, 'c-left') });
  }
  function boardDrop(node) {
    const item = node.data?.item;
    if (!item) return;
    if (item.kind === 'note') onItemUpdate?.(item, { x: Math.round(node.position.x), y: Math.round(node.position.y) });
    if (item.kind === 'arrow') { const box = arrowBox(item), dx = Math.round(node.position.x - box.x), dy = Math.round(node.position.y - box.y);
      if (dx || dy) onItemUpdate?.(item, { x1: item.x1 + dx, y1: item.y1 + dy, x2: item.x2 + dx, y2: item.y2 + dy }); }
  }
  useEffect(() => () => clearTimeout(clickTimer.current), []);
  useEffect(() => {
    if (!measured || !nodes.length || framed.current) return undefined;
    let cancel = false;
    document.fonts.ready.then(() => {
      if (cancel || framed.current) return;
      framed.current = true;
      fit(flow);
    });
    return () => { cancel = true; };
  }, [measured, nodes.length, flow]);
  useEffect(() => {
    if (!fitSignal || fitted.current === fitSignal || nodes.length !== model.nodes.length) return undefined;
    fitted.current = fitSignal;
    const frame = requestAnimationFrame(() => fit(flow));
    return () => cancelAnimationFrame(frame);
  }, [fitSignal, nodes.length, model.nodes.length, flow]);
  useEffect(() => {
    const onResize = () => { if (framed.current) fit(flow); };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [flow]);
  useEffect(() => {
    const pane = document.querySelector('[data-testid="command-canvas"]');
    if (!pane) return undefined;
    const quiet = () => pane.querySelectorAll('.react-flow__attribution, .react-flow__attribution a').forEach(node => { node.tabIndex = -1; });
    quiet();
    const observer = new MutationObserver(quiet);
    observer.observe(pane, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, []);
  function trackPausedPress(event) {
    if (!event.isPrimary) return;
    const card = event.target.closest('[data-record-id]');
    const control = event.target.closest('button, .react-flow__handle');
    pressedCard.current = writes && !canEdit && !event.button && card && !control ? event.nativeEvent : null;
  }
  function announcePausedPan(event) {
    const start = pressedCard.current;
    if (!start || canEdit || event.pointerId !== start.pointerId || event.buttons !== 1) return;
    if (start.clientX === event.clientX && start.clientY === event.clientY) return;
    pressedCard.current = null;
    onPausedMove();
  }
  function publish(nextNodes, viewport) {
    const kept = nextNodes.filter(node => !node.data?.tree && !node.data?.board);
    if (!kept.length && !viewport) return;
    onLayout(kept.map(node => ({ id: node.id, position: node.position })), roundViewport(viewport || flow.getViewport()));
  }
  function follow(node, group) {
    const roots = Object.fromEntries((group?.length ? group : [node]).filter(n => n.type === 'venture').map(n => [n.id, n.position]));
    if (!Object.keys(roots).length) return;
    setNodes(current => current.map(item => roots[item.data?.root] && item.data?.offset
      ? { ...item, position: { x: roots[item.data.root].x + item.data.offset.x, y: roots[item.data.root].y + item.data.offset.y } } : item));
  }
  // Ctrl + drag pans the board (left drag now draws a selection box; the middle button and Space + drag also pan).
  function ctrlPan(event) {
    if (!event.ctrlKey || event.button !== 0 || event.target.closest('button, input, textarea, select, .react-flow__minimap')) return false;
    event.preventDefault(); event.stopPropagation();
    if (event.type !== 'pointerdown') return true;
    const start = { x: event.clientX, y: event.clientY, view: flow.getViewport() };
    const move = e => flow.setViewport({ x: start.view.x + e.clientX - start.x, y: start.view.y + e.clientY - start.y, zoom: start.view.zoom });
    const up = () => {
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); window.removeEventListener('pointercancel', up);
      publish([], flow.getViewport());
    };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up); window.addEventListener('pointercancel', up);
    return true;
  }
  function clicked(event, node) {
    if (node.data?.board || event.target.closest('button, .react-flow__handle')) return;
    if (event.ctrlKey || event.shiftKey || event.metaKey) return;
    if (matchMedia('(max-width: 375px)').matches && node.type === 'card') return;
    const data = node.data;
    clearTimeout(clickTimer.current);
    if (node.type === 'venture') {
      // wait a beat so a double-click opens the venture instead of the editor
      clickTimer.current = setTimeout(() => { if (canEdit) actions.current.onEdit(data); }, 240);
      return;
    }
    if (canEdit) actions.current.onEdit(data);
  }
  function doubled(event, node) {
    if (event.target.closest('button, .react-flow__handle')) return;
    clearTimeout(clickTimer.current);
    if (node.type === 'venture') actions.current.onOpen(node.id);
    else if (node.data?.tree && node.data.root) actions.current.onOpen(node.data.root);
  }
  function dropped(event, node, next) {
    (next || [node]).filter(n => n.data?.board).forEach(boardDrop);
    if (node.data?.board) { publish((next || []).filter(n => !n.data?.board)); return; }
    const pane = document.querySelector('.react-flow')?.getBoundingClientRect();
    const point = { x: event.clientX, y: event.clientY };
    if (pane && flickedOff(point, pane)) onHide?.(node.id);
    else publish(next);
  }
  return (
    <ReactFlow nodes={nodes} edges={edges} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} nodeTypes={nodeTypes}
      onPointerDownCapture={event => { if (!ctrlPan(event) && !drawArrow(event)) trackPausedPress(event); }}
      onMouseDownCapture={event => { if (!ctrlPan(event)) drawArrow(event); }}
      onContextMenuCapture={event => { if (event.ctrlKey) event.preventDefault(); }}
      onPointerMoveCapture={announcePausedPan}
      onPointerCancelCapture={() => { pressedCard.current = null; }}
      onPointerUpCapture={() => { pressedCard.current = null; }}
      onNodeDragStart={(_, node, group) => { dragging.current = new Set((group?.length ? group : [node]).map(n => n.id)); clearTimeout(clickTimer.current); }}
      onNodeDrag={(_, node, group) => follow(node, group)}
      onNodeDragStop={(event, node, next) => { dragging.current = new Set(); follow(node, next); dropped(event, node, next); }}
      onNodeClick={clicked}
      onNodeDoubleClick={doubled}
      zoomOnDoubleClick={false}
      onMove={(_, viewport) => rememberZoom(viewport.zoom)}
      onMoveEnd={(_, viewport) => { rememberZoom(viewport.zoom); publish([], viewport); }}
      minZoom={matchMedia('(max-width: 375px)').matches ? 0.5 : 0.1} maxZoom={4}
      nodesDraggable={canEdit && !matchMedia('(max-width: 375px)').matches} nodesConnectable={canEdit} connectionMode="loose" deleteKeyCode={null} panOnScroll fitView={false}
      selectionOnDrag={tool !== 'arrow'} panOnDrag={[1]} selectionMode="partial" multiSelectionKeyCode={['Shift', 'Meta']}
      nodesFocusable={false} edgesFocusable={false} tabIndex={-1}
      onConnect={connect}
      connectionLineStyle={{ stroke: '#5A6B7E', strokeWidth: 2.5 }}
      colorMode={window.chassisTheme() === 'light' ? 'light' : 'dark'}
      proOptions={{ hideAttribution: false }}>
      <Background gap={48} color="var(--line)" />
      {canEdit && onItemAdd ? <Panel position="bottom-left" className="board-tools">
        <button type="button" className="btn ghost small" onClick={addNote}>+ Note</button>
        <button type="button" className={`btn ghost small${tool === 'arrow' ? ' on' : ''}`} aria-pressed={tool === 'arrow'}
          onClick={() => setTool(current => current === 'arrow' ? null : 'arrow')}>{tool === 'arrow' ? 'Drag to draw' : '↗ Arrow'}</button>
      </Panel> : null}
      <Controls showInteractive={false} />
      <MiniMap pannable zoomable style={{ width: 180, height: 120 }} position="bottom-right" />
    </ReactFlow>
  );
}

export function Canvas(props) {
  return (
    <div className="flow-wrap" data-testid="command-canvas" data-task-count={props.model.nodes.filter(node => node.data?.kind === 'task').length}>
      <ReactFlowProvider>
        <Surface key={props.model.view} {...props} onHover={props.onHover} onClear={props.onClear} />
      </ReactFlowProvider>
    </div>
  );
}
