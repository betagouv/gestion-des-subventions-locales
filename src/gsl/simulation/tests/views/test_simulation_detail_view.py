import csv
import io
import re
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import resolve, reverse
from django.utils import timezone

from dn.sync.models import Dotation
from gsl.core.tests.factories import (
    CollegueFactory,
    PerimetreDepartementalFactory,
    RequestFactory,
)
from gsl.programmation.tests.factories import (
    DetrEnveloppeFactory,
    DsilEnveloppeFactory,
)
from gsl.projet.models import Projet
from gsl.projet.tests.factories import (
    DetrProjetFactory,
    DsilProjetFactory,
    ProjetFactory,
)

from ...models import SimulationProjet
from ...tables import columns_for_dotation
from ...views.simulation_views import SimulationDetailView
from ..factories import (
    SimulationFactory,
    SimulationProjetFactory,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def user_with_departement_perimetre():
    """User with departmental perimeter for accessing simulation pages"""
    perimetre = PerimetreDepartementalFactory()
    return CollegueFactory(perimetre=perimetre)


@pytest.fixture
def client_logged_in(user_with_departement_perimetre):
    """Authenticated client with logged-in user"""
    client = Client()
    client.force_login(user_with_departement_perimetre)
    return client


@pytest.fixture
def detr_envelope(user_with_departement_perimetre):
    """DETR envelope for user's perimeter"""
    return DetrEnveloppeFactory(perimetre=user_with_departement_perimetre.perimetre)


@pytest.fixture
def dsil_envelope(user_with_departement_perimetre):
    """DSIL envelope for user's perimeter"""
    return DsilEnveloppeFactory(perimetre=user_with_departement_perimetre.perimetre)


@pytest.fixture
def double_enveloppe_projet(user_with_departement_perimetre):
    """Project eligible for both DETR and DSIL (double dotation)"""
    projet = ProjetFactory(
        dossier_ds__perimetre=user_with_departement_perimetre.perimetre
    )
    # Create both DETR and DSIL dotations for same project
    detr_dotation = DetrProjetFactory(projet=projet)
    dsil_dotation = DsilProjetFactory(projet=projet)
    return projet, detr_dotation, dsil_dotation


@pytest.mark.parametrize(
    "export_type, content_type",
    (
        ("csv", "text/csv"),
        (
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        ("xls", "application/vnd.ms-excel"),
        ("ods", "application/vnd.oasis.opendocument.spreadsheet"),
    ),
)
def test_get_filter_projets_export_view(export_type, content_type):
    ### Arrange
    perimetre = PerimetreDepartementalFactory()
    user = CollegueFactory(perimetre=perimetre)
    simulation = SimulationFactory(
        title="Ma Simulation",
        enveloppe__dotation=Dotation.DSIL,
        enveloppe__perimetre=perimetre,
    )
    SimulationProjetFactory.create_batch(
        2,
        enveloppe_projet__dotation=Dotation.DSIL,
        simulation=simulation,
        status=SimulationProjet.STATUS_ACCEPTED,
    )
    SimulationProjetFactory.create_batch(
        3,
        enveloppe_projet__dotation=Dotation.DSIL,
        simulation=simulation,
        status=SimulationProjet.STATUS_REFUSED,
    )
    projets = Projet.objects.all()
    assert projets.count() == 5
    today = timezone.now().strftime("%Y-%m-%d")

    ### Act
    req = RequestFactory(user=user)
    view = SimulationDetailView()
    kwargs = {"slug": simulation.slug}
    url = reverse("simulation:simulation-detail", kwargs=kwargs)
    request = req.get(
        url,
        data={"status": [SimulationProjet.STATUS_ACCEPTED], "export": export_type},
    )
    request.resolver_match = resolve(url)
    view.request = request
    view.kwargs = kwargs
    response = view.get(request)

    ### Assert
    assert response.status_code == 200
    assert response["Content-Disposition"] == (
        f'attachment; filename="{today} simulation Ma Simulation.{export_type}"'
    )
    assert response["Content-Type"] == content_type

    if export_type == "csv":
        csv_content = response.content.decode("utf-8")
        csv_lines = list(csv.reader(io.StringIO(csv_content)))
        assert len(csv_lines) == 3  # 1 header + 2 projets acceptés


class TestDoubleDotationDisplayOnDetrSimulation:
    """Tests for displaying DSIL info under DETR simulation projects"""

    def test_detr_simulation_page_displays_dsil_information(
        self, client_logged_in, detr_envelope, double_enveloppe_projet, dsil_envelope
    ):
        """
        When viewing DETR simulation page, DSIL information should be displayed
        under each project line for user information
        """
        projet, detr_dotation, dsil_dotation = double_enveloppe_projet

        # Create DETR simulation with the DETR-specific envelope
        detr_simulation = SimulationFactory(enveloppe=detr_envelope)
        dsil_simulation = SimulationFactory(enveloppe=dsil_envelope)

        SimulationProjetFactory(
            simulation=detr_simulation, enveloppe_projet=detr_dotation
        )
        SimulationProjetFactory(
            simulation=dsil_simulation, enveloppe_projet=dsil_dotation
        )

        # Access DETR simulation detail page
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": detr_simulation.slug},
        )
        response = client_logged_in.get(url)

        assert response.status_code == 200
        content = response.content.decode()

        # Check for DETR project main row
        assert str(projet.dossier_ds.projet_intitule) in content
        # Check for other-dotation row indicating DSIL information
        assert "gsl-projet-table__row--other-dotation" in content

    def test_detr_simulation_shows_both_dotation_amounts(
        self, client_logged_in, detr_envelope, double_enveloppe_projet, dsil_envelope
    ):
        """
        DETR simulation should show DETR amounts in main row and DSIL amounts
        in other-dotation row
        """
        projet, detr_dotation, dsil_dotation = double_enveloppe_projet
        detr_simulation = SimulationFactory(enveloppe=detr_envelope)
        dsil_simulation = SimulationFactory(enveloppe=dsil_envelope)

        SimulationProjetFactory(
            simulation=detr_simulation,
            enveloppe_projet=detr_dotation,
            montant=5000,
        )
        SimulationProjetFactory(
            simulation=dsil_simulation,
            enveloppe_projet=dsil_dotation,
            montant=3000,
        )

        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": detr_simulation.slug},
        )
        response = client_logged_in.get(url)

        assert response.status_code == 200
        content = response.content.decode()
        assert "5\xa0000" in content
        assert "3\xa0000" in content

    def test_single_enveloppe_projet_no_secondary_row(
        self, client_logged_in, detr_envelope
    ):
        """
        Projects with only DETR dotation should not display secondary row
        """
        perimetre = detr_envelope.perimetre
        projet = ProjetFactory(dossier_ds__perimetre=perimetre)
        detr_dotation = DetrProjetFactory(projet=projet)

        detr_simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=detr_simulation, enveloppe_projet=detr_dotation
        )

        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": detr_simulation.slug},
        )
        response = client_logged_in.get(url)

        assert response.status_code == 200
        content = response.content.decode()
        assert "gsl-projet-table__row--other-dotation" not in content


