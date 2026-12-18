import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { BellRing, CheckCircle2, AlertCircle, Loader2, ExternalLink, X, CheckCheck, Trash2, Minus } from 'lucide-react';
import { useJobs } from '../jobs';
import type { DlpJob, JobStep, NotificationItem } from '../types';

function timeAgo(iso: string): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return '';
  const s = Math.floor((Date.now() - t) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return new Date(iso).toLocaleString();
}

export default function Notifications() {
  const nav = useNavigate();
  const { notifications, jobsById, markAllRead, markRead, removeNotification, clearAll } = useJobs();

  // Opening the page clears the unread badge.
  useEffect(() => { markAllRead(); }, [markAllRead]);

  // 1s ticker so the per-step "elapsed" counters advance live (so a long step never looks frozen).
  const [, setTick] = useState(0);
  useEffect(() => { const id = setInterval(() => setTick(t => t + 1), 1000); return () => clearInterval(id); }, []);

  function open(n: NotificationItem) {
    markRead(n.id);
    if (n.status === 'done' && n.dlp_id) nav(`/catalyst/${n.dlp_id}`);
  }

  return (
    <div className="workspace scroll">
      <div className="breadcrumb-row">
        <div className="breadcrumb-tab">
          <BellRing size={15} style={{ marginRight: 6, verticalAlign: -2 }} /><span>Notifications</span>
        </div>
        <div className="breadcrumb-meta" style={{ gap: 8 }}>
          <button className="btn ghost" onClick={markAllRead}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <CheckCheck size={13} /> Mark all read
          </button>
          {notifications.length > 0 && (
            <button className="btn ghost" onClick={clearAll}
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: '#b00020', border: '1px solid #f0c4c9' }}>
              <Trash2 size={13} /> Clear all
            </button>
          )}
        </div>
      </div>

      {notifications.length === 0 ? (
        <div className="placeholder-page" style={{ paddingTop: 60 }}>
          <BellRing size={44} color="var(--brand)" style={{ marginBottom: 12 }} />
          <h2>No notifications yet</h2>
          <p style={{ color: 'var(--muted)' }}>
            When you upload a DLP, its extraction runs in the background and a notification appears here when it's ready.
          </p>
        </div>
      ) : (
        <div style={{ background: 'white', border: '1px solid var(--line)', borderRadius: 12,
                      overflowX: 'hidden', overflowY: 'auto', maxHeight: 'calc(100vh - 190px)' }}>
          {notifications.map((n, i) => {
            const tone = n.status === 'done' ? '#0f7b3a' : n.status === 'error' ? '#b3261e' : 'var(--brand)';
            const Icon = n.status === 'done' ? CheckCircle2 : n.status === 'error' ? AlertCircle : Loader2;
            const clickable = n.status === 'done' && !!n.dlp_id;
            return (
              <div key={n.id}
                   onClick={() => open(n)}
                   style={{
                     display: 'flex', gap: 12, alignItems: 'flex-start', padding: '14px 16px',
                     borderTop: i === 0 ? 'none' : '1px solid var(--line)',
                     background: n.read ? 'white' : '#f5f9ff',
                     cursor: clickable ? 'pointer' : 'default',
                   }}>
                <Icon size={18} color={tone}
                      style={n.status === 'processing'
                        ? { animation: 'spin 0.9s linear infinite', flexShrink: 0, marginTop: 1 }
                        : { flexShrink: 0, marginTop: 1 }} />
                <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <span style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--ink)' }}>{n.title}</span>
                    {!n.read && <span style={{ width: 7, height: 7, borderRadius: '50%', background: 'var(--brand)' }} />}
                  </div>
                  <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 2 }}>{n.body}</div>
                  <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 4 }}>{timeAgo(n.ts)}</div>
                  {n.status === 'processing' && <ProgressHeader job={jobsById[n.id]} />}
                  <StepTracker job={jobsById[n.id]} />
                </div>
                {clickable && (
                  <button className="btn ghost" onClick={(e) => { e.stopPropagation(); open(n); }}
                          style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <ExternalLink size={13} /> Open
                  </button>
                )}
                <button onClick={(e) => { e.stopPropagation(); removeNotification(n.id); }}
                        title="Dismiss"
                        style={{ border: 0, background: 'transparent', cursor: 'pointer', color: 'var(--muted)', padding: 4 }}>
                  <X size={14} />
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function fmtDur(s: number): string {
  s = Math.max(0, Math.floor(s));
  const m = Math.floor(s / 60);
  return m > 0 ? `${m}m ${s % 60}s` : `${s}s`;
}

// The up-front roadmap (mirrors the backend "Extraction Plan" PLAN: line). Each phase is matched
// against real step names so the reviewer always sees what's done / running / still to come.
const PLAN_PHASES: Array<{ label: string; match: RegExp }> = [
  { label: 'Reading document',           match: /Text Extracted|Vision Transcription|Scanned PDF/i },
  { label: 'Generating flow',            match: /AI Flow Generation|Document Map/i },
  { label: 'Extracting scenarios',       match: /Scenario Extraction|Shared Subprocess|Section-Aware Enrichment|Mapped Pipeline/i },
  { label: 'Assembling & de-duplicating',match: /Assembly|Coverage|Structure Analysis/i },
  { label: 'Wiring & validation',        match: /External Systems|Wiring Manifest|Flow Validation|Rubric Gate|Code Dependencies/i },
  { label: 'Ready for review',           match: /Ready for Review/i },
];

// Matches the per-unit progress emitted by both pipelines: "Section 7/23", "Scenario 4/18",
// "Subprocess 2/18" — so the bar + ETA work for the mapped and legacy paths alike.
const UNIT_RE = /(Section|Scenario|Subprocess)\s+(\d+)\s*\/\s*(\d+)/;

// Live progress for an in-flight extraction: phase checklist + unit bar + overall ETA + a per-step
// elapsed counter that advances every second (so a long step is visibly working, never a frozen circle).
function ProgressHeader({ job }: { job?: DlpJob }) {
  const steps = (job?.steps || []) as Array<JobStep & { at?: string }>;
  if (steps.length === 0) return null;
  const last = steps[steps.length - 1];
  const lastAt = last.ts || last.at;
  const elapsed = lastAt ? (Date.now() - new Date(lastAt).getTime()) / 1000 : 0;

  // current unit "X / N" from the most recent step that has it (Section/Scenario/Subprocess)
  let x = 0, n = 0, unit = 'Step';
  for (let i = steps.length - 1; i >= 0; i--) {
    const m = UNIT_RE.exec(steps[i].detail || '');
    if (m) { unit = m[1]; x = +m[2]; n = +m[3]; break; }
  }
  // average seconds/unit from unit-step timestamps → overall ETA + "running long" flag
  let eta = 0, avg = 0, longRun = false;
  if (n > 0 && x > 1) {
    const times = steps
      .filter(s => UNIT_RE.test(s.detail || '') && (s.ts || s.at))
      .map(s => new Date((s.ts || s.at) as string).getTime());
    if (times.length >= 2) {
      avg = (times[times.length - 1] - times[0]) / 1000 / (times.length - 1);
      eta = Math.max(0, avg * (n - x) - Math.min(elapsed, avg));
      longRun = avg > 0 && elapsed > 2 * avg;
    }
  }
  const pct = n > 0 ? Math.round(((x - 1) / n) * 100) : 0;

  // phase checklist: a phase is "done" once a LATER phase has started; the latest matched phase is current.
  let curPhase = -1;
  for (const s of steps) {
    const idx = PLAN_PHASES.findIndex(p => p.match.test(s.step || ''));
    if (idx > curPhase) curPhase = idx;
  }

  return (
    <div style={{ marginTop: 8 }}>
      {curPhase >= 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 10px', marginBottom: 8 }}>
          {PLAN_PHASES.map((p, i) => {
            const done = i < curPhase, cur = i === curPhase;
            return (
              <span key={p.label} style={{ fontSize: 11, display: 'inline-flex', alignItems: 'center', gap: 4,
                           color: done ? '#0f7b3a' : cur ? 'var(--brand)' : 'var(--muted)',
                           fontWeight: cur ? 700 : 500 }}>
                {done ? '✓' : cur ? '▸' : '○'} {p.label}
              </span>
            );
          })}
        </div>
      )}
      {n > 0 && (
        <>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, marginBottom: 4 }}>
            <span style={{ color: 'var(--ink)', fontWeight: 600 }}>{unit} {x} of {n}</span>
            <span style={{ color: 'var(--muted)' }}>{eta > 0 ? `~${fmtDur(eta)} left` : 'estimating…'}</span>
          </div>
          <div style={{ height: 6, background: '#eef0f3', borderRadius: 3, overflow: 'hidden' }}>
            <div style={{ width: `${pct}%`, height: '100%', background: 'var(--brand)', transition: 'width .4s' }} />
          </div>
        </>
      )}
      <div style={{ fontSize: 12, color: longRun ? '#b85c00' : 'var(--muted)', marginTop: 6 }}>
        ⏱ {last.step}: running {fmtDur(elapsed)}{longRun ? ' — taking longer than usual…' : ''}
      </div>
    </div>
  );
}

