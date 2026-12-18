import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Search, Play, ChevronRight, ChevronDown,
  RotateCcw, ArrowUp, ArrowDown, ChevronsUpDown,
  CheckCircle2, XCircle, ExternalLink,
} from 'lucide-react';
import { isVisibleClaim } from '../visibleClaims';

interface Scenario {
  id: string;
  dlp_id: string;
  dlp_code: string;
  title: string;
  expected: string;
  description: string;
  claim: Record<string, unknown>;
}

interface ReasoningStep {
  node_id: string;
  node_label?: string;
  kind?: 'decision' | 'action';
  decision: string;
  rationale: string;
  dlp_excerpt?: string | null;
  dlp_lines?: string | null;
  narrative?: string;
}

interface Pricing {
  allowed: number; coinsurance: number; deductible?: number; paid: number; denied: number;
}

interface RunResult {
  disposition: string;
  color: string;
  outcome_title: string;
  outcome_body: string;
  pricing?: Pricing | null;
  walk_narrative?: string;
  reasoning: ReasoningStep[];
  path: string[];
}

const money = (n: number) => '$' + (n ?? 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function PricingBreakdown({ p }: { p: Pricing }) {
  const rows: [string, number, string][] = [
    ['Allowed', p.allowed, 'var(--ink)'],
    ['Coinsurance', p.coinsurance, '#b85c00'],
    ['Paid', p.paid, '#0f7b3a'],
    ['Denied', p.denied, '#b00020'],
  ];
  return (
    <div style={{
      border: '1px solid var(--line)', borderRadius: 8, padding: '10px 14px', marginBottom: 14,
      background: '#fbfdfb',
    }}>
      <div style={{ fontSize: 10, fontWeight: 700, color: 'var(--muted)', letterSpacing: 0.08, textTransform: 'uppercase', marginBottom: 7 }}>
        Pricing
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 24 }}>
        {rows.map(([k, v, c]) => (
          <div key={k} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <span style={{ fontSize: 11, color: 'var(--muted)' }}>{k}</span>
            <span style={{ fontSize: 15, fontWeight: 700, color: c }}>{money(v)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

type SortCol = 'case_id' | 'dlp_code' | 'member' | 'dos' | 'recommendation' | null;
type SortDir = 'asc' | 'desc';

const DLP_COLORS: Record<string, { bg: string; fg: string }> = {
  AUH12:  { bg: '#e8edff', fg: '#3340a0' },
  PRP10:  { bg: '#fff3e0', fg: '#b85c00' },
  DUP01:  { bg: '#fdecea', fg: '#b00020' },
  CLH130: { bg: '#e6f4ec', fg: '#0f7b3a' },
  WCHC0040: { bg: '#ede7f6', fg: '#5e35b1' },
};

const OUTCOME: Record<string, { bg: string; fg: string; label: string }> = {
  priced:     { bg: '#e6f4ec', fg: '#0f7b3a', label: 'Priced'   },
  linked:     { bg: '#e6f4ec', fg: '#0f7b3a', label: 'Link'     },
  overridden: { bg: '#fff3e0', fg: '#b85c00', label: 'Override' },
  denied:     { bg: '#fdecea', fg: '#b00020', label: 'Deny'     },
  routed:     { bg: '#E6F0F6', fg: '#003B71', label: 'Route'    },
  escalated:  { bg: '#E6F0F6', fg: '#003B71', label: 'Escalate' },
  unknown:    { bg: '#eef0f3', fg: '#5b6470', label: 'Review'   },
};

const th: React.CSSProperties = {
  textAlign: 'left', padding: '10px 14px',
  borderBottom: '1px solid var(--line)',
  whiteSpace: 'nowrap', userSelect: 'none',
};
const td: React.CSSProperties = { padding: '11px 14px', verticalAlign: 'middle' };

function DlpBadge({ code }: { code: string }) {
  const s = DLP_COLORS[code] || { bg: '#eef0f3', fg: '#5b6470' };
  return (
    <span style={{
      display: 'inline-block', padding: '2px 9px', borderRadius: 999,
      fontSize: 11, fontWeight: 700, background: s.bg, color: s.fg,
    }}>{code}</span>
  );
}

function RecoBadge({ disposition }: { disposition: string }) {
  const s = OUTCOME[disposition] || OUTCOME.unknown;
  return (
    <span style={{
      display: 'inline-block', padding: '3px 10px', borderRadius: 999,
      fontSize: 11, fontWeight: 700, background: s.bg, color: s.fg,
    }}>Recommend: {s.label}</span>
  );
}

function SortIcon({ active, dir }: { col: string; active: boolean; dir: SortDir }) {
  if (!active) return <ChevronsUpDown size={11} style={{ opacity: 0.35, marginLeft: 4 }} />;
  return dir === 'asc'
    ? <ArrowUp   size={11} style={{ marginLeft: 4, color: 'var(--brand)' }} />
    : <ArrowDown size={11} style={{ marginLeft: 4, color: 'var(--brand)' }} />;
}

function ThSort({
  label, col, sortCol, sortDir, onSort, style,
}: {
  label: string; col: SortCol;
  sortCol: SortCol; sortDir: SortDir;
  onSort: (c: SortCol) => void;
  style?: React.CSSProperties;
}) {
  return (
    <th style={{ ...th, cursor: 'pointer', ...style }} onClick={() => onSort(col)}>
      <span style={{ display: 'inline-flex', alignItems: 'center' }}>
        {label}
        <SortIcon col={col ?? ''} active={sortCol === col} dir={sortDir} />
      </span>
    </th>
  );
}

function DetailRow({ scenario, result }: { scenario: Scenario; result: RunResult }) {
  const [reasonOpen, setReasonOpen] = useState(false);
  const c = scenario.claim;

  return (
    <tr style={{ background: '#F3F8FB' }}>
      <td colSpan={7} style={{ padding: 0 }}>
        <div style={{ padding: '16px 20px 16px 56px', borderTop: '1px solid var(--line)' }}>

          <div style={{
            background: OUTCOME[result.disposition]?.bg || '#eef0f3',
            border: `1px solid ${result.color}30`,
            borderRadius: 8, padding: '10px 14px', marginBottom: 14,
            display: 'flex', alignItems: 'flex-start', gap: 16,
          }}>
            <div style={{ flex: 1 }}>
              <div style={{ fontWeight: 700, fontSize: 12.5, color: result.color, marginBottom: 4 }}>
                {result.outcome_title}
              </div>
              <div style={{ fontSize: 12, color: 'var(--ink)', lineHeight: 1.6 }}>
                {result.outcome_body}
              </div>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 11, color: 'var(--muted)', whiteSpace: 'nowrap', paddingTop: 2 }}>
              {scenario.expected === result.disposition
                ? <CheckCircle2 size={13} color="#0f7b3a" />
                : <XCircle     size={13} color="#b00020" />}
              {scenario.expected === result.disposition
                ? 'Matched expected'
                : `Expected: ${OUTCOME[scenario.expected]?.label ?? scenario.expected}`}
            </div>
          </div>

          {result.pricing && <PricingBreakdown p={result.pricing} />}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
            <div>
              <div style={{ fontSize: 10, fontWeight: 700, color: 'var(--muted)', letterSpacing: 0.08, textTransform: 'uppercase', marginBottom: 7 }}>
                Execution Path — {result.path.length} nodes
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                {result.path.map((nid, i) => (
                  <span key={i} style={{
                    padding: '2px 8px', borderRadius: 4, fontSize: 10,
                    fontFamily: 'ui-monospace, Menlo, monospace',
                    background: i === result.path.length - 1 ? result.color : '#eef0f3',
                    color: i === result.path.length - 1 ? '#fff' : 'var(--muted)',
                    fontWeight: i === result.path.length - 1 ? 700 : 400,
                  }}>{nid}</span>
                ))}
              </div>
            </div>

            <div>
              <div style={{ fontSize: 10, fontWeight: 700, color: 'var(--muted)', letterSpacing: 0.08, textTransform: 'uppercase', marginBottom: 7 }}>
                Claim Details
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '88px 1fr', gap: '3px 8px', fontSize: 11 }}>
                {([
                  ['Member',     `${c.member_name} (${c.member_id})`],
                  ['Vendor',     c.vendor_name as string],
                  ['DOS',        c.dos_from as string],
                  ['CPT',        c.line_cpt as string],
                  ['Rev Code',   (c.line_rev_code as string) || '—'],
                  ['Info Codes', ((c.info_codes as string[]) || []).join(', ') || '—'],
                ] as [string, string][]).map(([k, v]) => [
                  <span key={k + 'k'} style={{ color: 'var(--muted)' }}>{k}</span>,
                  <span key={k + 'v'} style={{ fontWeight: 500 }}>{v}</span>,
                ])}
              </div>
            </div>
          </div>

          {result.walk_narrative && (
            <div style={{
              marginTop: 14, background: '#E6F0F6', border: '1px solid #CFE0EE',
              borderLeft: '3px solid var(--brand)', borderRadius: 6, padding: '10px 12px',
            }}>
              <div style={{
                fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
                letterSpacing: 0.06, color: 'var(--brand)', marginBottom: 4,
              }}>
                Why this outcome
              </div>
              <div style={{ fontSize: 11.5, color: 'var(--ink)', lineHeight: 1.55, whiteSpace: 'pre-wrap' }}>
                {result.walk_narrative}
              </div>
            </div>
          )}

          {result.reasoning.length > 0 && (
            <div style={{ marginTop: 14 }}>
              <button
                onClick={() => setReasonOpen(o => !o)}
                style={{
                  all: 'unset', cursor: 'pointer',
                  display: 'inline-flex', alignItems: 'center', gap: 4,
                  fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
                  letterSpacing: 0.06, color: 'var(--brand)',
                }}
              >
                {reasonOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                Step-by-step reasoning ({result.reasoning.length} steps)
              </button>

              {reasonOpen && (
                <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 5 }}>
                  {result.reasoning.map((step, i) => {
                    const isAction = step.kind === 'action';
                    const decLo = step.decision.toLowerCase();
                    const decColor = isAction
                      ? '#003B71'
                      : decLo === 'yes' || decLo === 'verified' || decLo === 'linked'
                      ? '#0f7b3a'
                      : decLo === 'no' || decLo === 'denied' || decLo === 'missing'
                      ? '#b00020'
                      : '#003B71';
                    return (
                      <div key={i} style={{
                        background: '#fff', border: '1px solid var(--line)',
                        borderRadius: 6, padding: '8px 12px',
                        display: 'flex', flexDirection: 'column', gap: 5,
                      }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--ink)', flex: 1 }}>
                            {step.node_label || step.node_id}
                          </span>
                          <span style={{
                            fontSize: 11, fontWeight: 700, padding: '1px 8px', borderRadius: 999,
                            background: decColor + '18', color: decColor,
                          }}>
                            {isAction ? 'Performed' : step.decision}
                          </span>
                        </div>
                        {step.rationale && (
                          <span style={{ fontSize: 11, color: 'var(--muted)', lineHeight: 1.5, whiteSpace: 'pre-wrap' }}>
                            {step.rationale}
                          </span>
                        )}
                        {step.dlp_excerpt && (
                          <div style={{
                            fontSize: 10.5, color: '#5b4a78', background: '#faf6ff',
                            border: '1px solid #e8d9f1', borderRadius: 5, padding: '6px 9px', lineHeight: 1.5,
                          }}>
                            <span style={{ fontWeight: 700 }}>DLP{step.dlp_lines ? ` (lines ${step.dlp_lines})` : ''}: </span>
                            <span style={{ fontStyle: 'italic' }}>&ldquo;{step.dlp_excerpt}&rdquo;</span>
                          </div>
                        )}
                        {step.narrative && (
                          <span style={{ fontSize: 11, color: 'var(--ink)', lineHeight: 1.55, whiteSpace: 'pre-wrap' }}>
                            {step.narrative}
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      </td>
    </tr>
  );
}

const ALL = 'All';

export default function ScenariosPane() {
  const nav = useNavigate();

  const [scenarios,  setScenarios]  = useState<Scenario[]>([]);
  const [results,    setResults]    = useState<Record<string, RunResult>>({});
  const [running,    setRunning]    = useState<Record<string, boolean>>({});
  const [expanded,   setExpanded]   = useState<Record<string, boolean>>({});
  const [activeDlp]  = useState(ALL);   // DLP tab strip is hidden; kept as the effective "All" filter
  const [search,     setSearch]     = useState('');
  const [loading,    setLoading]    = useState(true);
  const [runningAll, setRunningAll] = useState(false);
  const [sortCol,    setSortCol]    = useState<SortCol>(null);
  const [sortDir,    setSortDir]    = useState<SortDir>('asc');

  const injected = useRef<Set<string>>(new Set());

  useEffect(() => {
    (async () => {
      try {
        const [scenResp, cacheResp] = await Promise.all([
          fetch(`${import.meta.env.BASE_URL}api/playground/scenarios`).then(r => r.json()),
          fetch(`${import.meta.env.BASE_URL}api/playground/results`).then(r => r.json()).catch(() => ({ results: {} })),
        ]);
        // POC demo scope: show ONLY the primary MAS7012 claim (not the MAS7012-DUP duplicate, not
        // the other samples). Filtered here so every derived view — table, counts, DLP grouping — is
        // consistent from a single source.
        const list: Scenario[] = (scenResp.scenarios || []).filter((s: Scenario) =>
          isVisibleClaim(s.id, s.claim.new_claim_id as string, s.claim.claim_number as string, s.claim.claim_id as string));
        const cached: Record<string, RunResult> = cacheResp.results || {};
        setScenarios(list);
        setResults(cached);
        setLoading(false);
        // Lazy model: do NOT auto-run scenarios on load. The list renders from the cache
        // only, so opening the tab (and a backend restart) is instant. A scenario is
        // processed on demand — when the examiner opens it, clicks Process, or Re-run All.
      } catch (e) {
        console.error(e);
        setLoading(false);
      }
    })();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function runScenario(scenario: Scenario) {
    setRunning(r => ({ ...r, [scenario.id]: true }));
    try {
      const resp = await fetch(`${import.meta.env.BASE_URL}api/playground/run/${scenario.id}`, { method: 'POST' });
      if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).detail || resp.statusText);
      const data: RunResult = await resp.json();
      setResults(r => ({ ...r, [scenario.id]: data }));
    } catch (e) {
      console.error('Run failed:', e);
    } finally {
      setRunning(r => ({ ...r, [scenario.id]: false }));
    }
  }

  async function runAll() {
    setRunningAll(true);
    await Promise.all(filtered.map(s => runScenario(s)));
    setRunningAll(false);
  }

  async function openStage2(scenario: Scenario) {
    const id = scenario.id;
    // Process on FIRST open only (populates the list row + server cache). If this scenario was
    // already processed, don't re-run it — the detail view restores the existing result.
    // Fire-and-forget so navigation isn't blocked.
    if (!results[id]) void runScenario(scenario);
    if (!injected.current.has(id)) {
      await fetch(`${import.meta.env.BASE_URL}api/playground/inject/${id}`, { method: 'POST' }).catch(console.error);
      injected.current.add(id);
    }
    nav(`/claim/${scenario.claim.claim_id}?dlp=${encodeURIComponent(scenario.dlp_id)}`);
  }

  function handleSort(col: SortCol) {
    if (sortCol === col) setSortDir(d => d === 'asc' ? 'desc' : 'asc');
    else { setSortCol(col); setSortDir('asc'); }
  }

  const filtered = useMemo(() => {
    let rows = activeDlp === ALL ? scenarios : scenarios.filter(s => s.dlp_code === activeDlp);
    const q = search.trim().toLowerCase();
    if (q) rows = rows.filter(s =>
      s.title.toLowerCase().includes(q) ||
      s.dlp_code.toLowerCase().includes(q) ||
      (s.claim.member_name as string || '').toLowerCase().includes(q) ||
      (s.claim.vendor_name  as string || '').toLowerCase().includes(q) ||
      (s.claim.claim_number as string || '').toLowerCase().includes(q) ||
      (s.claim.new_claim_id as string || '').toLowerCase().includes(q),
    );
    return rows;
  }, [scenarios, activeDlp, search]);

  const sorted = useMemo(() => {
    const base = !sortCol ? [...filtered] : [...filtered].sort((a, b) => {
      let av = '', bv = '';
      if (sortCol === 'case_id')        { av = a.claim.claim_number as string; bv = b.claim.claim_number as string; }
      if (sortCol === 'dlp_code')       { av = a.dlp_code;                     bv = b.dlp_code; }
      if (sortCol === 'member')         { av = a.claim.member_name as string;  bv = b.claim.member_name as string; }
      if (sortCol === 'dos')            { av = a.claim.dos_from as string;     bv = b.claim.dos_from as string; }
      if (sortCol === 'recommendation') {
        av = results[a.id]?.disposition ?? a.expected;
        bv = results[b.id]?.disposition ?? b.expected;
      }
      return sortDir === 'asc' ? av.localeCompare(bv) : bv.localeCompare(av);
    });
    // Pin the MAS7012 live-CDID claim to the top of the list.
    const i = base.findIndex(s => s.id === 'df_208977012');
    if (i > 0) { const [pinned] = base.splice(i, 1); base.unshift(pinned); }
    return base;
  }, [filtered, sortCol, sortDir, results]);

  const runCount   = filtered.filter(s => results[s.id]).length;
  const matchCount = filtered.filter(s => results[s.id] && results[s.id].disposition === s.expected).length;
  const anyRunning = Object.values(running).some(Boolean);
  const sortProps  = { sortCol, sortDir, onSort: handleSort };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>

      {/* Controls row */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <div style={{
          display: 'flex', alignItems: 'center', gap: 4,
          border: '1px solid var(--line)', borderRadius: 999,
          padding: '5px 12px', background: 'white', flex: 1, maxWidth: 280,
        }}>
          <Search size={13} color="var(--muted)" />
          <input
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder="Search scenarios…"
            style={{ border: 0, outline: 0, fontSize: 13, background: 'transparent', width: '100%' }}
          />
        </div>
        <button
          className="btn solid-blue"
          onClick={runAll}
          disabled={runningAll || anyRunning || loading}
          style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
        >
          {(runningAll || anyRunning)
            ? <RotateCcw size={13} style={{ animation: 'spin 1s linear infinite' }} />
            : <Play size={13} />}
          Re-run All
        </button>
      </div>

      {/* DLP filter tabs intentionally hidden: the Claims Processing container shows only the
          MAS7012 claim, so the active-DLP tab strip (AUH12 / PRP10 / DUP01 …) is not surfaced. */}

      {/* Table */}
      <div style={{ background: 'white', border: '1px solid var(--line)', borderRadius: 12, overflow: 'hidden' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
          <thead>
            <tr style={{
              background: '#fafbff', color: 'var(--brand-deep)',
              fontSize: 12, letterSpacing: 0.04, textTransform: 'uppercase', fontWeight: 600,
            }}>
              <th style={{ ...th, width: 32 }} />
              <ThSort label="Case ID"        col="case_id"        {...sortProps} />
              <th style={th}>Scenario</th>
              <ThSort label="DLP / Codes"    col="dlp_code"       {...sortProps} />
              <ThSort label="Member"         col="member"         {...sortProps} />
              <ThSort label="DOS"            col="dos"            {...sortProps} />
              <ThSort label="Recommendation" col="recommendation" {...sortProps} />
            </tr>
          </thead>
          <tbody>
            {loading && (
              <tr><td colSpan={7} style={{ padding: 40, textAlign: 'center', color: 'var(--muted)' }}>
                Loading scenarios…
              </td></tr>
            )}
            {!loading && sorted.length === 0 && (
              <tr><td colSpan={7} style={{ padding: 40, textAlign: 'center', color: 'var(--muted)' }}>
                No scenarios match.
              </td></tr>
            )}
            {!loading && sorted.map(scenario => {
              const result    = results[scenario.id];
              const isRunning = !!running[scenario.id];
              const isExpanded = !!expanded[scenario.id] && !!result;
              const holds = (scenario.claim.hold_codes as string[]) || [];
              const infos = (scenario.claim.info_codes as string[]) || [];

              return (
                <>
                  <tr
                    key={scenario.id}
                    style={{
                      borderTop: '1px solid var(--line)',
                      background: isExpanded ? '#F3F8FB' : undefined,
                      cursor: result ? 'pointer' : 'default',
                    }}
                    onClick={() => result && setExpanded(e => ({ ...e, [scenario.id]: !e[scenario.id] }))}
                  >
                    <td style={{ ...td, width: 32, color: 'var(--muted)' }}>
                      {result ? (isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />) : null}
                    </td>

                    <td style={td} onClick={e => e.stopPropagation()}>
                      <button
                        onClick={() => openStage2(scenario)}
                        style={{
                          all: 'unset', cursor: 'pointer',
                          display: 'inline-flex', alignItems: 'center', gap: 4,
                          fontFamily: 'ui-monospace, Menlo, monospace',
                          fontSize: 12, fontWeight: 700,
                          color: 'var(--info)', textDecoration: 'underline',
                        }}
                        title="Open in Claims Workspace"
                      >
                        {(scenario.claim.new_claim_id || scenario.claim.claim_number) as string}
                        <ExternalLink size={11} />
                      </button>
                    </td>

                    <td style={td}>
                      <div style={{ fontWeight: 600, color: 'var(--ink)', lineHeight: 1.3 }}>
                        {scenario.title}
                      </div>
                      <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 2, maxWidth: 280, lineHeight: 1.4 }}>
                        {scenario.description.length > 90
                          ? scenario.description.slice(0, 90) + '…'
                          : scenario.description}
                      </div>
                    </td>

                    <td style={td}>
                      <div style={{ marginBottom: 5 }}>
                        <DlpBadge code={scenario.dlp_code} />
                      </div>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 3 }}>
                        {holds.map(h => <span key={h} className="tag hold">{h}</span>)}
                        {infos.map(i => <span key={i} className="tag info">{i}</span>)}
                        {holds.length === 0 && infos.length === 0 && (
                          <span style={{ fontSize: 10, color: 'var(--muted)' }}>no codes</span>
                        )}
                      </div>
                    </td>

                    <td style={td}>
                      <div style={{ fontWeight: 500 }}>{scenario.claim.member_name as string}</div>
                      <div style={{ fontSize: 11, color: 'var(--muted)', fontFamily: 'ui-monospace, Menlo, monospace' }}>
                        {scenario.claim.member_id as string}
                      </div>
                    </td>

                    <td style={{ ...td, fontSize: 12, color: 'var(--muted)' }}>
                      {scenario.claim.dos_from as string}
                    </td>

                    <td style={td} onClick={e => e.stopPropagation()}>
                      {isRunning ? (
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11, color: 'var(--muted)' }}>
                          <span style={{
                            display: 'inline-block', width: 10, height: 10,
                            border: '2px solid #c0c8d8', borderTopColor: 'var(--brand)',
                            borderRadius: '50%', animation: 'spin 0.8s linear infinite',
                          }} />
                          Computing…
                        </span>
                      ) : result ? (
                        <RecoBadge disposition={result.disposition} />
                      ) : (
                        <button
                          onClick={() => runScenario(scenario)}
                          style={{
                            all: 'unset', cursor: 'pointer',
                            display: 'inline-flex', alignItems: 'center', gap: 5,
                            fontSize: 11, fontWeight: 700, color: 'var(--brand)',
                          }}
                          title="Process this scenario"
                        >
                          <Play size={12} /> Process
                        </button>
                      )}
                    </td>
                  </tr>

                  {result && isExpanded && (
                    <DetailRow key={scenario.id + '_d'} scenario={scenario} result={result} />
                  )}
                </>
              );
            })}
          </tbody>
        </table>

        <div style={{
          borderTop: '1px solid var(--line)', padding: '10px 16px',
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          fontSize: 12, color: 'var(--muted)',
        }}>
          <div>
            {sorted.length} scenario{sorted.length !== 1 ? 's' : ''}
            {runCount > 0 && (
              <> · <strong style={{ color: 'var(--ink)' }}>{matchCount}/{runCount}</strong> matched expected</>
            )}
          </div>
          <div style={{ fontSize: 11, color: 'var(--muted)' }}>
            Isolated — no queue or CSV impact
          </div>
        </div>
      </div>
    </div>
  );
}
