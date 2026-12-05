import React, { useState, useEffect, useRef } from 'react';
import {
    Building2, Trophy, Users, Activity, Wifi, WifiOff, Wrench,
    CheckCircle2, Edit3, Save, X, Plus, Trash2, Target,
    Download, Upload, RefreshCw, ChevronRight, BookOpen, Phone, Mail, Globe
} from 'lucide-react';
import { useAppData } from '../../context/AppDataContext';
import * as api from '../../api/padelApi';

const CV_SERVER = 'http://localhost:8000';


// ── Sub-components ─────────────────────────────────────────────────────────────

const TierBadge = ({ tier }: { tier: string }) => {
    const colors: Record<string, string> = {
        Pro: 'bg-amber-500/20 text-amber-400 border-amber-500/40',
        Club: 'bg-blue-500/20 text-blue-400 border-blue-500/40',
        Academy: 'bg-purple-500/20 text-purple-400 border-purple-500/40',
    };
    return (
        <span className={`text-[10px] font-bold tracking-widest uppercase px-3 py-1 border ${colors[tier] || colors.Club}`}>
            {tier} TIER
        </span>
    );
};

const StatusDot = ({ status }: { status: string }) => {
    if (status === 'Available') return <CheckCircle2 className="w-4 h-4 text-emerald-400" />;
    if (status === 'In Use') return <Wifi className="w-4 h-4 text-blue-400" />;
    return <Wrench className="w-4 h-4 text-amber-400" />;
};

const statusColor: Record<string, string> = {
    Available: 'border-emerald-500/30 bg-emerald-500/5',
    'In Use': 'border-blue-500/30 bg-blue-500/5',
    Maintenance: 'border-amber-500/30 bg-amber-500/5',
};

const statusText: Record<string, string> = {
    Available: 'text-emerald-400',
    'In Use': 'text-blue-400',
    Maintenance: 'text-amber-400',
};

// ── Field ─────────────────────────────────────────────────────────────────────

const Field = ({ label, children }: { label: string; children: React.ReactNode }) => (
    <div className="space-y-1">
        <label className="text-[10px] font-semibold text-[#8d8d8d] uppercase tracking-wider">{label}</label>
        {children}
    </div>
);

const Input = ({ value, onChange, placeholder = '' }: { value: string | number; onChange: (v: string) => void; placeholder?: string }) => (
    <input
        value={value}
        onChange={e => onChange(e.target.value)}
        placeholder={placeholder}
        className="w-full bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white px-3 py-2 text-sm outline-none transition-colors"
    />
);

const Select = ({ value, onChange, options }: { value: string; onChange: (v: string) => void; options: string[] }) => (
    <select
        value={value}
        onChange={e => onChange(e.target.value)}
        className="w-full bg-[#262626] border border-[#393939] text-white px-3 py-2 text-sm outline-none"
    >
        {options.map(o => <option key={o}>{o}</option>)}
    </select>
);

// ── Court Modal ───────────────────────────────────────────────────────────────

interface CourtDraft {
    number: number;
    surface: string;
    type: string;
    status: string;
}

const defaultCourtDraft: CourtDraft = { number: 1, surface: 'Crystal', type: 'Indoor', status: 'Available' };

