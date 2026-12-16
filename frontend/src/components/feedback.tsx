import { CheckCircle2, CircleAlert, Info, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

/* ----------------------------------------------------------------- toasts */
type ToastKind = "success" | "error" | "info";
interface Toast { id: number; kind: ToastKind; text: string }
interface Ctx { toast: (text: string, kind?: ToastKind) => void; announce: (text: string) => void }
const FeedbackContext = createContext<Ctx>({ toast: () => undefined, announce: () => undefined });

export const useFeedback = () => useContext(FeedbackContext);

/** Toasts for action results plus a polite live region for screen-reader announcements. */
export function FeedbackProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [message, setMessage] = useState("");
  const next = useRef(1);

  const dismiss = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const toast = useCallback((text: string, kind: ToastKind = "success") => {
    const id = next.current++;
    setToasts((t) => [...t.slice(-3), { id, kind, text }]);
    window.setTimeout(() => dismiss(id), kind === "error" ? 8000 : 4500);
  }, [dismiss]);
  const announce = useCallback((text: string) => {
    setMessage("");
    window.setTimeout(() => setMessage(text), 60);
  }, []);

  return (
    <FeedbackContext.Provider value={{ toast, announce }}>
      {children}
      <div className="sr-only" role="status" aria-live="polite" aria-atomic="true">{message}</div>
      <div className="pointer-events-none fixed bottom-4 right-4 z-[90] flex w-[360px] max-w-[calc(100vw-2rem)] flex-col gap-2" aria-live="polite">
        {toasts.map((t) => {
          const Icon = t.kind === "success" ? CheckCircle2 : t.kind === "error" ? CircleAlert : Info;
          const c = t.kind === "success" ? "border-ok/40 text-ok" : t.kind === "error" ? "border-bad/40 text-bad" : "border-accent/40 text-accent2";
          return (
            <div key={t.id} role={t.kind === "error" ? "alert" : "status"}
              className={`pointer-events-auto flex items-start gap-2.5 rounded-xl border bg-panel/95 px-3.5 py-3 shadow-2xl shadow-black/50 backdrop-blur animate-slide-in ${c}`}>
              <Icon aria-hidden className="mt-px h-4 w-4 shrink-0" />
              <span className="flex-1 text-fg">{t.text}</span>
              <button type="button" onClick={() => dismiss(t.id)} aria-label="Dismiss notification" className="rounded text-dim hover:text-fg"><X className="h-4 w-4" /></button>
            </div>
          );
        })}
      </div>
    </FeedbackContext.Provider>
  );
}

/* --------------------------------------------------------- confirm dialog */
/** Modal confirmation built on the native <dialog>: focus is trapped, Esc closes, focus returns afterwards. */
export function ConfirmDialog({ open, title, children, confirmLabel, tone = "primary", busy, onConfirm, onClose, extra }: {
  open: boolean; title: string; children: ReactNode; confirmLabel: string; tone?: "primary" | "danger";
  busy?: boolean; onConfirm: () => void; onClose: () => void; extra?: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} onCancel={(e) => { e.preventDefault(); onClose(); }}
      aria-labelledby="confirm-title" className="m-auto w-[460px] max-w-[calc(100vw-2rem)] rounded-2xl border border-line2 bg-panel p-0 text-fg shadow-2xl shadow-black/60">
      <form method="dialog" onSubmit={(e) => { e.preventDefault(); onConfirm(); }}>
        <div className="px-5 pt-5">
          <h2 id="confirm-title" className="text-[16px] font-semibold">{title}</h2>
          <div className="mt-2 text-muted">{children}</div>
          {extra && <div className="mt-3">{extra}</div>}
        </div>
        <div className="mt-5 flex justify-end gap-2 border-t border-line px-5 py-3.5">
          <button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>
          <button type="submit" autoFocus className={tone === "danger" ? "btn bg-bad text-bg hover:brightness-110" : "btn-primary"} disabled={busy}>{confirmLabel}</button>
        </div>
      </form>
    </dialog>
  );
}
