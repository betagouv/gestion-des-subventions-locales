import pytest
from django.urls import reverse

from gsl.core.tests.factories import (
    ClientWithLoggedUserFactory,
    CollegueFactory,
    PerimetreDepartementalFactory,
    PerimetreRegionalFactory,
)
from gsl.programmation.tests.factories import (
    DetrEnveloppeFactory,
    DsilEnveloppeFactory,
)
from gsl.simulation.tests.factories import SimulationFactory, SimulationProjetFactory

from ..factories import EnveloppeProjetFactory, ProjetFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def perimetre():
    return PerimetreDepartementalFactory()


@pytest.fixture
def client(perimetre):
    return ClientWithLoggedUserFactory(CollegueFactory(perimetre=perimetre))


@pytest.fixture
def projet(perimetre):
    return ProjetFactory(dossier_ds__perimetre=perimetre)


@pytest.fixture
def enveloppe_projets(perimetre, projet):
    """One simulated enveloppe projet per dotation and campagne, keyed by both."""
    perimetre_regional = PerimetreRegionalFactory(region=perimetre.region)
    enveloppe_projets = {}
    for annee in (2026, 2027):
        for enveloppe in (
            DsilEnveloppeFactory(perimetre=perimetre_regional, annee=annee),
            DetrEnveloppeFactory(perimetre=perimetre, annee=annee),
        ):
            enveloppe_projet = EnveloppeProjetFactory(
                projet=projet, enveloppe=enveloppe
            )
            enveloppe_projets[(enveloppe.dotation, annee)] = enveloppe_projet
            SimulationProjetFactory(
                enveloppe_projet=enveloppe_projet,
                simulation=SimulationFactory(
                    enveloppe=enveloppe,
                    title=f"Simulation {enveloppe.dotation} de {annee}",
                ),
            )
    return enveloppe_projets


def test_simulations_are_grouped_by_campagne_most_recent_first_then_by_dotation(
    client, projet, enveloppe_projets
):
    response = client.get(
        reverse("projet:get-projet-simulations", kwargs={"projet_id": projet.id})
    )

    assert response.status_code == 200
    content = response.content.decode()
    positions = []
    for annee in (2027, 2026):
        campagne_title_position = content.index(f'id="simulations-campagne-{annee}"')
        positions.append(campagne_title_position)
        positions.append(content.index(f"Campagne {annee}", campagne_title_position))
        for dotation in ("DETR", "DSIL"):
            enveloppe_projet = enveloppe_projets[(dotation, annee)]
            positions.append(
                content.index(
                    f'id="simulations-enveloppe-projet-{enveloppe_projet.pk}"'
                )
            )
            positions.append(content.index(f"Simulation {dotation} de {annee}"))
    assert positions == sorted(positions)


def test_filter_offers_every_enveloppe_projet(client, projet, enveloppe_projets):
    response = client.get(
        reverse("projet:get-projet-simulations", kwargs={"projet_id": projet.id})
    )

    content = response.content.decode()
    assert 'id="filter-toutes"' in content
    for enveloppe_projet in enveloppe_projets.values():
        assert f'value="{enveloppe_projet.pk}"' in content


def test_filter_by_enveloppe_projet(client, projet, enveloppe_projets):
    enveloppe_projet = enveloppe_projets[("DSIL", 2026)]

    response = client.get(
        reverse("projet:get-projet-simulations", kwargs={"projet_id": projet.id}),
        {"enveloppe_projet": enveloppe_projet.pk},
    )

    assert response.status_code == 200
    assert response.context["selected_enveloppe_projet"] == enveloppe_projet
    assert [ep for ep, _ in response.context["forms"]] == [enveloppe_projet]
    content = response.content.decode()
    assert "Simulation DSIL de 2026" in content
    assert "Simulation DETR de 2026" not in content
    assert "Simulation DSIL de 2027" not in content
    assert 'id="simulations-campagne-2027"' not in content
    # The filter still offers every enveloppe projet
    for other_enveloppe_projet in enveloppe_projets.values():
        assert f'value="{other_enveloppe_projet.pk}"' in content


@pytest.mark.parametrize("value", ("", "foo", "0"))
def test_unknown_enveloppe_projet_filter_shows_every_simulation(
    client, projet, enveloppe_projets, value
):
    response = client.get(
        reverse("projet:get-projet-simulations", kwargs={"projet_id": projet.id}),
        {"enveloppe_projet": value},
    )

    assert response.status_code == 200
    assert response.context["selected_enveloppe_projet"] is None
    assert len(response.context["forms"]) == len(enveloppe_projets)


def test_simulations_of_the_same_enveloppe_projet_are_in_the_same_bloc_without_filter(
    client, perimetre, projet
):
    enveloppe = DetrEnveloppeFactory(perimetre=perimetre, annee=2027)
    enveloppe_projet = EnveloppeProjetFactory(projet=projet, enveloppe=enveloppe)
    for title in ("Première simulation", "Seconde simulation"):
        SimulationProjetFactory(
            enveloppe_projet=enveloppe_projet,
            simulation=SimulationFactory(enveloppe=enveloppe, title=title),
        )

    response = client.get(
        reverse("projet:get-projet-simulations", kwargs={"projet_id": projet.id})
    )

    assert response.status_code == 200
    content = response.content.decode()
    assert content.count('id="simulations-campagne-') == 1
    assert content.count('id="simulations-enveloppe-projet-') == 1
    assert "Première simulation" in content
    assert "Seconde simulation" in content
    assert 'id="filter-toutes"' not in content


def test_no_simulation(client, projet):
    response = client.get(
        reverse("projet:get-projet-simulations", kwargs={"projet_id": projet.id})
    )

    assert response.status_code == 200
    content = response.content.decode()
    assert "Aucune simulation pour ce projet" in content
    assert 'id="simulations-enveloppe-projet-' not in content
