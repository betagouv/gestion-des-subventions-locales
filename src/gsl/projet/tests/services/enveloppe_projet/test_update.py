import logging
from datetime import UTC

import pytest
from django.utils import timezone
from freezegun import freeze_time

from dn.sync.models import Dossier, Dotation
from dn.sync.tests.factories import DossierFactory
from gsl.core.tests.factories import (
    CollegueFactory,
    PerimetreArrondissementFactory,
    PerimetreDepartementalFactory,
    PerimetreRegionalFactory,
)
from gsl.historique.models import ProjetAction
from gsl.programmation.tests.factories import (
    DetrEnveloppeFactory,
    DsilEnveloppeFactory,
)
from gsl.simulation.models import SimulationProjet
from gsl.simulation.tests.factories import SimulationFactory

from ....constants import ProjetStatus
from ....forms import EnveloppeProjetCreateForm
from ....models import EnveloppeProjet
from ....services.enveloppe_projet_services import EnveloppeProjetService
from ...factories import (
    EnveloppeProjetFactory,
    ProjetFactory,
)

synchroniser = EnveloppeProjetService.create_or_update_enveloppe_projet_from_projet


@pytest.fixture
def perimetres():
    arr_dijon = PerimetreArrondissementFactory()
    dep_21 = PerimetreDepartementalFactory(
        departement=arr_dijon.departement, region=arr_dijon.region
    )
    region_bfc = PerimetreRegionalFactory(region=dep_21.region)

    arr_nanterre = PerimetreArrondissementFactory()
    dep_92 = PerimetreDepartementalFactory(departement=arr_nanterre.departement)
    region_idf = PerimetreRegionalFactory(region=dep_92.region)
    return [
        arr_dijon,
        dep_21,
        region_bfc,
        arr_nanterre,
        dep_92,
        region_idf,
    ]


# -- accepted dossier — ProjetAction dotation --


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_accepted_creates_dotation_added_action_for_new_dotation(perimetres):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)

    dossier = DossierFactory(
        ds_state=Dossier.State.ACCEPTE,
        demande_dispositif_sollicite="DETR et DSIL",
        annotations_dotation="DETR et DSIL",
        annotations_assiette_detr=10_000,
        annotations_montant_accorde_detr=5_000,
        annotations_assiette_dsil=20_000,
        annotations_montant_accorde_dsil=10_000,
        ds_date_traitement=timezone.datetime(2025, 1, 15, tzinfo=UTC),
        perimetre=arr_dijon,
    )
    projet = ProjetFactory(dossier_ds=dossier)
    synchroniser(projet)
    assert projet.enveloppeprojet_set.count() == 2

    # Simulate DN adding DSIL after initial import had only DETR
    projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).delete()
    assert projet.enveloppeprojet_set.count() == 1

    synchroniser(projet)

    actions = ProjetAction.objects.filter(
        projet=projet, action_type=ProjetAction.TYPE_DOTATION_ADDED
    )
    assert actions.count() == 1
    action = actions.first()
    assert action.dotation == Dotation.DSIL
    assert action.source == ProjetAction.SOURCE_DN
    assert action.actor is None

    dsil = projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).get()
    assert dsil.status == ProjetStatus.ACCEPTED
    assert dsil.montant == 10_000


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_accepted_creates_dotation_removed_action_when_dotation_dropped(
    perimetres,
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)

    dossier = DossierFactory(
        ds_state=Dossier.State.ACCEPTE,
        demande_dispositif_sollicite="DETR et DSIL",
        annotations_dotation="DETR",
        annotations_assiette_detr=10_000,
        annotations_montant_accorde_detr=5_000,
        ds_date_traitement=timezone.datetime(2025, 1, 15, tzinfo=UTC),
        perimetre=arr_dijon,
    )
    projet = ProjetFactory(dossier_ds=dossier)
    EnveloppeProjetFactory(
        projet=projet, dotation=Dotation.DETR, status=ProjetStatus.PROCESSING
    )
    EnveloppeProjetFactory(
        projet=projet, dotation=Dotation.DSIL, status=ProjetStatus.PROCESSING
    )

    synchroniser(projet)

    actions = ProjetAction.objects.filter(
        projet=projet, action_type=ProjetAction.TYPE_DOTATION_REMOVED
    )
    assert actions.count() == 1
    action = actions.first()
    assert action.dotation == Dotation.DSIL
    assert action.source == ProjetAction.SOURCE_DN
    assert action.actor is None


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_accepted_does_not_create_removed_action_for_already_refused_dotation(
    perimetres,
):
    arr_dijon, dep_21, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)

    dossier = DossierFactory(
        ds_state=Dossier.State.ACCEPTE,
        demande_dispositif_sollicite="DETR",
        annotations_dotation="DETR",
        annotations_assiette_detr=10_000,
        annotations_montant_accorde_detr=5_000,
        ds_date_traitement=timezone.datetime(2025, 1, 15, tzinfo=UTC),
        perimetre=arr_dijon,
    )
    projet = ProjetFactory(dossier_ds=dossier)
    EnveloppeProjetFactory(projet=projet, dotation=Dotation.DETR)
    EnveloppeProjetFactory(
        projet=projet, dotation=Dotation.DSIL, status=ProjetStatus.REFUSED
    )

    synchroniser(projet)

    assert (
        ProjetAction.objects.filter(
            projet=projet, action_type=ProjetAction.TYPE_DOTATION_REMOVED
        ).count()
        == 0
    )


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_accepted_creates_new_enveloppe_projets(
    perimetres,
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)

    dossier = DossierFactory(
        ds_state=Dossier.State.EN_INSTRUCTION,
        demande_dispositif_sollicite="DETR",
        annotations_assiette_detr=None,
        annotations_montant_accorde_detr=None,
        ds_date_traitement=None,
        perimetre=arr_dijon,
    )
    projet = ProjetFactory(
        dossier_ds=dossier,
    )

    synchroniser(projet)
    assert projet.enveloppeprojet_set.count() == 1

    # Projet has been accepted on DN for DETR and DSIL
    dossier.ds_state = Dossier.State.ACCEPTE
    dossier.annotations_dotation = "DETR et DSIL"
    dossier.annotations_assiette_detr = 10_000
    dossier.annotations_montant_accorde_detr = 5_000
    dossier.annotations_assiette_dsil = 20_000
    dossier.annotations_montant_accorde_dsil = 15_000
    dossier.ds_date_traitement = timezone.datetime(2025, 1, 15, tzinfo=UTC)
    dossier.save()

    synchroniser(projet)

    assert projet.enveloppeprojet_set.count() == 2

    detr_dp = EnveloppeProjet.objects.for_dotation(Dotation.DETR).get(projet=projet)
    assert detr_dp.status == ProjetStatus.ACCEPTED
    assert detr_dp.assiette == 10_000
    assert detr_dp.montant_retenu == 5_000
    assert detr_dp.taux_retenu == 50

    dsil_dp = EnveloppeProjet.objects.for_dotation(Dotation.DSIL).get(projet=projet)
    assert dsil_dp.status == ProjetStatus.ACCEPTED
    assert dsil_dp.assiette == 20_000
    assert dsil_dp.montant_retenu == 15_000
    assert dsil_dp.taux_retenu == 75


