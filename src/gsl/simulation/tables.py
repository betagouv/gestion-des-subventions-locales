from gsl.core.tables import Row, RowDotation, Table
from gsl.projet.columns import dotation as dotation_columns
from gsl.projet.columns import projet as projet_columns
from gsl.simulation import columns as simulation_columns

SIMULATION_TABLE_COLUMNS = (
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
    dotation_columns.TauxSollicite(),
    simulation_columns.Assiette(),
    simulation_columns.MontantSimule(),
    simulation_columns.TauxSimule(),
    dotation_columns.Categorie(),
    projet_columns.CompletedDossier(),
    projet_columns.Priority(),
    simulation_columns.Comment1(),
    simulation_columns.Comment2(),
    simulation_columns.Comment3(),
    projet_columns.AnnotationsChampLibre1(),
    projet_columns.AnnotationsChampLibre2(),
    projet_columns.AnnotationsChampLibre3(),
    projet_columns.SeuilCommissionDetr(),
    dotation_columns.AvisCommissionDetr(),
    simulation_columns.StatutSimulation(),
    simulation_columns.Notification(),
)


def columns_for_dotation(dotation):
    return tuple(
        column for column in SIMULATION_TABLE_COLUMNS if dotation in column.dotations
    )


class SimulationTable(Table):
    def row(self, simulation_projet):
        enveloppe_projet = simulation_projet.enveloppe_projet
        other_dotations = [
            RowDotation(
                other_dotation,
                other_dotation.last_updated_simulation_projet,
                other=True,
            )
            for other_dotation in enveloppe_projet.other_dotations_in_the_same_campagne
        ]
        return Row(
            self.columns,
            enveloppe_projet.projet,
            [RowDotation(enveloppe_projet, simulation_projet), *other_dotations],
        )
