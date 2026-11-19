from django.http import Http404

from apps.workspaces.access import request_memo, workspace_for
from apps.workspaces.models import Membership

from .models import Board


def board_for_workspace(workspace_id):
    """The workspace's board, or None. Read once per request (request_memo):
    the page and the sidebar both ask for it."""
    return request_memo(
        ("board", workspace_id),
        lambda: Board.objects.filter(workspace_id=workspace_id).first(),
    )


def resolve_board(user):
    board = board_for_workspace(workspace_for(user).pk)
    if board is None:
        raise Http404("No board.")
    return board


def user_can_access_board(user, board):
    return Membership.objects.filter(user=user, workspace_id=board.workspace_id).exists()
