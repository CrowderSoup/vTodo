from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View


def _available_timezones():
    from zoneinfo import available_timezones

    return sorted(available_timezones())


class HomeView(LoginRequiredMixin, View):
    """Where sign-in and the logo land: My work, from every workspace."""

    def get(self, request):
        return redirect("my_work:home")


def _active_oauth_apps(user):
    """Connected OAuth applications with an active refresh or access token for `user`."""
    from django.utils import timezone
    from oauth2_provider.models import get_access_token_model, get_refresh_token_model

    RefreshToken = get_refresh_token_model()
    AccessToken = get_access_token_model()
    now = timezone.now()

    apps_by_id = {}
    refreshes = (
        RefreshToken.objects.filter(user=user, revoked__isnull=True, application__isnull=False)
        .select_related("application")
        .order_by("-updated")
    )
    for rt in refreshes:
        entry = apps_by_id.setdefault(
            rt.application_id,
            {
                "id": rt.application_id,
                "name": rt.application.name or rt.application.client_id,
                "created": rt.created,
                "updated": rt.updated,
            },
        )
        if rt.updated and (entry["updated"] is None or rt.updated > entry["updated"]):
            entry["updated"] = rt.updated
        if rt.created and (entry["created"] is None or rt.created < entry["created"]):
            entry["created"] = rt.created

    tokens = (
        AccessToken.objects.filter(user=user, application__isnull=False, expires__gt=now)
        .select_related("application")
        .order_by("-updated")
    )
    for tok in tokens:
        entry = apps_by_id.get(tok.application_id)
        if entry is None:
            apps_by_id[tok.application_id] = {
                "id": tok.application_id,
                "name": tok.application.name or tok.application.client_id,
                "created": tok.created,
                "updated": tok.updated,
            }
        elif tok.updated and (entry["updated"] is None or tok.updated > entry["updated"]):
            entry["updated"] = tok.updated

    return sorted(apps_by_id.values(), key=lambda a: a["updated"] or a["created"], reverse=True)


class SettingsGeneralView(LoginRequiredMixin, View):
    def get(self, request):
        from apps.accounts.linking import settings_connection_context
        from apps.users.selectors import primary_email

        context = {
            "timezones": _available_timezones(),
            "signed_in_email": primary_email(request.user),
            "devices": request.user.device_tokens.all(),
            "oauth_apps": _active_oauth_apps(request.user),
            "active_tab": "general",
        }
        context.update(settings_connection_context(request.user))
        return render(request, "users/settings/general.html", context)

    def post(self, request):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        user = request.user
        display_name = request.POST.get("display_name", "").strip()

        tzname = request.POST.get("timezone", "").strip()
        if tzname:
            try:
                ZoneInfo(tzname)
            except (ZoneInfoNotFoundError, ValueError):
                messages.error(request, "That's not a recognized timezone.")
                return redirect(reverse("users:settings"))

        update_fields = ["display_name"]
        user.display_name = display_name
        if tzname:
            user.timezone = tzname
            update_fields.append("timezone")

        user.save(update_fields=update_fields)

        messages.success(request, "Settings saved.")
        return redirect(reverse("users:settings"))


class TaskExportView(LoginRequiredMixin, View):
    """Download the active workspace's tasks as an iCalendar (.ics) file."""

    def get(self, request):
        from apps.tasks.ical import export_response
        from apps.workspaces.access import active_workspace

        return export_response(active_workspace(request))


