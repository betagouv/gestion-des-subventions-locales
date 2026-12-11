import io
from unittest.mock import patch

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from freezegun import freeze_time
from pikepdf import Pdf

from dn.sync.models import Dotation
from gsl.core.campagne import default_campagne
from gsl.core.tests.factories import (
    ClientWithLoggedUserFactory,
    CollegueFactory,
    PerimetreArrondissementFactory,
    PerimetreDepartementalFactory,
    PerimetreFactory,
    PerimetreRegionalFactory,
)
from gsl.notification.models import GeneratedDocument
from gsl.notification.tests.factories import (
    ArreteFactory,
    LettreEtArreteSignesFactory,
    LettreNotificationFactory,
    ModeleArreteFactory,
    ModeleLettreNotificationFactory,
)
from gsl.programmation.tests.factories import DetrEnveloppeFactory, DsilEnveloppeFactory
from gsl.projet.constants import ProjetStatus
from gsl.projet.tests.factories import EnveloppeProjetFactory

ARRETE = GeneratedDocument.Type.ARRETE
LETTRE = GeneratedDocument.Type.LETTRE

## FIXTURES


@pytest.fixture
def perimetre():
    return PerimetreFactory()


@pytest.fixture
def enveloppe_projet(perimetre):
    return EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=perimetre, status=ProjetStatus.ACCEPTED
    )


@pytest.fixture
def lettre_et_arrete_signes(enveloppe_projet):
    return LettreEtArreteSignesFactory(enveloppe_projet=enveloppe_projet)


@pytest.fixture
def correct_perimetre_client_with_user_logged(perimetre):
    user = CollegueFactory(perimetre=perimetre)
    return ClientWithLoggedUserFactory(user)


@pytest.fixture
def different_perimetre_client_with_user_logged():
    user = CollegueFactory()
    return ClientWithLoggedUserFactory(user)


@pytest.fixture
def accepted_detr_enveloppe_projet(perimetre):
    return EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=perimetre,
        dotation=Dotation.DETR,
        status=ProjetStatus.ACCEPTED,
    )


@pytest.fixture
def projet_on_two_campagnes():
    """A DETR on 2026 already notified and a DSIL on 2027 not notified yet, each
    with its documents."""
    perimetre = PerimetreDepartementalFactory()
    closed = EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=perimetre,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=perimetre, annee=2026),
        notified_at=timezone.now(),
    )
    recent = EnveloppeProjetFactory(
        projet=closed.projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DsilEnveloppeFactory(perimetre=perimetre, annee=2027),
    )
    for enveloppe_projet in (closed, recent):
        ArreteFactory(enveloppe_projet=enveloppe_projet)
        LettreEtArreteSignesFactory(enveloppe_projet=enveloppe_projet)
    return closed, recent


## TESTS
pytestmark = pytest.mark.django_db


### documents -----------------------------------
def test_get_documents_with_not_correct_perimetre_and_without_arrete(
    enveloppe_projet, different_perimetre_client_with_user_logged
):
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:documents",
        kwargs={
            "projet_id": projet.id,
        },
    )
    assert url == f"/notification/{projet.id}/documents/"
    response = different_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


def test_get_documents_with_correct_perimetre_and_without_arrete(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:documents",
        kwargs={
            "projet_id": projet.id,
        },
    )
    assert url == f"/notification/{projet.id}/documents/"
    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 200
    assert response.templates[0].name == "gsl_notification/tab_notifications.html"


def test_get_documents_without_treated_enveloppe_projet(
    perimetre, correct_perimetre_client_with_user_logged
):
    enveloppe_projet = EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=perimetre, status=ProjetStatus.PROCESSING
    )
    url = reverse(
        "notification:documents", kwargs={"projet_id": enveloppe_projet.projet_id}
    )
    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 200


