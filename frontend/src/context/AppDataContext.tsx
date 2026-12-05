import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import * as api from '../api/padelApi';
import { useAuth } from './AuthContext';

export interface PlayerProfile { id: string; name: string; position: 'Left'|'Right'; dominantHand: 'Left'|'Right'; skillLevel: number; avatarColor: string; bio?: string; nationality?: string; matchesPlayed: number; wins: number; totalShots: number; groundstrokes: number; lobs: number; smashes: number; maxSpeed: number; avgDistance: number; joinedDate: string; photoUrl?: string|null; }
export interface Court { id: string; number: number; name?: string; surface: 'Artificial Grass'|'Crystal'|'Sand'; type: 'Indoor'|'Outdoor'; status: 'Available'|'In Use'|'Maintenance'; calibrationId?: string|null; }
export interface Club { id: string; name: string; city: string; country: string; established: number; tier: 'Pro'|'Club'|'Academy'; courts: Court[]; memberCount: number; phone?: string; email?: string; }
export interface MatchPlayer { playerId: string; shotCount: number; maxSpeed: number; distance: number; groundstrokes: number; lobs: number; smashes: number; }
export interface Match { id: string; title?: string; level?: string; location?: string; notes?: string; date: string; duration: number; team1: [string,string]; team2: [string,string]; scoreTeam1: number; scoreTeam2: number; sets: {t1:number;t2:number}[]; status: 'completed'|'live'|'scheduled'; playerStats: Record<string,MatchPlayer>; videoSource?: string; shotLog?: {type:string;player:string;ts:number}[]; courtId?: string; }

function parseMeta(raw: unknown): Record<string, any> {
    if (!raw) return {};
    if (typeof raw === 'string') { try { return JSON.parse(raw)||{}; } catch { return {}; } }
    if (typeof raw === 'object') return raw as Record<string, any>;
    return {};
}
function safeTeam(val: unknown): [string, string] {
    if (Array.isArray(val) && val.length >= 2) return [String(val[0]||''), String(val[1]||'')];
    if (Array.isArray(val) && val.length === 1) return [String(val[0]||''), ''];
    return ['', ''];
}
function transformMatch(m: any): Match {
    const meta = parseMeta(m.metadata);
    return {
        id: m.id, title: m.title||meta.title||'', level: meta.level, location: meta.location, notes: meta.notes,
        date: m.scheduledAt ? new Date(m.scheduledAt).toISOString().split('T')[0] : new Date().toISOString().split('T')[0],
        duration: m.duration||0, team1: safeTeam(meta.team1), team2: safeTeam(meta.team2),
        scoreTeam1: typeof m.scoreTeam1==='number'?m.scoreTeam1:0, scoreTeam2: typeof m.scoreTeam2==='number'?m.scoreTeam2:0,
        sets: Array.isArray(meta.sets)?meta.sets:[],
        status: (() => { const s=(m.status||'').toLowerCase(); if(s==='completed')return'completed'; if(s==='live')return'live'; return'scheduled'; })(),
        playerStats: (meta.playerStats&&typeof meta.playerStats==='object')?meta.playerStats as Record<string,MatchPlayer>:{},
        videoSource: m.videoUrl||meta.videoSource, shotLog: Array.isArray(meta.shotLog)?meta.shotLog:[], courtId: m.courtId,
    };
}

interface AppDataContextType { club: Club|null; clubLoading: boolean; setClub: (c: Partial<Club>) => Promise<void>; refreshClub: () => Promise<void>; players: PlayerProfile[]; playersLoading: boolean; addPlayer: (p: Omit<PlayerProfile,'id'>) => Promise<PlayerProfile>; updatePlayer: (id: string, partial: Partial<PlayerProfile>) => Promise<void>; deletePlayer: (id: string) => Promise<void>; refreshPlayers: () => Promise<void>; matches: Match[]; matchesLoading: boolean; addMatch: (m: Omit<Match,'id'>) => Promise<string>; updateMatchScore: (id: string, s1: number, s2: number, sets: {t1:number;t2:number}[]) => Promise<void>; refreshMatches: () => Promise<void>; patchMatch: (id: string, patch: Partial<Match>) => void; reloadMatch: (id: string) => Promise<void>; }
const AppDataContext = createContext<AppDataContextType>({} as AppDataContextType);

