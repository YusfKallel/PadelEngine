import React, { useState, useRef } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { ArrowLeft, Zap, Target, Activity, Trophy, TrendingUp, Users, Edit3, Save, X, Camera, RefreshCw } from 'lucide-react';
import { useAppData } from '../../context/AppDataContext';
import type { PlayerProfile as PlayerProfileType } from '../../context/AppDataContext';
import * as api from '../../api/padelApi';

const CV_SERVER = 'http://localhost:8000';


// ── Radar Chart ─────────────────────────────────────────────────────────────

const RadarChart = ({ data, color }: { data: { label: string; value: number }[]; color: string }) => {
    const cx = 120, cy = 120, r = 90;
    const n = data.length;
    const angles = data.map((_, i) => (i * 2 * Math.PI) / n - Math.PI / 2);
    const toXY = (angle: number, radius: number) => ({ x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) });
    const gridLevels = [0.25, 0.5, 0.75, 1.0];
    const dataPoints = data.map((d, i) => toXY(angles[i], (d.value / 10) * r));
    const polyPoints = dataPoints.map(p => `${p.x},${p.y}`).join(' ');
    return (
        <svg viewBox="0 0 240 240" className="w-full max-w-[280px] mx-auto">
            {gridLevels.map(lv => (
                <polygon key={lv} points={angles.map(a => { const p = toXY(a, lv * r); return `${p.x},${p.y}`; }).join(' ')} fill="none" stroke="#393939" strokeWidth="1" />
            ))}
            {angles.map((a, i) => { const outer = toXY(a, r); return <line key={i} x1={cx} y1={cy} x2={outer.x} y2={outer.y} stroke="#525252" strokeWidth="1" />; })}
            <polygon points={polyPoints} fill={`${color}30`} stroke={color} strokeWidth="2" />
            {dataPoints.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r="4" fill={color} stroke="#161616" strokeWidth="2" />)}
            {data.map((d, i) => {
                const labelPos = toXY(angles[i], r + 18);
                return <text key={i} x={labelPos.x} y={labelPos.y} textAnchor="middle" dominantBaseline="middle" fontSize="9" fill="#8d8d8d" fontFamily="monospace" className="uppercase tracking-wider">{d.label}</text>;
            })}
        </svg>
    );
};

// ── Donut Chart ──────────────────────────────────────────────────────────────

const DonutChart = ({ groundstrokes, lobs, smashes, total }: { groundstrokes: number; lobs: number; smashes: number; total: number }) => {
    const r = 54, circ = 2 * Math.PI * r;
    const slices = [
        { pct: total > 0 ? groundstrokes / total : 0, color: '#24a148', label: 'Groundstroke' },
        { pct: total > 0 ? lobs / total : 0, color: '#8a3ffc', label: 'Lob (Globo)' },
        { pct: total > 0 ? smashes / total : 0, color: '#da1e28', label: 'Smash' },
    ];
    let offset = 0;
    const arcs = slices.map(s => { const arc = { ...s, offset }; offset += s.pct; return arc; });
    return (
        <div className="flex flex-col items-center gap-4">
            <svg viewBox="0 0 120 120" className="w-40 h-40">
                <circle cx="60" cy="60" r={r} fill="none" stroke="#262626" strokeWidth="14" />
                {arcs.map((a, i) => (
                    <circle key={i} cx="60" cy="60" r={r} fill="none" stroke={a.color} strokeWidth="14"
                        strokeDasharray={`${a.pct * circ} ${circ}`}
                        strokeDashoffset={-a.offset * circ}
                        style={{ transform: 'rotate(-90deg)', transformOrigin: '60px 60px' }} />
                ))}
            </svg>
            <div className="flex flex-col gap-1.5 w-full">
                {slices.map((s, i) => (
                    <div key={i} className="flex items-center justify-between text-xs">
                        <div className="flex items-center gap-2"><div className="w-2 h-2 rounded-full" style={{ background: s.color }} /><span className="text-[#8d8d8d]">{s.label}</span></div>
                        <span className="font-bold text-white">{(s.pct * 100).toFixed(0)}%</span>
                    </div>
                ))}
            </div>
        </div>
    );
};

// ── Field Component ──────────────────────────────────────────────────────────

