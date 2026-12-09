from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AgentViewSet,
    TaskFieldViewSet,
    AssigneeViewSet,
    AttachmentViewSet,
    GoogleSignInView,
    MeView,
    ProjectViewSet,
    SignOutView,
    TaskCommentViewSet,
    TaskStatusViewSet,
    TaskViewSet,
    WhoAmIView,
    WorkspaceViewSet,
)

router = DefaultRouter()
router.register("tasks", TaskViewSet, basename="task")
router.register("statuses", TaskStatusViewSet, basename="taskstatus")
router.register("comments", TaskCommentViewSet, basename="taskcomment")
router.register("workspaces", WorkspaceViewSet, basename="workspace")
router.register("projects", ProjectViewSet, basename="project")
router.register("agents", AgentViewSet, basename="agent")
router.register("fields", TaskFieldViewSet, basename="taskfield")
router.register("assignees", AssigneeViewSet, basename="assignee")
router.register("attachments", AttachmentViewSet, basename="attachment")

urlpatterns = [
    path("me/", MeView.as_view(), name="api-me"),
    path("auth/google/", GoogleSignInView.as_view(), name="google-sign-in"),
    path("auth/sign-out/", SignOutView.as_view(), name="sign-out"),
    path("mcp/whoami/", WhoAmIView.as_view(), name="mcp-whoami"),
] + router.urls