def test_get_documents_renders_the_table_of_existing_documents(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    enveloppe_projet = enveloppe_projet
    arrete = ArreteFactory(enveloppe_projet=enveloppe_projet)
    LettreEtArreteSignesFactory(enveloppe_projet=enveloppe_projet)

    url = reverse(
        "notification:documents", kwargs={"projet_id": enveloppe_projet.projet_id}
    )
    response = correct_perimetre_client_with_user_logged.get(url)

    assert response.status_code == 200
    content = response.content.decode()
    assert arrete.name in content
    assert (
        f"/notification/{enveloppe_projet.projet_id}/modifier-document/"
        f"{enveloppe_projet.pk}/{ARRETE}" in content
    )


def test_get_documents_only_shows_the_enveloppe_projets_not_notified(
    projet_on_two_campagnes,
):
    closed, recent = projet_on_two_campagnes
    projet = recent.projet
    client = ClientWithLoggedUserFactory(CollegueFactory(perimetre=projet.perimetre))

    response = client.get(
        reverse("notification:documents", kwargs={"projet_id": projet.id})
    )

    assert response.status_code == 200
    content = response.content.decode()
    modifier_document = f"/notification/{projet.id}/modifier-document"
    assert f"{modifier_document}/{recent.pk}/{ARRETE}" in content
    assert f"{modifier_document}/{closed.pk}/{ARRETE}" not in content
    assert recent.uploaded_documents.get().get_view_url() in content
    assert closed.uploaded_documents.get().get_view_url() not in content
    assert f'name="skip_arrete_{recent.pk}"' in content
    assert f'name="skip_arrete_{closed.pk}"' not in content


def test_get_documents_shows_every_campagne_not_notified():
    """DETR 2026 notified, DETR 2027 refused and DSIL 2026 accepted not notified."""
    perimetre = PerimetreDepartementalFactory()
    notified = EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=perimetre,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=perimetre, annee=2026),
        notified_at=timezone.now(),
    )
    projet = notified.projet
    detr_2027 = EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.REFUSED,
        enveloppe=DetrEnveloppeFactory(perimetre=perimetre, annee=2027),
    )
    dsil_2026 = EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DsilEnveloppeFactory(perimetre=perimetre, annee=2026),
    )
    client = ClientWithLoggedUserFactory(CollegueFactory(perimetre=perimetre))

    response = client.get(
        reverse("notification:documents", kwargs={"projet_id": projet.id})
    )

    assert response.status_code == 200
    content = response.content.decode()
    assert "DETR - 2027" in content
    assert "DSIL - 2026" in content
    assert "DETR - 2026" not in content
    assert f'name="skip_refus_{detr_2027.pk}"' in content
    assert f'name="skip_arrete_{dsil_2026.pk}"' in content


def test_get_documents_without_programmed_dotation_to_notify():
    perimetre = PerimetreDepartementalFactory()
    closed = EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=perimetre,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=perimetre, annee=2026),
        notified_at=timezone.now(),
    )
    EnveloppeProjetFactory(
        projet=closed.projet,
        status=ProjetStatus.PROCESSING,
        enveloppe=DsilEnveloppeFactory(perimetre=perimetre, annee=2027),
    )
    client = ClientWithLoggedUserFactory(CollegueFactory(perimetre=perimetre))

    response = client.get(
        reverse("notification:documents", kwargs={"projet_id": closed.projet_id})
    )

    assert response.status_code == 200
    content = response.content.decode()
    assert "Aucune dotation programmée n’est à notifier" in content
    assert 'name="hide_qr_code"' not in content
    assert 'aria-controls="upload-document-modal"' not in content


