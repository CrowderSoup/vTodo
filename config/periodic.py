"""The scheduled jobs, run on a timer thread in the web process.

vTodo has two jobs, both every 10 minutes (settings.PERIODIC_JOBS): Google
Calendar sync and the vUpload delete retry. They used to need a Celery worker
and beat in a container of their own. Now config/asgi.py starts one daemon
thread here when RUN_PERIODIC_JOBS is on, which config/deploy.yml sets for the
web role.

Each run:
- takes a lock in the cache (Redis in production) for most of its interval,
  so a second process (the old container during a deploy, or a second uvicorn
  worker) skips the run instead of doing it again. Without a working cache it
  runs anyway: a run twice beats a run missed;
- is a GlitchTip transaction named after the job, and its profile samples carry
  that name as `endpoint`, as the Celery tasks' did;
- pings the job's GlitchTip heartbeat monitor (settings.HEARTBEATS) when it
  finishes without raising. A job that raises is logged (and so reaches
  GlitchTip), and the missing ping makes the monitor alert;
- hands its database connection back afterwards: the thread outlives the run,
  and under the web process's pool a connection kept would never return.

`python manage.py runjobs [name ...]` runs them once by hand, without the lock.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache
from django.db import connections
from django.utils.module_loading import import_string

import observability
from observability import profiling

log = logging.getLogger(__name__)

# The first round waits this long after start, so it stays out of the boot and
# kamal-proxy's health check.
FIRST_RUN_DELAY = 60.0
# How much of an interval the lock lasts. Under the whole interval, so a run
# that starts a little early on the next tick isn't skipped.
LOCK_SHARE = 0.8


@dataclass(frozen=True)
class Job:
    name: str  # the function's dotted path; also the heartbeat key
    interval: float  # seconds

    def run(self, *, lock: bool = True) -> str:
        """Run once: "ok", "failed" (logged, not raised), or "skipped" when
        another process holds the lock."""
        if lock and not _acquire(self):
            log.info("periodic job %s skipped: another process ran it", self.name)
            return "skipped"
        func = import_string(self.name)
        started = time.monotonic()
        try:
            with _transaction(self.name), profiling.endpoint(self.name):
                func()
        except Exception:
            log.exception("periodic job %s failed", self.name)
            return "failed"
        finally:
            connections.close_all()
        log.info("periodic job %s finished in %.1fs", self.name, time.monotonic() - started)
        observability.heartbeat(settings.HEARTBEATS.get(self.name))
        return "ok"


def jobs() -> list[Job]:
    return [Job(name, float(interval)) for name, interval in settings.PERIODIC_JOBS.items()]


def _acquire(job: Job) -> bool:
    try:
        return cache.add(f"periodic:{job.name}", time.time(), timeout=max(1, int(job.interval * LOCK_SHARE)))
    except Exception:
        log.warning("periodic job %s: cache lock unavailable, running anyway", job.name, exc_info=True)
        return True


def _transaction(name: str):
    import sentry_sdk

    return sentry_sdk.start_transaction(op="task", name=name, source="task")


class Scheduler:
    """Runs every job on its interval, one after another, on one thread."""

    def __init__(self, job_list: list[Job], first_delay: float = FIRST_RUN_DELAY):
        self.jobs = job_list
        self.first_delay = first_delay
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None and self.jobs:
            self._thread = threading.Thread(target=self._loop, name="periodic-jobs", daemon=True)
            self._thread.start()

    def stop(self, timeout: float | None = None) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _loop(self) -> None:
        now = time.monotonic()
        due = {job.name: now + self.first_delay for job in self.jobs}
        while not self._stop.is_set():
            now = time.monotonic()
            for job in self.jobs:
                if self._stop.is_set():
                    return
                if now >= due[job.name]:
                    # Next run counts from this one's start, so a slow run
                    # doesn't push the schedule later each time.
                    due[job.name] = now + job.interval
                    try:
                        job.run()
                    except Exception:  # never let the thread die
                        log.exception("periodic job %s crashed the scheduler loop", job.name)
            self._stop.wait(max(0.0, min(due.values()) - time.monotonic()))


_scheduler: Scheduler | None = None


def start() -> Scheduler | None:
    """Start the jobs' thread in this process, once. Nothing when
    RUN_PERIODIC_JOBS is off (tests, local runs, management commands)."""
    global _scheduler
    if not settings.RUN_PERIODIC_JOBS or _scheduler is not None:
        return _scheduler
    _scheduler = Scheduler(jobs())
    _scheduler.start()
    log.info("periodic jobs started: %s", ", ".join(job.name for job in _scheduler.jobs))
    return _scheduler
