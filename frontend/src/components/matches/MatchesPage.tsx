import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Trophy, Clock, ChevronRight, Play, CalendarDays, BarChart3, RefreshCw } from 'lucide-react';
import { useAppData } from '../../context/AppDataContext';

const OutcomeBadge = ({ win }: { win: boolean }) => (
    <span className={`text-[10px] font-black px-2.5 py-1 uppercase tracking-widest ${win ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/30' : 'bg-red-500/20 text-red-400 border border-red-500/30'}`}>
        {win ? '●  WIN' : '○  LOSS'}
    </span>
);

export default function MatchesPage() {
    const navigate = useNavigate();
    const { matches, matchesLoading, players, refreshMatches } = useAppData();
    const getPlayerName  = (id: string) => players.find(p => p.id === id)?.name?.split(' ')[0] || (id ? '?' : '—');
    const getPlayerColor = (id: string) => players.find(p => p.id === id)?.avatarColor || '#525252';
    const totalWins = matches.filter(m => m.scoreTeam1 > m.scoreTeam2).length;
    const avgDur    = matches.length > 0 ? Math.round(matches.reduce((a, m) => a + (m.duration||0), 0) / matches.length) : 0;

    if (matchesLoading) return (
        <div className="flex items-center justify-center py-24 text-[#8d8d8d] gap-3">
            <RefreshCw className="w-5 h-5 animate-spin" /> Loading matches…
        </div>
    );

    return (
        <div className="space-y-7 animate-fade-in">
            <div className="flex justify-between items-end">
                <div><h2 className="text-2xl font-semibold tracking-tight text-[#f4f4f4]">Match History</h2><p className="text-sm text-[#8d8d8d] mt-1">{matches.length} recorded matches</p></div>
                <div className="flex items-center gap-2">
                    <button onClick={() => refreshMatches()} className="text-[#8d8d8d] hover:text-white p-2 transition-colors" title="Refresh"><RefreshCw className="w-4 h-4" /></button>
                    <button onClick={() => navigate('/')} className="bg-[#0f62fe] hover:bg-[#0353e9] text-white px-4 py-2 flex items-center gap-2 text-sm font-semibold transition-colors"><Play className="w-4 h-4 fill-current" /> New Match</button>
                </div>
            </div>
            <div className="grid grid-cols-3 gap-4">
                {[{ label:'Total Matches', value:matches.length, icon:<Trophy className="w-4 h-4 text-amber-400"/> }, { label:'Wins / Losses', value:`${totalWins} / ${matches.length-totalWins}`, icon:<BarChart3 className="w-4 h-4 text-[#0f62fe]"/> }, { label:'Avg Duration', value:`${avgDur} min`, icon:<Clock className="w-4 h-4 text-emerald-400"/> }].map(s => (
                    <div key={s.label} className="bg-[#161616] border border-[#393939] p-4"><div className="mb-2">{s.icon}</div><div className="text-xl font-bold text-white">{s.value}</div><div className="text-[10px] text-[#8d8d8d] uppercase tracking-wider mt-0.5">{s.label}</div></div>
                ))}
            </div>
            <div className="space-y-3">
                {matches.map(m => {
                    const t1: string[] = Array.isArray(m.team1) ? m.team1 : [];
                    const t2: string[] = Array.isArray(m.team2) ? m.team2 : [];
                    const sets = Array.isArray(m.sets) ? m.sets : [];
                    const team1Win = (m.scoreTeam1??0) > (m.scoreTeam2??0);
                    if (t1.every(id => !id) && t2.every(id => !id) && !m.title) return null;
                    return (
                        <div key={m.id} className="bg-[#1c1c1c] border border-[#393939] hover:border-[#525252] transition-all cursor-pointer group" onClick={() => navigate(`/matches/${m.id}`)}>
                            <div className="p-5">
                                <div className="flex flex-col md:flex-row gap-4 items-start md:items-center">
                                    <div className="flex-1 flex items-center gap-4 min-w-0">
                                        <div className="flex items-center gap-2 min-w-0">
                                            <div className="flex -space-x-1.5 flex-shrink-0">{t1.filter(Boolean).map(id => <div key={id} className="w-7 h-7 flex items-center justify-center text-xs font-bold text-white border-2 border-[#1c1c1c]" style={{background:getPlayerColor(id)}}>{getPlayerName(id).charAt(0)}</div>)}</div>
                                            <span className="text-sm font-medium text-white truncate">{t1.filter(Boolean).map(id => getPlayerName(id)).join(' & ')||m.title||'Team 1'}</span>
                                        </div>
                                        <div className="flex items-center gap-3 mx-4 flex-shrink-0">
                                            <span className={`text-2xl font-black ${team1Win?'text-emerald-400':'text-[#525252]'}`}>{m.scoreTeam1??0}</span>
                                            <span className="text-[#393939] text-xl font-light">:</span>
                                            <span className={`text-2xl font-black ${!team1Win?'text-emerald-400':'text-[#525252]'}`}>{m.scoreTeam2??0}</span>
                                        </div>
                                        <div className="flex items-center gap-2 min-w-0">
                                            <div className="flex -space-x-1.5 flex-shrink-0">{t2.filter(Boolean).map(id => <div key={id} className="w-7 h-7 flex items-center justify-center text-xs font-bold text-white border-2 border-[#1c1c1c]" style={{background:getPlayerColor(id)}}>{getPlayerName(id).charAt(0)}</div>)}</div>
                                            <span className="text-sm font-medium text-white truncate">{t2.filter(Boolean).map(id => getPlayerName(id)).join(' & ')||'Team 2'}</span>
                                        </div>
                                    </div>
                                    <div className="flex items-center gap-4 flex-shrink-0 flex-wrap">
                                        {sets.length>0 && <div className="flex gap-1">{sets.map((s,i) => <div key={i} className="text-center"><div className="text-[9px] text-[#525252] font-mono">S{i+1}</div><div className="text-xs font-bold text-white">{s.t1}-{s.t2}</div></div>)}</div>}
                                        <OutcomeBadge win={team1Win}/>
                                        <div className="flex items-center gap-1 text-xs text-[#8d8d8d]"><CalendarDays className="w-3 h-3"/> {m.date||'—'}</div>
                                        {(m.duration??0)>0 && <div className="flex items-center gap-1 text-xs text-[#8d8d8d]"><Clock className="w-3 h-3"/> {m.duration}m</div>}
                                        <ChevronRight className="w-4 h-4 text-[#525252] group-hover:text-white group-hover:translate-x-1 transition-all"/>
                                    </div>
                                </div>
                                {t1.every(id => !id) && m.title && <div className="mt-2 text-xs text-[#8d8d8d] italic">{m.title}</div>}
                            </div>
                        </div>
                    );
                }).filter(Boolean)}
            </div>
            {matches.length===0 && <div className="text-center py-24 text-[#525252]"><Trophy className="w-12 h-12 mx-auto mb-4 opacity-30"/><p>No matches recorded yet. Start a new match analysis!</p></div>}
        </div>
    );
}
