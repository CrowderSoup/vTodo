from django.db.models import Count

from apps.attachments.models import Attachment


def set_attachment_counts(tasks):
    """Set `attachment_count` on each task with one query; returns the list."""
    tasks = list(tasks)
    counts = dict(
        Attachment.objects.filter(task_id__in=[t.pk for t in tasks])
        .values_list("task_id")
        .annotate(n=Count("pk"))
    )
    for t in tasks:
        t.attachment_count = counts.get(t.pk, 0)
    return tasks


def task_attachments(task):
    """Files on the task itself (not on one of its comments)."""
    return list(task.attachments.filter(comment__isnull=True).select_related("uploaded_by"))


def comment_attachments(task):
    """{comment id: [attachments]} for the task's comments."""
    out = {}
    for a in task.attachments.filter(comment__isnull=False).select_related("uploaded_by"):
        out.setdefault(a.comment_id, []).append(a)
    return out