@pytest.mark.django_db
@freeze_time("2025-05-06")
@pytest.mark.parametrize(
    "dotation_status",
    (ProjetStatus.REFUSED, ProjetStatus.DISMISSED),
)
def test_update_accepted_keeps_enveloppe_projets_not_annotated_if_refused_or_dismissed(
    perimetres,
    dotation_status,
):
    # Arrange
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    dsil_enveloppe = DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)

    dossier = DossierFactory(
        ds_state=Dossier.State.EN_INSTRUCTION,
        demande_dispositif_sollicite="DETR et DSIL",
        ds_date_traitement=timezone.datetime(2025, 1, 15, tzinfo=UTC),
        perimetre=arr_dijon,
    )
    projet = ProjetFactory(dossier_ds=dossier)

    synchroniser(projet)
    assert projet.enveloppeprojet_set.count() == 2

    projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).update(
        status=dotation_status,
        enveloppe=dsil_enveloppe,
        date_programmation=timezone.now(),
    )

    # Act
    projet.dossier_ds.ds_state = Dossier.State.ACCEPTE
    projet.dossier_ds.annotations_dotation = "DETR"
    projet.dossier_ds.annotations_assiette_detr = 10_000
    projet.dossier_ds.annotations_montant_accorde_detr = 5_000
    projet.dossier_ds.save()

    synchroniser(projet)

    # Assert
    assert projet.enveloppeprojet_set.count() == 2
    assert (
        EnveloppeProjet.objects.for_dotation(Dotation.DETR)
        .filter(projet=projet, status=ProjetStatus.ACCEPTED)
        .exists()
    )
    assert (
        EnveloppeProjet.objects.for_dotation(Dotation.DSIL)
        .filter(projet=projet, status=dotation_status)
        .exists()
    )


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_accepted_removes_enveloppe_projet_not_annotated_if_processing(
    perimetres,
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR et DSIL")

    _accept_on_dn(
        projet, annotations_dotation="DETR", annotations_montant_accorde_detr=5_000
    )
    synchroniser(projet)

    detr = projet.enveloppeprojet_set.get()
    assert detr.dotation == Dotation.DETR
    assert detr.status == ProjetStatus.ACCEPTED
    assert not EnveloppeProjet.all_objects.for_dotation(Dotation.DSIL).exists()


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_accepted_refuses_accepted_enveloppe_projet_not_annotated_and_keeps_it_as_history(
    perimetres,
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    dsil_enveloppe = DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)
    simulation = SimulationFactory(enveloppe=dsil_enveloppe)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR et DSIL")
    _accept_on_dn(
        projet,
        annotations_dotation="DETR et DSIL",
        annotations_montant_accorde_detr=5_000,
        annotations_montant_accorde_dsil=10_000,
    )
    synchroniser(projet)
    ancienne_dsil = projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).get()

    _accept_on_dn(projet, annotations_dotation="DETR")
    synchroniser(projet)

    assert projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get().status == (
        ProjetStatus.ACCEPTED
    )

    ancienne_dsil.refresh_from_db()
    assert ancienne_dsil.is_courant is False
    assert ancienne_dsil.status == ProjetStatus.ACCEPTED
    assert ancienne_dsil.montant == 10_000

    nouvelle_dsil = projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).get()
    assert nouvelle_dsil.pk != ancienne_dsil.pk
    assert nouvelle_dsil.status == ProjetStatus.REFUSED

    simulation_projet = SimulationProjet.objects.get(simulation=simulation)
    assert simulation_projet.enveloppe_projet == nouvelle_dsil
    assert simulation_projet.status == SimulationProjet.STATUS_REFUSED

    dsil_actions = ProjetAction.objects.filter(projet=projet, dotation=Dotation.DSIL)
    assert dsil_actions.filter(
        action_type=ProjetAction.TYPE_STATUS_CHANGE,
        status=ProjetStatus.REFUSED,
        source=ProjetAction.SOURCE_DN,
    ).exists()
    assert not dsil_actions.filter(
        action_type=ProjetAction.TYPE_DOTATION_REMOVED
    ).exists()


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_accepted_double_dotation_with_both_annotated_accepts_both(
    perimetres,
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR et DSIL")

    _accept_on_dn(
        projet,
        annotations_dotation="DETR et DSIL",
        annotations_montant_accorde_detr=5_000,
        annotations_montant_accorde_dsil=None,
    )
    synchroniser(projet)

    detr = projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get()
    assert detr.status == ProjetStatus.ACCEPTED
    assert detr.montant == 5_000
    dsil = projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).get()
    assert dsil.status == ProjetStatus.ACCEPTED
    assert dsil.montant == 0