const CourtModal = ({ court, onClose, onSaved, nextNumber, clubId }: {
    court?: any;
    onClose: () => void;
    onSaved: () => void;
    nextNumber: number;
    clubId: string;
}) => {
    const [draft, setDraft] = useState<CourtDraft>(
        court ? { number: court.number, surface: court.surface, type: court.type, status: court.status }
            : { ...defaultCourtDraft, number: nextNumber }
    );
    const [saving, setSaving] = useState(false);

    const [saveError, setSaveError] = React.useState<string | null>(null);

    const handleSave = async () => {
        setSaving(true);
        setSaveError(null);
        try {
            if (court) {
                // BUG-13 already fixed in padelApi — updateCourt uses /courts/:id
                await api.updateCourt(court.id, draft);
            } else {
                // BUG-13 FIX: addCourt needs clubId — read from context via prop
                await api.addCourt(clubId, draft);
            }
            onSaved();
        } catch (e: any) {
            // BUG-22 FIX: show error instead of silently swallowing it
            setSaveError(e.message || 'Failed to save court. Please try again.');
        } finally {
            setSaving(false);
        }
    };

    return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70">
            <div className="bg-[#1c1c1c] border border-[#525252] w-full max-w-sm p-6 space-y-4">
                <div className="flex justify-between items-center">
                    <h3 className="text-sm font-bold text-white uppercase tracking-widest">{court ? 'Edit Court' : 'Add Court'}</h3>
                    <button onClick={onClose} className="text-[#8d8d8d] hover:text-white"><X className="w-4 h-4" /></button>
                </div>
                <Field label="Court Number">
                    <Input value={draft.number} onChange={v => setDraft(d => ({ ...d, number: parseInt(v) || 1 }))} />
                </Field>
                <Field label="Surface">
                    <Select value={draft.surface} onChange={v => setDraft(d => ({ ...d, surface: v }))}
                        options={['Crystal', 'Artificial Grass', 'Sand']} />
                </Field>
                <Field label="Type">
                    <Select value={draft.type} onChange={v => setDraft(d => ({ ...d, type: v }))}
                        options={['Indoor', 'Outdoor']} />
                </Field>
                <Field label="Status">
                    <Select value={draft.status} onChange={v => setDraft(d => ({ ...d, status: v }))}
                        options={['Available', 'In Use', 'Maintenance']} />
                </Field>
                {saveError && (
                    <div className="text-red-400 text-xs bg-red-500/10 border border-red-500/30 p-2 flex items-center gap-2">
                        <span>⚠</span>{saveError}
                    </div>
                )}
                <button
                    onClick={handleSave}
                    disabled={saving}
                    className="w-full bg-[#0f62fe] hover:bg-[#0353e9] disabled:opacity-50 text-white py-2.5 text-sm font-bold transition-colors"
                >
                    {saving ? 'Saving…' : court ? 'Update Court' : 'Add Court'}
                </button>
            </div>
        </div>
    );
};

// ── Main Component ────────────────────────────────────────────────────────────

