from django.urls import path

from . import views

app_name = "users"

urlpatterns = [
    path("", views.SettingsGeneralView.as_view(), name="settings"),
    path("export.ics", views.TaskExportView.as_view(), name="task-export"),
    path("import/", views.TaskImportView.as_view(), name="task-import"),
    path("board/", views.SettingsBoardView.as_view(), name="settings-board"),
    path("api/", views.SettingsApiView.as_view(), name="settings-api"),
    path("calendar/", views.SettingsCalendarView.as_view(), name="settings-calendar"),
    path("statuses/<int:pk>/color/", views.TaskStatusColorUpdateView.as_view(), name="status-color-update"),
    path("fields/", views.FieldCreateView.as_view(), name="field-create"),
    path("fields/preset/", views.FieldPresetView.as_view(), name="field-preset"),
    path("fields/<int:pk>/", views.FieldUpdateView.as_view(), name="field-update"),
    path("fields/<int:pk>/move/", views.FieldMoveView.as_view(), name="field-move"),
    path("fields/<int:pk>/delete/", views.FieldDeleteView.as_view(), name="field-delete"),
    path("saved-views/<int:pk>/delete/", views.SavedViewDeleteView.as_view(), name="saved-view-delete"),
    path("api-token/", views.ApiTokenView.as_view(), name="api-token"),
    path("api-token/regenerate/", views.ApiTokenRegenerateView.as_view(), name="api-token-regenerate"),
    path("devices/<int:pk>/revoke/", views.DeviceTokenRevokeView.as_view(), name="device-revoke"),
    path("apps/<int:pk>/revoke/", views.OAuthAppRevokeView.as_view(), name="oauth-app-revoke"),
    path("agents/create/", views.AgentCreateView.as_view(), name="agent-create"),
    path("agents/<int:pk>/rename/", views.AgentRenameView.as_view(), name="agent-rename"),
    path("agents/<int:pk>/token/", views.AgentTokenView.as_view(), name="agent-token"),
    path("agents/<int:pk>/delete/", views.AgentDeleteView.as_view(), name="agent-delete"),
]