@pytest.mark.django_db
@freeze_time("2025-05-06")
@pytest.mark.parametrize(
    "initial_dsil_status, expected_dsil_actions",
    (
        (ProjetStatus.PROCESSING, [ProjetStatus.ACCEPTED]),
        (ProjetStatus.REFUSED, [ProjetStatus.ACCEPTED]),
        (ProjetStatus.DISMISSED, [ProjetStatus.ACCEPTED]),
        (ProjetStatus.ACCEPTED, []),
    ),
)
def test_update_accepted_accepts_annotated_dotation_whatever_its_status(
    perimetres, initial_dsil_status, expected_dsil_actions
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    dsil_enveloppe = DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR et DSIL")
    _force_status(projet, Dotation.DSIL, initial_dsil_status, dsil_enveloppe)
    ancienne_detr = projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get()
    ancienne_dsil = projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).get()

    _accept_on_dn(
        projet,
        annotations_dotation="DETR et DSIL",
        annotations_montant_accorde_dsil=4_000,
    )
    synchroniser(projet)

    _assert_treated_from_dn(
        projet, ancienne_detr, ProjetStatus.ACCEPTED, [ProjetStatus.ACCEPTED]
    )
    _assert_treated_from_dn(
        projet, ancienne_dsil, ProjetStatus.ACCEPTED, expected_dsil_actions
    )


# -- accepted dossier — single dotation --


@pytest.mark.django_db
@freeze_time("2025-05-06")
@pytest.mark.parametrize(
    "dotation, montant_field",
    (
        (Dotation.DETR, "annotations_montant_accorde_detr"),
        (Dotation.DSIL, "annotations_montant_accorde_dsil"),
    ),
)
@pytest.mark.parametrize(
    "montant_annote, expected_montant",
    ((5_000, 5_000), (None, 0)),
)
def test_update_accepted_single_dotation_accepts_annotated_dotation(
    perimetres, dotation, montant_field, montant_annote, expected_montant
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande=dotation)

    _accept_on_dn(
        projet, annotations_dotation=dotation, **{montant_field: montant_annote}
    )
    synchroniser(projet)

    enveloppe_projet = projet.enveloppeprojet_set.get()
    assert enveloppe_projet.status == ProjetStatus.ACCEPTED
    assert enveloppe_projet.montant == expected_montant


@pytest.mark.django_db
@freeze_time("2025-05-06")
@pytest.mark.parametrize(
    "initial_status, expected_status, expected_montant",
    (
        (ProjetStatus.PROCESSING, ProjetStatus.ACCEPTED, 0),
        (ProjetStatus.ACCEPTED, ProjetStatus.ACCEPTED, 4_000),
        (ProjetStatus.REFUSED, ProjetStatus.REFUSED, None),
        (ProjetStatus.DISMISSED, ProjetStatus.DISMISSED, None),
    ),
)
def test_update_accepted_single_dotation_with_empty_annotations_dotation_accepts_it_if_processing(
    perimetres, caplog, initial_status, expected_status, expected_montant
):
    arr_dijon, dep_21, *_ = perimetres
    detr_enveloppe = DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR")
    _force_status(projet, Dotation.DETR, initial_status, detr_enveloppe)

    _accept_on_dn(projet, annotations_dotation="")
    with caplog.at_level(logging.WARNING):
        synchroniser(projet)

    detr = projet.enveloppeprojet_set.get()
    assert detr.status == expected_status
    assert detr.montant == expected_montant
    _assert_empty_annotations_dotation_warning(caplog, projet)


