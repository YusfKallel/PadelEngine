import React, { useState, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { Plus, Search, ChevronRight, Trash2, X, Check, Sliders, Camera, RefreshCw, User } from 'lucide-react';
import { useAppData } from '../../context/AppDataContext';
import type { PlayerProfile } from '../../context/AppDataContext';
import * as api from '../../api/padelApi';

const CV_SERVER = 'http://localhost:8000';


const AVATAR_COLORS = ['#0f62fe', '#24a148', '#da1e28', '#8a3ffc', '#f1620e', '#009d9a', '#ee5396', '#f1c21b'];

const SkillBar = ({ value }: { value: number }) => (
    <div className="flex items-center gap-2">
        <div className="flex-1 h-1.5 bg-[#393939] relative">
            <div className="h-full bg-[#0f62fe] transition-all" style={{ width: `${(value / 10) * 100}%` }} />
        </div>
        <span className="text-xs font-bold text-white w-6 text-right">{value}</span>
    </div>
);

const WinRing = ({ wins, total, color }: { wins: number; total: number; color: string }) => {
    const pct = total > 0 ? (wins / total) * 100 : 0;
    const r = 18; const circ = 2 * Math.PI * r;
    return (
        <div className="relative w-12 h-12">
            <svg viewBox="0 0 44 44" className="w-full h-full -rotate-90">
                <circle cx="22" cy="22" r={r} fill="none" stroke="#393939" strokeWidth="4" />
                <circle cx="22" cy="22" r={r} fill="none" stroke={color} strokeWidth="4"
                    strokeDasharray={`${(pct / 100) * circ} ${circ}`} strokeLinecap="round" />
            </svg>
            <div className="absolute inset-0 flex items-center justify-center text-[9px] font-bold text-white">
                {pct.toFixed(0)}%
            </div>
        </div>
    );
};

const defaultDraft: Omit<PlayerProfile, 'id'> = {
    name: '', position: 'Left', dominantHand: 'Right', skillLevel: 5.0, avatarColor: '#0f62fe',
    bio: '', nationality: '',
    matchesPlayed: 0, wins: 0, totalShots: 0, groundstrokes: 0, lobs: 0, smashes: 0,
    maxSpeed: 0, avgDistance: 0, joinedDate: new Date().toISOString().slice(0, 10),
};

export default function PlayersPage() {
    const navigate = useNavigate();
    const { players, playersLoading, addPlayer, deletePlayer, refreshPlayers } = useAppData();
    const [search, setSearch] = useState('');
    const [panelOpen, setPanelOpen] = useState(false);
    const [draft, setDraft] = useState<Omit<PlayerProfile, 'id'>>(defaultDraft);
    const [photoFile, setPhotoFile] = useState<File | null>(null);
    const [photoPreview, setPhotoPreview] = useState<string | null>(null);
    const [adding, setAdding] = useState(false);
    const [deletingId, setDeletingId] = useState<string | null>(null);
    const [addError, setAddError] = useState<string | null>(null);
    const [deleteError, setDeleteError] = useState<string | null>(null);
    const [dragOver, setDragOver] = useState(false);
    const photoInputRef = useRef<HTMLInputElement>(null);

    const filtered = players.filter(p => p.name.toLowerCase().includes(search.toLowerCase()));

    const handlePhotoChange = (file: File) => {
        setPhotoFile(file);
        const reader = new FileReader();
        reader.onload = e => setPhotoPreview(e.target?.result as string);
        reader.readAsDataURL(file);
    };

    const handleAdd = async () => {
        if (!draft.name.trim()) return;
        setAdding(true);
        setAddError(null);
        try {
            const created = await addPlayer(draft);
            // Upload photo if selected
            if (photoFile && created.id) {
                try {
                    const photoUrl = await api.uploadPlayerPhoto(created.id, photoFile);
                    // BUG-11 FIX: apply the returned URL immediately to the player
                    if (photoUrl) {
                        await refreshPlayers();
                    }
                } catch (photoErr: any) {
                    setAddError(`Player registered, but photo upload failed: ${photoErr.message}`);
                }
            }
            setDraft(defaultDraft);
            setPhotoFile(null);
            setPhotoPreview(null);
            if (!addError) setPanelOpen(false);
        } catch (e: any) {
            setAddError(e.message || 'Failed to register player. Please try again.');
        } finally {
            setAdding(false);
        }
    };

    const handleDelete = async (id: string) => {
        setDeletingId(id);
        setDeleteError(null);
        try {
            await deletePlayer(id);
        } catch (e: any) {
            setDeleteError(`Delete failed: ${e.message}`);
        } finally {
            setDeletingId(null);
        }
    };

    if (playersLoading) {
        return (
            <div className="flex items-center justify-center py-24 text-[#8d8d8d] gap-3">
                <RefreshCw className="w-5 h-5 animate-spin" /> Loading players…
            </div>
        );
    }

    return (
        <div className="space-y-7 animate-fade-in">
            {/* Header */}
            <div className="flex justify-between items-end">
                <div>
                    <h2 className="text-2xl font-semibold tracking-tight text-[#f4f4f4]">Player Management</h2>
                    <p className="text-sm text-[#8d8d8d] mt-1">{players.length} registered athletes</p>
                </div>
                <button
                    onClick={() => setPanelOpen(true)}
                    className="bg-[#0f62fe] hover:bg-[#0353e9] text-white px-4 py-2 flex items-center gap-2 text-sm font-semibold transition-colors"
                >
                    <Plus className="w-4 h-4" /> Add Player
                </button>
            </div>

            {/* Search */}
            <div className="relative">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#8d8d8d]" />
                <input
                    value={search} onChange={e => setSearch(e.target.value)}
                    placeholder="Search athletes…"
                    className="w-full bg-[#161616] border border-[#393939] focus:border-[#0f62fe] text-white p-3 pl-10 outline-none text-sm transition-colors"
                />
            </div>

            {/* Cards Grid */}
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                {filtered.map(p => {
                    const photoSrc = p.photoUrl ? `${CV_SERVER}${p.photoUrl}` : null;
                    return (
                        <div key={p.id} className="bg-[#1c1c1c] border border-[#393939] hover:border-[#525252] transition-all group relative overflow-hidden">
                            <div className="h-1 w-full" style={{ background: p.avatarColor }} />
                            <div className="p-5">
                                <div className="flex items-center gap-4 mb-4">
                                    {/* Avatar / Photo */}
                                    <div className="w-12 h-12 flex-shrink-0 overflow-hidden">
                                        {photoSrc ? (
                                            <img src={photoSrc} alt={p.name} className="w-full h-full object-cover" />
                                        ) : (
                                            <div className="w-full h-full flex items-center justify-center text-lg font-bold text-white"
                                                style={{ background: p.avatarColor }}>
                                                {p.name.charAt(0)}
                                            </div>
                                        )}
                                    </div>
                                    <div className="flex-1 min-w-0">
                                        <div className="font-semibold text-white truncate">{p.name}</div>
                                        <div className="text-xs text-[#8d8d8d]">{p.position} · {p.dominantHand}-handed{p.nationality ? ` · ${p.nationality}` : ''}</div>
                                    </div>
                                    <WinRing wins={p.wins} total={p.matchesPlayed} color={p.avatarColor} />
                                </div>

                                <div className="space-y-1.5 mb-4">
                                    <div className="text-[10px] text-[#8d8d8d] uppercase tracking-wider">Skill Level (NTRP)</div>
                                    <SkillBar value={p.skillLevel} />
                                </div>

                                <div className="grid grid-cols-3 gap-2 text-center mb-4">
                                    {[
                                        { label: 'Matches', value: p.matchesPlayed },
                                        { label: 'Shots', value: p.totalShots },
                                        { label: 'Max km/h', value: Math.round(p.maxSpeed * 3.6) },
                                    ].map(s => (
                                        <div key={s.label} className="bg-[#161616] border border-[#393939] py-2">
                                            <div className="text-sm font-bold text-white">{s.value}</div>
                                            <div className="text-[9px] text-[#8d8d8d] uppercase tracking-wider mt-0.5">{s.label}</div>
                                        </div>
                                    ))}
                                </div>

                                <div className="flex gap-2">
                                    <button
                                        onClick={() => navigate(`/players/${p.id}`)}
                                        className="flex-1 flex items-center justify-center gap-1.5 bg-[#0f62fe]/10 border border-[#0f62fe]/30 hover:bg-[#0f62fe]/20 text-[#4589ff] py-2 text-xs font-semibold transition-colors"
                                    >
                                        View Profile <ChevronRight className="w-3 h-3" />
                                    </button>
                                    <button
                                        onClick={() => handleDelete(p.id)}
                                        disabled={deletingId === p.id}
                                        className="w-9 flex items-center justify-center border border-[#393939] hover:border-red-500/40 hover:bg-red-500/10 text-[#525252] hover:text-red-400 transition-all"
                                    >
                                        {deletingId === p.id ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                                    </button>
                                </div>
                            </div>
                        </div>
                    );
                })}

                {filtered.length === 0 && !playersLoading && (
                    <div className="col-span-3 py-16 text-center text-[#525252] text-sm">
                        {search ? `No players matching "${search}".` : 'No players yet. Add your first athlete.'}
                    </div>
                )}
            </div>

            {/* Add Player Slide Panel */}
            {panelOpen && (
                <div className="fixed inset-0 z-50 flex">
                    <div className="flex-1 bg-black/60 backdrop-blur-sm" onClick={() => setPanelOpen(false)} />
                    <div className="w-full max-w-md bg-[#161616] border-l border-[#393939] h-full overflow-y-auto p-6 space-y-5">
                        <div className="flex justify-between items-center">
                            <h3 className="font-semibold text-white text-lg">Add New Player</h3>
                            <button onClick={() => setPanelOpen(false)} className="text-[#8d8d8d] hover:text-white"><X className="w-5 h-5" /></button>
                        </div>

                        {/* Photo upload zone */}
                        <div className="space-y-2">
                            <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">Profile Photo</label>
                            <div
                                onDragOver={e => { e.preventDefault(); setDragOver(true); }}
                                onDragLeave={() => setDragOver(false)}
                                onDrop={e => { e.preventDefault(); setDragOver(false); const f = e.dataTransfer.files[0]; if (f) handlePhotoChange(f); }}
                                onClick={() => photoInputRef.current?.click()}
                                className={`relative border-2 border-dashed rounded-none flex flex-col items-center justify-center cursor-pointer transition-all h-32 ${dragOver ? 'border-[#0f62fe] bg-[#0f62fe]/10' : 'border-[#393939] hover:border-[#525252]'}`}
                            >
                                {photoPreview ? (
                                    <>
                                        <img src={photoPreview} alt="Preview" className="absolute inset-0 w-full h-full object-cover" />
                                        <div className="absolute inset-0 bg-black/50 flex items-center justify-center opacity-0 hover:opacity-100 transition-opacity">
                                            <Camera className="w-6 h-6 text-white" />
                                            <span className="text-white text-xs ml-2">Change photo</span>
                                        </div>
                                    </>
                                ) : (
                                    <>
                                        <Camera className="w-8 h-8 text-[#525252] mb-2" />
                                        <span className="text-xs text-[#525252]">Drop photo here or click to browse</span>
                                    </>
                                )}
                                <input ref={photoInputRef} type="file" accept="image/*" className="hidden"
                                    onChange={e => { const f = e.target.files?.[0]; if (f) handlePhotoChange(f); }} />
                            </div>
                        </div>

                        {/* Avatar Color (if no photo) */}
                        {!photoPreview && (
                            <div className="space-y-2">
                                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">Avatar Colour</label>
                                <div className="flex gap-2 flex-wrap">
                                    {AVATAR_COLORS.map(c => (
                                        <button key={c} onClick={() => setDraft(d => ({ ...d, avatarColor: c }))}
                                            className="w-8 h-8 flex items-center justify-center transition-transform hover:scale-110"
                                            style={{ background: c }}>
                                            {draft.avatarColor === c && <Check className="w-4 h-4 text-white" />}
                                        </button>
                                    ))}
                                </div>
                            </div>
                        )}

                        {/* Fields */}
                        <div className="space-y-3">
                            {[
                                { label: 'Full Name *', key: 'name', placeholder: 'John Doe' },
                                { label: 'Nationality', key: 'nationality', placeholder: 'Spain, France…' },
                            ].map(f => (
                                <div key={f.key} className="space-y-1">
                                    <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">{f.label}</label>
                                    <input
                                        value={(draft as any)[f.key] as string}
                                        onChange={e => setDraft(d => ({ ...d, [f.key]: e.target.value }))}
                                        placeholder={f.placeholder}
                                        className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white p-3 outline-none text-sm transition-colors"
                                    />
                                </div>
                            ))}

                            <div className="space-y-1">
                                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">Bio</label>
                                <textarea
                                    value={draft.bio || ''}
                                    onChange={e => setDraft(d => ({ ...d, bio: e.target.value }))}
                                    placeholder="Short bio or notes about this player…"
                                    rows={2}
                                    className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white p-3 outline-none text-sm transition-colors resize-none"
                                />
                            </div>
                        </div>

                        <div className="grid grid-cols-2 gap-4">
                            <div className="space-y-1">
                                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">Position</label>
                                <select value={draft.position} onChange={e => setDraft(d => ({ ...d, position: e.target.value as any }))}
                                    className="w-full bg-[#262626] border border-[#393939] text-white p-3 outline-none text-sm">
                                    <option>Left</option><option>Right</option>
                                </select>
                            </div>
                            <div className="space-y-1">
                                <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider">Dominant Hand</label>
                                <select value={draft.dominantHand} onChange={e => setDraft(d => ({ ...d, dominantHand: e.target.value as any }))}
                                    className="w-full bg-[#262626] border border-[#393939] text-white p-3 outline-none text-sm">
                                    <option>Right</option><option>Left</option>
                                </select>
                            </div>
                        </div>

                        <div className="space-y-2">
                            <label className="text-xs font-semibold text-[#8d8d8d] uppercase tracking-wider flex items-center gap-1">
                                <Sliders className="w-3 h-3" /> Skill Level — {draft.skillLevel.toFixed(1)}
                            </label>
                            <input type="range" min="1" max="10" step="0.1" value={draft.skillLevel}
                                onChange={e => setDraft(d => ({ ...d, skillLevel: parseFloat(e.target.value) }))}
                                className="w-full accent-[#0f62fe]" />
                            <div className="flex justify-between text-[10px] text-[#8d8d8d]"><span>Beginner (1)</span><span>Elite (10)</span></div>
                        </div>

                        {/* Error display */}
                        {addError && (
                            <div className="flex items-start gap-2 bg-red-500/10 border border-red-500/30 p-3 text-red-400 text-xs">
                                <span className="flex-shrink-0 mt-0.5">⚠</span>
                                <span>{addError}</span>
                            </div>
                        )}

                        <button
                            onClick={handleAdd}
                            disabled={!draft.name.trim() || adding}
                            className="w-full bg-[#0f62fe] hover:bg-[#0353e9] disabled:bg-[#393939] disabled:text-[#8d8d8d] disabled:cursor-not-allowed text-white py-3 font-semibold transition-colors flex items-center justify-center gap-2"
                        >
                            {adding ? <><RefreshCw className="w-4 h-4 animate-spin" /> Registering…</> : <><Plus className="w-4 h-4" /> Register Player</>}
                        </button>

                        {deleteError && (
                            <div className="text-red-400 text-xs mt-2 bg-red-500/10 border border-red-500/30 p-2">{deleteError}</div>
                        )}
                    </div>
                </div>
            )}
        </div>
    );
}
