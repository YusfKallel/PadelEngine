import React, { useState, useRef, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  UploadCloud, Play, Users, Search, ExternalLink,
  CheckCircle2, AlertCircle, Loader2, X, Youtube, Radio,
  FileText, Trophy, MapPin, ChevronDown
} from 'lucide-react';
import { useAppData } from '../../context/AppDataContext';

const CV_SERVER = 'http://localhost:8000/api/v1';

const isLiveUrl = (u: string) => /^((rtmps?|rtsps?):\/\/.+|camera:\d+)$/.test(u.trim());

function isValidYoutubeUrl(url: string): boolean {
  return /^(https?:\/\/)?(www\.)?(youtube\.com\/watch\?v=|youtu\.be\/)[\w-]{11}/.test(url);
}

type UploadState = 'idle' | 'uploading' | 'done' | 'error';

const LEVELS = ['Beginner', 'Intermediate', 'Advanced', 'Pro / Elite'];

const ClubDashboard: React.FC = () => {
  const navigate = useNavigate();
  const { players, club } = useAppData();
  const [activeTab, setActiveTab] = useState<'matches' | 'players'>('matches');

  // ── Step 0: Match Details ─────────────────────────────────────────────────
  const [matchTitle, setMatchTitle] = useState('');
  const [matchLevel, setMatchLevel] = useState('');
  const [matchLocation, setMatchLocation] = useState('');
  const [matchNotes, setMatchNotes] = useState('');
  const [deuceRule, setDeuceRule] = useState(''); // '' = the AI finds out

  // ── Match Setup State ─────────────────────────────────────────────────────
  const [videoFile, setVideoFile] = useState<File | null>(null);
  const [youtubeUrl, setYoutubeUrl] = useState('');
  const [youtubeValid, setYoutubeValid] = useState<boolean | null>(null);
  const [rtmpUrl, setRtmpUrl] = useState('');
  // FIX-4: Store court ID directly instead of deriving it from the display name string.
  const [selectedCourtId, setSelectedCourtId] = useState<string>('');
  const [uploadState, setUploadState] = useState<UploadState>('idle');
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadedFilename, setUploadedFilename] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Assigned Player IDs
  const [p1, setP1] = useState<string>('');
  const [p2, setP2] = useState<string>('');
  const [p3, setP3] = useState<string>('');
  const [p4, setP4] = useState<string>('');
  const [playerSearch, setPlayerSearch] = useState('');

  // Auto-select first court when courts load, so courtId is never empty
  // even if the user skips the court dropdown.
  React.useEffect(() => {
    const courts = club?.courts || [];
    if (courts.length > 0 && !selectedCourtId) {
      setSelectedCourtId(courts[0].id);
      setMatchLocation(courts[0].name || `Court #${courts[0].number}`);
    }
  }, [club?.courts, selectedCourtId]);

  const courtCreatingRef = useRef(false);

  // If the club exists but has zero courts, auto-create a default one so
  // the flow is never blocked by "No court selected".
  React.useEffect(() => {
    if (!club?.id) return;
    if ((club.courts || []).length === 0 && !courtCreatingRef.current) {
      courtCreatingRef.current = true;
      const token = localStorage.getItem('token') || '';
      fetch(`http://localhost:8000/api/v1/clubs/${club.id}/courts`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({ name: 'Court 1', surfaceType: 'ARTIFICIAL_GRASS', dimensions: { length: 20, width: 10 }, lightingConfig: {}, cameraConfig: {} }),
      })
        .then(r => r.ok ? r.json() : null)
        .then(court => { if (court?.id) { setSelectedCourtId(court.id); setMatchLocation('Court 1'); } })
        .catch(() => { courtCreatingRef.current = false; /* allow retry on next mount */ });
    }
  }, [club?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const hasDetails = !!(matchTitle.trim());
  const hasSource = !!(videoFile || (youtubeUrl && youtubeValid) || isLiveUrl(rtmpUrl));
  const uploadReady = hasSource && (youtubeUrl ? true : rtmpUrl ? true : uploadState === 'done');
  const slots = [p1, p2, p3, p4];
  const playersReady = slots.every(Boolean) && new Set(slots).size === 4;   // four different people
  const canStartMatch = hasDetails && uploadReady && playersReady;

  // ── File handling ─────────────────────────────────────────────────────────

  const uploadFile = useCallback(async (file: File) => {
    setUploadState('uploading');
    setUploadProgress(0);
    setUploadError('');
    const formData = new FormData();
    formData.append('file', file);
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${CV_SERVER}/upload-and-extract`);
    const token = localStorage.getItem('token');
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) setUploadProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status === 200) {
        const data = JSON.parse(xhr.responseText);
        setUploadedFilename(data.video?.filename || data.filename || null);
        setUploadState('done');
        setUploadProgress(100);
      } else {
        setUploadState('error');
        setUploadError(`Server rejected the upload (${xhr.status}). Please try again.`);
      }
    };
    xhr.onerror = () => {
      setUploadState('error');
      setUploadError('Network error — is the backend running on port 8000?');
    };
    xhr.send(formData);
  }, []);

  const handleFileSelect = (file: File) => {
    if (!file.type.startsWith('video/')) { setUploadError('Only video files are supported.'); return; }
    setVideoFile(file);
    setYoutubeUrl('');
    setYoutubeValid(null);
    uploadFile(file);
  };

  const handleFileDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    const file = e.dataTransfer.files[0];
    if (file) handleFileSelect(file);
  };

  const handleYoutubeChange = (url: string) => {
    setYoutubeUrl(url);
    setVideoFile(null);
    setRtmpUrl('');
    setUploadState('idle');
    setUploadedFilename(null);
    if (url.length > 10) setYoutubeValid(isValidYoutubeUrl(url));
    else setYoutubeValid(null);
  };

  const handleRtmpChange = (url: string) => {
    setRtmpUrl(url);
    setYoutubeUrl('');
    setYoutubeValid(null);
    setVideoFile(null);
    setUploadState('idle');
    setUploadedFilename(null);
  };

  const handleStartMatch = () => {
    // Resolve courtId at the moment of launch — don't rely on state being ready.
    // Priority: user-selected → first court in club → fetch directly from API.
    const courtOptions = club?.courts || [];
    const resolvedCourtId =
      selectedCourtId ||                      // user explicitly picked one
      courtOptions[0]?.id ||                  // first court loaded in context
      '';

    // Always include clubId so LiveDashboard can skip the court→club lookup entirely
    const resolvedClubId = club?.id || '';

    console.log('[ClubDashboard] Starting match with:', {
      selectedCourtId,
      resolvedCourtId,
      resolvedClubId,
      availableCourts: courtOptions.map(c => ({ id: c.id, name: c.name })),
    });

    if (!resolvedCourtId) {
      // Last resort: fetch courts right now before navigating
      const token = localStorage.getItem('token') || '';
      if (resolvedClubId) {
        fetch(`http://localhost:8000/api/v1/clubs/${resolvedClubId}/courts`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        })
          .then(r => r.ok ? r.json() : [])
          .then((courts: any[]) => {
            const list = Array.isArray(courts) ? courts : (courts as any).data ?? [];
            const firstId = list[0]?.id || '';
            console.log('[ClubDashboard] Fetched courts, first ID:', firstId, 'list:', list);
            navigate('/live', {
              state: {
                filename    : uploadedFilename || undefined,
                youtubeUrl  : youtubeUrl       || undefined,
                rtmpUrl     : rtmpUrl          || undefined,
                players     : { p1, p2, p3, p4 },
                videoFile   : videoFile        || undefined,
                matchDetails: { title: matchTitle, level: matchLevel, location: matchLocation, notes: matchNotes, deuceRule },
                courtId     : firstId,
                clubId      : resolvedClubId,
              },
            });
          })
          .catch((err) => {
            console.error('[ClubDashboard] Failed to fetch courts:', err);
            navigate('/live', {
              state: {
                filename: uploadedFilename || undefined, youtubeUrl: youtubeUrl || undefined,
                rtmpUrl: rtmpUrl || undefined, players: { p1, p2, p3, p4 },
                videoFile: videoFile || undefined,
                matchDetails: { title: matchTitle, level: matchLevel, location: matchLocation, notes: matchNotes, deuceRule },
                courtId: '', clubId: resolvedClubId,
              },
            });
          });
        return;
      }
    }

    console.log('[ClubDashboard] Navigating to /live with state:', {
      courtId: resolvedCourtId,
      clubId: resolvedClubId,
      players: { p1, p2, p3, p4 },
    });

    navigate('/live', {
      state: {
        filename    : uploadedFilename || undefined,
        youtubeUrl  : youtubeUrl       || undefined,
        rtmpUrl     : rtmpUrl          || undefined,
        players     : { p1, p2, p3, p4 },
        videoFile   : videoFile        || undefined,
        matchDetails: { title: matchTitle, level: matchLevel, location: matchLocation, notes: matchNotes, deuceRule },
        courtId     : resolvedCourtId,
        clubId      : resolvedClubId,
      },
    });
  };

  const clearFile = () => {
    setVideoFile(null); setUploadState('idle');
    setUploadProgress(0); setUploadedFilename(null); setUploadError('');
  };

  // ── Sub-components ────────────────────────────────────────────────────────

  const PlayerSelect = ({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) => (
    <div className="space-y-1">
      <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">{label}</label>
      <div className="relative">
        <select
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="w-full bg-[#262626] text-[#f4f4f4] border border-[#393939] focus:border-[#0f62fe] p-3 outline-none transition-colors appearance-none pr-8"
        >
          <option value="">Select player...</option>
          {players.map(p => {
            // Someone already on court can't be chosen for another slot
            const slot = p.id === value ? -1 : slots.indexOf(p.id);
            return (
              <option key={p.id} value={p.id} disabled={slot >= 0}>
                {p.name} — LVL {p.skillLevel}{slot >= 0 ? ` (Player ${slot + 1})` : ''}
              </option>
            );
          })}
        </select>
        <div className="absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none text-[#525252]">▾</div>
      </div>
    </div>
  );

  const StepHeader = ({ num, label, done, locked }: { num: number; label: string; done: boolean; locked?: boolean }) => (
    <h3 className="text-sm font-bold text-[#f4f4f4] tracking-widest uppercase flex items-center gap-2 pb-2 border-b border-[#393939]">
      <span className={`w-5 h-5 flex items-center justify-center text-xs text-white ${done ? 'bg-emerald-600' : locked ? 'bg-[#525252]' : 'bg-[#0f62fe]'}`}>
        {done ? '✓' : num}
      </span>
      {label}
    </h3>
  );

  const filteredPlayers = players.filter(p => p.name.toLowerCase().includes(playerSearch.toLowerCase()));
  const courtOptions = club?.courts || [];

  return (
    <div className="space-y-6 animate-fade-in">
      {/* Tab bar */}
      <div className="flex border-b border-[#393939]">
        {(['matches', 'players'] as const).map(tab => (
          <button
            key={tab}
            onClick={() => setActiveTab(tab)}
            className={`flex items-center gap-2 px-5 py-3 text-sm font-semibold border-b-2 transition-colors ${activeTab === tab
              ? 'border-[#0f62fe] text-white'
              : 'border-transparent text-[#8d8d8d] hover:text-white'}`}
          >
            {tab === 'matches' ? <Play className="w-4 h-4" /> : <Users className="w-4 h-4" />}
            {tab === 'matches' ? 'New Match Analysis' : 'Player Database'}
          </button>
        ))}
      </div>

      {/* ─── NEW MATCH TAB ─────────────────────────────────────────────────── */}
      {activeTab === 'matches' && (
        <div className="space-y-8 max-w-3xl">
          <div>
            <h2 className="text-2xl font-semibold tracking-tight text-[#f4f4f4] mb-1">Configure New Match</h2>
            <p className="text-sm text-[#8d8d8d]">Complete all steps to begin computer vision analysis.</p>
          </div>

          {/* ── Step 0: Match Details ── */}
          <div className="space-y-4">
            <StepHeader num={0} label="Match Details" done={hasDetails} />
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="space-y-1 md:col-span-2">
                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider flex items-center gap-1">
                  <FileText className="w-3 h-3" /> Match Title *
                </label>
                <input
                  value={matchTitle}
                  onChange={e => setMatchTitle(e.target.value)}
                  placeholder="Club Cup — Semi Final, Friendly Match..."
                  className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white p-3 outline-none text-sm transition-colors"
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider flex items-center gap-1">
                  <Trophy className="w-3 h-3" /> Level
                </label>
                <div className="relative">
                  <select
                    value={matchLevel}
                    onChange={e => setMatchLevel(e.target.value)}
                    className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white p-3 outline-none text-sm appearance-none pr-8"
                  >
                    <option value="">Select level...</option>
                    {LEVELS.map(l => <option key={l}>{l}</option>)}
                  </select>
                  <ChevronDown className="absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#525252] pointer-events-none" />
                </div>
              </div>
              <div className="space-y-1">
                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider flex items-center gap-1">
                  <MapPin className="w-3 h-3" /> Court / Location
                </label>
                {courtOptions.length > 0 ? (
                  <div className="relative">
                    {/* FIX-4: value is selectedCourtId (the DB id), not the display name */}
                    <select
                      value={selectedCourtId}
                      onChange={e => {
                        const id = e.target.value;
                        setSelectedCourtId(id);
                        const court = courtOptions.find(c => c.id === id);
                        setMatchLocation(court ? (court.name || `Court #${court.number}`) : (id === 'other' ? 'Other' : ''));
                      }}
                      className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white p-3 outline-none text-sm appearance-none pr-8"
                    >
                      <option value="">Select court...</option>
                      {courtOptions.map(c => (
                        <option key={c.id} value={c.id}>Court #{c.number} — {c.surface}</option>
                      ))}
                      <option value="other">Other...</option>
                    </select>
                    <ChevronDown className="absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#525252] pointer-events-none" />
                  </div>
                ) : (
                  <input
                    value={matchLocation}
                    onChange={e => setMatchLocation(e.target.value)}
                    placeholder="Court name or address..."
                    className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white p-3 outline-none text-sm transition-colors"
                  />
                )}
              </div>
              <div className="space-y-1 md:col-span-2">
                <label htmlFor="deuce-rule" className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">At 40-40</label>
                <div className="relative">
                  <select
                    id="deuce-rule"
                    value={deuceRule}
                    onChange={e => setDeuceRule(e.target.value)}
                    className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white p-3 outline-none text-sm appearance-none pr-8"
                  >
                    <option value="">Detect automatically</option>
                    <option value="advantage">Advantage: win by two points</option>
                    <option value="golden">Golden point: the next point wins the game</option>
                    <option value="star">Star point: two advantages at most, then one deciding point</option>
                  </select>
                  <ChevronDown className="absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#525252] pointer-events-none" />
                </div>
                <p className="text-xs text-[#8d8d8d]">What your club plays when a game reaches 40-40.</p>
              </div>
              <div className="space-y-1 md:col-span-2">
                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">Notes (optional)</label>
                <textarea
                  value={matchNotes}
                  onChange={e => setMatchNotes(e.target.value)}
                  placeholder="Any extra context about this match..."
                  rows={2}
                  className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white p-3 outline-none text-sm resize-none transition-colors"
                />
              </div>
            </div>
          </div>

          {/* ── Step 1: Video Source ── */}
          <div className="space-y-4 relative">
            {!hasDetails && (
              <div className="absolute inset-0 bg-[#0d0d0d]/70 backdrop-blur-[2px] z-10 flex items-center justify-center">
                <p className="text-sm text-[#8d8d8d] border border-[#393939] px-4 py-2 bg-[#1c1c1c]">Enter match title first</p>
              </div>
            )}
            <StepHeader num={1} label="Video Source" done={hasSource} locked={!hasDetails} />
            <input ref={fileInputRef} type="file" accept="video/*" className="hidden"
              onChange={e => { const f = e.target.files?.[0]; if (f) handleFileSelect(f); }} />
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* Upload Zone */}
              <div>
                <div
                  onDragOver={e => e.preventDefault()} onDrop={handleFileDrop}
                  onClick={() => fileInputRef.current?.click()}
                  className={`border-2 border-dashed p-6 text-center cursor-pointer group transition-all h-36 flex flex-col items-center justify-center relative ${videoFile
                    ? 'border-[#0f62fe] bg-[#0f62fe]/10'
                    : 'border-[#525252] bg-[#161616] hover:border-[#8d8d8d] hover:bg-[#1c1c1c]'}`}
                >
                  {videoFile ? (
                    <>
                      <UploadCloud className="w-7 h-7 text-[#0f62fe] mb-2" />
                      <p className="text-sm text-white font-medium truncate max-w-full px-2">{videoFile.name}</p>
                      <button onClick={e => { e.stopPropagation(); clearFile(); }}
                        className="absolute top-2 right-2 text-[#525252] hover:text-red-400"><X className="w-4 h-4" /></button>
                    </>
                  ) : (
                    <>
                      <UploadCloud className="w-8 h-8 text-[#525252] group-hover:text-white mb-2 transition-colors" />
                      <p className="text-sm text-[#8d8d8d] group-hover:text-[#c6c6c6]">Click or drag & drop MP4 / MOV</p>
                    </>
                  )}
                </div>
                {uploadState === 'uploading' && (
                  <div className="mt-2 space-y-1">
                    <div className="flex justify-between text-xs text-[#8d8d8d]">
                      <span className="flex items-center gap-1"><Loader2 className="w-3 h-3 animate-spin" /> Uploading...</span>
                      <span>{uploadProgress}%</span>
                    </div>
                    <div className="h-1.5 bg-[#393939]">
                      <div className="h-full bg-[#0f62fe] transition-all" style={{ width: `${uploadProgress}%` }} />
                    </div>
                  </div>
                )}
                {uploadState === 'done' && <p className="mt-2 text-xs text-emerald-400 flex items-center gap-1"><CheckCircle2 className="w-3 h-3" /> Upload complete</p>}
                {uploadState === 'error' && <p className="mt-2 text-xs text-red-400 flex items-center gap-1"><AlertCircle className="w-3 h-3" /> {uploadError}</p>}
              </div>

              {/* YouTube URL */}
              <div className="bg-[#161616] border border-[#525252] p-5 h-36 flex flex-col justify-center space-y-3">
                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider flex items-center gap-1">
                  <Youtube className="w-3.5 h-3.5" /> YouTube URL
                </label>
                <p className="text-[10px] text-[#525252]">Processed by CV server — playback via backend pipeline</p>
                <div className="relative">
                  <input
                    type="text" value={youtubeUrl}
                    onChange={e => handleYoutubeChange(e.target.value)}
                    className={`w-full bg-[#262626] border focus:outline-none text-white p-2.5 pr-9 text-sm transition-colors ${youtubeValid === false
                      ? 'border-red-500/50' : youtubeValid === true ? 'border-emerald-500/50' : 'border-[#393939] focus:border-[#0f62fe]'}`}
                    placeholder="https://youtu.be/..."
                  />
                  {youtubeValid === true && <CheckCircle2 className="absolute right-2.5 top-1/2 -translate-y-1/2 w-4 h-4 text-emerald-400" />}
                  {youtubeValid === false && <AlertCircle className="absolute right-2.5 top-1/2 -translate-y-1/2 w-4 h-4 text-red-400" />}
                </div>
                {youtubeValid === false && <p className="text-xs text-red-400">Invalid YouTube URL format</p>}
              </div>
            </div>

            {/* RTMP Live Stream input */}
            <div className="bg-[#161616] border border-[#525252] p-5 space-y-3">
              <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider flex items-center gap-2">
                <Radio className="w-3.5 h-3.5 text-red-400" /> Live match: camera or stream
              </label>
              <p className="text-[10px] text-[#525252]">IP camera: rtsp://…  ·  stream server: rtmp://…  ·  webcam on this PC: camera:0</p>
              <input
                type="text"
                value={rtmpUrl}
                onChange={e => handleRtmpChange(e.target.value)}
                placeholder="rtsp://user:password@192.168.1.20/stream1"
                className={`w-full bg-[#262626] border focus:outline-none text-white p-2.5 text-sm font-mono transition-colors ${
                  isLiveUrl(rtmpUrl) ? 'border-red-500/50' : 'border-[#393939] focus:border-red-500'
                }`}
              />
              {isLiveUrl(rtmpUrl) && (
                <p className="text-[10px] text-red-400 flex items-center gap-1">
                  <span className="w-1.5 h-1.5 rounded-full bg-red-500 animate-pulse inline-block" />
                  Live — calibration frame captured from stream on start
                </p>
              )}
            </div>
          </div>

          {/* ── Step 2: Player Profiles ── */}
          <div className="space-y-4 relative">
            {!hasSource && (
              <div className="absolute inset-0 bg-[#0d0d0d]/70 backdrop-blur-[2px] z-10 flex items-center justify-center">
                <p className="text-sm text-[#8d8d8d] border border-[#393939] px-4 py-2 bg-[#1c1c1c]">Complete Step 1 first</p>
              </div>
            )}
            <StepHeader num={2} label="Profile Assignment" done={playersReady} locked={!hasSource} />
            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-8 gap-y-5">
              <div className="space-y-4">
                <div className="bg-[#0f62fe]/10 border border-[#0f62fe]/30 p-2 text-center text-xs font-bold tracking-widest text-[#4589ff]">TEAM 1 — NEAR SIDE</div>
                <PlayerSelect label="Player 1 (Left)" value={p1} onChange={setP1} />
                <PlayerSelect label="Player 2 (Right)" value={p2} onChange={setP2} />
              </div>
              <div className="space-y-4">
                <div className="bg-[#da1e28]/10 border border-[#da1e28]/30 p-2 text-center text-xs font-bold tracking-widest text-[#fa4d56]">TEAM 2 — FAR SIDE</div>
                <PlayerSelect label="Player 3 (Left)" value={p3} onChange={setP3} />
                <PlayerSelect label="Player 4 (Right)" value={p4} onChange={setP4} />
              </div>
            </div>
            {players.length < 4 && (
              <p className="text-xs text-amber-400">A match needs four different players. Add {4 - players.length} more in the Players section.</p>
            )}
            <p className="text-xs text-[#525252]">💡 You'll confirm exact court positions after court calibration in the live analysis view.</p>
          </div>

          {/* ── Step 3: Launch ── */}
          <div className="space-y-4">
            <StepHeader num={3} label="Launch Analysis" done={false} locked={!canStartMatch} />
            {uploadState === 'uploading' && (
              <div className="bg-amber-500/10 border border-amber-500/30 p-3 flex items-center gap-2 text-sm text-amber-400">
                <Loader2 className="w-4 h-4 animate-spin flex-shrink-0" /> Uploading video — please wait...
              </div>
            )}
            <button
              onClick={handleStartMatch}
              disabled={!canStartMatch}
              className="w-full flex items-center justify-center gap-3 bg-[#0f62fe] hover:bg-[#0353e9] disabled:bg-[#262626] disabled:text-[#525252] disabled:cursor-not-allowed text-white p-4 font-bold tracking-widest uppercase transition-colors"
            >
              <Play className="w-5 h-5 fill-current" />
              {canStartMatch ? 'LAUNCH COMPUTER VISION ENGINE' : 'COMPLETE ALL STEPS TO CONTINUE'}
            </button>
          </div>
        </div>
      )}

      {/* ─── PLAYER DATABASE TAB ───────────────────────────────────────── */}
      {activeTab === 'players' && (
        <div className="space-y-5 animate-fade-in">
          <div className="flex justify-between items-end">
            <div>
              <h2 className="text-2xl font-semibold tracking-tight text-[#f4f4f4]">Player Database</h2>
              <p className="text-sm text-[#8d8d8d]">{players.length} registered athletes. Add more in the Players section.</p>
            </div>
          </div>
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#8d8d8d]" />
            <input
              type="text" value={playerSearch}
              onChange={e => setPlayerSearch(e.target.value)}
              placeholder="Search athletes by name..."
              className="w-full bg-[#161616] border border-[#393939] focus:border-[#0f62fe] text-white p-3 pl-10 outline-none text-sm transition-colors"
            />
          </div>
          <div className="border border-[#393939] overflow-hidden">
            <table className="w-full text-left text-sm">
              <thead className="bg-[#1c1c1c] text-[#8d8d8d]">
                <tr>
                  {['Athlete', 'Skill (NTRP)', 'Position', 'Matches', 'Win Rate', ''].map(h => (
                    <th key={h} className="p-4 text-[10px] font-semibold uppercase tracking-wider">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-[#393939]">
                {filteredPlayers.map(p => (
                  <tr key={p.id} className="hover:bg-[#1c1c1c] transition-colors">
                    <td className="p-4">
                      <div className="flex items-center gap-3">
                        <div className="w-8 h-8 flex items-center justify-center text-sm font-bold text-white flex-shrink-0"
                          style={{ background: p.avatarColor }}>{p.name.charAt(0)}</div>
                        <span className="font-medium text-white">{p.name}</span>
                      </div>
                    </td>
                    <td className="p-4"><span className="bg-[#262626] border border-[#393939] px-2 py-1 text-xs font-bold text-white">{p.skillLevel}</span></td>
                    <td className="p-4 text-[#8d8d8d] text-xs">{p.position} / {p.dominantHand[0]}-hand</td>
                    <td className="p-4 text-[#8d8d8d]">{p.matchesPlayed}</td>
                    <td className="p-4">
                      <span className={`text-xs font-bold ${p.matchesPlayed > 0 && (p.wins / p.matchesPlayed) > 0.6 ? 'text-emerald-400' : 'text-[#8d8d8d]'}`}>
                        {p.matchesPlayed > 0 ? ((p.wins / p.matchesPlayed) * 100).toFixed(0) + '%' : 'N/A'}
                      </span>
                    </td>
                    <td className="p-4 text-right">
                      <button onClick={() => navigate(`/players/${p.id}`)}
                        className="flex items-center gap-1 text-[#0f62fe] hover:text-[#4589ff] font-medium text-xs ml-auto">
                        View Stats <ExternalLink className="w-3 h-3" />
                      </button>
                    </td>
                  </tr>
                ))}
                {filteredPlayers.length === 0 && (
                  <tr><td colSpan={6} className="p-8 text-center text-[#525252]">No athletes found.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};

export default ClubDashboard;