# -- accepted dossier — double dotation with empty annotations_dotation --


@pytest.mark.django_db
@freeze_time("2025-05-06")
@pytest.mark.parametrize(
    "initial_dsil_status, expected_dsil_status",
    (
        (ProjetStatus.PROCESSING, ProjetStatus.ACCEPTED),
        (ProjetStatus.REFUSED, ProjetStatus.REFUSED),
        (ProjetStatus.DISMISSED, ProjetStatus.DISMISSED),
    ),
)
def test_update_accepted_double_dotation_with_empty_annotations_dotation_accepts_the_processing_ones(
    perimetres, caplog, initial_dsil_status, expected_dsil_status
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    dsil_enveloppe = DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR et DSIL")
    _force_status(projet, Dotation.DSIL, initial_dsil_status, dsil_enveloppe)

    _accept_on_dn(projet, annotations_dotation="")
    with caplog.at_level(logging.WARNING):
        synchroniser(projet)

    assert projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get().status == (
        ProjetStatus.ACCEPTED
    )
    assert projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).get().status == (
        expected_dsil_status
    )
    _assert_empty_annotations_dotation_warning(caplog, projet)


@pytest.mark.django_db
@freeze_time("2025-05-06")
@pytest.mark.parametrize(
    "initial_dsil_status, expected_dsil_actions",
    (
        (ProjetStatus.PROCESSING, [ProjetStatus.REFUSED]),
        (ProjetStatus.DISMISSED, [ProjetStatus.REFUSED]),
        (ProjetStatus.REFUSED, []),
        (ProjetStatus.ACCEPTED, [ProjetStatus.REFUSED]),
    ),
)
def test_update_refused_refuses_every_dotation(
    perimetres, initial_dsil_status, expected_dsil_actions
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    dsil_enveloppe = DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR et DSIL")
    _force_status(projet, Dotation.DSIL, initial_dsil_status, dsil_enveloppe)
    ancienne_detr = projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get()
    ancienne_dsil = projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).get()

    _treat_on_dn(projet, Dossier.State.REFUSE)
    synchroniser(projet)

    _assert_treated_from_dn(
        projet, ancienne_detr, ProjetStatus.REFUSED, [ProjetStatus.REFUSED]
    )
    _assert_treated_from_dn(
        projet, ancienne_dsil, ProjetStatus.REFUSED, expected_dsil_actions
    )


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_refused_leaves_the_superseded_enveloppe_projet_assiette_untouched(
    perimetres,
):
    arr_dijon, dep_21, *_ = perimetres
    detr_enveloppe = DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR")
    _force_status(projet, Dotation.DETR, ProjetStatus.ACCEPTED, detr_enveloppe)
    projet.enveloppeprojet_set.for_dotation(Dotation.DETR).update(assiette=100_000)
    ancienne = projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get()

    _treat_on_dn(projet, Dossier.State.REFUSE, annotations_assiette_detr=80_000)
    synchroniser(projet)

    ancienne.refresh_from_db()
    assert ancienne.is_courant is False
    assert ancienne.assiette == 100_000
    nouvelle = projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get()
    assert nouvelle.status == ProjetStatus.REFUSED
    assert nouvelle.assiette == 80_000


@pytest.mark.django_db
@freeze_time("2025-05-06")
def test_update_refused_keeps_the_ej_on_the_new_courant_enveloppe_projet(perimetres):
    arr_dijon, dep_21, *_ = perimetres
    detr_enveloppe = DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR")
    _force_status(projet, Dotation.DETR, ProjetStatus.ACCEPTED, detr_enveloppe)
    projet.enveloppeprojet_set.for_dotation(Dotation.DETR).update(ej="2105003612")

    _treat_on_dn(projet, Dossier.State.REFUSE)
    synchroniser(projet)

    nouvelle = projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get()
    assert nouvelle.ej == "2105003612"


