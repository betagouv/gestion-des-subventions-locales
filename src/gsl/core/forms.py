from django import forms


class CommaSeparatedModelMultipleChoiceField(forms.ModelMultipleChoiceField):
    """Hidden ModelMultipleChoiceField whose pks are posted as one CSV string."""

    widget = forms.HiddenInput

    def to_python(self, value):
        if not value:
            return []
        if isinstance(value, str):
            return [int(i) for i in value.split(",") if i.strip().isdigit()]
        return [int(i) for i in value if str(i).strip().isdigit()]

    def clean(self, value):
        # HiddenInput posts a CSV string; normalize to a list of pks before the
        # parent's clean (which expects list/tuple after prepare_value).
        if isinstance(value, str):
            value = self.to_python(value)
        return super().clean(value)
