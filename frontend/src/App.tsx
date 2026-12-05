import React, { useState } from 'react';
import { Routes, Route, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { Network, LogOut, Home, Building2, Users, Trophy, Tv2, Menu, X, ChevronDown } from 'lucide-react';
import { useAuth } from './context/AuthContext';
import { AppDataProvider } from './context/AppDataContext';

import ClubDashboard from './components/dashboard/ClubDashboard';
import LiveDashboard from './components/LiveDashboard';
import Login from './components/auth/Login';
import Signup from './components/auth/Signup';
import ClubManagement from './components/clubs/ClubManagement';
import PlayersPage from './components/players/PlayersPage';
import PlayerProfile from './components/players/PlayerProfile';
import MatchesPage from './components/matches/MatchesPage';
import MatchDetail from './components/matches/MatchDetail';

// ─── Nav items ────────────────────────────────────────────
const NAV_ITEMS = [
  { label: 'Home', path: '/', icon: Home },
  { label: 'Club', path: '/clubs', icon: Building2 },
  { label: 'Players', path: '/players', icon: Users },
  { label: 'Matches', path: '/matches', icon: Trophy },
  { label: 'Live Analysis', path: '/live', icon: Tv2 },
];

// ─── Top Navigation Bar ───────────────────────────────────
const TopNav = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const { logout, user } = useAuth();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);

  const initials = user?.name
    ? user.name.split(' ').map(w => w[0]).join('').slice(0, 2).toUpperCase()
    : 'PE';

  return (
    <>
      <header className="flex-shrink-0 h-12 bg-[#161616] border-b border-[#393939] flex items-center px-4 gap-0 z-40">
        <div className="flex items-center gap-2.5 pr-6 border-r border-[#393939] mr-2 flex-shrink-0">
          <img src="/padelengine.png" alt="PadelEngine" className="w-10 h-10 object-contain rounded" />
          <span className="text-sm font-bold tracking-tight text-white hidden sm:block">PadelEngine</span>
        </div>

        <nav className="hidden md:flex items-center gap-1 flex-1">
          {NAV_ITEMS.map(item => {
            const active = location.pathname === item.path ||
              (item.path !== '/' && location.pathname.startsWith(item.path));
            const Icon = item.icon;
            return (
              <button
                key={item.path}
                onClick={() => navigate(item.path)}
                className={`flex items-center gap-1.5 px-3 h-12 text-[13px] font-medium border-b-2 transition-colors ${active
                  ? 'border-[#0f62fe] text-white bg-[#0f62fe]/10'
                  : 'border-transparent text-[#8d8d8d] hover:text-white hover:bg-white/5'
                  }`}
              >
                <Icon className={`w-4 h-4 ${active ? 'text-[#0f62fe]' : ''}`} />
                {item.label}
              </button>
            );
          })}
        </nav>

        <div className="ml-auto flex items-center gap-2">
          <div className="relative">
            <button
              onClick={() => setUserMenuOpen(o => !o)}
              className="flex items-center gap-2 h-8 px-2 hover:bg-[#262626] transition-colors"
            >
              <div className="w-6 h-6 bg-[#0f62fe] flex items-center justify-center text-[10px] font-bold text-white">
                {initials}
              </div>
              <span className="text-xs text-[#c6c6c6] hidden sm:block max-w-[120px] truncate">{user?.name || 'Manager'}</span>
              <ChevronDown className={`w-3 h-3 text-[#8d8d8d] transition-transform ${userMenuOpen ? 'rotate-180' : ''}`} />
            </button>

            {userMenuOpen && (
              <>
                <div className="fixed inset-0 z-40" onClick={() => setUserMenuOpen(false)} />
                <div className="absolute right-0 top-full mt-1 w-52 bg-[#262626] border border-[#393939] z-50 shadow-xl">
                  <div className="px-4 py-3 border-b border-[#393939]">
                    <div className="text-xs font-semibold text-white">{user?.name}</div>
                    <div className="text-[10px] text-[#8d8d8d] truncate">{user?.email}</div>
                  </div>
                  <button
                    onClick={() => { logout(); setUserMenuOpen(false); }}
                    className="w-full flex items-center gap-2 px-4 py-3 text-xs text-red-400 hover:bg-red-500/10 transition-colors"
                  >
                    <LogOut className="w-3.5 h-3.5" /> Sign Out
                  </button>
                </div>
              </>
            )}
          </div>

          <button
            onClick={() => setMobileOpen(o => !o)}
            className="md:hidden text-[#8d8d8d] hover:text-white p-1"
          >
            {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
          </button>
        </div>
      </header>

      {mobileOpen && (
        <div className="md:hidden bg-[#1c1c1c] border-b border-[#393939] z-30">
          {NAV_ITEMS.map(item => {
            const active = location.pathname === item.path ||
              (item.path !== '/' && location.pathname.startsWith(item.path));
            const Icon = item.icon;
            return (
              <button
                key={item.path}
                onClick={() => { navigate(item.path); setMobileOpen(false); }}
                className={`w-full flex items-center gap-3 px-5 py-3 text-sm transition-colors ${active
                  ? 'text-white bg-[#0f62fe]/10 border-l-2 border-[#0f62fe] pl-4'
                  : 'text-[#8d8d8d]'
                  }`}
              >
                <Icon className={`w-4 h-4 ${active ? 'text-[#0f62fe]' : ''}`} />
                {item.label}
              </button>
            );
          })}
        </div>
      )}
    </>
  );
};

