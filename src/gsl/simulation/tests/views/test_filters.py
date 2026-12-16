from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from django.urls import resolve, reverse

from dn.sync.models import Dossier, NaturePorteurProjet
from dn.sync.tests.factories import (
    DossierFactory,
    FieldMappingFactory,
    NaturePorteurProjetFactory,
)
from gsl.core.campagne import default_campagne
from gsl.core.tests.factories import (
    ArrondissementFactory,
    ClientWithLoggedUserFactory,
    CollegueFactory,
    PerimetreArrondissementFactory,
    PerimetreDepartementalFactory,
    PerimetreRegionalFactory,
    RequestFactory,
)
from gsl.programmation.tests.factories import (
    DetrEnveloppeFactory,
    DsilEnveloppeFactory,
)
from gsl.projet.models import Projet
from gsl.projet.services.enveloppe_projet_services import EnveloppeProjetService
from gsl.projet.tests.factories import (
    EnveloppeProjetFactory,
    ProjetFactory,
)

from ...forms import _add_enveloppe_projets_to_simulation
from ...models import SimulationProjet
from ...views.simulation_views import (
    SimulationDetailView,
    SimulationListView,
)
from ..factories import SimulationFactory, SimulationProjetFactory

pytestmark = pytest.mark.django_db

CURRENT_YEAR = datetime.now().year


@pytest.fixture
def perimetre_departemental():
    return PerimetreDepartementalFactory()


@pytest.fixture
def req(perimetre_departemental) -> RequestFactory:
    user = CollegueFactory(perimetre=perimetre_departemental)
    return RequestFactory(user=user)


@pytest.fixture
def view() -> SimulationListView:
    return SimulationListView()


@pytest.fixture
def ds_field():
    return FieldMappingFactory(ds_field_id=101112)


@pytest.fixture
def simulations(perimetre_departemental):
    enveloppe = DetrEnveloppeFactory(perimetre=perimetre_departemental)
    SimulationFactory(enveloppe=enveloppe)
    SimulationFactory(enveloppe=enveloppe)
    SimulationFactory()


@pytest.fixture
def detr_enveloppe(perimetre_departemental):
    return DetrEnveloppeFactory(
        perimetre=perimetre_departemental, annee=CURRENT_YEAR, montant=1_000_000
    )


@pytest.fixture
def simulation(detr_enveloppe):
    return SimulationFactory(enveloppe=detr_enveloppe)


@pytest.fixture
def projets(simulation, perimetre_departemental):
    other_perimeter = PerimetreDepartementalFactory()
    projets = []
    epci = NaturePorteurProjetFactory(label="EPCI", type=NaturePorteurProjet.EPCI)
    commune = NaturePorteurProjetFactory(
        label="Commune", type=NaturePorteurProjet.COMMUNES
    )
    for perimetre in (perimetre_departemental, other_perimeter):
        for year in (CURRENT_YEAR - 1, CURRENT_YEAR):
            DetrEnveloppeFactory(perimetre=perimetre, annee=year)
            DsilEnveloppeFactory(perimetre=perimetre, annee=year)

    for perimetre in (perimetre_departemental, other_perimeter):
        for dotation in ("DETR", "DSIL"):
            for state in (
                Dossier.State.ACCEPTE,
                Dossier.State.REFUSE,
                Dossier.State.SANS_SUITE,
            ):
                dossier_last_year = DossierFactory(
                    ds_state=state,
                    ds_date_depot=datetime(CURRENT_YEAR - 2, 10, 1, tzinfo=UTC),
                    ds_date_traitement=datetime(CURRENT_YEAR - 1, 1, 1, tzinfo=UTC),
                    demande_montant=200_000,
                    demande_dispositif_sollicite=dotation,
                    finance_cout_total=1_000_000,
                    annotations_montant_accorde_detr=150_000,
                    annotations_montant_accorde_dsil=150_000,
                    porteur_de_projet_nature=epci,
                    perimetre=perimetre,
                )
                projet_last_year = ProjetFactory(
                    dossier_ds=dossier_last_year,
                )
                projets.append(projet_last_year)

                dossier_current_year = DossierFactory(
                    ds_state=state,
                    ds_date_traitement=datetime(CURRENT_YEAR, 1, 1, tzinfo=UTC),
                    demande_montant=300_000,
                    annotations_montant_accorde_detr=120_000,
                    annotations_montant_accorde_dsil=120_000,
                    demande_dispositif_sollicite=dotation,
                    finance_cout_total=2_000_000,
                    porteur_de_projet_nature=commune,
                    perimetre=perimetre,
                )
                projet_current_year = ProjetFactory(
                    dossier_ds=dossier_current_year,
                )
                projets.append(projet_current_year)
            for state in (Dossier.State.EN_CONSTRUCTION, Dossier.State.EN_INSTRUCTION):
                dossier_last_year = DossierFactory(
                    ds_state=state,
                    ds_date_depot=datetime(CURRENT_YEAR - 1, 2, 12, tzinfo=UTC),
                    ds_date_traitement=None,
                    demande_dispositif_sollicite=dotation,
                    demande_montant=400_000,
                    finance_cout_total=3_000_000,
                    porteur_de_projet_nature=commune,
                    perimetre=perimetre,
                )
                projet_last_year = ProjetFactory(
                    dossier_ds=dossier_last_year,
                )
                projets.append(projet_last_year)

                dossier_current_year = DossierFactory(
                    ds_state=state,
                    ds_date_depot=datetime(CURRENT_YEAR, 2, 12, tzinfo=UTC),
                    ds_date_traitement=None,
                    demande_dispositif_sollicite=dotation,
                    demande_montant=500_000,
                    finance_cout_total=4_000_000,
                    porteur_de_projet_nature=epci,
                    perimetre=perimetre,
                )
                projet_current_year = ProjetFactory(
                    dossier_ds=dossier_current_year,
                )
                projets.append(projet_current_year)
    for projet in projets:
        EnveloppeProjetService.create_or_update_enveloppe_projet_from_projet(projet)
    return projets


