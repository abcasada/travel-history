"""Photo files go with their rows (D-220): deleting a photo deletes its two files, deleting a
trip its photo folder (the database removes the trip's photo rows itself, D-50), each only once
the transaction has committed, so a rolled-back delete keeps them."""

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from travel.trips.models import Trip

from . import store
from .models import Media


@receiver(post_delete, sender=Media, dispatch_uid="media-delete-files")
def delete_photo_files(sender, instance: Media, **kwargs) -> None:  # noqa: ARG001
    paths = [p for p in (instance.display_path, instance.thumb_path) if p]
    if instance.source == Media.Source.LOCAL and paths:
        transaction.on_commit(lambda: store.delete_files(*paths))


@receiver(post_delete, sender=Trip, dispatch_uid="media-delete-trip-folder")
def delete_trip_folder(sender, instance: Trip, **kwargs) -> None:  # noqa: ARG001
    trip_id = instance.pk
    transaction.on_commit(lambda: store.delete_trip_dir(trip_id))