class TaskImportView(LoginRequiredMixin, View):
    """Import an .ics file into the active workspace, in two steps: posting a
    file shows a preview (a dry run), and confirming it imports. The preview
    carries the file's text in a hidden field, so nothing is kept between the
    two requests and the confirm step works it out again from scratch."""

    def get(self, request):
        return redirect(reverse("users:settings-board"))

    def post(self, request):
        from apps.tasks import ical_import
        from apps.tasks.models import TaskActivity
        from apps.workspaces.access import active_workspace, ensure_can_write

        ensure_can_write(request)
        workspace = active_workspace(request)

        confirm = request.POST.get("confirm") == "1"
        if confirm:
            text = request.POST.get("ics", "")
            filename = request.POST.get("filename", "")
        else:
            upload = request.FILES.get("file")
            if upload is None:
                messages.error(request, "Choose an .ics file to import.")
                return redirect(reverse("users:settings-board"))
            filename = upload.name
            if upload.size > ical_import.MAX_BYTES:
                messages.error(request, "That file is too big. The limit is 2 MB.")
                return redirect(reverse("users:settings-board"))
            try:
                text = upload.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                messages.error(request, "That file isn't UTF-8 text, so it can't be an .ics file.")
                return redirect(reverse("users:settings-board"))

        try:
            result = ical_import.import_ics(
                text,
                workspace=workspace,
                user=request.user,
                dry_run=not confirm,
                source=TaskActivity.SOURCE_WEB,
                floating_tz=ical_import.user_zone(request.user),
            )
        except ical_import.IcsImportError as e:
            messages.error(request, str(e))
            return redirect(reverse("users:settings-board"))

        if confirm:
            messages.success(request, f"Imported {filename or 'the file'}: {result.summary}.")
            for warning in result.warnings[:5]:
                messages.warning(request, warning)
            if len(result.warnings) > 5:
                messages.warning(request, f"…and {len(result.warnings) - 5} more warnings.")
            return redirect(reverse("users:settings-board"))

        context = {
            "result": result,
            "ics": text,
            "filename": filename,
            "active_tab": "board",
        }
        return render(request, "users/settings/import_preview.html", context)


def _saved_filters_with_labels(board):
    from apps.boards.filtering import parse_lane_key
    from apps.tasks.models import TaskStatus

    statuses_by_pk = {
        s.pk: s.name for s in TaskStatus.objects.filter(workspace_id=board.workspace_id)
    }
    saved_filters = list(board.saved_filters.all())
    for sf in saved_filters:
        labels = []
        for key in sf.filter_config.get("hidden_lanes", []):
            kind, pk = parse_lane_key(key)
            if kind == "status":
                labels.append(statuses_by_pk.get(pk, ""))
        sf.hidden_column_labels = labels
    return saved_filters


def _member_rows(workspace):
    memberships = (
        workspace.memberships.select_related("user")
        .prefetch_related("user__email_identities")
        .order_by("joined_at")
    )
    rows = []
    for membership in memberships:
        verified = sorted(
            (item for item in membership.user.email_identities.all() if item.verified),
            key=lambda item: item.created_at,
        )
        identity = verified[0] if verified else None
        email = identity.email if identity else ""
        rows.append({
            "membership": membership,
            "email": email,
            "name": membership.user.display_name or email or membership.user.username,
        })
    return rows


class SettingsBoardView(LoginRequiredMixin, View):
    def get(self, request):
        from apps.boards.selectors import resolve_board
        from apps.tasks.selectors import visible_statuses_qs
        from apps.workspaces.access import active_workspace

        workspace = active_workspace(request)
        board = resolve_board(request.user)
        statuses = list(visible_statuses_qs(request.user).order_by("order"))
        saved_filters = _saved_filters_with_labels(board)

        from apps.tasks.models import Project
        from apps.tasks.projects import fold_blockers, fold_targets

        membership = getattr(request, "workspace_membership", None)
        fold_reason = fold_targets_list = None
        if membership is not None and membership.can_admin() and workspace.kind == "shared":
            fold_targets_list = fold_targets(request.user, workspace)
            if not fold_targets_list:
                # Say why, using the personal workspace (always a target).
                from apps.workspaces.services import ensure_personal_workspace

                fold_reason = fold_blockers(request.user, workspace, ensure_personal_workspace(request.user))

        context = {
            "statuses": statuses,
            "board": board,
            "saved_filters": saved_filters,
            "members": _member_rows(workspace),
            "archived_projects": Project.objects.filter(workspace=workspace, is_archived=True),
            **_field_list_context(request),
            "fold_targets": fold_targets_list,
            "fold_reason": fold_reason,
            "active_tab": "board",
        }
        return render(request, "users/settings/board.html", context)


