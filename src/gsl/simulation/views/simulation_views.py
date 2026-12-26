from datetime import date

import tablib
from django.db.models import Prefetch
from django.http import HttpResponse, QueryDict
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, UpdateView
from django.views.generic.detail import SingleObjectMixin
from django.views.generic.list import ListView
from django_filters.views import FilterView

from dn.sync.models import Demarche, Dotation
from gsl.core.campagne import get_campagne
from gsl.core.matomo import queue_matomo_event
from gsl.core.matomo_constants import (
    MATOMO_ACTION_CREATION_SIMULATION,
    MATOMO_ACTION_EXPORT,
    MATOMO_CATEGORY_SIMULATION,
)
from gsl.core.models import Perimetre
from gsl.core.view_mixins import FilterSkiplinksMixin, NoFeedbackHtmxFormViewMixin
from gsl.programmation.models import Enveloppe
from gsl.projet.models import EnveloppeProjet

from ..filters import SimulationProjetFilters
from ..forms import (
    SimulationColumnsVisibilityForm,
    SimulationForm,
    SimulationRenameForm,
)
from ..models import (
    Simulation,
    SimulationProjet,
)
from ..tables import SimulationTable, columns_for_dotation
from .bulk_status_views import BulkStatusWizard

EXPORT_CONTENT_TYPES = {
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
}


class SimulationListView(ListView):
    model = Simulation
    paginate_by = 10

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = (
            "Mes simulations"  # todo si filtre par année : rappeler l'année ici
        )

        return context

    def get_queryset(self):
        qs = (
            Simulation.objects.visible_for_user(self.request.user)
            .for_campagne(get_campagne())
            .order_by("-created_at")
        )
        qs = qs.select_related(
            "enveloppe",
            "enveloppe__perimetre",
            "enveloppe__perimetre__region",
            "enveloppe__perimetre__departement",
        )

        return qs


class SimulationDetailView(FilterSkiplinksMixin, SingleObjectMixin, FilterView):
    filterset_class = SimulationProjetFilters
    template_name = "gsl_simulation/simulation_detail.html"

    PARAMS_NOT_FILTERS = {"page", "reset_filters"}

    def get_queryset(self):
        return Simulation.objects.visible_for_user(self.request.user).select_related(
            "enveloppe",
            "enveloppe__perimetre",
            "enveloppe__perimetre__region",
            "enveloppe__perimetre__departement",
            "enveloppe__perimetre__arrondissement",
        )

    def _get_filter_params(self):
        return {
            k: v
            for k, v in self.request.GET.lists()
            if k not in self.PARAMS_NOT_FILTERS and any(val != "" for val in v)
        }

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        detail_url = self.object.get_absolute_url()

        if "reset_filters" in request.GET:
            if self.object.filters is not None:
                self.object.filters = None
                self.object.save(update_fields=["filters", "updated_at"])
            return redirect(detail_url)

        filter_params = self._get_filter_params()
        if filter_params:
            if filter_params != self.object.filters:
                self.object.filters = filter_params
                self.object.save(update_fields=["filters", "updated_at"])
        elif self.object.filters:
            params = QueryDict(mutable=True)
            for key, values in self.object.filters.items():
                for value in values:
                    params.appendlist(key, value)
            return redirect(f"{detail_url}?{params.urlencode()}")

        return super().get(request, *args, **kwargs)

    def get_filterset_kwargs(self, filterset_class):
        kwargs = super().get_filterset_kwargs(filterset_class)
        kwargs["queryset"] = self._get_simulation_projet_base_queryset()
        kwargs["dotation"] = self.object.enveloppe.dotation
        return kwargs

    def get_context_data(self, **kwargs):
        simulation = self.object
        context = super().get_context_data(**kwargs)
        aggregates = self.filterset.qs.totals()
        table = SimulationTable(columns_for_dotation(simulation.dotation))
        context.update(
            {
                "simulation": simulation,
                "bulk_status_choices": [
                    status for status, _ in SimulationProjet.STATUS_CHOICES
                ],
                "bulk_status_action": BulkStatusWizard.action,
                "bulk_status_prefix": BulkStatusWizard.prefix_for(
                    simulation.enveloppe.dotation
                ),
                "title": f"{simulation.enveloppe.dotation} {simulation.enveloppe.annee} – {simulation.title}",
                "status_summary": simulation.get_projet_status_summary(),
                "enveloppe": simulation.enveloppe,
                "enveloppes": [simulation.enveloppe],
                "dotations": Dotation.values,
                "current_order": self.request.GET.get("order", ""),
                "columns": table.columns,
                "rows": table.rows(context["object_list"]),
                "aggregates": aggregates,
                "export_types": list(EXPORT_CONTENT_TYPES),
                "matomo_category_simulation": MATOMO_CATEGORY_SIMULATION,
                "matomo_action_export": MATOMO_ACTION_EXPORT,
            }
        )
        if self.object.enveloppe.perimetre:
            context["territoire_choices"] = (
                self.object.enveloppe.perimetre,
                *self.object.enveloppe.perimetre.children(),
            )

        return context

    def _get_simulation_projet_base_queryset(self):
        dossier = "enveloppe_projet__projet__dossier_ds__"
        annotated_enveloppe_projets = (
            EnveloppeProjet.objects.annotate_notification_status().select_related(
                "enveloppe"
            )
        )
        return (
            SimulationProjet.objects.active()
            .filter(simulation=self.object)
            .prefetch_related(
                Prefetch(
                    "enveloppe_projet",
                    queryset=annotated_enveloppe_projets.select_related(
                        "projet__dossier_ds",
                        "projet__address__commune",
                    ),
                ),
                Prefetch(
                    "enveloppe_projet__projet__enveloppeprojet_set",
                    queryset=annotated_enveloppe_projets,
                ),
                "enveloppe_projet__projet__enveloppeprojet_set__simulationprojet_set",
                f"{dossier}demande_categorie_detr",
                f"{dossier}demande_categorie_dsil",
                f"{dossier}porteur_de_projet_arrondissement",
                f"{dossier}ds_demandeur",
                Prefetch(
                    f"{dossier}ds_demarche",
                    queryset=Demarche.objects.defer("raw_ds_data"),
                ),
                f"{dossier}demande_cofinancements",
                f"{dossier}projet_zonage",
                f"{dossier}projet_contractualisation",
            )
        )

    def _get_perimetre(self) -> Perimetre:
        return self.perimetre

    # This method is used to prevent caching of the page
    # This is useful for the row update with htmx
    def render_to_response(self, context, **response_kwargs):
        response = super().render_to_response(context, **response_kwargs)
        response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response["Pragma"] = "no-cache"
        response["Expires"] = "0"
        return response


