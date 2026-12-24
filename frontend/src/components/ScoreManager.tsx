import React, { useState, useCallback, useEffect } from 'react';
import { Plus, Minus, RotateCcw, Trophy } from 'lucide-react';

interface SetScore { t1: number; t2: number }

/** A point the video analysis thinks was won. It can be wrong: walls, net cords
 *  and hidden bounces are hard to judge from one camera. */
export interface PointHint { id: string; team: 1 | 2; reason?: string; time?: number }

interface Props {
  team1Name?: string;
  team2Name?: string;
  hints?: PointHint[];
  onHintDone?: (id: string) => void;
  onScoreChange?: (score: { sets: SetScore[]; currentGame: [string, string] }) => void;
}

// Standard padel scoring: 0 -> 15 -> 30 -> 40 -> Adv -> Game / Deuce handling
const POINT_SEQUENCE = ['0', '15', '30', '40'];

function nextPoint(current: string, opp: string): { next: string; winGame: boolean; nextOpp: string } {
  if (current === 'Adv') return { next: '0', winGame: true, nextOpp: '0' };
  if (opp === 'Adv') return { next: '40', winGame: false, nextOpp: '40' };  // back to deuce
  const idx = POINT_SEQUENCE.indexOf(current);
  if (idx === 3 && opp === '40') return { next: 'Adv', winGame: false, nextOpp: '40' }; // Deuce → Adv
  if (idx === 3) return { next: '0', winGame: true, nextOpp: '0' };  // Game (no deuce)
  return { next: POINT_SEQUENCE[idx + 1], winGame: false, nextOpp: opp };
}

