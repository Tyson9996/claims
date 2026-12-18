/**
 * DlpDocPaneV2 — Rubberband playground
 * Renders the PDF using PDF.js (loaded from CDN, no npm install).
 * Hovering over any text line fuzzy-matches it against flow node
 * labels/descriptions and fires onNodeHover(nodeId | null).
 */
import { useEffect, useRef, useState, useCallback } from 'react';
import type { FlowDoc, FlowNode } from '../types';

declare global {
  interface Window { pdfjsLib: any; }
}

// jsdelivr is more reliable than cdnjs for specific versions
const PDFJS_JS     = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.min.js';
const PDFJS_WORKER = 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/build/pdf.worker.min.js';

// ── fuzzy match ──────────────────────────────────────────────────────────────
function fuzzyMatch(text: string, nodes: FlowNode[]): FlowNode | null {
  const words = text.toLowerCase().split(/\W+/).filter(w => w.length > 3);
  if (words.length < 2) return null;
  let best: FlowNode | null = null;
  let bestScore = 1;
  for (const n of nodes) {
    const hay = `${n.label} ${n.description ?? ''}`.toLowerCase();
    const score = words.filter(w => hay.includes(w)).length;
    if (score > bestScore) { bestScore = score; best = n; }
  }
  return best;
}

// ── CDN loader ───────────────────────────────────────────────────────────────
function loadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    if (document.querySelector(`script[src="${src}"]`)) { resolve(); return; }
    const s = document.createElement('script');
    s.src = src;
    s.onload  = () => resolve();
    s.onerror = () => reject(new Error(`Failed to load ${src}`));
    document.head.appendChild(s);
  });
}

// ── component ────────────────────────────────────────────────────────────────
interface Props {
  flow: FlowDoc;
  onNodeHover: (nodeId: string | null) => void;
}

type Status = 'loading-lib' | 'loading-pdf' | 'rendering' | 'ready' | 'error';

