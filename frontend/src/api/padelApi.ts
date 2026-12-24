// ─── PadelEngine API Client ───────────────────────────────────────────────────
// All requests go to the FastAPI backend on port 8000

export const BASE = 'http://localhost:8000/api/v1';
export const MEDIA_BASE = 'http://localhost:8000';

// Color palette for player avatars
const AVATAR_COLORS = ['#0f62fe', '#24a148', '#da1e28', '#8a3ffc', '#f1620e', '#009d9a', '#ee5396', '#f1c21b'];

// Get auth token from localStorage
function getAuthToken(): string | null {
    return localStorage.getItem('token');
}

async function apiFetch<T>(path: string, opts?: RequestInit): Promise<T> {
    const token = getAuthToken();
    const headers: Record<string, string> = { 'Content-Type': 'application/json', ...(opts?.headers as Record<string, string> || {}) };
    if (token) {
        headers['Authorization'] = `Bearer ${token}`;
    }
    const res = await fetch(`${BASE}${path}`, {
        headers,
        ...opts,
    });
    if (!res.ok) {
        const text = await res.text().catch(() => res.statusText);
        throw new Error(`API ${opts?.method || 'GET'} ${path} failed (${res.status}): ${text}`);
    }
    return res.json() as Promise<T>;
}

// Helper to transform backend member data to frontend PlayerProfile format
// FIX-014: Accept optional stats parameter to populate real values
function transformMemberToPlayer(member: any, stats?: any): any {
    // BUG-12 FIX: deterministic color from member ID — no more random flickering
    const colorIdx = parseInt(member.id.slice(-2), 16) % AVATAR_COLORS.length;

    // FIX-014: Use stats if provided, otherwise default to zeros
    const playerStats = stats && stats.matches_played ? {
        matchesPlayed: stats.matches_played || 0,
        wins: stats.total_winners || 0,
        totalShots: stats.total_shots_hit || 0,
        groundstrokes: stats.groundstrokes || 0,
        lobs: stats.lobs || 0,
        smashes: stats.smashes || 0,
        maxSpeed: stats.max_speed || 0,
        avgDistance: stats.total_distance ? Math.round(stats.total_distance / Math.max(stats.matches_played, 1)) : 0,
    } : {
        matchesPlayed: 0,
        wins: 0,
        totalShots: 0,
        groundstrokes: 0,
        lobs: 0,
        smashes: 0,
        maxSpeed: 0,
        avgDistance: 0,
    };

    return {
        id: member.id,
        name: member.name,
        position: member.handedness === 'left' ? 'Left' : 'Right' as 'Left' | 'Right',
        dominantHand: member.handedness === 'left' ? 'Left' : 'Right' as 'Left' | 'Right',
        skillLevel: member.skillLevel || 0,
        avatarColor: AVATAR_COLORS[isNaN(colorIdx) ? 0 : colorIdx],
        bio: member.metadata?.bio || '',
        nationality: member.nationalityCode || '',
        ...playerStats,
        joinedDate: member.createdAt || new Date().toISOString().split('T')[0],
        photoUrl: member.profileImageUrl || null,
    };
}

// Helper to map career stats API response to PlayerProfile fields
function mapCareerStats(stats: any): Partial<any> {
    if (!stats || !stats.matches_played) return {};
    return {
        matchesPlayed: stats.matches_played || 0,
        wins: stats.total_winners || 0,
        totalShots: stats.total_shots_hit || 0,
        maxSpeed: stats.max_speed || 0,
        avgDistance: stats.total_distance ? Math.round(stats.total_distance / Math.max(stats.matches_played, 1)) : 0,
        groundstrokes: stats.groundstrokes || 0,
        lobs: stats.lobs || 0,
        smashes: stats.smashes || 0,
        volleys: stats.volleys || 0,
        winRate: stats.win_rate || 0,
    };
}

// Helper to transform backend court data to frontend Court type
function transformCourt(c: any): any {
    return {
        id: c.id,
        number: c.name ? parseInt(c.name.replace(/\D/g, '')) || 1 : 1,
        surface: c.surfaceType === 'CRYSTAL' ? 'Crystal' : c.surfaceType === 'SAND' ? 'Sand' : 'Artificial Grass',
        type: c.lightingConfig ? 'Indoor' : 'Outdoor',
        status: c.isActive ? 'Available' : 'Maintenance',
        calibrationId: c.calibrationId || null,
        name: c.name,
    };
}

// ── Club ─────────────────────────────────────────────────────────────────────