def test_get_documents_with_programmed_dotation_in_the_most_recent_campagne(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    response = correct_perimetre_client_with_user_logged.get(
        reverse(
            "notification:documents", kwargs={"projet_id": enveloppe_projet.projet_id}
        )
    )

    assert response.status_code == 200
    content = response.content.decode()
    assert "Aucune dotation n’est programmée" not in content
    assert 'name="hide_qr_code"' in content
    assert 'aria-controls="upload-document-modal"' in content


def test_get_documents_without_back_param_uses_projet_list(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    projet = enveloppe_projet.projet
    url = reverse("notification:documents", kwargs={"projet_id": projet.id})
    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 200
    expected_back = reverse("projet:list", kwargs={"campagne": default_campagne()})
    assert response.context["go_back_link"] == expected_back


def test_get_documents_with_valid_back_param_uses_it(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    projet = enveloppe_projet.projet
    url = reverse("notification:documents", kwargs={"projet_id": projet.id})
    back = "/simulation/42/"
    response = correct_perimetre_client_with_user_logged.get(url, {"back": back})
    assert response.status_code == 200
    assert response.context["go_back_link"] == back


def test_get_documents_with_external_back_url_falls_back_to_projet_list(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    projet = enveloppe_projet.projet
    url = reverse("notification:documents", kwargs={"projet_id": projet.id})
    response = correct_perimetre_client_with_user_logged.get(
        url, {"back": "https://evil.com/"}
    )
    assert response.status_code == 200
    expected_back = reverse("projet:list", kwargs={"campagne": default_campagne()})
    assert response.context["go_back_link"] == expected_back


### documents (POST - generate accepted dotations documents) -----------------


def test_post_documents_creates_generated_documents_and_refreshes(
    accepted_detr_enveloppe_projet,
    perimetre,
    correct_perimetre_client_with_user_logged,
):
    enveloppe_projet = accepted_detr_enveloppe_projet
    projet = enveloppe_projet.projet
    modele_arrete = ModeleArreteFactory(dotation=Dotation.DETR, perimetre=perimetre)
    modele_lettre = ModeleLettreNotificationFactory(
        dotation=Dotation.DETR, perimetre=perimetre
    )
    url = reverse(
        "fragment:gsl_notification:generate_documents", kwargs={"pk": projet.id}
    )

    response = correct_perimetre_client_with_user_logged.post(
        url,
        {
            f"modele_arrete_{enveloppe_projet.pk}": modele_arrete.id,
            f"modele_lettre_{enveloppe_projet.pk}": modele_lettre.id,
        },
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert response.headers.get("HX-Refresh") == "true"
    assert {doc.type for doc in enveloppe_projet.generated_documents.all()} == {
        ARRETE,
        LETTRE,
    }


def test_post_documents_after_notification_returns_404(
    accepted_detr_enveloppe_projet,
    perimetre,
    correct_perimetre_client_with_user_logged,
):
    from django.utils import timezone

    enveloppe_projet = accepted_detr_enveloppe_projet
    projet = enveloppe_projet.projet
    projet.enveloppeprojet_set.update(notified_at=timezone.now())

    modele_arrete = ModeleArreteFactory(dotation=Dotation.DETR, perimetre=perimetre)
    modele_lettre = ModeleLettreNotificationFactory(
        dotation=Dotation.DETR, perimetre=perimetre
    )
    url = reverse(
        "fragment:gsl_notification:generate_documents", kwargs={"pk": projet.id}
    )

    response = correct_perimetre_client_with_user_logged.post(
        url,
        {
            f"modele_arrete_{enveloppe_projet.pk}": modele_arrete.id,
            f"modele_lettre_{enveloppe_projet.pk}": modele_lettre.id,
        },
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 404
    assert not enveloppe_projet.generated_documents.exists()


@pytest.mark.parametrize(
    "recent_status, expected_status_code",
    ((ProjetStatus.PROCESSING, 404), (ProjetStatus.ACCEPTED, 200)),
)
def test_post_documents_needs_a_treated_dotation_to_notify(
    recent_status, expected_status_code
):
    perimetre = PerimetreDepartementalFactory()
    closed = EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=perimetre,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=perimetre, annee=2026),
        notified_at=timezone.now(),
    )
    recent = EnveloppeProjetFactory(
        projet=closed.projet,
        status=recent_status,
        enveloppe=DsilEnveloppeFactory(perimetre=perimetre, annee=2027),
    )
    client = ClientWithLoggedUserFactory(CollegueFactory(perimetre=perimetre))
    url = reverse(
        "fragment:gsl_notification:generate_documents", kwargs={"pk": closed.projet_id}
    )

    response = client.post(
        url,
        {
            f"skip_arrete_{recent.pk}": "on",
            f"skip_lettre_{recent.pk}": "on",
        },
        headers={"HX-Request": "true"},
    )

    assert response.status_code == expected_status_code


def test_post_documents_invalid_rerenders_block_with_errors(
    accepted_detr_enveloppe_projet,
    perimetre,
    correct_perimetre_client_with_user_logged,
):
    enveloppe_projet = accepted_detr_enveloppe_projet
    projet = enveloppe_projet.projet
    # A modele must exist, otherwise the skip checkbox is forced on and the
    # form becomes valid without a modele selection.
    ModeleArreteFactory(dotation=Dotation.DETR, perimetre=perimetre)
    ModeleLettreNotificationFactory(dotation=Dotation.DETR, perimetre=perimetre)
    url = reverse(
        "fragment:gsl_notification:generate_documents", kwargs={"pk": projet.id}
    )

    response = correct_perimetre_client_with_user_logged.post(
        url, {}, headers={"HX-Request": "true"}
    )

    assert response.status_code == 200
    assert response.templates[0].name == "includes/_generate_documents_form.html"
    assert f"modele_arrete_{enveloppe_projet.pk}" in response.context["form"].errors
    assert not enveloppe_projet.generated_documents.filter(type=ARRETE).exists()


#### select-modele -----------------------------------

####### Without correct perimetre


@pytest.mark.parametrize(
    "modele_factory, document_type",
    (
        (ModeleArreteFactory, ARRETE),
        (ModeleLettreNotificationFactory, LETTRE),
    ),
)
def test_get_select_modele_gives_correct_perimetre_and_dotation_modele(
    modele_factory, document_type
):
    # Périmètres
    arrondissement_11 = PerimetreArrondissementFactory()
    departement_1 = PerimetreDepartementalFactory(
        departement=arrondissement_11.departement, region=arrondissement_11.region
    )
    region = PerimetreRegionalFactory(region=departement_1.region)
    arrondissement_12 = PerimetreArrondissementFactory(
        arrondissement__departement=departement_1.departement,
        departement=departement_1.departement,
        region=region.region,
    )

    departement_2 = PerimetreDepartementalFactory(
        departement__region=region.region, region=region.region
    )
    _arrondissement_21 = PerimetreArrondissementFactory(
        arrondissement__departement=departement_2.departement,
        region=region.region,
        departement=departement_2.departement,
    )

    # Modèles DETR
    _detr_modele_arr_11 = modele_factory(
        dotation=Dotation.DETR, perimetre=arrondissement_11
    )
    detr_modele_dep_1 = modele_factory(dotation=Dotation.DETR, perimetre=departement_1)
    _detr_modele_arr_12 = modele_factory(
        dotation=Dotation.DETR, perimetre=arrondissement_12
    )
    _detr_modele_dep_2 = modele_factory(dotation=Dotation.DETR, perimetre=departement_2)
    _detr_modele__arr_21 = modele_factory(
        dotation=Dotation.DETR, perimetre=_arrondissement_21
    )

    # Modèles DSIL
    _dsil_modele_arr_11 = modele_factory(
        dotation=Dotation.DSIL, perimetre=arrondissement_11
    )
    _dsil_modele_dep_1 = modele_factory(dotation=Dotation.DSIL, perimetre=departement_1)
    _dsil_modele_reg = modele_factory(dotation=Dotation.DSIL, perimetre=region)
    _dsil_modele_arr_12 = modele_factory(
        dotation=Dotation.DSIL, perimetre=arrondissement_12
    )
    _dsil_modele_dep_2 = modele_factory(dotation=Dotation.DSIL, perimetre=departement_2)
    _dsil_modele__arr_21 = modele_factory(
        dotation=Dotation.DSIL, perimetre=_arrondissement_21
    )

    enveloppe_projet = EnveloppeProjetFactory(
        dotation=Dotation.DETR,
        status=ProjetStatus.ACCEPTED,
        projet__dossier_ds__perimetre=departement_1,
    )

    user = CollegueFactory(perimetre=departement_1)
    client = ClientWithLoggedUserFactory(user)

    url = reverse(
        "notification:select-modele",
        kwargs={
            "projet_id": enveloppe_projet.projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    response = client.get(url)
    assert list(response.context["form"].fields["modele"].queryset) == [
        detr_modele_dep_1
    ], "Seul le modèle avec le bon périmètre doit être proposé"
    projet = enveloppe_projet.projet
    assert (
        url
        == f"/notification/{projet.id}/selection-d-un-modele/{enveloppe_projet.pk}/{document_type}"
    )

    response = client.post(url, {"modele": detr_modele_dep_1.id})
    assert response.status_code == 302
    assert (
        response["Location"]
        == f"/notification/{projet.id}/modifier-document/{enveloppe_projet.pk}/{document_type}?modele_id={detr_modele_dep_1.id}"
    )


### modifier-document -----------------------------------

##### GET

####### Without correct perimetre


@pytest.mark.parametrize(
    "factory, document_type",
    (
        (ArreteFactory, ARRETE),
        (LettreNotificationFactory, LETTRE),
    ),
)
@pytest.mark.parametrize(
    "with_document_already_created",
    (False, True),
)
def test_modify_arrete_url_with_not_correct_perimetre(
    enveloppe_projet,
    different_perimetre_client_with_user_logged,
    factory,
    document_type,
    with_document_already_created,
):
    if with_document_already_created:
        factory(
            enveloppe_projet=enveloppe_projet,
            content="<p>Contenu de l’arrêté</p>",
        )
    else:
        assert not enveloppe_projet.generated_documents.exists()
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    assert (
        url
        == f"/notification/{projet.id}/modifier-document/{enveloppe_projet.pk}/{document_type}"
    )
    response = different_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


####### Without modele_id
######### Without an existing document


@pytest.mark.parametrize("document_type", (ARRETE, LETTRE))
def test_modify_document_url_without_arrete(
    enveloppe_projet, correct_perimetre_client_with_user_logged, document_type
):
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    assert (
        url
        == f"/notification/{projet.id}/modifier-document/{enveloppe_projet.pk}/{document_type}"
    )
    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


######### With the same dotation on two campagnes


def test_modify_document_url_targets_the_enveloppe_projet_of_its_campagne():
    """DETR on 2026 and on 2027: the dotation alone cannot tell them apart."""
    perimetre = PerimetreDepartementalFactory()
    detr_2026 = EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=perimetre,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=perimetre, annee=2026),
    )
    projet = detr_2026.projet
    detr_2027 = EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=perimetre, annee=2027),
    )
    ArreteFactory(enveloppe_projet=detr_2026, content="<p>Arrêté 2026</p>")
    ArreteFactory(enveloppe_projet=detr_2027, content="<p>Arrêté 2027</p>")
    client = ClientWithLoggedUserFactory(CollegueFactory(perimetre=perimetre))

    for enveloppe_projet, content in (
        (detr_2026, "<p>Arrêté 2026</p>"),
        (detr_2027, "<p>Arrêté 2027</p>"),
    ):
        response = client.get(
            reverse(
                "notification:modifier-document",
                kwargs={
                    "projet_id": projet.id,
                    "enveloppe_projet_id": enveloppe_projet.pk,
                    "document_type": ARRETE,
                },
            )
        )
        assert response.status_code == 200
        assert response.context["arrete_initial_content"] == content


def test_modify_document_url_of_another_projet_is_404(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    ArreteFactory(enveloppe_projet=enveloppe_projet)
    other = EnveloppeProjetFactory(
        projet__dossier_ds__perimetre=enveloppe_projet.projet.perimetre,
        status=ProjetStatus.ACCEPTED,
    )

    response = correct_perimetre_client_with_user_logged.get(
        reverse(
            "notification:modifier-document",
            kwargs={
                "projet_id": other.projet_id,
                "enveloppe_projet_id": enveloppe_projet.pk,
                "document_type": ARRETE,
            },
        )
    )

    assert response.status_code == 404


######### With an existing document


@pytest.mark.parametrize(
    "document_type, factory",
    ((ARRETE, ArreteFactory), (LETTRE, LettreNotificationFactory)),
)
def test_modify_arrete_url_with_arrete(
    enveloppe_projet,
    correct_perimetre_client_with_user_logged,
    document_type,
    factory,
):
    document = factory(
        enveloppe_projet=enveloppe_projet,
        content="<p>Contenu de l’arrêté</p>",
    )
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    assert (
        url
        == f"/notification/{projet.id}/modifier-document/{enveloppe_projet.pk}/{document_type}"
    )
    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 200
    assert response.context["arrete_initial_content"] == "<p>Contenu de l’arrêté</p>"
    if document_type == ARRETE:
        assert response.context["page_title"] == "Modification de l'arrêté"
    else:
        assert (
            response.context["page_title"]
            == "Modification de la lettre de notification"
        )
    assert response.context["modele"] == document.modele
    assert (
        response.templates[0].name
        == "gsl_notification/generated_document/change_document.html"
    )


######### With an existing document
########### With correct dotation


@pytest.mark.parametrize(
    "document_type, factory, modele_factory",
    (
        (ARRETE, ArreteFactory, ModeleArreteFactory),
        (LETTRE, LettreNotificationFactory, ModeleLettreNotificationFactory),
    ),
)
def test_modify_arrete_url_with_document_and_with_correct_modele_id(
    enveloppe_projet,
    correct_perimetre_client_with_user_logged,
    document_type,
    factory,
    modele_factory,
):
    modele = modele_factory(
        perimetre=correct_perimetre_client_with_user_logged.user.perimetre,
        dotation=enveloppe_projet.dotation,
    )
    factory(
        enveloppe_projet=enveloppe_projet,
        content="<p>Contenu de l'arrêté</p>",
    )
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    data = {"modele_id": modele.id}
    assert (
        url
        == f"/notification/{projet.id}/modifier-document/{enveloppe_projet.pk}/{document_type}"
    )
    response = correct_perimetre_client_with_user_logged.get(url, data=data)
    assert response.status_code == 200
    assert response.context["arrete_initial_content"] == "<p>Contenu du modèle</p>"
    if document_type == ARRETE:
        expected_title = "Modification de l'arrêté"
    else:
        expected_title = "Modification de la lettre de notification"
    assert response.context["page_title"] == expected_title
    assert response.context["modele"] == modele
    assert (
        response.templates[0].name
        == "gsl_notification/generated_document/change_document.html"
    )


########### With wrong dotation


@pytest.mark.parametrize(
    "document_type, factory, modele_factory",
    (
        (ARRETE, ArreteFactory, ModeleArreteFactory),
        (LETTRE, LettreNotificationFactory, ModeleLettreNotificationFactory),
    ),
)
def test_modify_arrete_url_with_document_and_with_wrong_modele_id(
    enveloppe_projet,
    correct_perimetre_client_with_user_logged,
    document_type,
    factory,
    modele_factory,
):
    modele = modele_factory(
        perimetre=correct_perimetre_client_with_user_logged.user.perimetre,
        dotation=("DSIL" if enveloppe_projet.dotation == "DETR" else "DETR"),
    )
    factory(
        enveloppe_projet=enveloppe_projet,
        content="<p>Contenu de l’arrêté</p>",
    )
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    data = {"modele_id": modele.id}
    assert (
        url
        == f"/notification/{projet.id}/modifier-document/{enveloppe_projet.pk}/{document_type}"
    )
    response = correct_perimetre_client_with_user_logged.get(url, data=data)
    assert response.status_code == 404


##### POST


@pytest.mark.parametrize(
    "document_type",
    (ARRETE, LETTRE),
)
def test_change_document_view_valid_but_with_wrong_perimetre(
    enveloppe_projet, different_perimetre_client_with_user_logged, document_type
):
    assert not enveloppe_projet.generated_documents.exists()
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    data = {
        "created_by": different_perimetre_client_with_user_logged.user.id,
        "enveloppe_projet": enveloppe_projet.id,
        "content": "<p>Le contenu</p>",
    }
    response = different_perimetre_client_with_user_logged.post(url, data)
    assert response.status_code == 404
    assert not enveloppe_projet.generated_documents.filter(type=document_type).exists()


@freeze_time("2025-08-11")
@pytest.mark.parametrize(
    "document_type, factory, modele_factory",
    (
        (ARRETE, ArreteFactory, ModeleArreteFactory),
        (LETTRE, LettreNotificationFactory, ModeleLettreNotificationFactory),
    ),
)
def test_change_document_view_valid_with_existing_document(
    enveloppe_projet,
    correct_perimetre_client_with_user_logged,
    document_type,
    factory,
    modele_factory,
):
    document = factory(
        enveloppe_projet=enveloppe_projet,
        content="<p>Ancien contenu</p>",
    )
    new_modele = modele_factory(dotation=enveloppe_projet.dotation)
    projet = enveloppe_projet.projet
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    data = {
        "created_by": correct_perimetre_client_with_user_logged.user.id,
        "enveloppe_projet": enveloppe_projet.id,
        "content": "<p>Le contenu</p>",
        "modele": new_modele.id,
    }
    response = correct_perimetre_client_with_user_logged.post(url, data)
    assert response.status_code == 302
    assert response["Location"] == f"/notification/{projet.id}/documents/"
    document.refresh_from_db()
    assert document.content == "<p>Le contenu</p>"
    assert document.created_by == correct_perimetre_client_with_user_logged.user
    assert document.enveloppe_projet == enveloppe_projet
    assert document.modele == new_modele
    messages = get_messages(response.wsgi_request)
    assert len(messages) == 1
    message = list(messages)[0]
    assert message.level == 20
    if document_type == ARRETE:
        assert (
            message.message
            == f"L'arrêté “Arrêté {enveloppe_projet.dotation} - {enveloppe_projet.dossier_ds.ds_number} - {slugify(enveloppe_projet.dossier_ds.ds_demandeur.raison_sociale)}.pdf” a bien été modifié."
        )
    else:
        assert (
            message.message
            == f"La lettre de notification “Lettre {enveloppe_projet.dotation} - {enveloppe_projet.dossier_ds.ds_number} - {slugify(enveloppe_projet.dossier_ds.ds_demandeur.raison_sociale)}.pdf” a bien été modifiée."
        )


@pytest.mark.parametrize("with_qr_code", (True, False))
def test_change_document_view_keeps_with_qr_code(
    enveloppe_projet, correct_perimetre_client_with_user_logged, with_qr_code
):
    document = ArreteFactory(
        enveloppe_projet=enveloppe_projet,
        modele__dotation=enveloppe_projet.dotation,
        with_qr_code=with_qr_code,
    )
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": enveloppe_projet.projet_id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": ARRETE,
        },
    )
    data = {
        "created_by": correct_perimetre_client_with_user_logged.user.id,
        "enveloppe_projet": enveloppe_projet.id,
        "content": "<p>Le contenu</p>",
        "modele": document.modele.id,
    }

    response = correct_perimetre_client_with_user_logged.post(url, data)

    assert response.status_code == 302
    document.refresh_from_db()
    assert document.content == "<p>Le contenu</p>"
    assert document.with_qr_code is with_qr_code


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_change_document_view_invalid(
    enveloppe_projet,
    correct_perimetre_client_with_user_logged,
    document_type,
    factory,
):
    factory(
        enveloppe_projet=enveloppe_projet,
        modele__dotation=enveloppe_projet.dotation,
        content="<p>Ancien contenu</p>",
    )

    projet = enveloppe_projet.projet
    url = reverse(
        "notification:modifier-document",
        kwargs={
            "projet_id": projet.id,
            "enveloppe_projet_id": enveloppe_projet.pk,
            "document_type": document_type,
        },
    )
    response = correct_perimetre_client_with_user_logged.post(url, {})
    assert response.status_code == 200
    assert response.context["arrete_form"].errors == {
        "created_by": ["Ce champ est obligatoire."],
        "enveloppe_projet": ["Ce champ est obligatoire."],
        "modele": ["Ce champ est obligatoire."],
        "content": ["Ce champ est obligatoire."],
    }
    assert (
        response.templates[0].name
        == "gsl_notification/generated_document/change_document.html"
    )
    messages = get_messages(response.wsgi_request)
    assert len(messages) == 1
    message = list(messages)[0]
    assert message.level == 40
    assert message.message == "Erreur dans le formulaire"


### document-download


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_document_download_url_with_correct_perimetre(
    enveloppe_projet,
    correct_perimetre_client_with_user_logged,
    document_type,
    factory,
):
    doc = factory(enveloppe_projet=enveloppe_projet)
    url = reverse(
        "notification:document-download",
        kwargs={"document_id": doc.id},
    )
    assert url == f"/notification/document/{doc.id}/download/"
    with patch("gsl.notification.utils.get_logo_base64", return_value="mocked_base64"):
        response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert 'attachment; filename="' in response["Content-Disposition"]
    doc.refresh_from_db()
    assert doc.size == len(response.content)


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_document_download_includes_qr_by_default_and_respects_stored_choice(
    perimetre,
    enveloppe_projet,
    correct_perimetre_client_with_user_logged,
    document_type,
    factory,
    tmp_path,
):
    pytest.importorskip("pypdfium2")
    pytest.importorskip("zxingcpp")
    from gsl.notification.qr.codec import decode_per_page

    with_qr = factory(
        enveloppe_projet=enveloppe_projet,
        content="<p>" + ("Contenu de test. " * 200) + "</p>",
    )
    without_qr = factory(
        enveloppe_projet=EnveloppeProjetFactory(
            dotation=enveloppe_projet.dotation,
            status=ProjetStatus.ACCEPTED,
            projet__dossier_ds__perimetre=perimetre,
        ),
        content="<p>" + ("Contenu de test. " * 200) + "</p>",
        with_qr_code=False,
    )

    def download(doc):
        url = reverse(
            "notification:document-download",
            kwargs={"document_id": doc.id},
        )
        return correct_perimetre_client_with_user_logged.get(url)

    with patch("gsl.notification.utils.get_logo_base64", return_value="mocked_base64"):
        # Generated with with_qr_code=True (default): QR present on download.
        default = download(with_qr)
        # Generated with with_qr_code=False: no QR on download either.
        opted_out = download(without_qr)

    assert default.status_code == 200
    assert opted_out.status_code == 200

    assert any(hit is not None for hit in decode_per_page(default.content))
    assert all(hit is None for hit in decode_per_page(opted_out.content))


@pytest.mark.parametrize("document_type", (ARRETE, LETTRE))
def test_document_download_url_with_correct_perimetre_and_without_document(
    correct_perimetre_client_with_user_logged, document_type
):
    url = reverse(
        "notification:document-download",
        kwargs={"document_id": 1000},
    )
    assert url == "/notification/document/1000/download/"
    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_document_download_url_with_wrong_perimetre(
    enveloppe_projet,
    different_perimetre_client_with_user_logged,
    document_type,
    factory,
):
    document = factory(enveloppe_projet=enveloppe_projet)
    url = reverse(
        "notification:document-download",
        kwargs={"document_id": document.id},
    )
    response = different_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


### generated-documents-download (merged PDF)


def test_generated_documents_download_merges_all_documents_in_table_order(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    projet = enveloppe_projet.projet
    ArreteFactory(enveloppe_projet=enveloppe_projet)
    LettreNotificationFactory(enveloppe_projet=enveloppe_projet)

    url = reverse("notification:generated-documents-download", args=[projet.id])
    assert url == f"/notification/{projet.id}/documents-generes/telecharger/"
    with patch("gsl.notification.utils.get_logo_base64", return_value="mocked_base64"):
        response = correct_perimetre_client_with_user_logged.get(url)

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert 'attachment; filename="' in response["Content-Disposition"]

    pdf = Pdf.open(io.BytesIO(response.content))
    expected_pages = len(projet.generated_documents)
    assert len(pdf.pages) >= expected_pages


def test_generated_documents_download_with_no_documents_returns_404(
    enveloppe_projet, correct_perimetre_client_with_user_logged
):
    projet = enveloppe_projet.projet
    url = reverse("notification:generated-documents-download", args=[projet.id])
    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


def test_generated_documents_download_with_wrong_perimetre(
    enveloppe_projet, different_perimetre_client_with_user_logged
):
    ArreteFactory(enveloppe_projet=enveloppe_projet)
    projet = enveloppe_projet.projet
    url = reverse("notification:generated-documents-download", args=[projet.id])
    response = different_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


def test_generated_documents_download_only_merges_the_ones_not_notified(
    projet_on_two_campagnes,
):
    closed, recent = projet_on_two_campagnes
    projet = recent.projet
    client = ClientWithLoggedUserFactory(CollegueFactory(perimetre=projet.perimetre))

    url = reverse("notification:generated-documents-download", args=[projet.id])
    with patch(
        "gsl.notification.views.views.merge_generated_documents_into_pdf",
        return_value=b"%PDF-1.4",
    ) as merge_mock:
        response = client.get(url)

    assert response.status_code == 200
    assert merge_mock.call_args.args[0] == [recent.generated_document(ARRETE)]


### document-view


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_document_view_url_with_correct_perimetre(
    enveloppe_projet,
    correct_perimetre_client_with_user_logged,
    document_type,
    factory,
):
    document = factory(enveloppe_projet=enveloppe_projet)
    url = reverse(
        "notification:document-view",
        kwargs={"document_id": document.id},
    )
    assert url == f"/notification/document/{document.id}/view/"
    with patch("gsl.notification.utils.get_logo_base64", return_value="mocked_base64"):
        response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert "inline; filename=" in response["Content-Disposition"]


@pytest.mark.parametrize("document_type", (ARRETE, LETTRE))
def test_document_view_url_with_correct_perimetre_and_without_document(
    correct_perimetre_client_with_user_logged, document_type
):
    url = reverse(
        "notification:document-view",
        kwargs={"document_id": 1000},
    )
    assert url == "/notification/document/1000/view/"
    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_document_view_url_with_wrong_perimetre(
    enveloppe_projet,
    different_perimetre_client_with_user_logged,
    document_type,
    factory,
):
    document = factory(enveloppe_projet=enveloppe_projet)
    url = reverse(
        "notification:document-view",
        kwargs={"document_id": document.id},
    )
    response = different_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 404


### delete_arrete --------------------------------


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_delete_document_with_correct_perimetre(
    correct_perimetre_client_with_user_logged,
    enveloppe_projet,
    document_type,
    factory,
):
    document = factory(enveloppe_projet=enveloppe_projet)
    url = reverse(
        "gsl_notification:delete-document",
        kwargs={"document_id": document.id},
    )

    response = correct_perimetre_client_with_user_logged.post(url)

    projet = enveloppe_projet.projet
    expected_redirect_url = reverse(
        "gsl_notification:documents", kwargs={"projet_id": projet.id}
    )
    assert response.status_code == 302
    assert response.url == expected_redirect_url
    assert not GeneratedDocument.objects.filter(pk=document.pk).exists()


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_delete_document_with_incorrect_perimetre(
    different_perimetre_client_with_user_logged,
    enveloppe_projet,
    document_type,
    factory,
):
    doc = factory(enveloppe_projet=enveloppe_projet)
    url = reverse(
        "gsl_notification:delete-document",
        kwargs={"document_id": doc.id},
    )

    response = different_perimetre_client_with_user_logged.post(url)
    assert response.status_code == 404


@pytest.mark.parametrize(
    "document_type, factory",
    (
        (ARRETE, ArreteFactory),
        (LETTRE, LettreNotificationFactory),
    ),
)
def test_delete_document_with_get_method_not_allowed(
    correct_perimetre_client_with_user_logged,
    enveloppe_projet,
    document_type,
    factory,
):
    doc = factory(enveloppe_projet=enveloppe_projet)
    url = reverse(
        "gsl_notification:delete-document",
        kwargs={"document_id": doc.id},
    )

    response = correct_perimetre_client_with_user_logged.get(url)
    assert response.status_code == 405  # Method Not Allowed


@pytest.mark.parametrize("document_type", (ARRETE, LETTRE))
def test_delete_nonexistent_document(
    correct_perimetre_client_with_user_logged, document_type
):
    url = reverse(
        "gsl_notification:delete-document",
        kwargs={"document_id": 99999},
    )
    response = correct_perimetre_client_with_user_logged.post(url)
    assert response.status_code == 404
