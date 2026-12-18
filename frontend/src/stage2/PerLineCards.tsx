// Per-held-line ITERATION cards for a line-level step. Rendered on BOTH the Recommendation tile and
// the Detailed Walkthrough so the two surfaces match. IMPORTANT: these cards show ONLY the per-line
// iteration for THIS step — the node's own input/output variables are shown separately (the normal
// Inputs table), never replaced by these. Each line-level node shows a step-appropriate view.
import { ExternalLink } from 'lucide-react';
import { classifySource } from './sourceLinks';

type ViewSource = (source: string, variable: string, value?: string) => void;

const money = (v: any) => `$${Number(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

// EXPLICIT map: node id → the per-line view it should show. A line-level node that is NOT listed
// here shows NO per-line cards (its own Inputs/Output already say what it did) — so a node like
// "What pricing method does the CDID specify?" or "Was prior auth found?" never inherits the pricing
// card. Each listed node shows ONLY content specific to that step.
const VIEW_BY_NODE: Record<string, string> = {
  decision_service_in_cdid:        'coverage',   // the CDID hierarchy walk
  action_default_language_pricing: 'pricing',    // the CDID default-language pricing calc
  action_cms_manual_fee_lookup:    'pricing',    // the Pay Per Medicare Fee Schedule calc
  decision_b_modifiers:            'needs',      // does the line need a manual modifier reduction?
  decision_d_modifiers:            'needs',
  action_sp1_regional_table_lookup: 'lookup',    // modifier → resolved rate
  decision_sp1_mas_82_as:          '82as',       // both 82 + AS?
  action_sp1_apply_by_position:    'apply',      // pre → post modifier
  // (decision_contract_language, decision_prior_auth_found, MAS-HH gate, pricer-flag, return-path,
  //  price-returned, etc. deliberately get NO per-line cards — they aren't per-line pricing steps.)
};

function viewOf(nodeId?: string): string {
  return (nodeId && VIEW_BY_NODE[nodeId]) || '';
}

// True when this node renders per-held-line cards. Used by the surfaces to explain a blank
// node-level Inputs row (a line-level step whose inputs are itemized per line, not claim-level)
// instead of showing an empty "—".
export function hasPerLineCards(nodeId?: string, perLine?: any): boolean {
  return Array.isArray(perLine) && perLine.length > 0 && perLine[0]?.line != null && viewOf(nodeId) !== '';
}

function pricingCalc(ln: any): string {
  const t = (ln.trace || []).find((s: any) => s.hierarchy === ln.hierarchy);
  return (t && t.result) ? t.result : `${ln.method || 'CDID pricing'} = ${money(ln.allowed)}`;
}

// Format a modifier step's reduction factor as a percent (1.0 -> "100%", 0.625 -> "62.5%").
function ratePct(s: any): string {
  if (!s || s.rate == null) return '';
  const p = Number(s.rate) * 100;
  return `${Number.isInteger(p) ? p : +p.toFixed(1)}%`;
}

// Per-line Input / Output for a step, derived from the per_line record. `input` = what THIS line
// brought into the step; `output` = what the step produced for it. `walk` (coverage only) is the
// ordered payment-hierarchy attempt list. Kept plain — no internal "h4/h5/h6" step numbers.
// A single displayed parameter: label + value, tagged with the source system it came from so the UI
// can hyperlink the value to that source (a fee-schedule / contract file, or a claim / member tab).
type Param = { label: string; value: string; source?: string };
const LINES = 'Claim service lines';   // service-line source → Service Lines tab

function cardIO(ln: any, view: string): { input?: Param[]; output: string; walk?: any[] } {
  const mods = (ln.modifiers || []).join(', ') || 'none';
  const steps: any[] = ln.modifier_steps || [];
  const codeUnitsBilled: Param[] = [
    { label: 'HCPCS', value: String(ln.cpt ?? ''), source: LINES },
    ...(ln.units != null  ? [{ label: 'Units',  value: String(ln.units), source: LINES }] : []),
    ...(ln.billed != null ? [{ label: 'Billed', value: money(ln.billed), source: LINES }] : []),
  ];
  const modParam: Param[] = [{ label: 'Modifier(s)', value: mods, source: mods === 'none' ? '' : LINES }];
  switch (view) {
    case 'coverage':
      return {
        input: codeUnitsBilled,
        output: ln.method ? `covered under the contract's "${ln.method}" rule` : '—',
        walk: ln.trace || [],
      };
    case 'pricing':
      return {
        input: codeUnitsBilled,
        output: `${pricingCalc(ln)}${ln.allowed != null ? ` → allowed ${money(ln.allowed)}` : ''}`,
      };
    case 'needs':
      return {
        input: modParam,
        output: (ln.modifiers || []).length ? 'manual modifier reduction needed' : 'no modifiers → no reduction needed',
      };
    case 'lookup':
      return {
        input: modParam,
        output: steps.length
          ? steps.map((s: any) => `${s.modifier} → ${s.note || (ratePct(s) + ' of allowed')}`).join('; ')
          : 'no modifiers to look up',
      };
    case '82as': {
      const up = (ln.modifiers || []).map((m: string) => String(m).toUpperCase());
      const both = up.includes('82') && up.includes('AS');
      return {
        input: modParam,
        output: both ? 'both 82 + AS present → apply AS only (Mid-Atlantic rule)' : 'not both 82 + AS → standard rules',
      };
    }
    case 'apply': {
      const rates = steps.filter((s: any) => s.rate != null).map((s: any) => `${s.modifier} ${ratePct(s)}`).join(', ');
      // pre-reduction is a computed value (Pricing) and the reduction rate comes from the regional
      // modifier table — neither is an openable source file, so they render as plain (unlinked) text.
      const input: Param[] = [
        ...(ln.pre_modifier != null ? [{ label: 'Pre-reduction', value: money(ln.pre_modifier), source: 'Pricing (this claim)' }] : []),
        ...(rates ? [{ label: 'Rate(s)', value: rates, source: 'Modifier rate table' }] : []),
      ];
      return {
        input: input.length ? input : modParam,
        output: steps.length
          ? steps.map((s: any) => `${s.modifier}: ${s.from != null && s.to != null ? `${money(s.from)} → ${money(s.to)}` : (s.note || '')}`).join('; ')
          : (ln.allowed != null ? `no reductions → ${money(ln.allowed)}` : 'no reductions'),
      };
    }
    case 'priceret':
      return { output: ln.allowed != null ? `a price was returned → ${money(ln.allowed)}` : 'no price returned' };
    default:
      return { output: `${ln.method || ''}${ln.allowed != null ? ` — ${money(ln.allowed)}` : ''}` };
  }
}

