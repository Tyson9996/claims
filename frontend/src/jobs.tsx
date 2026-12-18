import {
  createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode,
} from 'react';
import { useNavigate } from 'react-router-dom';
import { CheckCircle2, AlertCircle, Loader2, X } from 'lucide-react';
import { api } from './api';
import type { DlpJob, NotificationItem } from './types';

// Background DLP-extraction jobs run on the server; the frontend polls them and surfaces
// completions as toasts + persistent notifications (so the app stays usable during parsing).

const LS_KEY = 'ca_notifications_v1';
const POLL_MS = 4000;

interface Toast { id: string; status: DlpJob['status']; title: string; body: string; dlp_id?: string }

interface JobsCtx {
  notifications: NotificationItem[];
  jobsById: Record<string, DlpJob>;   // latest polled job records (carry live `steps`)
  unreadCount: number;
  startJob: (job: DlpJob) => void;
  markRead: (id: string) => void;
  markAllRead: () => void;
  removeNotification: (id: string) => void;
  clearAll: () => void;
}

const Ctx = createContext<JobsCtx | null>(null);

export function useJobs(): JobsCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error('useJobs must be used within <JobsProvider>');
  return c;
}

function loadNotifs(): NotificationItem[] {
  try { const raw = localStorage.getItem(LS_KEY); return raw ? (JSON.parse(raw) as NotificationItem[]) : []; }
  catch { return []; }
}
function saveNotifs(n: NotificationItem[]) {
  try { localStorage.setItem(LS_KEY, JSON.stringify(n.slice(0, 50))); } catch { /* ignore quota */ }
}

function textFor(job: DlpJob): { title: string; body: string } {
  const name = job.dlp_name || job.dlp_id || 'DLP';
  if (job.status === 'done')
    return { title: `${name} is ready to review`,
             body: job.node_count ? `Extracted ${job.node_count} steps — click to open.` : 'Extraction complete — click to open.' };
  if (job.status === 'error')
    return { title: `${name} failed to parse`, body: job.error || 'Extraction failed. Please try again.' };
  return {
    title: `Parsing ${name}…`,
    body: job.current_step ? `${job.current_step}…` : "Running in the background — you'll be notified when it's ready.",
  };
}

