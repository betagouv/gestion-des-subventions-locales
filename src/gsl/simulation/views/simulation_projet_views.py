from urllib.parse import parse_qs, urlparse

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.generic import DetailView, UpdateView
from django.views.generic.edit import BaseUpdateView
from django_htmx.http import (
    HttpResponseClientRedirect,
    trigger_client_event,
)

from dn.sync.exceptions import DsServiceException
from dn.sync.models import Dotation
from gsl.core.decorators import htmx_only
from gsl.core.exceptions import Http404
from gsl.core.matomo import queue_matomo_event
from gsl.core.matomo_constants import (
    MATOMO_ACTION_CHANGEMENT_STATUT,
    MATOMO_ACTION_CHANGEMENT_STATUT_CONFIRME,
    MATOMO_ACTION_CHANGEMENT_STATUT_SANS_NOTIFICATION_DEMANDE_CONFIRMATION,
    MATOMO_ACTION_MODIFICATION_ASSIETTE,
    MATOMO_ACTION_MODIFICATION_MONTANT,
    MATOMO_ACTION_MODIFICATION_MONTANTS,
    MATOMO_ACTION_MODIFICATION_TAUX,
    MATOMO_CATEGORY_PROGRAMMATION,
    MATOMO_CATEGORY_SIMULATION,
)
from gsl.core.templatetags.gsl_filters import euro
from gsl.core.view_mixins import OpenHtmxModalMixin
from gsl.programmation.models import Enveloppe
from gsl.projet.constants import ProjetStatus
from gsl.projet.models import projet_status_from_dotation_statuses

from ..filters import SimulationProjetFilters
from ..forms import (
    AssietteSingleFieldForm,
    CommentSingleFieldForm,
    MontantSingleFieldForm,
    SimulationProjetForm,
    SimulationProjetStatusForm,
    TauxSingleFieldForm,
)
from ..models import (
    SimulationProjet,
    SimulationProjetQuerySet,
)
from ..tables import SimulationTable, columns_for_dotation


