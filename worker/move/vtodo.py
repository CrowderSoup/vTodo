"""What the tools of the backup have to know about vTodo."""
import os
import sys

WORKER = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(WORKER, "../../vSuite-blood/common/backup"))
import restore as common

# Django's own tables, which exports from before D1 still have. Nothing reads them. Used sign-in links count for ten minutes.
GONE = {
    "auth_signin_states", "account_emailconfirmation", "auth_group", "auth_group_permissions", "auth_permission", "django_content_type", "django_migrations",
    "django_site", "oauth2_provider_idtoken", "socialaccount_socialapp", "socialaccount_socialapp_sites", "socialaccount_socialtoken",
    "users_user_groups", "users_user_user_permissions",
}


class Database(common.D1):
    def order(self, rows):
        """People before their agents: an agent can't be there without its person, not even until later."""
        rows["users_user"].sort(key=lambda r: r["parent_id"] is not None)
        self.refers["users_user"] = [r for r in self.refers["users_user"] if r[0] != "parent_id"]
        return super().order(rows)

    def open(self, row):
        """Nothing to do: the Worker is only deployed once its rows are here."""


class VTodo(common.App):
    name, worker = "vtodo", WORKER
    marker = ""
    env = {"VTODO_WORKER": "vtodo-restore"}
    manifest = {}

    def rows(self, tables):
        return {t: rows for t, rows in tables.items() if t not in GONE}

    def sequences(self, tables):
        return {s["name"]: int(s["last_value"]) for s in self.manifest["sequences"] if s["name"] not in GONE}

    def objects(self, tables):
        # The bucket only has the exports. Attached files are vUpload's, and come back with it.
        return {}

    def connect(self, said):
        local = said.pop("local", None)
        if "d1" not in said:
            raise common.RestoreError("--target needs d1=<database id>")
        return Database(self, said.pop("d1"), local)
