import os

from celery import Celery
from celery.signals import task_postrun, task_prerun, task_success, worker_process_init

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("vtodo")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@worker_process_init.connect
def start_profiler(**kwargs):
    """Each forked pool process profiles itself: the profiler's threads
    don't survive the fork (observability/profiling.py)."""
    from observability import profiling

    profiling.start("worker")


@task_prerun.connect
def label_task_samples(task_id=None, task=None, **kwargs):
    """Profile samples carry the task's name while it runs."""
    from observability import profiling

    if profiling.started() and task is not None:
        import pyroscope

        pyroscope.add_thread_tag("endpoint", task.name)


@task_postrun.connect
def unlabel_task_samples(task_id=None, task=None, **kwargs):
    from observability import profiling

    if profiling.started() and task is not None:
        import pyroscope

        pyroscope.remove_thread_tag("endpoint", task.name)


@task_success.connect
def ping_heartbeat(sender=None, **kwargs):
    """A scheduled task that finished pings its GlitchTip heartbeat monitor
    (settings.HEARTBEATS), which alerts when the pings stop."""
    from django.conf import settings

    import observability

    url = settings.HEARTBEATS.get(getattr(sender, "name", ""))
    observability.heartbeat(url)
