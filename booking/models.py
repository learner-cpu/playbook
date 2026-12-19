import uuid
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from .errors import BookingError

KINDS = [
    ("PC", "Gaming PC"),
    ("PS5", "PlayStation 5"),
    ("XBOX", "Xbox"),
    ("VR", "VR"),
    ("SIM", "Racing sim"),
]


class Zone(models.Model):
    """A room or area of the cafe (the 'screen' in CineBook)."""

    name = models.CharField(max_length=60, unique=True)
    blurb = models.CharField(max_length=160, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name


class Station(models.Model):
    """One bookable machine (the 'seat' in CineBook)."""

    zone = models.ForeignKey(Zone, on_delete=models.PROTECT, related_name="stations")
    name = models.CharField(max_length=40, unique=True)
    kind = models.CharField(max_length=5, choices=KINDS)
    hourly_rate = models.DecimalField(max_digits=8, decimal_places=2)
    specs = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["zone__order", "name"]

    def __str__(self):
        return self.name


class Game(models.Model):
    """The library shown on the site (the 'movie' in CineBook). No artwork is stored."""

    title = models.CharField(max_length=80)
    genre = models.CharField(max_length=40)
    platform = models.CharField(max_length=5, choices=KINDS)
    players = models.CharField(max_length=10, default="1")
    featured = models.BooleanField(default=False)

    class Meta:
        ordering = ["platform", "title"]

    def __str__(self):
        return f"{self.title} ({self.platform})"


class Offer(models.Model):
    code = models.CharField(max_length=20, unique=True)
    description = models.CharField(max_length=120)
    percent = models.PositiveSmallIntegerField(help_text="1-100")
    max_discount = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    min_slots = models.PositiveSmallIntegerField(default=1)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_to = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.code

    def validate_for(self, slot_count, now=None):
        now = now or timezone.now()
        if not self.active or (self.valid_from and now < self.valid_from) or (self.valid_to and now > self.valid_to):
            raise BookingError("That code isn't valid right now.")
        if slot_count < self.min_slots:
            raise BookingError(f"{self.code} needs at least {self.min_slots} hours booked.")

    def discount_for(self, subtotal):
        discount = (Decimal(subtotal) * self.percent / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
        if self.max_discount is not None:
            discount = min(discount, self.max_discount)
        return min(discount, Decimal(subtotal))


class Booking(models.Model):
    HELD, CONFIRMED, CANCELLED, EXPIRED, NEEDS_REFUND = "held", "confirmed", "cancelled", "expired", "needs_refund"
    STATUSES = [
        (HELD, "Held"),
        (CONFIRMED, "Confirmed"),
        (CANCELLED, "Cancelled"),
        (EXPIRED, "Expired"),
        (NEEDS_REFUND, "Needs refund"),
    ]

    ref = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bookings")
    status = models.CharField(max_length=14, choices=STATUSES, default=HELD, db_index=True)
    date = models.DateField(db_index=True)
    subtotal = models.DecimalField(max_digits=9, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=9, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=9, decimal_places=2, default=0)
    offer = models.ForeignKey(Offer, null=True, blank=True, on_delete=models.SET_NULL)
    hold_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    razorpay_order_id = models.CharField(max_length=40, blank=True, db_index=True)
    razorpay_payment_id = models.CharField(max_length=40, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    refund_amount = models.DecimalField(max_digits=9, decimal_places=2, default=0)
    refunded = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{str(self.ref)[:8]} · {self.user} · {self.date}"

    @property
    def short_ref(self):
        return str(self.ref)[:8].upper()

    @property
    def seconds_left(self):
        if self.status != self.HELD or not self.hold_expires_at:
            return 0
        return max(0, int((self.hold_expires_at - timezone.now()).total_seconds()))

    @property
    def is_live_hold(self):
        return self.seconds_left > 0

    def active_slots(self):
        return self.slots.filter(active=True).select_related("station").order_by("start", "station__name")


class BookedSlot(models.Model):
    """One station for one hour. Only one *active* row per station+hour can exist (DB-enforced),
    which is what makes double-booking impossible even under concurrent requests."""

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="slots")
    station = models.ForeignKey(Station, on_delete=models.PROTECT, related_name="booked_slots")
    start = models.DateTimeField()
    price = models.DecimalField(max_digits=8, decimal_places=2)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["start", "station_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["station", "start"], condition=Q(active=True), name="uniq_active_station_slot"
            )
        ]
        indexes = [models.Index(fields=["start", "active"])]

    def __str__(self):
        return f"{self.station} @ {self.start:%d %b %H:%M}"
