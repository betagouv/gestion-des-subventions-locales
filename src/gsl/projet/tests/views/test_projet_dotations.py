import html
import re
from unittest import mock

import pytest
from django.contrib.messages import get_messages
from django.shortcuts import reverse
from django.utils import timezone

from dn.sync.exceptions import DsServiceException
from dn.sync.models import Cofinancement, Dossier, Dotation
from dn.sync.services import DsService
from dn.sync.tests.factories import CategorieDetrFactory, CategorieDsilFactory
from gsl.core.tests.factories import ClientWithLoggedUserFactory, CollegueFactory
from gsl.historique.models import ProjetAction
from gsl.programmation.tests.factories import DetrEnveloppeFactory, DsilEnveloppeFactory
from gsl.projet.constants import ProjetStatus
from gsl.projet.models import EnveloppeProjet
from gsl.projet.tests.factories import (
    DetrProjetFactory,
    DsilProjetFactory,
    ProjetFactory,
)
from gsl.simulation.models import SimulationProjet
from gsl.simulation.tests.factories import SimulationProjetFactory

pytestmark = pytest.mark.django_db()


def test_dotations_tab_is_displayed_between_projet_and_notes_tabs():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    url = reverse("gsl_projet:get-projet-dotations", kwargs={"projet_id": projet.id})

    response = ClientWithLoggedUserFactory(user=user).get(url)

    assert response.status_code == 200
    content = response.content.decode()
    assert re.search(rf'href="{url}[^"]*"\s+aria-selected="true"', content)
    assert (
        content.index(">Projet</a>")
        < content.index(">Dotations</a>")
        < content.index(">Notes</a>")
    )


def test_dotations_tab_is_not_accessible_outside_perimetre():
    projet = ProjetFactory()
    url = reverse("gsl_projet:get-projet-dotations", kwargs={"projet_id": projet.id})

    response = ClientWithLoggedUserFactory(user=CollegueFactory()).get(url)

    assert response.status_code == 404


def test_dotations_tab_displays_financement_and_autres_dotations_sollicitees():
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__finance_cout_total=150_000,
        dossier_ds__demande_montant=100_000,
    )
    projet.dossier_ds.demande_cofinancements.add(
        Cofinancement.objects.create(label="Fonds vert"),
        Cofinancement.objects.create(label="Dotation politique de la ville (DPV)"),
    )
    url = reverse("gsl_projet:get-projet-dotations", kwargs={"projet_id": projet.id})

    response = ClientWithLoggedUserFactory(user=user).get(url)

    content = response.content.decode()
    assert "Coût total de l’opération : 150\xa0000\xa0€" in content
    assert "Montant total sollicité : 100\xa0000\xa0€" in content
    assert "<li>Fonds vert</li>" in content
    assert "<li>Dotation politique de la ville (DPV)</li>" in content


def test_dotations_tab_without_autres_dotations_sollicitees():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    url = reverse("gsl_projet:get-projet-dotations", kwargs={"projet_id": projet.id})

    response = ClientWithLoggedUserFactory(user=user).get(url)

    assert "<p>Aucune</p>" in response.content.decode()


def _get_dotations_tab_content(user, projet):
    url = reverse("gsl_projet:get-projet-dotations", kwargs={"projet_id": projet.id})
    response = ClientWithLoggedUserFactory(user=user).get(url)
    assert response.status_code == 200
    return response.content.decode()


def _get_dotations_tab_text(user, projet):
    content = _get_dotations_tab_content(user, projet)
    return " ".join(re.sub(r"<[^>]+>", " ", content).split())


def test_dotation_card_displays_financial_informations_of_a_programmed_dotation():
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__demande_montant=80_000,
        dossier_ds__demande_categorie_detr=CategorieDetrFactory(
            label="Améliorer les espaces scolaires"
        ),
    )
    DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        assiette=100_000,
        montant=50_000,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
    )

    text = _get_dotations_tab_text(user, projet)

    assert "DETR - 2026" in text
    assert "Catégorie d'opération : Améliorer les espaces scolaires" in text
    assert "Assiette subventionnable : 100 000 €" in text
    assert "Taux de subvention sollicité : 80" in text
    assert "Montant retenu : 50 000 €" in text
    assert "Taux retenu : 50" in text


def test_dotation_card_displays_ej_of_an_accepted_dotation():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    DetrProjetFactory(projet=projet, status=ProjetStatus.ACCEPTED, ej="2105003612")

    text = _get_dotations_tab_text(user, projet)

    assert "N° engagement juridique (EJ) : 2105003612" in text


@pytest.mark.parametrize(
    "status", (ProjetStatus.PROCESSING, ProjetStatus.REFUSED, ProjetStatus.DISMISSED)
)
def test_dotation_card_hides_ej_of_a_non_accepted_dotation(status):
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    DetrProjetFactory(projet=projet, status=status, ej="2105003612")

    text = _get_dotations_tab_text(user, projet)

    assert "Engagement juridique" not in text


def test_dotation_card_hides_retained_amounts_of_a_dotation_in_processing():
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__demande_categorie_dsil=CategorieDsilFactory(label="Rénovation"),
    )
    DsilProjetFactory(
        projet=projet,
        status=ProjetStatus.PROCESSING,
        enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre, annee=2027),
    )

    text = _get_dotations_tab_text(user, projet)

    assert "DSIL - 2027" in text
    assert "Catégorie d'opération : Rénovation" in text
    assert "Montant retenu" not in text
    assert "Taux retenu" not in text


def _dotation_card_form_url(enveloppe_projet):
    return reverse(
        "fragment:gsl_projet:dotation_card_form", kwargs={"pk": enveloppe_projet.pk}
    )


@pytest.mark.parametrize(
    "status,avis,expected",
    (
        (ProjetStatus.REFUSED, False, "Avis de la commission Non"),
        (ProjetStatus.ACCEPTED, True, "Avis de la commission Oui"),
        (ProjetStatus.DISMISSED, None, "Avis de la commission En cours"),
    ),
)
def test_programmed_dotation_card_displays_detr_avis_commission_read_only(
    status, avis, expected
):
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre, dossier_ds__demande_montant=100_000
    )
    DetrProjetFactory(projet=projet, status=status, detr_avis_commission=avis)

    content = _get_dotations_tab_content(user, projet)

    assert expected in " ".join(re.sub(r"<[^>]+>", " ", content).split())
    assert 'name="detr_avis_commission"' not in content


def _get_dotation_card_fragment(user, enveloppe_projet, edit=False):
    url = _dotation_card_form_url(enveloppe_projet)
    if edit:
        url += "?edit"
    return ClientWithLoggedUserFactory(user=user).get(
        url, headers={"HX-Request": "true"}
    )


def _processing_detr_enveloppe_projet(user, **kwargs):
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__demande_montant=100_000,
        dossier_ds__finance_cout_total=400_000,
    )
    return DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.PROCESSING,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        **kwargs,
    )