def test_simulation_list_view(req, view, simulations):
    url = reverse("simulation:simulation-list", kwargs={"campagne": default_campagne()})
    view.object_list = simulations
    view.request = req.get(url)

    assert view.get_queryset().count() == 2
    assert (
        view.get_queryset().first().created_at > view.get_queryset().last().created_at
    )


@pytest.fixture
def create_simulation_projets(simulation, projets):
    _add_enveloppe_projets_to_simulation(simulation)


# Test filters


def _get_view_with_filter(req, simulation, filter_params):
    url = reverse("simulation:simulation-detail", kwargs={"slug": simulation.slug})
    request = req.get(url, data=filter_params)
    request.resolver_match = resolve(url)

    view = SimulationDetailView()
    view.object = simulation

    view.request = request
    view.kwargs = {"slug": simulation.slug}
    return view


def _get_filtered_simulation_projets(req, simulation, filter_params):
    view = _get_view_with_filter(req, simulation, filter_params)
    return view.get_filterset(view.filterset_class).qs


def test_view_without_filter(req, simulation, create_simulation_projets):
    simulation_projets = _get_filtered_simulation_projets(req, simulation, {})
    assert simulation_projets.count() == 5
    assert (
        simulation_projets.filter(status=SimulationProjet.STATUS_ACCEPTED).count() == 1
    )
    assert (
        simulation_projets.filter(status=SimulationProjet.STATUS_PROCESSING).count()
        == 2
    )
    assert (
        simulation_projets.filter(status=SimulationProjet.STATUS_REFUSED).count() == 1
    )
    assert (
        simulation_projets.filter(status=SimulationProjet.STATUS_DISMISSED).count() == 1
    )


def test_view_with_one_status_filter(req, simulation, create_simulation_projets):
    filter_params = {
        "status": SimulationProjet.STATUS_PROCESSING,
    }
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, filter_params
    )

    assert simulation_projets.count() == 2
    assert (
        simulation_projets.filter(status=SimulationProjet.STATUS_PROCESSING).count()
        == 2
    )


def test_view_with_filters(req, simulation, create_simulation_projets):
    filter_params = {
        "status": [
            SimulationProjet.STATUS_ACCEPTED,
            SimulationProjet.STATUS_PROCESSING,
        ],
        "montant_previsionnel_min": 120_000,
        "montant_previsionnel_max": 400_000,
    }
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, filter_params
    )

    assert simulation_projets.count() == 1

    assert (
        simulation_projets.filter(status=SimulationProjet.STATUS_ACCEPTED).count() == 1
    )
    assert (
        simulation_projets.filter(status=SimulationProjet.STATUS_PROCESSING).count()
        == 0
    )
    for simulation_projet in simulation_projets:
        assert 120_000 <= simulation_projet.montant <= 400_000


def test_view_with_order(req, simulation, create_simulation_projets):
    filter_params = {
        "order": "-montant_previsionnel",
    }
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, filter_params
    )

    assert simulation_projets.count() == 5
    assert simulation_projets.first().montant == 500_000


## Test with multiple simulations


