"""Tests for the first-visit System notification sequence."""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from sensei.intro import (
    INTRO_ACCEPT,
    INTRO_CLOSE,
    INTRO_COOKIE,
    INTRO_HEADER,
    INTRO_QUALIFIED,
    INTRO_QUEST,
)


class SystemIntroVisitTests(TestCase):
    """Anonymous first visits see the intro; later visits see Mitoshi."""

    def test_anonymous_first_visit_renders_intro_markup_and_copy(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="system-intro"')
        self.assertContains(response, INTRO_HEADER)
        self.assertContains(response, "intro-wadjet")
        self.assertContains(response, INTRO_QUEST)
        self.assertContains(response, "You have been found worthy to become a")
        self.assertContains(response, "Hunter")
        self.assertContains(response, INTRO_ACCEPT)
        self.assertContains(response, "The System will seal itself in")
        self.assertContains(response, 'id="intro-countdown"')
        self.assertContains(response, ">10</span>")
        self.assertContains(response, "seconds if you choose not to accept.")
        self.assertNotContains(response, "NOTIFICATION")
        self.assertNotContains(response, "Secret Quest")
        self.assertContains(response, "intro-chamfer")
        self.assertContains(response, "intro-strike-glyphs")
        self.assertContains(response, "[ YES ]")
        self.assertContains(response, "[ NO ]")
        self.assertContains(response, "skip")
        self.assertContains(response, "intro-hunter")
        self.assertContains(response, "intro-check-mark")
        self.assertContains(response, "intro-glyph-band")
        self.assertContains(response, "intro-winged-sun")
        self.assertContains(response, "intro-scarab-node")
        self.assertContains(response, "intro-cartouche")
        self.assertContains(response, "glyph-ankh")
        self.assertContains(response, "glyph-wadjet")
        intro_html = response.content.decode()
        start = intro_html.find('id="system-intro"')
        end = intro_html.find('id="logged-out-welcome"')
        intro_block = intro_html[start:end]
        self.assertNotIn("—", intro_block)
        self.assertNotIn("–", intro_block)
        welcome = self.client.get(reverse("sensei_welcome"))
        self.assertContains(welcome, 'id="system-intro"')
        self.assertContains(welcome, INTRO_QUEST)

    def test_intro_cookie_renders_plain_welcome(self):
        self.client.cookies[INTRO_COOKIE] = "1"
        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        self.assertNotContains(root, 'id="system-intro"')
        self.assertNotContains(root, INTRO_QUEST)
        self.assertContains(root, "[ REGISTER ]")
        self.assertContains(root, "[ I HAVE AN ACCOUNT ]")
        self.assertContains(root, "mitoshi-portrait.jpg")
        welcome = self.client.get(reverse("sensei_welcome"))
        self.assertNotContains(welcome, 'id="system-intro"')
        self.assertContains(welcome, "[ REGISTER ]")

    def test_authenticated_users_do_not_get_the_intro(self):
        User.objects.create_user("hunter", password="test-pass-123")
        self.client.login(username="hunter", password="test-pass-123")
        root = self.client.get("/", follow=True)
        self.assertNotContains(root, 'id="system-intro"')
        self.assertNotContains(root, INTRO_QUEST)
        hud = self.client.get(reverse("sensei_hud"))
        self.assertNotContains(hud, 'id="system-intro"')
        forced = self.client.get("/?intro=1", follow=True)
        self.assertNotContains(forced, 'id="system-intro"')

    def test_intro_query_forces_the_sequence(self):
        self.client.cookies[INTRO_COOKIE] = "1"
        response = self.client.get("/?intro=1")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="system-intro"')
        self.assertContains(response, INTRO_QUEST)
        self.assertContains(response, INTRO_QUALIFIED.split(" Hunter")[0])
        welcome = self.client.get(reverse("sensei_welcome") + "?intro=1")
        self.assertContains(welcome, 'id="system-intro"')

    def test_yes_link_points_to_register(self):
        response = self.client.get("/")
        self.assertContains(
            response,
            'href="%s"' % reverse("signup"),
        )
        self.assertContains(response, 'id="intro-yes"')
        html = response.content.decode()
        self.assertIn('id="intro-yes"', html)
        self.assertIn('href="%s"' % reverse("signup"), html)
        yes_index = html.find('id="intro-yes"')
        href_index = html.find('href="%s"' % reverse("signup"), yes_index - 80)
        self.assertNotEqual(yes_index, -1)
        self.assertNotEqual(href_index, -1)

    def test_login_page_never_shows_the_intro(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="system-intro"')
        self.assertNotContains(response, INTRO_QUEST)
        forced = self.client.get(reverse("login") + "?intro=1")
        self.assertNotContains(forced, 'id="system-intro"')
        signup = self.client.get(reverse("signup"))
        self.assertNotContains(signup, 'id="system-intro"')

    def test_intro_copy_constants_avoid_dash_punctuation(self):
        for line in (INTRO_QUEST, INTRO_QUALIFIED, INTRO_ACCEPT, INTRO_CLOSE, INTRO_HEADER):
            self.assertNotIn("—", line)
            self.assertNotIn("–", line)
