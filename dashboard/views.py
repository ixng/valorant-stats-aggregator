from django.shortcuts import render


def index(request):
    """The dashboard's front page. A placeholder until PR 2 builds the panels."""
    return render(request, "dashboard/index.html")