class TestNotifiedProjectDisplayOnSimulationTable:
    """Tests for display of notified projects in simulation table (text instead of forms)"""

    def test_notified_project_shows_text_instead_of_montant_and_dotation_form(
        self, client_logged_in, detr_envelope
    ):
        """
        Notified projects should show montant as text instead of input field
        """
        perimetre = detr_envelope.perimetre
        projet = ProjetFactory(dossier_ds__perimetre=perimetre)
        detr_dotation = DetrProjetFactory(projet=projet, notified_at=timezone.now())

        detr_simulation = SimulationFactory(enveloppe=detr_envelope)
        simu = SimulationProjetFactory(
            simulation=detr_simulation,
            enveloppe_projet=detr_dotation,
            montant=5000,
        )

        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": detr_simulation.slug},
        )
        response = client_logged_in.get(url)

        assert response.status_code == 200
        content = response.content.decode()
        # Should NOT have the montant edit button for notified projects
        assert f"edit-montant/{simu.id}/" not in content
        # Should show formatted amount
        assert "5\xa0000" in content
        # Should NOT have the dotation dropdown form for notified projects
        assert "simulation-projet-dotation-form" not in content
        # Should show dotation as text
        assert "DETR" in content
        # Should NOT be selectable for bulk actions
        assert f'id="bulk-status-checkbox-{simu.id}"' not in content

    def test_non_notified_project_shows_forms(self, client_logged_in, detr_envelope):
        """
        Non-notified projects should still show editable forms
        """
        perimetre = detr_envelope.perimetre
        projet = ProjetFactory(dossier_ds__perimetre=perimetre)
        detr_dotation = DetrProjetFactory(projet=projet)

        detr_simulation = SimulationFactory(enveloppe=detr_envelope)
        simu = SimulationProjetFactory(
            simulation=detr_simulation, enveloppe_projet=detr_dotation
        )

        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": detr_simulation.slug},
        )
        response = client_logged_in.get(url)

        assert response.status_code == 200
        content = response.content.decode()
        # The dotations are read only: they are managed from the projet
        assert "simulation-projet-dotation-form" not in content
        # Should have the montant edit button
        assert f"edit-montant/{simu.id}/" in content
        # Should be selectable for the bulk status change
        assert re.search(
            rf'id="bulk-status-checkbox-{simu.id}"[^>]*data-actions="simulation_status"',
            content,
        )