export const getClub = async () => {
    const clubs = await apiFetch<any[]>('/clubs');
    if (clubs && clubs.length > 0) {
        const club = clubs[0];
        // BUG-14 FIX: fetch courts for this club instead of hardcoding []
        const courts = await apiFetch<any[]>(`/clubs/${club.id}/courts`).catch(() => []);
        return {
            id: club.id,
            name: club.name,
            city: club.location?.split(',')[0] || '',
            country: club.country || '',
            established: new Date(club.createdAt).getFullYear() || new Date().getFullYear(),
            tier: 'Club' as const,
            courts: Array.isArray(courts) ? courts.map(transformCourt) : [],
            memberCount: 0,
            phone: club.phone || '',
            email: club.email || '',
        };
    }
    return null;
};

// BUG-16 FIX: require clubId so specific club is updated, not first-owned
export const putClub = (clubId: string, data: Partial<any>) =>
    apiFetch<any>(`/clubs/${clubId}`, { method: 'PUT', body: JSON.stringify(data) });

// ── Courts ────────────────────────────────────────────────────────────────────
// BUG-13 FIX: use correct backend paths /clubs/{clubId}/courts and /courts/{courtId}

export const addCourt = (clubId: string, data: Partial<any>) =>
    apiFetch<any>(`/clubs/${clubId}/courts`, { method: 'POST', body: JSON.stringify(data) });

export const updateCourt = (courtId: string, data: Partial<any>) =>
    apiFetch<any>(`/courts/${courtId}`, { method: 'PUT', body: JSON.stringify(data) });

export const deleteCourt = (courtId: string) =>
    apiFetch<any>(`/courts/${courtId}`, { method: 'DELETE' });

// ── Calibrations ──────────────────────────────────────────────────────────────

export const getCalibrations = () => apiFetch<any[]>('/calibrations');

export const saveCalibration = (name: string, courtId: string | null, points: { x: number; y: number }[]) =>
    apiFetch<any>('/calibrations', { method: 'POST', body: JSON.stringify({ name, courtId, points }) });

export const loadCalibration = (id: string) =>
    apiFetch<any>(`/calibrations/${id}/load`, { method: 'POST' });

export const deleteCalibration = (id: string) =>
    apiFetch<any>(`/calibrations/${id}`, { method: 'DELETE' });

// ── Players ───────────────────────────────────────────────────────────────────

export const getPlayers = async () => {
    const response = await apiFetch<any>('/members');
    const members: any[] = response.data || response;
    if (!Array.isArray(members)) return [];
    // Fetch all career stats in parallel (not sequentially) to avoid N+1 latency
    const statsResults = await Promise.allSettled(
        members.map((m: any) => apiFetch<any>(`/members/${m.id}/career-stats`))
    );
    return members.map((m: any, i: number) => {
        const stats = statsResults[i].status === 'fulfilled' ? statsResults[i].value : {};
        return { ...transformMemberToPlayer(m), ...mapCareerStats(stats) };
    });
};

export const createPlayer = async (data: Partial<any>) => {
    // BUG-10 FIX: validate clubId is present — 'default' causes FK constraint failure
    if (!data.clubId) throw new Error('clubId is required to create a player');
    const payload = {
        members: [{
            clubId: data.clubId,
            name: data.name || 'Unknown',
            email: data.email || `${Date.now()}@placeholder.com`,
            skillLevel: data.skillLevel || 0,
            handedness: data.dominantHand === 'Left' ? 'left' : 'right',
            nationalityCode: data.nationality || '',
        }]
    };
    const response = await apiFetch<any>('/members', {
        method: 'POST',
        body: JSON.stringify(payload)
    });
    const created = response.members?.[0] || response;
    return transformMemberToPlayer(created);
};

export const getPlayer = async (id: string) => {
    // FIX-014: Fetch career stats and merge with member data
    const [member, stats] = await Promise.all([
        apiFetch<any>(`/members/${id}`),
        apiFetch<any>(`/members/${id}/career-stats`).catch(() => ({})),
    ]);
    return transformMemberToPlayer(member, stats);
};

export const updatePlayer = async (id: string, data: Partial<any>) => {
    const updated = await apiFetch<any>(`/members/${id}`, {
        method: 'PUT',
        body: JSON.stringify({
            name: data.name,
            skillLevel: data.skillLevel,
            handedness: data.dominantHand === 'Left' ? 'left' : 'right',
            metadata: data.bio ? { bio: data.bio } : {},
        })
    });
    return transformMemberToPlayer(updated);
};

export const deletePlayer = (id: string) =>
    apiFetch<any>(`/members/${id}`, { method: 'DELETE' });

export const uploadPlayerPhoto = async (id: string, file: File): Promise<string> => {
    const form = new FormData();
    form.append('file', file);
    const token = getAuthToken();
    const headers: Record<string, string> = {};
    if (token) headers['Authorization'] = `Bearer ${token}`;
    // BUG-09 FIX: use BASE only — MEDIA_BASE+BASE caused double origin concatenation
    const res = await fetch(`${BASE}/members/${id}/upload-face-photo`, {
        method: 'POST',
        body: form,
        headers,
    });
    if (!res.ok) {
        const errText = await res.text().catch(() => res.statusText);
        throw new Error(`Photo upload failed (${res.status}): ${errText}`);
    }
    const data = await res.json();
    // BUG-11 FIX: backend returns { url, member_id } — not { photoUrl }
    return (data.url || data.photoUrl || '') as string;
};

