from django.contrib import admin
from django.urls import path, re_path, include
from django.conf import settings
from django.conf.urls.static import static
from apps.accounts.media_access import protected_media
from apps.institutions.landing_views import public_landing_view, root_entry_view

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', root_entry_view, name='core_dashboard'),
    path('home/', public_landing_view, name='public_home'),
    path('portal/', include('apps.accounts.portal_urls', namespace='portal')),
    path('registry/', include('apps.institutions.public_urls')),
    path('public/', include('apps.institutions.public_urls')),
    path('accounts/', include('apps.accounts.urls', namespace='accounts')),
    path('institutions/', include('apps.institutions.urls', namespace='institutions')),
    path('standards/', include('apps.standards.urls', namespace='standards')),
    path('accreditation/', include('apps.accreditation.urls', namespace='accreditation')),
    path('site-visits/', include('apps.site_visits.urls', namespace='site_visits')),
    path('decisions/', include('apps.decisions.urls', namespace='decisions')),
    path('surveillance/', include('apps.surveillance.urls', namespace='surveillance')),
    path('operations/', include('apps.operations.urls', namespace='operations')),
    path('grievances/', include('apps.grievances.urls', namespace='grievances')),
    path('assistant/', include('apps.assistant.urls', namespace='assistant')),
    path('api/v1/', include('apps.accreditation.api_urls', namespace='api_v1')),
    # Uploaded files are never served openly: every request passes the same
    # role, tenant and conflict-of-interest checks as the pages that list them.
    re_path(r'^media/(?P<path>.+)$', protected_media, name='protected_media'),
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