@pytest.mark.django_db
@freeze_time("2025-05-06")
@pytest.mark.parametrize(
    "initial_dsil_status, expected_dsil_status, expected_dsil_actions",
    (
        (ProjetStatus.PROCESSING, ProjetStatus.DISMISSED, [ProjetStatus.DISMISSED]),
        (ProjetStatus.DISMISSED, ProjetStatus.DISMISSED, []),
        (ProjetStatus.REFUSED, ProjetStatus.REFUSED, []),
        (ProjetStatus.ACCEPTED, ProjetStatus.DISMISSED, [ProjetStatus.DISMISSED]),
    ),
)
def test_update_sans_suite_dismisses_every_dotation_not_refused(
    perimetres, initial_dsil_status, expected_dsil_status, expected_dsil_actions
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres
    DetrEnveloppeFactory(perimetre=dep_21, annee=2025)
    dsil_enveloppe = DsilEnveloppeFactory(perimetre=region_bfc, annee=2025)
    projet = _synchronised_projet_en_instruction(arr_dijon, demande="DETR et DSIL")
    _force_status(projet, Dotation.DSIL, initial_dsil_status, dsil_enveloppe)
    ancienne_detr = projet.enveloppeprojet_set.for_dotation(Dotation.DETR).get()
    ancienne_dsil = projet.enveloppeprojet_set.for_dotation(Dotation.DSIL).get()

    _treat_on_dn(projet, Dossier.State.SANS_SUITE)
    synchroniser(projet)

    _assert_treated_from_dn(
        projet, ancienne_detr, ProjetStatus.DISMISSED, [ProjetStatus.DISMISSED]
    )
    _assert_treated_from_dn(
        projet, ancienne_dsil, expected_dsil_status, expected_dsil_actions
    )


def date_programmation_avant_instruction(status):
    if status == ProjetStatus.PROCESSING:
        return None
    return timezone.datetime(2025, 1, 10, tzinfo=UTC)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status_1, status_2",
    (
        (ProjetStatus.ACCEPTED, ProjetStatus.ACCEPTED),
        (ProjetStatus.REFUSED, ProjetStatus.REFUSED),
        (ProjetStatus.DISMISSED, ProjetStatus.DISMISSED),
        (ProjetStatus.REFUSED, ProjetStatus.DISMISSED),
        (ProjetStatus.PROCESSING, ProjetStatus.DISMISSED),
        (ProjetStatus.PROCESSING, ProjetStatus.REFUSED),
    ),
)
@freeze_time("2025-05-06")
def test_update_back_to_instruction(perimetres, status_1, status_2):
    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.EN_INSTRUCTION,
        dossier_ds__ds_date_traitement=timezone.datetime(2025, 1, 10, tzinfo=UTC),
        dossier_ds__ds_date_passage_en_instruction=timezone.datetime(
            2025, 1, 15, tzinfo=UTC
        ),
    )

    # Create enveloppe projets with different statuses, programmed before the
    # passage en instruction so none of them is kept as is.
    detr_dp = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DETR,
        status=status_1,
        date_programmation=date_programmation_avant_instruction(status_1),
    )
    dsil_dp = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DSIL,
        status=status_2,
        date_programmation=date_programmation_avant_instruction(status_2),
    )

    synchroniser(projet)

    detr_dp = courant(detr_dp)
    assert detr_dp.status == ProjetStatus.PROCESSING

    dsil_dp = courant(dsil_dp)
    assert dsil_dp.status == ProjetStatus.PROCESSING


@pytest.mark.parametrize(
    "refused_or_dismissed", (ProjetStatus.REFUSED, ProjetStatus.DISMISSED)
)
@pytest.mark.django_db
def test_update_back_to_instruction_with_one_accepted_and_one_refused_or_dismissed(
    perimetres,
    refused_or_dismissed,
):
    arr_dijon, dep_21, region_bfc, *_ = perimetres

    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.EN_INSTRUCTION,
        dossier_ds__ds_date_traitement=timezone.datetime(2025, 1, 10, tzinfo=UTC),
        dossier_ds__ds_date_passage_en_instruction=timezone.datetime(
            2025, 1, 15, tzinfo=UTC
        ),
        dossier_ds__perimetre=arr_dijon,
    )

    # Create one accepted and one refused or dismissed enveloppe projet, both
    # programmed before the passage en instruction.
    detr_dp = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DETR,
        status=ProjetStatus.ACCEPTED,
        date_programmation=timezone.datetime(2025, 1, 10, tzinfo=UTC),
    )
    dsil_dp = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DSIL,
        status=refused_or_dismissed,
        date_programmation=timezone.datetime(2025, 1, 10, tzinfo=UTC),
    )

    synchroniser(projet)

    detr_dp = courant(detr_dp)
    assert detr_dp.status == ProjetStatus.PROCESSING

    dsil_dp = courant(dsil_dp)
    assert dsil_dp.status == ProjetStatus.PROCESSING


@pytest.mark.parametrize(
    "first_status, second_status",
    (
        (ProjetStatus.ACCEPTED, ProjetStatus.ACCEPTED),
        (ProjetStatus.DISMISSED, ProjetStatus.ACCEPTED),
        (ProjetStatus.DISMISSED, ProjetStatus.DISMISSED),
        (ProjetStatus.DISMISSED, ProjetStatus.REFUSED),
        (ProjetStatus.REFUSED, ProjetStatus.ACCEPTED),
        (ProjetStatus.REFUSED, ProjetStatus.DISMISSED),
        (ProjetStatus.REFUSED, ProjetStatus.REFUSED),
    ),
)
@pytest.mark.django_db
def test_update_back_to_instruction_with_a_programmation_after_date_of_passage_en_instruction(
    perimetres,
    first_status,
    second_status,
):
    arr_dijon, *_ = perimetres

    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.EN_INSTRUCTION,
        dossier_ds__ds_date_passage_en_instruction=timezone.datetime(
            2025, 1, 20, tzinfo=UTC
        ),
        dossier_ds__ds_date_traitement=timezone.datetime(2025, 1, 15, tzinfo=UTC),
        dossier_ds__perimetre=arr_dijon,
    )

    detr_dp = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DETR,
        status=first_status,
        date_programmation=timezone.datetime(2025, 1, 25, tzinfo=UTC),
    )
    dsil_dp = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DSIL,
        status=second_status,
        date_programmation=timezone.datetime(2025, 1, 10, tzinfo=UTC),
    )

    # --

    synchroniser(projet)

    # --

    detr_dp = courant(detr_dp)
    assert detr_dp.status == first_status, (
        "The enveloppe projet with status %s should remain %s because it was programmed after the date of passage en instruction"
        % (first_status, first_status)
    )

    dsil_dp = courant(dsil_dp)
    assert dsil_dp.status == ProjetStatus.PROCESSING, (
        "The enveloppe projet with status %s should be set to processing because it was programmed before the date of passage en instruction"
        % second_status
    )
    assert dsil_dp.is_programmee is False


