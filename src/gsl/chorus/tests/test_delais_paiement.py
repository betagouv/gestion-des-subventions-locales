import csv
from datetime import UTC, date, datetime
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command

from dn.sync.models import Dotation
from dn.sync.tests.factories import DossierFactory
from gsl.core.campagne import default_campagne
from gsl.core.tests.factories import DepartementFactory, PerimetreDepartementalFactory
from gsl.programmation.tests.factories import DetrEnveloppeFactory
from gsl.projet.constants import ProjetStatus
from gsl.projet.tests.factories import EnveloppeProjetFactory, ProjetFactory

from ..models import TV_COMMANDE_ACHAT, SuiviFinancier

pytestmark = pytest.mark.django_db

DEPOSITED_ON = datetime(2026, 1, 10, 12, tzinfo=UTC)


def at_noon(day):
    return datetime(day.year, day.month, day.day, 12, tzinfo=UTC)


def projet_in(departement):
    perimetre = PerimetreDepartementalFactory(departement=departement)
    dossier = DossierFactory(perimetre=perimetre, ds_date_depot=DEPOSITED_ON)
    return ProjetFactory(dossier_ds=dossier)


def accept(projet, dotation, programmed_on, **kwargs):
    return EnveloppeProjetFactory(
        projet=projet,
        dotation=dotation,
        status=ProjetStatus.ACCEPTED,
        date_programmation=at_noon(programmed_on),
        **kwargs,
    )


def commande_line(ej, type_montant, montant, on):
    return SuiviFinancier.objects.create(
        ej=ej,
        tv=TV_COMMANDE_ACHAT,
        dotation=Dotation.DETR,
        montant=Decimal(montant),
        date_transaction=on,
        type_montant=type_montant,
    )


def run(tmp_path, *args):
    output = tmp_path / "delais.csv"
    stdout = StringIO()
    call_command("delais_paiement", str(output), *args, stdout=stdout)
    with output.open(newline="", encoding="utf-8") as csv_file:
        rows = list(csv.DictReader(csv_file))
    return rows, stdout.getvalue()


def test_csv_has_one_row_per_departement_with_its_delays(tmp_path):
    doubs = DepartementFactory(insee_code="25", name="Doubs")
    haute_saone = DepartementFactory(insee_code="70", name="Haute-Saône")

    accept(projet_in(doubs), Dotation.DETR, date(2026, 3, 1), ej="2100000001")
    commande_line("2100000001", "0100", "1000", date(2026, 3, 5))
    commande_line("2100000001", "0200", "-600", date(2026, 4, 20))
    commande_line("2100000001", "0200", "-400", date(2026, 5, 11))

    accept(projet_in(doubs), Dotation.DETR, date(2026, 3, 1), ej="2100000002")
    commande_line("2100000002", "0100", "1000", date(2026, 3, 5))

    accept(projet_in(doubs), Dotation.DETR, date(2026, 3, 1))

    double_dotation = projet_in(doubs)
    accept(double_dotation, Dotation.DETR, date(2026, 3, 1), ej="2100000003")
    commande_line("2100000003", "0100", "1000", date(2026, 3, 5))
    commande_line("2100000003", "0200", "-400", date(2026, 6, 18))
    accept(double_dotation, Dotation.DSIL, date(2026, 2, 1), ej="2100000004")
    commande_line("2100000004", "0100", "1000", date(2026, 2, 5))
    commande_line("2100000004", "0500", "-1000", date(2026, 6, 1))

    accept(projet_in(haute_saone), Dotation.DETR, date(2026, 3, 1), ej="2100000005")
    commande_line("2100000005", "0100", "1000", date(2026, 3, 5))
    commande_line("2100000005", "0200", "-1000", date(2026, 4, 20))

    rows, _ = run(tmp_path)

    assert [row["departement"] for row in rows] == ["25", "70"]
    assert rows[0] == {
        "departement": "25",
        "nom": "Doubs",
        "acceptes": "5",
        "dans_chorus": "4",
        "payes": "2",
        "pct_payes": "40.0",
        "mediane_jours": "129.5",
        "q1_jours": "114.75",
        "q3_jours": "144.25",
        "mediane_depot_programmation": "50.0",
        "mediane_programmation_paiement": "79.5",
        "ej_soldes": "1",
        "mediane_depot_solde": "121",
        "ej_clos_sans_paiement": "1",
    }


def test_summary_counts_only_accepted_dotations_of_the_campagne(tmp_path):
    departement = DepartementFactory(insee_code="25", name="Doubs")

    accept(projet_in(departement), Dotation.DETR, date(2026, 3, 1), ej="2100000001")
    commande_line("2100000001", "0100", "1000", date(2026, 3, 5))
    commande_line("2100000001", "0200", "-1000", date(2026, 4, 20))

    EnveloppeProjetFactory(
        projet=projet_in(departement),
        dotation=Dotation.DETR,
        status=ProjetStatus.REFUSED,
        ej="2100000002",
    )
    commande_line("2100000002", "0100", "1000", date(2026, 3, 5))
    commande_line("2100000002", "0200", "-1000", date(2026, 4, 20))

    previous_campagne = projet_in(departement)
    accept(
        previous_campagne,
        Dotation.DETR,
        date(2026, 3, 1),
        ej="2100000003",
        enveloppe=DetrEnveloppeFactory(
            perimetre=previous_campagne.dossier_ds.perimetre,
            annee=default_campagne() - 1,
        ),
    )
    commande_line("2100000003", "0100", "1000", date(2026, 3, 5))
    commande_line("2100000003", "0200", "-1000", date(2026, 4, 20))

    _, summary = run(tmp_path)

    assert f"Campagne {default_campagne()} — données Chorus au 2026-04-20" in summary
    assert "Dotations acceptées : 1" in summary
    assert "Avec au moins un paiement : 1 (100.0 % des acceptées)" in summary
    assert "Médiane dépôt → premier paiement : 100 j (3.3 mois)" in summary
    assert "EJ soldés : 1" in summary
    assert "Médiane dépôt → solde : 100 j (3.3 mois)" in summary
