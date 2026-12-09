"""vtodo's MCP server.

Over streamable HTTP it runs inside the web process (config/asgi.py), and
each caller signs in with OAuth against vtodo's own authorization server at
/o. Its tools call the vtodo API as that caller, in-process
(mcp_server/inprocess.py), so the API's checks apply unchanged and no request
leaves the process.

`python -m mcp_server` runs it over stdio instead, as one vtodo account
(VTODO_API_TOKEN) calling a vtodo over the network (VTODO_API_URL), for a
local MCP client.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import anyio.to_thread
import sentry_sdk
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from . import inprocess
from .client import VtodoAPIError, VtodoClient
from .config import load_settings, load_stdio_settings

# Read once, when the module is imported.
_settings = load_settings()

logger = logging.getLogger("vtodo.mcp")

# Set by main() for stdio, which acts as one fixed vtodo account. Over HTTP
# each caller's own OAuth access token is used instead (_current_client).
_stdio_client: VtodoClient | None = None

# sha256(caller's OAuth access token) -> when its whoami check expires. Short
# and bounded: a token revoked in vtodo stops working here within the TTL, and
# a stream of distinct tokens can't grow the cache without limit. Only hashes
# are kept, so the process never holds a pile of live tokens. A revoked token
# can't read or change anything within the TTL either: the API checks the
# token on every tool call, and a 401 there drops it from this cache
# (_forget_token), so the caller's next request gets a 401.
_WHOAMI_CACHE_TTL_SECONDS = 60
_WHOAMI_CACHE_MAX_ENTRIES = 1024
_whoami_cache: OrderedDict[str, float] = OrderedDict()
# sha256(OAuth access token) -> VtodoClient sending that token as a Bearer, so
# a caller's tool calls reuse one client. Bounded the same way; access tokens
# expire hourly, so old entries are dead weight.
_VTODO_CLIENTS_MAX_ENTRIES = 256
_vtodo_clients: OrderedDict[str, VtodoClient] = OrderedDict()
# Tools run in worker threads (see _tool below), so _vtodo_clients is shared
# between threads.
_vtodo_clients_lock = threading.Lock()

# How many times to ask whoami. One attempt can fail on a database blip.
_WHOAMI_ATTEMPTS = 2


def _token_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _remember(cache: OrderedDict, key: str, value: Any, max_entries: int) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > max_entries:
        cache.popitem(last=False)


class WhoamiUnavailable(Exception):
    """vtodo couldn't say whether a token is valid: the check raised. This
    is not a rejection of the token."""


def _token_is_valid(token: str) -> bool:
    """Whether the whoami endpoint (apps/api/views.py:WhoAmIView) would
    accept this token: the same django-oauth-toolkit check its
    OAuth2Authentication and TokenHasScope make (VtodoOAuth2Validator, the
    "tasks" scope, expiry, and the RFC 8707 audience check against the
    whoami URL), called directly. It used to be a GET to whoami through
    Django's whole middleware stack (inprocess.py), which cost ~30 ms and a
    trace of its own for every check. Blocking (the ORM is sync): call it
    from a thread. Raises if the database can't answer."""
    from django.db import close_old_connections
    from oauth2_provider.oauth2_backends import get_oauthlib_core

    from apps.api.permissions import is_valid_mcp_token

    try:
        valid, oauth_request = get_oauthlib_core().server.verify_request(
            _settings.whoami_url,
            "GET",
            "",
            {"Authorization": f"Bearer {token}"},
            scopes=["tasks"],
        )
        return bool(valid) and is_valid_mcp_token(getattr(oauth_request, "access_token", None))
    finally:
        # What request_finished did after the whoami GET: hand this worker
        # thread's connection back to the pool.
        close_old_connections()


class _VtodoTokenVerifier:
    """Checks a remote MCP client's OAuth access token the way Django's
    whoami endpoint would (_token_is_valid). Tool calls then send that same
    token to the vtodo API, which checks it again, with scope and audience,
    on every call, so no long-lived DRF token is involved.

    Only a rejection means the token is bad. That makes the SDK answer 401,
    and the MCP client refreshes or asks the person to sign in again. If the
    check itself fails, WhoamiUnavailable is raised, so the request fails
    with a server error and the token is left alone: answering 401 for those
    made Claude refresh, and ask for a new sign-in when the refresh failed
    too.
    """

    async def verify_token(self, token: str) -> AccessToken | None:
        key = _token_key(token)
        expires_at = _whoami_cache.get(key)
        if expires_at is None or expires_at <= time.monotonic():
            _whoami_cache.pop(key, None)
            if not await self._ask_whoami(token):
                return None
            _remember(
                _whoami_cache,
                key,
                time.monotonic() + _WHOAMI_CACHE_TTL_SECONDS,
                _WHOAMI_CACHE_MAX_ENTRIES,
            )

        return AccessToken(token=token, client_id="vtodo", scopes=["tasks"])

    async def _ask_whoami(self, token: str) -> bool:
        """True if vtodo accepts the token, False if it rejects it."""
        problem = ""
        for attempt in range(_WHOAMI_ATTEMPTS):
            if attempt:
                await asyncio.sleep(0.5)
            try:
                with sentry_sdk.start_span(op="mcp.auth", name="verify token"):
                    # Off the event loop: Django's ORM is sync.
                    return await anyio.to_thread.run_sync(_token_is_valid, token)
            except Exception as e:
                problem = f"{type(e).__name__}: {e}"
        logger.warning("whoami check failed, not treating the token as invalid: %s", problem)
        raise WhoamiUnavailable(problem)


