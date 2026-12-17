import pytest
from django.contrib.auth import SESSION_KEY, authenticate
from django.test import Client
from django.urls import reverse

from gsl.core.tests.factories import CollegueFactory

PASSWORD = "un-mot-de-passe-solide"


@pytest.fixture
def staff_user(db):
    user = CollegueFactory(is_staff=True)
    user.set_password(PASSWORD)
    user.save()
    return user


@pytest.fixture(autouse=True)
def _disable_otp(settings):
    settings.OTP_ENABLED = False


@pytest.mark.django_db
class TestPasswordLoginDisabled:
    @pytest.fixture(autouse=True)
    def _disable_password_login(self, settings):
        settings.ALLOW_PASSWORD_LOGIN = False

    def test_admin_login_page_redirects_to_proconnect_login(self):
        response = Client().get("/admin/login/")
        assert response.status_code == 302
        assert response["Location"] == reverse("login")

    def test_admin_login_post_does_not_log_in(self, staff_user):
        client = Client()
        response = client.post(
            "/admin/login/", {"username": staff_user.username, "password": PASSWORD}
        )
        assert response.status_code == 302
        assert response["Location"] == reverse("login")
        assert SESSION_KEY not in client.session

    def test_password_authentication_is_refused(self, staff_user, rf):
        user = authenticate(
            request=rf.post("/"), username=staff_user.username, password=PASSWORD
        )
        assert user is None


@pytest.mark.django_db
class TestPasswordLoginEnabled:
    @pytest.fixture(autouse=True)
    def _enable_password_login(self, settings):
        settings.ALLOW_PASSWORD_LOGIN = True

    def test_admin_login_page_is_displayed(self):
        response = Client().get("/admin/login/")
        assert response.status_code == 200
        assert 'name="password"' in response.content.decode()

    def test_admin_login_post_logs_in(self, staff_user):
        client = Client()
        response = client.post(
            "/admin/login/",
            {
                "username": staff_user.username,
                "password": PASSWORD,
                "next": "/admin/",
            },
        )
        assert response.status_code == 302
        assert response["Location"] == "/admin/"
        assert client.session[SESSION_KEY] == str(staff_user.pk)