@pytest.mark.parametrize(
    "second_status",
    (ProjetStatus.DISMISSED, ProjetStatus.REFUSED),
)
@pytest.mark.django_db
def test_update_back_to_instruction_with_one_accepted_and_programmation_after_date_of_passage_en_instruction_and_one_dismissed_or_refused(
    perimetres,
    second_status,
):
    arr_dijon, *_ = perimetres

    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.EN_INSTRUCTION,
        dossier_ds__ds_date_passage_en_instruction=timezone.datetime(
            2025, 1, 20, tzinfo=UTC
        ),
        dossier_ds__ds_date_traitement=timezone.datetime(2025, 1, 15, tzinfo=UTC),
        dossier_ds__perimetre=arr_dijon,
    )

    detr_dp = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DETR,
        status=ProjetStatus.ACCEPTED,
        date_programmation=timezone.datetime(2025, 1, 25, tzinfo=UTC),
    )
    dsil_dp = EnveloppeProjetFactory(
        projet=projet,
        dotation=Dotation.DSIL,
        status=second_status,
        date_programmation=timezone.datetime(2025, 1, 10, tzinfo=UTC),
    )

    # --

    synchroniser(projet)

    # --

    detr_dp = courant(detr_dp)
    assert detr_dp.status == ProjetStatus.ACCEPTED, (
        "The accepted enveloppe projet should remain accepted because it was programmed after the date of passage en instruction"
    )
    dsil_dp = courant(dsil_dp)
    assert dsil_dp.status == ProjetStatus.PROCESSING


# -- assiette history --


@pytest.mark.django_db
def test_update_assiette_creates_action_when_assiette_changes():
    enveloppe_projet = EnveloppeProjetFactory(
        dotation=Dotation.DETR,
        assiette=10_000,
        projet__dossier_ds__annotations_assiette_detr=20_000,
    )

    synchroniser(enveloppe_projet.projet)

    actions = ProjetAction.objects.filter(
        projet=enveloppe_projet.projet,
        action_type=ProjetAction.TYPE_ASSIETTE_MODIFIED,
        dotation=Dotation.DETR,
    )
    assert actions.count() == 1
    action = actions.first()
    assert action.euro_field_value == 20_000
    assert action.source == ProjetAction.SOURCE_DN
    assert action.actor is None


@pytest.mark.django_db
def test_update_assiette_does_not_create_action_when_assiette_unchanged():
    enveloppe_projet = EnveloppeProjetFactory(
        dotation=Dotation.DETR,
        assiette=10_000,
        projet__dossier_ds__annotations_assiette_detr=10_000,
    )

    synchroniser(enveloppe_projet.projet)

    assert (
        ProjetAction.objects.filter(
            projet=enveloppe_projet.projet,
            action_type=ProjetAction.TYPE_ASSIETTE_MODIFIED,
        ).count()
        == 0
    )


@pytest.mark.django_db
def test_update_assiette_creates_action_when_assiette_changed():
    enveloppe_projet = EnveloppeProjetFactory(
        dotation=Dotation.DETR,
        assiette=10_000,
        projet__dossier_ds__annotations_assiette_detr=15_000,
    )

    synchroniser(enveloppe_projet.projet)

    actions = ProjetAction.objects.filter(
        projet=enveloppe_projet.projet,
        action_type=ProjetAction.TYPE_ASSIETTE_MODIFIED,
    )
    assert actions.count() == 1
    assert actions.first().euro_field_value == 15_000


# -- ej --


@pytest.mark.django_db
@pytest.mark.parametrize(
    "annotation, expected",
    (
        ("2105000002", "2105000002"),
        (" 2105000002 ", "2105000002"),
        ("", "2105000001"),
    ),
)
def test_update_ej_from_dn_unless_empty(annotation, expected):
    enveloppe_projet = EnveloppeProjetFactory(
        dotation=Dotation.DETR,
        ej="2105000001",
        projet__dossier_ds__annotations_ej_detr=annotation,
    )

    synchroniser(enveloppe_projet.projet)

    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.ej == expected