def test_processing_detr_dotation_card_is_read_only_with_a_modify_button():
    user = CollegueFactory()
    enveloppe_projet = _processing_detr_enveloppe_projet(
        user, assiette=200_000, detr_avis_commission=True
    )

    content = _get_dotations_tab_content(user, enveloppe_projet.projet)
    text = _get_dotations_tab_text(user, enveloppe_projet.projet)

    assert "Avis de la commission Oui" in text
    assert "Assiette subventionnable : 200 000 €" in text
    assert "Taux de subvention sollicité : 50,00 %" in text
    assert f'hx-get="{_dotation_card_form_url(enveloppe_projet)}?edit"' in content
    assert re.search(r">\s*Modifier\s*</button>", content)
    assert 'name="assiette"' not in content
    assert 'name="detr_avis_commission"' not in content
    assert "Enregistrer" not in content
    # The card already displays the dotation title: the fragment does not repeat it.
    assert len(re.findall(r"<h3[^>]*>\s*DETR - 2026\s*</h3>", content)) == 1


def test_modify_button_opens_the_dotation_card_form():
    user = CollegueFactory()
    enveloppe_projet = _processing_detr_enveloppe_projet(user)

    response = _get_dotation_card_fragment(user, enveloppe_projet, edit=True)

    assert response.status_code == 200
    content = response.content.decode()
    assert f'hx-post="{_dotation_card_form_url(enveloppe_projet)}"' in content
    assert 'name="detr_avis_commission"' in content
    assert 'name="assiette"' in content
    assert "autofocus" in content
    assert "Assiette subventionnable" in content
    assert (
        "Cette valeur est identique sur toutes les simulations de cette dotation."
        in content
    )
    assert re.search(r">\s*Enregistrer\s*</button>", content)
    assert f'hx-get="{_dotation_card_form_url(enveloppe_projet)}"' in content
    assert re.search(r">\s*Annuler\s*</button>", content)
    assert "Modifier" not in content


def test_cancel_button_brings_the_dotation_card_back_to_read_only():
    user = CollegueFactory()
    enveloppe_projet = _processing_detr_enveloppe_projet(user)

    response = _get_dotation_card_fragment(user, enveloppe_projet)

    assert response.status_code == 200
    content = response.content.decode()
    assert 'name="assiette"' not in content
    assert re.search(r">\s*Modifier\s*</button>", content)


@pytest.mark.parametrize("demande_montant", (99_999, None))
def test_processing_detr_dotation_card_has_no_avis_below_min_demande_montant(
    demande_montant,
):
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__demande_montant=demande_montant,
    )
    enveloppe_projet = DetrProjetFactory(projet=projet, status=ProjetStatus.PROCESSING)

    assert "Avis de la commission" not in _get_dotations_tab_content(user, projet)
    content = _get_dotation_card_fragment(
        user, enveloppe_projet, edit=True
    ).content.decode()
    assert 'name="assiette"' in content
    assert 'name="detr_avis_commission"' not in content
    assert "Avis de la commission" not in content


@pytest.mark.parametrize("status", (ProjetStatus.ACCEPTED, ProjetStatus.REFUSED))
def test_programmed_detr_dotation_card_has_no_avis_below_min_demande_montant(status):
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre, dossier_ds__demande_montant=99_999
    )
    DetrProjetFactory(projet=projet, status=status)

    assert "Avis de la commission" not in _get_dotations_tab_content(user, projet)


@pytest.mark.parametrize("status", (ProjetStatus.PROCESSING, ProjetStatus.ACCEPTED))
def test_dsil_dotation_card_has_no_avis_commission(status):
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre, dossier_ds__demande_montant=100_000
    )
    DsilProjetFactory(projet=projet, status=status)

    content = _get_dotations_tab_content(user, projet)

    assert "Avis de la commission" not in content
    assert 'name="detr_avis_commission"' not in content


@pytest.mark.parametrize(
    "status", (ProjetStatus.ACCEPTED, ProjetStatus.REFUSED, ProjetStatus.DISMISSED)
)
def test_programmed_dotation_card_is_read_only_with_a_modify_button(status):
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DsilProjetFactory(projet=projet, status=status)

    content = _get_dotations_tab_content(user, projet)
    text = _get_dotations_tab_text(user, projet)

    assert f'hx-get="{_dotation_card_form_url(enveloppe_projet)}?edit"' in content
    assert 'name="assiette"' not in content
    assert "Montant retenu" in text
    assert "Taux retenu" in text


def test_dotation_card_form_saves_assiette_and_detr_avis_commission():
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre, dossier_ds__demande_montant=100_000
    )
    enveloppe_projet = DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.PROCESSING,
        assiette=10_000,
        detr_avis_commission=None,
    )
    url = _dotation_card_form_url(enveloppe_projet)

    response = ClientWithLoggedUserFactory(user=user).post(
        url,
        {
            "annee": enveloppe_projet.enveloppe.annee,
            "assiette": "50 000 €",
            "detr_avis_commission": "False",
        },
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.assiette == 50_000
    assert enveloppe_projet.detr_avis_commission is False
    content = response.content.decode()
    text = " ".join(re.sub(r"<[^>]+>", " ", content).replace("\xa0", " ").split())
    assert "Modifications enregistrées" in text
    assert "Assiette subventionnable : 50 000 €" in text
    assert "Avis de la commission Non" in text
    assert 'name="assiette"' not in content
    assert f'hx-get="{url}?edit"' in content


def test_dotation_card_form_ignores_detr_avis_commission_for_dsil():
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre, dossier_ds__demande_montant=100_000
    )
    enveloppe_projet = DsilProjetFactory(
        projet=projet, status=ProjetStatus.PROCESSING, detr_avis_commission=None
    )

    ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {
            "annee": enveloppe_projet.enveloppe.annee,
            "assiette": "50000",
            "detr_avis_commission": "True",
        },
        headers={"HX-Request": "true"},
    )

    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.assiette == 50_000
    assert enveloppe_projet.detr_avis_commission is None


def test_dotation_card_form_requires_assiette():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DsilProjetFactory(
        projet=projet, status=ProjetStatus.PROCESSING, assiette=10_000
    )

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {"annee": enveloppe_projet.enveloppe.annee, "assiette": ""},
        headers={"HX-Request": "true"},
    )

    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.assiette == 10_000
    content = response.content.decode()
    assert "fr-input-group--error" in content
    assert "Modifications enregistrées" not in content
    assert 'name="assiette"' in content


@pytest.mark.parametrize(
    "status, accepted",
    (
        (ProjetStatus.ACCEPTED, True),
        (ProjetStatus.REFUSED, False),
        (ProjetStatus.DISMISSED, False),
    ),
)
def test_programmed_dotation_card_form_fields(status, accepted):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(user, status=status)

    content = _get_dotation_card_fragment(
        user, enveloppe_projet, edit=True
    ).content.decode()

    assert 'name="annee"' in content
    assert 'name="assiette"' in content
    assert 'name="detr_avis_commission"' in content
    assert ('name="montant"' in content) is accepted
    assert ('name="ej"' in content) is accepted


NOTIFIED_WARNING = "Cette dotation a déjà été notifiée"


