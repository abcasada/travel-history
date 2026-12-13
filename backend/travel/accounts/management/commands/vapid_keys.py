"""Web Push's VAPID key (auth.md §7.5, work-order item 37). Prints a new private key as the
`.env` line; the public key browsers subscribe with is derived from it at runtime.

  ./dev vapid-keys                  development: writes the line into .env (once)
  ./dev manage vapid_keys           prints it, e.g. for .env.prod (docs/go-live.md)
  ./dev manage vapid_keys --public  the public key of the configured VAPID_PRIVATE_KEY

Keep the private key secret (it signs every push). Replacing it unsubscribes every browser:
each one has to turn notifications on again."""

from django.core.management.base import BaseCommand, CommandError

from travel.accounts import webpush


class Command(BaseCommand):
    help = "Print a new VAPID private key as a .env line (or the configured key's public key)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--public", action="store_true", help="print the configured key's public key"
        )

    def handle(self, *_args, public, **_options):
        if public:
            key = webpush.public_key()
            if key is None:
                raise CommandError("VAPID_PRIVATE_KEY is empty or not a P-256 key")
            self.stdout.write(key)
            return
        self.stdout.write(f"VAPID_PRIVATE_KEY={webpush.generate_private_key()}")
