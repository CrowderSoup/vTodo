"""The scheduled jobs' runner (config/periodic.py), which replaced Celery beat."""
import threading
import time

import pytest
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.utils.module_loading import import_string

import observability
from config import periodic
from config.periodic import Job, Scheduler

CALLS = []
if __name__ != "tests.test_periodic":
    # pytest imports this file under another name than the dotted path the
    # jobs are run by, so share the list the jobs append to.
    CALLS = import_string("tests.test_periodic.CALLS")


def ok_job():
    CALLS.append("ok")


def failing_job():
    CALLS.append("fail")
    raise RuntimeError("boom")


OK = "tests.test_periodic.ok_job"
FAILING = "tests.test_periodic.failing_job"


@pytest.fixture(autouse=True)
def _clean(monkeypatch, settings):
    CALLS.clear()
    cache.clear()
    pings = []
    monkeypatch.setattr(observability, "heartbeat", lambda url: url and pings.append(url))
    settings.HEARTBEATS = {OK: "https://hb.example.test/ok/", FAILING: "https://hb.example.test/fail/"}
    yield pings
    cache.clear()


def test_the_configured_jobs_exist(settings):
    for name in settings.PERIODIC_JOBS:
        assert callable(import_string(name))
    assert {j.name for j in periodic.jobs()} == {
        "apps.integrations.tasks.sync_all_google_calendar_connections",
        "apps.attachments.tasks.purge_vupload_deletions",
        "apps.api.tasks.purge_expired_device_grants",
    }


def test_a_job_that_finishes_pings_its_heartbeat(_clean):
    assert Job(OK, 600).run() == "ok"
    assert CALLS == ["ok"]
    assert _clean == ["https://hb.example.test/ok/"]


def test_a_job_that_raises_is_logged_and_does_not_ping(_clean, caplog):
    assert Job(FAILING, 600).run() == "failed"
    assert CALLS == ["fail"]
    assert _clean == []
    assert "periodic job tests.test_periodic.failing_job failed" in caplog.text


def test_a_second_process_skips_a_run_the_first_holds():
    assert Job(OK, 600).run() == "ok"
    assert Job(OK, 600).run() == "skipped"
    assert CALLS == ["ok"]


def test_a_run_by_hand_ignores_the_lock():
    Job(OK, 600).run()
    assert Job(OK, 600).run(lock=False) == "ok"
    assert CALLS == ["ok", "ok"]


def test_without_a_cache_the_job_still_runs(monkeypatch):
    def down(*a, **kw):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(periodic.cache, "add", down)
    assert Job(OK, 600).run() == "ok"
    assert CALLS == ["ok"]


def test_the_run_hands_back_its_db_connection(monkeypatch):
    closed = []
    monkeypatch.setattr(periodic.connections, "close_all", lambda: closed.append(True))
    Job(OK, 600).run()
    Job(FAILING, 600).run()
    assert closed == [True, True]


def test_the_scheduler_runs_each_job_on_its_interval(monkeypatch):
    ran = threading.Event()
    seen = []

    def fake_run(self, *, lock=True):
        seen.append(self.name)
        if len(seen) >= 3:
            ran.set()
        return "ok"

    monkeypatch.setattr(Job, "run", fake_run)
    scheduler = Scheduler([Job("a", 0.05), Job("b", 10)], first_delay=0)
    scheduler.start()
    try:
        assert ran.wait(5)
    finally:
        scheduler.stop(timeout=5)
    assert seen[:2] == ["a", "b"]
    assert seen.count("b") == 1  # its interval hasn't come round
    assert not scheduler._thread.is_alive()


def test_a_crash_does_not_stop_the_scheduler(monkeypatch):
    seen = []
    again = threading.Event()

    def flaky(self, *, lock=True):
        seen.append(self.name)
        if len(seen) == 1:
            raise RuntimeError("import failed")
        again.set()
        return "ok"

    monkeypatch.setattr(Job, "run", flaky)
    scheduler = Scheduler([Job("a", 0.05)], first_delay=0)
    scheduler.start()
    try:
        assert again.wait(5)
    finally:
        scheduler.stop(timeout=5)


def test_the_first_round_waits_for_the_boot(monkeypatch):
    seen = []
    monkeypatch.setattr(Job, "run", lambda self, lock=True: seen.append(self.name))
    scheduler = Scheduler([Job("a", 0.01)], first_delay=60)
    scheduler.start()
    time.sleep(0.2)
    scheduler.stop(timeout=5)
    assert seen == []


def test_nothing_starts_unless_turned_on(settings, monkeypatch):
    monkeypatch.setattr(periodic, "_scheduler", None)
    settings.RUN_PERIODIC_JOBS = False
    assert periodic.start() is None

    started = []
    monkeypatch.setattr(Scheduler, "start", lambda self: started.append(self))
    settings.RUN_PERIODIC_JOBS = True
    first = periodic.start()
    assert periodic.start() is first  # once per process
    assert len(started) == 1


def test_runjobs_runs_the_matching_jobs(settings):
    settings.PERIODIC_JOBS = {OK: 600, FAILING: 600}
    call_command("runjobs", "ok_job")
    assert CALLS == ["ok"]
    with pytest.raises(CommandError, match="failing_job"):
        call_command("runjobs")
    with pytest.raises(CommandError, match="No job matches"):
        call_command("runjobs", "nope")