@pytest.mark.parametrize(
    "status, notified, warned",
    (
        (ProjetStatus.ACCEPTED, True, True),
        (ProjetStatus.ACCEPTED, False, False),
        (ProjetStatus.REFUSED, True, False),
    ),
)
def test_dotation_card_form_warns_about_a_notified_acceptance(status, notified, warned):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user, status=status, notified_at=timezone.now() if notified else None
    )

    content = _get_dotation_card_fragment(
        user, enveloppe_projet, edit=True
    ).content.decode()

    assert (NOTIFIED_WARNING in content) is warned


@pytest.mark.parametrize("notified", (False, True))
@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_accepted_dotation_card_form_updates_montant_simulations_and_dn(
    mock_update_ds, notified
):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user,
        status=ProjetStatus.ACCEPTED,
        assiette=100_000,
        montant=20_000,
        detr_avis_commission=True,
        notified_at=timezone.now() if notified else None,
    )
    simulation_projet = SimulationProjetFactory(
        enveloppe_projet=enveloppe_projet,
        status=SimulationProjet.STATUS_ACCEPTED,
        montant=20_000,
    )

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {
            "annee": 2026,
            "assiette": "80 000 €",
            "montant": "40 000 €",
            "detr_avis_commission": "True",
        },
        headers={"HX-Request": "true"},
    )

    assert "Modifications enregistrées" in response.content.decode()
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.status == ProjetStatus.ACCEPTED
    assert enveloppe_projet.assiette == 80_000
    assert enveloppe_projet.montant == 40_000
    assert enveloppe_projet.is_notified == notified
    simulation_projet.refresh_from_db()
    assert simulation_projet.montant == 40_000
    mock_update_ds.assert_called_once_with(
        dossier=enveloppe_projet.projet.dossier_ds,
        user=user,
        dotations_to_be_checked=[Dotation.DETR],
        annotations_dotation_to_update=Dotation.DETR,
        assiette=80_000.0,
        montant=40_000.0,
        taux=50.0,
        ej="",
    )
    assert set(
        ProjetAction.objects.filter(
            projet=enveloppe_projet.projet, actor=user
        ).values_list("action_type", "euro_field_value")
    ) == {
        (ProjetAction.TYPE_ASSIETTE_MODIFIED, 80_000),
        (ProjetAction.TYPE_MONTANT_MODIFIED, 40_000),
    }


@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_accepted_dotation_card_form_without_montant_nor_assiette_change_skips_dn(
    mock_update_ds,
):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user,
        status=ProjetStatus.ACCEPTED,
        assiette=100_000,
        montant=20_000,
        detr_avis_commission=None,
    )

    ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {
            "annee": 2026,
            "assiette": "100000",
            "montant": "20000",
            "detr_avis_commission": "True",
        },
        headers={"HX-Request": "true"},
    )

    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.detr_avis_commission is True
    mock_update_ds.assert_not_called()


@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_accepted_dotation_card_form_sends_the_ej_with_the_other_annotations_to_dn(
    mock_update_ds,
):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user, status=ProjetStatus.ACCEPTED, assiette=100_000, montant=20_000
    )

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {**_unchanged_accepted_detr_data(), "ej": "2105003612"},
        headers={"HX-Request": "true"},
    )

    text = " ".join(re.sub(r"<[^>]+>", " ", response.content.decode()).split())
    assert "N° engagement juridique (EJ) : 2105003612" in text
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.ej == "2105003612"
    mock_update_ds.assert_called_once_with(
        dossier=enveloppe_projet.projet.dossier_ds,
        user=user,
        dotations_to_be_checked=[Dotation.DETR],
        annotations_dotation_to_update=Dotation.DETR,
        assiette=100_000.0,
        montant=20_000.0,
        taux=20.0,
        ej="2105003612",
    )


@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_accepted_dotation_card_form_without_ej_change_skips_dn(
    mock_update_ds,
):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user,
        status=ProjetStatus.ACCEPTED,
        assiette=100_000,
        montant=20_000,
        ej="2105003612",
    )

    ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {**_unchanged_accepted_detr_data(), "ej": "2105003612"},
        headers={"HX-Request": "true"},
    )

    mock_update_ds.assert_not_called()


@mock.patch.object(
    DsService,
    "update_ds_annotations_for_one_dotation",
    side_effect=DsServiceException("DN indisponible"),
)
def test_accepted_dotation_card_form_ej_is_rolled_back_when_dn_fails(_mock):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user, status=ProjetStatus.ACCEPTED, assiette=100_000, montant=20_000
    )

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {**_unchanged_accepted_detr_data(), "ej": "2105003612"},
        headers={"HX-Request": "true"},
    )

    content = response.content.decode()
    assert "DN indisponible" in content
    assert 'name="ej"' in content
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.ej == ""


@pytest.mark.parametrize("ej", ("210500361", "21050036123", "21O5003612"))
@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_accepted_dotation_card_form_refuses_an_ej_not_of_10_digits(mock_update_ds, ej):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user, status=ProjetStatus.ACCEPTED, assiette=100_000, montant=20_000
    )

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {**_unchanged_accepted_detr_data(), "ej": ej},
        headers={"HX-Request": "true"},
    )

    assert "Le numéro d'engagement juridique doit comporter 10 chiffres." in (
        html.unescape(response.content.decode())
    )
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.ej == ""
    mock_update_ds.assert_not_called()


def _unchanged_accepted_detr_data():
    """The form data of an accepted `_programmed_detr` left as is."""
    return {
        "annee": 2026,
        "assiette": "100000",
        "montant": "20000",
        "detr_avis_commission": "",
    }


@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_accepted_dotation_card_form_refuses_a_montant_above_the_assiette(
    mock_update_ds,
):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user, status=ProjetStatus.ACCEPTED, assiette=100_000, montant=20_000
    )

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {"annee": 2026, "assiette": "30000", "montant": "40000"},
        headers={"HX-Request": "true"},
    )

    assert "Le montant retenu ne peut pas être supérieur" in html.unescape(
        response.content.decode()
    )
    enveloppe_projet.refresh_from_db()
    assert (enveloppe_projet.assiette, enveloppe_projet.montant) == (100_000, 20_000)
    mock_update_ds.assert_not_called()


@mock.patch.object(
    DsService,
    "update_ds_annotations_for_one_dotation",
    side_effect=DsServiceException("DN indisponible"),
)
def test_accepted_dotation_card_form_is_rolled_back_when_dn_fails(_mock_update_ds):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user, status=ProjetStatus.ACCEPTED, assiette=100_000, montant=20_000
    )
    simulation_projet = SimulationProjetFactory(
        enveloppe_projet=enveloppe_projet,
        status=SimulationProjet.STATUS_ACCEPTED,
        montant=20_000,
    )

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {"annee": 2027, "assiette": "80000", "montant": "40000"},
        headers={"HX-Request": "true"},
    )

    assert "HX-Refresh" not in response.headers
    content = response.content.decode()
    assert "DN indisponible" in content
    assert 'name="montant"' in content
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.enveloppe.annee == 2026
    assert (enveloppe_projet.assiette, enveloppe_projet.montant) == (100_000, 20_000)
    simulation_projet.refresh_from_db()
    assert simulation_projet.montant == 20_000
    assert not ProjetAction.objects.filter(projet=enveloppe_projet.projet).exists()


