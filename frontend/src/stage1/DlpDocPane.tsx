import { useEffect, useState } from 'react';
import { FileText, Upload } from 'lucide-react';
import type { FlowDoc } from '../types';

export default function DlpDocPane({ flow }: { flow: FlowDoc }) {
  const [status, setStatus] = useState<'loading' | 'found' | 'missing'>('loading');
  const docUrl = `${import.meta.env.BASE_URL}api/dlps/${flow.dlp_id}/document`;

  useEffect(() => {
    setStatus('loading');
    fetch(docUrl, { method: 'GET', headers: { Range: 'bytes=0-0' } })
      .then(r => setStatus(r.ok || r.status === 206 ? 'found' : 'missing'))
      .catch(() => setStatus('missing'));
  }, [docUrl]);

  if (status === 'loading') {
    return (
      <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--muted)', fontSize: 13 }}>
        Loading document…
      </div>
    );
  }

  if (status === 'found') {
    return (
      <iframe
        src={docUrl}
        title={flow.source_doc_ref}
        style={{ flex: 1, width: '100%', border: 'none', display: 'block', minHeight: 0 }}
      />
    );
  }

  // No PDF stored — show a clear placeholder
  return (
    <div style={{
      flex: 1, display: 'flex', flexDirection: 'column',
      alignItems: 'center', justifyContent: 'center',
      gap: 14, padding: 32, textAlign: 'center',
    }}>
      <div style={{
        width: 56, height: 56, borderRadius: '50%',
        background: 'var(--brand-soft)', display: 'flex',
        alignItems: 'center', justifyContent: 'center',
      }}>
        <FileText size={24} color="var(--brand)" />
      </div>
      <div>
        <div style={{ fontSize: 14, fontWeight: 700, color: 'var(--ink)', marginBottom: 6 }}>
          No source document
        </div>
        <div style={{ fontSize: 12, color: 'var(--muted)', lineHeight: 1.6, maxWidth: 260 }}>
          {flow.source_doc_ref
            ? <><strong>{flow.source_doc_ref}</strong><br />was not uploaded with this DLP.</>
            : 'No PDF was attached when this DLP was created.'}
        </div>
      </div>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 6,
        fontSize: 11, color: 'var(--muted)',
        padding: '8px 14px', borderRadius: 8,
        border: '1px dashed var(--line)', background: 'var(--brand-softer)',
      }}>
        <Upload size={13} color="var(--brand)" />
        Upload a PDF via <strong style={{ color: 'var(--brand)' }}>Load New DLP</strong> to view it here
      </div>
    </div>
  );
}
