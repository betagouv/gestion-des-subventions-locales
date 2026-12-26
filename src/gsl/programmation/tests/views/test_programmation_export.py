import csv
import io

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from gsl.core.campagne import default_campagne
from gsl.core.tests.factories import CollegueFactory, PerimetreDepartementalFactory
from gsl.programmation.tests.factories import (
    DetrEnveloppeFactory,
    DsilEnveloppeFactory,
)
from gsl.projet.tests.factories import (
    DetrProjetFactory,
    DsilProjetFactory,
    ProjetFactory,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def user():
    return CollegueFactory(perimetre=PerimetreDepartementalFactory())


@pytest.fixture
def client(user):
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def double_dotation_projet(user):
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    detr = DetrProjetFactory(projet=projet)
    dsil = DsilProjetFactory(projet=projet)
    detr.accept_without_ds_update(
        montant=5000, enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre)
    )
    detr.save()
    dsil.accept_without_ds_update(
        montant=3000, enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre)
    )
    dsil.save()
    return projet


def _export(client, export_type, **query_params):
    url = reverse(
        "programmation:programmation-projet-list-dotation",
        kwargs={"dotation": "DETR", "campagne": default_campagne()},
    )
    return client.get(url, {**query_params, "export": export_type})


def test_export_lists_the_page_dotation_only(client, double_dotation_projet):
    response = _export(client, "csv", columns=["dotation"])

    assert response.status_code == 200
    today = timezone.now().strftime("%Y-%m-%d")
    assert response["Content-Disposition"] == (
        f'attachment; filename="{today} programmation DETR {default_campagne()}.csv"'
    )
    header, *lines = list(csv.reader(io.StringIO(response.content.decode())))
    dotation_index = header.index("Dotation")
    assert [line[dotation_index] for line in lines] == ["DETR"]


def test_export_with_an_unknown_type_is_refused(client, double_dotation_projet):
    response = _export(client, "inconnu")

    assert response.status_code == 400
