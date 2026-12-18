import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Workflow, FileText, ArrowRight, type LucideIcon } from 'lucide-react';
import { api } from '../api';
import type { Claim, InventoryRow } from '../types';

export default function Landing() {
  const [dlps, setDlps] = useState<InventoryRow[]>([]);
  const [claims, setClaims] = useState<Claim[]>([]);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([api.listDlps(), api.listClaims()])
      .then(([d, c]) => { setDlps(d); setClaims(c); })
      .catch(e => setErr(String(e)));
  }, []);

  const inFlight = dlps.filter(d => d.status === 'New' || d.status === 'In Progress' || d.status === 'Pending Approval').length;
  const active   = dlps.filter(d => d.status === 'Active').length;

  if (err) return <div className="placeholder-page"><h2>Backend not reachable</h2><p>{err}</p></div>;

  return (
    <div className="workspace" style={{ alignItems: 'center', justifyContent: 'center' }}>
      <div style={{ textAlign: 'center', marginTop: 40, marginBottom: 28 }}>
        <div style={{ fontSize: 13, letterSpacing: 0.1, textTransform: 'uppercase', color: 'var(--brand-deep)', fontWeight: 700 }}>
          SynOps Health · Claims Audit &amp; DTP Catalyst
        </div>
        <h1 style={{ margin: '6px 0 4px', fontSize: 26, fontWeight: 600 }}>What would you like to do?</h1>
        <div style={{ color: 'var(--muted)', fontSize: 14 }}>Pick the workspace you need. You can switch any time from the side rail.</div>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 380px))', gap: 22, justifyContent: 'center' }}>
        <Tile
          to="/dtp-inventory"
          eyebrow="Stage 1"
          title="DTP Catalyst"
          desc="Upload, parse, and validate the desk-level procedures (DLPs) that your Claims Agent will follow."
          accent="#A100FF"
          Icon={Workflow}
          stats={[
            { label: 'In flight',   value: inFlight   },
            { label: 'Active in KB', value: active     },
            { label: 'Total DLPs',  value: dlps.length },
          ]}
          cta="Open Catalyst"
        />
        <Tile
          to="/claims"
          eyebrow="Stage 2"
          title="Claims Audit"
          desc="Walk pended claims through the validated DLP, reviewing each step before release."
          accent="#460073"
          Icon={FileText}
          stats={[
            { label: 'Awaiting review', value: claims.length },
          ]}
          cta="Open Claims"
        />
      </div>

      <div style={{ marginTop: 38, color: 'var(--muted)', fontSize: 12.5, textAlign: 'center' }}>
        Tip: the side rail also takes you straight to <strong>DLP Inventory</strong>, the queue, and the knowledge base.
      </div>

    </div>
  );
}

interface TileProps {
  to: string;
  eyebrow: string;
  title: string;
  desc: string;
  Icon: LucideIcon;
  accent: string;
  cta: string;
  stats?: { label: string; value: number | string }[];
}

function Tile({ to, eyebrow, title, desc, Icon, accent, cta, stats }: TileProps) {
  return (
    <Link to={to} style={{ textDecoration: 'none', color: 'inherit' }}>
      <div style={{
        background: 'white',
        border: '1px solid var(--line)',
        borderRadius: 16,
        padding: 24,
        position: 'relative',
        overflow: 'hidden',
        boxShadow: '0 4px 18px rgba(0,59,113,0.06)',
        transition: '0.18s',
        height: '100%',
      }}
      onMouseEnter={e => Object.assign(e.currentTarget.style, { transform: 'translateY(-3px)', boxShadow: '0 12px 32px rgba(0,59,113,0.12)' })}
      onMouseLeave={e => Object.assign(e.currentTarget.style, { transform: 'translateY(0)', boxShadow: '0 4px 18px rgba(0,59,113,0.06)' })}
      >
        <div style={{ position: 'absolute', top: 0, left: 0, right: 0, height: 4, background: accent }} />

        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 14 }}>
          <div style={{ width: 44, height: 44, borderRadius: 10,
                        background: `linear-gradient(135deg, ${accent}, ${accent}aa)`,
                        color: 'white', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <Icon size={22} color="white" />
          </div>
          <div>
            <div style={{ fontSize: 11, letterSpacing: 0.1, textTransform: 'uppercase', color: 'var(--muted)', fontWeight: 700 }}>{eyebrow}</div>
            <div style={{ fontSize: 19, fontWeight: 700, color: 'var(--ink)' }}>{title}</div>
          </div>
        </div>

        <p style={{ color: 'var(--muted)', fontSize: 13.5, margin: '0 0 18px' }}>{desc}</p>

        {stats && (
          <div style={{ display: 'grid',
                         // A single stat shouldn't stretch across the whole card (looked stretched on
                         // Stage 2's lone "Awaiting review"); size it to its content instead.
                         gridTemplateColumns: stats.length === 1 ? 'minmax(120px, max-content)' : `repeat(${stats.length}, 1fr)`,
                         gap: 10, marginBottom: 18 }}>
            {stats.map(s => (
              <div key={s.label} style={{
                background: 'var(--brand-soft)', borderRadius: 8, padding: '8px 10px',
              }}>
                <div style={{ fontSize: 18, fontWeight: 700, color: 'var(--brand-deep)' }}>{s.value}</div>
                <div style={{ fontSize: 10.5, color: 'var(--muted)', textTransform: 'uppercase', letterSpacing: 0.05, fontWeight: 600 }}>{s.label}</div>
              </div>
            ))}
          </div>
        )}

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: accent, fontWeight: 700, fontSize: 13 }}>
          {cta} <ArrowRight size={15} />
        </div>
      </div>
    </Link>
  );
}
