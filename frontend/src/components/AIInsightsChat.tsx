import { Mic, Send, Sparkles, Loader2, X } from 'lucide-react';
import { useState, useEffect, useRef } from 'react';

export interface ChatMsg {
  from: 'agent' | 'user';
  title?: string;
  body: string;
  ts?: string;
}

export interface Chip {
  label: string;
  prompt?: string;        // text shown as the "user" message; defaults to label
  reply?: string;         // canned agent reply; if absent, calls onAsk
}

interface Props {
  agentName?: string;
  initialMessages: ChatMsg[];
  chips?: Chip[];
  onAsk?: (question: string) => Promise<string>;   // free-text route
  onClose?: () => void;                            // shows ✕ in the header
  inputPlaceholder?: string;
}

export default function AIInsightsChat({
  agentName = 'Claims Agent', initialMessages, chips = [], onAsk, onClose,
  inputPlaceholder = 'Ask anything …',
}: Props) {
  const [messages, setMessages] = useState<ChatMsg[]>(initialMessages);
  const [draft,    setDraft]    = useState('');
  const [busy,     setBusy]     = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Reset when the parent passes a fresh seed
  useEffect(() => { setMessages(initialMessages); }, [initialMessages]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, busy]);

  function addUser(text: string) {
    setMessages(m => [...m, { from: 'user', body: text }]);
  }
  function addAgent(text: string, title?: string) {
    setMessages(m => [...m, { from: 'agent', body: text, title }]);
  }

  async function send(text: string) {
    if (!text.trim() || busy) return;
    addUser(text);
    setDraft('');
    if (!onAsk) {
      addAgent("I can't answer free-text yet — try one of the chips below.");
      return;
    }
    setBusy(true);
    try {
      const reply = await onAsk(text);
      addAgent(reply);
    } catch (e: any) {
      addAgent(`Sorry — error talking to the agent (${e?.message || e}).`);
    } finally {
      setBusy(false);
    }
  }

  async function handleChip(chip: Chip) {
    const userText = chip.prompt || chip.label;
    if (chip.reply !== undefined) {
      addUser(userText);
      // small delay so the order feels natural
      setBusy(true);
      setTimeout(() => { addAgent(chip.reply!); setBusy(false); }, 350);
      return;
    }
    await send(userText);
  }

  return (
    <div className="chat" style={{ height: '100%', minHeight: 0 }}>
      <div className="chat-header">
        <Sparkles size={16} color="var(--brand)" />
        <span>AI Insights</span>
        <span style={{ marginLeft: 'auto', fontSize: 10.5, color: 'var(--muted)', letterSpacing: 0.05 }}>
          {agentName}
        </span>
        {onClose && (
          <button
            onClick={onClose}
            title="Close panel"
            style={{
              marginLeft: 8,
              background: 'transparent', border: 'none', cursor: 'pointer',
              color: 'var(--muted)', padding: 4, borderRadius: 4,
              display: 'inline-flex', alignItems: 'center',
            }}
          >
            <X size={14} />
          </button>
        )}
      </div>

      <div className="chat-body">
        {messages.map((m, i) => (
          <div key={i} className={`chat-msg ${m.from === 'agent' ? 'bot' : 'user'}`}>
            <div className="from">
              {m.from === 'agent' ? <><Sparkles size={12} /> {agentName}</> : 'You'}
              {m.ts && <span style={{ marginLeft: 'auto', opacity: 0.7 }}>{m.ts}</span>}
            </div>
            <div className="body" style={m.from === 'user'
              ? { background: '#eef0f3', color: 'var(--ink)' }
              : undefined}>
              {m.title && <div style={{ fontWeight: 700, color: 'var(--brand-deep)', marginBottom: 4 }}>{m.title}</div>}
              <div style={{ whiteSpace: 'pre-wrap' }}>{m.body}</div>
            </div>
          </div>
        ))}

        {busy && (
          <div className="chat-msg bot">
            <div className="from"><Sparkles size={12} /> {agentName}</div>
            <div className="body" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Loader2 size={14} className="kp-spin" /> thinking …
            </div>
          </div>
        )}

        {chips.length > 0 && !busy && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 4 }}>
            {chips.map((c, i) => (
              <button
                key={i}
                onClick={() => handleChip(c)}
                style={{
                  background: 'white', color: 'var(--brand-deep)',
                  border: '1px solid var(--brand)',
                  borderRadius: 999,
                  padding: '4px 10px',
                  fontSize: 11.5, fontWeight: 600,
                  cursor: 'pointer',
                }}
              >{c.label}</button>
            ))}
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      <form
        className="chat-input-row"
        onSubmit={e => { e.preventDefault(); send(draft); }}
      >
        <Mic size={16} className="icon-mini" />
        <input
          className="chat-input"
          value={draft}
          onChange={e => setDraft(e.target.value)}
          placeholder={inputPlaceholder}
          disabled={busy}
        />
        <button type="submit" className="icon-btn" disabled={busy} aria-label="Send">
          <Send size={16} color="var(--brand)" />
        </button>
      </form>
    </div>
  );
}
