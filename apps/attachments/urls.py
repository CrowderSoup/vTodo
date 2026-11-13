from django.urls import path

from apps.attachments import views

app_name = "attachments"

urlpatterns = [
    path("tasks/<int:pk>/attachments/start/", views.AttachmentStartView.as_view(), name="start"),
    path("tasks/<int:pk>/attachments/finish/", views.AttachmentFinishView.as_view(), name="finish"),
    path("tasks/<int:pk>/attachments/<int:attachment_pk>/", views.AttachmentDownloadView.as_view(), name="download"),
    path("tasks/<int:pk>/attachments/<int:attachment_pk>/delete/", views.AttachmentDeleteView.as_view(), name="delete"),
]
