"""The task filter the board, the calendar and the list share.

A person's filter lives in their session, one per board: the tags a task must
have, the tags it must not, due-date windows, custom field values, a search
query, and how the page is laid out (sort, grouping, collapsed lanes and
groups, which properties the cards show). Every view reads it through `board_filter_for` and writes it
through `save_board_filter`, so a filter set on one view applies on the others.
A SavedFilter stores the same shape in `filter_config`.

The filter also carries which project you're looking at (`project`: "" for
the whole workspace, "inbox", or a project's id). That's where you are, not a
filter: it isn't counted on the Filters badge, Clear filters keeps it, and a
saved view applies within whichever project is open.
"""

import re
from dataclasses import dataclass, replace
from datetime import timedelta

from django.utils import timezone

DUE_OVERDUE = "overdue"
DUE_TODAY = "today"
DUE_THIS_WEEK = "this_week"
DUE_CHOICES = (DUE_OVERDUE, DUE_TODAY, DUE_THIS_WEEK)

SESSION_KEY = "board_filter"


def lane_key(kind, pk):
    """A board lane's key. Hiding a lane and adding a task to one go by it.
    "status:<pk>" when the board's columns are statuses, "field:<pk>:<value>"
    when they're a custom field's values ("" is the lane for no value)."""
    return f"{kind}:{pk}"


_LANE_VALUE = re.compile(r"[A-Za-z0-9_-]{0,64}")


def parse_lane_key(key):
    """(kind, pk) for a lane key, or (None, None) if it isn't one. A field
    lane's pk is its field's; parse_field_lane has its value."""
    kind, _, rest = (key or "").partition(":")
    if kind == "status" and rest.isdigit():
        return kind, int(rest)
    if kind == "field":
        pk, sep, value = rest.partition(":")
        if pk.isdigit() and sep and _LANE_VALUE.fullmatch(value):
            return kind, int(pk)
    return None, None


def parse_field_lane(key):
    """(field pk, value) for a field lane's key, or None."""
    kind, pk = parse_lane_key(key)
    if kind != "field":
        return None
    return pk, key.split(":", 2)[2]


def due_matches(due, due_date, today):
    """Whether a task due on `due_date` falls in the `due` window. An empty or
    unknown window matches everything."""
    if due == DUE_OVERDUE:
        return bool(due_date) and due_date < today
    if due == DUE_TODAY:
        return due_date == today
    if due == DUE_THIS_WEEK:
        return bool(due_date) and today <= due_date <= today + timedelta(days=7)
    return True


def _clean_list(values):
    """Strings from a stored or posted list, stripped, blanks and repeats
    dropped, first-seen order kept (the pills show them in that order)."""
    seen = []
    for value in values or []:
        value = str(value).strip()
        if value and value not in seen:
            seen.append(value)
    return tuple(seen)


PROJECT_INBOX = "inbox"


def _as_list(value):
    """A stored value as a list: filters saved before they took several values
    hold a single string."""
    if isinstance(value, (list, tuple)):
        return list(value)
    return [] if value in (None, "") else [value]


def _clean_due(value):
    return tuple(due for due in _clean_list(_as_list(value)) if due in DUE_CHOICES)


def _clean_fields(config):
    """Custom field filters, {TaskField.key: ["<value>", ...]}: option ids,
    people's ids or "yes". A task matches a field when its value is any of
    them. Kept as (key, (values...)) pairs sorted by key."""
    from apps.tasks.models import is_field_key

    if not isinstance(config, dict):
        return ()
    pairs = []
    for key, values in config.items():
        key = str(key).strip()
        values = tuple(v[:64] for v in _clean_list(_as_list(values)))
        if is_field_key(key) and values:
            pairs.append((key, values))
    return tuple(sorted(pairs))


def field_token(value):
    """A stored field value as a filter compares it."""
    if value is True:
        return "yes"
    return "" if value is None else str(value)


def _custom_key(value):
    """"field:<id>" sorts and groups by a custom field."""
    kind, _, pk = str(value or "").partition(":")
    return kind == "field" and pk.isdigit()


