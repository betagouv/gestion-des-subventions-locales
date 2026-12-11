import csv
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db.models import Exists, F, Max, OuterRef, Subquery, Sum
from django.utils import timezone

from gsl.chorus.models import (
    TV_COMMANDE_ACHAT,
    TYPE_MONTANT_AJUSTEMENT,
    TYPE_MONTANT_REDUCTION,
    SuiviFinancier,
)
from gsl.core.campagne import CAMPAGNES, default_campagne
from gsl.projet.constants import ProjetStatus
from gsl.projet.models import EnveloppeProjet

DAYS_PER_MONTH = 365.25 / 12

CSV_HEADERS = (
    "departement",
    "nom",
    "acceptes",
    "dans_chorus",
    "payes",
    "pct_payes",
    "mediane_jours",
    "q1_jours",
    "q3_jours",
    "mediane_depot_programmation",
    "mediane_programmation_paiement",
    "ej_soldes",
    "mediane_depot_solde",
    "ej_clos_sans_paiement",
)


@dataclass
class DotationPaiement:
    departement: str
    nom_departement: str
    depot: date
    programmation: date
    dans_chorus: bool
    reste: Decimal | None
    premiere_facture: date | None
    derniere_facture: date | None
    ajuste: bool

    @property
    def solde(self):
        return self.reste == 0 and self.premiere_facture is not None

    @property
    def clos_sans_paiement(self):
        return self.reste == 0 and self.premiere_facture is None and self.ajuste


@dataclass
class Quartiles:
    q1: float | None = None
    median: float | None = None
    q3: float | None = None

    @classmethod
    def of(cls, values):
        if not values:
            return cls()
        return cls(*statistics.quantiles(values, n=4, method="inclusive"))


@dataclass
class Indicateurs:
    acceptes: int
    dans_chorus: int
    payes: int
    soldes: int
    clos_sans_paiement: int
    delais_depot_paiement: list[int]
    delais_depot_programmation: list[int]
    delais_programmation_paiement: list[int]
    delais_depot_solde: list[int]

    @classmethod
    def of(cls, dotations):
        payes = [dotation for dotation in dotations if dotation.premiere_facture]
        soldes = [dotation for dotation in dotations if dotation.solde]
        return cls(
            acceptes=len(dotations),
            dans_chorus=sum(dotation.dans_chorus for dotation in dotations),
            payes=len(payes),
            soldes=len(soldes),
            clos_sans_paiement=sum(d.clos_sans_paiement for d in dotations),
            delais_depot_paiement=[(d.premiere_facture - d.depot).days for d in payes],
            delais_depot_programmation=[
                (d.programmation - d.depot).days for d in dotations
            ],
            delais_programmation_paiement=[
                (d.premiere_facture - d.programmation).days for d in payes
            ],
            delais_depot_solde=[(d.derniere_facture - d.depot).days for d in soldes],
        )

    @property
    def pct_payes(self):
        return round(100 * self.payes / self.acceptes, 1) if self.acceptes else None

    def as_csv_row(self):
        paiement = Quartiles.of(self.delais_depot_paiement)
        return (
            self.acceptes,
            self.dans_chorus,
            self.payes,
            self.pct_payes,
            paiement.median,
            paiement.q1,
            paiement.q3,
            Quartiles.of(self.delais_depot_programmation).median,
            Quartiles.of(self.delais_programmation_paiement).median,
            self.soldes,
            Quartiles.of(self.delais_depot_solde).median,
            self.clos_sans_paiement,
        )


