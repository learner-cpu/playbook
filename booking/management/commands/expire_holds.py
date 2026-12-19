from django.core.management.base import BaseCommand

from booking import services


class Command(BaseCommand):
    help = "Release unpaid holds. Not required (the site also does it on every page load); run from cron if you like."

    def handle(self, *args, **opts):
        self.stdout.write(f"Released {services.release_expired()} expired hold(s).")
