"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from accounts.views import signup, profile
from config import pwa

# Each app gets its own urlpatterns list, kept seperated from the
urlpatterns = [
    # PWA: the service worker must live at the site root to control every page
    path('sw.js', pwa.service_worker, name='pwa_service_worker'),
    path('manifest.webmanifest', pwa.manifest, name='pwa_manifest'),
    path('offline/', pwa.offline, name='pwa_offline'),
    path('admin/', admin.site.urls),
    path('', include('quests.urls')),
    path('', include('goals.urls')),
    path('sensei/', include('sensei.urls')),
    path('accounts/', include('django.contrib.auth.urls')),
    path('accounts/signup/', signup, name='signup'),
    path('accounts/profile/', profile, name='profile'),
]

# Local DEBUG may serve non-proof media. Goal proofs live in
# PRIVATE_MEDIA_ROOT and are never exposed under /media/.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
