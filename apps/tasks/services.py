def provision_statuses(*, user, workspace=None):
    """Give a workspace vTodo's statuses: Backlog, To Do, In Progress, Done.

    Every workspace has the same four (DEFAULT_STATUS_DEFS); only their
    colours can change. Missing ones are created, so this is safe to run
    again. `workspace` defaults to the user's personal workspace.
    """
    from apps.tasks.models import DEFAULT_STATUS_DEFS, TaskStatus
    from apps.workspaces.services import ensure_personal_workspace

    if workspace is None:
        workspace = ensure_personal_workspace(user)

    existing = set(TaskStatus.objects.filter(workspace=workspace).values_list("slug", flat=True))
    for name, slug, order, is_done in DEFAULT_STATUS_DEFS:
        if slug in existing:
            continue
        TaskStatus.objects.create(
            user=user,
            workspace=workspace,
            name=name,
            slug=slug,
            order=order,
            is_done=is_done,
        )