export const getPhotoUrl = (photoUrl: string | null | undefined) =>
    photoUrl ? (photoUrl.startsWith('http') ? photoUrl : `${MEDIA_BASE}${photoUrl}`) : null;

// ── Matches ───────────────────────────────────────────────────────────────────
// BUG-07 FIX: Match data comes from backend, not localStorage

export const getMatches = (clubId: string) =>
    apiFetch<any>(`/clubs/${clubId}/matches`).then(r => r.data || r || []);

export const createMatch = async (clubId: string, data: Partial<any>) => {
    // FIX-E: courtId is required by the DB schema. If missing use the first court of the club.
    // A missing courtId causes a FK constraint failure that is swallowed as a local temp ID.
    let resolvedCourtId = data.courtId || '';
    if (!resolvedCourtId) {
        // Attempt to auto-resolve from the first court in the club
        try {
            const courts = await apiFetch<any[]>(`/clubs/${clubId}/courts`);
            if (Array.isArray(courts) && courts.length > 0) {
                resolvedCourtId = courts[0].id;
            }
        } catch {
            // No courts available — backend will reject with a useful error
        }
    }

    // Determine video source type from the source URL
    const src = data.videoSource || '';
    const videoSourceType = /^(rtmps?|rtsps?|camera):/.test(src) ? 'RTMP'
        : src.includes('youtube') || src.includes('youtu.be') ? 'YOUTUBE'
            : 'UPLOAD';

    const payload = {
        courtId: resolvedCourtId || undefined,  // M-4: send undefined not '' to avoid FK error on empty string
        title: data.title || 'Match',
        scheduledAt: data.date ? new Date(data.date).toISOString() : new Date().toISOString(),
        videoSourceType,
        metadata: {
            team1: data.team1 || [],
            team2: data.team2 || [],
            level: data.level,
            location: data.location,
            notes: data.notes,
            playerStats: data.playerStats || {},
            sets: data.sets || [],
        },
    };
    return apiFetch<any>(`/clubs/${clubId}/matches`, {
        method: 'POST',
        body: JSON.stringify(payload),
    });
};

export const updateMatch = (matchId: string, data: Partial<any>) =>
    apiFetch<any>(`/matches/${matchId}`, { method: 'PUT', body: JSON.stringify(data) });

export const getMatch = (matchId: string) =>
    apiFetch<any>(`/matches/${matchId}`);

export const assignPlayersToMatch = async (
    matchId: string,
    mapping: Record<string, string>  // {"p0": "member_id", "p1": "member_id", ...}
) => {
    return apiFetch<any>(`/matches/${matchId}/assign-players`, {
        method: 'POST',
        body: JSON.stringify(mapping),
    });
};

export const processMatch = async (
    matchId: string,
    options: {
        stages?: string[];
        config?: Record<string, any>;
    }
) => {
    return apiFetch<any>(`/cv/process-match`, {
        method: 'POST',
        body: JSON.stringify({
            match_id: matchId,
            stages: options.stages,
            config: options.config || {},
        }),
    });
};

export const getJobStatus = async (jobId: string) => {
    return apiFetch<any>(`/cv/jobs/${jobId}/status`);
};

// ── Player Analytics ──────────────────────────────────────────────────────────

export const getPlayerHeatmap = (memberId: string) =>
    apiFetch<any>(`/analytics/player-heatmap?member_id=${memberId}`).catch(() => ({ positionHistory: [] }));

/**
 * Persist per-player statistics after a match ends.
 * Creates/updates PlayerStatistics rows so career-stats endpoints return real data.
 */
export const saveMatchStats = (matchId: string, playerStats: Record<string, any>, duration: number) =>
    apiFetch<any>(`/matches/${matchId}/analytics/save-stats`, {
        method: 'POST',
        body: JSON.stringify({ playerStats, duration }),
    }).catch(err => {
        console.warn('saveMatchStats failed (non-blocking):', err);
        return { saved: 0, total: Object.keys(playerStats).length };
    });

export interface MatchAiInsightsResponse {
    match_id: string;
    model: string;
    insights: string;
    notice?: string | null;
    telemetry_summary?: {
        ball_frames: number;
        player_records: number;
        events: number;
        rallies: number;
        players_with_stats: number;
    };
    generated_at: string;
}

export const generateMatchAiInsights = (
    matchId: string,
    question?: string,
    context?: Record<string, any>,
) =>
    apiFetch<MatchAiInsightsResponse>(`/matches/${matchId}/ai-insights`, {
        method: 'POST',
        body: JSON.stringify({
            question: question || undefined,
            context: context || undefined,
        }),
    });