export default function ClubManagement() {
    const { club, clubLoading, setClub, refreshClub, matches } = useAppData();

    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState<any | null>(null);
    const [saving, setSaving] = useState(false);

    const [courtModal, setCourtModal] = useState<{ open: boolean; court?: any }>({ open: false });
    const [deletingCourt, setDeletingCourt] = useState<string | null>(null);

    // Calibrations
    const [calibrations, setCalibrations] = useState<any[]>([]);
    const [calibLoading, setCalibLoading] = useState(true);
    const [savingCalib, setSavingCalib] = useState(false);
    const [calibName, setCalibName] = useState('');
    const [calibCourtId, setCalibCourtId] = useState('');

    useEffect(() => {
        if (club && !draft) setDraft({ ...club });
    }, [club]);

    useEffect(() => {
        api.getCalibrations()
            .then(setCalibrations)
            .catch(() => { })
            .finally(() => setCalibLoading(false));
    }, []);

    // Stats derived from real data
    const matchesThisMonth = matches.filter(m => {
        const d = new Date(m.date);
        const now = new Date();
        return d.getMonth() === now.getMonth() && d.getFullYear() === now.getFullYear();
    }).length;

    const avgDuration = matches.length > 0
        ? Math.round(matches.reduce((s, m) => s + (m.duration || 0), 0) / matches.length)
        : 0;

    const handleSaveClub = async () => {
        if (!draft) return;
        setSaving(true);
        try {
            await setClub(draft);
            setEditing(false);
        } catch (e) { console.error(e); }
        finally { setSaving(false); }
    };

    const handleDeleteCourt = async (courtId: string) => {
        setDeletingCourt(courtId);
        try {
            await api.deleteCourt(courtId);
            await refreshClub();
        } catch (e) { console.error(e); }
        finally { setDeletingCourt(null); }
    };

    const handleLoadCalibration = async (id: string, name: string) => {
        try {
            await api.loadCalibration(id);
            alert(`✅ Calibration "${name}" loaded into the active CV pipeline.`);
        } catch (e: any) {
            alert(`❌ Failed to load: ${e.message}`);
        }
    };

    const handleSaveCalibration = async () => {
        if (!calibName.trim()) return alert('Enter a calibration name.');
        setSavingCalib(true);
        try {
            // BUG-21 FIX: use authenticated api.saveCalibration instead of raw fetch
            const entry = await api.saveCalibration(calibName, calibCourtId || null, []);
            setCalibrations(prev => [entry, ...prev]);
            setCalibName('');
            setCalibCourtId('');
        } catch (e: any) {
            alert(`Failed to save calibration: ${e.message}`);
        } finally {
            setSavingCalib(false);
        }
    };

    const handleDeleteCalibration = async (id: string) => {
        try {
            await api.deleteCalibration(id);
            setCalibrations(prev => prev.filter(c => c.id !== id));
        } catch { }
    };

    if (clubLoading || !draft) {
        return (
            <div className="flex items-center justify-center py-24 text-[#8d8d8d] gap-3">
                <RefreshCw className="w-5 h-5 animate-spin" /> Loading club data…
            </div>
        );
    }

    const activeCourts = (club?.courts || []).filter(c => c.status === 'Available').length;

    return (
        <div className="space-y-8 animate-fade-in">

            {/* Header */}
            <div className="flex items-center justify-between">
                <div>
                    <h2 className="text-2xl font-semibold tracking-tight text-[#f4f4f4]">Club Management</h2>
                    <p className="text-sm text-[#8d8d8d] mt-1">Manage your club identity, courts, and calibration library.</p>
                </div>
                <div className="flex gap-2">
                    {editing && (
                        <button onClick={() => { setEditing(false); setDraft({ ...club }); }}
                            className="flex items-center gap-1.5 px-4 py-2 text-sm border border-[#393939] text-[#8d8d8d] hover:text-white transition-colors">
                            <X className="w-4 h-4" /> Cancel
                        </button>
                    )}
                    <button
                        onClick={() => editing ? handleSaveClub() : setEditing(true)}
                        disabled={saving}
                        className={`flex items-center gap-2 px-4 py-2 text-sm font-semibold transition-all disabled:opacity-50 ${editing ? 'bg-emerald-600 hover:bg-emerald-500' : 'bg-[#0f62fe] hover:bg-[#0353e9]'} text-white`}
                    >
                        {editing
                            ? <><Save className="w-4 h-4" />{saving ? 'Saving…' : 'Save Changes'}</>
                            : <><Edit3 className="w-4 h-4" /> Edit Club</>}
                    </button>
                </div>
            </div>

            {/* ── Club Identity Card ── */}
            <div className="bg-gradient-to-br from-[#1a1a2e] to-[#16213e] border border-[#393939] p-8 relative overflow-hidden">
                <div className="absolute top-0 right-0 w-64 h-64 bg-[#0f62fe]/5 rounded-full -translate-y-1/2 translate-x-1/2 pointer-events-none" />

                <div className="flex flex-col md:flex-row items-start md:items-center gap-6">
                    {/* Club logo placeholder */}
                    <div className="w-20 h-20 bg-[#0f62fe] flex items-center justify-center text-3xl font-bold text-white flex-shrink-0">
                        {draft.name?.charAt(0) || 'C'}
                    </div>
                    <div className="flex-1 space-y-3">
                        {editing ? (
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                                <Field label="Club Name">
                                    <Input value={draft.name} onChange={v => setDraft((d: any) => ({ ...d, name: v }))} />
                                </Field>
                                <Field label="Tier">
                                    <Select value={draft.tier} onChange={v => setDraft((d: any) => ({ ...d, tier: v }))}
                                        options={['Pro', 'Club', 'Academy']} />
                                </Field>
                                <Field label="City">
                                    <Input value={draft.city} onChange={v => setDraft((d: any) => ({ ...d, city: v }))} />
                                </Field>
                                <Field label="Country">
                                    <Input value={draft.country} onChange={v => setDraft((d: any) => ({ ...d, country: v }))} />
                                </Field>
                                <Field label="Established">
                                    <Input value={draft.established} onChange={v => setDraft((d: any) => ({ ...d, established: parseInt(v) || 2020 }))} />
                                </Field>
                                <Field label="Member Count">
                                    <Input value={draft.memberCount} onChange={v => setDraft((d: any) => ({ ...d, memberCount: parseInt(v) || 0 }))} />
                                </Field>
                                <Field label="Phone">
                                    <Input value={draft.phone || ''} onChange={v => setDraft((d: any) => ({ ...d, phone: v }))} placeholder="+33 1 23 45 67 89" />
                                </Field>
                                <Field label="Email">
                                    <Input value={draft.email || ''} onChange={v => setDraft((d: any) => ({ ...d, email: v }))} placeholder="contact@club.com" />
                                </Field>
                            </div>
                        ) : (
                            <>
                                <div className="flex flex-wrap gap-3 items-center">
                                    <h3 className="text-2xl font-bold text-white">{club?.name}</h3>
                                    <TierBadge tier={club?.tier || 'Club'} />
                                </div>
                                <div className="flex flex-wrap gap-4 text-sm text-[#8d8d8d]">
                                    <span className="flex items-center gap-1.5"><Globe className="w-3.5 h-3.5" />{club?.city}, {club?.country} · Est. {club?.established}</span>
                                    {club?.phone && <span className="flex items-center gap-1.5"><Phone className="w-3.5 h-3.5" />{club?.phone}</span>}
                                    {club?.email && <span className="flex items-center gap-1.5"><Mail className="w-3.5 h-3.5" />{club?.email}</span>}
                                </div>
                            </>
                        )}
                    </div>
                </div>

                {/* Stats ribbon */}
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mt-8 pt-6 border-t border-[#393939]">
                    {[
                        { icon: <Activity className="w-5 h-5 text-[#0f62fe]" />, label: 'Matches This Month', value: matchesThisMonth },
                        { icon: <Users className="w-5 h-5 text-emerald-400" />, label: 'Active Members', value: club?.memberCount || 0 },
                        { icon: <Building2 className="w-5 h-5 text-amber-400" />, label: 'Courts Available', value: activeCourts },
                        { icon: <Trophy className="w-5 h-5 text-purple-400" />, label: 'Avg Session (min)', value: avgDuration || '—' },
                    ].map(s => (
                        <div key={s.label} className="bg-[#161616] border border-[#393939] p-4">
                            <div className="flex items-center gap-2 mb-2">{s.icon}</div>
                            <div className="text-2xl font-bold text-white">{s.value}</div>
                            <div className="text-xs text-[#8d8d8d] mt-1 uppercase tracking-wider">{s.label}</div>
                        </div>
                    ))}
                </div>
            </div>

            {/* ── Court Setup ── */}
            <div className="bg-[#161616] border border-[#393939]">
                <div className="flex items-center justify-between p-5 border-b border-[#393939]">
                    <h3 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest flex items-center gap-2">
                        <Building2 className="w-4 h-4" /> Court Setup — {activeCourts} Available
                    </h3>
                    <button
                        onClick={() => setCourtModal({ open: true })}
                        className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-bold bg-[#0f62fe] hover:bg-[#0353e9] text-white transition-colors"
                    >
                        <Plus className="w-3.5 h-3.5" /> Add Court
                    </button>
                </div>

                <div className="p-5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    {(club?.courts || []).map(court => (
                        <div key={court.id} className={`border p-5 transition-all hover:scale-[1.01] relative group ${statusColor[court.status]}`}>
                            <div className="flex justify-between items-start mb-4">
                                <div>
                                    <div className="text-[10px] text-[#8d8d8d] uppercase tracking-wider">Court</div>
                                    <div className="text-3xl font-bold text-white">#{court.number}</div>
                                </div>
                                <StatusDot status={court.status} />
                            </div>
                            <div className="space-y-1 mb-4">
                                <div className="text-xs text-[#c6c6c6] font-medium">{court.surface}</div>
                                <div className="text-xs text-[#8d8d8d]">{court.type}</div>
                                <div className={`text-xs font-bold uppercase tracking-wide mt-2 ${statusText[court.status]}`}>{court.status}</div>
                                {court.calibrationId && (
                                    <div className="text-[9px] text-purple-400 font-mono mt-1 flex items-center gap-1">
                                        <Target className="w-2.5 h-2.5" /> Calibration linked
                                    </div>
                                )}
                            </div>
                            {/* Actions */}
                            <div className="flex gap-1.5">
                                <button
                                    onClick={() => setCourtModal({ open: true, court })}
                                    className="flex-1 text-[10px] font-bold py-1.5 border border-[#525252] text-[#8d8d8d] hover:text-white hover:border-[#0f62fe] transition-colors flex items-center justify-center gap-1"
                                >
                                    <Edit3 className="w-3 h-3" /> Edit
                                </button>
                                <button
                                    onClick={() => handleDeleteCourt(court.id)}
                                    disabled={deletingCourt === court.id}
                                    className="w-8 text-[10px] border border-[#393939] hover:border-red-500/50 hover:bg-red-500/10 text-[#525252] hover:text-red-400 transition-all flex items-center justify-center"
                                >
                                    {deletingCourt === court.id ? <RefreshCw className="w-3 h-3 animate-spin" /> : <Trash2 className="w-3 h-3" />}
                                </button>
                            </div>
                        </div>
                    ))}

                    {(club?.courts || []).length === 0 && (
                        <div className="col-span-4 py-12 text-center text-[#525252] text-sm">
                            No courts yet. Click "Add Court" to get started.
                        </div>
                    )}
                </div>
            </div>

            {/* ── Calibration Library ── */}
            <div className="bg-[#161616] border border-[#393939]">
                <div className="p-5 border-b border-[#393939]">
                    <h3 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest flex items-center gap-2">
                        <BookOpen className="w-4 h-4" /> Calibration Library
                    </h3>
                    <p className="text-xs text-[#525252] mt-1">Save homography matrices from live sessions and load them instantly for any court.</p>
                </div>

                {/* Save new calibration */}
                <div className="p-5 border-b border-[#393939] flex flex-col sm:flex-row gap-3">
                    <input
                        value={calibName}
                        onChange={e => setCalibName(e.target.value)}
                        placeholder="Calibration name (e.g. Court 1 – Morning Setup)"
                        className="flex-1 bg-[#262626] border border-[#393939] focus:border-[#0f62fe] text-white px-3 py-2 text-sm outline-none transition-colors"
                    />
                    <select
                        value={calibCourtId}
                        onChange={e => setCalibCourtId(e.target.value)}
                        className="bg-[#262626] border border-[#393939] text-white px-3 py-2 text-sm outline-none"
                    >
                        <option value="">Link to court (optional)</option>
                        {(club?.courts || []).map(c => (
                            <option key={c.id} value={c.id}>Court #{c.number}</option>
                        ))}
                    </select>
                    <button
                        onClick={handleSaveCalibration}
                        disabled={savingCalib || !calibName.trim()}
                        className="flex items-center gap-1.5 px-4 py-2 text-sm font-bold bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white transition-colors whitespace-nowrap"
                    >
                        <Upload className="w-4 h-4" /> {savingCalib ? 'Saving…' : 'Save Current'}
                    </button>
                </div>

                {/* List */}
                {calibLoading ? (
                    <div className="p-8 text-center text-[#525252] text-sm flex items-center justify-center gap-2">
                        <RefreshCw className="w-4 h-4 animate-spin" /> Loading calibrations…
                    </div>
                ) : calibrations.length === 0 ? (
                    <div className="p-8 text-center text-[#525252] text-sm">
                        No saved calibrations yet. After completing a court calibration in Live Analysis, save it here.
                    </div>
                ) : (
                    <table className="w-full text-sm">
                        <thead className="bg-[#1c1c1c]">
                            <tr>
                                {['Name', 'Linked Court', 'Saved', 'Actions'].map(h => (
                                    <th key={h} className="p-4 text-left text-[10px] font-semibold text-[#8d8d8d] uppercase tracking-wider">{h}</th>
                                ))}
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-[#393939]">
                            {calibrations.map(c => {
                                const linkedCourt = (club?.courts || []).find(ct => ct.id === c.courtId);
                                const savedDate = c.savedAt ? new Date(c.savedAt).toLocaleDateString() : '—';
                                return (
                                    <tr key={c.id} className="hover:bg-[#1c1c1c] transition-colors">
                                        <td className="p-4 text-white font-medium">{c.name}</td>
                                        <td className="p-4 text-[#8d8d8d]">
                                            {linkedCourt ? `Court #${linkedCourt.number} (${linkedCourt.surface})` : <span className="text-[#525252] italic">None</span>}
                                        </td>
                                        <td className="p-4 text-[#8d8d8d] font-mono text-xs">{savedDate}</td>
                                        <td className="p-4 flex gap-2">
                                            <button
                                                onClick={() => handleLoadCalibration(c.id, c.name)}
                                                className="flex items-center gap-1.5 px-3 py-1.5 text-xs font-bold border border-[#0f62fe]/40 text-[#4589ff] hover:bg-[#0f62fe]/10 transition-colors"
                                            >
                                                <Download className="w-3 h-3" /> Load
                                            </button>
                                            {/* Link to court */}
                                            {!c.courtId && (club?.courts?.length || 0) > 0 && (
                                                <select
                                                    onChange={async e => {
                                                        if (!e.target.value) return;
                                                        try {
                                                            await api.updateCourt(e.target.value, { calibrationId: c.id });
                                                            await refreshClub();
                                                            setCalibrations(prev => prev.map(x => x.id === c.id ? { ...x, courtId: e.target.value } : x));
                                                        } catch { }
                                                    }}
                                                    defaultValue=""
                                                    className="px-2 py-1.5 text-xs bg-[#262626] border border-[#393939] text-[#8d8d8d] outline-none"
                                                >
                                                    <option value="">Link to court…</option>
                                                    {(club?.courts || []).map(ct => (
                                                        <option key={ct.id} value={ct.id}>Court #{ct.number}</option>
                                                    ))}
                                                </select>
                                            )}
                                            <button
                                                onClick={() => handleDeleteCalibration(c.id)}
                                                className="w-8 flex items-center justify-center border border-[#393939] hover:border-red-500/40 hover:bg-red-500/10 text-[#525252] hover:text-red-400 transition-all"
                                            >
                                                <Trash2 className="w-3 h-3" />
                                            </button>
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                )}
            </div>

            {/* Court Modal */}
            {courtModal.open && (
                <CourtModal
                    court={courtModal.court}
                    clubId={club?.id || ''}
                    nextNumber={(club?.courts?.length || 0) + 1}
                    onClose={() => setCourtModal({ open: false })}
                    onSaved={async () => { await refreshClub(); setCourtModal({ open: false }); }}
                />
            )}
        </div>
    );
}
