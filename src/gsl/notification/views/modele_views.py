import os

from django.conf import settings
from django.contrib import messages
from django.core.files.storage import FileSystemStorage
from django.db.models import ProtectedError, Q
from django.db.models.fields import files
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.csp import CSP
from django.utils.decorators import method_decorator
from django.utils.http import content_disposition_header
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_GET
from django.views.generic import DetailView, FormView, ListView
from django.views.generic.edit import DeleteView
from formtools.wizard.views import SessionWizardView

from dn.sync.models import Dotation
from gsl.core.exceptions import Http404
from gsl.core.matomo import queue_matomo_event
from gsl.core.matomo_constants import (
    MATOMO_ACTION_CREATION_MODELE,
    MATOMO_CATEGORY_MODELE,
)
from gsl.core.models import Perimetre
from gsl.notification.forms.modele import (
    ModeleDocumentStepOneForm,
    ModeleDocumentStepThreeForm,
    ModeleDocumentStepTwoForm,
    ModeleDocumentStepZeroForm,
)
from gsl.notification.models import GeneratedDocument, ModeleDocument
from gsl.notification.preview import render_modele_preview_pdf
from gsl.notification.utils import (
    MENTIONS,
    duplicate_field_file,
    get_modele_perimetres,
)
from gsl.utils.csp import csp_update


class ModeleListView(ListView):
    template_name = "gsl_notification/modele/list.html"

    def get_queryset(self):
        return (
            ModeleDocument.objects.filter(
                dotation=self.dotation, perimetre__in=self.perimetres
            )
            .defer("content", "top_right_text")
            .order_by("created_at")
        )

    def dispatch(self, request, dotation, *args, **kwargs):
        if dotation not in Dotation.values:
            raise Http404(user_message="Dotation inconnue")
        self.perimetres = self.get_modele_perimetres(dotation, request.user.perimetre)
        self.dotation = dotation
        response = super().dispatch(request, *args, **kwargs)
        return response

    def get_modele_perimetres(self, dotation, user_perimetre) -> list[Perimetre]:
        return get_modele_perimetres(dotation, user_perimetre)

    def get_context_data(self, *, object_list=None, **kwargs):
        context = super().get_context_data(object_list=object_list, **kwargs)
        context.update(
            {
                "dotation": self.dotation,
                "current_tab": self.dotation,
                "modeles_list": [
                    {
                        "id": obj.id,
                        "name": obj.name,
                        "description": obj.description,
                        "type_label": obj.get_type_display(),
                        "delete_title": obj.delete_title,
                        "delete_question": obj.delete_question,
                        "actions": [
                            {
                                "label": "Modifier",
                                "href": reverse(
                                    "gsl_notification:modele-modifier", args=[obj.id]
                                ),
                            },
                            {
                                "label": "Dupliquer",
                                "href": reverse(
                                    "gsl_notification:modele-dupliquer", args=[obj.id]
                                ),
                                "class": "fr-btn--secondary",
                            },
                            {
                                "label": "Prévisualiser",
                                "href": reverse(
                                    "gsl_notification:modele-apercu", args=[obj.id]
                                ),
                                "class": ("fr-btn--tertiary fr-btn--icon-left "),
                                "target": "_blank",
                            },
                            {
                                "label": "Supprimer",
                                "class": "fr-btn--tertiary",
                                "aria_controls": "delete-modele-arrete",
                            },
                        ],
                    }
                    for obj in self.object_list
                ],
            }
        )
        return context


class ChooseModeleDocumentType(FormView):
    template_name = "gsl_notification/modele/choose_type.html"
    form_class = ModeleDocumentStepZeroForm

    def dispatch(self, request, dotation, *args, **kwargs):
        if dotation not in Dotation.values:
            raise Http404(user_message="Dotation inconnue")
        self.dotation = dotation
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        modele_type = form.cleaned_data["type"]
        return redirect(
            reverse(
                "gsl_notification:modele-creer",
                kwargs={"modele_type": modele_type, "dotation": self.dotation},
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "title": "Création d'un modèle",
                "dotation": self.dotation,
                "current_tab": self.dotation,
            }
        )
        return context


