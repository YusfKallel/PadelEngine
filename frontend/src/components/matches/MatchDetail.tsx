import React, { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { ArrowLeft, Clock, Activity, BarChart2, Trophy, Sparkles, Loader2, AlertCircle, Send } from 'lucide-react';
import { useAppData } from '../../context/AppDataContext';
import { generateMatchAiInsights, type MatchAiInsightsResponse } from '../../api/padelApi';

/** The coach answers in simple Markdown: headings, bullets and bold. */
const renderReport = (text: string) => text.split('\n').map((line, i) => {
    const bold = (t: string) => t.split(/\*\*(.+?)\*\*/g).map((part, k) => k % 2 ? <strong key={k} className="text-white">{part}</strong> : part);
    if (/^#{1,4}\s/.test(line)) return <h5 key={i} className="mt-3 mb-1 text-sm font-semibold text-white">{bold(line.replace(/^#+\s*/, ''))}</h5>;
    if (/^\s*([-*]|\d+\.)\s/.test(line)) return <div key={i} className="pl-3 py-0.5">• {bold(line.replace(/^\s*([-*]|\d+\.)\s+/, ''))}</div>;
    return line.trim() ? <p key={i} className="py-0.5">{bold(line)}</p> : null;
});

const StatCompare = ({ label, v1, v2, unit='' }: { label: string; v1: number; v2: number; unit?: string }) => {
    const max=Math.max(v1,v2,1); const p1=(v1/max)*100; const p2=(v2/max)*100; const win1=v1>=v2;
    return (
        <div className="space-y-1.5">
            <div className="flex justify-between text-[10px] text-[#8d8d8d] uppercase tracking-wider">
                <span className={`font-bold ${win1?'text-[#4589ff]':'text-[#a8a8a8]'}`}>{v1}{unit}</span><span>{label}</span><span className={`font-bold ${!win1?'text-[#42be65]':'text-[#a8a8a8]'}`}>{v2}{unit}</span>
            </div>
            <div className="flex gap-1 h-2">
                <div className="flex-1 flex justify-end"><div className="h-full bg-[#0f62fe]/30 relative w-full"><div className="h-full bg-[#0f62fe] absolute right-0" style={{width:`${p1}%`}}/></div></div>
                <div className="w-px bg-[#393939]"/>
                <div className="flex-1"><div className="h-full bg-[#24a148]/30 relative w-full"><div className="h-full bg-[#24a148]" style={{width:`${p2}%`}}/></div></div>
            </div>
        </div>
    );
};

const ShotBar = ({ label, value, total, color }: { label: string; value: number; total: number; color: string }) => {
    const pct = total>0?(value/total)*100:0;
    return (
        <div className="space-y-1">
            <div className="flex justify-between text-xs"><span className="text-[#8d8d8d]">{label}</span><span className="font-bold text-white">{value} <span className="text-[#525252] font-normal">({pct.toFixed(0)}%)</span></span></div>
            <div className="h-2 bg-[#262626]"><div className="h-full transition-all" style={{width:`${pct}%`,background:color}}/></div>
        </div>
    );
};

export default function MatchDetail() {
    const { id } = useParams<{ id: string }>();
    const navigate = useNavigate();
    const { matches, players } = useAppData();
    const match = matches.find(m => m.id === id);

    const [aiQuestion, setAiQuestion] = useState('');
    const [aiLoading, setAiLoading] = useState(false);
    const [aiError, setAiError] = useState<string | null>(null);
    const [aiResult, setAiResult] = useState<MatchAiInsightsResponse | null>(null);

    if (!match) return (
        <div className="text-center py-24">
            <Trophy className="w-12 h-12 mx-auto mb-4 text-[#525252] opacity-30"/>
            <p className="text-[#8d8d8d]">Match not found.</p>
            <button onClick={() => navigate('/matches')} className="mt-4 text-[#0f62fe] hover:underline">Back to Matches</button>
        </div>
    );

    const getPlayer = (pid: string) => players.find(p => p.id === pid);
    const team1: string[] = Array.isArray(match.team1) ? match.team1 : [];
    const team2: string[] = Array.isArray(match.team2) ? match.team2 : [];
    const sets = Array.isArray(match.sets) ? match.sets : [];
    const playerStats = match.playerStats ?? {};
    const shotLog = Array.isArray(match.shotLog) ? match.shotLog : [];
    const team1Win = (match.scoreTeam1??0) > (match.scoreTeam2??0);

    const teamStats = (ids: string[]) => ids.reduce((acc, pid) => {
        const s = playerStats[pid]; if (!s) return acc;
        return { shots:acc.shots+(s.shotCount||0), speed:Math.max(acc.speed,s.maxSpeed||0), distance:acc.distance+(s.distance||0), groundstrokes:acc.groundstrokes+(s.groundstrokes||0), lobs:acc.lobs+(s.lobs||0), smashes:acc.smashes+(s.smashes||0) };
    }, { shots:0, speed:0, distance:0, groundstrokes:0, lobs:0, smashes:0 });

    const ts1 = teamStats(team1); const ts2 = teamStats(team2);
    const firstTs = shotLog.length>0 ? Math.min(...shotLog.map(s => s.ts)) : 0;
    const base = firstTs > 1e11 ? firstTs : 0;   // old matches stored clock time, new ones video time
    const timeline = shotLog.slice(0,20).map(s => ({ ts:Math.max(0,Math.floor((s.ts-base)/60000)), type:s.type==='lob'?'Lob (Globo)':s.type==='smash'||s.type==='bandeja'?'Smash / Bandeja':s.type==='volley'?'Volley':s.type==='serve'?'Serve':'Groundstroke', player:s.player }));

    const handleAnalyzeWithAi = async (e?: React.FormEvent) => {
        if (e) e.preventDefault();
        if (!match) return;
        setAiLoading(true);
        setAiError(null);
        try {
            const res = await generateMatchAiInsights(match.id, aiQuestion.trim() || undefined, {
                scoreTeam1: match.scoreTeam1 ?? 0,
                scoreTeam2: match.scoreTeam2 ?? 0,
                sets,
                team1Stats: ts1,
                team2Stats: ts2,
                playerStats,
                recentShots: shotLog.slice(0, 30),
            });
            setAiResult(res);
        } catch (err: any) {
            const detail = /"detail"\s*:\s*"([^"]+)"/.exec(err?.message || '')?.[1];
            setAiError(detail || err?.message || 'The analysis failed. Check that the backend is running.');
        } finally {
            setAiLoading(false);
        }
    };

    return (
        <div className="space-y-8 animate-fade-in">
            <button onClick={() => navigate('/matches')} className="flex items-center gap-2 text-sm text-[#8d8d8d] hover:text-white transition-colors group">
                <ArrowLeft className="w-4 h-4 group-hover:-translate-x-1 transition-transform"/> All Matches
            </button>

            <div className="bg-gradient-to-br from-[#0d0d18] to-[#161620] border border-[#393939] p-8 relative overflow-hidden">
                <div className="absolute inset-0 opacity-10" style={{background:'radial-gradient(ellipse at 30% 50%, #0f62fe 0%, transparent 60%), radial-gradient(ellipse at 70% 50%, #24a148 0%, transparent 60%)'}}/>
                <div className="relative flex items-center justify-between gap-4 flex-wrap">
                    <div className="flex-1 min-w-0 text-left">
                        <div className="flex gap-3 items-center mb-2 flex-wrap">
                            {team1.filter(Boolean).map(pid => { const p=getPlayer(pid); return (
                                <div key={pid} className="flex items-center gap-2">
                                    <div className="w-10 h-10 flex items-center justify-center font-bold text-white flex-shrink-0" style={{background:p?.avatarColor||'#393939'}}>{p?.name?.charAt(0)||'?'}</div>
                                    <div><div className="text-sm font-semibold text-white">{p?.name?.split(' ')[0]||pid.slice(0,6)}</div><div className="text-[10px] text-[#8d8d8d]">{p?.position||''}</div></div>
                                </div>
                            ); })}
                            {team1.every(id=>!id) && <div className="text-sm text-[#8d8d8d]">{match.title||'Team 1'}</div>}
                        </div>
                        <div className="text-xs text-[#4589ff] font-bold uppercase tracking-widest">Team 1</div>
                    </div>
                    <div className="flex flex-col items-center gap-2">
                        <div className="flex items-baseline gap-4">
                            <span className={`text-7xl font-black leading-none ${team1Win?'text-white':'text-[#525252]'}`}>{match.scoreTeam1??0}</span>
                            <span className="text-3xl text-[#393939]">:</span>
                            <span className={`text-7xl font-black leading-none ${!team1Win?'text-white':'text-[#525252]'}`}>{match.scoreTeam2??0}</span>
                        </div>
                        {sets.length>0 && <div className="flex gap-3 mt-1">{sets.map((s,i) => <div key={i} className="text-center bg-[#1c1c1c] px-3 py-1 border border-[#393939]"><div className="text-[8px] text-[#525252] uppercase tracking-wider">Set {i+1}</div><div className="text-sm font-bold text-white">{s.t1}–{s.t2}</div></div>)}</div>}
                        <div className="flex gap-3 text-xs text-[#8d8d8d] mt-1">
                            {(match.duration??0)>0 && <span className="flex items-center gap-1"><Clock className="w-3 h-3"/>{match.duration}m</span>}
                            <span>{match.date}</span>
                        </div>
                    </div>
                    <div className="flex-1 min-w-0 text-right">
                        <div className="flex gap-3 items-center justify-end mb-2 flex-wrap">
                            {team2.filter(Boolean).map(pid => { const p=getPlayer(pid); return (
                                <div key={pid} className="flex items-center gap-2 flex-row-reverse">
                                    <div className="w-10 h-10 flex items-center justify-center font-bold text-white flex-shrink-0" style={{background:p?.avatarColor||'#393939'}}>{p?.name?.charAt(0)||'?'}</div>
                                    <div><div className="text-sm font-semibold text-white">{p?.name?.split(' ')[0]||pid.slice(0,6)}</div><div className="text-[10px] text-[#8d8d8d]">{p?.position||''}</div></div>
                                </div>
                            ); })}
                        </div>
                        <div className="text-xs text-[#42be65] font-bold uppercase tracking-widest text-right">Team 2</div>
                    </div>
                </div>
            </div>

            <div className="bg-[#161616] border border-[#393939] p-6 space-y-5">
                <h4 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest flex items-center gap-2"><BarChart2 className="w-4 h-4"/> Team Comparison</h4>
                <div className="flex justify-between text-xs font-bold mb-2"><span className="text-[#4589ff]">Team 1</span><span className="text-[#42be65]">Team 2</span></div>
                <div className="space-y-4">
                    <StatCompare label="Total Shots" v1={ts1.shots} v2={ts2.shots}/>
                    <StatCompare label="Top Player Speed (km/h)" v1={Math.round(ts1.speed*10)/10} v2={Math.round(ts2.speed*10)/10}/>
                    <StatCompare label="Total Distance (m)" v1={ts1.distance} v2={ts2.distance}/>
                    <StatCompare label="Groundstrokes" v1={ts1.groundstrokes} v2={ts2.groundstrokes}/>
                    <StatCompare label="Lobs (Globos)" v1={ts1.lobs} v2={ts2.lobs}/>
                    <StatCompare label="Smashes" v1={ts1.smashes} v2={ts2.smashes}/>
                </div>
            </div>

            {[...team1,...team2].filter(Boolean).length>0 && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {[...team1,...team2].filter(Boolean).map(pid => {
                        const p=getPlayer(pid); const s=playerStats[pid]; if(!s) return null;
                        return (
                            <div key={pid} className="bg-[#161616] border border-[#393939] p-5 space-y-4">
                                <div className="flex items-center gap-3 pb-3 border-b border-[#393939]">
                                    <div className="w-9 h-9 flex items-center justify-center text-sm font-bold text-white" style={{background:p?.avatarColor||'#525252'}}>{p?.name?.charAt(0)||'?'}</div>
                                    <div><div className="font-semibold text-white text-sm">{p?.name||pid.slice(0,8)}</div><div className="text-[10px] text-[#8d8d8d]">{team1.includes(pid)?'Team 1':'Team 2'}</div></div>
                                    <div className="ml-auto text-right"><div className="text-lg font-black text-white">{s.shotCount||0}</div><div className="text-[9px] text-[#8d8d8d] uppercase tracking-wider">shots</div></div>
                                </div>
                                <div className="grid grid-cols-2 gap-4 text-xs">
                                    <div><span className="text-[#8d8d8d]">Max Speed</span><br/><span className="font-bold text-white">{Math.round(s.maxSpeed||0)} km/h</span></div>
                                    <div><span className="text-[#8d8d8d]">Distance</span><br/><span className="font-bold text-white">{s.distance||0}m</span></div>
                                </div>
                                <ShotBar label="Groundstrokes" value={s.groundstrokes||0} total={s.shotCount||1} color="#24a148"/>
                                <ShotBar label="Lobs (Globo)"  value={s.lobs||0}          total={s.shotCount||1} color="#8a3ffc"/>
                                <ShotBar label="Smashes"       value={s.smashes||0}        total={s.shotCount||1} color="#da1e28"/>
                            </div>
                        );
                    })}
                </div>
            )}

            <div className="bg-[#161616] border border-[#393939] p-6 space-y-4">
                <div className="flex items-center justify-between gap-4 flex-wrap">
                    <div>
                        <h4 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest flex items-center gap-2">
                            <Sparkles className="w-4 h-4 text-[#0f62fe]"/> AI Match Coach
                        </h4>
                        <p className="text-xs text-[#6f6f6f] mt-1">
                            Analyzes match score, player stats, ball detection, court tracking, and shot events.
                        </p>
                    </div>
                    <button
                        type="button"
                        onClick={() => handleAnalyzeWithAi()}
                        disabled={aiLoading}
                        className="flex items-center gap-2 bg-[#0f62fe] hover:bg-[#0353e9] disabled:opacity-50 text-white text-xs font-semibold px-4 py-2.5 transition-colors"
                    >
                        {aiLoading ? <Loader2 className="w-4 h-4 animate-spin"/> : <Sparkles className="w-4 h-4"/>}
                        {aiLoading ? 'Analysing, this can take a minute...' : 'Generate AI Insights'}
                    </button>
                </div>

                <form onSubmit={handleAnalyzeWithAi} className="flex gap-2">
                    <input
                        type="text"
                        value={aiQuestion}
                        onChange={(e) => setAiQuestion(e.target.value)}
                        placeholder="Optional: Ask about ball speed, player movement, court coverage, or tactics..."
                        className="flex-1 bg-[#0d0d0d] border border-[#393939] focus:border-[#0f62fe] text-xs text-white px-3 py-2.5 outline-none"
                    />
                    <button
                        type="submit"
                        disabled={aiLoading}
                        className="flex items-center gap-1.5 bg-[#262626] hover:bg-[#393939] disabled:opacity-50 text-white text-xs font-medium px-3.5 py-2.5 border border-[#393939] transition-colors"
                    >
                        <Send className="w-3.5 h-3.5"/> Ask
                    </button>
                </form>

                {aiError && (
                    <div className="p-3 bg-[#da1e28]/10 border-l-4 border-[#da1e28] flex items-start gap-2.5 text-xs text-[#f4f4f4]">
                        <AlertCircle className="w-4 h-4 text-[#da1e28] shrink-0 mt-0.5"/>
                        <span>{aiError}</span>
                    </div>
                )}

                {aiResult && (
                    <div className="bg-[#0d0d0d] border border-[#393939] p-4 space-y-3">
                        <div className="flex items-center justify-between text-[10px] text-[#8d8d8d] uppercase tracking-wider border-b border-[#262626] pb-2 flex-wrap gap-2">
                            <span className="text-[#4589ff] font-semibold">Model: {aiResult.model}</span>
                            {aiResult.telemetry_summary && (
                                <span>
                                    Ball frames: {aiResult.telemetry_summary.ball_frames} · Player records: {aiResult.telemetry_summary.player_records} · Events: {aiResult.telemetry_summary.events} · Rallies: {aiResult.telemetry_summary.rallies}
                                </span>
                            )}
                        </div>
                        <div className="text-sm text-[#e0e0e0] whitespace-pre-wrap leading-relaxed">
                            {aiResult.notice && <p className="mb-3 text-amber-300/90">{aiResult.notice}</p>}
                            {renderReport(aiResult.insights)}
                        </div>
                    </div>
                )}
            </div>

            <div className="bg-[#161616] border border-[#393939] p-5">
                <h4 className="text-sm font-semibold text-[#8d8d8d] uppercase tracking-widest mb-4 flex items-center gap-2"><Activity className="w-4 h-4"/> Shot Timeline</h4>
                <div className="relative">
                    {timeline.length===0 ? (
                        <p className="text-xs text-[#525252] py-4 text-center">No shot events recorded for this match.</p>
                    ) : (
                        <>
                            <div className="absolute left-0 right-0 top-3 h-0.5 bg-[#393939]"/>
                            <div className="flex justify-between relative overflow-x-auto gap-1 pb-8">
                                {timeline.map((e,i) => {
                                    const tc = e.type==='Smash / Bandeja'?'#da1e28':e.type==='Lob (Globo)'?'#8a3ffc':'#24a148';
                                    return (
                                        <div key={i} className="flex flex-col items-center gap-1 min-w-[52px] group relative">
                                            <div className="w-3 h-3 rounded-full border-2 border-[#161616] z-10" style={{background:tc}}/>
                                            <div className="text-[8px] text-[#525252] font-mono">{e.ts}m</div>
                                            <div className="text-[8px] font-bold opacity-0 group-hover:opacity-100 transition-opacity absolute top-6 whitespace-nowrap" style={{color:tc}}>{e.player} · {e.type.split(' ')[0]}</div>
                                        </div>
                                    );
                                })}
                            </div>
                        </>
                    )}
                    <div className="flex gap-4 mt-2 text-[10px] text-[#8d8d8d]">
                        {[['#24a148','Groundstroke'],['#8a3ffc','Lob'],['#da1e28','Smash']].map(([c,l]) => (
                            <div key={l} className="flex items-center gap-1.5"><div className="w-2 h-2 rounded-full" style={{background:c}}/> {l}</div>
                        ))}
                    </div>
                </div>
            </div>
        </div>
    );
}