@pytest.mark.parametrize("status", ProjetStatus.NEGATIVE)
@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_negative_dotation_card_form_saves_assiette_and_avis_without_dn(
    mock_update_ds, status
):
    user = CollegueFactory()
    enveloppe_projet = _programmed_detr(
        user,
        status=status,
        assiette=100_000,
        detr_avis_commission=None,
        notified_at=timezone.now(),
        ej="",
    )

    ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {
            "annee": 2026,
            "assiette": "80000",
            "montant": "40000",
            "detr_avis_commission": "False",
            "ej": "2105003612",
        },
        headers={"HX-Request": "true"},
    )

    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.status == status
    assert enveloppe_projet.assiette == 80_000
    assert enveloppe_projet.montant is None
    assert enveloppe_projet.ej == ""
    assert enveloppe_projet.detr_avis_commission is False
    assert enveloppe_projet.is_notified
    mock_update_ds.assert_not_called()


def _programmed_detr(user, **kwargs):
    """A DETR on 2026, above the threshold of the commission avis."""
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__demande_montant=100_000,
        dossier_ds__finance_cout_total=400_000,
    )
    return DetrProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        **kwargs,
    )


def test_dotation_card_fragment_cannot_be_fetched_outside_perimetre():
    projet = ProjetFactory()
    enveloppe_projet = DsilProjetFactory(projet=projet)

    response = _get_dotation_card_fragment(CollegueFactory(), enveloppe_projet)

    assert response.status_code == 404


def _delete_url(enveloppe_projet):
    return reverse(
        "gsl_projet:enveloppe-projet-delete", kwargs={"pk": enveloppe_projet.pk}
    )


def _projet_with_detr_and_dsil(user, detr_status=ProjetStatus.PROCESSING):
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    detr = DetrProjetFactory(projet=projet, status=detr_status)
    dsil = DsilProjetFactory(projet=projet, status=ProjetStatus.PROCESSING)
    return projet, detr, dsil


def test_dotation_card_displays_delete_action_with_its_confirmation_modal():
    user = CollegueFactory()
    projet, detr, _ = _projet_with_detr_and_dsil(user)

    content = _get_dotations_tab_content(user, projet)

    assert _delete_url(detr) in content
    assert f'aria-controls="delete-enveloppe-projet-modal-{detr.pk}"' in content
    assert f'id="delete-enveloppe-projet-modal-{detr.pk}"' in content
    assert f'form="delete-enveloppe-projet-form-{detr.pk}"' in content


def test_dotation_card_hides_delete_action_of_the_only_enveloppe_projet():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DetrProjetFactory(projet=projet, status=ProjetStatus.PROCESSING)

    content = _get_dotations_tab_content(user, projet)

    assert _delete_url(enveloppe_projet) not in content


@pytest.mark.parametrize(
    "status", (ProjetStatus.ACCEPTED, ProjetStatus.REFUSED, ProjetStatus.DISMISSED)
)
def test_dotation_card_hides_delete_action_of_a_programmed_enveloppe_projet(status):
    user = CollegueFactory()
    projet, detr, dsil = _projet_with_detr_and_dsil(user, detr_status=status)

    content = _get_dotations_tab_content(user, projet)

    assert _delete_url(detr) not in content
    assert _delete_url(dsil) in content


def test_delete_enveloppe_projet():
    user = CollegueFactory()
    projet, detr, dsil = _projet_with_detr_and_dsil(user)

    response = ClientWithLoggedUserFactory(user=user).post(_delete_url(detr))

    assert response.status_code == 302
    assert response.url == reverse(
        "gsl_projet:get-projet-dotations", kwargs={"projet_id": projet.id}
    )
    assert list(EnveloppeProjet.all_objects.filter(projet=projet)) == [dsil]
    projet.refresh_from_db()
    assert projet.dotations_updated_in_app is True
    action = ProjetAction.objects.get(projet=projet)
    assert action.action_type == ProjetAction.TYPE_DOTATION_REMOVED
    assert action.dotation == Dotation.DETR
    assert action.actor == user
    assert action.source == ProjetAction.SOURCE_TURGOT
    messages = [str(m) for m in get_messages(response.wsgi_request)]
    assert messages == [
        f"La dotation DETR - {detr.enveloppe.annee} a bien été supprimée."
    ]


def test_cannot_delete_the_only_enveloppe_projet():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DetrProjetFactory(projet=projet, status=ProjetStatus.PROCESSING)

    response = ClientWithLoggedUserFactory(user=user).post(
        _delete_url(enveloppe_projet)
    )

    assert response.status_code == 302
    assert EnveloppeProjet.objects.filter(pk=enveloppe_projet.pk).exists()
    assert not ProjetAction.objects.filter(projet=projet).exists()
    messages = [str(m) for m in get_messages(response.wsgi_request)]
    assert len(messages) == 1


@pytest.mark.parametrize(
    "status", (ProjetStatus.ACCEPTED, ProjetStatus.REFUSED, ProjetStatus.DISMISSED)
)
def test_cannot_delete_a_programmed_enveloppe_projet(status):
    user = CollegueFactory()
    projet, detr, _ = _projet_with_detr_and_dsil(user, detr_status=status)

    ClientWithLoggedUserFactory(user=user).post(_delete_url(detr))

    assert EnveloppeProjet.objects.filter(pk=detr.pk).exists()


def test_cannot_delete_an_enveloppe_projet_outside_perimetre():
    projet, detr, _ = _projet_with_detr_and_dsil(CollegueFactory())

    response = ClientWithLoggedUserFactory(user=CollegueFactory()).post(
        _delete_url(detr)
    )

    assert response.status_code == 404
    assert EnveloppeProjet.objects.filter(pk=detr.pk).exists()


def test_delete_enveloppe_projet_get_is_not_allowed():
    user = CollegueFactory()
    _, detr, _ = _projet_with_detr_and_dsil(user)

    response = ClientWithLoggedUserFactory(user=user).get(_delete_url(detr))

    assert response.status_code == 405


# -- Repasser en traitement --


def _revert_url(enveloppe_projet):
    return reverse(
        "gsl_projet:enveloppe-projet-revert-to-processing",
        kwargs={"pk": enveloppe_projet.pk},
    )


def _projet_programmed_on_2026(user, notified=False):
    """Notified: the dossier is treated on DN."""
    notified_at = timezone.now() if notified else None
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__ds_state=(
            Dossier.State.ACCEPTE if notified else Dossier.State.EN_INSTRUCTION
        ),
    )
    detr = DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        notified_at=notified_at,
    )
    dsil = DsilProjetFactory(
        projet=projet,
        status=ProjetStatus.REFUSED,
        enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        notified_at=notified_at,
    )
    return projet, detr, dsil


