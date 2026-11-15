"""Queue vUpload deletes in the same transaction as the vTodo delete."""

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from apps.attachments.models import Attachment, PendingDeletion
from apps.workspaces.models import Workspace


def _process_after_commit():
    from apps.attachments.services import process_pending_deletions

    def run():
        try:
            process_pending_deletions()
        except Exception:  # the beat task retries; never fail the request
            import logging

            logging.getLogger(__name__).exception("vUpload deletes failed; will retry")

    transaction.on_commit(run)


@receiver(post_delete, sender=Attachment)
def queue_file_deletion(sender, instance, origin=None, **kwargs):
    # A workspace going away (directly, or with its owner's account) deletes
    # every file in one owner call, queued below. No need for one per file.
    if isinstance(origin, Workspace) or isinstance(origin, _user_model()):
        return
    PendingDeletion.objects.create(kind=PendingDeletion.KIND_FILE, target=str(instance.file_id))
    _process_after_commit()


@receiver(pre_delete, sender=Workspace)
def queue_owner_deletion(sender, instance, **kwargs):
    """Delete the workspace's files in vUpload.

    Usually that's one call for everything under its owner. But a task that
    moved to another workspace took its files along while vUpload still keeps
    them under this owner, so then only this workspace's own files go, one by
    one. Files that moved in from elsewhere are kept under their old owner and
    go one by one too."""
    from apps.attachments.services import owner_for

    owner = owner_for(instance.pk)
    here = Attachment.objects.filter(workspace=instance)
    moved_away = Attachment.objects.filter(vupload_owner=owner).exclude(workspace=instance).exists()
    one_by_one = here if moved_away else here.exclude(vupload_owner=owner)
    PendingDeletion.objects.bulk_create(
        PendingDeletion(kind=PendingDeletion.KIND_FILE, target=str(file_id))
        for file_id in one_by_one.values_list("file_id", flat=True)
    )
    if not moved_away:
        PendingDeletion.objects.create(kind=PendingDeletion.KIND_OWNER, target=owner)
    _process_after_commit()


def _user_model():
    from django.apps import apps

    return apps.get_model(settings.AUTH_USER_MODEL)
