

interface RadarProps {
    players: any[];
    ball: [number, number] | null;
    ball_3d?: [number, number];
    dimensions?: { width: number; height: number };
}

export default function RadarView({ players, ball, ball_3d, dimensions }: RadarProps) {
    // Padel Court is 20x10 meters. We'll draw it 200x100 for SVG
    const W = 100;
    const H = 200;

    const vW = dimensions?.width || W;
    const vH = dimensions?.height || H;

    return (
        <div className="w-full bg-[#161616] border border-[#525252] p-4 flex flex-col items-center justify-center">
            <h3 className="text-xs font-semibold text-[#c6c6c6] tracking-widest uppercase mb-4 self-start">2D Tactical Radar</h3>

            <svg
                viewBox={`0 0 ${W} ${H}`}
                className="w-full max-w-[200px] bg-[#262626] border-2 border-[#525252] shadow-inner"
            >
                {/* Court Service Lines */}
                <line x1="0" y1="50" x2="100" y2="50" stroke="#525252" strokeWidth="1" />
                <line x1="0" y1="150" x2="100" y2="150" stroke="#525252" strokeWidth="1" />
                {/* Center Line */}
                <line x1="50" y1="50" x2="50" y2="150" stroke="#525252" strokeWidth="1" />
                {/* The Net */}
                <line x1="0" y1="100" x2="100" y2="100" stroke="#f4f4f4" strokeWidth="2" strokeDasharray="2,2" />

                {/* Plot Players */}
                {players.map(p => {
                    const isTeam1 = p.team === 1;

                    // Radar Dimensions: 100 Width (10m) x 200 Height (20m)
                    // pos_3d: [X meters, Y meters]

                    let cx = W / 2;
                    let cy = H / 2;

                    if (p.pos_3d) {
                        // Project 10m x 20m coordinates directly onto 100W x 200H SVG
                        // 1m = 10 units on both axes
                        cx = p.pos_3d[0] * (W / 10.0);
                        cy = p.pos_3d[1] * (H / 20.0);
                    } else {
                        // Fallback (uncalibrated)
                        const cx_orig = p.center ? p.center[0] : (p.bbox[0] + p.bbox[2]) / 2;
                        const cy_orig = p.center ? p.center[1] : (p.bbox[1] + p.bbox[3]) / 2;
                        cx = (cx_orig / vW) * W;
                        cy = (cy_orig / vH) * H;
                    }

                    return (
                        <g key={p.id} className="transition-all duration-300 ease-linear">
                            <circle
                                cx={cx}
                                cy={cy}
                                r="4"
                                fill={isTeam1 ? '#0f62fe' : '#24a148'}
                                stroke="#161616"
                                strokeWidth="1"
                            />
                            <text x={cx + 5} y={cy + 2} fontSize="4" fill="white">{p.id}</text>
                        </g>
                    )
                })}

                {/* Plot Ball */}
                {(ball_3d || ball) && (() => {
                    const bx = ball_3d ? ball_3d[0] * (W / 10.0) : (ball![0] / vW) * W;
                    const by = ball_3d ? ball_3d[1] * (H / 20.0) : (ball![1] / vH) * H;
                    return (
                        <circle
                            cx={bx}
                            cy={by}
                            r="3"
                            fill="#ff832b"
                            className="transition-all duration-100 ease-linear shadow-[0_0_8px_rgba(255,131,43,0.8)] drop-shadow-lg"
                        />
                    );
                })()}
            </svg>
            <div className="flex gap-4 mt-3 text-[10px] text-[#c6c6c6]">
                <div className="flex items-center gap-1"><div className="w-2 h-2 rounded-full bg-[#0f62fe]"></div> T1</div>
                <div className="flex items-center gap-1"><div className="w-2 h-2 rounded-full bg-[#24a148]"></div> T2</div>
            </div>
        </div>
    );
}
