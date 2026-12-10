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
[data-theme="light"] .node-card[data-kind="initiative"]{--accent-x:var(--accent,#4A6FA5)}
[data-theme="light"] .node-card[data-kind="task"],[data-theme="light"] .mini-card{--accent-x:var(--accent,#BB2532)}
[data-theme="light"] .node-card[data-kind="initiative"],[data-theme="light"] .node-card[data-kind="task"],[data-theme="light"] .mini-card{background:color-mix(in srgb,var(--accent-x) 14%,var(--panel));border-color:color-mix(in srgb,var(--accent-x) 35%,transparent)}
@media (prefers-color-scheme: light){
:root:not([data-theme="dark"]) .node-card[data-kind="initiative"],:root:not([data-theme="dark"]) .node-card[data-kind="task"],:root:not([data-theme="dark"]) .mini-card{padding-left:20px;background:color-mix(in srgb,var(--accent-x) 14%,var(--panel));border-color:color-mix(in srgb,var(--accent-x) 35%,transparent)}
:root:not([data-theme="dark"]) .node-card[data-kind="initiative"]{--accent-x:var(--accent,#4A6FA5)}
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
'''
app = (S/'build/out/app.js').read_text().replace('</script', '<\\/script')
css = '\n'.join([xy, proto, tokens, canvas, extra]).replace('</style', '<\\/style')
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
