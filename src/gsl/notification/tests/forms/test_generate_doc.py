import pytest
from django.utils import timezone

from dn.sync.models import Dotation
from gsl.core.tests.factories import CollegueFactory, PerimetreRegionalFactory
from gsl.notification.forms.generate_doc import GenerateDotationsDocumentsForm
from gsl.notification.models import GeneratedDocument
from gsl.notification.tests.factories import (
    ArreteFactory,
    ModeleArreteFactory,
    ModeleLettreNotificationFactory,
)
from gsl.programmation.tests.factories import DetrEnveloppeFactory, DsilEnveloppeFactory
from gsl.projet.constants import ProjetStatus
from gsl.projet.tests.factories import EnveloppeProjetFactory, ProjetFactory

# GenerateDotationsDocumentsForm -------------------------------------


def _make_accepted_enveloppe_projet(dotation, projet=None):
    return EnveloppeProjetFactory(
        projet=projet or ProjetFactory(),
        dotation=dotation,
        status=ProjetStatus.ACCEPTED,
    )


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_only_lists_accepted_dotations():
    projet = ProjetFactory()
    EnveloppeProjetFactory(
        projet=projet, dotation=Dotation.DSIL, status=ProjetStatus.PROCESSING
    )
    detr = _make_accepted_enveloppe_projet(Dotation.DETR, projet=projet)
    user = CollegueFactory()

    form = GenerateDotationsDocumentsForm(projet=projet, user=user)

    assert list(form.enveloppe_projet_fields.keys()) == [detr.pk]


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_has_no_detr_field_for_regional_user():
    user = CollegueFactory(perimetre=PerimetreRegionalFactory())
    projet = ProjetFactory()
    detr = _make_accepted_enveloppe_projet(Dotation.DETR, projet=projet)
    dsil = _make_accepted_enveloppe_projet(Dotation.DSIL, projet=projet)

    data = {
        f"skip_arrete_{dsil.pk}": "on",
        f"skip_lettre_{dsil.pk}": "on",
    }
    form = GenerateDotationsDocumentsForm(data, projet=projet, user=user)

    assert form.enveloppe_projet_fields[detr.pk]["fields"] == {}
    assert set(form.enveloppe_projet_fields[dsil.pk]["fields"]) == {
        GeneratedDocument.Type.ARRETE,
        GeneratedDocument.Type.LETTRE,
    }
    assert f"modele_arrete_{detr.pk}" not in form.fields
    assert form.is_valid(), form.errors


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_requires_modele_unless_skipped():
    user = CollegueFactory()
    enveloppe_projet = _make_accepted_enveloppe_projet(Dotation.DETR)
    projet = enveloppe_projet.projet
    ModeleArreteFactory(dotation=Dotation.DETR, perimetre=user.perimetre)
    ModeleLettreNotificationFactory(dotation=Dotation.DETR, perimetre=user.perimetre)

    form = GenerateDotationsDocumentsForm({}, projet=projet, user=user)

    assert not form.is_valid()
    assert f"modele_arrete_{enveloppe_projet.pk}" in form.errors
    assert f"modele_lettre_{enveloppe_projet.pk}" in form.errors


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_forces_skip_when_no_modele():
    user = CollegueFactory()
    enveloppe_projet = _make_accepted_enveloppe_projet(Dotation.DETR)
    projet = enveloppe_projet.projet

    form = GenerateDotationsDocumentsForm({}, projet=projet, user=user)

    fields = form.enveloppe_projet_fields[enveloppe_projet.pk]["fields"]
    assert fields[GeneratedDocument.Type.ARRETE]["has_modele"] is False
    assert fields[GeneratedDocument.Type.LETTRE]["has_modele"] is False
    assert form.fields[f"skip_arrete_{enveloppe_projet.pk}"].disabled
    assert form.fields[f"skip_lettre_{enveloppe_projet.pk}"].disabled

    assert form.is_valid(), form.errors
    assert form.cleaned_data[f"skip_arrete_{enveloppe_projet.pk}"] is True
    assert form.cleaned_data[f"skip_lettre_{enveloppe_projet.pk}"] is True


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_skip_does_not_require_modele():
    user = CollegueFactory()
    enveloppe_projet = _make_accepted_enveloppe_projet(Dotation.DETR)
    projet = enveloppe_projet.projet

    data = {
        f"skip_arrete_{enveloppe_projet.pk}": "on",
        f"skip_lettre_{enveloppe_projet.pk}": "on",
    }
    form = GenerateDotationsDocumentsForm(data, projet=projet, user=user)

    assert form.is_valid(), form.errors


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_creates_documents():
    user = CollegueFactory()
    enveloppe_projet = _make_accepted_enveloppe_projet(Dotation.DETR)
    projet = enveloppe_projet.projet
    modele_arrete = ModeleArreteFactory(
        dotation=Dotation.DETR, perimetre=user.perimetre
    )
    modele_lettre = ModeleLettreNotificationFactory(
        dotation=Dotation.DETR, perimetre=user.perimetre
    )

    data = {
        f"modele_arrete_{enveloppe_projet.pk}": modele_arrete.id,
        f"modele_lettre_{enveloppe_projet.pk}": modele_lettre.id,
    }
    form = GenerateDotationsDocumentsForm(data, projet=projet, user=user)
    assert form.is_valid(), form.errors
    documents = form.save()

    assert len(documents) == 2
    arrete = enveloppe_projet.generated_document(GeneratedDocument.Type.ARRETE)
    lettre = enveloppe_projet.generated_document(GeneratedDocument.Type.LETTRE)
    assert arrete.modele == modele_arrete
    assert arrete.created_by == user
    assert lettre.modele == modele_lettre


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_skip_prevents_creation():
    user = CollegueFactory()
    enveloppe_projet = _make_accepted_enveloppe_projet(Dotation.DETR)
    projet = enveloppe_projet.projet
    modele_arrete = ModeleArreteFactory(
        dotation=Dotation.DETR, perimetre=user.perimetre
    )

    data = {
        f"modele_arrete_{enveloppe_projet.pk}": modele_arrete.id,
        f"skip_lettre_{enveloppe_projet.pk}": "on",
    }
    form = GenerateDotationsDocumentsForm(data, projet=projet, user=user)
    assert form.is_valid(), form.errors
    form.save()

    assert {doc.type for doc in enveloppe_projet.generated_documents.all()} == {
        GeneratedDocument.Type.ARRETE
    }


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_overwrites_existing_document():
    user = CollegueFactory()
    enveloppe_projet = _make_accepted_enveloppe_projet(Dotation.DETR)
    old_modele = ModeleArreteFactory(dotation=Dotation.DETR, perimetre=user.perimetre)
    existing = ArreteFactory(enveloppe_projet=enveloppe_projet, modele=old_modele)
    projet = enveloppe_projet.projet
    new_modele = ModeleArreteFactory(dotation=Dotation.DETR, perimetre=user.perimetre)
    modele_lettre = ModeleLettreNotificationFactory(
        dotation=Dotation.DETR, perimetre=user.perimetre
    )

    data = {
        f"modele_arrete_{enveloppe_projet.pk}": new_modele.id,
        f"modele_lettre_{enveloppe_projet.pk}": modele_lettre.id,
    }
    form = GenerateDotationsDocumentsForm(data, projet=projet, user=user)
    assert form.is_valid(), form.errors
    form.save()

    arretes = enveloppe_projet.generated_documents.filter(
        type=GeneratedDocument.Type.ARRETE
    )
    assert arretes.count() == 1
    assert arretes.get().pk != existing.pk
    assert arretes.get().modele == new_modele


