/**
 * PdfRegionViewer — renders a DLP PDF (PDF.js, CDN) and highlights the SELECTED node's
 * source region on the page.
 *
 * The PDFs are SCANNED (no text layer) and the per-node `source.bbox` comes from the vision
 * extractor, so it's only an approximate prior. To land the highlight on the ACTUAL text we
 * OCR the page (Tesseract.js, CDN, lazy + cached per page) and snap the highlight onto the
 * line whose text best matches the node's rule/section/label — disambiguating repeats by the
 * vision bbox y. If OCR is unavailable or finds no confident match we fall back to a
 * full-width band at the vision-bbox vertical position (never breaks the viewer).
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import type { FlowNode } from '../types';

declare global { interface Window { pdfjsLib: any; Tesseract: any } }

const PDFJS_JS     = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.min.js';
const PDFJS_WORKER = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.worker.min.js';
const TESSERACT_JS = 'https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js';
const SCALE = 1.5;

function loadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    if (document.querySelector(`script[src="${src}"]`)) { resolve(); return; }
    const s = document.createElement('script');
    s.src = src; s.onload = () => resolve(); s.onerror = () => reject(new Error(`Failed to load ${src}`));
    document.head.appendChild(s);
  });
}

// ── OCR text-matching helpers (pure) ─────────────────────────────────────────
interface OcrWord { text: string; x0: number; y0: number; x1: number; y1: number }
interface OcrLine { text: string; x0: number; y0: number; x1: number; y1: number; words: OcrWord[] }

// Generic procedure words that appear all over a DLP and carry no locating signal.
const STOP = new Set([
  'the','a','an','and','or','for','with','this','that','is','are','was','were','be','to','of','in',
  'on','at','by','as','if','it','its','from','per','than','then','not','no','use','used','using','also',
  'review','reviews','reviewed','compare','compared','comparison','determine','whether','check','apply',
  'based','step','node','claim','claims','duplicate','duplicates','process','possible','information',
  'select','click','clicking','continue','each','all','any','same','different','when','only',
]);

function termTokens(s?: string): string[] {
  return (s || '').toLowerCase().replace(/[^a-z0-9& ]+/g, ' ').split(/\s+/)
    .filter(t => t.length >= 2 && !STOP.has(t));
}
function ruleTail(rule_ref?: string): string {
  return (rule_ref || '').replace(/^dlp\s*/i, '').replace(/§\s*\d*\s*/, '').replace(/^[-–—\s]+/, '').trim();
}

function groupLines(words: OcrWord[]): OcrLine[] {
  const ws = words.filter(w => w.text.trim()).sort((a, b) => a.y0 - b.y0 || a.x0 - b.x0);
  const lines: OcrLine[] = [];
  for (const w of ws) {
    const h = Math.max(6, w.y1 - w.y0);
    const cy = (w.y0 + w.y1) / 2;
    const found = lines.find(l => Math.abs((l.y0 + l.y1) / 2 - cy) <= 0.7 * h);
    if (found) {
      found.words.push(w);
      found.x0 = Math.min(found.x0, w.x0); found.y0 = Math.min(found.y0, w.y0);
      found.x1 = Math.max(found.x1, w.x1); found.y1 = Math.max(found.y1, w.y1);
      found.text = found.words.slice().sort((a, b) => a.x0 - b.x0).map(x => x.text).join(' ');
    } else {
      lines.push({ text: w.text, x0: w.x0, y0: w.y0, x1: w.x1, y1: w.y1, words: [w] });
    }
  }
  return lines;
}

