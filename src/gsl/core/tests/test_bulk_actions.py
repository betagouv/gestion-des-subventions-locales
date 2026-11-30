from html import unescape

import pytest
from django.test import override_settings
from django.urls import reverse

from dn.sync.models import Dotation
from gsl.core.models import BulkActionsJob
from gsl.core.tests.factories import (
    BulkActionsJobFactory,
    ClientWithLoggedUserFactory,
    CollegueFactory,
)
from gsl.programmation.constants import BulkAction

pytestmark = pytest.mark.django_db


def test_progress_of_a_running_job_keeps_polling():
    job = BulkActionsJobFactory(
        action=BulkAction.NOTIFY_REFUS,
        object_ids=[1, 2, 3, 4, 5],
        status=BulkActionsJob.Status.RUNNING,
        processed=2,
    )
    client = ClientWithLoggedUserFactory(job.created_by)

    response = client.get(
        reverse("bulk-action-progress", args=[job.pk]), HTTP_HX_REQUEST="true"
    )

    content = response.content.decode()
    assert "2 / 5 projets traités" in content
    assert 'hx-trigger="every 1s"' in content
    assert "HX-Trigger" not in response


@override_settings(DEBUG=False)
def test_unknown_action_is_not_found():
    client = ClientWithLoggedUserFactory(CollegueFactory())
    response = client.get(
        reverse("bulk-action", args=[Dotation.DETR, "inconnue"]),
        HTTP_HX_REQUEST="true",
    )
    assert response.status_code == 404
    assert "Action inconnue" in unescape(response.content.decode("utf-8"))
