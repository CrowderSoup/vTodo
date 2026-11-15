from django.urls import path

from . import views_projects

app_name = "projects"

urlpatterns = [
    path("new/", views_projects.ProjectCreateView.as_view(), name="create"),
    path("<int:pk>/", views_projects.OpenProjectView.as_view(), name="open"),
    path("<int:pk>/edit/", views_projects.ProjectUpdateView.as_view(), name="update"),
    path("<int:pk>/archive/", views_projects.ProjectArchiveView.as_view(), name="archive"),
    path("<int:pk>/delete/", views_projects.ProjectDeleteView.as_view(), name="delete"),
]
