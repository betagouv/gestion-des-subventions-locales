import importlib

import pytest
from django.apps import apps

from gsl.simulation.tests.factories import SimulationFactory

rename_saved_orders = importlib.import_module(
    "gsl.simulation.migrations.0031_rename_saved_orders"
).rename_saved_orders


@pytest.mark.django_db
def test_rename_saved_orders_uses_column_keys_and_keeps_other_filters():
    simulation = SimulationFactory(
        filters={"order": ["-montant_previsionnel"], "status": ["valid"]}
    )
    unchanged = SimulationFactory(filters={"order": ["demandeur"]})

    rename_saved_orders(apps, None)

    simulation.refresh_from_db()
    unchanged.refresh_from_db()
    assert simulation.filters == {"order": ["-montant_retenu"], "status": ["valid"]}
    assert unchanged.filters == {"order": ["demandeur"]}
