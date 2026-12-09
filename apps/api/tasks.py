"""Scheduled maintenance jobs for the API app (config/periodic.py)."""

import logging

from django.utils import timezone
from oauth2_provider.models import get_device_grant_model

log = logging.getLogger(__name__)


def purge_expired_device_grants() -> int:
    """Delete expired RFC 8628 DeviceGrant rows so the table stays bounded."""
    deleted, _ = get_device_grant_model().objects.filter(expires__lte=timezone.now()).delete()
    if deleted:
        log.info("purged %d expired device grants", deleted)
    return deleted
