import { useEffect, useState } from 'react';
import { BookOpen } from 'lucide-react';
import { Link } from 'react-router-dom';
import { api } from '../api';
import type { InventoryRow } from '../types';

export default function KnowledgeBase() {
  const [dlps, setDlps] = useState<InventoryRow[]>([]);

  useEffect(() => {
    api.listDlps().then(d => setDlps(d.filter(r => r.status === 'Active'))).catch(() => setDlps([]));
  }, []);

  return (
    <div className="workspace scroll">
      <div className="breadcrumb-tab"><span>Knowledge Base — saved DLP versions</span></div>

      <div style={{ background: 'white', border: '1px solid var(--line)', borderRadius: 12, padding: 18 }}>
        <div className="placeholder-page" style={{ marginTop: 0, marginBottom: 20 }}>
          <BookOpen size={36} color="var(--brand)" />
          <h2 style={{ marginTop: 6 }}>Knowledge Base</h2>
          <p>The catalogue of approved, version-controlled DLPs that Stage 2 executes against. New versions arrive via Stage 1 (Save to KB).</p>
        </div>

        <div className="inv-grid" style={{ marginTop: 18 }}>
          {dlps.map(d => (
            <Link key={d.dlp_id} to={`/catalyst/${d.dlp_id}`} className="inv-card" style={{ textDecoration: 'none', color: 'inherit' }}>
              <div className="row">
                <span className="id">{d.dlp_id}</span>
                <span className="tag green" style={{ marginLeft: 'auto' }}>v{d.current_version} active</span>
              </div>
              <h4>{d.dlp_name || d.title}</h4>
              <div className="meta">{d.region} · effective {d.effective_date}</div>
            </Link>
          ))}
        </div>
      </div>
    </div>
  );
}
