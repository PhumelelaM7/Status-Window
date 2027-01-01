from django.urls import path
from . import views


urlpatterns = [
    path("goals/", views.goal_list, name="goal_list"),
    path("goals/add/", views.add_goal, name="add_goal"),
    path("goals/proof/", views.proof_archive, name="proof_archive"),
    path(
        "goals/proof/<int:report_id>/image/",
        views.proof_image,
        name="goal_proof_image",
    ),
    path("goals/<int:goal_id>/", views.goal_detail, name="goal_detail"),
    path("goals/<int:goal_id>/edit/", views.edit_goal, name="edit_goal"),
    path(
        "goals/<int:goal_id>/report/",
        views.report_goal_complete,
        name="report_goal_complete",
    ),
    path(
        "goals/<int:goal_id>/toggle-complete/",
        views.toggle_goal_complete,
        name="toggle_goal_complete",
    ),
]