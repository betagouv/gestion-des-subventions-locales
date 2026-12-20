import random

import pytest
from bs4 import BeautifulSoup

from gsl.notification.preview import fake_enveloppe_projet
from gsl.notification.utils import MENTIONS, replace_mentions_in_html

ALL_MENTIONS_HTML = "".join(
    f'<p><span class="mention" data-id="{mention.key}">@{mention.label}</span></p>'
    for mention in MENTIONS
)


@pytest.mark.parametrize("seed", range(50))
def test_every_mention_has_a_value_with_fake_data(seed):
    enveloppe_projet = fake_enveloppe_projet(random.Random(seed))

    for mention in MENTIONS:
        assert isinstance(mention.get_value(enveloppe_projet), str)

    html = replace_mentions_in_html(ALL_MENTIONS_HTML, enveloppe_projet)
    assert not BeautifulSoup(html, "html.parser").find_all("span", class_="mention")


def test_fake_data_is_random():
    names = {
        MENTIONS[0].get_value(fake_enveloppe_projet(random.Random(seed)))
        for seed in range(10)
    }
    assert len(names) > 1


@pytest.mark.parametrize("seed", range(50))
def test_fake_montants_are_consistent(seed):
    enveloppe_projet = fake_enveloppe_projet(random.Random(seed))
    assert enveloppe_projet.montant <= enveloppe_projet.assiette
    assert enveloppe_projet.assiette <= enveloppe_projet.dossier_ds.finance_cout_total
    assert 0 < enveloppe_projet.taux_retenu <= 100