def _current_client() -> VtodoClient:
    if _stdio_client is not None:
        return _stdio_client
    access_token = get_access_token()
    assert access_token is not None
    key = _token_key(access_token.token)
    with _vtodo_clients_lock:
        client = _vtodo_clients.get(key)
        if client is None:
            client = VtodoClient(
                _settings.api_url,
                access_token.token,
                scheme="Bearer",
                on_unauthorized=functools.partial(_forget_token, key),
                session=inprocess.session(),
            )
        _remember(_vtodo_clients, key, client, _VTODO_CLIENTS_MAX_ENTRIES)
    return client


def _forget_token(key: str) -> None:
    """The API returned 401 for this token, so it was revoked or replaced
    within the whoami cache TTL. Drop it from both caches. The client's next
    request then gets a 401 from the SDK and refreshes."""
    _whoami_cache.pop(key, None)
    with _vtodo_clients_lock:
        _vtodo_clients.pop(key, None)


def _resolve_workspace(client: VtodoClient, workspace: int | str | None) -> int | None:
    """A workspace id from an id or a name. None (or blank) means Personal."""
    if workspace is None or isinstance(workspace, bool):
        return None
    if isinstance(workspace, int):
        return workspace
    text = workspace.strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    matches = [w for w in client.list_workspaces() if w["name"].casefold() == text.casefold()]
    if len(matches) == 1:
        return matches[0]["id"]
    if not matches:
        raise VtodoAPIError(404, f"No workspace named {text!r}. Call list_workspaces to see yours.")
    raise VtodoAPIError(400, f"More than one workspace is named {text!r}. Pass its id instead.")


def _resolve_assignee(client: VtodoClient, assignee: int | str) -> int:
    """A user id from an id or a name in list_assignees."""
    if isinstance(assignee, int) and not isinstance(assignee, bool):
        return assignee
    text = str(assignee).strip()
    if text.isdigit():
        return int(text)
    matches = [a for a in client.list_assignees() if (a.get("name") or "").casefold() == text.casefold()]
    if len(matches) == 1:
        return matches[0]["id"]
    if not matches:
        raise VtodoAPIError(404, f"No one named {text!r} can be assigned here. Call list_assignees.")
    raise VtodoAPIError(400, f"More than one assignee is named {text!r}. Pass their id instead.")


INBOX_NAMES = {"inbox", "none", ""}


def _resolve_project(client: VtodoClient, project: int | str) -> int | None:
    """A project id from an id or a name in this client's workspace. "inbox"
    means no project (None)."""
    if isinstance(project, int) and not isinstance(project, bool):
        return project
    text = str(project).strip()
    if text.casefold() in INBOX_NAMES:
        return None
    if text.isdigit():
        return int(text)
    matches = [p for p in client.list_projects() if p["name"].casefold() == text.casefold()]
    if len(matches) == 1:
        return matches[0]["id"]
    raise VtodoAPIError(404, f"No project named {text!r} here. Call list_projects to see them.")


def _resolve_agent(client: VtodoClient, act_as: int | str | None) -> int | None:
    """An agent's user id from an id or a name in list_agents. None (or
    blank) means the caller themself."""
    if act_as is None or isinstance(act_as, bool):
        return None
    if isinstance(act_as, int):
        return act_as
    text = act_as.strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    matches = [a for a in client.list_agents() if (a.get("name") or "").casefold() == text.casefold()]
    if len(matches) == 1:
        return matches[0]["id"]
    if not matches:
        raise VtodoAPIError(
            404,
            f"You have no agent named {text!r}. Call list_agents to see yours; "
            "add one in vtodo under Settings → API.",
        )
    raise VtodoAPIError(400, f"More than one of your agents is named {text!r}. Pass its id instead.")


def _client(workspace: int | str | None = None, act_as: int | str | None = None) -> VtodoClient:
    client = _current_client()
    agent_id = _resolve_agent(client, act_as)
    if agent_id is not None:
        client = client.acting_as(agent_id)
    workspace_id = _resolve_workspace(client, workspace)
    return client if workspace_id is None else client.in_workspace(workspace_id)


