import React, { useState, useCallback } from 'react';
import { Check, User, Shield, X, Move } from 'lucide-react';

interface PlayerInfo {
  id: string;
  name: string;
  avatarColor?: string;
  photoUrl?: string;
  team?: number;
}

export interface PositionMap {
  nearLeft: string;    // player ID - Team 1 only
  nearRight: string;   // player ID - Team 1 only
  farLeft: string;     // player ID - Team 2 only
  farRight: string;    // player ID - Team 2 only
}

interface Props {
  players: { p1: string; p2: string; p3: string; p4: string };
  playerList: PlayerInfo[];
  onConfirm: (map: PositionMap) => void;
}

type Slot = keyof PositionMap;

interface TeamPlacement {
  team: 1 | 2;
  side: 'near' | 'far';
  assigned: boolean;
}

interface SlotConfig {
  key: Slot;
  label: string;
  team: 1 | 2;
  cx: string;
  cy: string;
  side: 'near' | 'far';
}

const SLOTS: SlotConfig[] = [
  { key: 'nearLeft', label: 'Left', team: 1, cx: '28%', cy: '78%', side: 'near' },
  { key: 'nearRight', label: 'Right', team: 1, cx: '72%', cy: '78%', side: 'near' },
  { key: 'farLeft', label: 'Left', team: 2, cx: '28%', cy: '22%', side: 'far' },
  { key: 'farRight', label: 'Right', team: 2, cx: '72%', cy: '22%', side: 'far' },
];