class CreateModelDocumentWizard(SessionWizardView):
    form_list = (
        ModeleDocumentStepOneForm,
        ModeleDocumentStepTwoForm,
        ModeleDocumentStepThreeForm,
    )

    # Temporary storage
    file_storage = FileSystemStorage(
        location=os.path.join(settings.MEDIA_ROOT, "logos_modeles_arretes")
    )

    @method_decorator(csp_update({"style-src": [CSP.SELF, CSP.UNSAFE_INLINE]}))
    def dispatch(
        self,
        request,
        modele_type: str,
        dotation: str,
        instanciate_new_modele=True,
        *args,
        **kwargs,
    ):
        if dotation not in Dotation.values:
            raise Http404(user_message="Dotation inconnue")
        self.dotation = dotation
        self.modele_type = GeneratedDocument.Type(modele_type)

        perimetre = request.user.perimetre
        if instanciate_new_modele:
            self.instance = ModeleDocument(
                type=self.modele_type,
                dotation=dotation,
                perimetre=perimetre,
                created_by=request.user,
            )
        response = super().dispatch(request, *args, **kwargs)
        return response

    def post(self, *args, **kwargs):
        if "preview" in self.request.POST:
            return self.render_preview()
        return super().post(*args, **kwargs)

    def render_preview(self):
        """
        Render the modele as it is currently being edited, without saving
        anything nor touching the wizard storage.
        """
        values = {
            field: getattr(self.instance, field)
            for field in ("name", "logo", "logo_alt_text", "top_right_text", "content")
        }
        for step in ("0", "1", "2"):
            if step != self.steps.current:
                values.update(self.get_cleaned_data_for_step(step) or {})

        form = self.get_form(data=self.request.POST, files=self.request.FILES)
        form.is_valid()
        values.update(form.cleaned_data)

        pdf = render_modele_preview_pdf(
            title=values["name"] or self.modele_type.modele_verbose_name,
            logo=values["logo"],
            logo_alt_text=values["logo_alt_text"],
            top_right_text=values["top_right_text"],
            content=values["content"],
        )
        return _inline_pdf_response(pdf, values["name"])

    def done(self, form_list, **kwargs):
        instance: ModeleDocument = self.instance
        is_creating = instance.pk is None

        for form in form_list:
            for key, value in form.cleaned_data.items():
                instance.__setattr__(key, value)
                if key == "logo":
                    self._handle_logo(instance, value)

        instance.save()

        self._set_success_message(instance)

        if is_creating:
            queue_matomo_event(
                self.request,
                MATOMO_CATEGORY_MODELE,
                MATOMO_ACTION_CREATION_MODELE,
                f"{self.modele_type} - {self.dotation}",
            )

        return HttpResponseRedirect(
            reverse(
                "gsl_notification:modele-liste",
                kwargs={"dotation": self.dotation},
            )
        )

    def _handle_logo(self, instance, logo):
        pass

    def _set_success_message(self, instance, verbe="créé", extra_tags="success"):
        messages.success(
            self.request,
            f'Le {instance.verbose_name} "{instance.name}" a bien été {verbe}.',
            extra_tags=extra_tags,
        )

    def get_form_instance(self, step):
        return self.instance

    def get_form_initial(
        self,
        step,
    ):
        if not hasattr(self, "initial_instance"):
            if step == "2":
                return self.initial_dict.get(
                    step,
                    {
                        "content": mark_safe(
                            "<p>Écrivez ici le contenu de votre modèle</p>"
                        )
                    },
                )
            return

        # if there is an initial_instance
        if step == "0":
            return self.initial_dict.get(
                step,
                {
                    "name": self.initial_instance.name,
                    "description": self.initial_instance.description,
                },
            )
        if step == "1":
            return self.initial_dict.get(
                step,
                {
                    "logo": self.initial_instance.logo,
                    "logo_alt_text": self.initial_instance.logo_alt_text,
                    "top_right_text": self.initial_instance.top_right_text,
                },
            )
        if step == "2":
            return self.initial_dict.get(
                step,
                {
                    "content": self.initial_instance.content,
                },
            )

    def get_context_data(self, form, **kwargs):
        context = super().get_context_data(form=form, **kwargs)
        context.update(
            {
                "type": self.modele_type,
                "modele_verbose_name": self.modele_type.modele_verbose_name,
                "dotation": self.dotation,
                "current_tab": self.dotation,
                "title": self._get_form_title(),
            }
        )

        step_titles = {
            "0": "Titre du modèle",
            "1": "En-tête du modèle",
            "2": f"Contenu du {self.modele_type.modele_verbose_name} pour le publipostage",
        }

        context.update(
            {
                "step_title": step_titles.get(self.steps.current, ""),
                "next_step_title": step_titles.get(self.steps.next, ""),
                "mention_items": [
                    {"id": mention.key, "label": mention.label} for mention in MENTIONS
                ],
            }
        )
        return context

    def get_template_names(self):
        return f"gsl_notification/modele/modele_form_step_{self.steps.current}.html"

    def _get_form_title(self):
        return (
            f"Création d’un nouveau {self.modele_type.modele_verbose_name} "
            f"{self.dotation}"
        )


