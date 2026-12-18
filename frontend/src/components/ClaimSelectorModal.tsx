import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { X, ChevronRight } from 'lucide-react';
import { api } from '../api';
import type { Claim } from '../types';

interface Props {
  open: boolean;
  onClose: () => void;
  dlpId: string;
  dlpCode: string;
}

export default function ClaimSelectorModal({ open, onClose, dlpId, dlpCode }: Props) {
  const navigate = useNavigate();
  const [claims, setClaims] = useState<Claim[]>([]);

  useEffect(() => {
    if (open) api.listClaims().then(setClaims).catch(console.error);
  }, [open]);

  if (!open) return null;

  function pick(claimId: string) {
    onClose();
    navigate(`/claim/${claimId}?dlp=${dlpId}`);
  }

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={e => e.stopPropagation()}
           style={{ maxWidth: 640, padding: 0, textAlign: 'left' }}>
        <button className="close" onClick={onClose}><X size={18} /></button>

        <div style={{ padding: '20px 24px 12px' }}>
          <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--brand-deep)' }}>
            Test with Claim
          </div>
          <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 5 }}>
            Select a claim to process against{' '}
            <span style={{ fontFamily: 'monospace', fontWeight: 700, color: 'var(--brand-deep)' }}>
              {dlpCode}
            </span>
            .
          </div>
        </div>

        <div style={{ maxHeight: 420, overflowY: 'auto', borderTop: '1px solid var(--line)' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead style={{ position: 'sticky', top: 0, background: '#fafbff', zIndex: 1 }}>
              <tr style={{ color: 'var(--brand-deep)', fontSize: 11, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                <th style={th}>Claim #</th>
                <th style={th}>Member</th>
                <th style={th}>Region · LOB</th>
                <th style={th}>Hold / Info</th>
                <th style={th}></th>
              </tr>
            </thead>
            <tbody>
              {claims.map(c => {
                const holds = (typeof c.hold_codes === 'string' ? c.hold_codes.split(';') : (c.hold_codes || [])).filter(Boolean);
                const infos  = (typeof c.info_codes  === 'string' ? c.info_codes.split(';')  : (c.info_codes  || [])).filter(Boolean);
                return (
                  <tr key={c.claim_id}
                      style={{ borderTop: '1px solid var(--line)', cursor: 'pointer' }}
                      onClick={() => pick(c.claim_id)}
                      onMouseEnter={e => (e.currentTarget.style.background = '#f5f0ff')}
                      onMouseLeave={e => (e.currentTarget.style.background = '')}>
                    <td style={td}>
                      <div style={{ fontWeight: 600 }}>{c.new_claim_id || c.claim_number}</div>
                      {!c.new_claim_id && (
                        <div style={{ fontSize: 11, color: 'var(--muted)', fontFamily: 'ui-monospace, Menlo, monospace' }}>
                          {c.claim_id}
                        </div>
                      )}
                    </td>
                    <td style={td}>
                      <div style={{ fontWeight: 600 }}>{c.member_name}</div>
                      <div style={{ fontSize: 11, color: 'var(--muted)' }}>{c.member_id}</div>
                    </td>
                    <td style={td}>{c.region} · {c.lob}</td>
                    <td style={td}>
                      {holds.slice(0, 2).map(h => <span key={h} className="tag hold" style={{ marginRight: 3 }}>{h}</span>)}
                      {infos.slice(0, 2).map(i  => <span key={i} className="tag info"  style={{ marginRight: 3 }}>{i}</span>)}
                    </td>
                    <td style={{ ...td, textAlign: 'right' }}>
                      <ChevronRight size={15} color="var(--muted)" />
                    </td>
                  </tr>
                );
              })}
              {claims.length === 0 && (
                <tr>
                  <td colSpan={5} style={{ padding: 28, textAlign: 'center', color: 'var(--muted)' }}>
                    Loading claims…
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

const th: React.CSSProperties = {
  textAlign: 'left', padding: '10px 14px',
  borderBottom: '1px solid var(--line)',
};
const td: React.CSSProperties = { padding: '10px 14px', verticalAlign: 'middle' };
