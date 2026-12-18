import type { FlowDoc, FlowNode } from '../types';

// Fixed dimensions matching FlowNodes.tsx
const DEC_W = 170, DEC_H = 110;
const ACT_W = 180, ACT_H = 70;
const STA_W = 160, STA_H = 40;
const END_W = 140, END_H = 36;

function nodeWidth(n: FlowNode): number {
  if (n.type === 'decision') return DEC_W;
  if (n.type === 'action')   return ACT_W;
  if (n.type === 'start')    return STA_W;
  return END_W;
}
function nodeHeight(n: FlowNode): number {
  if (n.type === 'decision') return DEC_H;
  if (n.type === 'action')   return ACT_H;
  if (n.type === 'start')    return STA_H;
  return END_H;
}

function esc(s: string | undefined): string {
  return (s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function wrap(text: string, maxPx: number, charPx = 6.5): string[] {
  const maxChars = Math.max(8, Math.floor(maxPx / charPx));
  const words = text.split(' ');
  const lines: string[] = [];
  let cur = '';
  for (const w of words) {
    const cand = cur ? cur + ' ' + w : w;
    if (cand.length > maxChars && cur) { lines.push(cur); cur = w; }
    else cur = cand;
  }
  if (cur) lines.push(cur);
  return lines;
}

function multilineText(lines: string[], cx: number, cy: number, lineH: number): string {
  const totalH = (lines.length - 1) * lineH;
  const startY = cy - totalH / 2 + 4;
  return lines.map((l, i) =>
    `<tspan x="${cx}" y="${startY + i * lineH}">${esc(l)}</tspan>`
  ).join('');
}

// Edge source connection point based on handle type
function srcPt(n: FlowNode, handle: string): [number, number] {
  if (n.type === 'decision') {
    if (handle === 'r') return [n.x + 167, n.y + 55];
    if (handle === 'l') return [n.x + 3,   n.y + 55];
    return [n.x + 85, n.y + 107]; // 'b'
  }
  const w = nodeWidth(n), h = nodeHeight(n);
  if (handle === 'r') return [n.x + w, n.y + h / 2];
  if (handle === 'l') return [n.x,     n.y + h / 2];
  return [n.x + w / 2, n.y + h]; // 'b'
}

// Edge target connection point (always top)
function tgtPt(n: FlowNode): [number, number] {
  if (n.type === 'decision') return [n.x + 85, n.y + 3];
  return [n.x + nodeWidth(n) / 2, n.y];
}

function renderDecision(n: FlowNode): string {
  const cx = n.x + DEC_W / 2, cy = n.y + DEC_H / 2;
  const lines = wrap(n.label, 120);
  const tip = [n.description, n.rule_ref, n.id].filter(Boolean).join('\n');
  return `<g class="nd">
  <title>${esc(tip)}</title>
  <polygon points="${n.x+85},${n.y+3} ${n.x+167},${n.y+55} ${n.x+85},${n.y+107} ${n.x+3},${n.y+55}"
    fill="#fff5b3" stroke="#dcb800" stroke-width="1.6"/>
  <text text-anchor="middle" font-size="11" font-weight="600" fill="#5e4400" font-family="system-ui,sans-serif">
    ${multilineText(lines, cx, cy, 13)}
  </text>
</g>`;
}

function renderAction(n: FlowNode): string {
  const cx = n.x + ACT_W / 2, cy = n.y + ACT_H / 2;
  const lines = wrap(n.label, ACT_W - 24);
  const tip = [n.description, n.rule_ref, n.id].filter(Boolean).join('\n');
  return `<g class="nd">
  <title>${esc(tip)}</title>
  <rect x="${n.x}" y="${n.y}" width="${ACT_W}" height="${ACT_H}" rx="8"
    fill="#cfe2ff" stroke="#0b5ed7" stroke-width="1.6"/>
  <text text-anchor="middle" font-size="11.5" font-weight="600" fill="#1a3a76" font-family="system-ui,sans-serif">
    ${multilineText(lines, cx, cy, 14)}
  </text>
</g>`;
}

function renderStart(n: FlowNode): string {
  const cx = n.x + STA_W / 2, cy = n.y + STA_H / 2;
  return `<g class="nd">
  <rect x="${n.x}" y="${n.y}" width="${STA_W}" height="${STA_H}" rx="20"
    fill="#E6F0F6" stroke="#003B71" stroke-width="1.6"/>
  <text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="11.5" font-weight="700"
    fill="#003B71" font-family="system-ui,sans-serif">${esc(n.label)}</text>
</g>`;
}

function renderEnd(n: FlowNode): string {
  const cols: Record<string, [string, string]> = {
    Linked:     ['#e6f4ec', '#0f7b3a'],
    Routed:     ['#e7f0fb', '#0b5ed7'],
    Overridden: ['#fff3e0', '#b85c00'],
    Denied:     ['#fdecea', '#b3261e'],
  };
  const [bg, fg] = cols[n.label] || ['#e6f4ec', '#0f7b3a'];
  const cx = n.x + END_W / 2, cy = n.y + END_H / 2;
  return `<g class="nd">
  <rect x="${n.x}" y="${n.y}" width="${END_W}" height="${END_H}" rx="18"
    fill="${bg}" stroke="${fg}" stroke-width="1.6"/>
  <text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="11.5" font-weight="700"
    fill="${fg}" font-family="system-ui,sans-serif">${esc(n.label)}</text>
</g>`;
}

function renderNode(n: FlowNode): string {
  if (n.type === 'decision') return renderDecision(n);
  if (n.type === 'action')   return renderAction(n);
  if (n.type === 'start')    return renderStart(n);
  return renderEnd(n);
}

function renderEdge(src: FlowNode, tgt: FlowNode, handle: string, label?: string): string {
  const [x1, y1] = srcPt(src, handle);
  const [x2, y2] = tgtPt(tgt);
  const lx = (x1 + x2) / 2;
  const ly = (y1 + y2) / 2;

  let d: string;
  if (handle === 'r' || handle === 'l') {
    const hcp = Math.max(Math.abs(x2 - x1) / 2, 40);
    const vcp = Math.abs(y2 - y1) / 3;
    const dir = handle === 'r' ? 1 : -1;
    d = `M${x1},${y1} C${x1 + dir * hcp},${y1} ${x2},${y2 - vcp} ${x2},${y2}`;
  } else {
    const cp = Math.min(Math.abs(y2 - y1) / 2, 80);
    d = `M${x1},${y1} C${x1},${y1 + cp} ${x2},${y2 - cp} ${x2},${y2}`;
  }

  let labelSvg = '';
  if (label) {
    const lw = label.length * 6 + 12;
    labelSvg = `<rect x="${lx - lw / 2}" y="${ly - 8}" width="${lw}" height="16" rx="3" fill="white" stroke="#e3e6ea"/>
  <text x="${lx}" y="${ly + 4}" text-anchor="middle" font-size="10" font-weight="700" fill="#003B71" font-family="system-ui,sans-serif">${esc(label)}</text>`;
  }

  return `<g class="eg">
  <path d="${d}" fill="none" stroke="#7e8893" stroke-width="1.5" marker-end="url(#arr)"/>
  ${labelSvg}
</g>`;
}

export function generateFlowHtml(flow: FlowDoc): string {
  const nodes = flow.nodes;
  const nodeMap = new Map(nodes.map(n => [n.id, n]));
  const PAD = 60;

  const allX = nodes.flatMap(n => [n.x, n.x + nodeWidth(n)]);
  const allY = nodes.flatMap(n => [n.y, n.y + nodeHeight(n)]);
  const minX = Math.min(...allX) - PAD;
  const minY = Math.min(...allY) - PAD;
  const vW   = Math.max(...allX) + PAD - minX;
  const vH   = Math.max(...allY) + PAD - minY;

  const edges: string[] = [];
  for (const n of nodes) {
    if (n.type === 'decision' && n.outputs) {
      for (const o of n.outputs) {
        const tgt = nodeMap.get(o.target_node);
        if (tgt) edges.push(renderEdge(n, tgt, o.condition === 'Yes' ? 'r' : 'b', o.label || o.condition));
      }
    } else if ((n.type === 'action' || n.type === 'start') && n.next) {
      const tgt = nodeMap.get(n.next);
      if (tgt) edges.push(renderEdge(n, tgt, 'b'));
    }
  }

  const title = `${flow.dlp_id} – ${esc(flow.dlp_name || flow.title)}`;

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>${title}</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f8f9fc;font-family:system-ui,-apple-system,sans-serif;overflow:hidden}
#bar{position:fixed;top:0;left:0;right:0;z-index:100;background:white;border-bottom:1px solid #dde0e6;
     padding:0 16px;display:flex;align-items:center;gap:10px;height:48px}
#bar h1{margin:0;font-size:13px;font-weight:700;color:#1a1a2e;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:480px}
.badge{background:#E6F0F6;color:#003B71;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;white-space:nowrap}
.meta{font-size:11.5px;color:#888;white-space:nowrap}
.ml{margin-left:auto;display:flex;gap:6px;align-items:center}
button{padding:4px 11px;border:1px solid #dde0e6;border-radius:6px;cursor:pointer;background:white;font-size:12px}
button:hover{background:#f4f4f8}
#cvs{position:fixed;top:48px;left:0;right:0;bottom:0;overflow:hidden;cursor:grab}
#cvs.drag{cursor:grabbing}
#zdsp{font-size:12px;color:#666;min-width:42px;text-align:center}
#leg{position:fixed;top:64px;right:14px;background:white;border:1px solid #dde0e6;border-radius:8px;
     padding:9px 13px;font-size:11px;color:#555;box-shadow:0 2px 6px rgba(0,0,0,.07)}
.lr{display:flex;align-items:center;gap:6px;margin-bottom:4px}.lr:last-child{margin-bottom:0}
.ls{width:13px;height:9px;border-radius:3px;flex-shrink:0}
#hint{position:fixed;bottom:14px;left:14px;font-size:11px;color:#888;background:white;
      border:1px solid #dde0e6;border-radius:7px;padding:7px 12px;box-shadow:0 1px 4px rgba(0,0,0,.06)}
.nd:hover polygon,.nd:hover rect{opacity:.88}
</style>
</head>
<body>
<div id="bar">
  <h1>${title}</h1>
  <span class="badge">v${esc(flow.current_version)}</span>
  <span class="meta">${nodes.length} nodes &middot; ${esc(flow.region)}</span>
  <div class="ml">
    <span id="zdsp">100%</span>
    <button onclick="sz(z*1.2)">＋</button>
    <button onclick="sz(z/1.2)">－</button>
    <button onclick="fit()">Fit All</button>
  </div>
</div>
<div id="cvs">
<svg id="svg" xmlns="http://www.w3.org/2000/svg" width="${vW}" height="${vH}"
     viewBox="${minX} ${minY} ${vW} ${vH}">
<defs>
  <marker id="arr" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">
    <path d="M0,0 L0,6 L8,3z" fill="#7e8893"/>
  </marker>
  <pattern id="dots" width="18" height="18" patternUnits="userSpaceOnUse">
    <circle cx="1" cy="1" r="1" fill="#e1e3ea"/>
  </pattern>
</defs>
<rect x="${minX}" y="${minY}" width="${vW}" height="${vH}" fill="url(#dots)"/>
${edges.join('\n')}
${nodes.map(renderNode).join('\n')}
</svg>
</div>
<div id="leg">
  <div class="lr"><div class="ls" style="background:#fff5b3;border:1.5px solid #dcb800"></div>Decision</div>
  <div class="lr"><div class="ls" style="background:#cfe2ff;border:1.5px solid #0b5ed7"></div>Action</div>
  <div class="lr"><div class="ls" style="background:#e6f4ec;border:1.5px solid #0f7b3a"></div>End state</div>
  <div class="lr"><div class="ls" style="background:#E6F0F6;border:1.5px solid #003B71"></div>Start</div>
</div>
<div id="hint">Scroll = zoom &nbsp;·&nbsp; Drag = pan &nbsp;·&nbsp; Hover node = details</div>
<script>
const svg=document.getElementById('svg'),cvs=document.getElementById('cvs'),zdsp=document.getElementById('zdsp');
const VW=${vW},VH=${vH},MX=${minX},MY=${minY};
let z=1,px=0,py=0,drag=false,lx=0,ly=0;
function apply(){svg.style.transform='translate('+px+'px,'+py+'px) scale('+z+')';svg.style.transformOrigin='0 0';zdsp.textContent=Math.round(z*100)+'%'}
function sz(nz,cx,cy){nz=Math.max(.03,Math.min(6,nz));if(cx!=null){px=cx-(cx-px)*(nz/z);py=cy-(cy-py)*(nz/z)}z=nz;apply()}
function fit(){const cW=cvs.clientWidth,cH=cvs.clientHeight;z=Math.min(cW/VW,cH/VH)*.9;px=(cW-VW*z)/2;py=(cH-VH*z)/2;apply()}
cvs.addEventListener('wheel',e=>{e.preventDefault();const r=cvs.getBoundingClientRect();sz(z*(e.deltaY<0?1.12:1/1.12),e.clientX-r.left,e.clientY-r.top)},{passive:false});
cvs.addEventListener('mousedown',e=>{if(e.button)return;drag=true;lx=e.clientX;ly=e.clientY;cvs.classList.add('drag')});
window.addEventListener('mousemove',e=>{if(!drag)return;px+=e.clientX-lx;py+=e.clientY-ly;lx=e.clientX;ly=e.clientY;apply()});
window.addEventListener('mouseup',()=>{drag=false;cvs.classList.remove('drag')});
let ltd=0;
cvs.addEventListener('touchstart',e=>{if(e.touches.length===1){drag=true;lx=e.touches[0].clientX;ly=e.touches[0].clientY}else{drag=false;ltd=Math.hypot(e.touches[0].clientX-e.touches[1].clientX,e.touches[0].clientY-e.touches[1].clientY)}e.preventDefault()},{passive:false});
cvs.addEventListener('touchmove',e=>{if(e.touches.length===1&&drag){px+=e.touches[0].clientX-lx;py+=e.touches[0].clientY-ly;lx=e.touches[0].clientX;ly=e.touches[0].clientY;apply()}else if(e.touches.length===2){const d=Math.hypot(e.touches[0].clientX-e.touches[1].clientX,e.touches[0].clientY-e.touches[1].clientY);sz(z*d/ltd,(e.touches[0].clientX+e.touches[1].clientX)/2,(e.touches[0].clientY+e.touches[1].clientY)/2);ltd=d}e.preventDefault()},{passive:false});
cvs.addEventListener('touchend',()=>{drag=false});
fit();
<\/script>
</body>
</html>`;
}