class UpdateModele(CreateModelDocumentWizard):
    @method_decorator(csp_update({"style-src": [CSP.SELF, CSP.UNSAFE_INLINE]}))
    def dispatch(
        self,
        request,
        modele_id,
        instanciate_new_modele=False,
        *args,
        **kwargs,
    ):
        self.instance = get_object_or_404(ModeleDocument, id=modele_id)
        dotation = self.instance.dotation
        self.possible_modele_perimetres = get_modele_perimetres(
            dotation, request.user.perimetre
        )
        if self.instance.perimetre not in self.possible_modele_perimetres:
            raise Http404(user_message="Modèle non existant")

        self.initial_instance = self.instance
        response = super().dispatch(
            request,
            dotation=dotation,
            modele_type=self.instance.type,
            instanciate_new_modele=instanciate_new_modele,
            *args,
            **kwargs,
        )
        return response

    def _handle_logo(self, instance, logo):
        if not isinstance(logo, files.FieldFile):
            old_instance = ModeleDocument.objects.get(pk=instance.pk)
            old_file = old_instance.logo
            old_file.delete(save=False)

    def _set_success_message(self, instance, verbe="modifié", extra_tags=""):
        super()._set_success_message(instance, verbe, extra_tags=extra_tags)


class DuplicateModele(UpdateModele):
    @method_decorator(csp_update({"style-src": [CSP.SELF, CSP.UNSAFE_INLINE]}))
    def dispatch(self, request, modele_id, *args, **kwargs):
        response = super().dispatch(
            request,
            modele_id,
            instanciate_new_modele=True,
            *args,
            **kwargs,
        )
        return response

    def _handle_logo(self, instance, logo):
        if isinstance(logo, files.FieldFile):
            new_name, file_obj = duplicate_field_file(logo)
            if file_obj:
                instance.logo.save(new_name, file_obj, save=False)

    def _set_success_message(self, instance):
        super()._set_success_message(instance, verbe="créé", extra_tags="success")


class ModeleForUserQuerysetMixin:
    def get_queryset(self):
        modeles = ModeleDocument.objects.all()
        user = self.request.user
        if user.is_staff:
            return modeles

        q = Q()
        for dotation in Dotation.values:
            perimetres = get_modele_perimetres(dotation, user.perimetre)
            q |= Q(dotation=dotation, perimetre__in=perimetres)
        return modeles.filter(q)


class ModelePreviewView(ModeleForUserQuerysetMixin, DetailView):
    pk_url_kwarg = "modele_id"

    def get(self, request, *args, **kwargs):
        modele: ModeleDocument = self.get_object()
        pdf = render_modele_preview_pdf(
            title=modele.name,
            logo=modele.logo,
            logo_alt_text=modele.logo_alt_text,
            top_right_text=modele.top_right_text,
            content=modele.content,
        )
        return _inline_pdf_response(pdf, modele.name)


class DeleteModeleView(ModeleForUserQuerysetMixin, DeleteView):
    http_method_names = ["post"]
    pk_url_kwarg = "modele_id"

    def get_success_url(self):
        return reverse(
            "gsl_notification:modele-liste", kwargs={"dotation": self.object.dotation}
        )

    def form_valid(self, form):
        name = self.object.name

        try:
            response = super().form_valid(form)
        except ProtectedError as err:
            _add_error_message(self.request, err.protected_objects)
            return redirect(self.get_success_url())

        messages.info(
            self.request,
            f"Le {self.object.verbose_name.lower()} “{name}” a été supprimé.",
            extra_tags="delete_modele_arrete",
        )
        return response


@require_GET
def get_generic_modele(request, dotation):
    if dotation == Dotation.DETR:
        return render(request, "gsl_notification/modele/generique/detr_modele.html")
    elif dotation == Dotation.DSIL:
        return render(request, "gsl_notification/modele/generique/dsil_modele.html")
    raise Http404(user_message="Dotation inconnue")


def _inline_pdf_response(pdf: bytes, name: str) -> HttpResponse:
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(
        as_attachment=False, filename=f"Aperçu {name or 'modèle'}.pdf"
    )
    return response


def _add_error_message(request, protected_objects):
    count = len(protected_objects)
    attributes = list(protected_objects)[0].attributes
    noun = attributes.label if count == 1 else attributes.verbose_name_plural
    message = (
        f"Le modèle n'a pas été supprimé car il est utilisé par {count} {noun.lower()}."
    )

    messages.error(
        request,
        message,
        extra_tags="alert",
    )