export default function ScoreManager({ team1Name = 'Team 1', team2Name = 'Team 2', hints = [], onHintDone, onScoreChange }: Props) {
  const [sets, setSets] = useState<SetScore[]>([]);
  const [currentSet, setCurrentSet] = useState<SetScore>({ t1: 0, t2: 0 });
  const [p1, setP1] = useState('0');   // game points T1
  const [p2, setP2] = useState('0');   // game points T2
  const [matchOver, setMatchOver] = useState(false);
  const [winner, setWinner] = useState('');

  const setsWonT1 = sets.filter(s => s.t1 > s.t2).length;
  const setsWonT2 = sets.filter(s => s.t2 > s.t1).length;

  const checkSetWin = useCallback((t1Games: number, t2Games: number): 1 | 2 | null => {
    if (t1Games >= 6 && t1Games - t2Games >= 2) return 1;
    if (t2Games >= 6 && t2Games - t1Games >= 2) return 2;
    if (t1Games === 7) return 1;  // Tiebreak
    if (t2Games === 7) return 2;
    return null;
  }, []);

  const awardGame = useCallback((team: 1 | 2) => {
    if (matchOver) return;
    setCurrentSet(prev => {
      const newT1 = team === 1 ? prev.t1 + 1 : prev.t1;
      const newT2 = team === 2 ? prev.t2 + 1 : prev.t2;
      const setWinnerId = checkSetWin(newT1, newT2);
      if (setWinnerId) {
        const newSets = [...sets, { t1: newT1, t2: newT2 }];
        setSets(newSets);
        const w1 = newSets.filter(s => s.t1 > s.t2).length;
        const w2 = newSets.filter(s => s.t2 > s.t1).length;
        if (w1 === 2) { setMatchOver(true); setWinner(team1Name); }
        else if (w2 === 2) { setMatchOver(true); setWinner(team2Name); }
        return { t1: 0, t2: 0 };
      }
      return { t1: newT1, t2: newT2 };
    });
    setP1('0'); setP2('0');
  }, [sets, matchOver, checkSetWin, team1Name, team2Name]);

  const addPoint = useCallback((team: 1 | 2) => {
    if (matchOver) return;
    if (currentSet.t1 === 6 && currentSet.t2 === 6) {            // tie-break: 1, 2, 3 … to 7
      const a = Number(p1) + (team === 1 ? 1 : 0), b = Number(p2) + (team === 2 ? 1 : 0);
      if (Math.max(a, b) >= 7 && Math.abs(a - b) >= 2) awardGame(team);
      else { setP1(String(a)); setP2(String(b)); }
      return;
    }
    if (team === 1) {
      const { next, winGame, nextOpp } = nextPoint(p1, p2);
      if (winGame) { awardGame(1); }
      else { setP1(next); setP2(nextOpp); }
    } else {
      const { next, winGame, nextOpp } = nextPoint(p2, p1);
      if (winGame) { awardGame(2); }
      else { setP2(next); setP1(nextOpp); }
    }
  }, [p1, p2, currentSet, matchOver, awardGame]);

  // ── points suggested by the analysis ──
  const [auto, setAuto] = useState(false);
  const hint = hints[0];
  useEffect(() => {
    if (auto && hint) { addPoint(hint.team); onHintDone?.(hint.id); }
  }, [auto, hint, addPoint, onHintDone]);
  useEffect(() => {
    onScoreChange?.({
      sets: matchOver || (!currentSet.t1 && !currentSet.t2) ? sets : [...sets, currentSet],
      currentGame: [p1, p2],
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sets, currentSet, p1, p2, matchOver]);

  const resetMatch = () => {
    setSets([]); setCurrentSet({ t1: 0, t2: 0 });
    setP1('0'); setP2('0'); setMatchOver(false); setWinner('');
  };

  return (
    <div className="w-full bg-[#161616] border border-[#525252] flex flex-col">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-[#393939]">
        <h3 className="text-xs font-semibold text-[#c6c6c6] tracking-widest uppercase flex items-center gap-2">
          <Trophy className="w-3.5 h-3.5 text-amber-400" /> Live Score
          <label className="flex items-center gap-1 text-[9px] text-[#8d8d8d] normal-case tracking-normal cursor-pointer"
            title="Count the points suggested by the analysis without asking">
            <input type="checkbox" checked={auto} onChange={e => setAuto(e.target.checked)} /> auto
          </label>
        </h3>
        <button onClick={resetMatch} className="text-[#525252] hover:text-[#c6c6c6] transition-colors">
          <RotateCcw className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* Match winner overlay */}
      {matchOver && (
        <div className="p-4 bg-emerald-900/40 border-b border-emerald-500/30 text-center">
          <p className="text-emerald-400 font-bold text-sm tracking-wider">🏆 {winner} Wins!</p>
        </div>
      )}

      {hint && !auto && !matchOver && (
        <div className="px-3 py-2 bg-[#0f62fe]/10 border-b border-[#0f62fe]/30 flex items-center gap-2 text-[11px] text-white">
          <span className="flex-1">
            Point {hint.team === 1 ? team1Name : team2Name}?
            {hint.time != null && <span className="text-[#8d8d8d]"> {Math.floor(hint.time / 60)}:{String(Math.floor(hint.time % 60)).padStart(2, '0')}</span>}
            {hints.length > 1 && <span className="text-[#8d8d8d]"> +{hints.length - 1}</span>}
          </span>
          <button onClick={() => { addPoint(hint.team); onHintDone?.(hint.id); }} className="px-2 py-0.5 bg-emerald-600 font-bold">Yes</button>
          <button onClick={() => { addPoint(hint.team === 1 ? 2 : 1); onHintDone?.(hint.id); }} className="px-2 py-0.5 bg-[#393939]">Other team</button>
          <button onClick={() => onHintDone?.(hint.id)} className="px-2 py-0.5 text-[#8d8d8d]">Skip</button>
        </div>
      )}

      {/* Main scoreboard */}
      <div className="grid grid-cols-2 divide-x divide-[#393939]">
        {[{ name: team1Name, sets: setsWonT1, game: currentSet.t1, pts: p1, addPt: () => addPoint(1), color: '#0f62fe' },
          { name: team2Name, sets: setsWonT2, game: currentSet.t2, pts: p2, addPt: () => addPoint(2), color: '#24a148' }
        ].map((t, i) => (
          <div key={i} className="p-4 flex flex-col items-center gap-1">
            <p className="text-[10px] font-semibold text-[#8d8d8d] uppercase tracking-widest truncate max-w-full">{t.name}</p>
            {/* Sets won */}
            <div className="flex gap-1 my-1">
              {Array.from({ length: 2 }).map((_, j) => (
                <div key={j} className={`w-2 h-2 rounded-full ${j < t.sets ? '' : 'bg-[#393939]'}`}
                  style={j < t.sets ? { background: t.color } : {}} />
              ))}
            </div>
            {/* Game score (big) */}
            <div className="text-5xl font-black text-white tabular-nums">{t.game}</div>
            {/* Point indicator */}
            <div className="text-lg font-bold tabular-nums" style={{ color: t.color }}>{t.pts}</div>
            {/* +1 Point button */}
            <button
              onClick={t.addPt}
              disabled={matchOver}
              className="mt-2 flex items-center gap-1 px-4 py-1.5 text-[11px] font-bold text-white border transition-colors disabled:opacity-30"
              style={{ borderColor: t.color, background: `${t.color}22` }}
              onMouseEnter={e => !matchOver && (e.currentTarget.style.background = `${t.color}44`)}
              onMouseLeave={e => (e.currentTarget.style.background = `${t.color}22`)}
            >
              <Plus className="w-3 h-3" /> Point
            </button>
          </div>
        ))}
      </div>

      {/* Set history */}
      {sets.length > 0 && (
        <div className="border-t border-[#393939] px-4 py-3">
          <p className="text-[10px] text-[#525252] uppercase tracking-wider mb-2">Set History</p>
          <div className="space-y-1">
            {sets.map((s, i) => (
              <div key={i} className="flex items-center justify-between text-xs">
                <span className="text-[#8d8d8d] font-mono">Set {i + 1}</span>
                <div className="flex gap-4">
                  <span className={`font-bold tabular-nums ${s.t1 > s.t2 ? 'text-[#4589ff]' : 'text-[#8d8d8d]'}`}>{s.t1}</span>
                  <span className="text-[#393939]">—</span>
                  <span className={`font-bold tabular-nums ${s.t2 > s.t1 ? 'text-[#42be65]' : 'text-[#8d8d8d]'}`}>{s.t2}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Current set games */}
      <div className="border-t border-[#393939] px-4 py-2 flex justify-between items-center">
        <span className="text-[10px] text-[#525252] uppercase tracking-wider">Current Set Games</span>
        <span className="font-mono text-sm text-white font-bold">{currentSet.t1} — {currentSet.t2}</span>
      </div>
    </div>
  );
}
