import { NavLink } from 'react-router-dom';
import { Library, Inbox, BellRing, BookOpen, FlaskConical } from 'lucide-react';
import { useJobs } from '../jobs';

const items = [
  { to: '/dtp-inventory',        label: 'DLP Inventory',  bg: '#006BA6', Icon: Library       },
  { to: '/queue',                label: 'Document Queue', bg: '#003B71', Icon: Inbox         },
  { to: '/notifications',        label: 'Notifications',  bg: '#2E8BC0', Icon: BellRing      },
  { to: '/knowledge-base',       label: 'Knowledge Base', bg: '#6BA539', Icon: BookOpen      },
  { to: '/claims',               label: 'Playground',     bg: '#8A00E6', Icon: FlaskConical  },
];

export default function SideRail() {
  const { unreadCount } = useJobs();
  return (
    <nav className="rail">
      {items.map(({ to, label, bg, Icon }) => (
        <NavLink
          key={to}
          to={to}
          className="rail-item"
          style={({ isActive }) => ({
            position: 'relative',
            background: bg,
            opacity: isActive ? 1 : 0.85,
            boxShadow: isActive ? '0 0 0 2px rgba(0,59,113,0.25)' : 'none',
          })}
          title={label}
        >
          <Icon size={18} className="rail-icon" />
          <span className="rail-label">{label}</span>
          {to === '/notifications' && unreadCount > 0 && (
            <span
              aria-label={`${unreadCount} unread notifications`}
              style={{
                position: 'absolute', top: 4, right: 6, minWidth: 16, height: 16, padding: '0 4px',
                borderRadius: 999, background: '#e53935', color: 'white', fontSize: 10, fontWeight: 700,
                display: 'inline-flex', alignItems: 'center', justifyContent: 'center', lineHeight: 1,
                boxShadow: '0 0 0 2px rgba(255,255,255,0.6)',
              }}
            >
              {unreadCount > 9 ? '9+' : unreadCount}
            </span>
          )}
        </NavLink>
      ))}
    </nav>
  );
}
