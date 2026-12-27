from django.urls import path

from . import views

app_name = "waitlist"

urlpatterns = [
    path("", views.LandingView.as_view(), name="landing"),
    path("waitlist/", views.JoinView.as_view(), name="join"),
    path("waitlist/confirm/<str:token>/", views.ConfirmView.as_view(), name="confirm"),
]