def _clean_project(value):
    value = str(value or "").strip()
    return value if value == PROJECT_INBOX or value.isdigit() else ""


# How the list orders and groups tasks. These are layout, not filters: they
# hide nothing, so they don't count toward the Filters badge, and clearing the
# filters leaves them alone. The board and calendar ignore them.
SORT_MANUAL = "manual"
SORT_CHOICES = (SORT_MANUAL, "due", "status", "assignee", "title", "created", "updated")
SORT_ASC = "asc"
SORT_DESC = "desc"
GROUP_NONE = "none"
GROUP_CHOICES = (GROUP_NONE, "status", "assignee", "due", "tag")
# What a card or row can leave out (Display → On each card). Hidden ones are
# stored, so a property added later shows until someone hides it.
CARD_PROPS = (
    ("id", "ID"),
    ("tags", "Tags"),
    ("fields", "Fields"),
    ("due", "Due date"),
    ("assignee", "Assignee"),
    ("files", "Files"),
)
CARD_PROP_KEYS = tuple(key for key, _ in CARD_PROPS)

FILTER_FIELDS = ("tags", "exclude_tags", "due", "q", "show_done", "fields")
# Collapsed lanes are how the board looks, not which tasks it holds, so they
# sit with the layout: Clear filters leaves them, and they aren't a filter chip.
LAYOUT_FIELDS = ("sort", "sort_dir", "group", "collapsed_groups", "hidden_lanes", "hidden_props", "columns")
# The board's columns: one per status, or one per value of a custom field
# ("field:<id>"). Its order is the same `sort` as the list's.
COLUMNS_STATUS = "status"

# The fields each view doesn't use. They don't count toward its Filters badge
# or toward which saved view is selected. The board shows done tasks in their
# own lane; the calendar's month is its due-date filter, and it has no search.
# Only the board and the calendar act on collapsed lanes (the calendar leaves
# their tasks out).
BOARD_IGNORES = LAYOUT_FIELDS + ("show_done",)
CALENDAR_IGNORES = BOARD_IGNORES + ("due", "q")
# The list has its own collapsible groups instead of the board's lanes.
LIST_IGNORES = ("hidden_lanes",)