export function JobsProvider({ children }: { children: ReactNode }) {
  const nav = useNavigate();
  const [notifications, setNotifications] = useState<NotificationItem[]>(loadNotifs);
  const [jobsById, setJobsById] = useState<Record<string, DlpJob>>({});
  const [toasts, setToasts] = useState<Toast[]>([]);
  const notifRef = useRef(notifications);
  notifRef.current = notifications;

  const pushToast = useCallback((t: Toast) => {
    setToasts(ts => [...ts.filter(x => x.id !== t.id), t]);
    // Toasts are transient; the Notification hub holds the live tracker.
    setTimeout(() => setToasts(ts => ts.filter(x => x.id !== t.id)), t.status === 'processing' ? 6000 : 9000);
  }, []);

  const dismissToast = useCallback((id: string) => setToasts(ts => ts.filter(x => x.id !== id)), []);

  // Upsert a job into the notification list; toast on start and on terminal transitions.
  const upsert = useCallback((job: DlpJob, opts?: { toast?: boolean }) => {
    const { title, body } = textFor(job);
    setNotifications(prev => {
      const idx = prev.findIndex(n => n.id === job.job_id);
      const wasStatus = idx >= 0 ? prev[idx].status : null;
      const becameTerminal = (job.status === 'done' || job.status === 'error') && wasStatus !== job.status;
      const item: NotificationItem = {
        id: job.job_id,
        status: job.status,
        title, body,
        dlp_id: job.dlp_id || (idx >= 0 ? prev[idx].dlp_id : undefined),
        currentStep: job.current_step ?? (idx >= 0 ? prev[idx].currentStep : null),
        ts: idx >= 0 ? prev[idx].ts : new Date().toISOString(),   // keep original timestamp stable
        read: job.status === 'processing',   // completions start unread; processing isn't "unread work"
      };
      const next = idx >= 0 ? prev.map((n, i) => (i === idx ? item : n)) : [item, ...prev];
      saveNotifs(next);
      if (opts?.toast || becameTerminal) {
        pushToast({ id: job.job_id, status: job.status, title, body, dlp_id: item.dlp_id });
      }
      if (becameTerminal) {
        // let inventory views refresh once a flow lands
        window.dispatchEvent(new CustomEvent('ca-dlp-job-done', { detail: job }));
      }
      return next;
    });
  }, [pushToast]);

  const startJob = useCallback((job: DlpJob) => upsert(job, { toast: true }), [upsert]);

  const markRead = useCallback((id: string) => {
    setNotifications(prev => { const n = prev.map(x => (x.id === id ? { ...x, read: true } : x)); saveNotifs(n); return n; });
  }, []);
  const markAllRead = useCallback(() => {
    setNotifications(prev => { const n = prev.map(x => ({ ...x, read: true })); saveNotifs(n); return n; });
  }, []);
  const removeNotification = useCallback((id: string) => {
    setNotifications(prev => { const n = prev.filter(x => x.id !== id); saveNotifs(n); return n; });
  }, []);
  const clearAll = useCallback(() => { setNotifications([]); saveNotifs([]); }, []);

  // Poll the server for job status and reconcile into notifications.
  useEffect(() => {
    let alive = true;
    async function tick() {
      try {
        const jobs = await api.listDlpJobs();
        if (!alive) return;
        setJobsById(Object.fromEntries(jobs.map(j => [j.job_id, j])));
        for (const job of jobs) {
          const existing = notifRef.current.find(n => n.id === job.job_id);
          const stepChanged = !!existing && (existing.currentStep ?? null) !== (job.current_step ?? null);
          if (!existing || existing.status !== job.status || stepChanged) upsert(job);
        }
      } catch { /* backend down / transient — ignore */ }
    }
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => { alive = false; clearInterval(id); };
  }, [upsert]);

  const openDlp = useCallback((dlp_id?: string, notifId?: string) => {
    if (notifId) markRead(notifId);
    if (dlp_id) nav(`/catalyst/${dlp_id}`);
  }, [markRead, nav]);

  const unreadCount = notifications.filter(n => !n.read).length;

  return (
    <Ctx.Provider value={{ notifications, jobsById, unreadCount, startJob, markRead, markAllRead, removeNotification, clearAll }}>
      {children}
      <Toaster toasts={toasts} onDismiss={dismissToast} onOpen={openDlp} />
    </Ctx.Provider>
  );
}

function Toaster({ toasts, onDismiss, onOpen }: {
  toasts: Toast[];
  onDismiss: (id: string) => void;
  onOpen: (dlp_id?: string, notifId?: string) => void;
}) {
  if (toasts.length === 0) return null;
  return (
    <div style={{ position: 'fixed', right: 18, bottom: 18, zIndex: 9999, display: 'flex',
                  flexDirection: 'column', gap: 10, maxWidth: 360 }}>
      {toasts.map(t => {
        const tone = t.status === 'done' ? '#0f7b3a' : t.status === 'error' ? '#b3261e' : 'var(--brand)';
        const Icon = t.status === 'done' ? CheckCircle2 : t.status === 'error' ? AlertCircle : Loader2;
        const clickable = t.status === 'done' && !!t.dlp_id;
        return (
          <div key={t.id}
               onClick={() => clickable && onOpen(t.dlp_id, t.id)}
               style={{
                 background: 'white', border: '1px solid var(--line)', borderLeft: `4px solid ${tone}`,
                 borderRadius: 10, boxShadow: '0 8px 24px rgba(0,0,0,0.12)', padding: '12px 14px',
                 display: 'flex', gap: 10, alignItems: 'flex-start',
                 cursor: clickable ? 'pointer' : 'default',
               }}>
            <Icon size={18} color={tone}
                  style={t.status === 'processing' ? { animation: 'spin 0.9s linear infinite', flexShrink: 0 } : { flexShrink: 0 }} />
            <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontWeight: 600, fontSize: 13, color: 'var(--ink)' }}>{t.title}</div>
              <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 2 }}>{t.body}</div>
            </div>
            <button onClick={(e) => { e.stopPropagation(); onDismiss(t.id); }}
                    style={{ border: 0, background: 'transparent', cursor: 'pointer', color: 'var(--muted)', padding: 2 }}>
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
