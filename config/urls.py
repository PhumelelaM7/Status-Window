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
from django.contrib.auth import views as auth_views
from django.urls import path, include
from accounts.forms import HunterLoginForm
from accounts.views import (
    account_deleted,
    delete_account,
    export_account,
    privacy,
    profile,
    signup,
    terms,
)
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
    path('privacy/', privacy, name='privacy'),
    path('terms/', terms, name='terms'),
    path(
        'accounts/login/',
        auth_views.LoginView.as_view(authentication_form=HunterLoginForm),
        name='login',
    ),
    path(
        'accounts/password_reset/',
        auth_views.PasswordResetView.as_view(
            html_email_template_name='registration/password_reset_email_html.html',
        ),
        name='password_reset',
    ),
    path('accounts/', include('django.contrib.auth.urls')),
    path('accounts/signup/', signup, name='signup'),
    path('accounts/profile/', profile, name='profile'),
    path('accounts/export/', export_account, name='export_account'),
    path('accounts/delete/', delete_account, name='delete_account'),
    path('accounts/deleted/', account_deleted, name='account_deleted'),
]

# Local DEBUG may serve non-proof media. Goal proofs live in
# PRIVATE_MEDIA_ROOT and are never exposed under /media/.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
