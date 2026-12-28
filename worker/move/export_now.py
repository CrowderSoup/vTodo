#!/usr/bin/env python3
"""The nightly export, now: for right after opening. Asks the app for it, waits until it is
published and checks it with vSuite-blood/common/backup/check_export.py.

    export R2_ENDPOINT=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=...     # may read the bucket
    python3 worker/move/export_now.py --url https://ADDRESS --token-file FILE --bucket vtodo-files

Everything about it is in vSuite-blood/common/backup/ask_export.py.
"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "../../../vSuite-blood/common/backup"))
from ask_export import run

if __name__ == "__main__":
    run("vtodo")
