"""One way to say a date, across vSuite (vJournal's `changed` matches)."""

import datetime

from django.template import Context, Template
from django.utils import timezone

from apps.tasks.templatetags.dates import changed, day_time, short_date


def test_short_date_says_the_year_only_when_it_isnt_this_one():
    today = timezone.localdate()
    same_year = today.replace(month=1, day=5)
    other_year = same_year.replace(year=today.year + 1)
    assert short_date(same_year) == "Jan 5"
    assert short_date(other_year) == f"Jan 5, {today.year + 1}"
    assert short_date(None) == ""


def test_changed_names_today_and_yesterday():
    now = timezone.now()
    assert changed(now) == "Today"
    assert changed(now - datetime.timedelta(days=1)) == "Yesterday"
    assert changed(now, "mid") == "today"
    earlier = timezone.localdate() - datetime.timedelta(days=9)
    assert changed(earlier) == short_date(earlier)


def test_day_time_adds_the_time():
    moment = timezone.localtime().replace(hour=21, minute=15)
    assert day_time(moment) == "Today, 9:15 PM"


def test_the_filters_are_built_in():
    when = timezone.localdate()
    assert Template("{{ d|short_date }} {{ d|changed }}").render(Context({"d": when})) == f"{short_date(when)} Today"