// Find the OCR line that best matches the node, biased toward the vision bbox y. Returns a
// pixel rect (canvas == overlay coords) or null when nothing matches confidently.
function findRegion(node: FlowNode, words: OcrWord[], pageH: number):
  { left: number; top: number; width: number; height: number } | null {
  const tail = ruleTail(node.rule_ref);
  const q = new Map<string, number>();
  for (const t of termTokens(tail)) q.set(t, (q.get(t) || 0) + 2);       // rule topic — strongest
  for (const t of termTokens(node.label)) q.set(t, (q.get(t) || 0) + 1); // label — secondary
  if (q.size === 0) return null;

  const tailLc = tail.toLowerCase().trim();
  const lines = groupLines(words);
  if (!lines.length) return null;

  const scored = lines.map(l => {
    const lc = ` ${l.text.toLowerCase()} `;
    let score = 0;
    for (const [tok, wt] of q) if (lc.includes(tok)) score += wt;
    if (tailLc.length >= 3 && lc.includes(tailLc)) score += 4;   // exact rule-topic phrase on the line
    return { line: l, score };
  });
  const bestScore = scored.reduce((m, s) => Math.max(m, s.score), 0);
  if (bestScore < 2) return null;

  // Disambiguate equal-best lines (e.g. "Provider" appears many times) by the vision y prior.
  const visionY = (node.source?.bbox?.[1] ?? 0) * pageH;
  const top = scored.filter(s => s.score === bestScore).map(s => s.line);
  let chosen = top[0], bestDy = Infinity;
  for (const l of top) {
    const dy = Math.abs((l.y0 + l.y1) / 2 - visionY);
    if (dy < bestDy) { bestDy = dy; chosen = l; }
  }
  const PAD = 4;
  return {
    left: Math.max(0, chosen.x0 - PAD),
    top: Math.max(0, chosen.y0 - PAD),
    width: (chosen.x1 - chosen.x0) + PAD * 2,
    height: (chosen.y1 - chosen.y0) + PAD * 2,
  };
}

interface Props {
  dlpId: string;
  nodes: FlowNode[];
  selectedNodeId?: string | null;
  onSelectNode?: (id: string) => void;
}
type Status = 'loading-lib' | 'loading-pdf' | 'rendering' | 'ready' | 'error';