@pytest.mark.parametrize(
    "status", (ProjetStatus.ACCEPTED, ProjetStatus.REFUSED, ProjetStatus.DISMISSED)
)
def test_programmed_dotation_card_displays_revert_to_processing_action(status):
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DetrProjetFactory(projet=projet, status=status)

    content = _get_dotations_tab_content(user, projet)

    assert _revert_url(enveloppe_projet) in content
    modal_id = f"revert-enveloppe-projet-modal-{enveloppe_projet.pk}"
    assert f'aria-controls="{modal_id}"' in content
    assert f'id="{modal_id}"' in content
    assert f'form="revert-enveloppe-projet-form-{enveloppe_projet.pk}"' in content
    assert (
        "Cette dotation repassera en traitement dans toutes les simulations, et le "
        "projet sera retiré de la programmation." in content
    )
    assert "repassera aussi en instruction" not in content


def test_revert_modal_of_a_treated_dossier_warns_about_dn():
    user = CollegueFactory()
    projet, _, _ = _projet_programmed_on_2026(user, notified=True)

    text = _get_dotations_tab_text(user, projet)

    assert (
        "Cette dotation repassera en traitement dans toutes les simulations, et le "
        "projet sera retiré de la programmation. Le dossier repassera aussi en "
        "instruction sur Démarche Numérique : le demandeur en sera prévenu via la "
        "messagerie. Les autres dotations gardent leur statut et leur notification."
        in text
    )


def test_processing_dotation_card_has_no_revert_to_processing_action():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DetrProjetFactory(projet=projet, status=ProjetStatus.PROCESSING)

    assert _revert_url(enveloppe_projet) not in _get_dotations_tab_content(user, projet)


def test_dotation_card_of_a_closed_campagne_has_no_revert_to_processing_action():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    closed = DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2025),
    )
    current = DsilProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre, annee=2026),
    )

    content = _get_dotations_tab_content(user, projet)

    assert _revert_url(closed) not in content
    assert _revert_url(current) in content


@mock.patch.object(DsService, "repasser_en_instruction")
@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_revert_a_not_notified_dotation_to_processing(
    mock_update_ds, mock_repasser_en_instruction
):
    user = CollegueFactory()
    projet, detr, dsil = _projet_programmed_on_2026(user)

    response = ClientWithLoggedUserFactory(user=user).post(_revert_url(detr))

    assert response.status_code == 302
    assert response.url == reverse(
        "gsl_projet:get-projet-dotations", kwargs={"projet_id": projet.id}
    )
    courants = EnveloppeProjet.objects.filter(projet=projet)
    assert courants.get(enveloppe=detr.enveloppe).status == ProjetStatus.PROCESSING
    assert courants.get(enveloppe=dsil.enveloppe).status == ProjetStatus.REFUSED
    mock_update_ds.assert_called_once()
    mock_repasser_en_instruction.assert_not_called()
    assert ProjetAction.objects.filter(
        projet=projet,
        action_type=ProjetAction.TYPE_STATUS_CHANGE,
        status=ProjetStatus.PROCESSING,
        actor=user,
        dotation=Dotation.DETR,
    ).exists()
    assert [m.message for m in get_messages(response.wsgi_request)] == [
        "La dotation DETR - 2026 est repassée en traitement."
    ]


@mock.patch.object(DsService, "repasser_en_instruction")
@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_revert_a_dotation_of_a_treated_dossier_back_to_dn_instruction(
    _mock_update_ds, mock_repasser_en_instruction
):
    user = CollegueFactory()
    projet, detr, dsil = _projet_programmed_on_2026(user, notified=True)

    response = ClientWithLoggedUserFactory(user=user).post(_revert_url(detr))

    courants = EnveloppeProjet.objects.filter(projet=projet)
    assert courants.get(enveloppe=detr.enveloppe).status == ProjetStatus.PROCESSING
    dsil.refresh_from_db()
    assert dsil.is_courant
    assert dsil.status == ProjetStatus.REFUSED
    assert dsil.is_notified
    mock_repasser_en_instruction.assert_called_once_with(
        projet.dossier_ds, user, enveloppe_projet=courants.get(enveloppe=detr.enveloppe)
    )
    assert [m.message for m in get_messages(response.wsgi_request)] == [
        "La dotation DETR - 2026 est repassée en traitement et le dossier est "
        "repassé en instruction sur Démarche Numérique."
    ]


@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
@mock.patch.object(
    DsService,
    "repasser_en_instruction",
    side_effect=DsServiceException("DN indisponible"),
)
def test_revert_to_processing_is_rolled_back_when_dn_fails(
    _mock_repasser, _mock_update
):
    user = CollegueFactory()
    projet, detr, dsil = _projet_programmed_on_2026(user, notified=True)

    response = ClientWithLoggedUserFactory(user=user).post(_revert_url(detr))

    assert response.status_code == 302
    courants = EnveloppeProjet.objects.filter(projet=projet)
    assert set(courants) == {detr, dsil}
    assert courants.get(pk=detr.pk).status == ProjetStatus.ACCEPTED
    projet.refresh_from_db()
    assert projet.all_dotations_are_notified
    assert [m.message for m in get_messages(response.wsgi_request)] == [
        "DN indisponible"
    ]


@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_cannot_revert_a_processing_dotation(mock_update_ds):
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DetrProjetFactory(projet=projet, status=ProjetStatus.PROCESSING)

    response = ClientWithLoggedUserFactory(user=user).post(
        _revert_url(enveloppe_projet)
    )

    assert response.status_code == 302
    assert list(EnveloppeProjet.all_objects.filter(projet=projet)) == [enveloppe_projet]
    mock_update_ds.assert_not_called()
    assert len(list(get_messages(response.wsgi_request))) == 1


@mock.patch.object(DsService, "update_ds_annotations_for_one_dotation")
def test_cannot_revert_a_dotation_of_a_closed_campagne(mock_update_ds):
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    closed = DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2025),
    )
    DsilProjetFactory(
        projet=projet,
        status=ProjetStatus.PROCESSING,
        enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre, annee=2026),
    )

    ClientWithLoggedUserFactory(user=user).post(_revert_url(closed))

    closed.refresh_from_db()
    assert closed.is_courant
    assert closed.status == ProjetStatus.ACCEPTED
    mock_update_ds.assert_not_called()


def test_cannot_revert_a_dotation_outside_perimetre():
    projet = ProjetFactory()
    enveloppe_projet = DetrProjetFactory(projet=projet, status=ProjetStatus.ACCEPTED)

    response = ClientWithLoggedUserFactory(user=CollegueFactory()).post(
        _revert_url(enveloppe_projet)
    )

    assert response.status_code == 404


def test_revert_to_processing_get_is_not_allowed():
    user = CollegueFactory()
    _, detr, _ = _projet_programmed_on_2026(user)

    response = ClientWithLoggedUserFactory(user=user).get(_revert_url(detr))

    assert response.status_code == 405


# -- Reporter --


def _report_url(enveloppe_projet):
    return reverse(
        "gsl_projet:enveloppe-projet-report", kwargs={"pk": enveloppe_projet.pk}
    )


def _report_modal_text(user, projet):
    """The text of the report modal only: the revert modal of the same dotation
    also mentions Démarche Numérique."""
    text = html.unescape(_get_dotations_tab_text(user, projet))
    return text.split("Reporter sur la campagne suivante", 1)[1].split("Annuler")[0]


