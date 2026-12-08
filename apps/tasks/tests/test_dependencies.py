import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.tasks import dependencies
from apps.tasks.dependencies import DependencyError, add_dependency, remove_dependency
from apps.tasks.models import Task, TaskActivity, TaskDependency
from apps.tasks.moving import move_to_workspace
from apps.users.models import User
from apps.workspaces.services import create_shared_workspace, ensure_personal_workspace

WEB = TaskActivity.SOURCE_WEB


@pytest.fixture
def avery(db):
    user = User.objects.create_user(username="avery", display_name="Avery")
    ensure_personal_workspace(user)
    return user


def _task(user, title, **kwargs):
    return Task.objects.create(user=user, title=title, status="todo", **kwargs)


def _link(blocker, blocked, user):
    return add_dependency(blocker, blocked, actor=user, source=WEB)


def test_a_task_blocks_another(avery):
    design, build = _task(avery, "Design"), _task(avery, "Build")

    dep = _link(design, build, avery)

    assert (dep.blocker, dep.blocked, dep.created_by) == (design, build, avery)
    assert dependencies.blockers(build) == [design]
    assert dependencies.blocking(design) == [build]
    assert dependencies.blockers(design) == []


def test_linking_is_recorded_on_both_tasks(avery):
    design, build = _task(avery, "Design"), _task(avery, "Build")

    _link(design, build, avery)
    remove_dependency(design, build, actor=avery, source=WEB)

    on_build = TaskActivity.objects.filter(task_pk=build.pk).values_list("action", "field", "old_value", "new_value")
    on_design = TaskActivity.objects.filter(task_pk=design.pk).values_list("action", "field", "old_value", "new_value")
    assert list(on_build.exclude(action="created")) == [
        ("linked", "blocked_by", "", f"#{design.pk} Design"),
        ("unlinked", "blocked_by", f"#{design.pk} Design", ""),
    ]
    assert list(on_design.exclude(action="created")) == [
        ("linked", "blocks", "", f"#{build.pk} Build"),
        ("unlinked", "blocks", f"#{build.pk} Build", ""),
    ]


def test_a_task_cant_block_itself(avery):
    task = _task(avery, "Loop")

    with pytest.raises(DependencyError, match="itself"):
        _link(task, task, avery)
    assert not TaskDependency.objects.exists()


def test_the_database_refuses_a_self_link(avery):
    task = _task(avery, "Loop")

    with pytest.raises(IntegrityError), transaction.atomic():
        TaskDependency.objects.create(blocker=task, blocked=task)


def test_a_pair_is_linked_once(avery):
    a, b = _task(avery, "A"), _task(avery, "B")
    _link(a, b, avery)

    with pytest.raises(DependencyError, match="already blocks"):
        _link(a, b, avery)
    with pytest.raises(IntegrityError), transaction.atomic():
        TaskDependency.objects.create(blocker=a, blocked=b)
    assert TaskDependency.objects.count() == 1


def test_both_tasks_must_be_in_the_same_workspace(avery):
    shared = create_shared_workspace(user=avery, name="Chores")
    here = _task(avery, "Here")
    there = _task(avery, "There", workspace=shared)

    with pytest.raises(DependencyError, match="same workspace"):
        _link(here, there, avery)


def test_a_direct_cycle_is_refused(avery):
    a, b = _task(avery, "A"), _task(avery, "B")
    _link(a, b, avery)

    with pytest.raises(DependencyError, match="loop"):
        _link(b, a, avery)


def test_a_longer_cycle_is_refused(avery):
    a, b, c, d = (_task(avery, name) for name in "ABCD")
    _link(a, b, avery)
    _link(b, c, avery)
    _link(c, d, avery)

    with pytest.raises(DependencyError, match="loop"):
        _link(d, a, avery)
    with pytest.raises(DependencyError, match="loop"):
        _link(c, a, avery)
    assert TaskDependency.objects.count() == 3


def test_a_diamond_is_not_a_cycle(avery):
    top, left, right, bottom = (_task(avery, name) for name in ("Top", "Left", "Right", "Bottom"))
    _link(top, left, avery)
    _link(top, right, avery)
    _link(left, bottom, avery)

    _link(right, bottom, avery)
    _link(top, bottom, avery)

    assert TaskDependency.objects.count() == 5


def test_a_refused_link_records_nothing(avery):
    a, b = _task(avery, "A"), _task(avery, "B")
    _link(a, b, avery)
    before = TaskActivity.objects.count()

    with pytest.raises(DependencyError):
        _link(b, a, avery)

    assert TaskActivity.objects.count() == before


def test_removing_a_link_that_isnt_there(avery):
    a, b = _task(avery, "A"), _task(avery, "B")

    with pytest.raises(DependencyError) as err:
        remove_dependency(a, b, actor=avery, source=WEB)
    assert err.value.status == 404


def test_link_and_unlink_from_either_side(avery):
    a, b = _task(avery, "A"), _task(avery, "B")

    dependencies.link(b, a, dependencies.BLOCKED_BY, actor=avery, source=WEB)
    assert dependencies.blockers(b) == [a]
    dependencies.unlink(a, b, dependencies.BLOCKS, actor=avery, source=WEB)
    assert not TaskDependency.objects.exists()
    with pytest.raises(DependencyError):
        dependencies.link(a, b, "sideways", actor=avery, source=WEB)


def test_blocked_only_while_a_blocker_is_open(avery):
    first, second, build = _task(avery, "First"), _task(avery, "Second"), _task(avery, "Build")
    _link(first, build, avery)
    _link(second, build, avery)

    assert dependencies.is_blocked(build)
    assert Task.objects.with_blockers().get(pk=build.pk).open_blocker_count == 2

    first.completed_at = timezone.now()
    first.save()
    assert Task.objects.with_blockers().get(pk=build.pk).open_blocker_count == 1

    second.is_archived = True
    second.save()
    annotated = Task.objects.with_blockers().get(pk=build.pk)
    assert annotated.open_blocker_count == 0
    assert not dependencies.is_blocked(annotated)
    assert not dependencies.is_blocked(Task.objects.get(pk=build.pk))
    assert Task.objects.with_blockers().get(pk=first.pk).open_blocker_count == 0


def test_deleting_a_task_removes_its_links(avery):
    a, b = _task(avery, "A"), _task(avery, "B")
    _link(a, b, avery)

    a.delete()

    assert not TaskDependency.objects.exists()


def test_moving_a_task_drops_links_that_would_cross_workspaces(avery):
    shared = create_shared_workspace(user=avery, name="Chores")
    a, b, c = _task(avery, "A"), _task(avery, "B"), _task(avery, "C")
    _link(a, b, avery)
    _link(b, c, avery)

    move_to_workspace(avery, [Task.objects.get(pk=a.pk), Task.objects.get(pk=b.pk)], shared, source=WEB)

    # A and B moved together, so A still blocks B. B no longer blocks C.
    assert list(TaskDependency.objects.values_list("blocker_id", "blocked_id")) == [(a.pk, b.pk)]
    assert TaskActivity.objects.filter(task_pk=c.pk, action="unlinked", field="blocked_by").exists()
