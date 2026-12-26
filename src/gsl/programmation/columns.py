from gsl.core.columns import Column, ColumnWidth


class Documents(Column):
    key = "documents"
    label = "Documents ajoutés"
    path = "enveloppe_projet.documents_summary"
    template_name = "gsl_programmation/table_cells/documents.html"
    width = ColumnWidth.MIN_105
