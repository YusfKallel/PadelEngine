import { useEffect, useState } from 'react';
import { Trophy, Pencil, Check, X } from 'lucide-react';

interface SetScore { t1: number; t2: number }

/** The score as counted by the analysis (backend/app/cv/scoring.py). */
export interface AutoScore {
  sets: SetScore[];
  currentSet: SetScore;
  p1: string;
  p2: string;
  tieBreak?: boolean;
  matchOver?: boolean;
  winnerTeam?: 1 | 2 | null;
  serving?: 1 | 2;
  /** the next point decides the game */
  decidingPoint?: 'golden' | 'star' | null;
  confidence?: number;
}

interface Props {
  team1Name?: string;
  team2Name?: string;
  auto: AutoScore | null;
  /** set while the match is being analysed: corrections go to the counter */
  matchId: string | null;
  onCorrected: (s: AutoScore) => void;
  onScoreChange?: (score: { sets: SetScore[]; currentGame: [string, string] }) => void;
}

const START: AutoScore = { sets: [], currentSet: { t1: 0, t2: 0 }, p1: '0', p2: '0' };
const POINTS = ['0', '15', '30', '40', 'Adv'];
const API = (import.meta as any).env?.VITE_API_URL || 'http://localhost:8000/api/v1';

export default function ScoreManager({ team1Name = 'Team 1', team2Name = 'Team 2', auto, matchId, onCorrected, onScoreChange }: Props) {
  const score = auto ?? START;
  const [edit, setEdit] = useState<AutoScore | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    const cur = score.currentSet;
    onScoreChange?.({
      sets: score.matchOver || (!cur.t1 && !cur.t2) ? score.sets : [...score.sets, cur],
      currentGame: [score.p1, score.p2],
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auto]);

  const save = async () => {
    if (!edit) return;
    setError('');
    if (matchId) {
      try {
        const res = await fetch(`${API}/matches/${matchId}/live-score`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${localStorage.getItem('token') || ''}` },
          body: JSON.stringify({ sets: edit.sets, currentSet: edit.currentSet, p1: edit.p1, p2: edit.p2 }),
        });
        if (!res.ok && res.status !== 409) throw new Error();
        onCorrected(res.ok ? await res.json() : { ...edit, confidence: 1 });
      } catch {
        setError('Could not save the score. Try again.');
        return;
      }
    } else {
      onCorrected({ ...edit, confidence: 1 });
    }
    setEdit(null);
  };

  const won = (t: 1 | 2) => score.sets.filter(s => (t === 1 ? s.t1 > s.t2 : s.t2 > s.t1)).length;
  const tieBreak = (s: AutoScore) => s.currentSet.t1 === 6 && s.currentSet.t2 === 6;
  const teams = [
    { t: 1 as const, name: team1Name, game: score.currentSet.t1, pts: score.p1, color: '#4589ff' },
    { t: 2 as const, name: team2Name, game: score.currentSet.t2, pts: score.p2, color: '#42be65' },
  ];
  const unsure = auto != null && (auto.confidence ?? 1) < 0.5;
  const box = 'w-full bg-[#0d0d0d] border border-[#525252] text-white text-center text-sm py-1';

  return (
    <div className="w-full bg-[#161616] border border-[#525252] flex flex-col">
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-[#393939]">
        <h3 className="text-xs font-semibold text-[#c6c6c6] tracking-widest uppercase flex items-center gap-2">
          <Trophy className="w-3.5 h-3.5 text-amber-400" /> Live Score
        </h3>
        <button onClick={() => { setError(''); setEdit(edit ? null : JSON.parse(JSON.stringify(score))); }}
          aria-label="Correct the score" title="Correct the score" className="text-[#8d8d8d] hover:text-white">
          {edit ? <X className="w-3.5 h-3.5" /> : <Pencil className="w-3.5 h-3.5" />}
        </button>
      </div>

      {score.matchOver && (
        <div className="p-3 bg-emerald-900/40 border-b border-emerald-500/30 text-center text-emerald-400 font-bold text-sm">
          {score.winnerTeam === 1 ? team1Name : team2Name} wins
        </div>
      )}

      {!edit && !score.matchOver && score.decidingPoint && (
        <div className="py-1.5 border-b border-[#393939] text-center text-[#d8ff3d] font-bold text-[11px]">
          {score.decidingPoint === 'star' ? 'Star point' : 'Golden point'}: next point wins the game
        </div>
      )}

      {edit ? (
        <div className="p-3 space-y-2">
          <div className="grid grid-cols-2 gap-3">
            {([1, 2] as const).map(t => {
              const k = t === 1 ? 't1' : 't2', p = t === 1 ? 'p1' : 'p2';
              return (
                <div key={t} className="space-y-1.5">
                  <p className="text-[10px] text-[#8d8d8d] uppercase truncate">{t === 1 ? team1Name : team2Name}</p>
                  {edit.sets.map((s, i) => (
                    <label key={i} className="block text-[10px] text-[#8d8d8d]">Set {i + 1}
                      <input type="number" min={0} max={7} value={s[k]} className={box}
                        onChange={e => setEdit({ ...edit, sets: edit.sets.map((x, j) => (j === i ? { ...x, [k]: +e.target.value } : x)) })} />
                    </label>
                  ))}
                  <label className="block text-[10px] text-[#8d8d8d]">Games
                    <input type="number" min={0} max={6} value={edit.currentSet[k]} className={box}
                      onChange={e => setEdit({ ...edit, p1: '0', p2: '0', currentSet: { ...edit.currentSet, [k]: Math.min(6, Math.max(0, +e.target.value)) } })} />
                  </label>
                  <label className="block text-[10px] text-[#8d8d8d]">Points
                    {tieBreak(edit)
                      ? <input type="number" min={0} value={edit[p]} className={box} onChange={e => setEdit({ ...edit, [p]: String(Math.max(0, +e.target.value)) })} />
                      : <select value={edit[p]} className={box} onChange={e => setEdit({ ...edit, [p]: e.target.value })}>
                          {POINTS.map(v => <option key={v}>{v}</option>)}
                        </select>}
                  </label>
                </div>
              );
            })}
          </div>
          <div className="flex gap-2">
            {edit.sets.length < 2 && <button className="flex-1 text-[11px] py-1.5 border border-[#525252] text-[#c6c6c6]"
              onClick={() => setEdit({ ...edit, sets: [...edit.sets, { t1: 6, t2: 0 }], currentSet: { t1: 0, t2: 0 }, p1: '0', p2: '0' })}>Add set</button>}
            {edit.sets.length > 0 && <button className="flex-1 text-[11px] py-1.5 border border-[#525252] text-[#c6c6c6]"
              onClick={() => setEdit({ ...edit, sets: edit.sets.slice(0, -1) })}>Remove set</button>}
            <button onClick={save} className="flex-1 text-[11px] py-1.5 bg-[#0f62fe] text-white font-bold flex items-center justify-center gap-1">
              <Check className="w-3 h-3" /> Save
            </button>
          </div>
          {error && <p className="text-[11px] text-red-400">{error}</p>}
        </div>
      ) : (
        <div className="grid grid-cols-2 divide-x divide-[#393939]">
          {teams.map(x => (
            <div key={x.t} className="p-4 flex flex-col items-center gap-1">
              <p className="text-[10px] font-semibold text-[#8d8d8d] uppercase tracking-widest truncate max-w-full flex items-center gap-1">
                {x.name}{auto && score.serving === x.t && !score.matchOver && <span title="Serving" className="w-1.5 h-1.5 rounded-full bg-[#d8ff3d] inline-block" />}
              </p>
              <div className="flex gap-1 my-1">
                {[0, 1].map(j => (
                  <div key={j} className={`w-2 h-2 rounded-full ${j < won(x.t) ? '' : 'bg-[#393939]'}`} style={j < won(x.t) ? { background: x.color } : {}} />
                ))}
              </div>
              <div className="text-5xl font-black text-white tabular-nums">{x.game}</div>
              <div className="text-lg font-bold tabular-nums" style={{ color: x.color }}>{x.pts}</div>
            </div>
          ))}
        </div>
      )}

      {score.sets.length > 0 && !edit && (
        <div className="border-t border-[#393939] px-4 py-2 flex gap-3 justify-center text-xs font-mono text-[#c6c6c6]">
          {score.sets.map((s, i) => <span key={i}>{s.t1}-{s.t2}</span>)}
        </div>
      )}
      <p className="border-t border-[#393939] px-3 py-1.5 text-[10px] text-[#8d8d8d]">
        {!auto ? 'Counted automatically. The first point appears at the next serve.'
          : unsure ? 'Counted automatically, not certain right now.' : 'Counted automatically.'}
      </p>
    </div>
  );
}
