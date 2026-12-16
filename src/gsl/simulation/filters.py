from django.db.models import Case, DecimalField, F, Q, When
from django_filters import (
    MultipleChoiceFilter,
    RangeFilter,
)

from dn.sync.models import (
    CategorieDetr,
    CategorieDsil,
    Cofinancement,
    Dotation,
    ProjetContractualisation,
    ProjetZonage,
)
from gsl.core.models import Perimetre
from gsl.projet.utils.django_filters_custom_widget import (
    CustomCheckboxSelectMultiple,
    CustomSelectWidget,
    DsfrRangeWidget,
)
from gsl.projet.utils.projet_filters import (
    CommonFiltersFields,
    ProjetOrderingFilter,
    make_filter_search,
)
from gsl.projet.utils.utils import order_couples_tuple_by_first_value

from .models import SimulationProjet


class SimulationProjetFilters(CommonFiltersFields):
    dossier_field_prefix = "enveloppe_projet__projet__"

    # Simulations have no "montant retenu" (programmation only); the fixed row
    # surfaces the "montant prévisionnel accordé" in its place.
    fixed_filter_fields = (
        "search",
        "categorie_detr",
        "categorie_dsil",
        "cout",
        "montant_demande",
        "montant_previsionnel",
    )

    def __init__(self, *args, dotation=None, **kwargs):
        super().__init__(*args, **kwargs)

        # Annotated here (not lazily in `qs`) so it's ready both for the
        # notification_status filter and for the `order` OrderingFilter.
        self.queryset = self.queryset.annotate_notification_status().annotate(
            _taux=Case(
                When(
                    enveloppe_projet__assiette__gt=0,
                    then=F("montant") * 100.0 / F("enveloppe_projet__assiette"),
                ),
                When(
                    enveloppe_projet__projet__dossier_ds__finance_cout_total__gt=0,
                    then=F("montant")
                    * 100.0
                    / F("enveloppe_projet__projet__dossier_ds__finance_cout_total"),
                ),
                default=None,
                output_field=DecimalField(),
            )
        )

        if hasattr(self.request, "user") and self.request.user.perimetre:
            perimetre = self.request.user.perimetre
            self.filters["territoire"].queryset = Perimetre.objects.filter(
                Q(id=perimetre.id) | Q(id__in=perimetre.children().values("id"))
            )

        visible_projets = self.queryset.values("enveloppe_projet__projet")

        if dotation == Dotation.DETR:
            self.filters["categorie_detr"].queryset = (
                CategorieDetr.objects.active()
                .filter(dossier__projet__in=visible_projets)
                .distinct()
                .order_by("rank")
            )
        else:
            del self.filters["categorie_detr"]

        if dotation == Dotation.DSIL:
            self.filters["categorie_dsil"].queryset = (
                CategorieDsil.objects.active()
                .filter(dossier__projet__in=visible_projets)
                .distinct()
                .order_by("rank", "label")
            )
        else:
            del self.filters["categorie_dsil"]

        visible_dossiers = self.queryset.values("enveloppe_projet__projet__dossier_ds")

        self.filters["cofinancement"].queryset = (
            Cofinancement.objects.filter(dossier__in=visible_dossiers)
            .distinct()
            .order_by("id")
        )

        self.filters["zonage"].queryset = (
            ProjetZonage.objects.filter(dossier__in=visible_dossiers)
            .distinct()
            .order_by("id")
        )

        self.filters["contractualisation"].queryset = (
            ProjetContractualisation.objects.filter(dossier__in=visible_dossiers)
            .distinct()
            .order_by("id")
        )

        simulation_projets = self.queryset
        epci_field = "enveloppe_projet__projet__dossier_ds__porteur_de_projet_epci"

        self.filters["epci"].extra["choices"] = lambda: tuple(
            (epci, epci.split(" - ", 1)[1] if " - " in epci else epci)
            for epci in simulation_projets.values_list(epci_field, flat=True)
            .distinct()
            .order_by(epci_field)
            if epci
        )

    SIMULATION_ORDERING_MAP = {
        "enveloppe_projet__projet__dossier_ds__ds_date_depot": "date",
        "enveloppe_projet__projet__dossier_ds__finance_cout_total": "cout",
        "enveloppe_projet__projet__dossier_ds__ds_demandeur__raison_sociale": "demandeur",
        "enveloppe_projet__projet__dossier_ds__ds_number": "numero_dn",
        "enveloppe_projet__projet__dossier_ds__porteur_de_projet_arrondissement__name": "arrondissement",
        "enveloppe_projet__projet__dossier_ds__porteur_de_projet_nom": "nom_demandeur",
        "enveloppe_projet__projet__dossier_ds__demande_montant": "montant_sollicite",
        "enveloppe_projet__projet__dossier_ds__date_debut": "date_debut",
        "enveloppe_projet__projet__dossier_ds__date_achevement": "date_fin",
        "enveloppe_projet__projet__dossier_ds__porteur_de_projet_epci": "epci",
        "enveloppe_projet__projet__dossier_ds__demande_priorite_dsil_detr": "priorite",
        "montant": "montant_previsionnel",
        "enveloppe_projet__assiette": "assiette",
        "_taux": "taux",
        "_notification_status": "notification",
    }

    ordered_status = (
        SimulationProjet.STATUS_PROCESSING,
        SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED,
        SimulationProjet.STATUS_REFUSED,
        SimulationProjet.STATUS_ACCEPTED,
        SimulationProjet.STATUS_DISMISSED,
    )

    status = MultipleChoiceFilter(
        label="Statut",
        field_name="status",
        choices=order_couples_tuple_by_first_value(
            SimulationProjet.STATUS_CHOICES, ordered_status
        ),
        widget=CustomCheckboxSelectMultiple(placeholder="Tous"),
    )

    montant_previsionnel = RangeFilter(
        label="Montant prévisionnel accordé",
        field_name="montant",
        widget=DsfrRangeWidget(icon="fr-icon-money-euro-box-fill"),
    )

    order = ProjetOrderingFilter(
        fields=SIMULATION_ORDERING_MAP,
        empty_label="Tri",
        widget=CustomSelectWidget,
    )

    filter_search = staticmethod(
        make_filter_search(
            intitule_field="enveloppe_projet__projet__dossier_ds__projet_intitule",
            raison_sociale_field="enveloppe_projet__projet__dossier_ds__ds_demandeur__raison_sociale",
            ds_number_field="enveloppe_projet__projet__dossier_ds__ds_number",
        )
    )

    class Meta:
        model = SimulationProjet
        fields = (
            "search",
            "territoire",
            "epci",
            "categorie_detr",
            "categorie_dsil",
            "porteur",
            "dossier_complet",
            "status",
            "notification_status",
            "cout",
            "montant_demande",
            "montant_previsionnel",
            "budget_vert_demandeur",
            "budget_vert_instructeur",
            "dotation_sollicitee",
            "cofinancement",
            "zonage",
            "contractualisation",
            "date_depot",
            "date_debut",
            "date_achevement",
        )