// Render a list of parameters inline — each value hyperlinked to its source (a file or a claim/member
// tab) when that source is openable, otherwise plain text. Shared by the per-step "searched" line and
// the card-level "Parameters" line so every parameter links consistently.
function ParamList({ params, onViewSource }: { params: Param[]; onViewSource?: ViewSource }) {
  return (
    <>
      {params.map((x, k) => {
        const t = (onViewSource && x.source) ? classifySource(String(x.source), String(x.label)) : null;
        return (
          <span key={k}>
            {k ? ' · ' : ''}{x.label}{' '}
            {t ? (
              <button onClick={() => onViewSource!(String(x.source), String(x.label), String(x.value))}
                      title={`Open the source: ${x.source}`}
                      style={{ all: 'unset', cursor: 'pointer', color: 'var(--brand)', fontWeight: 600,
                               textDecoration: 'underline', textUnderlineOffset: 2 }}>
                {x.value}
              </button>
            ) : <b style={{ color: 'var(--ink)' }}>{x.value}</b>}
          </span>
        );
      })}
    </>
  );
}

// Small demarcation tag. The input side is always "Parameters"; the produced side is "Results" for
// an action step or "Decision" for a decision step (role only drives the colour).
function IOTag({ role, label }: { role: 'in' | 'out'; label: string }) {
  return (
    <span style={{ display: 'inline-block', minWidth: 72, fontSize: 9.5, fontWeight: 700,
                   textTransform: 'uppercase', letterSpacing: 0.05, verticalAlign: 'top',
                   color: role === 'in' ? '#1e40af' : '#166534', marginRight: 6 }}>{label}</span>
  );
}