export const AppDataProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
    const { isAuthenticated } = useAuth();
    const [club, setClubState] = useState<Club|null>(null);
    const [clubLoading, setClubLoading] = useState(true);
    const [players, setPlayers] = useState<PlayerProfile[]>([]);
    const [playersLoading, setPlayersLoading] = useState(true);
    const [matches, setMatches] = useState<Match[]>([]);
    const [matchesLoading, setMatchesLoading] = useState(true);
    const clubIdRef = useRef<string|null>(null);

    const refreshClub = useCallback(async () => {
        if (!isAuthenticated) { setClubLoading(false); return; }
        try { const data = await api.getClub(); setClubState(data as Club); clubIdRef.current = (data as Club)?.id??null; }
        catch (e) { console.error('Failed to load club:', e); } finally { setClubLoading(false); }
    }, [isAuthenticated]);

    const refreshPlayers = useCallback(async () => {
        if (!isAuthenticated) { setPlayersLoading(false); return; }
        try { const data = await api.getPlayers(); setPlayers(data as PlayerProfile[]); }
        catch (e) { console.error('Failed to load players:', e); } finally { setPlayersLoading(false); }
    }, [isAuthenticated]);

    const refreshMatches = useCallback(async () => {
        if (!isAuthenticated) { setMatchesLoading(false); return; }
        const cid = clubIdRef.current;
        if (!cid) { setMatchesLoading(false); return; }
        try {
            const rawMatches = await api.getMatches(cid);
            const arr = Array.isArray(rawMatches) ? rawMatches : [];
            setMatches(arr.filter((m: any) => m&&typeof m==='object'&&m.id).map(transformMatch));
        } catch (e) { console.error('Failed to load matches:', e); } finally { setMatchesLoading(false); }
    }, [isAuthenticated]);

    useEffect(() => { if (isAuthenticated) { refreshClub(); refreshPlayers(); } }, [isAuthenticated, refreshClub, refreshPlayers]);
    useEffect(() => { if (club?.id && isAuthenticated) { clubIdRef.current=club.id; refreshMatches(); } }, [club?.id, isAuthenticated]); // eslint-disable-line

    const setClub = async (partial: Partial<Club>) => {
        const cid = clubIdRef.current; if (!cid) throw new Error('No club loaded');
        const updated = await api.putClub(cid, partial);
        setClubState(prev => prev ? { ...prev, ...updated } : updated);
    };
    const addPlayer = async (p: Omit<PlayerProfile,'id'>): Promise<PlayerProfile> => {
        const cid = clubIdRef.current; if (!cid) throw new Error('No club loaded');
        const created = await api.createPlayer({ ...p, clubId: cid }) as PlayerProfile;
        setPlayers(prev => [...prev, created]); return created;
    };
    const updatePlayer = async (id: string, partial: Partial<PlayerProfile>) => {
        const updated = await api.updatePlayer(id, partial) as PlayerProfile;
        setPlayers(prev => prev.map(p => p.id===id ? updated : p));
    };
    const deletePlayer = async (id: string) => { await api.deletePlayer(id); setPlayers(prev => prev.filter(p => p.id!==id)); };

    const addMatch = async (m: Omit<Match,'id'>): Promise<string> => {
        const cid = clubIdRef.current;
        if (!cid) { const t=`local_${Date.now()}`; setMatches(prev=>[{...m,id:t},...prev]); return t; }
        try {
            const created = await api.createMatch(cid, m);
            const transformed = transformMatch(created);
            const enriched: Match = { ...transformed, team1: safeTeam(m.team1), team2: safeTeam(m.team2), playerStats: m.playerStats||transformed.playerStats, shotLog: m.shotLog||transformed.shotLog, duration: m.duration||transformed.duration, title: m.title||transformed.title };
            setMatches(prev => [enriched, ...prev]);
            return created.id;
        } catch (e) {
            console.error('Failed to persist match:', e);
            const t=`local_${Date.now()}`; setMatches(prev=>[{...m,id:t},...prev]); return t;
        }
    };
    const updateMatchScore = async (id: string, s1: number, s2: number, sets: {t1:number;t2:number}[]) => {
        setMatches(prev => prev.map(m => m.id===id ? {...m,scoreTeam1:s1,scoreTeam2:s2,sets} : m));
        if (!id.startsWith('local_')) { try { await api.updateMatch(id, {scoreTeam1:s1,scoreTeam2:s2,metadata:{sets}}); } catch(e){console.error(e);} }
    };

    // FIX-H14: Targeted local-state patch + single-match refetch.
    // The live-dashboard Save flow writes to the backend via updateMatch +
    // saveMatchStats, but the AppDataContext never rehydrated — so when the
    // user navigated to /matches/{id} they saw the stale entry (all zeros)
    // that `addMatch` inserted at match-create time. `patchMatch` is the
    // immediate optimistic update; `reloadMatch` re-fetches the single record
    // so metadata.playerStats reflects the just-persisted values.
    const patchMatch = useCallback((id: string, patch: Partial<Match>) => {
        setMatches(prev => prev.map(m => m.id === id ? { ...m, ...patch } : m));
    }, []);

    const reloadMatch = useCallback(async (id: string) => {
        if (id.startsWith('local_')) return;
        try {
            const fresh = await api.getMatch(id);
            if (!fresh || typeof fresh !== 'object') return;
            const transformed = transformMatch(fresh);
            setMatches(prev => {
                const idx = prev.findIndex(m => m.id === id);
                if (idx === -1) return [transformed, ...prev];
                const copy = prev.slice();
                copy[idx] = transformed;
                return copy;
            });
        } catch (e) {
            console.warn('reloadMatch failed:', e);
        }
    }, []);

    return (
        <AppDataContext.Provider value={{ club, clubLoading, setClub, refreshClub, players, playersLoading, addPlayer, updatePlayer, deletePlayer, refreshPlayers, matches, matchesLoading, addMatch, updateMatchScore, refreshMatches, patchMatch, reloadMatch }}>
            {children}
        </AppDataContext.Provider>
    );
};
export const useAppData = () => useContext(AppDataContext);
