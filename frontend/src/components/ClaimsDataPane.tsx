import { createContext, useContext, useEffect, useRef, useState, type CSSProperties } from 'react';
import type { Claim, ClaimLine, PendLine } from '../types';

export type SubTab = 'claim' | 'member' | 'provider' | 'holds' | 'lines';

// ── "Verify in source" highlight ───────────────────────────────────────────
// When a reviewer clicks a source link in the Recommendation tab, we jump to the right data
// sub-tab AND highlight the exact row the value came from. The clicked {variable, value} is
// provided via context so any row can decide whether it's the match — no prop drilling.
type Highlight = { variable: string; value: string } | null;
const HighlightCtx = createContext<Highlight>(null);

// Words too generic — or shared across sibling rows in a tab — to identify a specific field by
// NAME. Kept in a stop-list so field-name matching keys off the distinctive token only.
const HL_STOP = new Set([
  'the', 'of', 'on', 'a', 'an', 'and', 'to', 'from', 'this', 'per', 'for',
  'claim', 'code', 'codes', 'number', 'id', 'remaining', 'provider', 'vendor', 'member', 'info',
  'level', 'total', 'held', 'pending', 'prp10', 'line', 'lines', 'rate', 'amount', 'date', 'status', 'header',
]);
function _norm(s: unknown): string {
  return String(s ?? '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
}
// Field-name match: does the clicked variable name a distinctive token this row's key carries?
function _keyHit(hlVar: string, key: string): boolean {
  const a = _norm(hlVar).split(' ').filter(t => t.length >= 3 && !HL_STOP.has(t));
  const b = new Set(_norm(key).split(' ').filter(Boolean));
  return a.length > 0 && a.some(t => b.has(t));
}
// Score how well one row (its field name + displayed value) matches the clicked {variable, value}.
// Higher = better; 0 = no match. Exact value beats field-name beats a distinctive substring, so a
// short value like "MAS" can't out-rank the field it actually belongs to.
function _score(hl: Highlight, key: string, value: unknown): number {
  if (!hl) return 0;
  const hVal = _norm(hl.value), val = _norm(value);
  let s = 0;
  if (hVal && val && hVal === val) s = Math.max(s, 100);                               // exact value
  if (_keyHit(hl.variable, key)) s = Math.max(s, 80);                                  // field-name match
  const distinctive = hVal.length >= 3 && (/[a-z]/.test(hVal) || hVal.replace(/[^0-9]/g, '').length >= 4);
  if (distinctive && val.length >= 3) {
    if (val.includes(hVal)) s = Math.max(s, 55);                                       // value contained in the row
    else if (hVal.includes(val)) s = Math.max(s, 30);                                  // row contained in the value
  }
  // Distinctive shared token — e.g. a procedure code "A6583" inside "A6583 (HCPCS)" matching the
  // line "…A6583 RT…". Only code-like tokens (>= 4 chars containing a digit) count, so short/common
  // tokens ("RT", "20") never trigger a match.
  const hTokens = hVal.split(' ').filter(t => t.length >= 4 && /[0-9]/.test(t));
  if (hTokens.length) {
    const vTokens = new Set(val.split(' '));
    if (hTokens.some(t => vTokens.has(t))) s = Math.max(s, 50);
  }
  return s;
}
// Index of the SINGLE best-matching row (only one row ever highlights). -1 = no match.
// Used on the scalar KV tabs (Claim / Member / Provider) so a short value like "MAS" can't light up
// several sibling rows.
function bestMatch(hl: Highlight, rows: Array<{ key: string; value: unknown }>): number {
  if (!hl) return -1;
  let best = -1, bestScore = 0;
  rows.forEach((r, i) => { const sc = _score(hl, r.key, r.value); if (sc > bestScore) { bestScore = sc; best = i; } });
  return best;
}
// Indices of ALL rows that match strongly (>= minScore). Used on the LIST tabs (Service Lines,
// Hold Codes) where one value legitimately spans multiple rows — e.g. "Procedure codes =
// A6583, A6583, A6593, A6593" highlights every line carrying one of those codes, and
// "pend_codes = ['PRP10']" highlights every PRP10 hold. The 50 floor keeps it to real matches
// (exact value / distinctive substring / code token), never the weak reverse-substring (30).
function allMatches(hl: Highlight, rows: Array<{ key: string; value: unknown }>, minScore = 50): number[] {
  if (!hl) return [];
  const out: number[] = [];
  rows.forEach((r, i) => { if (_score(hl, r.key, r.value) >= minScore) out.push(i); });
  return out;
}
const HL_STYLE: CSSProperties = { background: '#fff3bf', boxShadow: 'inset 3px 0 0 #f59f00' };

// A <tr> that highlights + scrolls into view when it is THE match for the current source click.
function HlRow({ on, children }: { on: boolean; children: React.ReactNode }) {
  const ref = useRef<HTMLTableRowElement>(null);
  useEffect(() => {
    if (on && ref.current) ref.current.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }, [on]);
  return <tr ref={ref} style={on ? HL_STYLE : undefined}>{children}</tr>;
}

// ── Shared key/value table with single-best-match highlighting ─────────────
type Field = { k: string; v: string | number | null | undefined; divider?: boolean };
function KVTable({ fields }: { fields: Field[] }) {
  const hl = useContext(HighlightCtx);
  const winner = bestMatch(hl, fields.map(f => (f.divider ? { key: '', value: '' } : { key: f.k, value: f.v ?? '' })));
  return (
    <table className="kv-table">
      <tbody>
        {fields.map((f, i) => f.divider
          ? <RowDivider key={i} />
          : <HlRow key={i} on={i === winner}><th>{f.k}</th><td>{f.v ?? '—'}</td></HlRow>)}
      </tbody>
    </table>
  );
}

const tabs: { id: SubTab; label: string }[] = [
  { id: 'claim',    label: 'Claim Information'    },
  { id: 'member',   label: 'Member Information'   },
  { id: 'provider', label: 'Provider / Vendor'    },
  { id: 'holds',    label: 'Hold Codes'           },
  { id: 'lines',    label: 'Service Lines'        },
];

// ── Static lookup dicts (no network calls) ─────────────────────────────────

const POS_DESC: Record<string, string> = {
  '11': 'Office',
  '12': 'Home',
  '21': 'Inpatient Hospital',
  '22': 'On Campus – Outpatient Hospital',
  '23': 'Emergency Room',
  '24': 'Ambulatory Surgical Center',
  '31': 'Skilled Nursing Facility',
  '32': 'Nursing Facility',
  '49': 'Independent Clinic',
  '50': 'Federally Qualified Health Center',
  '65': 'End-Stage Renal Disease Facility',
  '71': 'Public Health Clinic',
  '81': 'Independent Laboratory',
};

// Reverse lookup: POS description → CMS numeric code (e.g. "Home" → "12").
const POS_CODE_BY_NAME: Record<string, string> = Object.fromEntries(
  Object.entries(POS_DESC).map(([code, name]) => [name.toLowerCase(), code]),
);

// The claim record may carry POS as a numeric code ("12") OR as a name in the code slot ("Home").
// Resolve to the CMS numeric code + description without inventing anything: a numeric value is
// looked up directly; a name is reverse-mapped to its standard CMS code (12 = Home).
function resolvePos(posCode?: string, placeOfService?: string): { code: string; desc: string } {
  const raw = (posCode ?? '').toString().trim();
  if (/^\d+$/.test(raw)) return { code: raw, desc: POS_DESC[raw] ?? '—' };
  const name = raw || (placeOfService ?? '').toString().trim();
  const code = POS_CODE_BY_NAME[name.toLowerCase()];
  if (code) return { code, desc: POS_DESC[code] };
  return { code: raw || '—', desc: name || '—' };
}

const CPT_DESC: Record<string, string> = {
  '19303': 'Mastectomy, simple, complete',
  '19304': 'Mastectomy, subcutaneous',
  '19307': 'Mastectomy, modified radical',
  '38525': 'Bx/exc lymph node, open, deep axillary',
  '20220': 'Biopsy, bone, trocar/needle; superficial',
  '20611': 'Arthrocentesis, major joint — w/o US',
  '20606': 'Arthrocentesis, intermediate joint — w/o US',
  '27447': 'Arthroplasty, knee, condyle + plateau, total',
  '27130': 'Arthroplasty, acetabular + proximal femoral prosthetic replacement',
  '15734': 'Muscle, myocutaneous, or fasciocutaneous flap; trunk',
  '49321': 'Laparoscopy, surgical; with biopsy (single or multiple)',
  '49186': 'Sclerotherapy of a peritoneal cyst',
  '99213': 'Office/outpatient visit, est, moderate complexity',
  '99214': 'Office/outpatient visit, est, moderate-high complexity',
  '20983': 'Ablation therapy, bone tumor; percutaneous',
  'E0849': 'Tilt-in-space wheelchair; mechanically powered',
  'J1100': 'Injection, dexamethasone sodium phosphate, 1 mg',
  'J3301': 'Injection, triamcinolone acetonide, not otherwise specified, 10 mg',
  '3008F': 'Body mass index (BMI), documented',
};

const HOLD_DESC: Record<string, string> = {
  'PRP10': 'Manual pricing required',
  'PRI03': 'Out of network',
  'CEI04': 'Code edit — no recommendation returned',
  'CEI07': 'Modifier added based on code editor',
  'AUH09': 'Authorize claim with hold',
  'AUH12': 'Authorization not found',
  'BED03': 'Bed days review',
  'CED11': 'Claim edit — deny',
  'CGD01': 'Cigna guideline — authorization required',
  'CP137': 'Correct provider',
  'CLP23': 'Claim level pend 23',
};

interface Props {
  claim: Claim;
  active?: SubTab;                     // controlled active sub-tab (for "jump to source system")
  onTabChange?: (t: SubTab) => void;
  highlight?: Highlight;              // exact {variable, value} to highlight (from a source click)
}

export default function ClaimsDataPane({ claim, active: activeProp, onTabChange, highlight = null }: Props) {
  const [activeState, setActiveState] = useState<SubTab>('claim');
  const active = activeProp ?? activeState;
  const setActive = (t: SubTab) => { setActiveState(t); onTabChange?.(t); };
  return (
    <HighlightCtx.Provider value={highlight}>
      <div style={{ height: '100%', display: 'flex', flexDirection: 'column' }}>
        <div className="pane-tabs" style={{ padding: '10px 18px', flexWrap: 'wrap' }}>
          {tabs.map(t => (
            <button
              key={t.id}
              onClick={() => setActive(t.id)}
              className={`pane-tab underline ${active === t.id ? 'selected' : ''}`}
              style={{ fontSize: 12.5 }}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="pane-body">
          {active === 'claim'    && <ClaimInfoTab    claim={claim} />}
          {active === 'member'   && <MemberInfoTab   claim={claim} />}
          {active === 'provider' && <ProviderInfoTab claim={claim} />}
          {active === 'holds'    && <HoldCodesTab    claim={claim} />}
          {active === 'lines'    && <ServiceLinesTab claim={claim} />}
        </div>
      </div>
    </HighlightCtx.Provider>
  );
}

// ── Tab: Claim Information ─────────────────────────────────────────────────

function ClaimInfoTab({ claim }: { claim: Claim }) {
  const claimType = claim.claim_form === 'CMS-1500' ? 'Professional'
                  : claim.claim_form === 'UB-04'    ? 'Facility'
                  : (claim.claim_form || '—');
  // Claim Path is only meaningful for the E/I trait; other values (e.g. a network code
  // like "KPNET") are not a path, so don't render them here.
  const path = claim.claim_trait === 'E' ? 'External'
             : claim.claim_trait === 'I' ? 'Encounter'
             : '—';
  const diagStr = Array.isArray(claim.diagnosis_codes)
    ? claim.diagnosis_codes.join(', ')
    : (claim.diagnosis_codes || '—');
  const procLines = claim.lines || [];
  const procSummary = procLines.length
    ? Array.from(new Set(procLines.map(l => l.cpt).filter(Boolean))).join(', ')
    : (claim.line_cpt || '—');

  return (
    <KVTable fields={[
      { k: 'Plan Claim #',            v: claim.new_claim_id || claim.claim_number },
      { k: 'Claim Type',            v: claimType },
      { k: 'Claim Status',          v: claim.claim_status },
      ...(path && path !== '—' ? [{ k: 'Claim Path', v: path }] : []),
      { k: 'LOB',                   v: claim.lob },
      { k: 'Region',                v: claim.region },
      { k: 'Group Name',            v: claim.group_number || '—' },
      { k: 'Statement From',        v: claim.dos_from },
      { k: 'Statement To',          v: claim.dos_to },
      { k: 'Claim Received Date',   v: claim.received_date },
      { k: 'POS',                   v: resolvePos(claim.pos_code, claim.place_of_service).code },
      ...(claim.bill_type ? [{ k: 'Bill Type', v: claim.bill_type }] : []),
      { k: 'Member ID',             v: claim.member_id },
      { k: 'Prior Auth',            v: claim.prior_auth_id || '—' },
      { k: 'COB',                   v: claim.cob || '—' },
      { k: 'Diagnosis Summary',     v: diagStr },
      { k: 'Procedure Summary',     v: procSummary },
      { k: 'Number of Lines',       v: claim.num_lines },
      { divider: true, k: '', v: '' },
      { k: 'Header Billed',           v: fmt(claim.billed_amount) },
      { k: 'Header Allowed',          v: fmt(claim.header_allowed ?? 0) },
      { k: 'Header Paid',             v: fmt(claim.header_paid ?? 0) },
      { k: 'Header Denied',           v: fmt(claim.header_denied ?? 0) },
      { k: 'Header Member Liability', v: fmt(claim.header_member_liability ?? 0) },
    ]} />
  );
}

// ── Tab: Member Information ────────────────────────────────────────────────

function MemberInfoTab({ claim }: { claim: Claim }) {
  const ageOnDos = calcAge(claim.member_dob, claim.dos_from);
  const demo = claim.demographics || {};
  const elig = claim.eligibility || {};
  const memberZip = claim.member_zip || demo.zip || claim.pos_zip;
  return (
    <KVTable fields={[
      { k: 'Member ID',    v: claim.member_id },
      { k: 'Member Name',  v: claim.member_name },
      { k: 'DOB',          v: claim.member_dob },
      { k: 'Age on DOS',   v: ageOnDos != null ? String(ageOnDos) : undefined },
      { k: 'Gender',       v: demo.gender },
      { k: 'Relationship', v: claim.relationship || demo.subscriber_relationship },
      { k: 'Member State', v: claim.member_state || demo.state },
      { k: 'Address',      v: claim.member_address || demo.address_line1 },
      { k: 'City',         v: demo.city },
      { k: 'Member Zip',   v: memberZip },
      { k: 'Group Name',   v: claim.group_number },
      { k: 'Plan Start',   v: claim.plan_start },
      { k: 'Plan End',     v: claim.plan_end },
      { divider: true, k: '', v: '' },
      { k: 'Deductible Remaining',  v: elig.deductible_balance != null ? fmt(elig.deductible_balance) : undefined },
      { k: 'Coinsurance Rate',      v: elig.coinsurance_rate != null ? `${Math.round(elig.coinsurance_rate * 100)}%` : undefined },
      { k: 'Out-of-Pocket Max Met', v: elig.moop_met ? 'yes' : 'N/A' },
    ]} />
  );
}

// ── Tab: Provider / Vendor Information ────────────────────────────────────

function ProviderInfoTab({ claim }: { claim: Claim }) {
  const pos = resolvePos(claim.pos_code, claim.place_of_service);
  return (
    <KVTable fields={[
      { k: 'Provider ID',     v: claim.provider_id },
      { k: 'Provider Name',   v: claim.provider_name },
      { k: 'Vendor ID',       v: claim.vendor_id },
      { k: 'Vendor Name',     v: claim.vendor_name },
      { k: 'TIN',             v: claim.tin || claim.provider_tin },
      { k: 'NPI',             v: claim.npi || claim.provider_npi },
      { k: 'Specialty',       v: claim.vendor_specialty },
      { k: 'In / Out of Network', v: claim.network_status },
      { k: 'Contracted',      v: claim.contracted == null ? undefined : (claim.contracted ? 'Contracted' : 'Non-Contracted') },
      { k: 'POS Code',        v: pos.code },
      { k: 'POS Description',  v: pos.desc },
    ]} />
  );
}

// ── Tab: Hold Code Information ─────────────────────────────────────────────

function HoldCodesTab({ claim }: { claim: Claim }) {
  const hl = useContext(HighlightCtx);
  const pends: PendLine[] = claim.pend_lines || [];

  // Fallback: if no pend_lines, synthesise rows from hold_codes
  const rows: Array<{ code: string; type: string; level: string; line: string; desc: string }> =
    pends.length
      ? pends.map(p => ({
          code:  p.hold_code,
          type:  p.info_indicator || 'PEND',
          level: Number(p.is_line) === 1 ? 'Line' : 'Header',
          line:  Number(p.is_line) === 1 ? String(p.line_number) : '—',
          desc:  HOLD_DESC[p.hold_code] || p.hold_code,
        }))
      : (Array.isArray(claim.hold_codes) ? claim.hold_codes : []).map(c => ({
          code: c, type: 'PEND', level: 'Header', line: '—',
          desc: HOLD_DESC[c] || c,
        }));

  if (rows.length === 0) {
    return <p style={{ padding: 16, color: 'var(--muted)', fontSize: 13 }}>No hold codes.</p>;
  }

  // Single best-matching hold row. Codes match by value ("pend_codes = ['PRP10']" → PRP10 row);
  // for hold-attribute clicks (e.g. "Hold level") with no code in the value, fall back to the
  // PRP10 row (the pend being worked), else the first row.
  // ALL matching hold rows (e.g. "pend_codes = ['PRP10']" lights up every PRP10 pend — one per held
  // line). Hold-attribute clicks (e.g. "Hold level") with no code in the value fall back to every
  // PRP10 row (the pend being worked), else the first row.
  const winners = new Set<number>(allMatches(hl, rows.map(r => ({ key: r.code, value: `${r.code} ${r.type} ${r.level} ${r.line} ${r.desc}` }))));
  if (winners.size === 0 && hl && /hold|pend|level|line/.test(_norm(hl.variable))) {
    rows.forEach((r, i) => { if (r.code === 'PRP10') winners.add(i); });
    if (winners.size === 0) winners.add(0);
  }
  const firstWinner = winners.size ? Math.min(...winners) : -1;

  const badgeColor = (type: string) => {
    if (type === 'PEND')  return { background: '#fff3cd', color: '#856404', border: '1px solid #ffc107' };
    if (type === 'DENY')  return { background: '#f8d7da', color: '#842029', border: '1px solid #dc3545' };
    return { background: '#cfe2ff', color: '#084298', border: '1px solid #0d6efd' }; // INFO
  };

  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="kv-table" style={{ width: '100%' }}>
        <thead>
          <tr>
            <th style={{ textAlign: 'left' }}>Code</th>
            <th style={{ textAlign: 'left' }}>Type</th>
            <th style={{ textAlign: 'left' }}>Level</th>
            <th style={{ textAlign: 'right' }}>Line</th>
            <th style={{ textAlign: 'left' }}>Description</th>
            <th style={{ textAlign: 'left' }}>Status</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const on = winners.has(i);
            return (
            <tr key={i}
                ref={el => { if (el && i === firstWinner) el.scrollIntoView({ block: 'center' }); }}
                style={on ? HL_STYLE : undefined}>
              <td style={{ fontWeight: 600 }}>{r.code}</td>
              <td>
                <span style={{
                  ...badgeColor(r.type),
                  padding: '1px 6px', borderRadius: 4, fontSize: 11, fontWeight: 600,
                }}>
                  {r.type}
                </span>
              </td>
              <td>{r.level}</td>
              <td style={{ textAlign: 'right' }}>{r.line}</td>
              <td style={{ color: 'var(--muted)', fontSize: 12 }}>{r.desc}</td>
              <td>
                <span style={{
                  padding: '1px 6px', borderRadius: 4, fontSize: 11,
                  background: '#d1e7dd', color: '#0a3622', border: '1px solid #a3cfbb',
                }}>
                  Open
                </span>
              </td>
            </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// ── Tab: Service Lines ─────────────────────────────────────────────────────

function ServiceLinesTab({ claim }: { claim: Claim }) {
  const hl = useContext(HighlightCtx);
  const pends = claim.pend_lines || [];
  // ALL PRP10-held lines (a claim can pend the same code on several lines, e.g. bilateral RT/LT).
  const heldLineNos = pends.filter(p => p.hold_code === 'PRP10').map(p => Number(p.line_number));
  const heldSet = new Set<number>(heldLineNos);

  const displayLines: ClaimLine[] = claim.lines?.length
    ? claim.lines
    : (claim.line_cpt ? [{
        line_number: 1,
        cpt: claim.line_cpt,
        modifiers: Array.isArray(claim.modifier_codes) ? claim.modifier_codes
                   : (claim.modifier_codes ? [String(claim.modifier_codes)] : []),
        billed:    Number(claim.line_charge) || undefined,
        pos:       claim.pos_code,
        units:     Number(claim.line_units) || undefined,
        rev_code:  claim.line_rev_code ?? null,
        dos_from:  claim.dos_from,
        dos_to:    claim.dos_to,
      }] : []);

  // Map line_number → hold codes that sit on that line
  const lineHolds: Record<number, string[]> = {};
  for (const p of pends) {
    if (Number(p.is_line) === 1) {
      const n = Number(p.line_number);
      lineHolds[n] = [...(lineHolds[n] || []), p.hold_code];
    }
  }

  // Single best-matching line for a source click (by CPT/held-line value). The held line is
  // always shown in pink regardless; this adds the yellow highlight when a specific line matches.
  // ALL matching lines (e.g. "Procedure codes = A6583, A6583, A6593, A6593" lights up every line
  // carrying one of those codes; "Held lines = 3, 4" lights up lines 3 and 4).
  const winners = new Set<number>(allMatches(hl, displayLines.map(ln => ({
    key: 'service line',
    value: `line ${ln.line_number} ${ln.cpt || ''} ${(ln.modifiers || []).join(' ')}`,
  }))));
  // A line click that doesn't pin specific lines by code/number (e.g. "Modifiers", "Units",
  // "Billed") falls back to ALL PRP10-held lines — the lines actually being worked — not just one.
  if (winners.size === 0 && hl && heldSet.size) {
    displayLines.forEach((ln, i) => { if (heldSet.has(Number(ln.line_number))) winners.add(i); });
  }
  const firstWinner = winners.size ? Math.min(...winners) : -1;

  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="kv-table" style={{ width: '100%', fontSize: 12 }}>
        <thead>
          <tr>
            <th style={{ textAlign: 'right' }}>Line</th>
            <th>Holds</th>
            <th>CPT</th>
            <th>Description</th>
            <th>Rev</th>
            <th>Modifiers</th>
            <th>DOS</th>
            <th style={{ textAlign: 'right' }}>POS</th>
            <th style={{ textAlign: 'right' }}>Units</th>
            <th style={{ textAlign: 'right' }}>Billed</th>
            <th style={{ textAlign: 'right' }}>Allowed</th>
            <th style={{ textAlign: 'right' }}>Paid</th>
            <th style={{ textAlign: 'right' }}>Denied</th>
            <th style={{ textAlign: 'right' }}>Copay</th>
            <th style={{ textAlign: 'right' }}>Ded</th>
            <th style={{ textAlign: 'right' }}>Coins</th>
            <th>Diagnosis</th>
          </tr>
        </thead>
        <tbody>
          {displayLines.map((ln, li) => {
            const held = heldSet.has(Number(ln.line_number));
            const holds = lineHolds[Number(ln.line_number)] || [];
            const dosStr = ln.dos_from
              ? (ln.dos_to && ln.dos_to !== ln.dos_from ? `${ln.dos_from} – ${ln.dos_to}` : ln.dos_from)
              : '—';
            const on = winners.has(li);
            return (
              <tr key={ln.line_number}
                  ref={el => { if (el && li === firstWinner) el.scrollIntoView({ block: 'center' }); }}
                  style={{ ...(held ? { background: '#fdecef', fontWeight: 600 } : {}), ...(on ? HL_STYLE : {}) }}>
                <td style={{ textAlign: 'right' }}>
                  {ln.line_number}{held ? ' ◀' : ''}
                </td>
                <td style={{ fontSize: 11, color: '#856404' }}>
                  {holds.length ? holds.join(', ') : '—'}
                </td>
                <td style={{ fontFamily: 'monospace' }}>{ln.cpt || '—'}</td>
                <td style={{ color: 'var(--muted)', maxWidth: 140, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={ln.description || CPT_DESC[ln.cpt] || ''}>
                  {ln.description || CPT_DESC[ln.cpt] || '—'}
                </td>
                <td>{ln.rev_code || '—'}</td>
                <td>{(ln.modifiers && ln.modifiers.length) ? ln.modifiers.join(', ') : '—'}</td>
                <td style={{ whiteSpace: 'nowrap' }}>{dosStr}</td>
                <td style={{ textAlign: 'right' }}>{ln.pos || '—'}</td>
                <td style={{ textAlign: 'right' }}>{ln.units ?? '—'}</td>
                <td style={{ textAlign: 'right' }}>{ln.billed != null ? fmtN(ln.billed) : '—'}</td>
                <td style={{ textAlign: 'right' }}>{fmtN(ln.line_allowed ?? 0)}</td>
                <td style={{ textAlign: 'right' }}>{fmtN(ln.line_paid ?? 0)}</td>
                <td style={{ textAlign: 'right' }}>{fmtN(ln.line_denied ?? 0)}</td>
                <td style={{ textAlign: 'right' }}>{fmtN(ln.line_copay ?? 0)}</td>
                <td style={{ textAlign: 'right' }}>{fmtN(ln.line_deductible ?? 0)}</td>
                <td style={{ textAlign: 'right' }}>{fmtN(ln.line_coinsurance ?? 0)}</td>
                <td style={{ fontSize: 11, color: 'var(--muted)' }}>{ln.line_diagnosis || '—'}</td>
              </tr>
            );
          })}
          {displayLines.length === 0 && (
            <tr><td colSpan={17} style={{ color: 'var(--muted)' }}>No line detail.</td></tr>
          )}
        </tbody>
      </table>
      {heldLineNos.length > 0 && (
        <p style={{ fontSize: 12, color: 'var(--muted)', marginTop: 10 }}>
          ◀ PRP10 held on line{heldLineNos.length > 1 ? 's' : ''} {heldLineNos.join(', ')}.
        </p>
      )}
    </div>
  );
}

// ── Helpers ────────────────────────────────────────────────────────────────

function RowDivider() {
  return (
    <tr>
      <td colSpan={2} style={{ padding: '4px 0', borderBottom: '1px solid var(--border)' }} />
    </tr>
  );
}

function fmt(v: number | string | undefined | null): string {
  if (v == null || v === '') return '$0.00';
  const n = typeof v === 'string' ? parseFloat(v) : v;
  if (isNaN(n)) return String(v);
  return '$' + n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmtN(v: number | undefined | null): string {
  if (v == null) return '—';
  return '$' + v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function calcAge(dob: string | undefined, refDate: string | undefined): number | null {
  if (!dob || !refDate) return null;
  try {
    const d = new Date(dob);
    const r = new Date(refDate);
    let age = r.getFullYear() - d.getFullYear();
    const m = r.getMonth() - d.getMonth();
    if (m < 0 || (m === 0 && r.getDate() < d.getDate())) age--;
    return age >= 0 ? age : null;
  } catch { return null; }
}
