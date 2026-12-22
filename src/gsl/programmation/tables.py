from gsl.core.tables import Row, RowDotation, Table
from gsl.programmation import columns as programmation_columns
from gsl.projet.columns import dotation as dotation_columns
from gsl.projet.columns import projet as projet_columns
from gsl.simulation import columns as simulation_columns

PROGRAMMATION_TABLE_COLUMNS = (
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
    dotation_columns.TauxSollicite(),
    dotation_columns.Assiette(),
    dotation_columns.MontantRetenu(),
    dotation_columns.Taux(),
    dotation_columns.Categorie(),
    projet_columns.CompletedDossier(),
    projet_columns.Priority(),
    programmation_columns.Documents(),
    projet_columns.Comment1(),
    projet_columns.Comment2(),
    projet_columns.Comment3(),
    projet_columns.AnnotationsChampLibre1(),
    projet_columns.AnnotationsChampLibre2(),
    projet_columns.AnnotationsChampLibre3(),
    dotation_columns.Statut(),
    simulation_columns.Notification(),
)


class ProgrammationTable(Table):
    def row(self, enveloppe_projet):
        other_dotations = [
            RowDotation(other_dotation, other=True)
            for other_dotation in enveloppe_projet.other_dotations_in_the_same_campagne
        ]
        return Row(
            self.columns,
            enveloppe_projet.projet,
            [RowDotation(enveloppe_projet), *other_dotations],
        )
