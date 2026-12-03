import pytest
from django.urls import reverse
from pytest_django.asserts import assertTemplateUsed

from gsl.core.tests.factories import (
    ClientWithLoggedUserFactory,
    CollegueFactory,
)


@pytest.mark.parametrize(
    "url_name, template_name",
    (
        ("accessibilite", "gsl_pages/accessibilite.html"),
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
def test_user_help_page_embeds_peertube_video():
    client = ClientWithLoggedUserFactory(CollegueFactory())

    response = client.get(reverse("user-help-and-contact"))

    assert (
        'src="https://tube.numerique.gouv.fr/videos/embed/7VuFjumtk6g2oXMPs3Uq4Z"'
        in response.content.decode()
    )
    assert (
        "frame-src https://tube.numerique.gouv.fr"
        in response.headers["Content-Security-Policy"]
    )
