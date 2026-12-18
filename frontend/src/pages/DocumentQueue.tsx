import { Inbox } from 'lucide-react';

export default function DocumentQueue() {
  return (
    <div className="placeholder-page">
      <Inbox size={48} color="var(--brand)" style={{ marginBottom: 12 }} />
      <h2>Document Queue</h2>
      <p>Inbound DLPs awaiting catalyst processing.</p>
      <p style={{ marginTop: 18, fontStyle: 'italic', fontSize: 12 }}>Placeholder — wired in v2 with the real Document Queue feed.</p>
    </div>
  );
}
