import pytest
from django.urls import reverse
from pytest_django.asserts import assertTemplateUsed

from gsl.core.tests.factories import (
    ClientWithLoggedUserFactory,
    CollegueFactory,
    PerimetreDepartementalFactory,
)


@pytest.mark.parametrize(
    "url_name, template_name",
    (
        ("accessibilite", "gsl_pages/accessibilite.html"),
        ("plan-du-site", "gsl_pages/plan_du_site.html"),
        ("no-perimeter", "gsl_pages/no_perimetre.html"),
        ("user-help-and-contact", "gsl_pages/user_help.html"),
    ),
)
@pytest.mark.django_db
def test_pages_url(url_name, template_name):
    user = CollegueFactory()
    client = ClientWithLoggedUserFactory(user)
    url = reverse(f"{url_name}")

    response = client.get(url)

    assert response.status_code == 200
    assertTemplateUsed(response, template_name)


@pytest.mark.django_db
def test_plan_du_site_is_linked_in_footer_and_lists_app_pages():
    user = CollegueFactory(perimetre=PerimetreDepartementalFactory())
    client = ClientWithLoggedUserFactory(user)
    url = reverse("plan-du-site")

    response = client.get(url)

    assert response.status_code == 200
    content = response.content.decode()
    assert f'href="{url}"' in content
    assert "Liste des projets" in content
    assert "Programmation" in content
    assert "Mentions légales" in content


@pytest.mark.django_db
def test_plan_du_site_without_login_lists_only_information_pages(client):
    response = client.get(reverse("plan-du-site"))

    assert response.status_code == 200
    content = response.content.decode()
    assert "Liste des projets" not in content
    assert "Mentions légales" in content