@dataclass(frozen=True)
class TaskFilter:
    tags: tuple = ()
    exclude_tags: tuple = ()
    # Due-date windows (DUE_CHOICES): a task in any of them matches.
    due: tuple = ()
    q: str = ""
    hidden_lanes: tuple = ()
    # Done tasks show (at the bottom of the list) unless this is turned off.
    show_done: bool = True
    sort: str = SORT_MANUAL
    sort_dir: str = SORT_ASC
    group: str = GROUP_NONE
    # The list's collapsed groups, as "<group>:<value>" keys (see listing.py).
    collapsed_groups: tuple = ()
    # Which project: "" for all of them, "inbox", or a project's id.
    project: str = ""
    # Custom field filters: (TaskField.key, (values...)) pairs (see _clean_fields).
    fields: tuple = ()
    # Card properties (CARD_PROP_KEYS) this person has hidden.
    hidden_props: tuple = ()
    # The board's columns: COLUMNS_STATUS or "field:<id>".
    columns: str = COLUMNS_STATUS

    @classmethod
    def from_config(cls, config):
        """A filter from a session or SavedFilter dict. Anything malformed or
        unknown is dropped rather than trusted."""
        config = config if isinstance(config, dict) else {}
        sort = config.get("sort")
        group = config.get("group")
        columns = config.get("columns")
        return cls(
            tags=_clean_list(config.get("tags")),
            exclude_tags=_clean_list(config.get("exclude_tags")),
            due=_clean_due(config.get("due")),
            q=str(config.get("q") or "").strip(),
            hidden_lanes=tuple(
                key for key in _clean_list(config.get("hidden_lanes")) if parse_lane_key(key)[0]
            ),
            show_done=config.get("show_done") is not False,
            sort=sort if sort in SORT_CHOICES or _custom_key(sort) else SORT_MANUAL,
            sort_dir=SORT_DESC if config.get("sort_dir") == SORT_DESC else SORT_ASC,
            group=group if group in GROUP_CHOICES or _custom_key(group) else GROUP_NONE,
            collapsed_groups=_clean_list(config.get("collapsed_groups")),
            project=_clean_project(config.get("project")),
            fields=_clean_fields(config.get("fields")),
            hidden_props=tuple(p for p in _clean_list(config.get("hidden_props")) if p in CARD_PROP_KEYS),
            columns=columns if _custom_key(columns) else COLUMNS_STATUS,
        )

    def with_filters_from(self, post):
        """The filter menu's form applied to this filter. The form carries every
        filter, so a filter it leaves out is off; the layout is kept. Due
        dates and custom fields are checkboxes, so each can send several.

        `show_done` is a hidden "0" followed by a "1" checkbox where the list
        shows it, and a hidden input with the current value elsewhere. No value
        at all (Clear filters) means on."""
        show_done = post.getlist("show_done")
        posted = TaskFilter.from_config({
            "tags": post.getlist("tags"),
            "exclude_tags": post.getlist("exclude_tags"),
            "due": post.getlist("due"),
            "q": post.get("q", ""),
            "show_done": not show_done or show_done[-1] != "0",
            "fields": {
                name[len("field_"):]: post.getlist(name)
                for name in post
                if name.startswith("field_f") and name[len("field_f"):].isdigit()
            },
        })
        return self.replace(**{name: getattr(posted, name) for name in FILTER_FIELDS})

    def with_layout_from(self, post):
        """The Display menu applied to this filter: the list's sort and group,
        the board's columns,
        and the card properties (sent as `shown_props` along with a
        `props_form` marker, since no box ticked sends nothing). A field the
        form doesn't send is kept. Changing the grouping forgets which groups
        were collapsed, since those were groups of another kind."""
        config = self.to_config()
        for name in ("sort", "sort_dir", "group", "columns"):
            if name in post:
                config[name] = post.get(name)
        if "props_form" in post:
            shown = set(post.getlist("shown_props"))
            config["hidden_props"] = [key for key in CARD_PROP_KEYS if key not in shown]
        updated = TaskFilter.from_config(config)
        if updated.group != self.group:
            updated = updated.replace(collapsed_groups=())
        return updated

    def to_config(self):
        return {
            "tags": list(self.tags),
            "exclude_tags": list(self.exclude_tags),
            "due": list(self.due),
            "q": self.q,
            "hidden_lanes": list(self.hidden_lanes),
            "show_done": self.show_done,
            "sort": self.sort,
            "sort_dir": self.sort_dir,
            "group": self.group,
            "collapsed_groups": list(self.collapsed_groups),
            "project": self.project,
            "fields": {key: list(values) for key, values in self.fields},
            "hidden_props": list(self.hidden_props),
            "columns": self.columns,
        }

    def replace(self, **changes):
        return replace(self, **changes)

    def including_tag(self, tag):
        """Also require `tag`. It stops being excluded if it was."""
        tag = tag.strip()
        if not tag:
            return self
        return self.replace(
            tags=self.tags if tag in self.tags else self.tags + (tag,),
            exclude_tags=tuple(t for t in self.exclude_tags if t != tag),
        )

    def excluding_tag(self, tag):
        """Also hide tasks tagged `tag`. It stops being required if it was."""
        tag = tag.strip()
        if not tag:
            return self
        return self.replace(
            tags=tuple(t for t in self.tags if t != tag),
            exclude_tags=self.exclude_tags if tag in self.exclude_tags else self.exclude_tags + (tag,),
        )

    def toggling_lane(self, key):
        """Collapse the lane if it's open, open it if it's collapsed."""
        if key in self.hidden_lanes:
            return self.replace(hidden_lanes=tuple(k for k in self.hidden_lanes if k != key))
        return self.replace(hidden_lanes=self.hidden_lanes + (key,))

    def toggling_group(self, key):
        """Collapse the list group if it's open, open it if it's collapsed."""
        if key in self.collapsed_groups:
            return self.replace(collapsed_groups=tuple(k for k in self.collapsed_groups if k != key))
        return self.replace(collapsed_groups=self.collapsed_groups + (key,))

    def active_count(self, ignore=()):
        """How many filters are on, for the badge on the Filters button.
        `ignore` names the fields the view at hand doesn't apply."""
        counts = {
            "tags": len(self.tags),
            "exclude_tags": len(self.exclude_tags),
            "due": int(bool(self.due)),
            "q": int(bool(self.q)),
            "show_done": int(not self.show_done),
            "fields": len(self.fields),
        }
        return sum(count for name, count in counts.items() if name not in ignore)

    def in_project(self, task):
        """Whether a task is in the project being looked at."""
        if self.project == PROJECT_INBOX:
            return task.project_id is None
        if self.project:
            return task.project_id == int(self.project)
        return True

    def scope(self, tasks):
        """A task queryset narrowed to the project being looked at. Views
        count "hidden by filters" against this, so other projects' tasks
        don't count as hidden."""
        if self.project == PROJECT_INBOX:
            return tasks.filter(project__isnull=True)
        if self.project:
            return tasks.filter(project_id=int(self.project))
        return tasks

    def matches(self, task, today):
        """Whether a task is in the project being looked at and passes the
        tag, due and search filters. Collapsed lanes and done tasks are left to
        the caller: on the board a collapsed lane still shows its count, and
        only the list hides done tasks."""
        if not self.in_project(task):
            return False
        if self.tags and not all(tag in task.tags for tag in self.tags):
            return False
        if self.exclude_tags and any(tag in task.tags for tag in self.exclude_tags):
            return False
        if self.due and not any(due_matches(due, task.due_date, today) for due in self.due):
            return False
        if self.fields:
            values = task.field_values or {}
            if any(field_token(values.get(key)) not in wanted for key, wanted in self.fields):
                return False
        if self.q:
            query = self.q.lower()
            if query not in task.title.lower() and query not in task.notes.lower():
                return False
        return True

    def apply(self, tasks, today=None):
        today = today or timezone.localdate()
        return [task for task in tasks if self.matches(task, today)]

    def without(self, fields):
        """This filter with `fields` set back to their defaults."""
        defaults = TaskFilter()
        return self.replace(**{name: getattr(defaults, name) for name in fields})

    def _identity(self):
        # Order doesn't make two filters different, nor does the order of a
        # field's values.
        def normal(name):
            value = getattr(self, name)
            if name == "fields":
                return tuple((key, tuple(sorted(values))) for key, values in value)
            return tuple(sorted(value)) if isinstance(value, tuple) else value

        return tuple(normal(name) for name in FILTER_FIELDS + LAYOUT_FIELDS)

    def same_as(self, other):
        return self._identity() == other._identity()

    def matching_saved_filter(self, saved_filters, ignore=()):
        """The SavedFilter whose config is this filter, if any: the saved-view
        select shows it as chosen. Fields in `ignore` (ones the view at hand
        doesn't use) don't count on either side."""
        mine = self.without(ignore)
        for saved in saved_filters:
            if mine.same_as(TaskFilter.from_config(saved.filter_config).without(ignore)):
                return saved
        return None


def board_filter_for(board, session):
    """This board's filter from the session. Empty when there's none."""
    all_filters = (session.get(SESSION_KEY) or {}) if session else {}
    return TaskFilter.from_config(all_filters.get(str(board.pk)))


def save_board_filter(request, board, task_filter):
    all_filters = request.session.get(SESSION_KEY) or {}
    config = task_filter.to_config()
    if all_filters.get(str(board.pk)) == config:
        return  # unchanged: no session write
    all_filters[str(board.pk)] = config
    request.session[SESSION_KEY] = all_filters
    request.session.modified = True
