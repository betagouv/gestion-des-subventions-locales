"""gsl URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/

"""

from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from gsl.core.campagne import DefaultCampagneRedirectView
from gsl.core.fragments import fragment_urlpatterns
from gsl.oidc.views import admin_login_view

admin.site.site_header = "Back-office Turgot - " + settings.ENV
admin.site.index_title = "Back-office Turgot - " + settings.ENV
admin.site.site_title = "Back-office Turgot - " + settings.ENV

# Django's default handlers convert exception to string - we need these minimal
# handlers to pass the exception object so templates can duck type user_message
handler404 = "gsl.pages.views.custom_404_view"
handler403 = "gsl.pages.views.custom_403_view"
handler500 = "gsl.pages.views.custom_500_view"

urlpatterns = [
    # Must come before admin.site.urls to override the admin login page
    path("admin/login/", admin_login_view),
    path("admin/", admin.site.urls),
    path("", include("gsl.core.urls")),
    path("", include("gsl.oidc.urls")),
    path("", include("gsl.pages.urls")),
    path(
        "ds/",
        include(("dn.sync.urls", "gsl_demarches_simplifiees"), "ds"),
    ),
    path("projets/", include(("gsl.projet.urls", "gsl_projet"), "projet")),
    path(
        "simulation/",
        include(("gsl.simulation.urls", "gsl_simulation"), "simulation"),
    ),
    path(
        "programmation/",
        include(("gsl.programmation.urls", "gsl_programmation"), "programmation"),
    ),
    # Bookmarks taken before the lists carried a campagne.
    path(
        "projets/liste",
        DefaultCampagneRedirectView.as_view(pattern_name="projet:list"),
    ),
    path(
        "simulation/liste/",
        DefaultCampagneRedirectView.as_view(pattern_name="simulation:simulation-list"),
    ),
    path(
        "programmation/liste/<str:dotation>/",
        DefaultCampagneRedirectView.as_view(
            pattern_name="programmation:programmation-projet-list-dotation"
        ),
    ),
    path(
        "notification/",
        include(("gsl.notification.urls", "gsl_notification"), "notification"),
    ),
    path(
        "ds-proxy/",
        include(("dn.proxy.urls", "gsl_ds_proxy"), "ds-proxy"),
    ),
    path(
        "collectivites/",
        include(("gsl.stats.urls", "gsl_stats"), "suivi_financier"),
    ),
    fragment_urlpatterns(),
]

if settings.DEBUG:
    from debug_toolbar.toolbar import debug_toolbar_urls
    from django.contrib.staticfiles.urls import staticfiles_urlpatterns

    urlpatterns += staticfiles_urlpatterns()
    urlpatterns += debug_toolbar_urls()
