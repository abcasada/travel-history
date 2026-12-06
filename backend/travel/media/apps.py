from django.apps import AppConfig


class MediaConfig(AppConfig):
    name = "travel.media"
    label = "media"

    def ready(self) -> None:
        from . import signals  # noqa: F401 (connects the receivers)
