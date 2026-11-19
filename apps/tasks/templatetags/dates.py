"""Dates, said one short way across vSuite: "Nov 17", with the year only when
it isn't this one ("Nov 17, 2025"), and times as "9:15 PM". When something
happened can say "Today" or "Yesterday". vJournal says them the same way
(its apps/web/templatetags/names.py, `changed`).

Built in (config/settings.py: TEMPLATES builtins), so templates need no
{% load %}.
"""

import datetime

from django import template
from django.utils import timezone
from django.utils.formats import date_format, time_format

register = template.Library()


def _day(value):
    """A date, from a date or an aware datetime (in local time)."""
    if isinstance(value, datetime.datetime):
        return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()
    return value


def short_date(value, today=None):
    """ "Nov 17", or "Nov 17, 2025" when it isn't this year."""
    if not value:
        return ""
    day = _day(value)
    today = today or timezone.localdate()
    return date_format(day, "M j" if day.year == today.year else "M j, Y")


def changed(value, mid=False):
    """When something happened: "Today", "Yesterday", or its short date.
    `changed:"mid"` is for the middle of a sentence ("Completed today")."""
    if not value:
        return ""
    day = _day(value)
    today = timezone.localdate()
    if day == today:
        return "today" if mid else "Today"
    if day == today - datetime.timedelta(days=1):
        return "yesterday" if mid else "Yesterday"
    return short_date(day, today)


def day_time(value):
    """A moment: "Today, 9:15 PM", "Yesterday, 9:15 PM", "Nov 17, 9:15 PM"."""
    if not value:
        return ""
    moment = timezone.localtime(value) if timezone.is_aware(value) else value
    return f"{changed(moment)}, {time_format(moment, 'g:i A')}"


register.filter("short_date", short_date)
register.filter("changed", changed)
register.filter("day_time", day_time)
