from django.shortcuts import render

from pitstop.service.season_snapshot import context_from_payload, get_snapshot


def index(request):
    return render(request, "race_events.html")


def ajax_events(request):
    context = context_from_payload(get_snapshot().load())
    return render(request, "events.html", context)