function CardBody({ ln, view, outLabel, onViewSource }: { ln: any; view: string; outLabel: string; onViewSource?: ViewSource }) {
  const io = cardIO(ln, view);
  return (
    <>
      {view === 'coverage' && io.walk && io.walk.length > 0 && (
        <ol style={{ margin: '0 0 6px', paddingLeft: 18 }}>
          {io.walk.map((t: any, j: number) => {
            // Show WHICH method applied, not the priced $ (that's the pricing step); strip a trailing
            // "= $X.XX" and never surface the internal step number.
            const res = String(t.result || '').replace(/\s*=\s*\$[\d,]+\.\d{2}\s*$/, '');
            // The parameters THIS level searched on (HCPCS, DOS, ZIP, locality, PFS status, …) — the
            // lookup inputs the pricing tool now emits per step. Shown under each attempt.
            const ins: any[] = Array.isArray(t.inputs) ? t.inputs : [];
            // The SOURCE FILE this level read from (also emitted by the tool). Link the method name to
            // it so the reviewer can open the DMEPOS / Physician fee schedule / CDID contract.
            const tgt = (onViewSource && t.source) ? classifySource(String(t.source), String(t.methodology || '')) : null;
            return (
              <li key={j} style={{ marginBottom: ins.length ? 3 : 0 }}>
                {tgt ? (
                  <button onClick={() => onViewSource!(String(t.source), String(t.methodology || ''))}
                          title={`Open the source: ${t.source}`}
                          style={{ all: 'unset', cursor: 'pointer', color: 'var(--brand)', fontWeight: 600,
                                   textDecoration: 'underline', textUnderlineOffset: 2,
                                   display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                    {t.methodology}<ExternalLink size={10} />
                  </button>
                ) : t.methodology}
                {res ? ` — ${res}` : ''}
                {ins.length > 0 && (
                  <div style={{ color: 'var(--muted)', fontSize: 11 }}>
                    searched: <ParamList params={ins} onViewSource={onViewSource} />
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {io.input && io.input.length > 0 && (
        <div style={{ marginBottom: 3 }}><IOTag role="in" label="Parameters" /><ParamList params={io.input} onViewSource={onViewSource} /></div>
      )}
      <div><IOTag role="out" label={outLabel} />{io.output}</div>
    </>
  );
}

export function PerLineCards({ perLine, nodeId, onViewSource }: { perLine: any; nodeId?: string; onViewSource?: ViewSource }) {
  const pl = perLine;
  if (!Array.isArray(pl) || pl.length === 0 || pl[0]?.line == null) return null;
  const view = viewOf(nodeId);
  if (!view) return null;   // node has no per-line view → show NO cards (never a generic fallback)
  // Collapse to one card when the lines are identical FOR THIS view; modifier views include the
  // modifiers in the signature so RT vs LT stay as separate cards.
  const sig = (x: any) => {
    if (view === 'coverage') return JSON.stringify({ cpt: x.cpt, trace: x.trace, hierarchy: x.hierarchy, method: x.method });
    if (view === 'pricing' || view === 'priceret') return JSON.stringify({ cpt: x.cpt, hierarchy: x.hierarchy, method: x.method, allowed: x.allowed });
    return JSON.stringify({ cpt: x.cpt, modifiers: x.modifiers, modifier_steps: x.modifier_steps });
  };
  const allSame = pl.length > 1 && pl.every((x: any) => sig(x) === sig(pl[0]));
  const cards = allSame ? [pl[0]] : pl;
  const labelFor = (ln: any) => allSame ? `Lines ${pl.map((x: any) => x.line).join(' & ')}` : `Line ${ln.line}`;
  const modsList = pl.map((x: any) => (x.modifiers || []).join('') || 'none');
  const modsDiffer = new Set(modsList).size > 1;
  const sameCode = new Set(pl.map((x: any) => x.cpt)).size === 1;
  const samePathNote = allSame
    ? (`Lines ${pl.map((x: any) => x.line).join(' & ')} are ${sameCode ? `the same code (${pl[0].cpt})` : 'equivalent here'}, so they follow the same path`
       + (modsDiffer ? `; modifiers differ (${modsList.join(', ')}) but don't affect this step.` : '.'))
    : '';
  const hdr = view === 'coverage' ? 'Coverage' : view === 'pricing' ? 'Pricing' : 'Per held line';
  // Produced-side label matches the node type: an action step yields "Results", a decision step a
  // "Decision" (node ids follow the action_/decision_ prefix convention).
  const outLabel = (nodeId || '').startsWith('action') ? 'Results' : 'Decision';
  return (
    <div style={{ marginTop: 10 }}>
      <div style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.06,
                    color: 'var(--muted)', marginBottom: 6 }}>
        {hdr + (allSame ? ` — held lines (${pl.length}), identical` : ` — per held line (${pl.length})`)}
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {cards.map((ln: any, i: number) => (
          <div key={i} style={{ border: '1px solid var(--line)', borderRadius: 8, background: 'white', overflow: 'hidden' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '7px 12px',
                          background: '#f1f5ff', borderBottom: '1px solid var(--line)' }}>
              <span style={{ padding: '1px 7px', borderRadius: 6, fontSize: 10, fontWeight: 700,
                             background: '#1e40af', color: 'white' }}>{labelFor(ln)}</span>
              <span style={{ fontSize: 12, fontWeight: 700, color: 'var(--brand-deep)' }}>
                {ln.cpt}{(!allSame && ln.modifiers?.length) ? ` ${ln.modifiers.join(',')}` : ''}
              </span>
              {ln.allowed != null && (
                <span style={{ marginLeft: 'auto', fontSize: 12, fontWeight: 700, color: '#166534' }}>{money(ln.allowed)}</span>
              )}
            </div>
            <div style={{ padding: '8px 12px', fontSize: 12, lineHeight: 1.6, color: 'var(--inkSoft)' }}>
              {allSame && samePathNote && (
                <div style={{ fontStyle: 'italic', color: 'var(--muted)', marginBottom: 6 }}>{samePathNote}</div>
              )}
              <CardBody ln={ln} view={view} outLabel={outLabel} onViewSource={onViewSource} />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
