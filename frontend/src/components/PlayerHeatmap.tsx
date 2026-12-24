import React, { useRef, useEffect } from 'react';

interface Props {
  positions: [number, number][];
  // percent of the court: x across (0-100), y along (0 = far end, 100 = near end)
}

function heatToRgb(t: number): [number, number, number] {
  const stops: [number, [number, number, number]][] = [
    [0.00, [0,   0, 128]],
    [0.25, [0, 128, 255]],
    [0.50, [0, 255, 128]],
    [0.75, [255, 255,  0]],
    [1.00, [255,  64,  0]],
  ];
  for (let i = 0; i < stops.length - 1; i++) {
    const [t0, c0] = stops[i];
    const [t1, c1] = stops[i + 1];
    if (t >= t0 && t <= t1) {
      const f = (t - t0) / (t1 - t0);
      return [
        Math.round(c0[0] + f * (c1[0] - c0[0])),
        Math.round(c0[1] + f * (c1[1] - c0[1])),
        Math.round(c0[2] + f * (c1[2] - c0[2])),
      ];
    }
  }
  return [255, 64, 0];
}

const CANVAS_W = 200;  // internal canvas resolution (wide enough for smooth render)
const CANVAS_H = 400;  // court is 10 m x 20 m

export default function PlayerHeatmap({ positions }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const W = CANVAS_W;
    const H = CANVAS_H;

    // Clear
    ctx.clearRect(0, 0, W, H);

    if (positions.length === 0) return;

    const grid   = new Float32Array(W * H);
    const RADIUS = 16;
    const SIGMA  = RADIUS / 2.5;

    for (const [px, py] of positions) {
      // px ∈ [0,100], py ∈ [0,100] percent of the court → map to canvas
      const cx = (px / 100) * W;
      const cy = (py / 100) * H;

      const x0 = Math.max(0, Math.floor(cx - RADIUS));
      const x1 = Math.min(W - 1, Math.ceil(cx + RADIUS));
      const y0 = Math.max(0, Math.floor(cy - RADIUS));
      const y1 = Math.min(H - 1, Math.ceil(cy + RADIUS));

      for (let gx = x0; gx <= x1; gx++) {
        for (let gy = y0; gy <= y1; gy++) {
          const d2 = (gx - cx) ** 2 + (gy - cy) ** 2;
          grid[gy * W + gx] += Math.exp(-d2 / (2 * SIGMA * SIGMA));
        }
      }
    }

    let maxVal = 0;
    for (let i = 0; i < grid.length; i++) if (grid[i] > maxVal) maxVal = grid[i];
    if (maxVal === 0) return;

    const img = ctx.createImageData(W, H);
    for (let i = 0; i < grid.length; i++) {
      const t = grid[i] / maxVal;
      if (t < 0.04) { img.data[i * 4 + 3] = 0; continue; }
      const [r, g, b] = heatToRgb(t);
      img.data[i * 4 + 0] = r;
      img.data[i * 4 + 1] = g;
      img.data[i * 4 + 2] = b;
      img.data[i * 4 + 3] = Math.round(t * 210);
    }
    ctx.putImageData(img, 0, 0);
  }, [positions]);

  return (
    <div className="relative w-full bg-[#0a0f0a] border border-[#262626]" style={{ aspectRatio: `${CANVAS_W}/${CANVAS_H}` }}>
      {/* Court outline SVG */}
      <svg
        viewBox={`0 0 ${CANVAS_W} ${CANVAS_H}`}
        className="absolute inset-0 w-full h-full pointer-events-none"
        style={{ zIndex: 1 }}
      >
        {/* outer boundary */}
        <rect x="1" y="1" width={CANVAS_W-2} height={CANVAS_H-2} fill="none" stroke="#1a3a1a" strokeWidth="1.5" />
        {/* service lines */}
        <line x1="0" y1={CANVAS_H*0.1525} x2={CANVAS_W} y2={CANVAS_H*0.1525} stroke="#1a3a1a" strokeWidth="0.8" />
        <line x1="0" y1={CANVAS_H*0.8475} x2={CANVAS_W} y2={CANVAS_H*0.8475} stroke="#1a3a1a" strokeWidth="0.8" />
        {/* centre T */}
        <line x1={CANVAS_W/2} y1={CANVAS_H*0.1525} x2={CANVAS_W/2} y2={CANVAS_H*0.8475} stroke="#1a3a1a" strokeWidth="0.8" />
        {/* net */}
        <line x1="0" y1={CANVAS_H/2} x2={CANVAS_W} y2={CANVAS_H/2} stroke="#2a5a2a" strokeWidth="1.2" strokeDasharray="4,3" />
      </svg>

      {/* Heatmap canvas */}
      <canvas
        ref={canvasRef}
        width={CANVAS_W}
        height={CANVAS_H}
        className="absolute inset-0 w-full h-full"
        style={{ zIndex: 2, imageRendering: 'pixelated' }}
      />

      {/* "collecting" placeholder */}
      {positions.length < 3 && (
        <div
          className="absolute inset-0 flex items-center justify-center text-[9px] text-[#525252]"
          style={{ zIndex: 3 }}
        >
          Collecting…
        </div>
      )}
    </div>
  );
}
