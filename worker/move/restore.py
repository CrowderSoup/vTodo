#!/usr/bin/env python3
"""vTodo back from the backup alone, into a new, empty D1 database and bucket. What it does and checks, and the runbook, are
in vSuite-blood/common/backup/README.md, "Restoring an app to Cloudflare"."""
import sys

from vtodo import VTodo, common


class Backup(common.Backup):
    """The last ids are in the export's manifest, not in a table."""
    def export(self, prefix, folder):
        out = super().export(prefix, folder)
        VTodo.manifest = self.manifest
        return out


if __name__ == "__main__":
    common.Backup = Backup
    sys.exit(common.main(VTodo()))
