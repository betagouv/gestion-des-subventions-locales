import logging
from urllib.parse import urldefrag

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator
from django.views import View
from django.views.generic import UpdateView
from django.views.generic.detail import SingleObjectMixin
from django_htmx.http import HttpResponseClientRedirect

from gsl.core.decorators import htmx_only
from gsl.core.view_mixins import OpenHtmxModalMixin, SafeRedirectMixin

from .exceptions import DsServiceException
from .forms import DossierReporteSansPieceForm
from .importer.dossier import save_one_dossier_from_ds
from .models import Demarche, Dossier

logger = logging.getLogger(__name__)


class RefreshOneDossierView(SafeRedirectMixin, SingleObjectMixin, View):
    http_method_names = ["post"]
    model = Dossier
    slug_url_kwarg = "dossier_ds_number"
    slug_field = "ds_number"

    def get_queryset(self):
        return Dossier.objects.for_user(self.request.user)

    def post(self, request, dossier_ds_number):
        dossier = self.get_object()

        try:
            save_one_dossier_from_ds(dossier)
            messages.success(
                request,
                "Le dossier a bien été mis à jour depuis Démarche Numérique.",
            )
        except DsServiceException:
            messages.error(
                request,
                (
                    "Une erreur s’est produite lors de l’appel à Démarche Numérique. "
                    "Essayez à nouveau dans quelques instants."
                ),
            )

        return redirect(self.get_safe_redirect_url())


@staff_member_required
def view_demarche_json(request, demarche_ds_number):
    demarche = get_object_or_404(Demarche, ds_number=demarche_ds_number)
    return JsonResponse(demarche.raw_ds_data or {})


@staff_member_required
def view_dossier_json(request, dossier_ds_number):
    dossier = get_object_or_404(Dossier, ds_number=dossier_ds_number)
    return JsonResponse(
        dossier.ds_data.raw_data
        if (dossier.ds_data and dossier.ds_data.raw_data)
        else {}
    )


@method_decorator(htmx_only, name="dispatch")
class DossierSansPieceUpdateView(OpenHtmxModalMixin, UpdateView):
    """
    Opens the "renseigner les informations" form of a renewed dossier without
    documents in a DSFR modal (see htmx/_base_htmx_modal.html for the pattern).
    On success, the current page is reloaded to reflect the filled information.
    """

    model = Dossier
    form_class = DossierReporteSansPieceForm
    template_name = "gsl_demarches_simplifiees/htmx/dossier_sans_piece_modal.html"

    def get_queryset(self):
        return Dossier.objects.for_user(self.request.user).sans_pieces()

    def get_modal_id(self):
        return f"dossier-sans-piece-modal-{self.object.pk}"

    def render_to_response(self, context, **response_kwargs):
        if self.request.method == "POST":
            # Errors are re-rendered inside the already opened modal: skip the
            # synthetic opening click of OpenHtmxModalMixin, which would close it.
            return super(OpenHtmxModalMixin, self).render_to_response(
                context, **response_kwargs
            )
        return super().render_to_response(context, **response_kwargs)

    def form_valid(self, form):
        form.save()
        messages.success(
            self.request,
            "Les informations du dossier ont été mises à jour avec succès.",
        )
        # Without its #fragment: the browser would only scroll to the same URL.
        current_url = self.request.headers.get("HX-Current-URL", self.request.path)
        return HttpResponseClientRedirect(urldefrag(current_url).url)
