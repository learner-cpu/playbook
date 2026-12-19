from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from booking.models import Game, Offer, Station, Zone

ZONES = [
    ("PC Arena", "Eight high-refresh rigs for esports and shooters", 1),
    ("Console Lounge", "Couch-style PS5 and Xbox pods", 2),
    ("VR Room", "Clear floor space, two headsets", 3),
    ("Racing Sims", "Wheel, pedals and a bucket seat", 4),
]
# (zone, name prefix, kind, count, rate, specs)
STATIONS = [
    ("PC Arena", "PC", "PC", 4, "120", "RTX 4060, 165 Hz"),
    ("PC Arena", "PC-Pro", "PC", 4, "160", "RTX 4070, 240 Hz"),
    ("Console Lounge", "PS5", "PS5", 4, "150", "55\" 4K, DualSense"),
    ("Console Lounge", "Xbox", "XBOX", 2, "150", "55\" 4K, Series X"),
    ("VR Room", "VR", "VR", 2, "300", "Quest 3"),
    ("Racing Sims", "Sim", "SIM", 2, "250", "Wheel + pedals, triple screen"),
]
GAMES = [
    ("Valorant", "Tactical shooter", "PC", "5", True),
    ("Counter-Strike 2", "Tactical shooter", "PC", "5", False),
    ("Dota 2", "MOBA", "PC", "5", False),
    ("Fortnite", "Battle royale", "PC", "1-4", False),
    ("EA Sports FC", "Football", "PS5", "1-4", True),
    ("Tekken 8", "Fighting", "PS5", "2", False),
    ("God of War Ragnarök", "Action adventure", "PS5", "1", False),
    ("Forza Horizon 5", "Racing", "XBOX", "1-2", False),
    ("Halo Infinite", "Shooter", "XBOX", "1-4", False),
    ("Beat Saber", "Rhythm", "VR", "1", True),
    ("Gran Turismo 7", "Racing", "SIM", "1", True),
]


class Command(BaseCommand):
    help = "Create demo zones, stations, games and offers (safe to re-run)."

    def handle(self, *args, **opts):
        zones = {}
        for name, blurb, order in ZONES:
            zones[name], _ = Zone.objects.update_or_create(name=name, defaults={"blurb": blurb, "order": order})
        n = 0
        for zone, prefix, kind, count, rate, specs in STATIONS:
            for i in range(1, count + 1):
                _, made = Station.objects.get_or_create(
                    name=f"{prefix}-{i:02d}",
                    defaults={"zone": zones[zone], "kind": kind, "hourly_rate": Decimal(rate), "specs": specs},
                )
                n += made
        for title, genre, platform, players, featured in GAMES:
            Game.objects.get_or_create(
                title=title, platform=platform, defaults={"genre": genre, "players": players, "featured": featured}
            )
        now = timezone.now()
        Offer.objects.get_or_create(
            code="WELCOME10",
            defaults={"description": "10% off your booking (up to ₹100)", "percent": 10, "max_discount": Decimal("100")},
        )
        Offer.objects.get_or_create(
            code="NIGHTOWL",
            defaults={"description": "20% off when you book 3 or more hours", "percent": 20, "min_slots": 3,
                      "valid_to": now + timedelta(days=90)},
        )
        self.stdout.write(self.style.SUCCESS(f"{n} new stations, {Station.objects.count()} total."))
        if settings.DEBUG and not User.objects.filter(username="admin").exists():
            User.objects.create_superuser("admin", "admin@example.com", "Admin@12345")
            self.stdout.write("Demo admin created (DEBUG only): admin / Admin@12345")