mcp = FastMCP(
    "vtodo",
    # Only used over HTTP; stdio has no transport to authenticate.
    token_verifier=_VtodoTokenVerifier(),
    auth=AuthSettings(
        issuer_url=_settings.issuer_url,
        resource_server_url=_settings.resource_server_url,
        required_scopes=["tasks"],
        # whoami checks the audience: the API's RESOURCE_SERVER_TOKEN_RESOURCE_VALIDATOR
        # (apps/api/views.py:validate_api_resource_token). The verifier
        # doesn't learn the token's resource, so the SDK can't also check it.
        validate_token_resource=False,
    ),
    # No per-client sessions. Every tool call here is a separate request to
    # the API, and nothing is pushed back to the client, so a session has
    # nothing to hold. Stateful sessions lived in this process's memory. They
    # ended after 30 idle minutes and on every deploy (each merge to main),
    # and after that the client's session id got a 404 and the connector
    # broke mid-conversation. A deploy is also when new tools show up.
    stateless_http=True,
    # Each tool result is one JSON response instead of an SSE stream, so
    # kamal-proxy has no long-lived stream to buffer or time out.
    json_response=True,
    # DNS-rebinding protection is for servers on localhost. This one is public
    # behind kamal-proxy, which only routes vtodo's own hostnames here, and
    # every request needs an OAuth token.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def _profiled(fn: Callable[..., str], *a: Any, **kw: Any) -> str:
    """Runs a tool in its worker thread with its profile samples labelled
    `tool <name>` (observability/profiling.py)."""
    from observability import profiling

    with profiling.endpoint(f"tool {fn.__name__}"):
        return fn(*a, **kw)


def _tool(*args: Any, **kwargs: Any) -> Callable[[Callable[..., str]], Callable[..., str]]:
    """@mcp.tool() for the sync tools below. They make blocking requests
    calls to the API. FastMCP calls a sync tool on the event loop, so one
    slow API call stopped every other request in this process, including
    other people's token checks. This registers a coroutine that runs the
    tool in a worker thread (contextvars, so get_access_token, come along)
    and leaves the plain function in place for tests."""
    register = mcp.tool(*args, **kwargs)

    def decorator(fn: Callable[..., str]) -> Callable[..., str]:
        @functools.wraps(fn)
        async def run(*a: Any, **kw: Any) -> str:
            # A span per tool call (observability/), around the thread hop,
            # so the tool's API requests nest under it in the trace.
            with sentry_sdk.start_span(op="mcp.tool", name=fn.__name__):
                try:
                    return await anyio.to_thread.run_sync(functools.partial(_profiled, fn, *a, **kw))
                except ToolError:
                    raise
                except Exception:
                    # A bug: FastMCP turns it into an error result without
                    # logging it, so this is the only place it gets reported.
                    sentry_sdk.capture_exception()
                    raise

        register(run)
        return fn

    return decorator


def _resource(uri: str) -> Callable[[Callable[[], str]], Callable[[], str]]:
    """@mcp.resource(uri), running the sync function in a worker thread like _tool."""
    register = mcp.resource(uri)

    def decorator(fn: Callable[[], str]) -> Callable[[], str]:
        @functools.wraps(fn)
        async def run() -> str:
            return await anyio.to_thread.run_sync(fn)

        register(run)
        return fn

    return decorator


def _ok(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


def _err(e: VtodoAPIError) -> str:
    # The tool returns the error as text, so nothing raises. Log it so it
    # shows in GlitchTip with the request's trace: auth and server failures as
    # warnings, ordinary 4xx (not found, validation) as info.
    level = logging.WARNING if e.status_code in (401, 403) or e.status_code >= 500 else logging.INFO
    logger.log(level, "API error %s: %s", e.status_code, e.detail)
    return f"Error {e.status_code}: {e.detail}"


# ── Workspace tools ────────────────────────────────────────────────────────────


@_tool()
def list_workspaces() -> str:
    """List the workspaces you belong to and your role in each.

    Personal is yours alone. A shared workspace is one other people are in
    too. Inside a workspace, tasks are grouped into projects (list_projects);
    a task with no project is in the workspace's Inbox. Pass a workspace's id or name as `workspace` to the task, comment and
    status tools to act in it; leave it out for Personal. Roles: a viewer can
    only read, a member can change tasks and comments, and an owner can also
    change statuses.
    """
    try:
        return _ok(_current_client().list_workspaces())
    except VtodoAPIError as e:
        return _err(e)


# ── Task tools ─────────────────────────────────────────────────────────────────


@_tool()
def list_tasks(
    status: str | None = None,
    tags: list[str] | None = None,
    exclude_tags: list[str] | None = None,
    include_archived: bool = False,
    include_done: bool = False,
    assignee: str | None = None,
    claimable: bool = False,
    project: int | str | None = None,
    custom_fields: dict[str, Any] | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """List tasks, optionally filtered by project, status slug and/or tags.

    custom_fields keeps tasks whose fields match, e.g. {"Priority":
    "Critical"} or {"Waiting on": "Avery"}; null keeps tasks without it.

    project is a project id or name from list_projects, or "inbox" for tasks
    that aren't in a project. Leave it out for every task in the workspace.

    tags requires a task to have every listed tag; exclude_tags drops any task
    that has any of the listed tags (e.g. "show me everything except `home`").

    assignee is a user id, "me", or "none" for unassigned tasks. claimable
    keeps only tasks nobody holds a live claim on.

    Archived tasks are hidden unless include_archived is true. When no status
    is given, tasks in a done status are hidden unless include_done is true;
    passing a status (e.g. "done") always returns that status's tasks.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        client = _client(workspace, act_as)
        project_filter = None
        if project is not None:
            project_id = _resolve_project(client, project)
            project_filter = "inbox" if project_id is None else project_id
        tasks = client.list_tasks(
            status=status, tags=tags, exclude_tags=exclude_tags,
            assignee=assignee, claimable=claimable, project=project_filter,
            **({"custom_fields": custom_fields} if custom_fields else {}),
        )
        if not include_archived:
            tasks = [t for t in tasks if not t.get("is_archived")]
        if not status and not include_done:
            done_slugs = {s["slug"] for s in client.list_statuses() if s.get("is_done")}
            tasks = [t for t in tasks if t.get("status") not in done_slugs]
        return _ok(tasks)
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def get_task(id: int, workspace: int | str | None = None, act_as: int | str | None = None) -> str:
    """Get a single task by its numeric ID.

    blocked_by lists the tasks that have to be done first, blocks the tasks
    waiting on this one ({id, title, status, is_done} each). is_blocked is
    true while any task in blocked_by isn't done or archived. Change them
    with update_task (add_blocked_by, remove_blocked_by, add_blocks,
    remove_blocks).

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).get_task(id))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def create_task(
    title: str,
    notes: str | None = None,
    status: str | None = None,
    due_date: str | None = None,
    due_time: str | None = None,
    duration_minutes: int | None = None,
    tags: list[str] | None = None,
    recurrence_days: int | None = None,
    recurrence_from: str | None = None,
    assignee: int | str | None = None,
    project: int | str | None = None,
    custom_fields: dict[str, Any] | None = None,
    field_reasons: dict[str, str] | None = None,
    blocked_by: list[int] | None = None,
    blocks: list[int] | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Create a new task. due_date format: YYYY-MM-DD, due_time format: HH:MM.

    custom_fields sets the workspace's fields by name, e.g.
    {"Priority": "Critical", "Size": "M", "Waiting on": "Avery"}. Call
    list_fields to see them and their options. Use fields for what they
    cover instead of tags like "priority-high". A field that asks why
    (Waiting on) needs field_reasons in the same call, e.g.
    {"Waiting on": "Which goal pace, A or B?"}; the reason is posted as a
    comment so the person sees what's needed.

    project is a project id or name from list_projects. Leave it out to put
    the task in the workspace's Inbox.

    duration_minutes is only meaningful alongside due_time. To make the task
    recurring, set recurrence_days (how many days after it's next due) and
    optionally recurrence_from ("completion" (default) or "due_date" — which
    date the next recurrence counts forward from).

    assignee is a user id or name from list_assignees: a person, or an agent
    that will pick the task up by claiming it.

    blocked_by are ids of tasks that have to be done before this one;
    blocks are ids of tasks that wait on this one. They must be in the same
    workspace, and links can't form a loop. If a link is refused the task is
    still created, and the result is {"task": …, "errors": […]}.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        client = _client(workspace, act_as)
        task = client.create_task(
            title,
            notes=notes,
            status=status,
            due_date=due_date,
            due_time=due_time,
            duration_minutes=duration_minutes,
            tags=tags,
            recurrence_days=recurrence_days,
            recurrence_from=recurrence_from,
            assignee=None if assignee is None else _resolve_assignee(client, assignee),
            project=None if project is None else _resolve_project(client, project),
            custom_fields=custom_fields,
            field_reasons=field_reasons,
        )
        if not blocked_by and not blocks:
            return _ok(task)
        return _with_links(client, task["id"], add_blocked_by=blocked_by, add_blocks=blocks)
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def update_task(
    id: int,
    title: str | None = None,
    notes: str | None = None,
    status: str | None = None,
    due_date: str | None = None,
    due_time: str | None = None,
    duration_minutes: int | None = None,
    tags: list[str] | None = None,
    archived: bool | None = None,
    recurrence_days: int | None = None,
    recurrence_from: str | None = None,
    clear_notes: bool = False,
    clear_due_date: bool = False,
    clear_due_time: bool = False,
    clear_duration: bool = False,
    clear_recurrence: bool = False,
    assignee: int | str | None = None,
    clear_assignee: bool = False,
    project: int | str | None = None,
    custom_fields: dict[str, Any] | None = None,
    field_reasons: dict[str, str] | None = None,
    add_blocked_by: list[int] | None = None,
    remove_blocked_by: list[int] | None = None,
    add_blocks: list[int] | None = None,
    remove_blocks: list[int] | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Update one or more fields on an existing task.

    custom_fields sets the workspace's fields by name, e.g.
    {"Priority": "Critical", "Size": "M", "Waiting on": "Avery"}. Call
    list_fields to see them and their options. Use fields for what they
    cover instead of tags like "priority-high". A field that asks why
    (Waiting on) needs field_reasons in the same call, e.g.
    {"Waiting on": "Which goal pace, A or B?"}; the reason is posted as a
    comment so the person sees what's needed.
    Fields you leave out of custom_fields are kept; null or "" clears one.
    To change only why (the same person is still needed, for something
    new), pass just field_reasons. When you clear a field that asks why,
    a field_reasons entry for it is posted as the answer.

    project is a project id or name from list_projects in the task's
    workspace, or "inbox" to take it out of its project. (To move a task to
    another workspace, use move_to_workspace.)

    Omitted fields are left unchanged. notes, due_date, due_time,
    duration_minutes, and recurrence_days can't be blanked out just by
    omitting them (that means "leave as is"), so pass clear_notes=True,
    clear_due_date=True, clear_due_time=True, clear_duration=True, or
    clear_recurrence=True to empty them. Clearing due_date also clears
    due_time (a time-of-day is meaningless without a date) — to reschedule
    to a new date and time in one call, pass due_date together with
    due_time (not clear_due_date). Pass archived=True/False to archive or
    unarchive the task without deleting it. due_time format: HH:MM.
    recurrence_from is "completion" (default) or "due_date". assignee is a
    user id or name from list_assignees; clear_assignee=True unassigns.

    Dependencies: add_blocked_by / remove_blocked_by are ids of tasks that
    have to be done before this one; add_blocks / remove_blocks are ids of
    tasks that wait on this one. Both tasks must be in the same workspace,
    a pair is linked once, and links can't form a loop. If a link change is
    refused, the rest still applies and the result is
    {"task": …, "errors": […]}.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    fields: dict[str, Any] = {}
    if title is not None:
        fields["title"] = title
    if clear_notes:
        fields["notes"] = ""
    elif notes is not None:
        fields["notes"] = notes
    if status is not None:
        fields["status"] = status
    if clear_due_date:
        fields["due_date"] = None
    elif due_date is not None:
        fields["due_date"] = due_date
    if clear_due_time:
        fields["due_time"] = None
    elif due_time is not None:
        fields["due_time"] = due_time
    # A cleared due_date always wins over an explicit due_time in the same
    # call: a bare time-of-day with no date is the exact inconsistency this
    # cascade exists to prevent, so clear_due_date can't be overridden by
    # also passing due_time (pass due_date, not clear_due_date, to reschedule).
    if fields.get("due_date", False) is None:
        fields["due_time"] = None
    if clear_duration:
        fields["duration_minutes"] = None
    elif duration_minutes is not None:
        fields["duration_minutes"] = duration_minutes
    if tags is not None:
        fields["tags"] = tags
    if archived is not None:
        fields["is_archived"] = archived
    if clear_recurrence:
        fields["recurrence_days"] = None
    elif recurrence_days is not None:
        fields["recurrence_days"] = recurrence_days
    if recurrence_from is not None:
        fields["recurrence_from"] = recurrence_from
    try:
        client = _client(workspace, act_as)
        if clear_assignee:
            fields["assignee"] = None
        elif assignee is not None:
            fields["assignee"] = _resolve_assignee(client, assignee)
        if project is not None:
            fields["project"] = _resolve_project(client, project)
        if custom_fields:
            fields["custom_fields"] = custom_fields
        if field_reasons:
            fields["field_reasons"] = field_reasons
        linking = add_blocked_by or remove_blocked_by or add_blocks or remove_blocks
        if fields or not linking:
            task = client.update_task(id, **fields)
            if not linking:
                return _ok(task)
        return _with_links(
            client, id,
            add_blocked_by=add_blocked_by, remove_blocked_by=remove_blocked_by,
            add_blocks=add_blocks, remove_blocks=remove_blocks,
        )
    except VtodoAPIError as e:
        return _err(e)


def _with_links(
    client: VtodoClient,
    task_id: int,
    add_blocked_by: list[int] | None = None,
    remove_blocked_by: list[int] | None = None,
    add_blocks: list[int] | None = None,
    remove_blocks: list[int] | None = None,
) -> str:
    """Apply dependency changes one by one, then return the task. A refused
    change doesn't stop the others; its error comes back next to the task."""
    errors = []
    steps = [
        (client.remove_dependency, "blocked-by", remove_blocked_by, "remove blocked by"),
        (client.remove_dependency, "blocks", remove_blocks, "remove blocks"),
        (client.add_dependency, "blocked-by", add_blocked_by, "blocked by"),
        (client.add_dependency, "blocks", add_blocks, "blocks"),
    ]
    for call, direction, ids, what in steps:
        for other in ids or []:
            try:
                call(task_id, direction, other)
            except VtodoAPIError as e:
                errors.append(f"{what} #{other}: {_err(e)}")
    task = client.get_task(task_id)
    return _ok({"task": task, "errors": errors} if errors else task)


@_tool()
def delete_task(
    id: int,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Delete a task by its numeric ID.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        _client(workspace, act_as).delete_task(id)
        return f"Task {id} deleted."
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def move_task(
    id: int,
    new_status: str,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Move a task to a different status column (pass the status slug).

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).move_task(id, new_status))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def move_to_workspace(
    ids: list[int],
    to: int | str,
    project: int | str | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Move tasks to another workspace (or file them within this one).

    ids are task ids in `workspace` (the one they're in now; leave it out for
    Personal). `to` is the workspace to move them to, by id or name from
    list_workspaces. project is a project in `to`, by id or name; leave it
    out for that workspace's Inbox. Every workspace has the same statuses, so
    each task keeps its status, notes, tags, comments, files and history. An
    assignee who isn't in the other workspace is cleared, and claims are
    released.

    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        client = _client(workspace, act_as)
        target = _resolve_workspace(client, to)
        if target is None:
            target = next(w["id"] for w in client.list_workspaces() if w["kind"] == "personal")
        project_id = None
        if project is not None:
            project_id = _resolve_project(client.in_workspace(target), project)
        return _ok(client.move_to_workspace(ids, target, project_id))
    except VtodoAPIError as e:
        return _err(e)


# ── Project tools ──────────────────────────────────────────────────────────────


@_tool()
def list_projects(
    include_archived: bool = False,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """List a workspace's projects, with how many open tasks each has.

    A workspace is who can see the work; a project is what it's part of
    (Chores, Cars, a trip). Tasks with no project are in the Inbox.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).list_projects(include_archived=include_archived))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def create_project(
    name: str,
    color: str | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Create a project. color is one of marigold, teal, copper, rose, plum,
    sky, sage or slate; leave it out to get one the workspace uses least.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).create_project(name, color=color))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def update_project(
    project: int | str,
    name: str | None = None,
    color: str | None = None,
    archived: bool | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Rename a project, change its color, or archive it (archived=True; it
    leaves the sidebar and its tasks keep it) or restore it (archived=False).
    project is an id or name from list_projects.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    fields: dict[str, Any] = {}
    if name is not None:
        fields["name"] = name
    if color is not None:
        fields["color"] = color
    if archived is not None:
        fields["is_archived"] = archived
    try:
        client = _client(workspace, act_as)
        project_id = _resolve_project(client, project)
        if project_id is None:
            raise VtodoAPIError(400, "The Inbox isn't a project.")
        return _ok(client.update_project(project_id, **fields))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def delete_project(
    project: int | str,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Delete a project. Its tasks aren't deleted: they go to the Inbox.
    project is an id or name from list_projects.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        client = _client(workspace, act_as)
        project_id = _resolve_project(client, project)
        if project_id is None:
            raise VtodoAPIError(400, "The Inbox isn't a project.")
        client.delete_project(project_id)
        return f"Project {project_id} deleted. Its tasks are in the Inbox."
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def reorder_tasks(
    ids: list[int],
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Set the display order of a set of tasks.

    Pass task IDs in the order you want them to appear; the first ID becomes
    order 0, the next order 1, and so on. Tasks you don't own or that aren't
    in the list are left untouched.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        _client(workspace, act_as).reorder_tasks(ids)
        return f"Reordered {len(ids)} task(s)."
    except VtodoAPIError as e:
        return _err(e)



@_tool()
def export_tasks(workspace: int | str | None = None, act_as: int | str | None = None) -> str:
    """Export every task in a workspace as an iCalendar (.ics) document.

    One VTODO per task, done and archived tasks included. Recurring tasks get
    an RRULE; tasks that repeat from completion also carry
    X-VTODO-RECUR-FROM:COMPLETION. Comments, activity, statuses and assignees
    are left out. Returns the file's text, ready to save as a .ics file.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _client(workspace, act_as).export_tasks()
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def import_tasks(
    ics: str,
    dry_run: bool = True,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Import tasks from an iCalendar (.ics) document of VTODOs, e.g. an
    export from vTodo, Todoist, TickTick, Apple Reminders or Thunderbird.

    Defaults to a dry run: nothing is written, and the result says how many
    tasks would be new, updated or skipped, plus any warnings. Show that to
    the user, then call again with dry_run=false to import.

    Tasks are matched on their UID, so importing the same file twice adds
    nothing the second time; matched tasks are updated to what the file says.
    Repeat rules vTodo can't represent (e.g. every Monday and Wednesday) are
    imported as one-off tasks with a warning. Completed tasks go to the done
    column. Events and anything other than VTODOs are ignored.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).import_tasks(ics, dry_run=dry_run))
    except VtodoAPIError as e:
        return _err(e)

# ── Assignment and claim tools ─────────────────────────────────────────────────


@_tool()
def list_agents() -> str:
    """List your agents: sub-accounts that act for you, each with its own
    name in task history, comments and claims.

    If you are one of several AI sessions (workers) sharing this person's
    connection, and they gave you an agent's name, pass it as act_as to every
    tool that changes tasks, comments or claims. Your changes are then made
    and recorded as that agent, and claim_next_task picks up tasks assigned
    to it. An agent can change tasks wherever its person can, but never acts
    as a workspace owner. People add agents in vtodo under Settings → API.
    """
    try:
        return _ok(_current_client().list_agents())
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def list_fields(workspace: int | str | None = None, act_as: int | str | None = None) -> str:
    """List the workspace's custom fields: name, kind ("select" with its
    options, "person", "number", "text", "date", "checkbox") and whether it
    asks why (ask_reason). Set them on tasks with custom_fields in
    create_task and update_task, and filter list_tasks by them.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).list_fields())
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def list_assignees(workspace: int | str | None = None, act_as: int | str | None = None) -> str:
    """List who tasks can be assigned to: people who can change the
    workspace's tasks (kind "human") and their agents (kind "agent").

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).list_assignees())
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def claim_task(
    id: int,
    lease_seconds: int | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Claim a task so no one else picks it up, or renew your claim.

    The claim lasts lease_seconds (default 900, 30 to 86400) and then lapses.
    Claim again before then to keep it. Fails with 409 while someone else
    holds it. Moving the task to a done status releases the claim.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).claim_task(id, lease_seconds))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def release_task(
    id: int,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Drop the claim on a task so someone else can pick it up. A person can
    release anyone's claim; an agent only its own.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).release_task(id))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def claim_next_task(
    lease_seconds: int | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Claim the next open task assigned to you that nobody is working on, in
    board order. Returns the task, or a message when there's nothing waiting.
    lease_seconds works as in claim_task.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        task = _client(workspace, act_as).claim_next_task(lease_seconds)
    except VtodoAPIError as e:
        return _err(e)
    if task is None:
        return "No assigned tasks are waiting."
    return _ok(task)


# ── Comment tools ──────────────────────────────────────────────────────────────


@_tool()
def list_comments(
    task_id: int,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """List all comments on a task.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).list_comments(task_id))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def add_comment(
    task_id: int,
    body: str,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Add a comment to a task without editing it.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).add_comment(task_id, body))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def delete_comment(
    comment_id: int,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Delete a task comment by its ID.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        _client(workspace, act_as).delete_comment(comment_id)
        return f"Comment {comment_id} deleted."
    except VtodoAPIError as e:
        return _err(e)


# ── Attachment tools ───────────────────────────────────────────────────────────
#
# Same shape as vPages: a file already on disk goes create_attachment_upload →
# `curl -T` → attach. Small files you're composing can go inline with
# add_attachment (base64, up to 1 MB).

MAX_INLINE_UPLOAD = 1024 * 1024
MAX_TEXT_READ = 256 * 1024
_TEXT_TYPES = {"text/plain", "text/markdown", "text/csv"}


@_tool()
def list_attachments(
    task_id: int,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """List the files on a task, including those on its comments (`comment`
    is the comment id, or null for the task itself).

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).list_attachments(task_id))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def get_attachment(
    id: int,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Get one attachment. A text, Markdown or CSV file up to 256 KB comes
    back with its `text`. Anything else comes back with `link`, a URL to the
    bytes that works for 5 minutes (download it with curl if you need it).

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        client = _client(workspace, act_as)
        info = client.get_attachment(id)
        info.pop("download_url", None)
        if info["content_type"] in _TEXT_TYPES and info["size"] <= MAX_TEXT_READ:
            info["text"] = client.fetch_attachment(id, MAX_TEXT_READ).decode("utf-8", errors="replace")
        else:
            info["link"] = client.attachment_link(id)
        return _ok(info)
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def create_attachment_upload(
    task_id: int,
    filename: str,
    size: int,
    content_type: str = "",
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Step 1 of attaching a file that's on disk (up to 25 MB).

    Returns `upload_id`, `upload_url` and a `curl` command. Run the command
    (it PUTs the file straight to storage; the size and Content-Type must
    match exactly), then call attach with the upload_id within 15 minutes.
    `size` is the file's size in bytes (`wc -c < file`). content_type is
    guessed from the filename when left empty.

    Allowed: images (jpeg, png, webp, gif, heic), PDF, txt/md/csv,
    docx/xlsx/pptx, odt/ods/odp. No zip, no macro-enabled Office files.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        up = _client(workspace, act_as).start_attachment_upload(task_id, filename, content_type, size)
    except VtodoAPIError as e:
        return _err(e)
    ctype = up["upload_headers"].get("Content-Type", "")
    return _ok({
        "upload_id": up["file_id"],
        "upload_url": up["upload_url"],
        "upload_headers": up["upload_headers"],
        "expires_at": up["expires_at"],
        "curl": f"curl -sS --fail -T <path-to-{filename}> -H 'Content-Type: {ctype}' '{up['upload_url']}'",
        "next": f"attach(task_id={task_id}, upload_id=\"{up['file_id']}\")",
    })


@_tool()
def attach(
    task_id: int,
    upload_id: str,
    comment_id: int | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Step 2: attach an uploaded file (from create_attachment_upload) to the
    task, or to one of its comments with comment_id. The file's bytes are
    checked; a file that isn't what its name says is refused and deleted.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).finish_attachment_upload(task_id, upload_id, comment_id))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def add_attachment(
    task_id: int,
    filename: str,
    content_base64: str,
    content_type: str = "",
    comment_id: int | None = None,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Attach a small file (up to 1 MB) sent inline as base64, for when you
    can't run curl. For a file on disk, use create_attachment_upload instead.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    import base64
    import binascii

    if len(content_base64) > (MAX_INLINE_UPLOAD * 4) // 3 + 8:
        return "Error 413: Inline files are limited to 1 MB. Use create_attachment_upload."
    try:
        data = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError):
        return "Error 400: content_base64 isn't valid base64."
    if len(data) > MAX_INLINE_UPLOAD:
        return "Error 413: Inline files are limited to 1 MB. Use create_attachment_upload."
    try:
        return _ok(_client(workspace, act_as).upload_attachment(task_id, filename, data, content_type, comment_id))
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def delete_attachment(
    id: int,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Delete an attachment. Its uploader or a workspace owner can.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        _client(workspace, act_as).delete_attachment(id)
        return f"Attachment {id} deleted."
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def list_activity(
    task_id: int,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """List a task's change history, oldest first: who (actor), where from
    (source: web, api, mcp, system), what (action, field) and the old/new
    values. Note text and comment bodies are not included, only that they
    changed.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).list_activity(task_id))
    except VtodoAPIError as e:
        return _err(e)


# ── Status tools ───────────────────────────────────────────────────────────────


@_tool()
def list_statuses(workspace: int | str | None = None, act_as: int | str | None = None) -> str:
    """List the workspace's statuses: Backlog, To Do, In Progress and Done,
    the same four in every workspace.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).list_statuses())
    except VtodoAPIError as e:
        return _err(e)


@_tool()
def update_status(
    slug: str,
    color: str,
    workspace: int | str | None = None,
    act_as: int | str | None = None,
) -> str:
    """Change a status's color (a hex string like #ff0000, or "" for the default).

    Every workspace has the same four statuses (backlog, todo, in_progress,
    done); they can't be added, removed, renamed or reordered.

    workspace is a workspace id or name from list_workspaces. Leave it out for Personal.
    act_as is one of your agents (id or name from list_agents). Leave it out to act as yourself.
    """
    try:
        return _ok(_client(workspace, act_as).update_status(slug, color=color))
    except VtodoAPIError as e:
        return _err(e)


# ── Resources ──────────────────────────────────────────────────────────────────


@_resource("vtodo://statuses")
def resource_statuses() -> str:
    """All task statuses — useful context before creating or moving tasks."""
    try:
        return _ok(_current_client().list_statuses())
    except VtodoAPIError as e:
        return _err(e)


@_resource("vtodo://tasks/today")
def resource_tasks_today() -> str:
    """Tasks whose due_date is today."""
    try:
        today = date.today().isoformat()
        tasks = _current_client().list_tasks()
        due_today = [t for t in tasks if t.get("due_date") == today]
        return _ok(due_today)
    except VtodoAPIError as e:
        return _err(e)


@_resource("vtodo://tasks/overdue")
def resource_tasks_overdue() -> str:
    """Tasks past their due_date that have not been completed."""
    try:
        today = date.today().isoformat()
        tasks = _current_client().list_tasks()
        overdue = [
            t for t in tasks
            if t.get("due_date") and t["due_date"] < today and not t.get("completed_at")
        ]
        return _ok(overdue)
    except VtodoAPIError as e:
        return _err(e)


def main() -> None:
    """`python -m mcp_server`: stdio, as the account VTODO_API_TOKEN belongs
    to, calling the vtodo at VTODO_API_URL. Over HTTP the server is part of
    the web process instead (config/asgi.py)."""
    global _settings, _stdio_client

    import observability

    _settings = load_stdio_settings()
    _stdio_client = VtodoClient(_settings.api_url, _settings.api_token)
    # Errors, traces and logs to GlitchTip; off without SENTRY_DSN.
    observability.init("mcp")
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(asctime)s %(name)s trace=%(trace_id)s %(message)s",
    )
    for handler in logging.getLogger().handlers:
        handler.addFilter(observability.TraceIdFilter())
    mcp.run(transport="stdio")
