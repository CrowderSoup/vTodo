import pytest

from apps.tasks.models import DEFAULT_STATUS_DEFS, TaskStatus
from apps.tasks.services import provision_statuses
from apps.users.models import User


@pytest.mark.django_db
def test_provision_statuses_seeds_defaults_without_copy_source():
    user = User.objects.create_user()
    TaskStatus.objects.filter(user=user).delete()

    provision_statuses(user=user)

    slugs = set(TaskStatus.objects.filter(user=user).values_list("slug", flat=True))
    assert slugs == {slug for _, slug, _, _ in DEFAULT_STATUS_DEFS}


@pytest.mark.django_db
def test_provision_statuses_fills_in_only_what_is_missing():
    user = User.objects.create_user()
    TaskStatus.objects.filter(user=user, slug="in_progress").delete()
    TaskStatus.objects.filter(user=user, slug="todo").update(color="#ff0000")

    provision_statuses(user=user)

    statuses = list(TaskStatus.objects.filter(user=user).order_by("order"))
    assert [s.slug for s in statuses] == ["backlog", "todo", "in_progress", "done"]
    assert statuses[1].color == "#ff0000"
