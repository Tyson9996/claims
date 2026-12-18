import { Routes, Route, Navigate, useLocation } from 'react-router-dom';
import TopBar from './components/TopBar';
import SideRail from './components/SideRail';
import Landing from './pages/Landing';
import DTPInventory from './pages/DTPInventory';
import ClaimsProcessing from './pages/ClaimsProcessing';
import DocumentQueue from './pages/DocumentQueue';
import Notifications from './pages/Notifications';
import KnowledgeBase from './pages/KnowledgeBase';
import PlaygroundChat from './pages/PlaygroundChat';
import StandaloneFlow from './pages/StandaloneFlow';
import CatalystWorkspace from './stage1/CatalystWorkspace';
import ClaimsWorkspace from './stage2/ClaimsWorkspace';
import { JobsProvider } from './jobs';

export default function App() {
  const { pathname } = useLocation();
  // Hide the side-rail on the landing page and the simple chat playground only.
  const isLanding = pathname === '/' || pathname.startsWith('/landing') || pathname === '/playground/chat' || pathname.startsWith('/standalone');
  const shellClass = `app-shell${isLanding ? ' hide-rail' : ''}`;

  return (
    <JobsProvider>
    <div className={shellClass}>
      <header className="app-topbar"><TopBar /></header>
      {!isLanding && <aside className="app-rail"><SideRail /></aside>}
      <main className="app-main">
        <Routes>
          <Route path="/"                 element={<Navigate to="/landing" replace />} />
          <Route path="/landing"          element={<Landing />} />
          <Route path="/dtp-inventory"    element={<DTPInventory />} />
          <Route path="/claims"           element={<ClaimsProcessing />} />
          <Route path="/queue"            element={<DocumentQueue />} />
          <Route path="/notifications"    element={<Notifications />} />
          <Route path="/knowledge-base"   element={<KnowledgeBase />} />
          <Route path="/catalyst/:dlpId"  element={<CatalystWorkspace />} />
          <Route path="/claim/:claimId"   element={<ClaimsWorkspace />} />
          <Route path="/inventory"        element={<Navigate to="/landing" replace />} />
          {/* Playground / preview routes */}
          <Route path="/playground/chat"      element={<PlaygroundChat />} />
          {/* Standalone flow viewer — used by extractor sandbox 1d to preview per-unit graphs */}
          <Route path="/standalone"           element={<StandaloneFlow />} />
        </Routes>
      </main>
    </div>
    </JobsProvider>
  );
}
