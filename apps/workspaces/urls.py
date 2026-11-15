from django.urls import path

from apps.boards import views_projects

from . import views

app_name = "workspaces"

urlpatterns = [
    path("switch/", views.SwitchWorkspaceView.as_view(), name="switch"),
    path("<int:pk>/", views_projects.OpenWorkspaceView.as_view(), name="open"),
    path("<int:pk>/inbox/", views_projects.OpenInboxView.as_view(), name="inbox"),
    path("fold/", views.FoldWorkspaceView.as_view(), name="fold"),
    path("new/", views.CreateWorkspaceView.as_view(), name="create"),
    path("members/add/", views.MemberAddView.as_view(), name="member-add"),
    path("members/<int:pk>/role/", views.MemberRoleView.as_view(), name="member-role"),
    path("members/<int:pk>/remove/", views.MemberRemoveView.as_view(), name="member-remove"),
]