def _projet_refused_and_notified_on_2026(user, ds_state=Dossier.State.REFUSE):
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__ds_state=ds_state,
    )
    detr = DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.REFUSED,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        notified_at=timezone.now(),
        assiette=80_000,
        detr_avis_commission=False,
    )
    return projet, detr


def test_refused_and_notified_dotation_card_displays_report_action():
    user = CollegueFactory()
    projet, detr = _projet_refused_and_notified_on_2026(user)

    content = _get_dotations_tab_content(user, projet)
    text = _report_modal_text(user, projet)

    assert _report_url(detr) in content
    modal_id = f"report-enveloppe-projet-modal-{detr.pk}"
    assert f'aria-controls="{modal_id}"' in content
    assert f'id="{modal_id}"' in content
    assert f'form="report-enveloppe-projet-form-{detr.pk}"' in content
    assert re.search(r">\s*Reporter en 2027\s*</button>", content)
    assert (
        "Une nouvelle dotation DETR sera créée sur la campagne 2027, en traitement, "
        "avec la même assiette (sans l'avis de la commission). Le projet sera ajouté "
        "aux simulations de cette campagne. La dotation de la campagne 2026 reste "
        "inchangée." in text
    )
    assert "Le dossier repassera aussi en instruction" in text


def test_report_modal_does_not_mention_dn_when_the_dossier_is_in_instruction():
    user = CollegueFactory()
    projet, _ = _projet_refused_and_notified_on_2026(
        user, ds_state=Dossier.State.EN_INSTRUCTION
    )

    assert "repassera aussi en instruction" not in _report_modal_text(user, projet)


@pytest.mark.parametrize(
    "status, notified",
    (
        (ProjetStatus.ACCEPTED, True),
        (ProjetStatus.REFUSED, False),
        (ProjetStatus.PROCESSING, False),
    ),
)
def test_dotation_card_has_no_report_action(status, notified):
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DetrProjetFactory(
        projet=projet,
        status=status,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        notified_at=timezone.now() if notified else None,
    )

    assert _report_url(enveloppe_projet) not in _get_dotations_tab_content(user, projet)


def test_dotation_cards_are_sorted_by_most_recent_campagne_first():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    DsilProjetFactory(
        projet=projet,
        enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre, annee=2026),
    )
    DetrProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
    )
    DetrProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2027),
    )

    text = _get_dotations_tab_text(user, projet)

    positions = [text.index(t) for t in ("DETR - 2027", "DETR - 2026", "DSIL - 2026")]
    assert positions == sorted(positions)


@mock.patch.object(DsService, "repasser_en_instruction")
def test_report_a_dotation_on_the_next_campagne(mock_repasser_en_instruction):
    user = CollegueFactory()
    projet, detr = _projet_refused_and_notified_on_2026(user)

    response = ClientWithLoggedUserFactory(user=user).post(_report_url(detr))

    assert response.status_code == 302
    assert response.url == reverse(
        "gsl_projet:get-projet-dotations", kwargs={"projet_id": projet.id}
    )
    nouveau = EnveloppeProjet.objects.get(projet=projet, enveloppe__annee=2027)
    assert nouveau.dotation == Dotation.DETR
    assert nouveau.status == ProjetStatus.PROCESSING
    assert nouveau.assiette == 80_000
    assert nouveau.detr_avis_commission is None
    detr.refresh_from_db()
    assert detr.status == ProjetStatus.REFUSED
    assert ProjetAction.objects.filter(
        projet=projet, action_type=ProjetAction.TYPE_REPORT, actor=user
    ).exists()
    mock_repasser_en_instruction.assert_called_once_with(
        projet.dossier_ds, user, enveloppe_projet=nouveau
    )
    assert [m.message for m in get_messages(response.wsgi_request)] == [
        "La dotation DETR est reportée sur la campagne 2027."
    ]


@mock.patch.object(
    DsService,
    "repasser_en_instruction",
    side_effect=DsServiceException("DN indisponible"),
)
def test_report_is_rolled_back_when_dn_fails(_mock_repasser):
    user = CollegueFactory()
    projet, detr = _projet_refused_and_notified_on_2026(user)

    response = ClientWithLoggedUserFactory(user=user).post(_report_url(detr))

    assert list(EnveloppeProjet.all_objects.filter(projet=projet)) == [detr]
    assert not ProjetAction.objects.filter(
        projet=projet, action_type=ProjetAction.TYPE_REPORT
    ).exists()
    projet.refresh_from_db()
    assert projet.all_dotations_are_notified
    assert [m.message for m in get_messages(response.wsgi_request)] == [
        "DN indisponible"
    ]


@mock.patch.object(DsService, "repasser_en_instruction")
def test_cannot_report_an_accepted_dotation(mock_repasser_en_instruction):
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    enveloppe_projet = DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        notified_at=timezone.now(),
    )

    response = ClientWithLoggedUserFactory(user=user).post(
        _report_url(enveloppe_projet)
    )

    assert response.status_code == 302
    assert list(EnveloppeProjet.all_objects.filter(projet=projet)) == [enveloppe_projet]
    mock_repasser_en_instruction.assert_not_called()
    assert len(list(get_messages(response.wsgi_request))) == 1


def test_cannot_report_a_dotation_outside_perimetre():
    projet, detr = _projet_refused_and_notified_on_2026(CollegueFactory())

    response = ClientWithLoggedUserFactory(user=CollegueFactory()).post(
        _report_url(detr)
    )

    assert response.status_code == 404


def test_report_get_is_not_allowed():
    user = CollegueFactory()
    _, detr = _projet_refused_and_notified_on_2026(user)

    response = ClientWithLoggedUserFactory(user=user).get(_report_url(detr))

    assert response.status_code == 405


# -- Encart d'une campagne close --


def _card_classes(content, title):
    """The classes of the callout whose title is `title`."""
    return re.search(
        r'<div class="(fr-callout[^"]*)">\s*<h3[^>]*>\s*' + re.escape(title), content
    ).group(1)


def test_notified_dotation_of_a_closed_campagne_has_a_grey_card():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.REFUSED,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        notified_at=timezone.now(),
    )
    DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.PROCESSING,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2027),
    )

    content = _get_dotations_tab_content(user, projet)

    assert "fr-background-alt--grey" in _card_classes(content, "DETR - 2026")
    assert "fr-background-alt--blue-france" in _card_classes(content, "DETR - 2027")


@pytest.mark.parametrize(
    "notified, background",
    ((False, "fr-background-alt--blue-france"), (True, "fr-background-alt--grey")),
)
def test_dotation_card_is_grey_once_notified(notified, background):
    """Even on the most recent campagne."""
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    DetrProjetFactory(
        projet=projet,
        status=ProjetStatus.REFUSED,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=2026),
        notified_at=timezone.now() if notified else None,
    )

    content = _get_dotations_tab_content(user, projet)

    assert background in _card_classes(content, "DETR - 2026")


# -- Année de traitement --


