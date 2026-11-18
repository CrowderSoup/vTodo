from django.urls import path

from . import views_my_work

app_name = "my_work"

urlpatterns = [
    path("", views_my_work.MyWorkView.as_view(), name="home"),
    path("later/", views_my_work.LaterView.as_view(), name="later"),
    path("tasks/<int:pk>/complete/", views_my_work.MyWorkCompleteView.as_view(), name="complete"),
]
