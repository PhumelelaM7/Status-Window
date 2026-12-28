"""Views that make Status Window an installable PWA.

- /manifest.webmanifest : web app manifest (icons resolved through {% static %})
- /sw.js                : service worker, served from the site root so its scope is "/"
- /offline/             : small page shown when a page load fails with no network

None of these views read user data, so they are safe to cache.
"""
import hashlib
import json

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import get_script_prefix
from django.views.decorators.http import require_GET

THEME_COLOR = '#0a0e1a'      # app background, see static/css/style.css
BACKGROUND_COLOR = '#0a0e1a'

# Static files the service worker stores at install time (the app shell).
SHELL_STATIC = [
    'css/style.css',
    'css/focus.css',
    'icons/icon-192.png',
    'icons/icon-512.png',
    'icons/apple-touch-icon.png',
]
OFFLINE_URL = '/offline/'


def _static_prefix():
    """URL path where static files live, e.g. "/static/"."""
    url = settings.STATIC_URL
    if url.startswith('/'):
        return url
    return get_script_prefix() + url


def _no_cache(response):
    response['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response['Pragma'] = 'no-cache'
    response['Expires'] = '0'
    return response


@require_GET
def manifest(request):
    data = {
        'name': 'Status Window',
        'short_name': 'Status Window',
        'description': 'Gamified daily quests, schedule and goals.',
        'id': '/',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'orientation': 'portrait',
        'theme_color': THEME_COLOR,
        'background_color': BACKGROUND_COLOR,
        'icons': [
            {'src': static('icons/icon-192.png'), 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': static('icons/icon-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': static('icons/icon-maskable-512.png'), 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
    }
    response = HttpResponse(json.dumps(data), content_type='application/manifest+json')
    response['Cache-Control'] = 'no-cache'
    return response


@require_GET
def service_worker(request):
    shell_urls = [static(name) for name in SHELL_STATIC]
    # The cache name changes whenever the shell file URLs change (hashed on deploy),
    # so the activate step removes the old cache automatically.
    version = hashlib.md5(','.join(shell_urls).encode()).hexdigest()[:8]
    response = render(
        request,
        'pwa/sw.js',
        {
            'cache_name': f'status-window-{version}',
            'cache_prefix': 'status-window-',
            'shell_urls': json.dumps(shell_urls + [OFFLINE_URL]),
            'offline_url': OFFLINE_URL,
            'static_prefix': _static_prefix(),
        },
        content_type='application/javascript',
    )
    response['Service-Worker-Allowed'] = '/'
    return _no_cache(response)


@require_GET
def offline(request):
    return render(request, 'pwa/offline.html')