def _simulation_with_one_projet(
    user, dotation=Dotation.DSIL, **simulation_projet_kwargs
):
    simulation = SimulationFactory(
        enveloppe__dotation=dotation,
        enveloppe__perimetre=user.perimetre,
    )
    SimulationProjetFactory(
        enveloppe_projet__dotation=dotation,
        simulation=simulation,
        **simulation_projet_kwargs,
    )
    return simulation


DETR_COLUMNS = ["seuil-commission-detr", "avis-commission-detr"]


def _export(simulation, user, export_type="csv", **query_params):
    kwargs = {"slug": simulation.slug}
    url = reverse("simulation:simulation-detail", kwargs=kwargs)
    request = RequestFactory(user=user).get(
        url, data={**query_params, "export": export_type}
    )
    request.resolver_match = resolve(url)
    view = SimulationDetailView()
    view.request = request
    view.kwargs = kwargs
    return view.get(request)


def _csv_rows(response):
    content = response.content.decode("utf-8")
    return list(csv.reader(io.StringIO(content)))


class TestExportColumns:
    def test_export_only_requested_columns(self):
        user = CollegueFactory(perimetre=PerimetreDepartementalFactory())
        simulation = _simulation_with_one_projet(user)

        response = _export(simulation, user, columns=["date-depot", "arrondissement"])

        headers = _csv_rows(response)[0]
        assert headers == ["Date de dépôt", "Intitulé du projet", "Arrondissement"]

    def test_export_keeps_only_the_filters_in_the_saved_ones(self):
        user = CollegueFactory(perimetre=PerimetreDepartementalFactory())
        simulation = _simulation_with_one_projet(user)

        _export(
            simulation,
            user,
            status=[SimulationProjet.STATUS_ACCEPTED],
            columns=["arrondissement"],
        )

        simulation.refresh_from_db()
        assert simulation.filters == {"status": [SimulationProjet.STATUS_ACCEPTED]}

    def test_export_without_requested_columns_keeps_only_unhideable_ones(self):
        user = CollegueFactory(perimetre=PerimetreDepartementalFactory())
        simulation = _simulation_with_one_projet(user)

        response = _export(simulation, user)

        headers = _csv_rows(response)[0]
        assert headers == ["Intitulé du projet"]

    def test_export_detr_columns_of_a_detr_simulation(self):
        user = CollegueFactory(perimetre=PerimetreDepartementalFactory())
        simulation = _simulation_with_one_projet(user, Dotation.DETR)

        response = _export(simulation, user, columns=DETR_COLUMNS)

        headers = _csv_rows(response)[0]
        assert headers == [
            "Intitulé du projet",
            "Montant demandé supérieur à 100 000€ ?",
            "Avis de la commission",
        ]

    def test_export_ignores_detr_columns_of_a_dsil_simulation(self):
        user = CollegueFactory(perimetre=PerimetreDepartementalFactory())
        simulation = _simulation_with_one_projet(user, Dotation.DSIL)

        response = _export(simulation, user, columns=DETR_COLUMNS)

        headers = _csv_rows(response)[0]
        assert headers == ["Intitulé du projet"]


class TestExportContent:
    @pytest.mark.parametrize("export_type", ("csv", "xlsx", "xls", "ods"))
    def test_export_with_every_column(self, export_type):
        user = CollegueFactory(perimetre=PerimetreDepartementalFactory())
        simulation = _simulation_with_one_projet(user)
        every_column = [
            column.css_key for column in columns_for_dotation(simulation.dotation)
        ]

        response = _export(simulation, user, export_type, columns=every_column)

        assert response.status_code == 200

    def test_csv_cells_are_converted(self):
        user = CollegueFactory(perimetre=PerimetreDepartementalFactory())
        simulation = _simulation_with_one_projet(
            user,
            montant=Decimal("1234.50"),
            status=SimulationProjet.STATUS_ACCEPTED,
        )

        response = _export(
            simulation,
            user,
            columns=["montant-retenu", "statut", "completed-dossier"],
        )

        headers, row = _csv_rows(response)
        cells = dict(zip(headers, row))
        assert cells["Montant prévisionnel accordé (€)"] == "1234.50"
        assert cells["Statut"] == "✅ Accepté"
        assert cells["Dossier complet"] == "Oui"


