from django.conf import settings
from django.contrib import admin
from django.contrib.auth.decorators import login_not_required
from django.shortcuts import redirect
from django.utils.decorators import method_decorator
from django.views.generic import TemplateView


@method_decorator(login_not_required, name="dispatch")
class LoginPageView(TemplateView):
    template_name = "gsl_oidc/login.html"


@login_not_required
def admin_login_view(request):
    """
    Admin username/password login page, only reachable when
    settings.ALLOW_PASSWORD_LOGIN is enabled. Otherwise, redirect to ProConnect.
    """
    if not settings.ALLOW_PASSWORD_LOGIN:
        return redirect("login")
    return admin.site.login(request)
