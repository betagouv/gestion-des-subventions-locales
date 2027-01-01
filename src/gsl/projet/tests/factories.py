from datetime import date
from decimal import Decimal
from random import randint

import factory
from django.utils import timezone

from dn.sync.models import Dossier, Dotation
from dn.sync.tests.factories import DossierFactory
from gsl.core.tests.factories import (
    AdresseFactory,
    CollegueFactory,
    DepartementFactory,
)
from gsl.programmation.tests.factories import (
    DetrEnveloppeFactory,
    DsilEnveloppeFactory,
)

from ..constants import ProjetStatus
from ..models import EnveloppeProjet, Projet, ProjetNote


class ProjetFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Projet

    dossier_ds = factory.SubFactory(DossierFactory)
    address = factory.SubFactory(AdresseFactory)
    departement = factory.SubFactory(DepartementFactory)


class SubmittedProjetFactory(ProjetFactory):
    dossier_ds = factory.SubFactory(
        DossierFactory,
        ds_state=factory.fuzzy.FuzzyChoice(
            (Dossier.State.EN_CONSTRUCTION, Dossier.State.EN_INSTRUCTION)
        ),
    )


class ProcessedProjetFactory(ProjetFactory):
    dossier_ds = factory.SubFactory(
        DossierFactory,
        ds_state=factory.fuzzy.FuzzyChoice(
            (Dossier.State.ACCEPTE, Dossier.State.REFUSE, Dossier.State.SANS_SUITE)
        ),
    )


def _default_enveloppe(obj):
    """On the projet's own perimetre, the one spelling that always satisfies
    `contains_or_equal` whatever level that perimetre sits at."""
    perimetre = obj.projet.dossier_ds.perimetre
    if obj.dotation == Dotation.DETR:
        enveloppe = DetrEnveloppeFactory(perimetre=perimetre, annee=obj.annee)
    else:
        enveloppe = DsilEnveloppeFactory(perimetre=perimetre, annee=obj.annee)
    return enveloppe.delegation_root


def _default_montant(obj):
    if obj.status != ProjetStatus.ACCEPTED:
        return None
    ceiling = obj.assiette or obj.projet.dossier_ds.finance_cout_total
    return Decimal(randint(0, int(ceiling))) if ceiling else Decimal(randint(1, 99_999))


class EnveloppeProjetFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = EnveloppeProjet
        django_get_or_create = ("projet", "enveloppe")

    class Params:
        dotation = factory.fuzzy.FuzzyChoice(Dotation.values)
        annee = factory.LazyFunction(lambda: date.today().year)

    projet = factory.SubFactory(ProjetFactory)
    status = factory.fuzzy.FuzzyChoice(ProjetStatus.values)
    detr_avis_commission = factory.Faker("boolean")
    assiette = None

    enveloppe = factory.LazyAttribute(_default_enveloppe)

    # A CheckConstraint ties both to the status, so overriding one alone fails.
    montant = factory.LazyAttribute(_default_montant)
    date_programmation = factory.LazyAttribute(
        lambda o: None if o.status == ProjetStatus.PROCESSING else timezone.now()
    )
    date_changement_statut = factory.LazyAttribute(
        lambda o: o.date_programmation or timezone.now()
    )


class DetrProjetFactory(EnveloppeProjetFactory):
    class Params:
        dotation = Dotation.DETR


class DsilProjetFactory(EnveloppeProjetFactory):
    class Params:
        dotation = Dotation.DSIL


class ProjetNoteFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = ProjetNote

    projet = factory.SubFactory(ProjetFactory)
    title = factory.Faker("sentence", locale="fr_FR")
    content = factory.Faker("text", locale="fr_FR")
    created_by = factory.SubFactory(CollegueFactory)