def test_view_with_multiple_simulations(req, perimetre_departemental):
    state = Dossier.State.EN_INSTRUCTION
    dossier_current_year = DossierFactory(
        ds_state=state,
        ds_date_depot=datetime(CURRENT_YEAR - 1, 10, 1, tzinfo=UTC),
        ds_date_traitement=datetime(CURRENT_YEAR, 1, 1, tzinfo=UTC),
        annotations_montant_accorde_detr=150_000,
        demande_montant=200_000,
        demande_dispositif_sollicite="DETR",
        perimetre=perimetre_departemental,
    )
    projet = ProjetFactory(
        dossier_ds=dossier_current_year,
    )

    enveloppe = DetrEnveloppeFactory(
        perimetre=perimetre_departemental, annee=CURRENT_YEAR, montant=1_000_000
    )
    simulation_1 = SimulationFactory(enveloppe=enveloppe)
    simulation_2 = SimulationFactory(enveloppe=enveloppe)

    EnveloppeProjetService.create_or_update_enveloppe_projet_from_projet(projet)
    _add_enveloppe_projets_to_simulation(simulation_1)
    _add_enveloppe_projets_to_simulation(simulation_2)

    simulation_projets = _get_filtered_simulation_projets(
        req, simulation_1, {"status": SimulationProjet.STATUS_PROCESSING}
    )
    assert simulation_projets.count() == 1

    simulation_projets = _get_filtered_simulation_projets(
        req,
        simulation_1,
        {"montant_previsionnel_min": 130_000, "montant_previsionnel_max": 180_000},
    )
    assert simulation_projets.count() == 1

    # When we modify one SimulationProjet, Filter works and is not influenced by the other Simulation
    ## Status
    simulation_1.simulationprojet_set.all().update(
        status=SimulationProjet.STATUS_ACCEPTED
    )
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation_1, {"status": SimulationProjet.STATUS_PROCESSING}
    )
    assert simulation_projets.count() == 0

    ## Montant
    simulation_1.simulationprojet_set.all().update(montant=100_000)
    simulation_projets = _get_filtered_simulation_projets(
        req,
        simulation_1,
        {"montant_previsionnel_min": 180_000, "montant_previsionnel_max": 220_000},
    )
    assert simulation_projets.count() == 0


def test_view_with_search_filter(req, simulation, create_simulation_projets):
    """Le filtre de recherche cible l'intitulé, la raison sociale et le n° dossier."""
    # On modifie un projet existant pour qu'il porte une chaîne unique
    target = simulation.simulationprojet_set.first()
    target_dossier = target.projet.dossier_ds
    target_dossier.projet_intitule = "Mon Projet Unique XYZW"
    target_dossier.ds_demandeur.raison_sociale = "Demandeur Unique XYZW"
    target_dossier.ds_demandeur.save()
    target_dossier.ds_number = 8888888
    target_dossier.save()

    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, {"search": "XYZW"}
    )
    assert list(simulation_projets) == [target]

    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, {"search": "8888888"}
    )
    assert list(simulation_projets) == [target]

    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, {"search": ""}
    )
    assert simulation_projets.count() == 5

    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, {"search": "ZZZ_ChaineQuiNeMatcheRien"}
    )
    assert simulation_projets.count() == 0


def test_view_with_cout_total_filter(req, simulation, create_simulation_projets):
    filter_params = {
        "cout_min": 2_000_000,
        "cout_max": 3_000_000,
    }
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, filter_params
    )

    assert simulation_projets.count() == 3

    for status, count in [
        (SimulationProjet.STATUS_PROCESSING, 0),
        (SimulationProjet.STATUS_ACCEPTED, 1),
        (SimulationProjet.STATUS_REFUSED, 1),
        (SimulationProjet.STATUS_DISMISSED, 1),
    ]:
        assert simulation_projets.filter(status=status).count() == count

    for simulation_projet in simulation_projets:
        enveloppe_projet = simulation_projet.enveloppe_projet
        assert 2_000_000 <= enveloppe_projet.assiette_or_cout_total <= 3_000_000


def test_view_with_montant_demande_filter(req, simulation, create_simulation_projets):
    filter_params = {
        "montant_demande_min": 300_000,
        "montant_demande_max": 400_000,
    }
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, filter_params
    )

    assert simulation_projets.count() == 3

    for status, count in [
        (SimulationProjet.STATUS_PROCESSING, 0),
        (SimulationProjet.STATUS_ACCEPTED, 1),
        (SimulationProjet.STATUS_REFUSED, 1),
        (SimulationProjet.STATUS_DISMISSED, 1),
    ]:
        assert simulation_projets.filter(status=status).count() == count

    for simulation_projet in simulation_projets:
        assert 300_000 <= simulation_projet.projet.dossier_ds.demande_montant <= 400_000