// ─── App Shell Layout ─────────────────────────────────────
const AppLayout = ({ children }: { children: React.ReactNode }) => (
  <div className="min-h-screen bg-[#0d0d0d] text-[#f4f4f4] flex flex-col">
    <TopNav />
    <main className="flex-1 p-4 md:p-5 overflow-y-auto">
      <div className="max-w-[1400px] mx-auto">{children}</div>
    </main>
  </div>
);

// ─── Protected Route ──────────────────────────────────────
const ProtectedRoute = ({ children }: { children: React.ReactElement }) => {
  const { isAuthenticated, isLoading } = useAuth();
  if (isLoading) {
    return (
      <div className="min-h-screen bg-[#0d0d0d] text-white flex items-center justify-center">
        <div className="flex items-center gap-3">
          <img src="/padelengine.png" alt="PadelEngine" className="w-14 h-14 object-contain animate-pulse" />
          <span>Loading PadelEngine...</span>
        </div>
      </div>
    );
  }
  return isAuthenticated ? children : <Navigate to="/login" replace />;
};

// ─── LiveDashboard wrapper ─────────────────────────────────
// NEW-1 fix: read ALL props from location.state including rtmpUrl and courtId
const LiveDashboardWrapper = () => {
  const location = useLocation();
  const s = location.state || {};

  const filename    : string | null = s.filename    ?? null;
  const youtubeUrl  : string        = s.youtubeUrl  ?? '';
  const rtmpUrl     : string        = s.rtmpUrl     ?? '';
  const players                     = s.players     ?? {};
  const videoFile   : File | null   = s.videoFile   ?? null;
  const matchDetails                = s.matchDetails ?? {};
  const courtId     : string        = s.courtId     ?? '';
  const clubId      : string        = s.clubId      ?? '';   // passed so LiveDashboard skips the court→club lookup

  // Validate: need at least a player or a video source
  const hasValidData = !!(
    players?.p1 || players?.p2 || players?.p3 || players?.p4 ||
    filename || youtubeUrl || rtmpUrl
  );

  if (!hasValidData) {
    return (
      <div className="min-h-screen bg-[#0d0d0d] text-white flex items-center justify-center p-4">
        <div className="max-w-md w-full bg-[#161616] border border-[#393939] p-8 rounded-lg text-center space-y-4">
          <div className="w-12 h-12 bg-amber-500/20 rounded-full flex items-center justify-center mx-auto">
            <span className="text-amber-500 text-2xl">!</span>
          </div>
          <h2 className="text-xl font-bold">No Match Data</h2>
          <p className="text-sm text-[#8d8d8d]">Please start a match from the Club dashboard first.</p>
          <Navigate to="/" replace />
        </div>
      </div>
    );
  }

  return (
    <LiveDashboard
      filename={filename}
      youtubeUrl={youtubeUrl}
      rtmpUrl={rtmpUrl}
      players={players}
      videoFile={videoFile}
      matchDetails={matchDetails}
      courtId={courtId}
      clubId={clubId}
    />
  );
};

// ─── Root App ─────────────────────────────────────────────
function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/signup" element={<Signup />} />

      <Route path="/" element={
        <ProtectedRoute><AppLayout><ClubDashboard /></AppLayout></ProtectedRoute>
      } />
      <Route path="/clubs" element={
        <ProtectedRoute><AppLayout><ClubManagement /></AppLayout></ProtectedRoute>
      } />
      <Route path="/players" element={
        <ProtectedRoute><AppLayout><PlayersPage /></AppLayout></ProtectedRoute>
      } />
      <Route path="/players/:id" element={
        <ProtectedRoute><AppLayout><PlayerProfile /></AppLayout></ProtectedRoute>
      } />
      <Route path="/matches" element={
        <ProtectedRoute><AppLayout><MatchesPage /></AppLayout></ProtectedRoute>
      } />
      <Route path="/matches/:id" element={
        <ProtectedRoute><AppLayout><MatchDetail /></AppLayout></ProtectedRoute>
      } />
      {/* /live is full-screen — no AppLayout */}
      <Route path="/live" element={
        <ProtectedRoute><LiveDashboardWrapper /></ProtectedRoute>
      } />

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export default App;
