import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Sparkles, ArrowLeft } from 'lucide-react';
import SlideOverChat from '../components/SlideOverChat';
import AIInsightsChat, { type ChatMsg, type Chip } from '../components/AIInsightsChat';

/**
 * Standalone test page for the slide-over AI Insights drawer.
 * Lives at /playground/chat — review here, then merge into the workspaces.
 */
export default function PlaygroundChat() {
  const [open, setOpen] = useState(false);

  // Sample chat content so the drawer feels real
  const initialMessages: ChatMsg[] = [
    { from: 'agent',
      title: 'Welcome 👋',
      body: 'I am the Claims Agent. Pick a chip below or type a question. Press Esc or click outside to close this drawer.' },
    { from: 'agent',
      title: 'NODE ID: match_auth',
      body: 'Decision = Yes. Auth AUTH-A001 satisfies all link rules.' },
  ];

  const chips: Chip[] = [
    { label: 'Why was this edited?',
      prompt:  'Why was node match_auth edited?',
      reply:   'Last edited by Aarti Verma on 2024-11-20. Field: validation. Tightened the referral-match rule per DLP §6 update for ER admissions.' },
    { label: 'Show source rule',
      prompt:  'Where does match_auth come from?',
      reply:   'Maps to DLP Section 6 — Referral Matching Rules.' },
    { label: 'Show recent edits',
      prompt:  'What has changed recently?',
      reply:   '2025-04-14 · Mehul Kamath · Saved to KB · v2.0 marked Active\n2025-04-14 · Mehul Kamath · Edited deny_aud01.review_state\n2024-11-20 · Aarti Verma · Saved version v1.1' },
    { label: 'Save & promote',
      prompt:  'Promote to KB?',
      reply:   'Click Save to Knowledge Base on the Summary tab. The current version becomes Active and older versions move to Superseded.' },
  ];

  // Free-text route — calls backend for variety
  async function ask(question: string): Promise<string> {
    const r = await fetch(`${import.meta.env.BASE_URL}api/agent/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ stage: 'catalyst', message: question, dlp_id: 'DIN-01-200-115' }),
    });
    if (!r.ok) return `(playground) HTTP ${r.status}`;
    const j = await r.json();
    return j.reply || '(empty reply)';
  }

  return (
    <div className="workspace" style={{ alignItems: 'center', justifyContent: 'center', textAlign: 'center' }}>
      <div style={{ marginBottom: 18 }}>
        <Link to="/landing" style={{
          display: 'inline-flex', alignItems: 'center', gap: 4,
          color: 'var(--brand)', fontSize: 12.5, textDecoration: 'none', fontWeight: 600,
        }}>
          <ArrowLeft size={14} /> Back to Landing
        </Link>
      </div>

      <div style={{
        background: 'white', border: '1px solid var(--line)', borderRadius: 16,
        padding: 32, maxWidth: 560, marginTop: 24,
        boxShadow: '0 4px 18px rgba(0,59,113,.06)',
      }}>
        <div style={{ fontSize: 11.5, letterSpacing: 0.1, textTransform: 'uppercase',
                      color: 'var(--brand-deep)', fontWeight: 700, marginBottom: 4 }}>
          Playground · v1
        </div>
        <h1 style={{ margin: '0 0 8px', fontSize: 22, color: 'var(--brand-deep)' }}>
          Slide-over AI Insights
        </h1>
        <p style={{ color: 'var(--muted)', fontSize: 14, lineHeight: 1.55 }}>
          This is an isolated test page for the new chat behavior.<br />
          Click the button below — a drawer slides in from the right and overlays the screen.
          Same chat component as before; only the placement changes.
        </p>

        <ul style={{ textAlign: 'left', fontSize: 13, color: 'var(--muted)',
                     background: 'var(--brand-soft)', borderRadius: 8, padding: '10px 14px',
                     listStyle: 'none', margin: '20px 0' }}>
          <li>✓ Drawer width: 400 px (matches the previous inline chat)</li>
          <li>✓ Sliding animation in/out</li>
          <li>✓ Backdrop dims the workspace</li>
          <li>✓ Closes on backdrop click, on the ✕ button, or on Esc</li>
        </ul>

        <button
          onClick={() => setOpen(true)}
          className="btn primary"
          style={{ display: 'inline-flex', alignItems: 'center', gap: 8, padding: '10px 18px', fontSize: 14 }}
        >
          <Sparkles size={16} /> Open AI Insights
        </button>
      </div>

      {/* Behind the drawer — sample content so you can see the overlay effect */}
      <div style={{ marginTop: 30, fontSize: 12.5, color: 'var(--muted)', opacity: 0.7 }}>
        (When the drawer is open, this text below stays visible but dimmed by the backdrop.)
      </div>

      <SlideOverChat open={open} onClose={() => setOpen(false)}>
        <AIInsightsChat
          agentName="Claims Agent"
          initialMessages={initialMessages}
          chips={chips}
          onAsk={ask}
          onClose={() => setOpen(false)}
        />
      </SlideOverChat>
    </div>
  );
}