def courant(enveloppe_projet: EnveloppeProjet) -> EnveloppeProjet:
    """A reopened EnveloppeProjet is replaced by a new courant one."""
    return EnveloppeProjet.objects.get(
        projet=enveloppe_projet.projet, enveloppe__dotation=enveloppe_projet.dotation
    )


# -- helpers --


def _synchronised_projet_en_instruction(perimetre, demande):
    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.EN_INSTRUCTION,
        dossier_ds__demande_dispositif_sollicite=demande,
        dossier_ds__ds_date_traitement=None,
        dossier_ds__perimetre=perimetre,
    )
    synchroniser(projet)
    return projet


def _accept_on_dn(projet, annotations_dotation, **annotations):
    _treat_on_dn(
        projet,
        Dossier.State.ACCEPTE,
        annotations_dotation=annotations_dotation,
        **annotations,
    )


def _treat_on_dn(projet, ds_state, **dossier_fields):
    dossier = projet.dossier_ds
    dossier.ds_state = ds_state
    dossier.ds_date_traitement = timezone.datetime(2025, 1, 15, tzinfo=UTC)
    for field, value in dossier_fields.items():
        setattr(dossier, field, value)
    dossier.save()


def _force_status(projet, dotation, status, enveloppe):
    if status == ProjetStatus.PROCESSING:
        return
    projet.enveloppeprojet_set.for_dotation(dotation).update(
        status=status,
        enveloppe=enveloppe,
        montant=4_000 if status == ProjetStatus.ACCEPTED else None,
        date_programmation=timezone.now(),
    )


def _assert_empty_annotations_dotation_warning(caplog, projet):
    record = next(
        record
        for record in caplog.records
        if record.message
        == "No dotations found in annotations_dotation for accepted dossier"
    )
    assert record.levelname == "WARNING"
    assert record.dossier_ds_number == projet.dossier_ds.ds_number
    assert record.projet == projet.pk


def _assert_treated_from_dn(projet, ancienne, expected_status, expected_status_actions):
    """A treated dotation changing status is kept as history and replaced by a new
    one."""
    is_replaced = (
        ancienne.status in ProjetStatus.FINAL and ancienne.status != expected_status
    )
    courante = projet.enveloppeprojet_set.for_dotation(ancienne.dotation).get()
    assert courante.status == expected_status

    assert (courante.pk != ancienne.pk) is is_replaced
    ancienne.refresh_from_db()
    assert ancienne.is_courant is not is_replaced

    status_actions = ProjetAction.objects.filter(
        projet=projet,
        dotation=ancienne.dotation,
        action_type=ProjetAction.TYPE_STATUS_CHANGE,
        source=ProjetAction.SOURCE_DN,
    ).order_by("pk")
    assert [action.status for action in status_actions] == expected_status_actions


@pytest.mark.django_db
def test_update_keeps_a_reported_dotation_in_processing_once_back_to_instruction():
    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.EN_INSTRUCTION,
        dossier_ds__ds_date_traitement=timezone.datetime(2026, 6, 10, tzinfo=UTC),
        dossier_ds__ds_date_passage_en_instruction=timezone.datetime(
            2026, 11, 2, tzinfo=UTC
        ),
    )
    origine = EnveloppeProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(annee=2026),
        status=ProjetStatus.REFUSED,
        date_programmation=timezone.datetime(2026, 6, 1, tzinfo=UTC),
        notified_at=timezone.datetime(2026, 6, 10, tzinfo=UTC),
    )
    reportee = EnveloppeProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(annee=2027),
        status=ProjetStatus.PROCESSING,
    )

    synchroniser(projet)

    reportee.refresh_from_db()
    assert reportee.is_courant
    assert reportee.status == ProjetStatus.PROCESSING
    origine.refresh_from_db()
    assert origine.is_courant
    assert origine.status == ProjetStatus.REFUSED


@pytest.mark.django_db
@pytest.mark.parametrize(
    "ds_state", (Dossier.State.EN_CONSTRUCTION, Dossier.State.EN_INSTRUCTION)
)
def test_update_after_basculing_one_dotation_keeps_the_other_campagne(ds_state):
    projet = ProjetFactory(
        dossier_ds__ds_state=ds_state,
        dossier_ds__demande_dispositif_sollicite="DETR, DSIL",
    )
    detr = EnveloppeProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(
            perimetre=projet.perimetre, annee=2026
        ).delegation_root,
        status=ProjetStatus.PROCESSING,
    )
    dsil = EnveloppeProjetFactory(
        projet=projet,
        enveloppe=DsilEnveloppeFactory(
            perimetre=projet.perimetre, annee=2026
        ).delegation_root,
        status=ProjetStatus.PROCESSING,
    )
    detr.basculer(2027)

    synchroniser(projet)

    assert sorted(
        (ep.dotation, ep.enveloppe.annee, ep.status)
        for ep in EnveloppeProjet.objects.filter(projet=projet)
    ) == [
        (Dotation.DETR, 2027, ProjetStatus.PROCESSING),
        (Dotation.DSIL, 2026, ProjetStatus.PROCESSING),
    ]
    dsil.refresh_from_db()
    assert dsil.is_courant


