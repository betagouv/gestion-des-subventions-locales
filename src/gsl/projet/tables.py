from operator import attrgetter

from gsl.core.tables import Row, RowDotation, Table
from gsl.projet.columns import dotation as dotation_columns
from gsl.projet.columns import projet as projet_columns

PROJET_TABLE_COLUMNS = (
    projet_columns.DateDepot(),
    projet_columns.Intitule(),
    projet_columns.NumeroDn(),
    projet_columns.Demandeur(),
    projet_columns.Arrondissement(),
    projet_columns.Epci(),
    projet_columns.NomDemandeur(),
    projet_columns.DotationsSollicitees(),
    projet_columns.DateDebutProjet(),
    projet_columns.DateFinProjet(),
    projet_columns.BudgetVertDemandeur(),
    projet_columns.BudgetVertInstructeur(),
    projet_columns.Cofinancements(),
    projet_columns.Zonage(),
    projet_columns.Contractualisation(),
    dotation_columns.Dotation(),
    projet_columns.CoutTotal(),
    projet_columns.MontantSollicite(),
    dotation_columns.Assiette(),
    dotation_columns.MontantRetenu(),
    dotation_columns.Taux(),
    dotation_columns.Categorie(),
    projet_columns.CompletedDossier(),
    projet_columns.Priority(),
    projet_columns.Comment1(),
    projet_columns.Comment2(),
    projet_columns.Comment3(),
    projet_columns.AnnotationsChampLibre1(),
    projet_columns.AnnotationsChampLibre2(),
    projet_columns.AnnotationsChampLibre3(),
    dotation_columns.Statut(),
    dotation_columns.Notification(),
)


class ProjetTable(Table):
    def row(self, projet):
        enveloppe_projets = sorted(
            projet.enveloppeprojet_set.all(), key=attrgetter("dotation")
        )
        return Row(
            self.columns,
            projet,
            [RowDotation(enveloppe_projet) for enveloppe_projet in enveloppe_projets],
        )
