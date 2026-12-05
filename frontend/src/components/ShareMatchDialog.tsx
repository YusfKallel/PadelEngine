/**
 * ShareMatchDialog
 * ------------------------------------------------------------------
 * Modal that appears after a club manager clicks Stop + Save on a live
 * match. Lets them pick which players receive the post-match report
 * by email and add optional extra recipients.
 *
 * Backend call: POST {API}/matches/{id}/share-report
 *   body: { recipients: string[], include_members: bool, subject?, note? }
 */
import { useMemo, useState } from "react";
import { Mail, X, Check, Send, Loader2, AlertCircle, Eye } from "lucide-react";

const API_URL = "http://localhost:8000/api/v1";

export interface SharePlayer {
  id: string;
  name: string;
  email?: string | null;
  team?: number;
}

interface Props {
  matchId: string;
  matchTitle?: string;
  players: SharePlayer[];
  onClose: () => void;
  onDone?: (res: { delivered: boolean; recipients: string[]; dry_run?: boolean }) => void;
}

export default function ShareMatchDialog({
  matchId, matchTitle = "your match", players, onClose, onDone,
}: Props) {
  // Pre-select every player that has an email on file
  const [selected, setSelected] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(players.map(p => [p.id, !!p.email]))
  );
  const [extraRecipients, setExtraRecipients] = useState("");
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<null | { delivered: boolean; dry_run?: boolean; recipients: string[] }>(null);

  const includedEmails = useMemo(() => {
    const ids = Object.keys(selected).filter(id => selected[id]);
    const emails = ids
      .map(id => players.find(p => p.id === id)?.email)
      .filter((x): x is string => !!x && x.includes("@"));
    const extras = extraRecipients
      .split(/[\s,;]+/)
      .map(s => s.trim())
      .filter(s => s && s.includes("@"));
    return Array.from(new Set([...emails, ...extras]));
  }, [selected, players, extraRecipients]);

  const toggle = (id: string) => setSelected(s => ({ ...s, [id]: !s[id] }));

  const handleSend = async () => {
    setSending(true); setError(null);
    try {
      const token = localStorage.getItem("token") || "";
      const res = await fetch(`${API_URL}/matches/${matchId}/share-report`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          recipients: includedEmails,
          include_members: true,
          note: note || undefined,
        }),
      });
      if (!res.ok) {
        const txt = await res.text();
        throw new Error(`${res.status}: ${txt || res.statusText}`);
      }
      const json = await res.json();
      setDone({
        delivered: !!json.delivered,
        dry_run: !!json.dry_run,
        recipients: json.recipients || includedEmails,
      });
      onDone?.(json);
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setSending(false);
    }
  };

  const openPreview = () => {
    const token = localStorage.getItem("token") || "";
    // Open in new tab — adds bearer via query fallback only if endpoint allows.
    // Most browsers won't let us set headers on window.open; endpoint is
    // token-authed so preview is best from within the app iframe anyway.
    const url = `${API_URL}/matches/${matchId}/report.html${token ? `?_t=${Date.now()}` : ""}`;
    window.open(url, "_blank", "noopener,noreferrer");
    void token; // silence unused var warning
  };

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/70 backdrop-blur-sm"
         onClick={onClose}>
      <div
        className="bg-[#161616] border border-[#393939] rounded-lg shadow-2xl w-full max-w-md mx-4
                   text-white"
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-5 py-4 border-b border-[#262626] flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2">
              <Mail size={18} className="text-[#78a9ff]" />
              <h3 className="text-base font-semibold">Share match report</h3>
            </div>
            <p className="text-xs text-[#8d8d8d] mt-0.5">{matchTitle}</p>
          </div>
          <button onClick={onClose} className="text-[#8d8d8d] hover:text-white">
            <X size={18} />
          </button>
        </div>

        {!done && (
          <>
            {/* Recipients */}
            <div className="px-5 py-4">
              <label className="block text-xs text-[#8d8d8d] uppercase tracking-wider mb-2">
                Players ({players.length})
              </label>
              <div className="space-y-2 max-h-44 overflow-y-auto pr-1">
                {players.length === 0 && (
                  <div className="text-sm text-[#8d8d8d] italic">No players attached.</div>
                )}
                {players.map(p => {
                  const hasEmail = !!p.email;
                  const isOn = !!selected[p.id];
                  return (
                    <label key={p.id}
                           className={`flex items-center gap-3 px-3 py-2 rounded border
                             ${isOn ? "bg-[#0f62fe22] border-[#0f62fe]" : "bg-[#0d0d0d] border-[#262626]"}
                             ${hasEmail ? "cursor-pointer" : "cursor-not-allowed opacity-50"}`}>
                      <input
                        type="checkbox"
                        disabled={!hasEmail}
                        checked={isOn}
                        onChange={() => toggle(p.id)}
                        className="h-4 w-4 accent-[#0f62fe]"
                      />
                      <div className="flex-1 min-w-0">
                        <div className="text-sm truncate">{p.name}</div>
                        <div className="text-xs text-[#8d8d8d] truncate">
                          {p.email || "(no email on file)"}
                        </div>
                      </div>
                      {p.team && (
                        <span className={`text-[10px] px-1.5 py-0.5 rounded
                          ${p.team === 1 ? "text-[#78a9ff] bg-[#0f62fe22]" : "text-[#42be65] bg-[#42be6522]"}`}>
                          T{p.team}
                        </span>
                      )}
                    </label>
                  );
                })}
              </div>

              <label className="block text-xs text-[#8d8d8d] uppercase tracking-wider mt-5 mb-2">
                Extra recipients
              </label>
              <input
                type="text"
                value={extraRecipients}
                onChange={e => setExtraRecipients(e.target.value)}
                placeholder="coach@club.com, assistant@club.com"
                className="w-full bg-[#0d0d0d] border border-[#393939] rounded px-3 py-2
                           text-sm placeholder-[#525252] focus:outline-none focus:border-[#0f62fe]"
              />

              <label className="block text-xs text-[#8d8d8d] uppercase tracking-wider mt-4 mb-2">
                Note (optional)
              </label>
              <textarea
                rows={2}
                value={note}
                onChange={e => setNote(e.target.value)}
                placeholder="Great match today — here are your stats."
                className="w-full bg-[#0d0d0d] border border-[#393939] rounded px-3 py-2
                           text-sm placeholder-[#525252] focus:outline-none focus:border-[#0f62fe]
                           resize-none"
              />

              <div className="text-xs text-[#8d8d8d] mt-3">
                Will send to <span className="text-white font-medium">{includedEmails.length}</span> recipient
                {includedEmails.length === 1 ? "" : "s"}.
              </div>

              {error && (
                <div className="mt-3 flex items-start gap-2 p-2 rounded bg-[#da1e2822] border border-[#da1e28] text-xs">
                  <AlertCircle size={14} className="text-[#da1e28] mt-0.5" />
                  <span>{error}</span>
                </div>
              )}
            </div>

            {/* Footer */}
            <div className="px-5 py-4 border-t border-[#262626] flex items-center justify-between gap-2">
              <button
                onClick={openPreview}
                className="text-xs text-[#78a9ff] hover:text-white flex items-center gap-1"
              >
                <Eye size={14} /> Preview
              </button>
              <div className="flex gap-2">
                <button
                  onClick={onClose}
                  className="px-3 py-1.5 text-sm rounded border border-[#393939] hover:bg-[#262626]"
                >
                  Skip
                </button>
                <button
                  onClick={handleSend}
                  disabled={sending || includedEmails.length === 0}
                  className="px-4 py-1.5 text-sm font-medium rounded bg-[#0f62fe] hover:bg-[#0353e9]
                             flex items-center gap-1.5 disabled:bg-[#525252] disabled:cursor-not-allowed"
                >
                  {sending ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
                  {sending ? "Sending…" : "Send report"}
                </button>
              </div>
            </div>
          </>
        )}

        {/* Confirmation */}
        {done && (
          <div className="px-5 py-6 text-center">
            <div className="inline-flex items-center justify-center w-11 h-11 rounded-full
                            bg-[#24a14833] text-[#42be65] mb-3">
              <Check size={22} />
            </div>
            <h4 className="text-base font-semibold mb-1">
              {done.delivered ? "Report sent" : done.dry_run ? "Report queued" : "Saved"}
            </h4>
            <p className="text-xs text-[#8d8d8d] mb-4">
              {done.delivered
                ? `Delivered to ${done.recipients.length} recipient${done.recipients.length === 1 ? "" : "s"}.`
                : done.dry_run
                ? "Email is in dry-run mode (SMTP not configured yet). Recipients were logged."
                : "Your match report is ready in the match detail view."}
            </p>
            <button onClick={onClose}
                    className="px-4 py-1.5 text-sm rounded bg-[#0f62fe] hover:bg-[#0353e9]">
              Done
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