def dotations_acceptees(campagne):
    """Each dotation accepted on the campagne, followed in Chorus through its EJ."""
    commande = SuiviFinancier.objects.filter(ej=OuterRef("ej"), tv=TV_COMMANDE_ACHAT)
    reste = commande.order_by().values("ej").annotate(total=Sum("montant"))
    # Each invoice entered against the EJ reduces it, on its payment day or so.
    factures = commande.filter(
        type_montant=TYPE_MONTANT_REDUCTION,
        montant__lt=0,
        date_transaction__isnull=False,
    ).values("date_transaction")
    rows = (
        EnveloppeProjet.objects.for_campagne(campagne)
        .filter(status=ProjetStatus.ACCEPTED)
        .annotate(
            dans_chorus=Exists(commande),
            reste=Subquery(reste.values("total")),
            premiere_facture=Subquery(factures.order_by("date_transaction")[:1]),
            derniere_facture=Subquery(factures.order_by("-date_transaction")[:1]),
            ajuste=Exists(commande.filter(type_montant=TYPE_MONTANT_AJUSTEMENT)),
        )
        .values(
            "dans_chorus",
            "reste",
            "premiere_facture",
            "derniere_facture",
            "ajuste",
            departement=F("projet__dossier_ds__perimetre__departement__insee_code"),
            nom_departement=F("projet__dossier_ds__perimetre__departement__name"),
            depot=F("projet__dossier_ds__ds_date_depot"),
            programmation=F("date_programmation"),
        )
    )
    for row in rows:
        dates = {
            name: timezone.localdate(row[name]) for name in ("depot", "programmation")
        }
        yield DotationPaiement(**(row | dates))


def by_departement(dotations):
    grouped = defaultdict(list)
    for dotation in dotations:
        grouped[(dotation.departement, dotation.nom_departement)].append(dotation)
    return grouped


class Command(BaseCommand):
    """
    uv run python manage.py delais_paiement delais.csv [--campagne 2026]
    """

    help = (
        "Délais de paiement et de solde des dotations acceptées, suivies dans "
        "Chorus par leur EJ, par département (CSV dans le fichier, récapitulatif "
        "national à l'écran)."
    )

    def add_arguments(self, parser):
        parser.add_argument("output", help="Chemin du fichier CSV à écrire")
        parser.add_argument(
            "--campagne",
            type=int,
            choices=CAMPAGNES,
            default=default_campagne(),
            help="Année de campagne (par défaut : la campagne en cours).",
        )

    def handle(self, *args, **options):
        campagne = options["campagne"]
        dotations = list(dotations_acceptees(campagne))

        with open(options["output"], "w", newline="", encoding="utf-8") as output:
            writer = csv.writer(output)
            writer.writerow(CSV_HEADERS)
            for departement, its_dotations in sorted(by_departement(dotations).items()):
                indicateurs = Indicateurs.of(its_dotations)
                writer.writerow((*departement, *indicateurs.as_csv_row()))

        self.write_summary(campagne, Indicateurs.of(dotations))
        self.stdout.write(self.style.SUCCESS(f"CSV écrit dans {options['output']}"))

    def write_summary(self, campagne, summary):
        chorus_date = SuiviFinancier.objects.aggregate(Max("date_transaction"))[
            "date_transaction__max"
        ]
        lines = [
            f"Campagne {campagne} — données Chorus au {chorus_date or 'n/a'}",
            f"Dotations acceptées : {summary.acceptes}",
            f"EJ trouvés dans Chorus : {summary.dans_chorus}",
            f"Avec au moins un paiement : {summary.payes} "
            f"({summary.pct_payes} % des acceptées)",
        ]
        delais = summary.delais_depot_paiement
        if delais:
            paiement = Quartiles.of(delais)
            lines += [
                f"Médiane dépôt → premier paiement : {format_days(paiement.median)}",
                f"Moitié des dotations entre {format_days(paiement.q1)} "
                f"et {format_days(paiement.q3)}",
                f"Extrêmes : {format_days(min(delais))} et {format_days(max(delais))}",
            ]
        lines.append(f"EJ soldés : {summary.soldes}")
        if summary.delais_depot_solde:
            solde = Quartiles.of(summary.delais_depot_solde)
            lines.append(f"Médiane dépôt → solde : {format_days(solde.median)}")
        lines.append(f"EJ clos sans paiement : {summary.clos_sans_paiement}")
        for line in lines:
            self.stdout.write(line)


def format_days(days):
    return f"{days:g} j ({days / DAYS_PER_MONTH:.1f} mois)"
