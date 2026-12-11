from decimal import Decimal
from unittest.mock import patch

import pytest
from django.urls import reverse

from dn.sync.models import Dotation
from dn.sync.tests.factories import (
    CategorieDetrFactory,
    CategorieDsilFactory,
    DossierFactory,
)
from gsl.core.tests.factories import (
    ClientWithLoggedUserFactory,
    CollegueFactory,
    PerimetreArrondissementFactory,
)
from gsl.projet.tests.factories import ProjetFactory

pytestmark = pytest.mark.django_db

HTMX_HEADERS = {"HX-Request": "true"}


class TestDossierSansPieceUpdateViewCategories:
    @pytest.fixture
    def user_with_perimetre(self):
        perimetre = PerimetreArrondissementFactory()
        return CollegueFactory(perimetre=perimetre)

    @pytest.fixture
    def dossier_sans_pieces(self, user_with_perimetre):
        perimetre = user_with_perimetre.perimetre
        dossier = DossierFactory(
            demande_renouvellement="REPORT SANS PIECES",
            perimetre=perimetre,
        )
        ProjetFactory(dossier_ds=dossier)
        return dossier

    def test_post_with_categories_saves_them(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        dossier = dossier_sans_pieces
        demarche = dossier.ds_demarche
        departement = dossier.projet.perimetre.departement
        cat_detr = CategorieDetrFactory(
            demarche=demarche, departement=departement, active=True
        )
        cat_dsil = CategorieDsilFactory(demarche=demarche, active=True)

        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier.pk])

        form_data = {
            "demande_dispositif_sollicite": [Dotation.DETR, Dotation.DSIL],
            "finance_cout_total": "100000.00",
            "demande_montant": "50000.00",
            "demande_categorie_detr": cat_detr.pk,
            "demande_categorie_dsil": cat_dsil.pk,
        }

        with patch(
            "dn.sync.forms.EnveloppeProjetService.create_or_update_enveloppe_projet_from_projet"
        ):
            response = client.post(url, data=form_data, headers=HTMX_HEADERS)

        assert response.status_code == 200
        dossier.refresh_from_db()
        assert dossier.demande_categorie_detr == cat_detr
        assert dossier.demande_categorie_dsil == cat_dsil


