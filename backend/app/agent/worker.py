"""Background execution. Agent runs execute on a small thread pool so API requests return
immediately; a per-incident lock guarantees one active run per incident. The runtime persists all
state, so this in-process worker can be swapped for a Redis-backed queue (RQ/Celery/Arq) by
calling the same `runtime.start` / `runtime.resume` entry points from that worker."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from app.agent.runtime import AgentRuntime
from app.agent.state import Phase

log = logging.getLogger("sentinel.worker")


class AgentWorker:
    def __init__(self, runtime: AgentRuntime, threads: int = 4) -> None:
        self.runtime = runtime
        self._pool = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="agent")
        self._running: set[str] = set()
        self._lock = threading.Lock()

    def is_running(self, incident_id: str) -> bool:
        with self._lock:
            return incident_id in self._running

    def submit_start(self, incident_id: str) -> Future | None:
        return self._submit(incident_id, self.runtime.start)

    def submit_resume(self, incident_id: str) -> Future | None:
        return self._submit(incident_id, self.runtime.resume)

    def submit_resume_when_free(self, incident_id: str, timeout: float = 60.0) -> None:
        """Resume as soon as no other run holds the incident (e.g. it is still saving its pause)."""
        if self.submit_resume(incident_id) is not None:
            return

        def retry() -> None:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                time.sleep(0.5)
                if self.submit_resume(incident_id) is not None:
                    return
            log.error("could not resume incident %s: still busy", incident_id)

        threading.Thread(target=retry, daemon=True, name=f"resume-{incident_id}").start()

    def _submit(self, incident_id: str, fn) -> Future | None:
        with self._lock:
            if incident_id in self._running:
                return None
            self._running.add(incident_id)
        return self._pool.submit(self._run, incident_id, fn)

    def _run(self, incident_id: str, fn) -> None:
        try:
            fn(incident_id)
        except Exception as exc:
            log.exception("agent run failed", extra={"incident_id": incident_id})
            try:
                repo = self.runtime.repo
                state = repo.load_state(incident_id)
                state.phase = Phase.FAILED
                state.current_step = "internal error"
                state.notes.append(f"Agent run crashed: {type(exc).__name__}: {exc}")
                repo.save_state(state)
                repo.add_event(incident_id, "error", f"Agent run failed: {exc}", {"error": str(exc)})
            except Exception:
                log.exception("could not record failure")
        finally:
            with self._lock:
                self._running.discard(incident_id)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
