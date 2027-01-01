"""
Prévisualisation d'un modèle de document avec des données fictives.

Le faux projet a la même forme que les chemins utilisés par `MENTIONS`, si bien
que l'aperçu passe par la même mise en forme que les documents réellement générés.
Les valeurs sont tirées au hasard à chaque appel pour tester plusieurs cas.
"""

import datetime
import random
from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace

from django.utils import timezone

from dn.sync.models import FormeJuridique
from gsl.notification.utils import logo_data_uri, render_pdf, replace_mentions_in_html

PREVIEW_WATERMARK = "EXEMPLE"
DEFAULT_PREVIEW_CONTENT = "<p>Le contenu du modèle apparaîtra ici.</p>"


def render_modele_preview_pdf(
    *,
    title: str,
    logo,
    logo_alt_text: str,
    top_right_text: str,
    content: str,
) -> bytes:
    content = replace_mentions_in_html(
        content or DEFAULT_PREVIEW_CONTENT, fake_enveloppe_projet()
    )
    return render_pdf(
        doc_title=f"Aperçu – {title}",
        logo=logo_data_uri(logo),
        alt_logo=logo_alt_text or "",
        top_right_text=top_right_text or "",
        content=content,
        watermark=PREVIEW_WATERMARK,
    )


def fake_enveloppe_projet(rng: random.Random | None = None) -> SimpleNamespace:
    rng = rng or random.Random()
    demandeur = _fake_demandeur(rng)
    cout_total, assiette, montant = _fake_montants(rng)
    date_depot = _fake_date(rng, days_ago=(30, 365))
    date_debut = date_depot.date() + datetime.timedelta(days=rng.randint(30, 180))
    date_achevement = date_debut + datetime.timedelta(days=rng.randint(90, 720))
    est_commune = demandeur.forme_juridique_id == FormeJuridique.COMMUNE

    return SimpleNamespace(
        dossier_ds=SimpleNamespace(
            ds_number=rng.randint(10_000_000, 30_000_000),
            ds_date_depot=date_depot,
            ds_demandeur=demandeur,
            projet_intitule=rng.choice(PROJETS_INTITULES),
            finance_cout_total=cout_total,
            date_debut=date_debut,
            date_achevement=date_achevement,
            porteur_de_projet_civilite=rng.choice(["M.", "Mme"]),
            porteur_de_projet_fonction=(
                "Maire" if est_commune else rng.choice(FONCTIONS_EPCI)
            ),
            porteur_de_projet_prenom=rng.choice(PRENOMS),
            porteur_de_projet_nom=rng.choice(NOMS),
        ),
        projet=SimpleNamespace(
            perimetre=SimpleNamespace(
                departement=SimpleNamespace(name=rng.choice(DEPARTEMENTS))
            ),
            comment_1=_maybe(rng, rng.choice(COMMENTAIRES)),
            comment_2=_maybe(rng, rng.choice(COMMENTAIRES)),
            comment_3=_maybe(rng, rng.choice(COMMENTAIRES)),
        ),
        assiette=assiette,
        montant=montant,
        taux_retenu=(montant / assiette * 100).quantize(Decimal("0.001")),
        ej=_maybe(rng, str(rng.randint(2_100_000_000, 2_199_999_999)), default=""),
        enveloppe=SimpleNamespace(annee=timezone.now().year),
    )


@dataclass
class FakeDemandeur:
    raison_sociale: str
    siret: str
    forme_juridique_id: str
    address: SimpleNamespace

    def __str__(self):
        return self.raison_sociale


def _fake_demandeur(rng: random.Random) -> FakeDemandeur:
    commune = SimpleNamespace(name=rng.choice(COMMUNES))
    code_postal = f"{rng.randint(1, 95):02d}{rng.randint(0, 999):03d}"
    rue = f"{rng.randint(1, 120)} {rng.choice(RUES)}"
    address = SimpleNamespace(
        commune=commune, two_lines=f"{rue}\n{code_postal} {commune.name}"
    )
    siret = "".join(str(rng.randint(0, 9)) for _ in range(14))
    if rng.random() < 0.6:
        return FakeDemandeur(
            raison_sociale=f"COMMUNE DE {commune.name.upper()}",
            siret=siret,
            forme_juridique_id=FormeJuridique.COMMUNE,
            address=address,
        )
    forme_juridique, raison_sociale = rng.choice(GROUPEMENTS)
    return FakeDemandeur(
        raison_sociale=raison_sociale,
        siret=siret,
        forme_juridique_id=forme_juridique,
        address=address,
    )


def _fake_montants(rng: random.Random) -> tuple[Decimal, Decimal, Decimal]:
    cout_total = Decimal(rng.randint(20_000, 3_000_000))
    if rng.random() < 0.5:
        cout_total += Decimal(rng.randint(1, 99)) / 100
    assiette = (cout_total * Decimal(rng.uniform(0.6, 1))).quantize(Decimal("0.01"))
    montant = (assiette * Decimal(rng.uniform(0.2, 0.8))).quantize(Decimal("1"))
    return cout_total, assiette, montant


def _fake_date(rng: random.Random, days_ago: tuple[int, int]) -> datetime.datetime:
    return timezone.now() - datetime.timedelta(days=rng.randint(*days_ago))


def _maybe(rng: random.Random, value, default=None, probability=0.6):
    return value if rng.random() < probability else default


COMMUNES = [
    "Barran",
    "Aure",
    "Écromagny",
    "Hagetmau",
    "Le Cailar",
    "Les Cresnays",
    "La Neuville-sur-Essonne",
    "L'Épine-aux-Bois",
    "Saint-Martin-de-Ré",
    "Vic-Fezensac",
]

GROUPEMENTS = [
    (FormeJuridique.COMMUNAUTE_DE_COMMUNES, "COMMUNAUTE DE COMMUNES DU VAL DE SAONE"),
    (FormeJuridique.COMMUNAUTE_D_AGGLOMERATION, "AGGLOMERATION DU GRAND AUCH"),
    (FormeJuridique.SIVOM, "SIVOM DE LA VALLEE DE L'ADOUR"),
    (FormeJuridique.SYNDICAT_MIXTE_FERME, "SYNDICAT MIXTE DES EAUX DU PAYS BASQUE"),
    (FormeJuridique.PETR, "PETR DU PAYS D'ARMAGNAC"),
]

FONCTIONS_EPCI = ["Président de l'EPCI", "Président", "Vice-président"]

PRENOMS = ["Camille", "Dominique", "Claude", "Jeanne", "Pierre", "Fatima", "Yann"]

NOMS = ["Martin", "Bernard", "Dubois", "Lefèvre", "N'Diaye", "Le Gall", "Moreau"]

DEPARTEMENTS = ["Gers", "Landes", "Côte-d'Or", "Hautes-Pyrénées", "Bas-Rhin", "Ain"]

RUES = ["rue de la Mairie", "place de l'Église", "avenue de la République"]

PROJETS_INTITULES = [
    "Rénovation énergétique de l'école primaire",
    "Réhabilitation de la salle des fêtes",
    "Aménagement d'une voie verte entre le bourg et la gare",
    "Construction d'une maison de santé pluriprofessionnelle",
    "Mise en accessibilité de la mairie et de ses abords",
    "Remplacement de l'éclairage public par des luminaires LED",
]

COMMENTAIRES = [
    "<p>Projet prioritaire au titre de la transition écologique.</p>",
    "<p>Le versement est conditionné à la production des factures acquittées.</p>",
    "<p>Opération inscrite au contrat de relance et de transition écologique.</p>",
]
