from django.conf import settings
from django.db import models


class Board(models.Model):
    """One board per workspace. `user` is who created it, if they still exist."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="boards",
    )
    workspace = models.OneToOneField(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="board",
    )
    name = models.CharField(max_length=255, default="My Board")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.user})"


class SavedFilter(models.Model):
    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="saved_filters")
    name = models.CharField(max_length=255)
    filter_config = models.JSONField(default=dict)
    # A TaskFilter's config (apps/boards/filtering.py): the filters, plus the
    # list's sort, grouping and "show done".
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        unique_together = [("board", "name")]

    def __str__(self):
        return f"{self.name} ({self.board})"