class TestFilterPersistence:
    """Tests that simulation filters are saved to and restored from the Simulation model."""

    def test_filters_saved_on_simulation(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        client_logged_in.get(url, {"status": "draft", "porteur": "epci"})

        simulation.refresh_from_db()
        assert simulation.filters == {
            "status": ["draft"],
            "porteur": ["epci"],
        }

    def test_filters_restored_from_simulation(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(
            enveloppe=detr_envelope, filters={"status": ["draft"]}
        )
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        response = client_logged_in.get(url)
        assert response.status_code == 302
        assert "status=draft" in response.url

    def test_no_redirect_when_no_saved_filters(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        response = client_logged_in.get(url)
        assert response.status_code == 200

    def test_reset_clears_filters(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(
            enveloppe=detr_envelope, filters={"status": ["draft"]}
        )
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        client_logged_in.get(url, {"reset_filters": "1"})

        simulation.refresh_from_db()
        assert simulation.filters is None

    def test_page_param_not_saved_as_filter(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        client_logged_in.get(url, {"status": "draft", "page": "1"})

        simulation.refresh_from_db()
        assert "page" not in simulation.filters

    def test_page_only_does_not_save_and_does_not_redirect(
        self, client_logged_in, detr_envelope
    ):
        simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        response = client_logged_in.get(url, {"page": "1"})
        assert response.status_code == 200
        simulation.refresh_from_db()
        assert simulation.filters is None

    def test_order_saved_as_filter(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        client_logged_in.get(url, {"order": "-montant_retenu"})

        simulation.refresh_from_db()
        assert simulation.filters == {"order": ["-montant_retenu"]}

    def test_order_restored_from_simulation(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(
            enveloppe=detr_envelope, filters={"order": ["-cout_total"]}
        )
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        response = client_logged_in.get(url)
        assert response.status_code == 302
        assert "order=-cout_total" in response.url

    def test_filters_and_order_saved_together(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        client_logged_in.get(url, {"status": "draft", "order": "cout_total"})

        simulation.refresh_from_db()
        assert simulation.filters == {
            "status": ["draft"],
            "order": ["cout_total"],
        }

    def test_reset_clears_order_too(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(
            enveloppe=detr_envelope, filters={"order": ["-cout_total"]}
        )
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        client_logged_in.get(url, {"reset_filters": "1"})

        simulation.refresh_from_db()
        assert simulation.filters is None

    def test_empty_string_values_not_saved(self, client_logged_in, detr_envelope):
        simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        response = client_logged_in.get(url, {"cout_min": "", "cout_max": ""})
        assert response.status_code == 200
        simulation.refresh_from_db()
        assert simulation.filters is None

    def test_filters_scoped_per_simulation(self, client_logged_in, detr_envelope):
        sim1 = SimulationFactory(enveloppe=detr_envelope)
        sim2 = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=sim1, enveloppe_projet__dotation=Dotation.DETR
        )
        SimulationProjetFactory(
            simulation=sim2, enveloppe_projet__dotation=Dotation.DETR
        )

        url1 = reverse("gsl_simulation:simulation-detail", kwargs={"slug": sim1.slug})
        url2 = reverse("gsl_simulation:simulation-detail", kwargs={"slug": sim2.slug})

        client_logged_in.get(url1, {"status": "draft"})
        client_logged_in.get(url2, {"porteur": "epci"})

        sim1.refresh_from_db()
        sim2.refresh_from_db()
        assert sim1.filters == {"status": ["draft"]}
        assert sim2.filters == {"porteur": ["epci"]}

    def test_filters_persist_across_users(
        self, client_logged_in, user_with_departement_perimetre, detr_envelope
    ):
        simulation = SimulationFactory(enveloppe=detr_envelope)
        SimulationProjetFactory(
            simulation=simulation,
            enveloppe_projet__dotation=Dotation.DETR,
        )
        url = reverse(
            "gsl_simulation:simulation-detail",
            kwargs={"slug": simulation.slug},
        )

        client_logged_in.get(url, {"status": "draft"})

        other_user = CollegueFactory(
            perimetre=user_with_departement_perimetre.perimetre
        )
        other_client = Client()
        other_client.force_login(other_user)

        response = other_client.get(url)
        assert response.status_code == 302
        assert "status=draft" in response.url


def test_simulation_detail_view_excludes_projets_with_inactive_dossier(
    user_with_departement_perimetre, client_logged_in
):
    simulation = SimulationFactory(
        enveloppe=DetrEnveloppeFactory(
            perimetre=user_with_departement_perimetre.perimetre
        )
    )
    active_simu_projet = SimulationProjetFactory(
        simulation=simulation,
        enveloppe_projet__projet__dossier_ds__perimetre=user_with_departement_perimetre.perimetre,
        enveloppe_projet__dotation=Dotation.DETR,
    )
    SimulationProjetFactory(
        simulation=simulation,
        enveloppe_projet__projet__dossier_ds__perimetre=user_with_departement_perimetre.perimetre,
        enveloppe_projet__projet__dossier_ds__is_active=False,
        enveloppe_projet__dotation=Dotation.DETR,
    )

    url = reverse("gsl_simulation:simulation-detail", kwargs={"slug": simulation.slug})
    response = client_logged_in.get(url)

    assert response.status_code == 200
    object_list = response.context["object_list"]
    assert object_list.count() == 1
    assert active_simu_projet in object_list