class SettingsCalendarView(LoginRequiredMixin, View):
    def get(self, request):
        from apps.integrations.models import GoogleCalendarConnection

        connection = GoogleCalendarConnection.objects.filter(user=request.user).first()
        context = {"connection": connection, "active_tab": "calendar"}
        return render(request, "users/settings/calendar.html", context)


def _agents(user):
    from django.db.models import Max

    from apps.users.agents import agents_of

    return agents_of(user).annotate(last_used_at=Max("device_tokens__last_used_at"))


class SettingsApiView(LoginRequiredMixin, View):
    def get(self, request):
        context = {
            "active_tab": "api",
            "devices": request.user.device_tokens.all(),
            "agents": _agents(request.user),
        }
        return render(request, "users/settings/api.html", context)


class AgentCreateView(LoginRequiredMixin, View):
    def post(self, request):
        from django.core.exceptions import ValidationError

        from apps.users.agents import create_agent

        context = {}
        try:
            agent, raw = create_agent(parent=request.user, name=request.POST.get("name", ""))
        except ValidationError as exc:
            context["agent_error"] = exc.messages[0]
        else:
            context.update(new_token=raw, new_token_agent=agent)
        context["agents"] = _agents(request.user)
        return render(request, "users/_agents.html", context)


class AgentRenameView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from django.core.exceptions import ValidationError

        from apps.users.agents import agents_of, rename_agent

        agent = get_object_or_404(agents_of(request.user), pk=pk)
        context = {}
        try:
            rename_agent(agent, request.POST.get("name", ""))
        except ValidationError as exc:
            context["agent_error"] = exc.messages[0]
        context["agents"] = _agents(request.user)
        return render(request, "users/_agents.html", context)


class AgentTokenView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from apps.users.agents import agents_of, reissue_agent_token

        agent = get_object_or_404(agents_of(request.user), pk=pk)
        raw = reissue_agent_token(agent)
        context = {"new_token": raw, "new_token_agent": agent, "agents": _agents(request.user)}
        return render(request, "users/_agents.html", context)


class AgentDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from apps.users.agents import agents_of

        agents_of(request.user).filter(pk=pk).delete()
        return render(request, "users/_agents.html", {"agents": _agents(request.user)})


class DeviceTokenRevokeView(LoginRequiredMixin, View):
    def post(self, request, pk):
        request.user.device_tokens.filter(pk=pk).delete()
        return render(request, "users/_device_tokens.html", {"devices": request.user.device_tokens.all()})


class OAuthAppRevokeView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from django.db import transaction
        from oauth2_provider.models import (
            get_access_token_model,
            get_application_model,
            get_device_grant_model,
            get_refresh_token_model,
        )

        RefreshToken = get_refresh_token_model()
        AccessToken = get_access_token_model()
        DeviceGrant = get_device_grant_model()
        Application = get_application_model()

        with transaction.atomic():
            refreshes = list(
                RefreshToken.objects.filter(
                    user=request.user, application_id=pk, revoked__isnull=True
                )
            )
            for rt in refreshes:
                rt.revoke()
            AccessToken.objects.filter(user=request.user, application_id=pk).delete()
            app = Application.objects.filter(pk=pk).only("client_id").first()
            if app is not None:
                DeviceGrant.objects.filter(user=request.user, client_id=app.client_id).delete()

        return render(
            request,
            "users/_oauth_apps.html",
            {"oauth_apps": _active_oauth_apps(request.user)},
        )


def _status_list_context(request):
    from apps.tasks.selectors import visible_statuses_qs

    return {
        "statuses": list(visible_statuses_qs(request.user).order_by("order")),
    }


class TaskStatusColorUpdateView(LoginRequiredMixin, View):
    def post(self, request, pk):
        import re

        from apps.tasks.models import TaskStatus
        from apps.workspaces.access import active_workspace, ensure_can_admin

        ensure_can_admin(request)
        status = get_object_or_404(TaskStatus, workspace=active_workspace(request), pk=pk)

        color = request.POST.get("color", "").strip()
        if color and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            return HttpResponse(status=422)

        status.color = color
        status.save(update_fields=["color"])

        return render(request, "users/_status_list.html", _status_list_context(request))


class SavedViewDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from apps.boards.models import SavedFilter
        from apps.boards.selectors import user_can_access_board
        from apps.workspaces.access import active_workspace, ensure_can_admin

        ensure_can_admin(request)
        saved_filter = get_object_or_404(SavedFilter.objects.select_related("board"), pk=pk)
        if (
            not user_can_access_board(request.user, saved_filter.board)
            or saved_filter.board.workspace_id != active_workspace(request).pk
        ):
            raise Http404()
        board = saved_filter.board
        saved_filter.delete()
        saved_filters = _saved_filters_with_labels(board)
        return render(request, "users/_saved_views_list.html", {"saved_filters": saved_filters})


class ApiTokenView(LoginRequiredMixin, View):
    def get(self, request):
        from rest_framework.authtoken.models import Token

        token, _ = Token.objects.get_or_create(user=request.user)
        return render(request, "users/_api_token.html", {"api_token": token.key})


class ApiTokenRegenerateView(LoginRequiredMixin, View):
    def post(self, request):
        from rest_framework.authtoken.models import Token

        Token.objects.filter(user=request.user).delete()
        token = Token.objects.create(user=request.user)
        return render(request, "users/_api_token.html", {"api_token": token.key})


# ── Custom task fields (Settings → Workspace → Fields) ─────────────────────────


def _field_list_context(request, error=""):
    from apps.tasks.fields import PRESETS
    from apps.tasks.models import TaskField
    from apps.workspaces.access import active_workspace

    workspace = active_workspace(request)
    return {
        "task_fields": list(TaskField.objects.filter(workspace=workspace)),
        "field_kinds": TaskField.KIND_CHOICES,
        "field_presets": [(key, preset["label"], preset["help"]) for key, preset in PRESETS.items()],
        "field_error": error,
    }


def _render_fields(request, error=""):
    return render(request, "users/_field_list.html", _field_list_context(request, error))


def _workspace_field(request, pk):
    from apps.tasks.models import TaskField
    from apps.workspaces.access import active_workspace, ensure_can_admin

    ensure_can_admin(request)
    return get_object_or_404(TaskField, workspace=active_workspace(request), pk=pk)


class FieldCreateView(LoginRequiredMixin, View):
    def post(self, request):
        from apps.tasks.fields import FieldError, create_field
        from apps.workspaces.access import active_workspace, ensure_can_admin

        ensure_can_admin(request)
        try:
            create_field(
                active_workspace(request),
                name=request.POST.get("name", ""),
                kind=request.POST.get("kind", ""),
                options_text=request.POST.get("options", ""),
                ask_reason=request.POST.get("ask_reason") == "1",
            )
        except FieldError as err:
            return _render_fields(request, err.message)
        return _render_fields(request)


class FieldUpdateView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from apps.tasks.fields import FieldError, update_field

        task_field = _workspace_field(request, pk)
        try:
            update_field(
                task_field,
                name=request.POST.get("name"),
                options_text=request.POST.get("options") if "options" in request.POST else None,
                ask_reason=request.POST.get("ask_reason") == "1",
            )
        except FieldError as err:
            return _render_fields(request, err.message)
        return _render_fields(request)


class FieldMoveView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from apps.tasks.fields import move_field

        move_field(_workspace_field(request, pk), -1 if request.POST.get("direction") == "up" else 1)
        return _render_fields(request)


class FieldDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk):
        from apps.tasks.fields import delete_field

        delete_field(_workspace_field(request, pk))
        return _render_fields(request)


class FieldPresetView(LoginRequiredMixin, View):
    def post(self, request):
        from apps.tasks.fields import FieldError, apply_preset
        from apps.workspaces.access import active_workspace, ensure_can_admin

        ensure_can_admin(request)
        try:
            added = apply_preset(active_workspace(request), request.POST.get("preset", ""))
        except FieldError as err:
            return _render_fields(request, err.message)
        if not added:
            return _render_fields(request, "This workspace already has every field in that preset.")
        return _render_fields(request)