@method_decorator(require_POST, name="dispatch")
class SimulationDeleteView(DeleteView):
    def get_success_url(self):
        return reverse(
            "simulation:simulation-list", kwargs={"campagne": get_campagne()}
        )

    def get_queryset(self):
        visible_by_user_enveloppes = Enveloppe.objects.for_user(self.request.user)
        return Simulation.objects.filter(
            enveloppe__in=visible_by_user_enveloppes
        ).order_by("-created_at")


class SimulationRenameView(UpdateView):
    form_class = SimulationRenameForm
    template_name = "gsl_simulation/simulation_rename.html"

    def get_queryset(self):
        visible_by_user_enveloppes = Enveloppe.objects.for_user(self.request.user)
        return Simulation.objects.filter(enveloppe__in=visible_by_user_enveloppes)

    def _get_next_url(self):
        next_url = self.request.GET.get("next")
        if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={self.request.get_host()}
        ):
            return next_url
        return None

    def get_success_url(self):
        return self._get_next_url() or self.object.get_absolute_url()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        next_url = self._get_next_url()
        context["title"] = f"Renommer la simulation « {self.object.title} »"
        context["next_url"] = next_url
        return context


class SimulationCreateView(CreateView):
    model = Simulation
    form_class = SimulationForm
    template_name = "gsl_simulation/simulation_form.html"

    def get_success_url(self):
        return reverse(
            "simulation:simulation-list", kwargs={"campagne": get_campagne()}
        )

    def get_form_kwargs(self):
        return {
            "user": self.request.user,
            "campagne": get_campagne(),
            **super().get_form_kwargs(),
        }

    def form_valid(self, form):
        response = super().form_valid(form)
        queue_matomo_event(
            self.request,
            MATOMO_CATEGORY_SIMULATION,
            MATOMO_ACTION_CREATION_SIMULATION,
            self.object.enveloppe.dotation,
        )
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = "Création d'une simulation de programmation"
        return context


class SimulationColumnsVisibilityView(NoFeedbackHtmxFormViewMixin, UpdateView):
    model = Simulation
    form_class = SimulationColumnsVisibilityForm

    def get_queryset(self):
        return Simulation.objects.filter(
            enveloppe__in=Enveloppe.objects.for_user(self.request.user)
        )


class FilteredProjetsExportView(SimulationDetailView):
    def get(self, request, *args, **kwargs):
        export_type = self.kwargs["type"]
        if export_type not in EXPORT_CONTENT_TYPES:
            return HttpResponse("Invalid export type", status=400)

        self.object = self.get_object()
        requested = set(request.GET.getlist("columns"))
        columns = [
            column
            for column in columns_for_dotation(self.object.dotation)
            if not column.hideable or column.css_key in requested
        ]
        dataset = tablib.Dataset(headers=[column.label for column in columns])
        simulation_projets = self.get_filterset(self.filterset_class).qs
        table = SimulationTable(columns)
        for simulation_projet in simulation_projets:
            cells = table.row(simulation_projet).dotations[0].cells
            dataset.append([cell.column.to_export(cell.value) for cell in cells])
        # Spreadsheet apps would run user-typed text starting with "=" as a formula.
        options = {"escape": True} if export_type == "xlsx" else {}
        export_data = dataset.export(export_type, **options)

        response = HttpResponse(
            export_data, content_type=EXPORT_CONTENT_TYPES[export_type]
        )
        response["Content-Disposition"] = (
            f'attachment; filename="{date.today().strftime("%Y-%m-%d")} simulation {self.object.title}.{export_type}"'
        )
        self.object.downloaded_at = timezone.now()
        self.object.save(update_fields=["downloaded_at"])
        return response
