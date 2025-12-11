from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

from api.views import HomeView

# Personnalisation de l'admin
admin.site.site_header = "IDCultures - Administration"
admin.site.site_title = "IDCultures Admin"
admin.site.index_title = "Gestion des données d'identification de cultures"

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include('api.urls')),
    path('', HomeView.as_view(), name='index'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    # Servir les fichiers statiques depuis STATICFILES_DIRS en développement
    from django.contrib.staticfiles.urls import staticfiles_urlpatterns

    urlpatterns += staticfiles_urlpatterns()
    urlpatterns += [path("__reload__/", include("django_browser_reload.urls"))]
else:
    # Fallback pour servir le static/admin quand DEBUG=False et qu'aucun reverse-proxy
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
