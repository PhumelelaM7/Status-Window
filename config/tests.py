import json
import tempfile

from django.core.management import call_command
from django.test import override_settings

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse


class ManifestTests(TestCase):
    def test_manifest_is_valid_json_with_required_keys(self):
        response = self.client.get('/manifest.webmanifest')
        self.assertEqual(response.status_code, 200)
        self.assertIn('manifest+json', response['Content-Type'])
        data = json.loads(response.content)
        for key in ('name', 'short_name', 'start_url', 'scope', 'display',
                    'theme_color', 'background_color', 'icons'):
            self.assertIn(key, data)
        self.assertEqual(data['name'], 'Status Window')
        self.assertEqual(data['display'], 'standalone')
        self.assertEqual(data['start_url'], '/')
        self.assertEqual(data['scope'], '/')

    def test_manifest_has_192_512_and_maskable_icons(self):
        data = json.loads(self.client.get('/manifest.webmanifest').content)
        sizes = {(i['sizes'], i['purpose']) for i in data['icons']}
        self.assertIn(('192x192', 'any'), sizes)
        self.assertIn(('512x512', 'any'), sizes)
        self.assertIn(('512x512', 'maskable'), sizes)

    def test_manifest_is_public(self):
        # The browser fetches it without credentials, so it must not need a login.
        self.assertEqual(self.client.get('/manifest.webmanifest').status_code, 200)


class ServiceWorkerTests(TestCase):
    def test_service_worker_served_at_root_as_javascript(self):
        response = self.client.get('/sw.js')
        self.assertEqual(response.status_code, 200)
        self.assertIn('javascript', response['Content-Type'])
        self.assertEqual(response['Service-Worker-Allowed'], '/')
        self.assertIn('no-cache', response['Cache-Control'])

    def test_service_worker_precaches_offline_page_and_never_caches_posts(self):
        body = self.client.get('/sw.js').content.decode()
        self.assertIn('/offline/', body)
        self.assertIn('/static/css/style.css', body)
        self.assertIn('request.method !== "GET"', body)
        self.assertIn('cache: "no-store"', body)
        self.assertIn("isHtmlResponse", body)

    def test_offline_page_is_public_and_has_no_user_data(self):
        User.objects.create_user('secretname', password='pw12345!x')
        self.client.login(username='secretname', password='pw12345!x')
        response = self.client.get(reverse('pwa_offline'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'offline')
        self.assertNotContains(response, 'secretname')


class BaseTemplateTests(TestCase):
    def test_login_page_links_manifest_and_registers_service_worker(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'rel="manifest"')
        self.assertContains(response, 'name="theme-color"')
        self.assertContains(response, 'rel="apple-touch-icon"')
        self.assertContains(response, 'apple-mobile-web-app-capable')
        self.assertContains(response, 'serviceWorker.register')


class HashedStaticFilesTests(TestCase):
    """Production uses hashed static file names; make sure the PWA views cope."""

    def test_pwa_views_work_with_manifest_static_storage(self):
        with tempfile.TemporaryDirectory() as static_root:
            storages = {
                'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
                'staticfiles': {
                    'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
                },
            }
            with override_settings(STATIC_ROOT=static_root, STORAGES=storages):
                call_command('collectstatic', interactive=False, verbosity=0)
                sw = self.client.get('/sw.js')
                self.assertEqual(sw.status_code, 200)
                self.assertRegex(sw.content.decode(), r'/static/css/style\.[0-9a-f]+\.css')
                manifest = self.client.get('/manifest.webmanifest')
                self.assertEqual(manifest.status_code, 200)
                self.assertRegex(manifest.content.decode(), r'icon-192\.[0-9a-f]+\.png')
                self.assertEqual(self.client.get('/offline/').status_code, 200)
