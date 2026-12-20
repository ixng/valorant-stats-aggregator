from django.urls import path

from . import views

app_name = "dashboard"

# The Worker's scheme, no trailing slash: /stats/combined is the overview and
# /stats/combined/agent the agent split, in HTML here and JSON there. An
# account is "combined" or "name#tag", with the # written %23.
urlpatterns = [
    path("", views.index, name="index"),
    path("stats/<str:account>", views.stats, name="overall"),
    path("stats/<str:account>/<str:split>", views.stats, name="stats"),
    path("status", views.status, name="status"),
]
