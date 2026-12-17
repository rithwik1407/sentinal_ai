import { useEffect, useRef, useState } from "react";
import { api, type TimelineEvent } from "../services/api";

const EVENT_TYPES = [
  "incident_created", "phase_changed", "plan_created", "llm_request", "llm_decision", "llm_error", "invalid_decision",
  "tool_started", "tool_completed", "tool_failed", "tool_blocked", "limit_reached", "hypotheses",
  "remediation_plan", "approval_requested", "approval_decided", "remediation_executed", "remediation_failed",
  "verification_check", "verification_result", "reinvestigating", "report_generated", "error",
];

export type StreamStatus = "connecting" | "live" | "ended" | "error";

/** Live timeline over Server-Sent Events. EventSource reconnects on its own and sends
 *  Last-Event-ID, so the server replays anything missed. */
export function useIncidentStream(incidentId: string | undefined) {
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [status, setStatus] = useState<StreamStatus>("connecting");
  const seen = useRef<Set<number>>(new Set());

  useEffect(() => {
    if (!incidentId) return;
    setEvents([]);
    seen.current = new Set();
    setStatus("connecting");
    const es = new EventSource(api.streamUrl(incidentId));
    const onEvent = (msg: MessageEvent) => {
      const ev = JSON.parse(msg.data) as TimelineEvent;
      if (seen.current.has(ev.id)) return;
      seen.current.add(ev.id);
      setEvents((prev) => [...prev, ev]);
      setStatus("live");
    };
    EVENT_TYPES.forEach((t) => es.addEventListener(t, onEvent as EventListener));
    es.addEventListener("end", () => { setStatus("ended"); es.close(); });
    es.onopen = () => setStatus("live");
    es.onerror = () => setStatus((s) => (s === "ended" ? s : "error"));
    return () => es.close();
  }, [incidentId]);

  return { events, status };
}
