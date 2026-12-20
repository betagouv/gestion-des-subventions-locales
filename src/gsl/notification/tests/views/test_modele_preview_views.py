from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from dn.sync.models import Dotation
from gsl.core.tests.factories import (
    ClientWithLoggedUserFactory,
    CollegueFactory,
    PerimetreDepartementalFactory,
    PerimetreFactory,
)
from gsl.notification.models import GeneratedDocument
from gsl.notification.preview import PREVIEW_WATERMARK
from gsl.notification.tests.factories import ModeleArreteFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def perimetre():
    return PerimetreFactory()


@pytest.fixture
def client(perimetre):
    return ClientWithLoggedUserFactory(CollegueFactory(perimetre=perimetre))


@pytest.fixture
def modele(perimetre):
    return ModeleArreteFactory(
        name="Mon modèle",
        perimetre=perimetre,
        dotation=Dotation.DETR,
        logo_alt_text="Alt du logo",
        top_right_text="Texte en haut",
        content=(
            '<p>Projet <span class="mention" data-id="projet-intitule">'
            "@Intitulé du projet</span></p>"
        ),
    )


@pytest.fixture
def render_pdf():
    with (
        patch("gsl.notification.utils.get_logo_base64", return_value="mocked"),
        patch(
            "gsl.notification.preview.render_pdf", return_value=b"%PDF-preview"
        ) as mock,
    ):
        yield mock


# LIST


def test_list_has_preview_link(client, modele):
    url = reverse("notification:modele-liste", kwargs={"dotation": Dotation.DETR})
    response = client.get(url)
    preview_url = reverse("notification:modele-apercu", args=[modele.id])
    assert f'href="{preview_url}"' in response.content.decode()


# PREVIEW FROM LIST


def test_preview_modele_renders_pdf(client, modele):
    with patch("gsl.notification.utils.get_logo_base64", return_value="mocked"):
        response = client.get(reverse("notification:modele-apercu", args=[modele.id]))

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"].startswith("inline")
    assert response.content.startswith(b"%PDF")


def test_preview_modele_replaces_mentions_with_fake_data(client, modele, render_pdf):
    response = client.get(reverse("notification:modele-apercu", args=[modele.id]))

    assert response.status_code == 200
    kwargs = render_pdf.call_args.kwargs
    assert 'class="mention"' not in kwargs["content"]
    assert "Projet " in kwargs["content"]
    assert kwargs["alt_logo"] == "Alt du logo"
    assert kwargs["top_right_text"] == "Texte en haut"
    assert kwargs["watermark"] == PREVIEW_WATERMARK


def test_preview_modele_from_other_perimetre_is_404(client, render_pdf):
    other_modele = ModeleArreteFactory(
        perimetre=PerimetreDepartementalFactory(), dotation=Dotation.DETR
    )
    response = client.get(reverse("notification:modele-apercu", args=[other_modele.id]))
    assert response.status_code == 404
    render_pdf.assert_not_called()


# PREVIEW WHILE EDITING


def test_preview_while_updating_does_not_save(client, modele, render_pdf):
    url = reverse("notification:modele-modifier", kwargs={"modele_id": modele.id})
    client.get(url)
    client.post(
        url,
        {
            "0-name": "Nouveau nom",
            "0-description": "Desc",
            "update_modele-current_step": 0,
        },
    )
    client.post(
        url,
        {
            "1-logo_alt_text": "Nouvel alt",
            "1-top_right_text": "Nouveau texte en haut",
            "update_modele-current_step": 1,
        },
    )

    response = client.post(
        url,
        {
            "2-content": "<p>Contenu en cours d'édition</p>",
            "update_modele-current_step": 2,
            "preview": "1",
        },
    )

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    kwargs = render_pdf.call_args.kwargs
    assert "Contenu en cours d'édition" in kwargs["content"]
    assert kwargs["top_right_text"] == "Nouveau texte en haut"
    assert kwargs["alt_logo"] == "Nouvel alt"
    assert kwargs["doc_title"] == "Aperçu – Nouveau nom"

    modele.refresh_from_db()
    assert modele.name == "Mon modèle"
    assert "Contenu en cours" not in modele.content

    # The wizard is still on the last step and can be completed
    response = client.post(
        url,
        {"2-content": "<p>Contenu final</p>", "update_modele-current_step": 2},
    )
    assert response.status_code == 302
    modele.refresh_from_db()
    assert modele.content == "<p>Contenu final</p>"


def test_preview_while_creating_at_header_step(client, render_pdf):
    url = reverse(
        "notification:modele-creer",
        kwargs={"modele_type": GeneratedDocument.Type.ARRETE, "dotation": "DETR"},
    )
    client.post(
        url,
        {
            "0-name": "Nouveau modèle",
            "0-description": "Desc",
            "create_model_document_wizard-current_step": 0,
        },
    )

    response = client.post(
        url,
        {
            "1-logo": SimpleUploadedFile("logo.png", b"png", content_type="image/png"),
            "1-logo_alt_text": "Alt",
            "1-top_right_text": "En-tête",
            "create_model_document_wizard-current_step": 1,
            "preview": "1",
        },
    )

    assert response.status_code == 200
    kwargs = render_pdf.call_args.kwargs
    assert kwargs["logo"].startswith("data:image/png;base64,")
    assert kwargs["top_right_text"] == "En-tête"
    assert "Le contenu du modèle apparaîtra ici." in kwargs["content"]
