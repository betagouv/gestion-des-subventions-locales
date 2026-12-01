from django.db import migrations
from django.db.models.functions import Coalesce


def initialize_date_changement_statut(apps, schema_editor):
    """The date of the last status change is unknown for the existing enveloppe
    projets: the programmation (or the creation) is the closest. The default (the
    date of the migration) would be more recent than every return to instruction,
    and would credit Turgot with all of them."""
    EnveloppeProjet = apps.get_model("gsl_projet", "EnveloppeProjet")
    EnveloppeProjet._base_manager.update(
        date_changement_statut=Coalesce("date_programmation", "created_at")
    )


class Migration(migrations.Migration):
    dependencies = [
        ("gsl_projet", "0048_enveloppeprojet_date_changement_statut"),
    ]

    operations = [
        migrations.RunPython(
            initialize_date_changement_statut, migrations.RunPython.noop
        ),
    ]