function StepIcon({ s, size }: { s: JobStep; size: number }) {
  if (s.status === 'error') return <AlertCircle size={size} color="#b3261e" style={{ flexShrink: 0, marginTop: 1 }} />;
  if (s.status === 'warn')  return <AlertCircle size={size} color="#b85c00" style={{ flexShrink: 0, marginTop: 1 }} />;
  if (s.status === 'skipped') return <Minus size={size} color="var(--muted)" style={{ flexShrink: 0, marginTop: 1 }} />;
  return <CheckCircle2 size={size} color="#0f7b3a" style={{ flexShrink: 0, marginTop: 1 }} />;
}

// Live extraction tracker — shows which stages the background job has reached.
function StepTracker({ job }: { job?: DlpJob }) {
  const steps = job?.steps || [];
  if (steps.length === 0) return null;
  const processing = job?.status === 'processing';
  return (
    <div style={{ marginTop: 10, borderTop: '1px dashed var(--line)', paddingTop: 10,
                  display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: 0.04, textTransform: 'uppercase',
                    color: 'var(--muted)' }}>
        {processing ? 'Extraction progress' : 'Extraction steps'}
      </div>
      {steps.map((s, i) => {
        const running = processing && i === steps.length - 1;
        return (
          <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'flex-start', fontSize: 12 }}>
            {running
              ? <Loader2 size={13} color="var(--brand)"
                         style={{ animation: 'spin 0.9s linear infinite', flexShrink: 0, marginTop: 1 }} />
              : <StepIcon s={s} size={13} />}
            <div style={{ flex: 1, minWidth: 0 }}>
              <span style={{ fontWeight: running ? 600 : 500, color: running ? 'var(--brand)' : 'var(--ink)' }}>
                {s.step}{s.count && s.count > 1 ? ` ×${s.count}` : ''}
              </span>
              {s.detail && (
                <span style={{ color: 'var(--muted)' }}>
                  {' — '}{s.detail.length > 90 ? s.detail.slice(0, 90) + '…' : s.detail}
                </span>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