class TestDossierSansPieceUpdateView:
    @pytest.fixture
    def user_with_perimetre(self):
        perimetre = PerimetreArrondissementFactory()
        return CollegueFactory(perimetre=perimetre)

    @pytest.fixture
    def dossier_sans_pieces(self, user_with_perimetre):
        perimetre = user_with_perimetre.perimetre
        dossier = DossierFactory(
            demande_renouvellement="REPORT SANS PIECES",
            perimetre=perimetre,
        )
        ProjetFactory(dossier_ds=dossier)
        return dossier

    def test_view_get_accessible_for_user_with_perimeter(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])
        response = client.get(url, headers=HTMX_HEADERS)

        assert response.status_code == 200
        assert "form" in response.context

    def test_view_get_renders_modal_and_opens_it(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])
        response = client.get(url, headers=HTMX_HEADERS)

        modal_id = f"dossier-sans-piece-modal-{dossier_sans_pieces.pk}"
        content = response.content.decode()
        assert "<dialog" in content
        assert f'id="{modal_id}"' in content
        assert f'id="{modal_id}-button"' in content
        assert f"#{modal_id}-button" in response.headers["HX-Trigger-After-Settle"]
        assert f'id="id_demande_montant_{dossier_sans_pieces.pk}"' in content

    def test_invalid_post_renders_form_without_toggling_the_open_modal(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])
        response = client.post(
            url,
            data={"finance_cout_total": "100000", "demande_montant": "50000"},
            headers=HTMX_HEADERS,
        )

        assert response.status_code == 200
        assert response.context["form"].errors["demande_dispositif_sollicite"]
        assert "<dialog" not in response.content.decode()
        assert "HX-Trigger-After-Settle" not in response.headers

    def test_valid_post_redirects_to_current_url_without_fragment(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])
        response = client.post(
            url,
            data={
                "demande_dispositif_sollicite": [Dotation.DETR],
                "finance_cout_total": "100000",
                "demande_montant": "50000",
            },
            headers={
                **HTMX_HEADERS,
                "HX-Current-URL": "http://testserver/projets/liste/a-completer?page=2#content",
            },
        )

        assert response.status_code == 200
        assert (
            response.headers["HX-Redirect"]
            == "http://testserver/projets/liste/a-completer?page=2"
        )

    def test_view_not_accessible_without_htmx(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])
        response = client.get(url)

        assert response.status_code == 400

    def test_view_not_accessible_for_dossier_not_sans_pieces(self, user_with_perimetre):
        perimetre = user_with_perimetre.perimetre
        dossier = DossierFactory(
            demande_renouvellement="NOUVELLE DEMANDE",
            perimetre=perimetre,
        )
        ProjetFactory(dossier_ds=dossier)

        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier.pk])
        response = client.get(url, headers=HTMX_HEADERS)

        assert response.status_code == 404

    def test_view_not_accessible_outside_perimeter(self, user_with_perimetre):
        other_perimetre = PerimetreArrondissementFactory()
        dossier = DossierFactory(
            demande_renouvellement="REPORT SANS PIECES",
            perimetre=other_perimetre,
        )
        ProjetFactory(dossier_ds=dossier)

        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier.pk])
        response = client.get(url, headers=HTMX_HEADERS)

        assert response.status_code == 404

    def test_view_post_success_reloads_current_page(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])
        current_url = reverse("projet:a-completer-list")

        form_data = {
            "demande_dispositif_sollicite": [Dotation.DETR],
            "finance_cout_total": "100000.00",
            "demande_montant": "50000.00",
        }

        with patch(
            "dn.sync.forms.EnveloppeProjetService.create_or_update_enveloppe_projet_from_projet"
        ):
            response = client.post(
                url,
                data=form_data,
                headers={**HTMX_HEADERS, "HX-Current-URL": current_url},
            )

        assert response.status_code == 200
        assert response.headers["HX-Redirect"] == current_url

    def test_view_post_success_updates_dossier(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])

        form_data = {
            "demande_dispositif_sollicite": [Dotation.DETR],
            "finance_cout_total": "150000.00",
            "demande_montant": "75000.00",
        }

        with patch(
            "dn.sync.forms.EnveloppeProjetService.create_or_update_enveloppe_projet_from_projet"
        ):
            client.post(url, data=form_data, headers=HTMX_HEADERS)

        dossier_sans_pieces.refresh_from_db()
        assert Dotation.DETR in dossier_sans_pieces.demande_dispositif_sollicite
        assert dossier_sans_pieces.finance_cout_total == Decimal("150000.00")
        assert dossier_sans_pieces.demande_montant == Decimal("75000.00")

    def test_view_post_invalid_data_returns_form_with_errors(
        self, user_with_perimetre, dossier_sans_pieces
    ):
        client = ClientWithLoggedUserFactory(user=user_with_perimetre)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])

        form_data = {
            "demande_dispositif_sollicite": [],
            "finance_cout_total": "",
            "demande_montant": "",
        }

        response = client.post(url, data=form_data, headers=HTMX_HEADERS)

        assert response.status_code == 200
        assert "form" in response.context
        form = response.context["form"]
        assert not form.is_valid()
        assert "demande_dispositif_sollicite" in form.errors
        assert "<dialog" not in response.content.decode()

    def test_view_not_accessible_for_anonymous_user(self, dossier_sans_pieces):
        from django.test import Client

        client = Client()
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])
        response = client.get(url, headers=HTMX_HEADERS)

        assert response.status_code == 302
        assert "/comptes/login" in response.url

    def test_view_accessible_for_staff_user_without_perimetre(
        self, dossier_sans_pieces
    ):
        staff_user = CollegueFactory(is_staff=True, perimetre=None)
        client = ClientWithLoggedUserFactory(user=staff_user)
        url = reverse("ds:dossier-sans-piece-update", args=[dossier_sans_pieces.pk])
        response = client.get(url, headers=HTMX_HEADERS)

        assert response.status_code == 200
