import re, sys, pathlib
S = pathlib.Path(sys.argv[1]); J = S/'joe/frontend/src'
def themed(css):
    out = css
    for m in re.finditer(r':root\[data-theme="light"\]\{([^}]*)\}', css):
        out += '\n@media (prefers-color-scheme: light){:root:not([data-theme="dark"]){' + m.group(1) + '}}'
    return out
xy = (S/'dl/x/package/dist/style.css').read_text()
proto = themed((J/'prototype.css').read_text())
tokens = themed((J/'tokens.css').read_text())
canvas = (J/'canvas.css').read_text().replace('height:calc(100vh - 74px)', 'height:calc(100% - 74px)')
extra = '''
/* Page-host adjustments */
[data-theme="light"] .drawer{box-shadow:-24px 0 60px rgba(20,40,70,.16)}
@media (prefers-color-scheme: light){:root:not([data-theme="dark"]) .drawer{box-shadow:-24px 0 60px rgba(20,40,70,.16)}}
#root{height:100%}
.boot{display:grid;place-items:center;height:100%;font:400 15px var(--font-body);color:var(--text-2)}
/* Mind-map overview and the edit panel outline */
.tile-top,.card-top{display:flex;align-items:center;justify-content:space-between;gap:8px}
.tile-top p{margin:0}
.tree-toggle{display:inline-flex;align-items:center;gap:6px;min-height:32px;padding:4px 10px;border-radius:var(--r-pill);border:1px solid var(--line-strong);background:var(--panel);color:var(--text);font:600 13px/1 var(--font-mono);cursor:pointer}
.tree-toggle:hover,.tree-toggle:focus-visible,.tree-toggle.on{border-color:color-mix(in srgb,var(--cyan) 60%,transparent);color:var(--cyan)}
.tree-handle{opacity:0;pointer-events:none}
.react-flow__node-mini{width:250px}
.mini-card{display:flex;align-items:center;gap:8px;width:250px;min-height:48px;padding:8px 12px;border-radius:10px;color:var(--text);font-size:13px;line-height:1.3;cursor:pointer}
.mini-card .t{flex:1;min-width:0;overflow-wrap:anywhere}
.dot.s-planned,.dot.s-in_progress,.dot.s-blocked,.dot.s-done{flex:none;width:8px;height:8px;border-radius:50%;background:currentColor;display:inline-block}
.react-flow__node-venture .tile,.react-flow__node-card .node-card{cursor:pointer}
.outline{margin-top:26px;border-top:1px solid var(--line-strong);padding-top:16px}
.outline h3{margin:0 0 10px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--text-2)}
.outline h3 span{color:var(--text-3)}
.outline ul{list-style:none;margin:0;padding:0}
.outline-row{display:flex;align-items:center;gap:8px;min-height:44px;border-bottom:1px solid var(--line)}
.outline-sub{padding-left:28px!important}
.outline-sub .outline-row{min-height:40px}
.outline-flip{flex:none;width:28px;height:28px;display:grid;place-items:center;border:0;background:none;color:var(--text-2);font-size:14px;cursor:pointer;border-radius:6px}
.outline-flip:hover:not(:disabled){background:color-mix(in srgb,var(--cyan) 14%,transparent);color:var(--cyan)}
.outline-flip:disabled{cursor:default;opacity:.5}
.outline-open{flex:1;min-width:0;text-align:left;border:0;background:none;color:var(--text);font:500 14px/1.3 var(--font-body);padding:6px 0;cursor:pointer;overflow-wrap:anywhere}
.outline-open:hover,.outline-open:focus-visible{color:var(--cyan);text-decoration:underline}
.outline-count{color:var(--text-3);font-size:12px}
.outline .pill{font-size:10px;padding:4px 7px}
.outline-empty{color:var(--text-2);font-size:14px}
/* Plus buttons, card colors, notes, kind */
.card-tools{display:inline-flex;align-items:center;gap:6px;transform:scale(min(calc(1 / var(--canvas-zoom, 1)), 2));transform-origin:right center}
.tree-toggle.add{min-width:32px;justify-content:center;font-size:18px;padding:2px 8px}
.node-card.has-color{--accent-x:var(--accent)}
.node-card::after,.mini-card::after{content:"";position:absolute;left:-1px;top:-1px;bottom:-1px;width:6px;border-radius:12px 0 0 12px;background:var(--accent-x,transparent);pointer-events:none}
.mini-card{position:relative}
.node-card.has-color{padding-left:20px;background:color-mix(in srgb,var(--accent-x) 12%,var(--panel))}
[data-theme="light"] .node-card[data-kind="initiative"],[data-theme="light"] .node-card[data-kind="task"],[data-theme="light"] .mini-card{padding-left:20px}
[data-theme="light"] .node-card[data-kind="initiative"]{--accent-x:var(--accent,#24406C)}
[data-theme="light"] .node-card[data-kind="task"],[data-theme="light"] .mini-card{--accent-x:var(--accent,#BB2532)}
[data-theme="light"] .node-card[data-kind="initiative"],[data-theme="light"] .node-card[data-kind="task"],[data-theme="light"] .mini-card{background:color-mix(in srgb,var(--accent-x) 14%,var(--panel));border-color:color-mix(in srgb,var(--accent-x) 35%,transparent)}
@media (prefers-color-scheme: light){
:root:not([data-theme="dark"]) .node-card[data-kind="initiative"],:root:not([data-theme="dark"]) .node-card[data-kind="task"],:root:not([data-theme="dark"]) .mini-card{padding-left:20px;background:color-mix(in srgb,var(--accent-x) 14%,var(--panel));border-color:color-mix(in srgb,var(--accent-x) 35%,transparent)}
:root:not([data-theme="dark"]) .node-card[data-kind="initiative"]{--accent-x:var(--accent,#24406C)}
:root:not([data-theme="dark"]) .node-card[data-kind="task"],:root:not([data-theme="dark"]) .mini-card{--accent-x:var(--accent,#BB2532)}
}
.editor-form textarea{min-height:96px;resize:vertical;text-transform:none;letter-spacing:0;font:400 15px/1.4 var(--font-body);color:var(--text);background:var(--bg-0);border:1px solid var(--line-strong);border-radius:8px;padding:8px 10px}
.colors{border:0;margin:0 0 14px;padding:0}
.colors legend{font:500 12px var(--font-mono);letter-spacing:.06em;text-transform:uppercase;color:var(--text-3);margin-bottom:8px}
.swatches{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.swatch{width:36px;height:36px;border-radius:50%;border:2px solid var(--line-strong);cursor:pointer;padding:0;display:grid;place-items:center}
.swatch.on{outline:3px solid var(--cyan);outline-offset:2px}
.swatch.none{width:auto;border-radius:var(--r-pill);padding:0 12px;background:var(--bg-0);color:var(--text);font:500 13px var(--font-body)}
.editor-form .swatch.custom{margin:0;overflow:hidden;background:conic-gradient(red,yellow,lime,cyan,blue,magenta,red)}
.swatch.custom input{opacity:0;width:36px;height:36px;min-height:0;cursor:pointer;padding:0;border:0}
.swatch-dot{flex:none;width:10px;height:10px;border-radius:3px}
.drawer-under,.drawer-kind{margin:0 0 14px;color:var(--text-2)}
.drawer-under b{color:var(--text)}
.danger-zone{margin-top:22px;padding-top:14px;border-top:1px solid var(--line-strong)}
.btn.danger{color:var(--red);border-color:color-mix(in srgb,var(--red) 45%,transparent)}
.confirm-delete{display:grid;gap:10px}
.confirm-delete p{margin:0;color:var(--text)}
.btn.danger-solid{background:var(--red);border-color:var(--red);color:#fff}
.field-note{text-transform:none;letter-spacing:0;font:400 14px var(--font-body);color:var(--text-2)}
/* Light mode: ventures are silver cards */
[data-theme="light"] .react-flow__node-venture .tile{background:linear-gradient(180deg,#F4F6F8 0%,#DDE2E7 100%);border-color:#AEB6BF}
@media (prefers-color-scheme: light){:root:not([data-theme="dark"]) .react-flow__node-venture .tile{background:linear-gradient(180deg,#F4F6F8 0%,#DDE2E7 100%);border-color:#AEB6BF}}
/* People drawer and comments */
.people-scrim{z-index:60}
.people-drawer{z-index:61}
.btn.small{min-height:34px;padding:6px 12px;font-size:13px}
.avatar{flex:none;width:28px;height:28px;border-radius:50%;display:grid;place-items:center;background:color-mix(in srgb,var(--cyan) 18%,var(--panel));color:var(--text);font:600 13px/1 var(--font-body)}
.people-list{list-style:none;margin:0 0 18px;padding:0}
.people-list>li{border-bottom:1px solid var(--line);padding:10px 0;display:grid;gap:10px}
.person-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.person-who{flex:1;min-width:140px;display:grid;gap:2px;color:var(--text)}
.person-who b{font:600 15px var(--font-body)}
.person-who .pill{justify-self:start}
.person-who small{color:var(--text-2);font:400 13px var(--font-body);overflow-wrap:anywhere}
.person-tools{display:flex;gap:6px;flex-wrap:wrap}
.person-actions{display:flex;gap:8px}
.people-add{margin-top:8px;padding-top:14px;border-top:1px solid var(--line-strong)}
.people-add h3,.comments h3{margin:0 0 10px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--text-2)}
.comments{margin:4px 0 18px;padding:14px 0 4px;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.comments h3 span{color:var(--text-3)}
.comment-list{list-style:none;margin:0 0 12px;padding:0;display:grid;gap:10px}
.comment{background:var(--bg-0);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.comment-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.comment-head b{color:var(--text);font:600 14px var(--font-body)}
.comment-head small{color:var(--text-3);font:400 12px var(--font-body)}
.comment-head>.link,.comment-confirm{margin-left:auto}
.comment-confirm{display:inline-flex;gap:10px}
.comment-text{margin:6px 0 0;color:var(--text);font:400 14px/1.45 var(--font-body);white-space:pre-wrap;overflow-wrap:anywhere}
.mention{color:var(--cyan);font-weight:600;background:color-mix(in srgb,var(--cyan) 12%,transparent);border-radius:4px;padding:0 2px}
.link{background:none;border:0;padding:4px 2px;color:var(--text-2);font:500 13px var(--font-body);cursor:pointer;text-decoration:underline}
.link.danger{color:var(--red)}
.composer{display:grid;gap:10px}
.composer .comment-as{margin:0}
.composer-box{position:relative}
.composer-box textarea{width:100%;box-sizing:border-box;min-height:72px}
.mention-list{position:absolute;left:0;right:0;top:100%;margin:4px 0 0;padding:4px;list-style:none;z-index:5;background:var(--panel);border:1px solid var(--line-strong);border-radius:10px;box-shadow:0 12px 30px rgba(0,0,0,.18);max-height:240px;overflow:auto}
.mention-list li{display:flex;align-items:center;gap:10px;min-height:44px;padding:4px 8px;border-radius:8px;cursor:pointer;color:var(--text)}
.mention-list li span{display:grid}
.mention-list li small{color:var(--text-2);font:400 12px var(--font-body)}
.mention-list li.on,.mention-list li:hover{background:color-mix(in srgb,var(--cyan) 16%,transparent)}
.comment-empty{display:grid;gap:8px;justify-items:start}
.editor-form .person-form label{margin-bottom:10px}
.editor-form label{min-width:0}
/* keep card buttons readable when zoomed far out: grow up to twice their size, no more */
.tile .btn,.node-card .btn{transform:scale(min(calc(1 / var(--canvas-zoom, 1)), 2))}
@media(max-width:375px){.node-card .btn{transform:none}}
.editor-form select,.editor-form input:not([type=color]){width:100%;max-width:100%;box-sizing:border-box;min-width:0;text-overflow:ellipsis}
.editor-form>.body>.btn+.comments{margin-top:18px}

/* Homer: floating chat */
.homer-fab{position:fixed;left:18px;bottom:18px;z-index:45;display:inline-flex;align-items:center;gap:8px;min-height:44px;padding:8px 16px;border-radius:var(--r-pill);border:1px solid color-mix(in srgb,var(--cyan) 55%,transparent);background:var(--panel);color:var(--text);font:600 15px/1 var(--font-body);box-shadow:0 10px 28px rgba(0,0,0,.22);cursor:pointer}
.homer-fab span{color:var(--cyan)}
.homer-fab:hover,.homer-fab:focus-visible,.homer-fab.on{border-color:var(--cyan);color:var(--cyan)}
.homer-panel{position:fixed;left:18px;bottom:72px;z-index:45;width:min(400px,calc(100vw - 36px));height:min(560px,calc(100vh - 110px));display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line-strong);border-radius:14px;box-shadow:0 18px 50px rgba(0,0,0,.28);overflow:hidden}
.homer-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:12px 14px;border-bottom:1px solid var(--line)}
.homer-head div{display:grid;gap:2px;min-width:0}
.homer-head b{color:var(--text);font:600 16px var(--font-body)}
.homer-head small{color:var(--text-2);font-size:12px;overflow-wrap:anywhere}
.homer-summary{margin:0;padding:8px 14px;border-bottom:1px solid var(--line);color:var(--text-2);font:400 13px/1.4 var(--font-body)}
.homer-summary summary{cursor:pointer;color:var(--text);font-weight:500;min-height:28px;display:flex;align-items:center}
.homer-summary p{margin:6px 0 4px;white-space:pre-wrap;max-height:160px;overflow:auto}
.homer-list{flex:1;overflow:auto;padding:12px 14px;display:grid;align-content:start;gap:10px}
.homer-empty{margin:0;color:var(--text-2);font:400 14px/1.45 var(--font-body)}
.homer-msg{display:grid;gap:3px;max-width:88%}
.homer-msg small{color:var(--text-3);font:500 11px var(--font-mono);letter-spacing:.04em;text-transform:uppercase}
.homer-msg p{margin:0;padding:8px 11px;border-radius:12px;font:400 14px/1.45 var(--font-body);white-space:pre-wrap;overflow-wrap:anywhere;color:var(--text)}
.homer-msg.from-me{justify-self:end;text-align:right}
.homer-msg.from-me p{background:color-mix(in srgb,var(--cyan) 16%,var(--panel));text-align:left}
.homer-msg.from-homer p{background:var(--bg-0);border:1px solid var(--line)}
.homer-error{margin:0;padding:6px 14px;color:var(--red);font:400 13px var(--font-body)}
.homer-compose{display:flex;gap:8px;align-items:flex-end;padding:10px 14px 4px;border-top:1px solid var(--line)}
.homer-compose textarea{flex:1;min-height:44px;max-height:140px;resize:vertical;box-sizing:border-box;font:400 15px/1.4 var(--font-body);color:var(--text);background:var(--bg-0);border:1px solid var(--line-strong);border-radius:10px;padding:8px 10px}
.homer-compose .btn{min-height:44px}
.homer-foot{margin:0;padding:2px 14px 10px;color:var(--text-3);font:400 12px var(--font-body)}
@media(max-width:480px){.homer-fab{left:12px;bottom:12px}.homer-panel{left:12px;bottom:64px;width:calc(100vw - 24px)}}
/* Venture cards: full-width title band on top, details below, plus and expand at the bottom */
.react-flow__node-venture .tile{padding:0;display:flex;flex-direction:column}
.tile-band{padding:14px 18px 12px;border-bottom:1px solid var(--line-strong);border-radius:var(--r-lg) var(--r-lg) 0 0;background:color-mix(in srgb,var(--text) 8%,transparent)}
.tile .tile-band h3{margin:0;font:600 27px/1.2 var(--font-display);overflow-wrap:anywhere;text-align:center}
.tile-body{padding:12px 18px 14px;flex:1;display:flex;flex-direction:column}
.tile-body .row{align-items:center}
.tile-counts{margin:0;flex:1}
.tile-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:auto;padding-top:10px}
.tile .tile-foot .btn{margin-top:0}
[data-theme="light"] .react-flow__node-venture .tile{background:linear-gradient(180deg,#E9EDF1 0%,#C5CCD4 100%);border-color:#8F99A4}
[data-theme="light"] .tile-band{background:linear-gradient(180deg,#D5DBE1 0%,#A9B3BD 100%);border-bottom-color:#8F99A4;box-shadow:inset 0 1px 0 rgba(255,255,255,.75)}
[data-theme="light"] .tile .tile-band h3{color:#16202B}
@media (prefers-color-scheme: light){
:root:not([data-theme="dark"]) .react-flow__node-venture .tile{background:linear-gradient(180deg,#E9EDF1 0%,#C5CCD4 100%);border-color:#8F99A4}
:root:not([data-theme="dark"]) .tile-band{background:linear-gradient(180deg,#D5DBE1 0%,#A9B3BD 100%);border-bottom-color:#8F99A4;box-shadow:inset 0 1px 0 rgba(255,255,255,.75)}
:root:not([data-theme="dark"]) .tile .tile-band h3{color:#16202B}
}
/* Sticky notes, free arrows, connectors */
.board-tools{display:flex;gap:8px;padding:6px;border-radius:var(--r-pill);background:color-mix(in srgb,var(--panel) 88%,transparent);border:1px solid var(--line);box-shadow:var(--elev-1)}
.board-tools .btn{min-height:36px;margin:0}
.board-tools .btn.on{border-color:var(--cyan);color:var(--cyan)}
.sticky{position:relative;width:100%;height:100%;box-sizing:border-box;padding:12px 14px;border-radius:6px;color:#1F2328;font:400 15px/1.4 var(--font-body);box-shadow:0 8px 20px rgba(0,0,0,.18);border:1px solid rgba(0,0,0,.12)}
.sticky.on{outline:2px solid var(--cyan);outline-offset:2px}
.sticky p{margin:0;height:100%;overflow:hidden;white-space:pre-wrap;overflow-wrap:anywhere}
.sticky p.empty{color:rgba(0,0,0,.45)}
.sticky textarea{width:100%;height:100%;box-sizing:border-box;border:0;padding:0;margin:0;background:transparent;resize:none;outline:none;color:inherit;font:inherit}
.sticky-tools{position:absolute;left:0;top:-48px;display:flex;align-items:center;gap:6px;padding:6px 8px;border-radius:var(--r-pill);background:var(--panel);border:1px solid var(--line-strong);box-shadow:var(--elev-1)}
.dot-btn{width:26px;height:26px;border-radius:50%;border:1px solid rgba(0,0,0,.25);padding:0;cursor:pointer}
.dot-btn.on{outline:2px solid var(--cyan);outline-offset:2px}
.x-btn{width:28px;height:28px;border-radius:50%;padding:0;display:grid;place-items:center;cursor:pointer;background:var(--panel);border:1px solid var(--line-strong);color:var(--red);font:600 13px/1 var(--font-body)}
.sticky-grip{width:10px!important;height:10px!important;border-radius:2px;background:var(--panel)!important;border:2px solid var(--cyan)!important}
.sticky-resize{border-color:var(--cyan)!important}
.react-flow__node.react-flow__node-arrow{pointer-events:none}
.free-arrow{position:relative;pointer-events:none;color:var(--text)}
.free-arrow svg{display:block;overflow:visible}
.free-arrow .hit{stroke:transparent;stroke-width:20;pointer-events:stroke;cursor:move}
.free-arrow .shaft{stroke:currentColor;stroke-width:3;stroke-linecap:round;pointer-events:none}
.free-arrow.on{color:var(--cyan)}
.arrow-end{position:absolute;width:16px;height:16px;border-radius:50%;transform:translate(-50%,-50%);background:var(--panel);border:2px solid var(--cyan);cursor:grab;pointer-events:all}
.free-arrow .arrow-x{position:absolute;transform:translate(-50%,-50%);pointer-events:all}
.react-flow__handle.conn-handle{width:calc(12px * min(calc(1 / var(--canvas-zoom, 1)), 3));height:calc(12px * min(calc(1 / var(--canvas-zoom, 1)), 3));min-width:0;min-height:0;background:var(--panel);border:2px solid #5A6B7E;opacity:0;z-index:6;transition:opacity 120ms}
.react-flow__node:hover .conn-handle,.react-flow__node.selected .conn-handle,.conn-handle.connectingfrom,.conn-handle.connectingto{opacity:1}
.react-flow__edge.selected .react-flow__edge-path{stroke:var(--cyan)!important}
/* Note and Arrow buttons: stacked on the left, just above the zoom buttons */
.react-flow__panel.board-tools{flex-direction:column;align-items:stretch;gap:6px;margin:0 0 162px 15px;border-radius:12px}
.react-flow__panel.board-tools .btn{justify-content:center;white-space:nowrap}
/* Light mode: project cards are solid dark navy with light text (a color picked on the card still wins) */
[data-theme="light"] .node-card[data-kind="initiative"]:not(.has-color){--text:#F3F6FA;--text-2:#C8D3E1;--text-3:#9FB1C8;--panel:#2E4C7D;--line:rgba(255,255,255,.18);--line-strong:rgba(255,255,255,.35);background:linear-gradient(180deg,#27467A 0%,#1B355F 100%);border-color:#142A4D;color:var(--text)}
@media (prefers-color-scheme: light){:root:not([data-theme="dark"]) .node-card[data-kind="initiative"]:not(.has-color){--text:#F3F6FA;--text-2:#C8D3E1;--text-3:#9FB1C8;--panel:#2E4C7D;--line:rgba(255,255,255,.18);--line-strong:rgba(255,255,255,.35);background:linear-gradient(180deg,#27467A 0%,#1B355F 100%);border-color:#142A4D;color:var(--text)}}
/* Sticky note text grows or shrinks to fill the note */
.sticky p:not(.sticky-measure):not(.empty),.sticky textarea{font-size:var(--fit,15px);line-height:1.25}
.sticky p.sticky-measure{position:absolute;left:14px;top:12px;width:calc(100% - 28px);height:auto;margin:0;visibility:hidden;pointer-events:none;white-space:pre-wrap;overflow-wrap:normal;word-break:normal;line-height:1.25;overflow:visible}
'''
app = (S/'build/out/app.js').read_text().rstrip('\n').replace('</script', '<\\/script')
css = '\n'.join([xy, proto, tokens, canvas, extra]).rstrip('\n').replace('</style', '<\\/style')
html = f'''<title>Chassis Canvas</title>
<meta name="color-scheme" content="dark light">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Chakra+Petch:wght@500;600;700&family=IBM+Plex+Sans:wght@400;500;600&family=JetBrains+Mono:wght@400;500&display=swap">
<style>
{css}
</style>
<a class="skip" href="#canvas">Skip to canvas</a>
<div id="root"><div class="boot" role="status">Loading the Chassis canvas…</div></div>
<script src="https://cdn.jsdelivr.net/npm/react@18.3.1/umd/react.production.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/react-dom@18.3.1/umd/react-dom.production.min.js"></script>
<script>
/* React 18 ships no UMD jsx-runtime; React Flow's UMD build expects one. */
(function(){{var R=window.React;function jsx(t,p,k){{return R.createElement(t,k===undefined?p:Object.assign({{}},p,{{key:k}}));}}
window.jsxRuntime={{jsx:jsx,jsxs:jsx,Fragment:R.Fragment}};}})();
</script>
<script src="https://cdn.jsdelivr.net/npm/@xyflow/react@12.12.1/dist/umd/index.js"></script>
<script src="https://cdn.jsdelivr.net/npm/@dagrejs/dagre@3.1.3/dist/dagre.min.js"></script>
<script>
{app}
</script>
'''
(S/'build/chassis-canvas.html').write_text(html)
print(len(html))
