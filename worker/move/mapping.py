#!/usr/bin/env python3
"""Review and apply vTodo's Antigen account mapping after the move.

Shows who is matched to whom by email (or username, or explicit vTodo account id), stops
before writing anything on anybody unmatched, doubtful or double, and applies only
after a deliberate yes (`--yes` or typing yes). Running it again applies no new links.

    python3 worker/move/mapping.py --url https://todo.crowder.cloud \
        --token-file ~/.vtodo-loader-token --mapping /path/to/antigen-mapping.json [--yes]
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict

DEFAULT_ISSUER = "https://id.crowder.cloud"


class Stop(Exception):
    pass


def post(url, key, path, body):
    data = json.dumps(body, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        url.rstrip("/") + "/" + path.lstrip("/"), data=data, method="POST",
        headers={"content-type": "application/json", "x-loader-token": key, "user-agent": "vtodo-move/1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw, status = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except (OSError, urllib.error.URLError) as e:
        raise Stop(f"{path}: {e}")
    if raw[:2] == b"\x1f\x8b":
        import gzip
        raw = gzip.decompress(raw)
    text = raw.decode("utf-8", "replace")
    try:
        said = json.loads(text)
    except ValueError:
        said = None
    if status != 200 or not isinstance(said, dict):
        raise Stop(f"{path}: HTTP {status} {text[:300]}")
    return said


def load_mapping(path, issuer_default):
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise Stop(f"cannot read mapping file {path}: {e}")
    issuer_top = issuer_default
    entries = []
    if isinstance(data, dict) and "accounts" in data:
        issuer_top = data.get("issuer") or issuer_default
        entries = data.get("accounts")
        if not isinstance(entries, list):
            raise Stop("mapping file's accounts must be a list")
    elif isinstance(data, dict) and "links" in data:
        issuer_top = data.get("issuer") or issuer_default
        entries = data.get("links")
        if not isinstance(entries, list):
            raise Stop("mapping file's links must be a list")
    elif isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        for k, v in data.items():
            if k == "issuer":
                issuer_top = v or issuer_default
                continue
            if isinstance(v, dict):
                e = dict(v); e.setdefault("__key", k); entries.append(e)
            elif isinstance(v, str):
                entries.append({"__key": k, "sub": v})
            elif v is None or v is True:
                entries.append({"__key": k, "unlinked": True})
            else:
                raise Stop(f"mapping entry {k!r} must be a sub or an object")
    else:
        raise Stop("mapping file must be a JSON object or array")
    if not isinstance(entries, list) or not entries:
        raise Stop("mapping file has no accounts")
    out = []
    seen_pairs = set()
    for idx, e in enumerate(entries):
        if not isinstance(e, dict):
            raise Stop(f"doubtful: mapping entry {idx} is not an object")
        key = str(e.get("__key", ""))
        sub_raw = e.get("sub", e.get("antigen_sub", e.get("uid", "")))
        sub = str(sub_raw).strip() if sub_raw is not None else ""
        unlinked = bool(e.get("unlinked") or e.get("no_link") or e.get("no-link") or e.get("link") is False)
        email = str(e.get("email", "")).strip()
        username = str(e.get("username", e.get("login", ""))).strip()
        if not email and "@" in key:
            email = key
        if not username and key and "@" not in key and not key.isdigit():
            username = key
        aid_raw = e.get("vtodo_account_id")
        aid = None
        if aid_raw is not None and str(aid_raw).strip().isdigit() and int(aid_raw) > 0:
            aid = int(aid_raw)
        issuer = str(e.get("issuer") or issuer_top).strip()
        if not issuer:
            raise Stop(f"doubtful: mapping entry {idx} has no issuer")
        if unlinked and sub:
            raise Stop(f"doubtful: mapping entry {idx} is both linked and unlinked")
        if not unlinked and not sub:
            raise Stop(f"doubtful: mapping entry {idx} has no sub")
        if unlinked:
            sub = ""
        elif (issuer, sub) in seen_pairs:
            raise Stop(f"double: issuer/sub {issuer} {sub} appears twice in the mapping")
        if not unlinked:
            seen_pairs.add((issuer, sub))
        out.append({"idx": idx, "issuer": issuer, "sub": sub, "unlinked": unlinked,
                    "email": email, "username": username, "account_id": aid})
    return issuer_top, out


def resolve_users(entries, review):
    users = review.get("users") or []
    links = review.get("links") or []
    if not isinstance(users, list) or not isinstance(links, list):
        raise Stop("mapping-review answer has an unexpected form")
    humans = [u for u in users if isinstance(u, dict) and u.get("kind") != "agent"]
    agents = [u for u in users if isinstance(u, dict) and u.get("kind") == "agent"]
    by_email, by_username = defaultdict(list), defaultdict(list)
    by_id = {}
    for u in humans:
        by_id[int(u.get("id", 0))] = u
        em = str(u.get("email") or "").strip().lower()
        un = str(u.get("username") or "").strip()
        if em:
            by_email[em].append(u)
        if un:
            by_username[un].append(u)
            if un.lower() != un:
                by_username[un.lower()].append(u)

    problems = []
    resolved = []
    by_user = {}
    for e in entries:
        label = f"mapping entry #{e['idx'] + 1}"
        chosen, source = None, ""
        if e["email"]:
            label += f" ({e['email']})"
            found = by_email.get(e["email"].lower(), [])
            if len(found) == 0:
                problems.append(f"unmatched: {label} matches no vTodo account by email")
                continue
            if len(found) > 1:
                problems.append(f"doubtful: {label} matches more than one vTodo account by email")
                continue
            chosen, source = found[0], "email"
        if e["username"] and (not e["email"] or not chosen):
            found = by_username.get(e["username"]) or by_username.get(e["username"].lower()) or []
            if len(found) == 0:
                if not chosen:
                    problems.append(f"unmatched: {label} username {e['username']} matches no vTodo account")
                    continue
            elif len(found) > 1:
                problems.append(f"doubtful: {label} username {e['username']} matches more than one vTodo account")
                continue
            elif chosen is not None and found[0].get("id") != chosen.get("id"):
                problems.append(f"doubtful: {label} email and username point to different vTodo accounts")
                continue
            else:
                chosen, source = found[0], "username"
        if e["account_id"] is not None:
            found = by_id.get(e["account_id"])
            if chosen is None:
                if found is None:
                    problems.append(f"unmatched: {label} vtodo_account_id {e['account_id']} is not a vTodo human account")
                    continue
                chosen, source = found, "vtodo_account_id"
            elif found is None or int(found.get("id", 0)) != int(chosen.get("id", 0)):
                problems.append(f"doubtful: {label} vtodo_account_id {e['account_id']} does not match the account matched by email or username")
                continue
        if chosen is None:
            problems.append(f"unmatched: {label} has no email, username or vtodo_account_id to match by")
            continue
        uid = int(chosen.get("id", 0))
        if uid in by_user:
            problems.append(f"double: two mapping entries match vTodo account {uid} ({chosen.get('username', '')})")
            continue
        by_user[uid] = (e, source)
        resolved.append((chosen, e, source))

    for u in humans:
        uid = int(u.get("id", 0))
        if uid not in by_user:
            who = f"{u.get('username', '')} <{u.get('email') or 'no verified email'}>"
            problems.append(f"unmatched: vTodo account {uid} {who} is not in the mapping")

    existing_by_user = defaultdict(list)
    existing_by_pair = {}
    for l in links:
        if not isinstance(l, dict):
            continue
        il = {"issuer": str(l.get("issuer") or ""), "sub": str(l.get("sub") or ""), "user_id": int(l.get("user_id", 0))}
        existing_by_user[il["user_id"]].append(il)
        existing_by_pair[(il["issuer"], il["sub"])] = il["user_id"]

    plan = []
    for u, e, source in resolved:
        uid = int(u.get("id", 0))
        mine = existing_by_user.get(uid, [])
        if e["unlinked"]:
            if mine:
                problems.append(f"doubtful: account {uid} is marked unlinked but already has a link")
                continue
            plan.append({"user": u, "entry": e, "source": source, "state": "unlinked"})
            continue
        same = [l for l in mine if l["issuer"] == e["issuer"] and l["sub"] == e["sub"]]
        other = [l for l in mine if not (l["issuer"] == e["issuer"] and l["sub"] == e["sub"])]
        if other:
            problems.append(f"doubtful: account {uid} is already linked to another Antigen identity")
            continue
        owner = existing_by_pair.get((e["issuer"], e["sub"]))
        if owner is not None and owner != uid:
            problems.append(f"double: issuer/sub {e['issuer']} {e['sub']} is already linked to account {owner}")
            continue
        state = "already linked" if same else "new link"
        plan.append({"user": u, "entry": e, "source": source, "state": state})
    return humans, agents, plan, problems


def main(argv=None):
    ap = argparse.ArgumentParser(description="Review and apply vTodo's Antigen account mapping", allow_abbrev=False)
    ap.add_argument("--url", required=True)
    ap.add_argument("--token-file", default="")
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--yes", action="store_true", help="deliberately apply without an interactive yes")
    ap.add_argument("--issuer", default=DEFAULT_ISSUER)
    ap.add_argument("--now", default="", help="timestamp for created links (tests)")
    args = ap.parse_args(argv)
    try:
        key = ""
        if args.token_file:
            try:
                with open(os.path.expanduser(args.token_file), encoding="utf-8") as f:
                    key = f.read().strip()
            except OSError as e:
                raise Stop(f"cannot read token file {args.token_file}: {e}")
        if not key:
            key = os.environ.get("LOADER_TOKEN", "").strip()
        if not key:
            raise Stop("--token-file or LOADER_TOKEN is needed")
        _, entries = load_mapping(args.mapping, args.issuer)
        review = post(args.url, key, "/_load/admin/mapping-review", {})
        if review.get("ok") is not True:
            raise Stop(f"mapping review failed: {review.get('error', 'refused')}")
        humans, agents, plan, problems = resolve_users(entries, review)
        print(f"vTodo Antigen mapping ({len(humans)} human account(s), {len(agents)} agent(s) skipped):")
        for item in plan:
            u, e, source = item["user"], item["entry"], item["source"]
            email = u.get("email") or "no verified email"
            if e["unlinked"]:
                to = "unlinked in mapping"
            elif item["state"] == "already linked":
                to = f"{e['issuer']} {e['sub']} (already linked)"
            else:
                to = f"{e['issuer']} {e['sub']} (new link)"
            print(f"  account {u.get('id')} {u.get('username', '')} <{email}> -> {to} [matched by {source}]")
        if problems:
            for p in problems:
                print(f"STOP {p}")
            print(f"stopped: {len(problems)} problem(s); nothing applied", flush=True)
            return 1
        new = [p for p in plan if p["state"] == "new link"]
        already = [p for p in plan if p["state"] == "already linked"]
        unlinked = [p for p in plan if p["state"] == "unlinked"]
        print(f"matched {len(plan)} human account(s) by email/username: "
              f"{len(new)} new link(s), {len(already)} already linked, {len(unlinked)} unlinked", flush=True)
        if not new:
            print("applied 0 link(s); every mapped account is already linked", flush=True)
            return 0
        if not args.yes:
            print(f"Type yes to apply {len(new)} link(s):", flush=True)
            ans = sys.stdin.readline().strip().lower() if sys.stdin is not None else ""
            if ans != "yes":
                print("stopped: not applied (type yes, or pass --yes)", flush=True)
                return 1
        links = [{"issuer": p["entry"]["issuer"], "sub": p["entry"]["sub"], "account": int(p["user"]["id"])} for p in new]
        body = {"links": links}
        if args.now:
            body["now"] = args.now
        out = post(args.url, key, "/_load/admin/mapping-apply", body)
        if out.get("ok") is not True:
            raise Stop(f"mapping apply failed: {out.get('error', 'refused')}")
        applied = int(out.get("applied", 0))
        after = post(args.url, key, "/_load/admin/mapping-review", {})
        got = {(str(l.get("issuer")), str(l.get("sub")), int(l.get("user_id", 0)))
               for l in (after.get("links") or []) if isinstance(l, dict)}
        want = {(p["entry"]["issuer"], p["entry"]["sub"], int(p["user"]["id"])) for p in plan if p["state"] != "unlinked"}
        if not want <= got:
            raise Stop("mapping apply did not keep every mapped link")
        print(f"applied {applied} link(s); {len(already)} already linked, {len(unlinked)} unlinked", flush=True)
        return 0
    except Stop as e:
        print(f"mapping: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