@pytest.mark.django_db
def test_generate_accepted_dotations_documents_form_hide_qr_code_propagates():
    user = CollegueFactory()
    enveloppe_projet = _make_accepted_enveloppe_projet(Dotation.DETR)
    projet = enveloppe_projet.projet
    modele_arrete = ModeleArreteFactory(
        dotation=Dotation.DETR, perimetre=user.perimetre
    )
    modele_lettre = ModeleLettreNotificationFactory(
        dotation=Dotation.DETR, perimetre=user.perimetre
    )

    data = {
        f"modele_arrete_{enveloppe_projet.pk}": modele_arrete.id,
        f"modele_lettre_{enveloppe_projet.pk}": modele_lettre.id,
        "hide_qr_code": "on",
    }
    form = GenerateDotationsDocumentsForm(data, projet=projet, user=user)
    assert form.is_valid(), form.errors
    form.save()

    documents = GeneratedDocument.objects.filter(enveloppe_projet=enveloppe_projet)
    assert documents.count() == 2
    assert not documents.filter(with_qr_code=True).exists()


@pytest.mark.django_db
def test_generate_dotations_documents_form_lists_every_campagne_not_notified():
    projet = ProjetFactory()
    EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=projet.perimetre, annee=2026),
        notified_at=timezone.now(),
    )
    dsil_2026 = EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DsilEnveloppeFactory(perimetre=projet.perimetre, annee=2026),
    )
    detr_2027 = EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.REFUSED,
        enveloppe=DetrEnveloppeFactory(perimetre=projet.perimetre, annee=2027),
    )

    form = GenerateDotationsDocumentsForm(projet=projet, user=CollegueFactory())

    assert form.treated_enveloppe_projets == [detr_2027, dsil_2026]
    assert list(form.enveloppe_projet_fields) == [detr_2027.pk, dsil_2026.pk]


@pytest.mark.django_db
def test_generate_dotations_documents_form_has_distinct_fields_per_campagne():
    user = CollegueFactory()
    projet = ProjetFactory()
    detr_2026 = EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=projet.perimetre, annee=2026),
    )
    detr_2027 = EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=projet.perimetre, annee=2027),
    )
    modele_arrete = ModeleArreteFactory(
        dotation=Dotation.DETR, perimetre=user.perimetre
    )
    ModeleLettreNotificationFactory(dotation=Dotation.DETR, perimetre=user.perimetre)

    data = {
        f"modele_arrete_{detr_2026.pk}": modele_arrete.id,
        f"skip_lettre_{detr_2026.pk}": "on",
        f"skip_arrete_{detr_2027.pk}": "on",
        f"skip_lettre_{detr_2027.pk}": "on",
    }
    form = GenerateDotationsDocumentsForm(data, projet=projet, user=user)
    assert form.is_valid(), form.errors
    form.save()

    assert detr_2026.generated_document(GeneratedDocument.Type.ARRETE)
    assert not detr_2027.generated_documents.exists()


@pytest.mark.django_db
def test_generate_dotations_documents_form_ignores_non_courant_enveloppe_projets():
    projet = ProjetFactory()
    courant = EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DetrEnveloppeFactory(perimetre=projet.perimetre, annee=2026),
    )
    EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=courant.enveloppe,
        is_courant=False,
    )
    EnveloppeProjetFactory(
        projet=projet,
        status=ProjetStatus.ACCEPTED,
        enveloppe=DsilEnveloppeFactory(perimetre=projet.perimetre, annee=2027),
        is_courant=False,
    )

    form = GenerateDotationsDocumentsForm(projet=projet, user=CollegueFactory())

    assert form.treated_enveloppe_projets == [courant]
    assert list(form.enveloppe_projet_fields) == [courant.pk]
