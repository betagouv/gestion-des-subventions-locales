from django.utils.html import format_html, format_html_join

from gsl.core.columns import Column, ColumnWidth


class Documents(Column):
    key = "documents"
    label = "Documents ajoutés"
    path = "enveloppe_projet.documents_summary"
    template_name = "gsl_programmation/table_cells/documents.html"
    width = ColumnWidth.MIN_105

    def other_dotation_value(self, other_dotation):
        documents = other_dotation.documents_summary
        if not documents:
            return ""
        items = format_html_join("", "<li>{}</li>", ((doc,) for doc in documents))
        return format_html("<ul>{}</ul>", items)
