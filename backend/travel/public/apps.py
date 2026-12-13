from django.apps import AppConfig


class PublicConfig(AppConfig):
    name = "travel.public"
    label = "public"

    def ready(self) -> None:
        from django.db.models.signals import post_migrate

        from .builder import sync_after_migrate

        # `migrate` runs as the owner role: the one moment the radius setting reaches the
        # database (D-420).
        post_migrate.connect(sync_after_migrate, sender=self)
