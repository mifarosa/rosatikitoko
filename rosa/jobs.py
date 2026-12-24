"""Background work with progress, cancellation and live updates for the browser."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .media.ffmpeg import Cancelled

log = logging.getLogger("rosa")

# Separate lanes so a slow download never blocks a render. One AI and one render job at a time keeps laptops usable.
LANES = {"net": 2, "ai": 1, "render": 1, "light": 3}


@dataclass
class Job:
    kind: str
    label: str
    project: str
    clip: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    state: str = "waiting"  # waiting, running, done, failed, cancelled
    progress: float = 0.0
    message: str = ""
    created: float = field(default_factory=time.time)
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    on_stop: Callable[[str], None] | None = field(default=None, repr=False)

    def public(self) -> dict:
        return {k: getattr(self, k) for k in ("id", "kind", "label", "project", "clip", "state", "progress", "message")}


class Jobs:
    def __init__(self, notify: Callable[[str, dict], None]):
        self._notify = notify
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._lanes = {name: ThreadPoolExecutor(n, thread_name_prefix=f"rosa-{name}") for name, n in LANES.items()}

    def start(self, lane: str, kind: str, label: str, project: str, clip: str | None,
              work: Callable[[Job, Callable[[float, str], None]], None],
              on_stop: Callable[[str], None] | None = None) -> Job:
        """Queue work. A second request for the same thing returns the job already running.

        `on_stop` gets the reason when the work fails or is cancelled, even if its turn never came.
        """
        with self._lock:
            for job in self._jobs.values():
                if (job.kind, job.project, job.clip) == (kind, project, clip) and job.state in ("waiting", "running"):
                    return job
            job = Job(kind, label, project, clip, on_stop=on_stop)
            self._jobs[job.id] = job
            finished = [j for j in self._jobs.values() if j.state in ("done", "failed", "cancelled")]
            for old in sorted(finished, key=lambda j: j.created)[:-50]:
                del self._jobs[old.id]
        self._notify("job", job.public())
        self._lanes[lane].submit(self._run, job, work)
        return job

    def _run(self, job: Job, work) -> None:
        with self._lock:
            if job.state != "waiting":
                return  # Cancelled before its turn came.
            job.state = "running"
        self._notify("job", job.public())
        last = 0.0

        def report(progress: float, message: str = "") -> None:
            nonlocal last
            job.progress = round(min(max(progress, 0.0), 1.0), 4)
            job.message = message or job.message
            now = time.monotonic()
            if now - last > 0.15:
                last = now
                self._notify("job", job.public())

        try:
            work(job, report)
        except Exception as exc:  # noqa: BLE001 - every failure must reach the user, not vanish in a thread
            if job.cancel.is_set() or isinstance(exc, Cancelled):
                self._stop(job, "cancelled")  # Whatever breaks after a cancel is only its consequence.
            else:
                log.exception("job %s failed", job.kind)
                self._stop(job, "failed", str(exc) or "Beklenmeyen bir hata oldu.")
            return
        job.state, job.progress = "done", 1.0
        self._notify("job", job.public())

    def _stop(self, job: Job, state: str, message: str = "İptal edildi.") -> None:
        job.message = message
        if job.on_stop:
            job.on_stop(message)
        job.state = state
        self._notify("job", job.public())

    def _cancel(self, job: Job) -> None:
        with self._lock:
            waiting = job.state == "waiting"
            if waiting:
                job.state = "cancelled"
        job.cancel.set()
        if waiting:  # Its lane may be busy for minutes, so do not leave the page waiting for it.
            self._stop(job, "cancelled")

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job or job.state not in ("waiting", "running"):
            return False
        self._cancel(job)
        return True

    def cancel_for(self, project: str, clip: str | None = None) -> None:
        with self._lock:
            targets = [j for j in self._jobs.values() if j.project == project and (clip is None or j.clip == clip)]
        for job in targets:
            self._cancel(job)

    def active(self) -> list[dict]:
        with self._lock:
            return [j.public() for j in self._jobs.values() if j.state in ("waiting", "running")]

    def wait(self, job_id: str, timeout: float = 60) -> Job:
        """Block until a job ends. Used by tests."""
        end = time.time() + timeout
        while time.time() < end:
            job = self._jobs[job_id]
            if job.state in ("done", "failed", "cancelled"):
                return job
            time.sleep(0.02)
        raise TimeoutError(job_id)

    def shutdown(self) -> None:
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel.set()
        for lane in self._lanes.values():
            lane.shutdown(wait=False, cancel_futures=True)