def test_view_with_porteur_filter(req, simulation, create_simulation_projets):
    filter_params = {
        "porteur": "epci",
    }
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, filter_params
    )

    assert simulation_projets.count() == 2

    for status, count in [
        (SimulationProjet.STATUS_PROCESSING, 2),
        (SimulationProjet.STATUS_ACCEPTED, 0),
        (SimulationProjet.STATUS_REFUSED, 0),
        (SimulationProjet.STATUS_DISMISSED, 0),
    ]:
        assert simulation_projets.filter(status=status).count() == count

    for simulation_projet in simulation_projets:
        dossier = simulation_projet.projet.dossier_ds
        assert dossier.porteur_de_projet_nature.type == "epci"

    filter_params = {
        "porteur": "communes",
    }
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, filter_params
    )

    assert simulation_projets.count() == 3

    for status, count in [
        (SimulationProjet.STATUS_PROCESSING, 0),
        (SimulationProjet.STATUS_ACCEPTED, 1),
        (SimulationProjet.STATUS_REFUSED, 1),
        (SimulationProjet.STATUS_DISMISSED, 1),
    ]:
        assert simulation_projets.filter(status=status).count() == count

    for simulation_projet in simulation_projets:
        dossier = simulation_projet.projet.dossier_ds
        assert dossier.porteur_de_projet_nature.type == "communes"


def test_simulation_has_correct_territoire_choices():
    perimetre_arrondissement_A = PerimetreArrondissementFactory()
    perimetre_arrondissement_B = PerimetreArrondissementFactory()

    perimetre_departement_A = PerimetreDepartementalFactory(
        departement=perimetre_arrondissement_A.departement,
    )
    _perimetre_departement_B = PerimetreDepartementalFactory(
        departement=perimetre_arrondissement_B.departement,
    )
    perimetre_region_A = PerimetreRegionalFactory(
        region=perimetre_departement_A.region,
    )

    enveloppe = DsilEnveloppeFactory(perimetre=perimetre_departement_A)
    simulation = SimulationFactory(enveloppe=enveloppe)

    user = CollegueFactory(perimetre=perimetre_region_A)
    client = ClientWithLoggedUserFactory(user)
    url = reverse("simulation:simulation-detail", kwargs={"slug": simulation.slug})

    response = client.get(url)
    assert response.status_code == 200
    assert len(response.context["territoire_choices"]) == 2
    assert response.context["territoire_choices"] == (
        perimetre_departement_A,
        perimetre_arrondissement_A,
    )


def test_view_with_territory_filter():
    perimetre_arrondissement_A = PerimetreArrondissementFactory()
    perimetre_arrondissement_B = PerimetreArrondissementFactory(
        arrondissement=ArrondissementFactory(
            departement=perimetre_arrondissement_A.departement
        )
    )

    perimetre_departement_A = PerimetreDepartementalFactory(
        departement=perimetre_arrondissement_A.departement,
    )

    enveloppe = DetrEnveloppeFactory(perimetre=perimetre_departement_A)
    simulation = SimulationFactory(enveloppe=enveloppe)

    enveloppe_projets_A = EnveloppeProjetFactory.create_batch(
        2,
        dotation=enveloppe.dotation,
        projet__dossier_ds__perimetre=perimetre_arrondissement_A,
    )
    for enveloppe_projet_A in enveloppe_projets_A:
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet=enveloppe_projet_A,
        )
    enveloppe_projets_B = EnveloppeProjetFactory.create_batch(
        3,
        dotation=enveloppe.dotation,
        projet__dossier_ds__perimetre=perimetre_arrondissement_B,
    )

    for enveloppe_projet_B in enveloppe_projets_B:
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet=enveloppe_projet_B,
        )

    assert Projet.objects.count() == 5
    assert Projet.objects.for_perimetre(perimetre_departement_A).count() == 5
    assert Projet.objects.for_perimetre(perimetre_arrondissement_A).count() == 2
    assert Projet.objects.for_perimetre(perimetre_arrondissement_B).count() == 3

    user = CollegueFactory(perimetre=perimetre_departement_A)
    req = RequestFactory(user=user)
    filter_params = {
        "territoire": [perimetre_arrondissement_A.id],
    }
    simulation_projets = _get_filtered_simulation_projets(
        req, simulation, filter_params
    )

    assert simulation_projets.count() == 2
    assert all(
        simulation_projet.projet.perimetre == perimetre_arrondissement_A
        for simulation_projet in simulation_projets
    )


def test_get_projet_queryset_calls_prefetch(req, simulation, create_simulation_projets):
    filter_params = {}
    with patch("gsl.simulation.views.simulation_views.Prefetch") as mock_prefetch:
        queryset = _get_filtered_simulation_projets(req, simulation, filter_params)

        assert queryset.exists()
        assert mock_prefetch.call_count == 3
