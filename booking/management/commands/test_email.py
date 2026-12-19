from django.core.mail import send_mail
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Send a test e-mail: test_email you@example.com"

    def add_arguments(self, parser):
        parser.add_argument("to")

    def handle(self, *args, **opts):
        send_mail("PlayBook test e-mail", "If you can read this, e-mail works.", None, [opts["to"]])
        self.stdout.write(self.style.SUCCESS("Sent (or printed above if no SMTP credentials are set)."))
