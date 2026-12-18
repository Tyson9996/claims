import { useEffect, useMemo, useState } from 'react';
import { UploadCloud, X, FileText, AlertCircle, Sparkles } from 'lucide-react';
import { api } from '../api';
import type { DlpJob, InventoryRow, ScopeSection } from '../types';
import { useJobs } from '../jobs';
import ScopeModal from './ScopeModal';

interface Props {
  open: boolean;
  onClose: () => void;
  onStarted: (job: DlpJob) => void;
  existingDlps: InventoryRow[];
}

const REGIONS = ['All Markets','NCAL','SCAL','NW','MAS','CO','GA','HI'];
const LOBS    = ['Commercial','Medicare','Medicaid','Medi-Cal','OHP','KPSA','KPSR'];

export default function UploadDLPModal({ open, onClose, onStarted, existingDlps }: Props) {
  const jobs = useJobs();
  const [file, setFile] = useState<File | null>(null);
  const [supplement, setSupplement] = useState<File | null>(null);   // optional FR by pend code
  const [dlpName, setDlpName] = useState('');
  const [dlpId, setDlpId] = useState('');
  const [region, setRegion] = useState('All Markets');
  const [lob, setLob] = useState('Commercial');
  const [reviewer, setReviewer] = useState('Mehul Kamath');
  const [comment, setComment] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [scanning, setScanning]   = useState(false);
  const [scopeSections, setScopeSections] = useState<ScopeSection[] | null>(null);
  const [drag, setDrag] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    if (!submitting) { setElapsed(0); return; }
    const id = setInterval(() => setElapsed(s => s + 1), 1000);
    return () => clearInterval(id);
  }, [submitting]);

  // Auto-detect existing DLP from filename
  const inferred = useMemo(() => {
    if (!file) return null;
    const name = file.name.toUpperCase();
    for (const d of existingDlps) {
      const code = (d.dlp_name || d.title || '').toUpperCase().split(' ')[0];
      if (code && name.includes(code)) return d;
    }
    return null;
  }, [file, existingDlps]);

  useEffect(() => {
    if (!file) return;
    // Try to auto-suggest from the filename
    const stem = file.name.replace(/\.[^/.]+$/, '');
    if (inferred) {
      setDlpName(inferred.dlp_name || inferred.title);
      setDlpId(inferred.dlp_id);
    } else if (!dlpName) {
      setDlpName(stem.replace(/[_-]/g, ' '));
    }
  }, [file, inferred]);

  function reset() {
    setFile(null); setSupplement(null); setDlpName(''); setDlpId(''); setComment(''); setError(null);
    setRegion('All Markets'); setLob('Commercial');
    setScopeSections(null); setScanning(false);
  }

  // Step 1: scan the PDF for regional sections, then show scope modal
  async function handleUploadClick() {
    if (!file)            return setError('Please drop or pick a PDF first.');
    if (!dlpName.trim())  return setError('DLP name is required.');
    if (!reviewer.trim()) return setError('Reviewer is required.');

    setError(null);
    setScanning(true);
    try {
      const result = await api.scanScope(file);
      setScopeSections(result.sections);   // may be [] — modal handles that case
    } catch {
      // scan failed — skip scope modal and go straight to generation
      setScopeSections([]);
    } finally {
      setScanning(false);
    }
  }

  // Step 2: user confirmed scope → start a BACKGROUND extraction job (returns immediately).
  async function submitWithScope(scopeIds: string[]) {
    if (!file) return;
    setSubmitting(true);
    setError(null);
    try {
      const job = await api.createDlp({
        dlp_name: dlpName.trim(),
        dlp_id:   dlpId.trim(),
        region, lob, reviewer: reviewer.trim(), comment: comment.trim(),
        scope: scopeIds,
      }, file, supplement);
      jobs.startJob(job);     // registers the job, shows a "Parsing…" toast + notification
      reset();
      onStarted(job);         // close the modal — the user keeps working; we notify on completion
    } catch (e: any) {
      setError(String(e?.message || e));
      setScopeSections(null);   // return to upload form on error
    } finally {
      setSubmitting(false);
    }
  }

  if (!open) return null;

  // Show scope selection modal after scan completes
  if (scopeSections !== null && !submitting) {
    return (
      <ScopeModal
        dlpName={dlpName || file?.name || 'this DLP'}
        sections={scopeSections}
        onConfirm={submitWithScope}
        onBack={() => setScopeSections(null)}
      />
    );
  }

  // Show submitting overlay while createDlp is running
  if (submitting) {
    return (
      <div className="modal-bg">
        <div className="modal" style={{ maxWidth: 400, textAlign: 'center', padding: '36px 24px' }}>
          <div style={{
            width: 36, height: 36, border: '3px solid var(--line)',
            borderTopColor: 'var(--brand)', borderRadius: '50%',
            animation: 'spin 0.8s linear infinite', margin: '0 auto 16px',
          }} />
          <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
          <div style={{ fontWeight: 600, fontSize: 15 }}>Uploading…</div>
          <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 6 }}>
            Starting background extraction — you can keep using the app once this closes.
            {' — '}
            {String(Math.floor(elapsed / 60)).padStart(2, '0')}:{String(elapsed % 60).padStart(2, '0')} elapsed
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={e => e.stopPropagation()}
           style={{ maxWidth: 540, padding: 0, textAlign: 'left' }}>
        <button className="close" onClick={onClose}><X size={18} /></button>
        <div style={{ padding: '20px 24px 12px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <Sparkles size={18} color="var(--brand)" />
            <h2 style={{ margin: 0, fontSize: 17, fontWeight: 700, color: 'var(--brand-deep)' }}>Load New DLP</h2>
          </div>
          <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 6 }}>
            Upload a DLP PDF. The agent will parse it into a JSON flow graph for review.
          </div>
        </div>

        {/* Drop zone */}
        <div
          onDragOver={e => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={e => {
            e.preventDefault();
            setDrag(false);
            const f = e.dataTransfer.files?.[0];
            if (f) setFile(f);
          }}
          style={{
            margin: '4px 24px 16px',
            border: `2px dashed ${drag ? 'var(--brand)' : 'var(--line)'}`,
            borderRadius: 10, padding: 18, textAlign: 'center',
            background: drag ? 'var(--brand-soft)' : '#fafbff',
            cursor: 'pointer',
          }}
          onClick={() => document.getElementById('upload-input')?.click()}
        >
          {file ? (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10 }}>
              <FileText size={18} color="var(--brand)" />
              <div>
                <div style={{ fontWeight: 600, color: 'var(--ink)' }}>{file.name}</div>
                <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                  {(file.size / 1024).toFixed(1)} KB
                  {inferred && <> · matches existing <strong>{inferred.dlp_name || inferred.title}</strong> v{inferred.current_version} → will create new version</>}
                </div>
              </div>
              <button className="btn ghost" onClick={(e) => { e.stopPropagation(); setFile(null); reset(); }}>
                <X size={14} />
              </button>
            </div>
          ) : (
            <>
              <UploadCloud size={28} color="var(--brand)" style={{ marginBottom: 6 }} />
              <div style={{ fontSize: 13.5, fontWeight: 600 }}>Drop PDF here, or click to browse</div>
              <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>Max 25 MB · PDF only</div>
            </>
          )}
          <input id="upload-input" type="file" accept="application/pdf" hidden
                 onChange={e => setFile(e.target.files?.[0] || null)} />
        </div>

        {/* Form fields */}
        <div style={{ padding: '0 24px', display: 'grid', gap: 10, gridTemplateColumns: '1fr 1fr' }}>
          <Field label="DLP Name" full>
            <input className="chat-input" style={fieldStyle} value={dlpName}
                   onChange={e => setDlpName(e.target.value)}
                   placeholder="AUH12 — Authorization Not Found Holds" />
          </Field>
          <Field label="DIN / URN code">
            <input className="chat-input" style={fieldStyle} value={dlpId}
                   onChange={e => setDlpId(e.target.value)}
                   placeholder="DIN-01-200-115" />
          </Field>
          <Field label="Region">
            <select style={fieldStyle} value={region} onChange={e => setRegion(e.target.value)}>
              {REGIONS.map(r => <option key={r}>{r}</option>)}
            </select>
          </Field>
          <Field label="Line of Business">
            <select style={fieldStyle} value={lob} onChange={e => setLob(e.target.value)}>
              {LOBS.map(l => <option key={l}>{l}</option>)}
            </select>
          </Field>
          <Field label="Reviewer">
            <input className="chat-input" style={fieldStyle} value={reviewer}
                   onChange={e => setReviewer(e.target.value)} />
          </Field>
          <Field label="Supplementary document" full>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <input id="supplement-input" type="file" hidden
                     accept=".xlsx,.pdf,application/pdf,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                     onChange={e => { setSupplement(e.target.files?.[0] || null); e.target.value = ''; }} />
              <button type="button" className="btn"
                      onClick={() => document.getElementById('supplement-input')?.click()}>
                {supplement ? 'Change file' : 'Choose .xlsx / .pdf'}
              </button>
              {supplement && (
                <>
                  <span style={{ fontSize: 12.5 }}>{supplement.name}</span>
                  <button type="button" className="btn ghost" onClick={() => setSupplement(null)}>
                    <X size={14} />
                  </button>
                </>
              )}
            </div>
          </Field>
          <Field label="Notes" full>
            <input className="chat-input" style={fieldStyle} value={comment}
                   onChange={e => setComment(e.target.value)}
                   placeholder="Anything the next reviewer should know" />
          </Field>
        </div>

        {error && (
          <div style={{ margin: '12px 24px 0', display: 'flex', alignItems: 'center', gap: 8,
                        background: '#fdecea', color: '#b3261e', padding: '8px 12px', borderRadius: 6, fontSize: 12.5 }}>
            <AlertCircle size={14} />
            {error}
          </div>
        )}

        <div style={{ borderTop: '1px solid var(--line)', marginTop: 18,
                      padding: '12px 24px', display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button className="btn" onClick={onClose} disabled={scanning}>Cancel</button>
          <button className="btn solid-blue" onClick={handleUploadClick} disabled={scanning}>
            {scanning ? 'Detecting sections…' : (inferred ? 'Create new version' : 'Upload & parse')}
          </button>
        </div>
      </div>
    </div>
  );
}

function Field({ label, full = false, children }: { label: string; full?: boolean; children: React.ReactNode }) {
  return (
    <label style={{ gridColumn: full ? '1 / -1' : 'auto', display: 'flex', flexDirection: 'column', gap: 4 }}>
      <span style={{ fontSize: 11.5, color: 'var(--muted)', fontWeight: 600, textTransform: 'uppercase', letterSpacing: 0.04 }}>{label}</span>
      {children}
    </label>
  );
}

const fieldStyle: React.CSSProperties = {
  border: '1px solid var(--line)', borderRadius: 6, padding: '7px 10px',
  fontSize: 13, outline: 'none', background: 'white',
};
