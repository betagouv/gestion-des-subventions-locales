from datetime import date

from django.http import HttpResponse, HttpResponseBadRequest
from django.utils.http import url_has_allowed_host_and_scheme
from django_htmx.http import trigger_client_event

from gsl.core.tables import Header

EXPORT_CONTENT_TYPES = {
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
}


class TableMixin:
    """Shows the listed objects of a filtered page as a table, and serves them as
    a spreadsheet when `?export=<format>` is given, with the columns that can't
    be hidden plus the hideable ones listed in `?columns=`."""

    table_class = None

    def get_table_columns(self):
        raise NotImplementedError

    def get_export_filename(self):
        raise NotImplementedError

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        table = self.table_class(self.get_table_columns())
        context["columns"] = table.columns
        context["rows"] = table.rows(context["object_list"])
        context["export_types"] = list(EXPORT_CONTENT_TYPES)
        current_order = self.request.GET.get("order", "")
        orderable_keys = self.filterset.filters["order"].param_map
        context["current_order"] = current_order
        context["headers"] = [
            Header(column, column.key in orderable_keys, current_order)
            for column in table.columns
        ]
        return context

    def get(self, request, *args, **kwargs):
        export_type = request.GET.get("export")
        if export_type is None:
            return super().get(request, *args, **kwargs)
        if export_type not in EXPORT_CONTENT_TYPES:
            return HttpResponseBadRequest("Invalid export type")
        return self.export_response(export_type)

    def export_response(self, export_type):
        objects = self.get_filterset(self.get_filterset_class()).qs
        requested = set(self.request.GET.getlist("columns"))
        columns = [
            column
            for column in self.get_table_columns()
            if not column.hideable or column.css_key in requested
        ]
        dataset = self.table_class(columns).export(objects)
        # Spreadsheet apps would run user-typed text starting with "=" as a formula.
        options = {"escape": True} if export_type == "xlsx" else {}
        response = HttpResponse(
            dataset.export(export_type, **options),
            content_type=EXPORT_CONTENT_TYPES[export_type],
        )
        filename = f"{date.today():%Y-%m-%d} {self.get_export_filename()}"
        response["Content-Disposition"] = (
            f'attachment; filename="{filename}.{export_type}"'
        )
        return response


class SafeRedirectMixin:
    def get_safe_redirect_url(self, fallback="/"):
        request = self.request
        url = request.POST.get("next") or request.headers.get("Referer")
        if url and url_has_allowed_host_and_scheme(
            url, allowed_hosts=request.get_host(), require_https=request.is_secure()
        ):
            return url
        return fallback


class OpenHtmxModalMixin:
    """
    Mixin to automatically open a DSFR modal after it has been swapped in the DOM by htmx.
    """

    modal_id = None

    def get_modal_id(self):
        return self.modal_id

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["modal_id"] = self.get_modal_id()
        context["modal_button_id"] = f"{self.get_modal_id()}-button"
        return context

    def render_to_response(self, context, *args, **kwargs):
        return trigger_client_event(
            super().render_to_response(context, *args, **kwargs),
            "click",
            {"target": f"#{self.get_modal_id()}-button"},
            after="settle",
        )


class FilterSkiplinksMixin:
    def get_context_data(self, **kwargs):
        return {
            **super().get_context_data(**kwargs),
            "extra_skiplinks": [{"link": "#filters", "label": "Filtres"}],
        }


class NoFeedbackHtmxFormViewMixin:
    """
    A view to handle forms submitted via htmx, which provides no feedback to the user.
    Can be combined with any FormView (basic FormView, UpdateView, CreateView, etc.)

    It returns :
    * a 204 No Content response if the save is successful
    * a 400 Bad Request response if the form is invalid

    It should only be used for "API type" form submissions
    when an invalid form is never expected. The 400 case
    should not happen and be handled client-side as an unexpected bug.

    The typical HTML on the client side would be
    <form
        hx-post="<this view url>"
        hx-swap="none"
    >
        <only select or checkbox fields which cannot be invalid>
    </form>
    """

    def form_valid(self, form):
        form.save()
        return HttpResponse(status=204)

    def form_invalid(self, form):
        return HttpResponseBadRequest(form.errors.as_json())
