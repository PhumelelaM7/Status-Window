from django.urls import path

from . import views

urlpatterns = [
    path("welcome/", views.sensei_welcome, name="sensei_welcome"),
    path("welcome/chat/", views.sensei_welcome_chat, name="sensei_welcome_chat"),
    path("", views.sensei_hud, name="sensei_hud"),
    path("chat/", views.sensei_chat, name="sensei_chat"),
    path("judge/", views.sensei_judge, name="sensei_judge"),
    path("status/", views.sensei_status, name="sensei_status"),
    path("recover/", views.sensei_recover, name="sensei_recover"),
    path("mind/complete/", views.sensei_mind_complete, name="sensei_mind_complete"),
    path("mind/quest/", views.sensei_mind_quest, name="sensei_mind_quest"),
    path("thoth/hall/", views.thoth_hall, name="thoth_hall"),
    path("thoth/<int:audience_id>/", views.thoth_audience, name="thoth_audience"),
    path(
        "thoth/<int:audience_id>/accept/",
        views.thoth_accept,
        name="thoth_accept",
    ),
    path("support/", views.support_form, name="sensei_support"),
    path("support/submit/", views.support_submit, name="sensei_support_submit"),
    path("waitlist/", views.waitlist_form, name="sensei_waitlist"),
    path("waitlist/submit/", views.waitlist_submit, name="sensei_waitlist_submit"),
    path("onboarding/", views.onboarding_redo, name="sensei_onboarding"),
    path("onboarding/answer/", views.onboarding_answer, name="sensei_onboarding_answer"),
    path("onboarding/skip/", views.onboarding_skip, name="sensei_onboarding_skip"),
    path("onboarding/accept/", views.onboarding_accept, name="sensei_onboarding_accept"),
    path("onboarding/adjust/", views.onboarding_adjust, name="sensei_onboarding_adjust"),
    path("reckoning/answer/", views.reckoning_answer, name="sensei_reckoning_answer"),
    path("reckoning/submit/", views.reckoning_submit, name="sensei_reckoning_submit"),
    path(
        "briefing/essentials/",
        views.briefing_essential_pick,
        name="briefing_essential_pick",
    ),
]