class SimulationTableCellEditMixin(UpdateView):
    model = SimulationProjet
    context_object_name = "simu"
    matomo_action: str = ""

    def get_queryset(self):
        return SimulationProjet.objects.active().in_user_perimeter(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def _queue_matomo_event(self, name: str):
        if self.matomo_action:
            queue_matomo_event(
                self.request, MATOMO_CATEGORY_SIMULATION, self.matomo_action, name
            )

    def form_valid(self, form):
        try:
            form.save()
        except DsServiceException as e:
            form.add_error(None, str(e))
            return self.form_invalid(form)
        self.object.refresh_from_db()
        self.object.simulation.save(update_fields=["updated_at"])
        self._queue_matomo_event("valide")
        return self.render_success_partial()

    def form_invalid(self, form):
        self._queue_matomo_event("invalide")
        return super().form_invalid(form)

    def _get_filtered_simulation_projets(self):
        simulation = self.object.simulation
        filterset = SimulationProjetFilters(
            data=self.request.GET or None,
            queryset=SimulationProjet.objects.active().filter(simulation=simulation),
            request=self.request,
            dotation=simulation.dotation,
        )
        return filterset.qs

    def render_success_partial(self):
        totals = self._get_filtered_simulation_projets().totals()
        total_amount_granted = totals["total_amount_granted"]
        table = SimulationTable(columns_for_dotation(self.object.dotation))
        context = {
            "simu": self.object,
            "enveloppe_projet": self.object.enveloppe_projet,
            "projet": self.object.projet,
            "status_summary": self.object.simulation.get_projet_status_summary(),
            "total_amount_granted": total_amount_granted,
            "columns": table.columns,
            "row": table.row(self.object),
            "dotations": Dotation.values,
        }
        # We only update the enveloppe summary line when the project is accepted,
        # as it's the only case when the enveloppe amount can be changed
        if self.object.status == SimulationProjet.STATUS_ACCEPTED:
            context["enveloppe"] = Enveloppe.objects.get(
                pk=self.object.simulation.enveloppe_id
            )

        return render(self.request, "htmx/projet_update.html", context=context)


class EditAssietteView(SimulationTableCellEditMixin):
    form_class = AssietteSingleFieldForm
    template_name = "gsl_simulation/table_cells/edit_forms/_assiette_edit_form.html"
    matomo_action = MATOMO_ACTION_MODIFICATION_ASSIETTE

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.object.enveloppe_projet
        kwargs["simulation_projet"] = self.object
        return kwargs


class EditMontantView(SimulationTableCellEditMixin):
    form_class = MontantSingleFieldForm
    template_name = "gsl_simulation/table_cells/edit_forms/_montant_edit_form.html"
    matomo_action = MATOMO_ACTION_MODIFICATION_MONTANT

    def form_valid(self, form):
        if (
            self.object.status == SimulationProjet.STATUS_ACCEPTED
            and not self.request.POST.get("confirmed")
        ):
            refresh_url = reverse(
                "simulation:refresh-simulation-row", kwargs={"pk": self.object.pk}
            )
            return _render_amount_confirmation_modal(
                self.request, self.object, refresh_url
            )
        return super().form_valid(form)


class EditTauxView(SimulationTableCellEditMixin):
    form_class = TauxSingleFieldForm
    template_name = "gsl_simulation/table_cells/edit_forms/_taux_edit_form.html"
    matomo_action = MATOMO_ACTION_MODIFICATION_TAUX

    def form_valid(self, form):
        if (
            self.object.status == SimulationProjet.STATUS_ACCEPTED
            and not self.request.POST.get("confirmed")
        ):
            refresh_url = reverse(
                "simulation:refresh-simulation-row", kwargs={"pk": self.object.pk}
            )
            return _render_amount_confirmation_modal(
                self.request, self.object, refresh_url
            )
        return super().form_valid(form)


class EditCommentView(SimulationTableCellEditMixin):
    form_class = CommentSingleFieldForm
    template_name = "gsl_simulation/table_cells/edit_forms/_comment_edit_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["instance"] = self.object.projet
        kwargs["comment_number"] = self.kwargs["comment_number"]
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["comment_number"] = self.kwargs["comment_number"]
        return context


class RefreshSimulationRowView(DetailView):
    model = SimulationProjet
    template_name = "includes/_simulation_detail_row.html"

    def get_queryset(self):
        return (
            SimulationProjet.objects.active()
            .in_user_perimeter(self.request.user)
            .select_related(
                "simulation",
                "simulation__enveloppe",
                "enveloppe_projet",
                "enveloppe_projet__projet",
                "enveloppe_projet__projet__dossier_ds",
            )
            .prefetch_related("enveloppe_projet__projet__enveloppeprojet_set")
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        simulation_projet = self.object
        table = SimulationTable(columns_for_dotation(simulation_projet.dotation))
        context.update(
            {
                "simu": simulation_projet,
                "enveloppe_projet": simulation_projet.enveloppe_projet,
                "projet": simulation_projet.projet,
                "columns": table.columns,
                "row": table.row(simulation_projet),
                "dotations": Dotation.values,
                "hx_swap_oob": True,
            }
        )
        return context


def redirect_to_same_page_or_to_simulation_detail_by_default(
    request, simulation_projet
):
    referer = request.headers.get("Referer")
    if referer and url_has_allowed_host_and_scheme(
        referer, allowed_hosts=request.get_host()
    ):
        return redirect(referer)

    return redirect(
        "simulation:simulation-detail", slug=simulation_projet.simulation.slug
    )


@method_decorator(htmx_only, name="dispatch")
class SimulationProjetStatusUpdateView(OpenHtmxModalMixin, UpdateView):
    """
    This form handles status update of a SimulationProjet for all simulation only statys:
    STATUS_PROCESSING, and both STATUS_PROVISIONNALY_*

    Depending on previous status, it can be directly POSTed or GETed to display and
    HTMX confirmation modal. Wether it's a POST or a GET, is handled by
    `gsl.simulation.templatetags.simulation_filters`
    """

    model = SimulationProjet
    form_class = SimulationProjetStatusForm
    template_name = "htmx/go_back_to_simulation_state_modal.html"

    def dispatch(self, request, *args, **kwargs):
        if self.kwargs["status"] not in SimulationProjet.SIMULATION_PENDING_STATUSES:
            raise Http404(user_message="Statut de simulation invalide")
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        return (
            SimulationProjet.objects.active()
            .in_user_perimeter(self.request.user)
            .filter(enveloppe_projet__notified_at__isnull=True)
        )

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["status"] = self.kwargs["status"]
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["new_simulation_status"] = self.kwargs["status"]
        return context

    def get_modal_id(self):
        return f"{self.kwargs['status']}-modal-{self.object.pk}"

    def form_valid(self, form):
        try:
            form.save(user=self.request.user)
            self.object.simulation.save(update_fields=["updated_at"])
            messages.info(
                self.request,
                {
                    SimulationProjet.STATUS_PROVISIONALLY_ACCEPTED: f"La dotation {self.object.enveloppe_projet.dotation} est acceptée provisoirement dans cette simulation.",
                    SimulationProjet.STATUS_PROVISIONALLY_REFUSED: f"La dotation {self.object.enveloppe_projet.dotation} est refusée provisoirement dans cette simulation.",
                    SimulationProjet.STATUS_PROCESSING: f"La demande de financement avec la dotation {self.object.enveloppe_projet.dotation} est bien repassée en traitement.",
                }[self.kwargs["status"]],
                extra_tags=self.kwargs["status"],
            )
            queue_matomo_event(
                self.request,
                MATOMO_CATEGORY_SIMULATION,
                MATOMO_ACTION_CHANGEMENT_STATUT,
                f"{self.kwargs['status']}",
            )
        except DsServiceException as e:  # rollback the transaction + show error
            messages.error(
                self.request,
                f"{str(e)}",
            )
        # HttpResponseClientRefresh (window.location.reload) can serve a cached
        # response and leave sibling cards with a shared assiette out of date.
        # A redirect forces a full navigation with no cache reuse.
        return HttpResponseClientRedirect(
            self.request.headers.get("HX-Current-URL", self.request.path)
        )


class SimulationProjetCardUpdateView(UpdateView):
    model = SimulationProjet
    form_class = SimulationProjetForm
    http_method_names = ["post"]

    def get_queryset(self):
        return SimulationProjet.objects.active().in_user_perimeter(self.request.user)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        kwargs["prefix"] = (
            f"simulation-card-form-{self.object.pk}"  # useful to match the form fields
        )
        return kwargs

    def form_valid(self, form):
        if (
            self.object.enveloppe_projet.status == ProjetStatus.ACCEPTED
            and not self.request.POST.get("confirmed")
        ):
            refresh_url = reverse(
                "simulation:cleanup-amount-modal", kwargs={"pk": self.object.pk}
            )
            return _render_amount_confirmation_modal(
                self.request,
                self.object,
                refresh_url,
                card_placeholder_id=f"simulation-card-{self.object.pk}",
            )

        try:
            form.save()
        except DsServiceException as e:
            error_msg = f"Une erreur est survenue lors de la mise à jour des informations sur Démarche Numérique. {str(e)}"
            form.add_error(None, error_msg)
            return self.form_invalid(form)

        queue_matomo_event(
            self.request,
            MATOMO_CATEGORY_PROGRAMMATION,
            MATOMO_ACTION_MODIFICATION_MONTANTS,
            form.instance.enveloppe_projet.dotation,
        )

        simu = self.object
        url = reverse(
            "projet:get-projet-simulations",
            kwargs={"projet_id": simu.enveloppe_projet.projet_id},
        )
        current_url = self.request.headers.get("HX-Current-URL", "")
        if current_url:
            dotation = parse_qs(urlparse(current_url).query).get("dotation", [""])[0]
            if dotation in ("DETR", "DSIL"):
                url = f"{url}?dotation={dotation}"
        # HttpResponseClientRefresh (window.location.reload) can serve a cached
        # response and leave sibling cards with a shared assiette out of date.
        # A redirect forces a full navigation with no cache reuse.
        return HttpResponseClientRedirect(url)

    def form_invalid(self, form):
        simu = self.object
        if not self.request.headers.get("HX-Request"):
            messages.error(self.request, "Erreur dans le formulaire de simulation.")
            return redirect("projet:get-projet-simulations", projet_id=simu.projet.pk)
        form_id = f"simulation-card-form-{simu.pk}"
        for field in ("assiette", "montant", "taux"):
            if field in form.fields:
                form.fields[field].widget.attrs["form"] = form_id

        return render(
            self.request,
            "gsl_projet/projet/includes/_simulation_card.html",
            {
                "simu": simu,
                "simulation_projet_form": form,
                "form_id": form_id,
                "enveloppe_projet": simu.enveloppe_projet,
                "dossier": simu.dossier,
                "projet": simu.projet,
            },
        )


class CleanupAmountModalView(DetailView):
    model = SimulationProjet

    def get_queryset(self):
        return SimulationProjet.objects.active().in_user_perimeter(self.request.user)

    def get(self, request, *args, **kwargs):
        simu = self.get_object()
        # The card was never replaced (HX-Reswap: none). Just OOB-delete
        # the hidden trigger button that was injected into <body>.
        modal_button_id = f"confirm-amount-update-{simu.pk}-button"
        return HttpResponse(
            f'<button id="{modal_button_id}" hx-swap-oob="delete"></button>'
        )


def _render_amount_confirmation_modal(
    request, simu, refresh_url: str, card_placeholder_id: str = ""
):
    modal_id = f"confirm-amount-update-{simu.pk}"
    submitted_data = {
        k: v for k, v in request.POST.items() if k != "csrfmiddlewaretoken"
    }
    context = {
        "simu": simu,
        "modal_id": modal_id,
        "modal_button_id": f"{modal_id}-button",
        "submitted_data": submitted_data,
        "confirm_url": request.get_full_path(),
        "refresh_url": refresh_url,
        "card_placeholder_id": card_placeholder_id,
    }
    print("submitted_data", submitted_data)
    response = render(request, "htmx/amount_update_confirm_modal.html", context)
    if card_placeholder_id:
        # Redirect the main swap to body (beforeend) so the trigger button is
        # appended there instead of replacing the card.
        response["HX-Retarget"] = "body"
        response["HX-Reswap"] = "beforeend"
    return trigger_client_event(
        response, "click", {"target": f"#{modal_id}-button"}, after="settle"
    )


@method_decorator(htmx_only, name="dispatch")
class ProgrammationStatusUpdateView(OpenHtmxModalMixin, UpdateView):
    """
    Status update of a SimulationProjet for the *programmation*
    (official allocation) statuses: ACCEPTED, REFUSED, DISMISSED.
    Requires the user to be a DS instructeur on the dossier.

    Reuses the polymorphic SimulationProjetStatusForm (shared with
    SimulationProjetStatusUpdateView and the bulk view), driven by
    the injected `status` kwarg.
    """

    context_object_name = "simulation_projet"
    form_class = SimulationProjetStatusForm
    new_project_status: str = ""
    acceptance_errors: list = None

    def dispatch(self, request, *args, **kwargs):
        if (
            self.kwargs["status"] not in (s[0] for s in SimulationProjet.STATUS_CHOICES)
            or self.kwargs["status"] in SimulationProjet.SIMULATION_PENDING_STATUSES
        ):
            raise Http404(user_message="Statut de simulation invalide")

        try:
            return super().dispatch(request, *args, **kwargs)
        except DsServiceException as e:
            messages.error(
                self.request,
                str(e),
            )
            return HttpResponseClientRedirect(
                self.request.headers.get("HX-Current-URL", self.request.path)
            )  # we reload the page without the modal

    def get_object(self, queryset=None) -> SimulationProjet:
        obj = super().get_object(queryset)
        self.new_project_status = projet_status_from_dotation_statuses(
            (
                self.kwargs["status"],
                *(
                    d.status
                    for d in obj.enveloppe_projet.other_dotations_in_the_same_campagne
                ),
            )
        )
        return obj

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()

        queue_matomo_event(
            request,
            MATOMO_CATEGORY_PROGRAMMATION,
            MATOMO_ACTION_CHANGEMENT_STATUT_SANS_NOTIFICATION_DEMANDE_CONFIRMATION,
            f"{self.kwargs['status']}",
        )

        self.acceptance_errors = []
        if self.kwargs["status"] == SimulationProjet.STATUS_ACCEPTED:
            validation_form = self.get_form_class()(
                data={},
                instance=self.object,
                status=self.kwargs["status"],
            )
            if not validation_form.is_valid():
                self.acceptance_errors = list(validation_form.non_field_errors())

        # On contourne BaseUpdateView.get() pour éviter un second appel à get_object()
        return super(BaseUpdateView, self).get(request, *args, **kwargs)

    def get_modal_id(self):
        return f"{self.kwargs['status']}-modal-{self.object.pk}"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["new_projet_status"] = self.new_project_status
        context["new_simulation_status"] = self.kwargs["status"]
        context["acceptance_errors"] = self.acceptance_errors
        return context

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["status"] = self.kwargs["status"]
        return kwargs

    def get_template_names(self):
        if self.request.user.ds_id not in [
            i.ds_id for i in self.object.dossier.ds_instructeurs.all()
        ]:
            return ["htmx/not_instructeur_error.html"]
        if self.acceptance_errors:
            return ["htmx/acceptance_errors_modal.html"]
        return ["htmx/programmation_status_change_modal.html"]

    def get_queryset(self) -> SimulationProjetQuerySet:
        return (
            SimulationProjet.objects.active()
            .in_user_perimeter(self.request.user)
            # On exclut les simulations-projet liés à une programmation-projet déjà notifiée.
            .exclude(enveloppe_projet__notified_at__isnull=False)
            .select_related(
                "simulation",
                "simulation__enveloppe",
                "enveloppe_projet",
                "enveloppe_projet__projet",
                "enveloppe_projet__projet__dossier_ds",
            )
            .prefetch_related("enveloppe_projet__projet__dossier_ds__ds_instructeurs")
        )

    def get_success_message(self):
        SIMU_PROJET_STATUS_TO_MESSAGE = {
            SimulationProjet.STATUS_ACCEPTED: f"La demande de financement avec la dotation {self.object.enveloppe.dotation} a bien été acceptée avec un montant de {euro(self.object.montant, 2)}.",
            SimulationProjet.STATUS_REFUSED: f"La demande de financement avec la dotation {self.object.enveloppe.dotation} a bien été refusée.",
            SimulationProjet.STATUS_DISMISSED: f"La demande de financement avec la dotation {self.object.enveloppe.dotation} a bien été classée sans suite.",
        }

        message = SIMU_PROJET_STATUS_TO_MESSAGE[self.kwargs["status"]]

        if self.new_project_status in [ProjetStatus.REFUSED, ProjetStatus.DISMISSED]:
            message += " Pensez à notifier le demandeur."

        return message

    def form_valid(self, form):
        try:
            form.save(user=self.request.user)
        except DsServiceException as e:
            # SimulationProjetStatusForm only touches DS for the ACCEPTED path
            # (annotations push). The form's save() is atomic, so the status
            # change was rolled back; display the error inline in the modal.
            form.add_error(
                None,
                f"Une erreur est survenue lors de la mise à jour des informations sur Démarche Numérique. {str(e)}",
            )
            return self.form_invalid(form)

        self.object.simulation.save(update_fields=["updated_at"])
        message = self.get_success_message()

        messages.success(
            self.request,
            message,
            extra_tags=self.object.projet.status_for(
                self.object.simulation.enveloppe.annee
            ),
        )
        queue_matomo_event(
            self.request,
            MATOMO_CATEGORY_PROGRAMMATION,
            MATOMO_ACTION_CHANGEMENT_STATUT_CONFIRME,
            f"{self.kwargs['status']}",
        )
        return HttpResponseClientRedirect(
            self.request.headers.get("HX-Current-URL", self.request.path)
        )  # redirect (not refresh) to avoid serving a cached response