def _radio_input(content, annee):
    return re.search(rf'<input[^>]*name="annee"[^>]*value="{annee}"[^>]*>', content)


def _detr_on(user, annee, **kwargs):
    projet = kwargs.pop("projet", None) or ProjetFactory(
        dossier_ds__perimetre=user.perimetre
    )
    return DetrProjetFactory(
        projet=projet,
        enveloppe=DetrEnveloppeFactory(perimetre=user.perimetre, annee=annee),
        **kwargs,
    )


@pytest.mark.parametrize(
    "annee, choix",
    ((2025, [2025, 2026]), (2026, [2025, 2026, 2027]), (2027, [2026, 2027])),
)
def test_dotation_card_form_offers_the_adjacent_open_campagnes(annee, choix):
    user = CollegueFactory()
    enveloppe_projet = _detr_on(user, annee, status=ProjetStatus.PROCESSING)

    content = _get_dotation_card_fragment(
        user, enveloppe_projet, edit=True
    ).content.decode()

    assert "Année de traitement" in content
    assert re.findall(r'name="annee"[^>]*value="(\d+)"', content) == [
        str(a) for a in choix
    ]
    assert "checked" in _radio_input(content, annee).group(0)
    assert content.count("autofocus") == 1
    assert "autofocus" in _radio_input(content, annee).group(0)
    # The year comes first in the form
    assert content.index('name="annee"') < content.index('name="assiette"')


def test_dotation_card_form_disables_a_year_already_holding_the_dotation():
    user = CollegueFactory()
    enveloppe_projet = _detr_on(user, 2026, status=ProjetStatus.PROCESSING)
    _detr_on(user, 2027, projet=enveloppe_projet.projet, status=ProjetStatus.PROCESSING)

    content = _get_dotation_card_fragment(
        user, enveloppe_projet, edit=True
    ).content.decode()

    disabled = _radio_input(content, 2027).group(0)
    assert "disabled" in disabled
    assert "disabled" not in _radio_input(content, 2025).group(0)
    tooltip_id = re.search(r'aria-describedby="([^"]+)"', disabled).group(1)
    tooltip = re.search(
        rf'<span class="fr-tooltip fr-placement"\s+id="{tooltip_id}"\s+role="tooltip">'
        r"([^<]*)</span>",
        content,
    )
    assert (
        tooltip.group(1) == "Le projet a déjà une dotation DETR sur la campagne 2027."
    )
    assert content.count('class="fr-tooltip') == 1


@pytest.mark.parametrize(
    "status, notified",
    (
        (ProjetStatus.PROCESSING, False),
        (ProjetStatus.ACCEPTED, False),
        (ProjetStatus.REFUSED, True),
    ),
)
def test_dotation_card_form_bascules_the_dotation(status, notified):
    user = CollegueFactory()
    enveloppe_projet = _detr_on(
        user,
        2026,
        status=status,
        assiette=10_000,
        notified_at=timezone.now() if notified else None,
    )
    data = {"annee": 2027, "assiette": "10000"}
    if status == ProjetStatus.ACCEPTED:
        data["montant"] = str(enveloppe_projet.montant)

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        data,
        headers={"HX-Request": "true"},
    )

    assert response.headers["HX-Refresh"] == "true"
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.enveloppe.annee == 2027
    assert enveloppe_projet.status == status
    assert enveloppe_projet.is_notified == notified
    assert ProjetAction.objects.filter(
        projet=enveloppe_projet.projet,
        action_type=ProjetAction.TYPE_BASCULE,
        actor=user,
    ).exists()
    assert [m.message for m in get_messages(response.wsgi_request)] == [
        "La dotation DETR est passée sur la campagne 2027."
    ]


def test_dotation_card_form_refuses_a_year_already_holding_the_dotation():
    user = CollegueFactory()
    enveloppe_projet = _detr_on(
        user, 2026, status=ProjetStatus.PROCESSING, assiette=10_000
    )
    _detr_on(user, 2027, projet=enveloppe_projet.projet, status=ProjetStatus.PROCESSING)

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {"annee": 2027, "assiette": "50000"},
        headers={"HX-Request": "true"},
    )

    assert "HX-Refresh" not in response.headers
    content = response.content.decode()
    assert "fr-fieldset--error" in content
    assert "Le projet a déjà une dotation DETR sur la campagne 2027." in content
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.enveloppe.annee == 2026
    assert enveloppe_projet.assiette == 10_000


def test_dotation_card_form_keeps_the_year_when_only_the_assiette_changes():
    user = CollegueFactory()
    enveloppe_projet = _detr_on(user, 2026, status=ProjetStatus.PROCESSING)

    response = ClientWithLoggedUserFactory(user=user).post(
        _dotation_card_form_url(enveloppe_projet),
        {"annee": 2026, "assiette": "50000"},
        headers={"HX-Request": "true"},
    )

    assert "HX-Refresh" not in response.headers
    assert "Modifications enregistrées" in response.content.decode()
    enveloppe_projet.refresh_from_db()
    assert enveloppe_projet.enveloppe.annee == 2026
    assert not ProjetAction.objects.filter(
        projet=enveloppe_projet.projet, action_type=ProjetAction.TYPE_BASCULE
    ).exists()


def test_projet_tab_no_longer_has_the_premiere_annee_form():
    user = CollegueFactory()
    projet = ProjetFactory(dossier_ds__perimetre=user.perimetre)
    DetrProjetFactory(projet=projet, status=ProjetStatus.PROCESSING)

    response = ClientWithLoggedUserFactory(user=user).get(
        reverse("gsl_projet:get-projet", kwargs={"projet_id": projet.id})
    )

    assert response.status_code == 200
    assert "Première année de traitement" not in response.content.decode()


# -- Ajouter une dotation --


def _new_card_url(projet, choix=None):
    url = reverse("fragment:gsl_projet:new_dotation_card", kwargs={"pk": projet.pk})
    return f"{url}?choix={choix}" if choix else url


def _get_new_card(user, projet, choix=None):
    return ClientWithLoggedUserFactory(user=user).get(
        _new_card_url(projet, choix), headers={"HX-Request": "true"}
    )


def _post_new_card(user, projet, choix, data):
    return ClientWithLoggedUserFactory(user=user).post(
        _new_card_url(projet, choix), data, headers={"HX-Request": "true"}
    )


def _menu_entries(content):
    menu = re.search(
        r'<div class="fr-menu fr-collapse" id="add-dotation-menu">.*?</ul>',
        content,
        re.S,
    )
    return [
        (choix, "disabled" in attrs)
        for choix, attrs in re.findall(r'\?choix=([^"]+)"([^>]*)>', menu.group(0))
    ]


def _projet_with_detr_on(user, annee=2026, ds_state=Dossier.State.EN_INSTRUCTION):
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__ds_state=ds_state,
        dossier_ds__demande_montant=100_000,
    )
    _detr_on(user, annee, projet=projet, status=ProjetStatus.PROCESSING)
    return projet


