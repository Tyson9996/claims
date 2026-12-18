import { Bell } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { useJobs } from '../jobs';

// Shared SynOps Health bar (loaded from /synops-bar.js in index.html). The notification bell sits in
// the bar's slot. DLP Catalyst screens are labelled "DTP Catalyst"; everything else is Claims Audit.
export default function TopBar() {
  const { unreadCount } = useJobs();
  const { pathname } = useLocation();
  const app = pathname.startsWith('/dtp') || pathname.startsWith('/catalyst') ? 'dtp' : 'claims';
  return (
    <synops-bar app={app}>
      <Link to="/notifications" className="icon-btn" aria-label="Notifications"
            style={{ position: 'relative', display: 'inline-flex' }}>
        <Bell size={18} />
        {unreadCount > 0 && (
          <span
            aria-label={`${unreadCount} unread notifications`}
            style={{
              position: 'absolute', top: -2, right: -2, minWidth: 15, height: 15, padding: '0 4px',
              borderRadius: 999, background: '#A100FF', color: 'white', fontSize: 9.5, fontWeight: 700,
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center', lineHeight: 1,
            }}
          >
            {unreadCount > 9 ? '9+' : unreadCount}
          </span>
        )}
      </Link>
    </synops-bar>
  );
}
