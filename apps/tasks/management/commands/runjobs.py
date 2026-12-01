"""Run the scheduled jobs (settings.PERIODIC_JOBS) once, now.

    python manage.py runjobs                 # every job
    python manage.py runjobs purge_vupload   # the ones whose name contains this

In production: kamal app exec --reuse "python manage.py runjobs". The web
process runs them every 10 minutes anyway (config/periodic.py); this is for
running one by hand. It skips the run lock, and pings the heartbeat like a
scheduled run.
"""
from django.core.management.base import BaseCommand, CommandError

from config import periodic


class Command(BaseCommand):
    help = "Run the scheduled jobs once, now."

    def add_arguments(self, parser):
        parser.add_argument("names", nargs="*", help="Run only the jobs whose dotted name contains one of these.")

    def handle(self, *args, **options):
        names = options["names"]
        jobs = [j for j in periodic.jobs() if not names or any(n in j.name for n in names)]
        if not jobs:
            raise CommandError(f"No job matches {' '.join(names)}. Jobs: {', '.join(j.name for j in periodic.jobs())}")
        failed = []
        for job in jobs:
            self.stdout.write(f"Running {job.name}")
            if job.run(lock=False) == "failed":
                failed.append(job.name)
        if failed:
            raise CommandError(f"Failed (see the log above): {', '.join(failed)}")