def test_dotations_tab_offers_the_dotations_of_the_projet_years():
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026)
    DsilProjetFactory(
        projet=projet,
        status=ProjetStatus.PROCESSING,
        enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre, annee=2027),
    )

    content = _get_dotations_tab_content(user, projet)

    assert 'aria-controls="add-dotation-menu"' in content
    assert "Ajouter une dotation" in content
    assert _menu_entries(content) == [
        ("DETR-2027", False),
        ("DSIL-2027", True),
        ("DETR-2026", True),
        ("DSIL-2026", False),
    ]
    assert '<div id="new-dotation-card"></div>' in content


def test_choosing_a_dotation_opens_its_card_in_form_mode():
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026)

    response = _get_new_card(user, projet, "DSIL-2026")

    assert response.status_code == 200
    content = response.content.decode()
    assert "Nouvelle dotation DSIL" in content
    assert f'hx-post="{_new_card_url(projet, "DSIL-2026")}"' in content
    assert re.findall(r'name="annee"[^>]*value="(\d+)"', content) == [
        "2025",
        "2026",
        "2027",
    ]
    assert "checked" in _radio_input(content, 2026).group(0)
    assert 'name="assiette"' in content
    assert 'name="detr_avis_commission"' not in content
    assert "add-dotation-confirmation-modal" not in content


def test_new_detr_card_has_the_avis_above_the_threshold():
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026)
    DsilProjetFactory(
        projet=projet,
        status=ProjetStatus.PROCESSING,
        enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre, annee=2027),
    )

    content = _get_new_card(user, projet, "DETR-2027").content.decode()

    assert 'name="detr_avis_commission"' in content
    # DETR already on 2026: that year cannot be picked
    assert "disabled" in _radio_input(content, 2026).group(0)


@pytest.mark.parametrize("choix", (None, "DETR-2026", "DSIL-2030", "nimporte"))
def test_new_card_is_empty_without_an_addable_choice(choix):
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026)

    content = _get_new_card(user, projet, choix).content.decode()

    assert '<div id="new-dotation-card"></div>' in content
    assert 'name="assiette"' not in content


@mock.patch.object(DsService, "repasser_en_instruction")
def test_add_a_dotation(mock_repasser_en_instruction):
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026)

    response = _post_new_card(
        user, projet, "DSIL-2026", {"annee": 2027, "assiette": "40 000 €"}
    )

    assert response.headers["HX-Refresh"] == "true"
    nouveau = EnveloppeProjet.objects.get(projet=projet, enveloppe__dotation="DSIL")
    assert nouveau.enveloppe.annee == 2027
    assert nouveau.status == ProjetStatus.PROCESSING
    assert nouveau.assiette == 40_000
    action = ProjetAction.objects.get(
        projet=projet, action_type=ProjetAction.TYPE_DOTATION_ADDED
    )
    assert action.actor == user
    assert action.dotation == Dotation.DSIL
    projet.refresh_from_db()
    assert projet.dotations_updated_in_app is True
    mock_repasser_en_instruction.assert_not_called()
    assert [m.message for m in get_messages(response.wsgi_request)] == [
        "La dotation DSIL a été ajoutée sur la campagne 2027."
    ]


def test_add_a_detr_dotation_with_its_avis():
    user = CollegueFactory()
    projet = ProjetFactory(
        dossier_ds__perimetre=user.perimetre,
        dossier_ds__ds_state=Dossier.State.EN_INSTRUCTION,
        dossier_ds__demande_montant=100_000,
    )
    DsilProjetFactory(
        projet=projet,
        status=ProjetStatus.PROCESSING,
        enveloppe=DsilEnveloppeFactory(perimetre=user.perimetre, annee=2026),
    )

    _post_new_card(
        user,
        projet,
        "DETR-2026",
        {"annee": 2026, "assiette": "40000", "detr_avis_commission": "True"},
    )

    nouveau = EnveloppeProjet.objects.get(projet=projet, enveloppe__dotation="DETR")
    assert nouveau.detr_avis_commission is True


@mock.patch.object(DsService, "repasser_en_instruction")
def test_add_a_dotation_to_a_treated_dossier_sends_it_back_to_instruction(
    mock_repasser_en_instruction,
):
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026, ds_state=Dossier.State.ACCEPTE)
    projet.enveloppeprojet_set.update(notified_at=timezone.now())

    tab = _get_dotations_tab_content(user, projet)
    card = _get_new_card(user, projet, "DSIL-2026").content.decode()
    response = _post_new_card(
        user, projet, "DSIL-2026", {"annee": 2026, "assiette": "40000"}
    )

    assert 'id="add-dotation-confirmation-modal"' in tab
    assert 'form="new-dotation-card-form"' in tab
    assert 'aria-controls="add-dotation-confirmation-modal"' in card
    assert response.headers["HX-Refresh"] == "true"
    nouveau = EnveloppeProjet.objects.get(projet=projet, enveloppe__dotation="DSIL")
    projet.refresh_from_db()
    assert not projet.all_dotations_are_notified
    assert projet.dotation_detr.is_notified
    mock_repasser_en_instruction.assert_called_once_with(
        projet.dossier_ds, user, enveloppe_projet=nouveau
    )


def test_no_confirmation_modal_when_the_dossier_is_not_treated():
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026)

    assert "add-dotation-confirmation-modal" not in _get_dotations_tab_content(
        user, projet
    )


@mock.patch.object(
    DsService,
    "repasser_en_instruction",
    side_effect=DsServiceException("DN indisponible"),
)
def test_add_a_dotation_is_rolled_back_when_dn_fails(_mock_repasser):
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026, ds_state=Dossier.State.REFUSE)

    response = _post_new_card(
        user, projet, "DSIL-2026", {"annee": 2026, "assiette": "40000"}
    )

    assert "HX-Refresh" not in response.headers
    assert "DN indisponible" in response.content.decode()
    assert not EnveloppeProjet.all_objects.filter(
        projet=projet, enveloppe__dotation="DSIL"
    ).exists()
    assert not ProjetAction.objects.filter(
        projet=projet, action_type=ProjetAction.TYPE_DOTATION_ADDED
    ).exists()


@pytest.mark.parametrize(
    "data, error",
    (
        ({"annee": 2026, "assiette": ""}, "fr-input-group--error"),
        ({"annee": 2024, "assiette": "40000"}, "fr-fieldset--error"),
    ),
)
def test_add_a_dotation_with_invalid_data(data, error):
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026)

    response = _post_new_card(user, projet, "DSIL-2026", data)

    assert "HX-Refresh" not in response.headers
    assert error in response.content.decode()
    assert not EnveloppeProjet.objects.filter(
        projet=projet, enveloppe__dotation="DSIL"
    ).exists()


def test_cannot_add_a_dotation_the_projet_already_has():
    user = CollegueFactory()
    projet = _projet_with_detr_on(user, 2026)

    response = _post_new_card(
        user, projet, "DETR-2026", {"annee": 2026, "assiette": "40000"}
    )

    assert response.status_code == 404


def test_cannot_add_a_dotation_outside_perimetre():
    projet = _projet_with_detr_on(CollegueFactory(), 2026)

    response = _get_new_card(CollegueFactory(), projet, "DSIL-2026")

    assert response.status_code == 404