export default function PlayerPositioningStep({ players, playerList, onConfirm }: Props) {
  // Get player info with team assignment
  // Players p1, p2 = Team 1 (near side)
  // Players p3, p4 = Team 2 (far side)
  const roster = [players.p1, players.p2, players.p3, players.p4]
    .map((id, idx) => {
      const player = playerList.find(p => p.id === id);
      return player ? { ...player, team: idx < 2 ? 1 : 2 } : null;
    })
    .filter(Boolean) as PlayerInfo[];

  const [positions, setPositions] = useState<Partial<PositionMap>>({});
  const [draggedTeam, setDraggedTeam] = useState<1 | 2 | null>(null);
  const [activeTeamConfig, setActiveTeamConfig] = useState<1 | 2 | null>(null);

  // Separate teams
  const team1Players = roster.filter(p => p.team === 1);
  const team2Players = roster.filter(p => p.team === 2);

  // Check which teams are assigned (verify both positions have player IDs)
  const team1Assigned = !!(positions.nearLeft && positions.nearRight && 
                           positions.nearLeft.trim() && positions.nearRight.trim());
  const team2Assigned = !!(positions.farLeft && positions.farRight &&
                           positions.farLeft.trim() && positions.farRight.trim());
  const allFilled = !!(team1Assigned &&team2Assigned);

  // Debug logging
  React.useEffect(() => {
    console.log('[PlayerPositioning] State update:', {
      positions,
      nearLeft: positions.nearLeft ? `✓ ${positions.nearLeft}` : '✗ empty',
      nearRight: positions.nearRight ? `✓ ${positions.nearRight}` : '✗ empty',
      farLeft: positions.farLeft ? `✓ ${positions.farLeft}` : '✗ empty',
      farRight: positions.farRight ? `✓ ${positions.farRight}` : '✗ empty',
      team1Assigned,
      team2Assigned,
      allFilled,
    });
  }, [positions]);

  // Secondary UI: Configure within-team player positions (left vs right)
  const configureTeam = (teamNum: 1 | 2) => {
    if (teamNum === 1 && team1Assigned) setActiveTeamConfig(1);
    if (teamNum === 2 && team2Assigned) setActiveTeamConfig(2);
  };

  const swapTeamPlayers = (teamNum: 1 | 2) => {
    if (teamNum === 1 && team1Assigned) {
      console.log('[PlayerPositioning] Swapping Team 1 players - left/right');
      setPositions(p => ({ ...p, nearLeft: p.nearRight || '', nearRight: p.nearLeft || '' }));
    } else if (teamNum === 2 && team2Assigned) {
      console.log('[PlayerPositioning] Swapping Team 2 players - left/right');
      setPositions(p => ({ ...p, farLeft: p.farRight || '', farRight: p.farLeft || '' }));
    }
  };

  const handleTeamDragStart = (teamNum: 1 | 2) => {
    setDraggedTeam(teamNum);
  };

  const handleTeamDrop = (side: 'near' | 'far') => {
    if (!draggedTeam) return;

    // Enforce: Team 1 → near side, Team 2 → far side
    if (draggedTeam === 1 && side !== 'near') {
      console.warn('❌ Team 1 can only be placed on NEAR side (bottom)');
      return;
    }
    if (draggedTeam === 2 && side !== 'far') {
      console.warn('❌ Team 2 can only be placed on FAR side (top)');
      return;
    }

    const teamPlayers = draggedTeam === 1 ? team1Players : team2Players;
    
    // Validate we have 2 players
    if (teamPlayers.length !== 2) {
      console.error(`[PlayerPositioning] ERROR: Team ${draggedTeam} has ${teamPlayers.length} players, expected 2!`);
      return;
    }

    const p1 = teamPlayers[0].id;
    const p2 = teamPlayers[1].id;

    console.log(`[PlayerPositioning] Team ${draggedTeam} assigned to ${side} side:`, { 
      p1: `${teamPlayers[0].name} (${p1})`,
      p2: `${teamPlayers[1].name} (${p2})`
    });

    if (side === 'near') {
      setPositions(p => ({ ...p, nearLeft: p1, nearRight: p2 }));
    } else {
      setPositions(p => ({ ...p, farLeft: p1, farRight: p2 }));
    }

    setDraggedTeam(null);
    configureTeam(draggedTeam);
  };

  const unassignTeam = (teamNum: 1 | 2) => {
    if (teamNum === 1) {
      setPositions(p => {
        const next = { ...p };
        delete next.nearLeft;
        delete next.nearRight;
        return next;
      });
    } else {
      setPositions(p => {
        const next = { ...p };
        delete next.farLeft;
        delete next.farRight;
        return next;
      });
    }
    setActiveTeamConfig(null);
  };

  const getPlayer = (id?: string) => id ? playerList.find(p => p.id === id) : undefined;

  const renderTeamCard = (teamNum: 1 | 2) => {
    const isTeam1 = teamNum === 1;
    const players = isTeam1 ? team1Players : team2Players;
    const bgColor = isTeam1 ? '#0f62fe' : '#24a148';
    const borderColor = isTeam1 ? 'border-blue-500' : 'border-green-500';
    const assigned = isTeam1 ? team1Assigned : team2Assigned;

    return (
      <div
        key={`team-${teamNum}`}
        draggable={!assigned}
        onDragStart={() => handleTeamDragStart(teamNum)}
        onDragEnd={() => setDraggedTeam(null)}
        className={`
          relative p-3 border-2 transition-all cursor-grab active:cursor-grabbing
          ${assigned 
            ? 'bg-emerald-500/10 border-emerald-500 cursor-pointer hover:bg-emerald-500/20' 
            : `${borderColor} bg-[#1a1a1a] hover:scale-105`
          }
          ${draggedTeam === teamNum ? 'opacity-50 scale-95' : ''}
        `}
        onClick={() => assigned && configureTeam(teamNum)}
      >
        <div className="flex items-center gap-3 mb-2">
          <Shield className={`w-4 h-4 ${isTeam1 ? 'text-blue-400' : 'text-green-400'}`} />
          <span className="text-xs font-bold text-white">TEAM {teamNum}</span>
          {!assigned && <Move className="w-3 h-3 text-[#8d8d8d]" />}
          {assigned && <Check className="w-3 h-3 text-emerald-400 ml-auto" />}
        </div>

        <div className="flex gap-2 items-center">
          {players.map((p, idx) => (
            <div key={p.id} className="relative">
              <div
                className="w-12 h-12 border-2 flex items-center justify-center shadow-lg"
                style={{
                  background: p.avatarColor || bgColor,
                  borderColor: bgColor,
                }}
              >
                {p.photoUrl ? (
                  <img src={p.photoUrl} className="w-full h-full object-cover" alt={p.name} />
                ) : (
                  <span className="text-sm font-bold text-white">{p.name.charAt(0)}</span>
                )}
              </div>
              <span className="text-[8px] text-white font-medium text-center mt-0.5 w-12 truncate">
                {p.name}
              </span>
            </div>
          ))}
        </div>

        {assigned && (
          <button
            onClick={(e) => {
              e.stopPropagation();
              unassignTeam(teamNum);
            }}
            className="mt-2 text-[9px] px-2 py-1 bg-red-500/20 text-red-400 rounded hover:bg-red-500/30 transition-colors"
          >
            Reset Position
          </button>
        )}
      </div>
    );
  };

  const renderTeamPositionInCourt = (teamNum: 1 | 2) => {
    const isTeam1 = teamNum === 1;
    const assigned = isTeam1 ? team1Assigned : team2Assigned;
    const leftSlotId = isTeam1 ? 'nearLeft' : 'farLeft';
    const rightSlotId = isTeam1 ? 'nearRight' : 'farRight';
    const leftPlayerId = positions[leftSlotId];
    const rightPlayerId = positions[rightSlotId];
    const side = isTeam1 ? 'near' : 'far';

    return (
      <div key={`side-${side}`}>
        {assigned ? (
          <div className="flex gap-2 justify-center items-start">
            {[leftPlayerId, rightPlayerId].map((pid, idx) => {
              const p = getPlayer(pid);
              if (!p) return null;
              return (
                <div
                  key={pid}
                  className="flex flex-col items-center gap-1 group cursor-pointer"
                  onClick={() => configureTeam(teamNum)}
                >
                  <div
                    className="w-12 h-12 border-2 flex items-center justify-center shadow-lg group-hover:scale-110 transition-transform"
                    style={{
                      background: p.avatarColor || (isTeam1 ? '#0f62fe' : '#24a148'),
                      borderColor: isTeam1 ? '#0f62fe' : '#24a148',
                    }}
                  >
                    {p.photoUrl ? (
                      <img src={p.photoUrl} className="w-full h-full object-cover" alt="" />
                    ) : (
                      <span className="text-lg font-bold text-white">{p.name.charAt(0)}</span>
                    )}
                  </div>
                  <span className="text-[8px] text-white font-medium text-center max-w-[50px] truncate">
                    {p.name}
                  </span>
                  <span className="text-[7px] text-[#525252]">{idx === 0 ? 'LEFT' : 'RIGHT'}</span>
                </div>
              );
            })}
          </div>
        ) : (
          <div
            onDragOver={e => e.preventDefault()}
            onDrop={() => handleTeamDrop(side)}
            className={`
              w-full h-20 border-2 border-dashed flex items-center justify-center
              transition-all cursor-drop
              ${draggedTeam === teamNum
                ? 'border-emerald-400 bg-emerald-500/20'
                : side === 'near'
                ? 'border-blue-500/40 bg-blue-500/10 hover:border-blue-500/80'
                : 'border-green-500/40 bg-green-500/10 hover:border-green-500/80'
              }
            `}
          >
            <div className="text-center">
              <User className={`w-5 h-5 mx-auto mb-1 ${
                draggedTeam === teamNum ? 'text-emerald-400' : (side === 'near' ? 'text-blue-500/60' : 'text-green-500/60')
              }`} />
              <p className="text-[9px] text-[#8d8d8d]">
                {draggedTeam === teamNum ? 'DROP HERE' : `Drag Team ${teamNum} here`}
              </p>
            </div>
          </div>
        )}
      </div>
    );
  };

  const configModal = activeTeamConfig && (
    <div className="fixed inset-0 bg-black/80 flex items-center justify-center p-4 z-50">
      <div className="bg-[#161616] border border-[#393939] p-6 max-w-md w-full space-y-4">
        <h3 className="text-lg font-bold text-white">
          Team {activeTeamConfig} - Adjust Positions
        </h3>
        <p className="text-xs text-[#8d8d8d]">
          Click the swap button to switch which player is on left vs right
        </p>

        <div className="flex gap-3 justify-center">
          {activeTeamConfig === 1 && [positions.nearLeft, positions.nearRight].map((pid, idx) => {
            const p = getPlayer(pid);
            return (
              <div key={pid} className="text-center">
                <div
                  className="w-16 h-16 border-2 flex items-center justify-center mx-auto mb-2 shadow-lg"
                  style={{
                    background: p?.avatarColor || '#0f62fe',
                    borderColor: '#0f62fe',
                  }}
                >
                  {p?.photoUrl ? (
                    <img src={p.photoUrl} className="w-full h-full object-cover" alt="" />
                  ) : (
                    <span className="text-2xl font-bold text-white">{p?.name.charAt(0)}</span>
                  )}
                </div>
                <span className="text-[9px] font-medium text-white text-center max-w-[70px] block mx-auto truncate">
                  {p?.name}
                </span>
                <span className="text-[8px] text-[#8d8d8d] mt-0.5 block">
                  {'LEFT / RIGHT'[idx === 0 ? 0 : 2]}
                </span>
              </div>
            );
          })}

          {activeTeamConfig === 2 && [positions.farLeft, positions.farRight].map((pid, idx) => {
            const p = getPlayer(pid);
            return (
              <div key={pid} className="text-center">
                <div
                  className="w-16 h-16 border-2 flex items-center justify-center mx-auto mb-2 shadow-lg"
                  style={{
                    background: p?.avatarColor || '#24a148',
                    borderColor: '#24a148',
                  }}
                >
                  {p?.photoUrl ? (
                    <img src={p.photoUrl} className="w-full h-full object-cover" alt="" />
                  ) : (
                    <span className="text-2xl font-bold text-white">{p?.name.charAt(0)}</span>
                  )}
                </div>
                <span className="text-[9px] font-medium text-white text-center max-w-[70px] block mx-auto truncate">
                  {p?.name}
                </span>
                <span className="text-[8px] text-[#8d8d8d] mt-0.5 block">
                  {'LEFT / RIGHT'[idx === 0 ? 0 : 2]}
                </span>
              </div>
            );
          })}
        </div>

        <button
          onClick={() => swapTeamPlayers(activeTeamConfig)}
          className="w-full bg-blue-600 hover:bg-blue-700 text-white py-2 font-medium text-sm transition-colors"
        >
          ⇄ Swap Left / Right
        </button>

        <button
          onClick={() => setActiveTeamConfig(null)}
          className="w-full bg-[#262626] hover:bg-[#323232] text-white py-2 font-medium text-sm transition-colors"
        >
          Done
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen w-full flex items-start justify-center p-4 py-8">
      <div className="w-full max-w-3xl bg-[#161616] border border-[#393939]">
        {/* Header */}
        <div className="bg-[#0f62fe] px-6 py-4" style={{borderRadius: 0}}>
          <h2 className="text-lg font-bold text-white tracking-wider">Team Positioning</h2>
          <p className="text-[#b0c4ff] text-sm mt-0.5">
            Drag each team to their side of the court, then adjust left/right positions
          </p>
        </div>

        <div className="p-6 space-y-6">
          {/* Team Cards - Draggable */}
          <div className="grid grid-cols-2 gap-4">
            {renderTeamCard(1)}
            {renderTeamCard(2)}
          </div>

          {/* Court bird's-eye view */}
          <div className="relative w-full" style={{ aspectRatio: '2/3', maxHeight: 360, margin: '0 auto', maxWidth: 240 }}>
            {/* Court background */}
            <svg viewBox="0 0 100 150" className="absolute inset-0 w-full h-full">
              {/* Near side (Team 1) */}
              <rect x="5" y="75" width="90" height="70" fill="#1a2e3a" stroke="#3a5a6a" strokeWidth="1" />
              {/* Far side (Team 2) */}
              <rect x="5" y="5" width="90" height="70" fill="#1a3a2e" stroke="#3a6a5a" strokeWidth="1" />

              {/* Service lines */}
              <line x1="5" y1="55" x2="95" y2="55" stroke="#4a6a4a" strokeWidth="0.8" />
              <line x1="5" y1="95" x2="95" y2="95" stroke="#4a6a4a" strokeWidth="0.8" />
              {/* Center T */}
              <line x1="50" y1="55" x2="50" y2="95" stroke="#4a6a4a" strokeWidth="0.8" />
              {/* Net */}
              <line x1="5" y1="75" x2="95" y2="75" stroke="#f4f4f4" strokeWidth="1.5" strokeDasharray="2,2" />

              {/* Team labels */}
              <text x="50" y="140" fontSize="4" fill="#0f62fe" textAnchor="middle" fontWeight="bold">
                TEAM 1 - NEAR SIDE
              </text>
              <text x="50" y="15" fontSize="4" fill="#24a148" textAnchor="middle" fontWeight="bold">
                TEAM 2 - FAR SIDE
              </text>
            </svg>

            {/* Positioned teams */}
            <div className="absolute inset-0 flex flex-col justify-between p-4">
              {/* Near side Team 1 positions */}
              <div className="mt-16 px-2">
                {renderTeamPositionInCourt(1)}
              </div>

              {/* Far side Team 2 positions */}
              <div className="mb-20 px-2">
                {renderTeamPositionInCourt(2)}
              </div>
            </div>
          </div>

          {/* Confirm button */}
          <button
            disabled={!allFilled}
            onClick={() => {
              console.log('[PlayerPositioning] Start Match clicked:', { allFilled, positions });
              onConfirm(positions as PositionMap);
            }}
            className="w-full flex items-center justify-center gap-2 bg-emerald-600 hover:bg-emerald-700 disabled:bg-[#262626] disabled:text-[#525252] disabled:cursor-not-allowed text-white p-3 font-bold tracking-widest uppercase transition-colors"
          >
            <Check className="w-4 h-4" />
            {allFilled
              ? 'Start Match Analysis'
              : `${!team1Assigned ? 'Assign Team 1 • ' : ''}${!team2Assigned ? 'Assign Team 2' : ''}`
            }
          </button>

          {/* Instructions */}
          <div className="bg-[#1a1a1a] p-3 border border-[#393939]">
            <p className="text-[9px] text-[#8d8d8d] leading-relaxed">
              <strong className="text-blue-400">Step 1:</strong> Drag <strong className="text-blue-400">Team 1</strong> to the <strong className="text-blue-400">NEAR side</strong> (bottom) and <strong className="text-green-400">Team 2</strong> to the <strong className="text-green-400">FAR side</strong> (top).<br />
              <strong className="text-emerald-400">Step 2:</strong> Click on an assigned team card to swap which player is on left vs right. When all teams are assigned, click <strong>Start Match Analysis</strong>.
            </p>
          </div>
        </div>
      </div>

      {configModal}
    </div>
  );
}
