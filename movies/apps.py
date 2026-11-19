from django.apps import AppConfig


class MoviesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'movies'

    def ready(self):
        # Register custom system checks
        try:
            from . import checks  # noqa: F401
        except ImportError:
            pass
