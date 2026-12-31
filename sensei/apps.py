from django.apps import AppConfig


class SenseiConfig(AppConfig):
    """App config for the Mitoshi Sensei coach."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "sensei"

    def ready(self):
        from .returning import connect_return_notice_signals

        connect_return_notice_signals()
