from django.contrib.auth.decorators import login_not_required
from django.urls import path
from django.views.generic import TemplateView

from gsl.utils.csp import csp_update

from . import views

urlpatterns = [
    path("", views.index_view, name="index"),
    path("accessibilite/", views.accessibility_view, name="accessibilite"),
    path(
        "plan-du-site/",
        login_not_required(
            TemplateView.as_view(
                template_name="gsl_pages/plan_du_site.html",
                extra_context={"title": "Plan du site"},
            )
        ),
        name="plan-du-site",
    ),
    path(
        "sans-perimetre/",
        TemplateView.as_view(template_name="gsl_pages/no_perimetre.html"),
        name="no-perimeter",
    ),
    path(
        "aide-et-contact/",
        csp_update({"frame-src": ["https://tube.numerique.gouv.fr"]})(
            TemplateView.as_view(template_name="gsl_pages/user_help.html")
        ),
        name="user-help-and-contact",
    ),
]