const EditField = ({ label, children }: { label: string; children: React.ReactNode }) => (
    <div className="space-y-1">
        <label className="text-[10px] font-semibold text-[#8d8d8d] uppercase tracking-wider">{label}</label>
        {children}
    </div>
);

const EditInput = ({ value, onChange, type = 'text' }: { value: string | number; onChange: (v: string) => void; type?: string }) => (
    <input type={type} value={value} onChange={e => onChange(e.target.value)}
        className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white px-3 py-2 text-sm outline-none transition-colors" />
);

// ── Main ─────────────────────────────────────────────────────────────────────

export default function PlayerProfile() {
    const { id } = useParams<{ id: string }>();
    const navigate = useNavigate();
    const { players, matches, updatePlayer, refreshPlayers } = useAppData();

    const player = players.find(p => p.id === id);

    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState<PlayerProfileType | null>(null);
    const [saving, setSaving] = useState(false);
    const [saveError, setSaveError] = useState<string | null>(null);
    const [uploadingPhoto, setUploadingPhoto] = useState(false);
    const [photoPreview, setPhotoPreview] = useState<string | null>(null);
    const photoInputRef = useRef<HTMLInputElement>(null);

    if (!player) return (
        <div className="text-center py-24">
            <p className="text-[#8d8d8d] text-lg">Player not found.</p>
            <button onClick={() => navigate('/players')} className="mt-4 text-[#0f62fe] hover:underline">Back to Players</button>
        </div>
    );

    const photoSrc = photoPreview || (player.photoUrl ? `${CV_SERVER}${player.photoUrl}` : null);
    const winRate = player.matchesPlayed > 0 ? ((player.wins / player.matchesPlayed) * 100).toFixed(0) : '0';

    const radarData = [
        { label: 'Speed', value: Math.min(10, player.maxSpeed * 0.9) },
        { label: 'Smash', value: player.totalShots > 0 ? (player.smashes / player.totalShots) * 100 / 7 : 3 },
        { label: 'Positioning', value: player.skillLevel * 0.9 },
        { label: 'Consistency', value: player.matchesPlayed > 0 ? Math.min(10, player.wins / player.matchesPlayed * 12) : 4 },
        { label: 'Power', value: Math.min(10, player.maxSpeed * 0.7) },
        { label: 'Lob Rate', value: player.totalShots > 0 ? Math.min(10, (player.lobs / player.totalShots) * 50) : 3 },
    ];

    const playerMatches = matches.filter(m => [...m.team1, ...m.team2].includes(player.id)).slice(0, 5);
    const getOpponent = (m: typeof matches[0]) => {
        const isTeam1 = m.team1.includes(player.id);
        return (isTeam1 ? m.team2 : m.team1).map(oid => players.find(p => p.id === oid)?.name.split(' ')[0] || 'Unknown').join(' & ');
    };
    const getOutcome = (m: typeof matches[0]) => {
        const isTeam1 = m.team1.includes(player.id);
        if (isTeam1) return m.scoreTeam1 > m.scoreTeam2 ? 'W' : 'L';
        return m.scoreTeam2 > m.scoreTeam1 ? 'W' : 'L';
    };

    const handleStartEdit = () => {
        setDraft({ ...player });
        setEditing(true);
    };

    const handleCancelEdit = () => {
        setEditing(false);
        setDraft(null);
        setPhotoPreview(null);
    };

    const handleSave = async () => {
        if (!draft) return;
        setSaving(true);
        setSaveError(null);
        try {
            // If a new photo was selected, upload it first
            if (photoInputRef.current?.files?.[0]) {
                const file = photoInputRef.current.files[0];
                await api.uploadPlayerPhoto(player.id, file);
            }
            const { id: _id, ...fields } = draft;
            await updatePlayer(player.id, fields);
            await refreshPlayers();
            setEditing(false);
            setDraft(null);
            setPhotoPreview(null);
        } catch (e: any) {
            // BUG-22 FIX: surface errors to the user instead of swallowing
            setSaveError(e.message || 'Failed to save profile. Please try again.');
        } finally { setSaving(false); }
    };

    const handlePhotoChange = (e: React.ChangeEvent<HTMLInputElement>) => {
        const file = e.target.files?.[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = ev => setPhotoPreview(ev.target?.result as string);
        reader.readAsDataURL(file);
    };

    const handleQuickPhotoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
        const file = e.target.files?.[0];
        if (!file) return;
        setUploadingPhoto(true);
        try {
            await api.uploadPlayerPhoto(player.id, file);
            await refreshPlayers();
        } catch (e: any) {
            console.error('Photo upload failed:', e.message);
        } finally { setUploadingPhoto(false); }
    };

    const d = editing && draft ? draft : player;

    return (
        <div className="space-y-8 animate-fade-in">
            {/* Back */}
            <div className="flex items-center justify-between">
                <button onClick={() => navigate('/players')}
                    className="flex items-center gap-2 text-sm text-[#8d8d8d] hover:text-white transition-colors group">
                    <ArrowLeft className="w-4 h-4 group-hover:-translate-x-1 transition-transform" /> All Players
                </button>
                {!editing ? (
                    <button onClick={handleStartEdit}
                        className="flex items-center gap-2 px-4 py-2 text-sm font-semibold bg-[#1c1c1c] border border-[#393939] hover:border-[#525252] text-white transition-colors">
                        <Edit3 className="w-4 h-4" /> Edit Profile
                    </button>
                ) : (
                    <div className="flex flex-col items-end gap-2">
                        {saveError && (
                            <div className="text-red-400 text-xs bg-red-500/10 border border-red-500/30 px-3 py-1.5 max-w-xs text-right">
                                ⚠ {saveError}
                            </div>
                        )}
                        <div className="flex gap-2">
                            <button onClick={handleCancelEdit} className="flex items-center gap-1.5 px-3 py-2 text-sm border border-[#393939] text-[#8d8d8d] hover:text-white">
                                <X className="w-4 h-4" /> Cancel
                            </button>
                            <button onClick={handleSave} disabled={saving}
                                className="flex items-center gap-1.5 px-4 py-2 text-sm font-semibold bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white transition-colors">
                                {saving ? <><RefreshCw className="w-4 h-4 animate-spin" /> Saving…</> : <><Save className="w-4 h-4" /> Save</>}
                            </button>
                        </div>
                    </div>
                )}
            </div>

            {/* Hero Banner */}
            <div className="relative overflow-hidden border border-[#393939]"
                style={{ background: `linear-gradient(135deg, #0d0d14 0%, ${player.avatarColor}22 100%)` }}>
                <div className="absolute right-8 top-0 text-[180px] font-black opacity-[0.04] pointer-events-none select-none text-white leading-none">
                    {player.name.charAt(0)}
                </div>
                <div className="p-8">
                    <div className="flex flex-col md:flex-row gap-6 items-start md:items-center">
                        {/* Photo / Avatar */}
                        <div className="relative group">
                            <div className="w-24 h-24 overflow-hidden flex-shrink-0">
                                {photoSrc ? (
                                    <img src={photoSrc} alt={player.name} className="w-full h-full object-cover" />
                                ) : (
                                    <div className="w-full h-full flex items-center justify-center text-4xl font-black text-white"
                                        style={{ background: player.avatarColor }}>
                                        {player.name.charAt(0)}
                                    </div>
                                )}
                            </div>
                            {/* Quick photo upload (non-edit mode) */}
                            {!editing && (
                                <button
                                    onClick={() => { const inp = document.createElement('input'); inp.type = 'file'; inp.accept = 'image/*'; inp.onchange = e => handleQuickPhotoUpload(e as any); inp.click(); }}
                                    className="absolute inset-0 flex items-center justify-center bg-black/60 opacity-0 group-hover:opacity-100 transition-opacity"
                                >
                                    {uploadingPhoto ? <RefreshCw className="w-5 h-5 text-white animate-spin" /> : <Camera className="w-5 h-5 text-white" />}
                                </button>
                            )}
                            {/* Edit mode photo change */}
                            {editing && (
                                <>
                                    <button onClick={() => photoInputRef.current?.click()}
                                        className="absolute inset-0 flex items-center justify-center bg-black/60">
                                        <Camera className="w-5 h-5 text-white" />
                                    </button>
                                    <input ref={photoInputRef} type="file" accept="image/*" className="hidden" onChange={handlePhotoChange} />
                                </>
                            )}
                            <div className="absolute -bottom-1 -right-1 w-5 h-5 border-2 border-[#161616] rounded-full"
                                style={{ background: player.wins / Math.max(player.matchesPlayed, 1) > 0.6 ? '#24a148' : '#f1c21b' }} />
                        </div>

                        <div className="flex-1">
                            {editing && draft ? (
                                <div className="grid grid-cols-2 gap-3">
                                    <EditField label="Full Name">
                                        <EditInput value={draft.name} onChange={v => setDraft(p => p ? ({ ...p, name: v }) : p)} />
                                    </EditField>
                                    <EditField label="Nationality">
                                        <EditInput value={draft.nationality || ''} onChange={v => setDraft(p => p ? ({ ...p, nationality: v }) : p)} />
                                    </EditField>
                                    <EditField label="Position">
                                        <select value={draft.position} onChange={e => setDraft(p => p ? ({ ...p, position: e.target.value as any }) : p)}
                                            className="w-full bg-[#262626] border border-[#393939] text-white px-3 py-2 text-sm outline-none">
                                            <option>Left</option><option>Right</option>
                                        </select>
                                    </EditField>
                                    <EditField label="Dominant Hand">
                                        <select value={draft.dominantHand} onChange={e => setDraft(p => p ? ({ ...p, dominantHand: e.target.value as any }) : p)}
                                            className="w-full bg-[#262626] border border-[#393939] text-white px-3 py-2 text-sm outline-none">
                                            <option>Right</option><option>Left</option>
                                        </select>
                                    </EditField>
                                    <EditField label="Skill Level">
                                        <EditInput value={draft.skillLevel} type="number" onChange={v => setDraft(p => p ? ({ ...p, skillLevel: parseFloat(v) || 5 }) : p)} />
                                    </EditField>
                                    <EditField label="Joined Date">
                                        <EditInput value={draft.joinedDate} type="date" onChange={v => setDraft(p => p ? ({ ...p, joinedDate: v }) : p)} />
                                    </EditField>
                                    <div className="col-span-2">
                                        <EditField label="Bio">
                                            <textarea value={draft.bio || ''} onChange={e => setDraft(p => p ? ({ ...p, bio: e.target.value }) : p)}
                                                rows={2}
                                                className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white px-3 py-2 text-sm outline-none resize-none" />
                                        </EditField>
                                    </div>
                                </div>
                            ) : (
                                <>
                                    <div className="flex flex-wrap gap-2 items-center mb-1">
                                        <h2 className="text-3xl font-black tracking-tight text-white">{player.name}</h2>
                                        <span className="text-xs font-bold px-2 py-0.5 border"
                                            style={{ color: player.avatarColor, borderColor: `${player.avatarColor}50`, background: `${player.avatarColor}15` }}>
                                            {player.position} / {player.dominantHand[0]}-hand
                                        </span>
                                        {player.nationality && (
                                            <span className="text-xs px-2 py-0.5 bg-[#262626] border border-[#393939] text-[#8d8d8d]">{player.nationality}</span>
                                        )}
                                    </div>
                                    <p className="text-sm text-[#8d8d8d]">
                                        Member since {new Date(player.joinedDate).toLocaleDateString('en-US', { year: 'numeric', month: 'long' })}
                                        {player.skillLevel && <> · Skill {player.skillLevel.toFixed(1)}/10</>}
                                    </p>
                                    {player.bio && <p className="text-sm text-[#c6c6c6] mt-2 max-w-lg">{player.bio}</p>}
                                </>
                            )}
                        </div>
                    </div>

                    {/* Career Stats Ribbon */}
                    <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mt-8 pt-6 border-t border-white/10">
                        {[
                            { icon: <Trophy className="w-4 h-4" />, label: 'Matches', value: player.matchesPlayed },
                            { icon: <TrendingUp className="w-4 h-4" />, label: 'Win Rate', value: `${winRate}%` },
                            { icon: <Zap className="w-4 h-4" />, label: 'Max Speed', value: `${Math.round(player.maxSpeed * 3.6)} km/h` },
                            { icon: <Target className="w-4 h-4" />, label: 'Total Shots', value: player.totalShots },
                        ].map(s => (
                            <div key={s.label} className="text-center">
                                <div className="flex items-center justify-center gap-1 mb-1 opacity-60" style={{ color: player.avatarColor }}>{s.icon}</div>
                                <div className="text-2xl font-black text-white">{s.value}</div>
                                <div className="text-[10px] text-[#8d8d8d] uppercase tracking-widest mt-0.5">{s.label}</div>
                            </div>
                        ))}
                    </div>
                </div>
            </div>

            {/* Charts Row */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                <div className="bg-[#161616] border border-[#393939] p-6">
                    <h4 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest mb-4 flex items-center gap-2">
                        <Activity className="w-4 h-4" /> Performance Radar
                    </h4>
                    <RadarChart data={radarData} color={player.avatarColor} />
                </div>
                <div className="bg-[#161616] border border-[#393939] p-6">
                    <h4 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest mb-4 flex items-center gap-2">
                        <Target className="w-4 h-4" /> Shot Distribution
                    </h4>
                    <DonutChart groundstrokes={player.groundstrokes} lobs={player.lobs} smashes={player.smashes} total={player.totalShots} />
                </div>
            </div>

            {/* Match History */}
            <div className="bg-[#161616] border border-[#393939] overflow-hidden">
                <div className="p-5 border-b border-[#393939]">
                    <h4 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest flex items-center gap-2">
                        <Users className="w-4 h-4" /> Recent Matches
                    </h4>
                </div>
                {playerMatches.length === 0 ? (
                    <div className="p-8 text-center text-[#525252] text-sm">No matches recorded yet.</div>
                ) : (
                    <table className="w-full text-sm">
                        <thead className="bg-[#1c1c1c]">
                            <tr>{['Date', 'Opponents', 'Score', 'Result'].map(h => (
                                <th key={h} className="p-4 text-left text-[10px] font-semibold text-[#8d8d8d] uppercase tracking-wider">{h}</th>
                            ))}</tr>
                        </thead>
                        <tbody className="divide-y divide-[#393939]">
                            {playerMatches.map(m => {
                                const outcome = getOutcome(m);
                                return (
                                    <tr key={m.id} onClick={() => navigate(`/matches/${m.id}`)}
                                        className="hover:bg-[#1c1c1c] transition-colors cursor-pointer">
                                        <td className="p-4 text-[#8d8d8d] font-mono text-xs">{m.date}</td>
                                        <td className="p-4 text-white font-medium">{getOpponent(m)}</td>
                                        <td className="p-4 font-bold">
                                            <span className="text-white">{m.scoreTeam1}</span>
                                            <span className="text-[#525252] mx-1">:</span>
                                            <span className="text-white">{m.scoreTeam2}</span>
                                        </td>
                                        <td className="p-4">
                                            <span className={`text-xs font-black px-2 py-1 ${outcome === 'W' ? 'bg-emerald-500/20 text-emerald-400' : 'bg-red-500/20 text-red-400'}`}>
                                                {outcome}
                                            </span>
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                )}
            </div>

            {/* Court Position Heatmap */}
            <div className="bg-[#161616] border border-[#393939] p-6">
                <h4 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest mb-4">Court Position Heatmap</h4>
                <div className="relative h-40 border border-[#393939] overflow-hidden">
                    <div className="absolute inset-0">
                        <div className="absolute rounded-full blur-3xl opacity-60"
                            style={{ background: player.avatarColor, width: '120px', height: '100px', left: player.position === 'Left' ? '15%' : '55%', top: '20%' }} />
                        <div className="absolute rounded-full blur-2xl opacity-30"
                            style={{ background: player.avatarColor, width: '90px', height: '70px', left: player.position === 'Left' ? '25%' : '45%', top: '50%' }} />
                    </div>
                    <svg viewBox="0 0 400 160" className="absolute inset-0 w-full h-full opacity-20">
                        <rect x="10" y="10" width="380" height="140" fill="none" stroke="white" strokeWidth="2" />
                        <line x1="200" y1="10" x2="200" y2="150" stroke="white" strokeWidth="1" />
                        <line x1="80" y1="10" x2="80" y2="150" stroke="white" strokeWidth="1" />
                        <line x1="320" y1="10" x2="320" y2="150" stroke="white" strokeWidth="1" />
                        <line x1="10" y1="75" x2="390" y2="75" stroke="white" strokeWidth="1.5" />
                    </svg>
                    <div className="absolute bottom-2 left-2 text-[10px] text-[#525252] font-mono">LIVE DATA AFTER CALIBRATION</div>
                </div>
            </div>
        </div>
    );
}
