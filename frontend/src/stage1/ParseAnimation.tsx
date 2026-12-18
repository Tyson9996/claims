import { useEffect, useState } from 'react';
import { Sparkles, FileText, Network, Workflow } from 'lucide-react';

const STEPS = [
  { Icon: FileText, text: 'Reading source document — DLP PDF (DIN 01-200-115)…' },
  { Icon: Sparkles, text: 'Extracting candidate rules…  found 11 rule blocks.' },
  { Icon: Workflow, text: 'Inferring decision tree topology…' },
  { Icon: Network,  text: 'Mapping inputs to canonical Data Model variables…' },
  { Icon: Sparkles, text: 'Validating outputs and target-node references…' },
];

interface Props { onDone: () => void; }

export default function ParseAnimation({ onDone }: Props) {
  const [i, setI] = useState(0);
  useEffect(() => {
    const id = setInterval(() => {
      setI(curr => {
        if (curr >= STEPS.length - 1) {
          clearInterval(id);
          setTimeout(onDone, 500);
          return curr;
        }
        return curr + 1;
      });
    }, 700);
    return () => clearInterval(id);
  }, [onDone]);

  return (
    <div className="placeholder-page" style={{ maxWidth: 540, marginTop: 60 }}>
      <Sparkles size={42} color="var(--brand)" />
      <h2>Catalyst is parsing the DLP…</h2>
      <p style={{ color: 'var(--muted)', fontSize: 13.5 }}>
        The agent is reading the source procedure and converting it into a versioned, validatable JSON flow graph.
      </p>
      <div style={{ marginTop: 22, textAlign: 'left', display: 'flex', flexDirection: 'column', gap: 12 }}>
        {STEPS.map((s, idx) => {
          const Icon = s.Icon;
          const done = idx < i;
          const active = idx === i;
          return (
            <div key={idx} style={{
              display: 'flex', alignItems: 'center', gap: 10,
              opacity: idx <= i ? 1 : 0.35,
              color: done ? 'var(--ok, #0f7b3a)' : active ? 'var(--brand)' : 'var(--muted)',
              fontSize: 13.5, fontWeight: active ? 700 : 500,
            }}>
              <Icon size={16} />
              <span>{s.text}</span>
              {done && <span style={{ marginLeft: 'auto', fontSize: 11 }}>✓</span>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
