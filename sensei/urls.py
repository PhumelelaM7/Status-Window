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
]
