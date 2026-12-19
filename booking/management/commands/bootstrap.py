import os

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import BaseCommand

from booking.models import Station


class Command(BaseCommand):
    help = (
        "First-run setup for hosts without a shell. Safe on every deploy: "
        "adds starter stations only if there are none, and creates/updates the admin from "
        "ADMIN_USERNAME / ADMIN_PASSWORD / ADMIN_EMAIL when ADMIN_PASSWORD is set."
    )

    def handle(self, *args, **opts):
        if not Station.objects.exists():
            call_command("seed_demo")
            self.stdout.write("Added starter stations, games and offers. Edit them in /admin/.")

        username = os.environ.get("ADMIN_USERNAME", "").strip()
        password = os.environ.get("ADMIN_PASSWORD", "")
        if not (username and password):
            self.stdout.write("ADMIN_USERNAME / ADMIN_PASSWORD not set: no admin created.")
            return
        user, created = User.objects.get_or_create(username=username)
        user.is_staff = user.is_superuser = True
        user.email = os.environ.get("ADMIN_EMAIL", user.email)
        if created:  # only set the password the first time, so changing it later in the site sticks
            user.set_password(password)
        user.save()
        self.stdout.write(self.style.SUCCESS(f"Admin '{username}' {'created' if created else 'already exists'}."))
