// Mind-map overview: ventures are the trees; an expanded venture shows its projects (initiatives)
// as branch cards to its right, and an expanded project shows its tasks as mini cards.
// Branch positions are computed, never saved, so folding a tree leaves the saved layout untouched.
import { cardFrom } from './records.js';

const VENTURE = { width: 420, height: 220 };
const BRANCH = { width: 260, height: 140 };
const LEAF = { width: 250, height: 58 };
const GAP_X = 70, GAP_Y = 18, LEAF_GAP = 10, PAD = 48;

const progressOf = node => {
  const all = [];
  const walk = item => item.children.forEach(child => { if (child.type === 'task') all.push(child); walk(child); });
  walk(node);
  return { done: all.filter(t => t.status === 'done').length, total: all.length };
};

// Lays out the children of one card starting at (x, y), relative to the venture. Projects become
// branch cards that can open in turn; tasks become mini cards. Returns the block's height and width.
function layChildren(children, x, y, venture, parentNodeId, expanded, nodes, edges) {
  let cursor = y, right = x;
  for (const child of children) {
    if (child.type === 'task') {
      // a task is a mini card; one with sub-tasks opens to the right like a branch
      const open = expanded.has(child.id);
      const id = `tree-${child.id}`;
      nodes.push({ id, type: 'mini', draggable: false, selectable: false,
        data: { ...cardFrom(child, 'task'), tree: true, root: venture.id, offset: { x, y: cursor }, open } });
      edges.push({ id: `tree-edge-${parentNodeId}-${child.id}`, source: parentNodeId, target: id, data: { kind: 'parent', blocking: false } });
      right = Math.max(right, x + LEAF.width);
      let height = LEAF.height;
      if (open && child.children.length) {
        const inner = layChildren(child.children, x + LEAF.width + GAP_X, cursor, venture, id, expanded, nodes, edges);
        height = Math.max(height, inner.height);
        right = Math.max(right, inner.right);
      }
      cursor += height + LEAF_GAP;
      continue;
    }
    const open = expanded.has(child.id);
    const id = `tree-${child.id}`;
    nodes.push({ id, type: 'card', draggable: false, selectable: false,
      data: { ...cardFrom({ ...child, progress: progressOf(child) }, 'initiative'), tree: true, root: venture.id, offset: { x, y: cursor }, open } });
    edges.push({ id: `tree-edge-${parentNodeId}-${child.id}`, source: parentNodeId, target: id, data: { kind: 'parent', blocking: false } });
    right = Math.max(right, x + BRANCH.width);
    let height = BRANCH.height;
    if (open && child.children.length) {
      const inner = layChildren(child.children, x + BRANCH.width + GAP_X, cursor, venture, id, expanded, nodes, edges);
      height = Math.max(height, inner.height);
      right = Math.max(right, inner.right);
    }
    cursor += height + GAP_Y;
  }
  return { height: Math.max(0, cursor - y - GAP_Y), right };
}

// Returns nodes (with offsets from their venture) and edges for one expanded venture.
function grow(venture, expanded) {
  const nodes = [], edges = [];
  const block = layChildren(venture.children, VENTURE.width + GAP_X, 0, venture, venture.id, expanded, nodes, edges);
  return { nodes, edges, width: Math.max(VENTURE.width, block.right), height: Math.max(VENTURE.height, block.height) };
}

function overlaps(a, b) {
  return a.x < b.x + b.width + PAD && b.x < a.x + a.width + PAD && a.y < b.y + b.height + PAD && b.y < a.y + a.height + PAD;
}

// placed: venture nodes that already carry a position. Returns every node, with branch positions
// filled in and any venture that an open tree would cover nudged right for display only.
export function growOverview(placed, ventures, expanded) {
  const byId = Object.fromEntries(ventures.map(v => [v.id, v]));
  const trees = {};
  for (const node of placed) {
    const venture = byId[node.id];
    trees[node.id] = venture && expanded.has(node.id) && venture.children.length
      ? grow(venture, expanded) : { nodes: [], edges: [], width: VENTURE.width, height: VENTURE.height };
  }
  if (!Object.values(trees).some(tree => tree.nodes.length)) return { nodes: placed, edges: [] };
  const order = [...placed].sort((a, b) => a.position.x - b.position.x || a.position.y - b.position.y);
  const boxes = [], moved = {};
  for (const node of order) {
    const tree = trees[node.id];
    const box = { x: node.position.x, y: node.position.y, width: tree.width, height: tree.height };
    for (let guard = 0; guard < 200; guard += 1) {
      const hit = boxes.find(other => overlaps(box, other));
      if (!hit) break;
      box.x = hit.x + hit.width + PAD + 1;
    }
    boxes.push(box);
    moved[node.id] = { x: box.x, y: box.y };
  }
  const nodes = [], edges = [];
  for (const node of placed) {
    const at = moved[node.id];
    nodes.push({ ...node, position: at, data: { ...node.data, open: expanded.has(node.id) } });
    for (const branch of trees[node.id].nodes) {
      nodes.push({ ...branch, position: { x: at.x + branch.data.offset.x, y: at.y + branch.data.offset.y } });
    }
    edges.push(...trees[node.id].edges);
  }
  return { nodes, edges };
}