export default function DlpDocPaneV2({ flow, onNodeHover }: Props) {
  const containerRef  = useRef<HTMLDivElement>(null);
  const callbackRef   = useRef(onNodeHover);
  const timerRef      = useRef<ReturnType<typeof setTimeout>>();
  const [status,       setStatus]      = useState<Status>('loading-lib');
  const [errorMsg,     setErrorMsg]    = useState('');
  const [matchedNode,  setMatchedNode] = useState<FlowNode | null>(null);
  const [numPages,     setNumPages]    = useState(0);
  const docUrl = `${import.meta.env.BASE_URL}api/dlps/${flow.dlp_id}/document`;

  // Keep callback ref fresh without re-running the PDF render effect
  useEffect(() => { callbackRef.current = onNodeHover; }, [onNodeHover]);

  useEffect(() => {
    let cancelled = false;

    async function renderPdf() {
      try {
        // 1. Load PDF.js from CDN
        await loadScript(PDFJS_JS);
        if (cancelled) return;
        const pdfjsLib = window.pdfjsLib;
        if (!pdfjsLib) throw new Error('pdfjs-dist did not set window.pdfjsLib');
        pdfjsLib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER;

        setStatus('loading-pdf');

        // 2. Fetch PDF bytes first (avoids PDF.js URL handling issues)
        const resp = await fetch(docUrl);
        if (!resp.ok) throw new Error(`Document fetch failed: ${resp.status} ${resp.statusText}`);
        const arrayBuffer = await resp.arrayBuffer();
        if (cancelled) return;

        // 3. Open PDF from ArrayBuffer
        const pdf = await pdfjsLib.getDocument({ data: arrayBuffer }).promise;
        if (cancelled || !containerRef.current) return;
        setNumPages(pdf.numPages);
        setStatus('rendering');
        containerRef.current.innerHTML = '';

        // 3. Render every page
        for (let p = 1; p <= pdf.numPages; p++) {
          if (cancelled) return;
          const page = await pdf.getPage(p);
          const vp   = page.getViewport({ scale: 1.4 });

          // Page wrapper
          const pageDiv = document.createElement('div');
          pageDiv.dataset.page = String(p);
          pageDiv.style.cssText = [
            `position: relative`,
            `width: ${vp.width}px`,
            `height: ${vp.height}px`,
            `margin: 0 auto 8px`,
            `background: white`,
            `box-shadow: 0 1px 6px rgba(0,0,0,0.2)`,
            `flex-shrink: 0`,
          ].join(';');

          // Canvas
          const canvas = document.createElement('canvas');
          canvas.width  = vp.width;
          canvas.height = vp.height;
          canvas.style.cssText = `position:absolute;top:0;left:0;display:block`;
          pageDiv.appendChild(canvas);
          await page.render({ canvasContext: canvas.getContext('2d')!, viewport: vp }).promise;

          // Text layer (transparent spans for hover detection)
          const textContent = await page.getTextContent();
          const textDiv = document.createElement('div');
          textDiv.style.cssText = [
            `position:absolute;top:0;left:0`,
            `width:${vp.width}px;height:${vp.height}px`,
            `overflow:hidden`,
            `pointer-events:none`,
          ].join(';');

          for (const item of textContent.items as any[]) {
            if (!item.str?.trim()) continue;
            const tx = pdfjsLib.Util.transform(vp.transform, item.transform);
            const [a, b, c, d, e, f] = tx;
            const fontH = Math.hypot(c, d);

            const span = document.createElement('span');
            span.textContent    = item.str;
            span.className      = 'rb-text';
            span.style.cssText  = [
              `position:absolute;left:0;top:0`,
              `font-size:${fontH}px`,
              `font-family:sans-serif`,
              `white-space:pre`,
              `color:transparent`,
              `pointer-events:auto`,
              `cursor:default`,
              `transform:matrix(${a},${b},${c},${d},${e},${f})`,
              `transform-origin:0% 0%`,
            ].join(';');

            // Hover handler on each span
            span.addEventListener('mouseenter', () => {
              clearTimeout(timerRef.current);
              timerRef.current = setTimeout(() => {
                if (cancelled) return;

                // Collect text from the same visual line (within ±10px vertically)
                const rect     = span.getBoundingClientRect();
                const midY     = rect.top + rect.height / 2;
                const allSpans = Array.from(pageDiv.querySelectorAll<HTMLElement>('.rb-text'));

                const lineText = allSpans
                  .filter(s => {
                    const r = s.getBoundingClientRect();
                    return Math.abs((r.top + r.height / 2) - midY) < 10;
                  })
                  .map(s => s.textContent ?? '')
                  .join(' ');

                // Also gather the 3 preceding lines for section context
                const prevText = allSpans
                  .filter(s => {
                    const r = s.getBoundingClientRect();
                    const d = rect.top - r.top;
                    return d > 0 && d < 80;
                  })
                  .map(s => s.textContent ?? '')
                  .join(' ');

                const matched = fuzzyMatch(`${prevText} ${lineText}`, flow.nodes);
                setMatchedNode(matched);
                callbackRef.current(matched?.id ?? null);
              }, 100);
            });

            textDiv.appendChild(span);
          }

          pageDiv.appendChild(textDiv);
          if (!cancelled && containerRef.current) {
            containerRef.current.appendChild(pageDiv);
          }
        }

        if (!cancelled) setStatus('ready');
      } catch (err: any) {
        console.error('[DlpDocPaneV2]', err);
        if (!cancelled) {
          setErrorMsg(err?.message ?? String(err));
          setStatus('error');
        }
      }
    }

    renderPdf();
    return () => { cancelled = true; clearTimeout(timerRef.current); };
  }, [docUrl, flow.nodes]);

  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>

      {/* ── Rubberband indicator bar ── */}
      <div style={{
        flexShrink: 0,
        padding: '5px 12px',
        borderBottom: '1px solid var(--line)',
        fontSize: 12,
        display: 'flex', alignItems: 'center', gap: 8,
        background: matchedNode ? '#f0f4ff' : '#fafbff',
        transition: 'background 0.2s',
        minHeight: 30,
      }}>
        <span style={{
          width: 8, height: 8, borderRadius: '50%', flexShrink: 0,
          background: matchedNode ? 'var(--brand)' : 'var(--line)',
          transition: 'background 0.2s',
        }} />
        {status === 'loading-lib'  && <span style={{ color: 'var(--muted)' }}>Loading PDF viewer…</span>}
        {status === 'loading-pdf'  && <span style={{ color: 'var(--muted)' }}>Fetching document…</span>}
        {status === 'rendering'    && <span style={{ color: 'var(--muted)' }}>Rendering {numPages} pages…</span>}
        {status === 'error'        && <span style={{ color: '#b3261e' }} title={errorMsg}>Failed to load PDF — check console</span>}
        {status === 'ready' && (
          matchedNode
            ? <>
                <span style={{ color: 'var(--brand-deep)', fontWeight: 600 }}>{matchedNode.label}</span>
                <span style={{ color: 'var(--muted)' }}>— scroll right to see rule</span>
              </>
            : <span style={{ color: 'var(--muted)' }}>Hover document text to link a node</span>
        )}
      </div>

      {/* ── PDF canvas scroll area ── */}
      <div style={{
        flex: 1, overflow: 'auto', background: '#525659',
        padding: '12px 16px',
        display: 'flex', flexDirection: 'column',
      }}>
        <div ref={containerRef} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }} />
      </div>
    </div>
  );
}