@pytest.mark.django_db
def test_update_keeps_a_dotation_added_in_turgot():
    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.EN_CONSTRUCTION,
        dossier_ds__demande_dispositif_sollicite="DETR",
    )
    EnveloppeProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(
            perimetre=projet.perimetre, annee=2026
        ).delegation_root,
        status=ProjetStatus.PROCESSING,
    )
    form = EnveloppeProjetCreateForm(
        data={"annee": 2026, "assiette": "40000"},
        projet=projet,
        dotation=Dotation.DSIL,
        annee=2026,
        user=CollegueFactory(),
    )
    assert form.is_valid(), form.errors
    form.save()

    synchroniser(projet)

    assert sorted(
        ep.dotation for ep in EnveloppeProjet.objects.filter(projet=projet)
    ) == [Dotation.DETR, Dotation.DSIL]


# -- dotations changed in Turgot: DN keeps their campagne --


def _projet_with_dotations_changed_in_turgot(*enveloppe_projets):
    """Each enveloppe projet is (dotation, annee, status)."""
    projet = ProjetFactory(
        dossier_ds__ds_state=Dossier.State.EN_INSTRUCTION,
        dotations_updated_in_app=True,
    )
    for dotation, annee, status in enveloppe_projets:
        enveloppe_factory = (
            DetrEnveloppeFactory if dotation == Dotation.DETR else DsilEnveloppeFactory
        )
        EnveloppeProjetFactory(
            projet=projet,
            enveloppe=enveloppe_factory(
                perimetre=projet.perimetre, annee=annee
            ).delegation_root,
            status=status,
        )
    return projet


def _treat_on_dn_in_2026(projet, ds_state, **dossier_fields):
    _treat_on_dn(projet, ds_state, **dossier_fields)
    projet.dossier_ds.ds_date_traitement = timezone.datetime(2026, 12, 2, tzinfo=UTC)
    projet.dossier_ds.save()


def _campagnes(projet):
    return sorted(
        (ep.dotation, ep.enveloppe.annee, ep.status)
        for ep in EnveloppeProjet.objects.filter(projet=projet)
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "ds_state, status",
    (
        (Dossier.State.SANS_SUITE, ProjetStatus.DISMISSED),
        (Dossier.State.REFUSE, ProjetStatus.REFUSED),
    ),
)
def test_update_closes_dotations_changed_in_turgot_on_their_campagne(ds_state, status):
    projet = _projet_with_dotations_changed_in_turgot(
        (Dotation.DETR, 2026, ProjetStatus.REFUSED),
        (Dotation.DSIL, 2027, ProjetStatus.PROCESSING),
    )

    _treat_on_dn_in_2026(projet, ds_state)
    synchroniser(projet)

    assert _campagnes(projet) == [
        (Dotation.DETR, 2026, ProjetStatus.REFUSED),
        (Dotation.DSIL, 2027, status),
    ]


@pytest.mark.django_db
def test_update_accepts_a_dotation_changed_in_turgot_on_its_campagne():
    projet = _projet_with_dotations_changed_in_turgot(
        (Dotation.DETR, 2027, ProjetStatus.PROCESSING),
    )

    _treat_on_dn_in_2026(
        projet,
        Dossier.State.ACCEPTE,
        annotations_dotation="DETR",
        annotations_montant_accorde_detr=5_000,
    )
    synchroniser(projet)

    assert _campagnes(projet) == [(Dotation.DETR, 2027, ProjetStatus.ACCEPTED)]


@pytest.mark.django_db
def test_update_programs_dotations_untouched_in_turgot_on_the_treatment_year():
    projet = _projet_with_dotations_changed_in_turgot(
        (Dotation.DSIL, 2027, ProjetStatus.PROCESSING),
    )
    projet.dotations_updated_in_app = False
    projet.save()
    DsilEnveloppeFactory(perimetre=projet.perimetre, annee=2026)

    _treat_on_dn_in_2026(projet, Dossier.State.SANS_SUITE)
    synchroniser(projet)

    assert _campagnes(projet) == [(Dotation.DSIL, 2026, ProjetStatus.DISMISSED)]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "ds_state, status",
    (
        (Dossier.State.ACCEPTE, ProjetStatus.ACCEPTED),
        (Dossier.State.REFUSE, ProjetStatus.REFUSED),
        (Dossier.State.SANS_SUITE, ProjetStatus.DISMISSED),
    ),
)
def test_update_programs_a_dotation_treated_on_dn_the_next_year_on_that_year(
    ds_state, status
):
    projet = _projet_with_dotations_changed_in_turgot(
        (Dotation.DETR, 2026, ProjetStatus.PROCESSING),
    )
    projet.dotations_updated_in_app = False
    projet.save()

    # Read back from the database in UTC: the 1st of January at 00:30 in Paris.
    _treat_on_dn(
        projet,
        ds_state,
        ds_date_traitement=timezone.datetime(2026, 12, 31, 23, 30, tzinfo=UTC),
        annotations_dotation="DETR",
        annotations_montant_accorde_detr=5_000,
    )
    synchroniser(projet)

    assert _campagnes(projet) == [(Dotation.DETR, 2027, status)]
