from django.urls import path

from . import views_list, views_move

app_name = "list"

urlpatterns = [
    path("", views_list.ListView.as_view(), name="list"),
    path("layout/", views_list.ListLayoutView.as_view(), name="layout"),
    path("groups/toggle/", views_list.ListGroupToggleView.as_view(), name="group-toggle"),
    path("bulk/", views_move.ListBulkView.as_view(), name="bulk"),
    path("move-workspace/", views_move.ListMoveWorkspaceView.as_view(), name="move-workspace"),
]
