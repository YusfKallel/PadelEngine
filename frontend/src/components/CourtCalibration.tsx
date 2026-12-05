import React, { useRef } from 'react';
import { Target, RotateCcw, Undo2 } from 'lucide-react';

export interface CalibrationPoint { x: number; y: number; }

export const CORNER_LABELS = [
  'Far Left Corner (Opponent side)',
  'Far Right Corner (Opponent side)',
  'Left Service Intersection (Opp)',
  'Center Service T (Opponent)',
  'Right Service Intersection (Opp)',
  'Left Net Post',
  'Right Net Post',
  'Left Service Intersection (Player)',
  'Center Service T (Player)',
  'Right Service Intersection (Player)',
  'Near Left Corner (Player side)',
  'Near Right Corner (Player side)',
];

interface Props {
  /** CONTROLLED: current list of points owned by parent */
  points    : CalibrationPoint[];
  /** CONTROLLED: parent setter */
  setPoints : React.Dispatch<React.SetStateAction<CalibrationPoint[]>>;
  /** Called once all 12 points are placed */
  onComplete: (pts: CalibrationPoint[]) => void;
  videoWidth : number;
  videoHeight: number;
}

/**
 * Transparent click-capture overlay.
 * State is fully CONTROLLED by the parent (points / setPoints).
 * Must be inside a `position:relative` container.
 */
export default function CourtCalibration({
  points, setPoints, onComplete,
}: Props) {
  const overlayRef = useRef<HTMLDivElement>(null);

  const handleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (points.length >= 12) return;
    const rect = overlayRef.current?.getBoundingClientRect();
    if (!rect) return;
    const next: CalibrationPoint[] = [
      ...points,
      {
        x: (e.clientX - rect.left) / rect.width,
        y: (e.clientY - rect.top)  / rect.height,
      },
    ];
    setPoints(next);
    if (next.length === 12) {
      setTimeout(() => onComplete(next), 300);
    }
  };

  return (
    <div
      ref={overlayRef}
      className="absolute inset-0 cursor-crosshair"
      style={{ zIndex: 30, background: 'rgba(0,0,0,0.10)' }}
      onClick={handleClick}
    >
      {points.map((pt, i) => (
        <div
          key={i}
          className="absolute pointer-events-none"
          style={{
            left     : `${pt.x * 100}%`,
            top      : `${pt.y * 100}%`,
            transform: 'translate(-50%,-50%)',
            zIndex   : 40,
          }}
        >
          <div className="w-5 h-5 rounded-full border-2 border-[#0f62fe] bg-[#0f62fe]/30 flex items-center justify-center">
            <div className="w-2 h-2 rounded-full bg-[#0f62fe]" />
          </div>
          <div
            className="absolute left-6 top-1/2 -translate-y-1/2 bg-[#0f62fe] text-white text-[9px] font-bold px-1 py-0.5 whitespace-nowrap select-none"
            style={{ zIndex: 41 }}
          >
            {i + 1}
          </div>
        </div>
      ))}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// CalibrationStrip — rendered BELOW the 16:9 box in normal doc flow
// ─────────────────────────────────────────────────────────────────────────────
export function CalibrationStrip({
  points,
  onUndo,
  onReset,
}: {
  points : CalibrationPoint[];
  onUndo : () => void;
  onReset: () => void;
}) {
  const done = points.length === 12;

  return (
    <div className="flex-shrink-0 bg-[#0d0d0d] border-t-2 border-t-[#0f62fe] border-b border-x border-[#393939] px-4 py-3 space-y-2">
      {/* header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Target className="w-4 h-4 text-[#0f62fe] flex-shrink-0" />
          <span className="text-xs font-bold tracking-widest text-white uppercase">Court Calibration</span>
          <span className="text-xs text-[#0f62fe] font-mono">{points.length}/12</span>
        </div>
        {points.length > 0 && !done && (
          <div className="flex gap-2">
            <button
              onClick={onUndo}
              className="flex items-center gap-1 text-[10px] text-[#8d8d8d] hover:text-white border border-[#393939] hover:border-[#525252] px-2 py-1 transition-colors"
            >
              <Undo2 className="w-3 h-3" /> Undo
            </button>
            <button
              onClick={onReset}
              className="flex items-center gap-1 text-[10px] text-red-400 border border-red-500/30 px-2 py-1 transition-colors"
            >
              <RotateCcw className="w-3 h-3" /> Reset
            </button>
          </div>
        )}
      </div>

      {/* progress */}
      <div className="flex gap-0.5">
        {Array.from({ length: 12 }).map((_, i) => (
          <div
            key={i}
            className={`h-1.5 flex-1 rounded-sm transition-all duration-150 ${
              i < points.length    ? 'bg-[#0f62fe]'
              : i === points.length ? 'bg-[#0f62fe]/40 animate-pulse'
              : 'bg-[#393939]'
            }`}
          />
        ))}
      </div>

      {/* instruction */}
      {done ? (
        <p className="text-xs text-emerald-400 font-semibold">✓ All 12 points set — proceeding to team positioning…</p>
      ) : (
        <div className="flex items-center gap-3">
          <span className="w-5 h-5 bg-[#0f62fe] text-white text-[10px] font-bold flex items-center justify-center flex-shrink-0 rounded-sm">
            {points.length + 1}
          </span>
          <p className="text-xs text-[#c6c6c6]">
            Click: <strong className="text-white">{CORNER_LABELS[points.length]}</strong>
            <span className="text-[#525252] ml-2">({12 - points.length} remaining)</span>
          </p>
        </div>
      )}
    </div>
  );
}
