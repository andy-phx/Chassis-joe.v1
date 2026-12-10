import { useEffect, useRef } from './shim/react.js';
import { Background, Controls, MiniMap, ReactFlow, ReactFlowProvider, useEdgesState, useNodesInitialized, useNodesState, useReactFlow } from './shim/xyflow.js';
import { CardNode, MiniNode, VentureNode } from './nodes.jsx';
import { growOverview } from './tree.js';
import { place, roundViewport } from './place.js';
import { flickedOff } from './records.js';

const nodeTypes = { venture: VentureNode, card: CardNode, mini: MiniNode };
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

function Surface({ model, layout, writes, canEdit, onLayout, onOpen, onEdit, onHover, onClear, onHide, onLink, onToggle, onAdd, fitSignal, onPausedMove }) {
  const flow = useReactFlow();
  const pressedCard = useRef(null);
  const actions = useRef({});
  actions.current = { onOpen, onEdit, onHover, onClear, onHide, onToggle, onAdd, writes, canEdit };
  const dragging = useRef(null), clickTimer = useRef(0);
  const [nodes, setNodes, onNodesChange] = useNodesState([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);
  const measured = useNodesInitialized();
  const framed = useRef(false);
  const fitted = useRef(0);
  useEffect(() => {
    let placed = place(model.nodes, model.edges, layout.positions || {}), extra = [];
    if (model.tree) { const grown = growOverview(placed, model.tree.ventures, model.tree.expanded); placed = grown.nodes; extra = grown.edges; }
    const next = placed.map(node => bind(node, actions));
    setNodes(current => {
      const at = Object.fromEntries(current.map(node => [node.id, node]));
      // keep the measured size so React Flow does not hide the node (visibility:hidden) until it re-measures;
      // keep the position only for the card being dragged, so open trees can push their neighbours aside
      return next.map(node => at[node.id] ? { ...node, measured: at[node.id].measured,
        position: dragging.current === node.id ? at[node.id].position : node.position } : node);
    });
    setEdges([...model.edges, ...extra].map(styleEdge));
  }, [model, layout.positions, writes, canEdit, setNodes, setEdges]);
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
    const kept = nextNodes.filter(node => !node.data?.tree);
    if (!kept.length && !viewport) return;
    onLayout(kept.map(node => ({ id: node.id, position: node.position })), roundViewport(viewport || flow.getViewport()));
  }
  function follow(node) {
    if (node.type !== 'venture') return;
    setNodes(current => current.map(item => item.data?.root === node.id && item.data?.offset
      ? { ...item, position: { x: node.position.x + item.data.offset.x, y: node.position.y + item.data.offset.y } } : item));
  }
  function clicked(event, node) {
    if (event.target.closest('button, .react-flow__handle')) return;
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
    const pane = document.querySelector('.react-flow')?.getBoundingClientRect();
    const point = { x: event.clientX, y: event.clientY };
    if (pane && flickedOff(point, pane)) onHide?.(node.id);
    else publish(next);
  }
  return (
    <ReactFlow nodes={nodes} edges={edges} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} nodeTypes={nodeTypes}
      onPointerDownCapture={trackPausedPress}
      onPointerMoveCapture={announcePausedPan}
      onPointerCancelCapture={() => { pressedCard.current = null; }}
      onPointerUpCapture={() => { pressedCard.current = null; }}
      onNodeDragStart={(_, node) => { dragging.current = node.id; clearTimeout(clickTimer.current); }}
      onNodeDrag={(_, node) => follow(node)}
      onNodeDragStop={(event, node, next) => { dragging.current = null; follow(node); dropped(event, node, next); }}
      onNodeClick={clicked}
      onNodeDoubleClick={doubled}
      zoomOnDoubleClick={false}
      onMove={(_, viewport) => rememberZoom(viewport.zoom)}
      onMoveEnd={(_, viewport) => { rememberZoom(viewport.zoom); publish([], viewport); }}
      minZoom={matchMedia('(max-width: 375px)').matches ? 0.5 : 0.1} maxZoom={4}
      nodesDraggable={canEdit && !matchMedia('(max-width: 375px)').matches} nodesConnectable panOnScroll fitView={false}
      nodesFocusable={false} edgesFocusable={false} tabIndex={-1}
      onConnect={connection => onLink?.(connection)}
      colorMode={window.chassisTheme() === 'light' ? 'light' : 'dark'}
      proOptions={{ hideAttribution: false }}>
      <Background gap={48} color="var(--line)" />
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