export default function PdfRegionViewer({ dlpId, nodes, selectedNodeId, onSelectNode }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const pageEls = useRef<Record<number, { el: HTMLElement; w: number; h: number; canvas: HTMLCanvasElement }>>({});
  const overlayEls = useRef<Record<string, HTMLElement>>({});
  const baseGeom = useRef<Record<string, { left: string; top: string; width: string; height: string }>>({});
  const onSelectRef = useRef(onSelectNode);
  const [status, setStatus] = useState<Status>('loading-lib');
  const [errorMsg, setErrorMsg] = useState('');
  const [locating, setLocating] = useState(false);
  const docUrl = `${import.meta.env.BASE_URL}api/dlps/${dlpId}/document`;

  // OCR worker (lazy, single instance) + per-page word cache. Fail-safe: on any error OCR is
  // disabled and the viewer falls back to the vision-bbox band.
  const workerRef = useRef<any>(null);
  const workerInit = useRef<Promise<any> | null>(null);
  const ocrDisabled = useRef(false);
  const ocrCache = useRef<Record<number, OcrWord[]>>({});
  const reqToken = useRef(0);

  useEffect(() => { onSelectRef.current = onSelectNode; }, [onSelectNode]);
  useEffect(() => () => { try { workerRef.current?.terminate?.(); } catch { /* noop */ } }, []);

  const anchored = useMemo(() => nodes.filter(n => n.source?.page), [nodes]);
  const withBbox = useMemo(() => anchored.filter(n => n.source?.bbox), [anchored]);

  // Anchored regions in document order (page, then vertical position) — drives Prev/Next nav.
  const ordered = useMemo(
    () => [...withBbox].sort((a, b) =>
      (a.source!.page! - b.source!.page!) || (a.source!.bbox![1] - b.source!.bbox![1])),
    [withBbox],
  );
  const selIdx = selectedNodeId ? ordered.findIndex(n => n.id === selectedNodeId) : -1;
  const gotoIdx = (i: number) => { const n = ordered[i]; if (n) onSelectNode?.(n.id); };

  async function getWorker(): Promise<any> {
    if (workerRef.current) return workerRef.current;
    if (ocrDisabled.current) return null;
    if (!workerInit.current) {
      workerInit.current = (async () => {
        try {
          await loadScript(TESSERACT_JS);
          const T = window.Tesseract;
          if (!T?.createWorker) throw new Error('tesseract missing');
          const w = await T.createWorker('eng');
          workerRef.current = w;
          return w;
        } catch { ocrDisabled.current = true; return null; }
      })();
    }
    return workerInit.current;
  }

  async function ocrPage(page: number, canvas: HTMLCanvasElement, worker: any): Promise<OcrWord[]> {
    if (ocrCache.current[page]) return ocrCache.current[page];
    const { data } = await worker.recognize(canvas, {}, { blocks: true });
    const words: OcrWord[] = [];
    const push = (w: any) => { if (w?.bbox) words.push({ text: String(w.text || ''), x0: w.bbox.x0, y0: w.bbox.y0, x1: w.bbox.x1, y1: w.bbox.y1 }); };
    if (Array.isArray(data?.words) && data.words.length) data.words.forEach(push);
    else if (Array.isArray(data?.blocks)) {
      for (const b of data.blocks) for (const p of (b.paragraphs || [])) for (const l of (p.lines || [])) for (const w of (l.words || [])) push(w);
    }
    ocrCache.current[page] = words;
    return words;
  }

  // ── 1. Render the PDF once per document ──────────────────────────────────────
  useEffect(() => {
    let cancelled = false;
    pageEls.current = {};
    ocrCache.current = {};
    async function render() {
      try {
        await loadScript(PDFJS_JS);
        if (cancelled) return;
        const pdfjsLib = window.pdfjsLib;
        if (!pdfjsLib) throw new Error('pdfjs did not load');
        pdfjsLib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER;
        setStatus('loading-pdf');
        const resp = await fetch(docUrl);
        if (!resp.ok) throw new Error(`Document fetch failed: ${resp.status}`);
        const buf = await resp.arrayBuffer();
        if (cancelled || !containerRef.current) return;
        const pdf = await pdfjsLib.getDocument({ data: buf }).promise;
        if (cancelled || !containerRef.current) return;
        setStatus('rendering');
        containerRef.current.innerHTML = '';
        for (let p = 1; p <= pdf.numPages; p++) {
          if (cancelled) return;
          const page = await pdf.getPage(p);
          const vp = page.getViewport({ scale: SCALE });
          const pageDiv = document.createElement('div');
          pageDiv.dataset.page = String(p);
          pageDiv.style.cssText =
            `position:relative;width:${vp.width}px;height:${vp.height}px;margin:0 auto 10px;background:white;box-shadow:0 1px 6px rgba(0,0,0,0.25);flex-shrink:0`;
          const canvas = document.createElement('canvas');
          canvas.width = vp.width; canvas.height = vp.height;
          canvas.style.cssText = 'position:absolute;top:0;left:0;display:block';
          pageDiv.appendChild(canvas);
          await page.render({ canvasContext: canvas.getContext('2d')!, viewport: vp }).promise;
          const overlay = document.createElement('div');
          overlay.className = 'rb-overlay';
          overlay.style.cssText = `position:absolute;top:0;left:0;width:${vp.width}px;height:${vp.height}px`;
          pageDiv.appendChild(overlay);
          if (!cancelled && containerRef.current) containerRef.current.appendChild(pageDiv);
          pageEls.current[p] = { el: pageDiv, w: vp.width, h: vp.height, canvas };
        }
        if (!cancelled) setStatus('ready');
      } catch (e: any) {
        if (!cancelled) { setErrorMsg(e?.message ?? String(e)); setStatus('error'); }
      }
    }
    render();
    return () => { cancelled = true; };
  }, [docUrl]);

  // ── 2. (Re)build region overlays when the PDF is ready or nodes change ────────
  useEffect(() => {
    if (status !== 'ready') return;
    overlayEls.current = {};
    baseGeom.current = {};
    for (const p of Object.keys(pageEls.current)) {
      const ov = pageEls.current[+p].el.querySelector('.rb-overlay') as HTMLElement | null;
      if (ov) ov.innerHTML = '';
    }
    for (const n of withBbox) {
      const meta = pageEls.current[n.source!.page!];
      if (!meta) continue;
      const ov = meta.el.querySelector('.rb-overlay') as HTMLElement | null;
      if (!ov) continue;
      // Fallback geometry: a full-width band at the vision-bbox vertical position. OCR refines
      // this onto the actual text on select; this band shows if OCR is unavailable / no match.
      const [, y, , h] = n.source!.bbox!;
      const PAD = 7;
      const top = Math.max(0, y * meta.h - PAD);
      const height = Math.min(Math.max(22, h * meta.h + PAD * 2), meta.h - top);
      const geom = { left: `${0.035 * meta.w}px`, top: `${top}px`, width: `${0.93 * meta.w}px`, height: `${height}px` };
      const div = document.createElement('div');
      div.className = 'rb-region';
      div.title = n.label;
      Object.assign(div.style, geom);
      const label = document.createElement('span');
      label.className = 'rb-label';
      label.textContent = n.source!.section ? `§ ${n.source!.section}` : n.label;
      div.appendChild(label);
      div.addEventListener('click', (e) => { e.stopPropagation(); onSelectRef.current?.(n.id); });
      ov.appendChild(div);
      overlayEls.current[n.id] = div;
      baseGeom.current[n.id] = geom;
    }
  }, [status, withBbox]);

  // ── 3. Select: scroll, show the fallback band, then OCR-refine onto the real text ─
  useEffect(() => {
    if (status !== 'ready' || !selectedNodeId) return;
    const token = ++reqToken.current;
    Object.values(overlayEls.current).forEach(el => el.classList.remove('selected', 'flash'));
    const node = nodes.find(n => n.id === selectedNodeId);
    const page = node?.source?.page;
    if (page && pageEls.current[page]) {
      pageEls.current[page].el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    const el = overlayEls.current[selectedNodeId];
    if (!el || !node) { setLocating(false); return; }
    // reset to the fallback band (in case a prior selection moved it onto OCR text)
    const base = baseGeom.current[selectedNodeId];
    if (base) Object.assign(el.style, base);
    el.classList.add('selected', 'flash');
    setTimeout(() => { if (reqToken.current === token) el.classList.remove('flash'); }, 2200);

    // OCR-refine (best-effort, cached per page)
    (async () => {
      const meta = page ? pageEls.current[page] : null;
      if (!meta?.canvas) return;
      const worker = await getWorker();
      if (!worker || reqToken.current !== token) return;
      setLocating(true);
      try {
        const words = await ocrPage(page!, meta.canvas, worker);
        if (reqToken.current !== token) return;
        const m = findRegion(node, words, meta.h);
        if (m && reqToken.current === token) {
          el.style.left = `${m.left}px`;
          el.style.top = `${m.top}px`;
          el.style.width = `${m.width}px`;
          el.style.height = `${m.height}px`;
          el.classList.add('flash');
          setTimeout(() => { if (reqToken.current === token) el.classList.remove('flash'); }, 1400);
        }
      } catch { /* keep the fallback band */ }
      finally { if (reqToken.current === token) setLocating(false); }
    })();
  }, [selectedNodeId, status, nodes]);

  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <div style={{ flexShrink: 0, padding: '6px 12px', borderBottom: '1px solid var(--line)',
                    fontSize: 12, color: 'var(--muted)', background: '#fafbff', minHeight: 30,
                    display: 'flex', alignItems: 'center', gap: 8 }}>
        {status === 'ready' ? (
          anchored.length > 0
            ? <span>
                {locating
                  ? <em style={{ color: 'var(--brand-deep)' }}>Locating text on the page…</em>
                  : <>Select a node to highlight its source text · <strong style={{ color: 'var(--brand-deep)' }}>{withBbox.length}</strong> region(s)</>}
              </span>
            : <span>No source anchors on this DLP — re-extract it to enable region highlighting.</span>
        ) : status === 'error'
            ? <span style={{ color: '#b3261e' }} title={errorMsg}>Failed to load PDF — check console</span>
            : <span>{status === 'loading-lib' ? 'Loading PDF viewer…' : status === 'loading-pdf' ? 'Fetching document…' : 'Rendering pages…'}</span>}

        {status === 'ready' && ordered.length > 0 && (
          <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
            <button
              className="btn ghost"
              title="Previous source region"
              onClick={() => gotoIdx(selIdx <= 0 ? 0 : selIdx - 1)}
              disabled={selIdx <= 0}
              style={{ padding: '2px 6px', display: 'inline-flex', alignItems: 'center', opacity: selIdx <= 0 ? 0.4 : 1 }}
            >
              <ChevronLeft size={14} />
            </button>
            <span style={{ whiteSpace: 'nowrap', minWidth: 96, textAlign: 'center' }}>
              {selIdx >= 0 ? <>Region <strong style={{ color: 'var(--brand-deep)' }}>{selIdx + 1}</strong> / {ordered.length}</> : <>Region — / {ordered.length}</>}
            </span>
            <button
              className="btn ghost"
              title="Next source region"
              onClick={() => gotoIdx(selIdx < 0 ? 0 : Math.min(ordered.length - 1, selIdx + 1))}
              disabled={selIdx >= ordered.length - 1}
              style={{ padding: '2px 6px', display: 'inline-flex', alignItems: 'center', opacity: selIdx >= ordered.length - 1 ? 0.4 : 1 }}
            >
              <ChevronRight size={14} />
            </button>
          </div>
        )}
      </div>
      <div style={{ flex: 1, overflow: 'auto', background: '#525659', padding: '12px 16px',
                    display: 'flex', flexDirection: 'column' }}>
        <div ref={containerRef} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }} />
      </div>
    </div>
  );
}
