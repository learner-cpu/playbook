"""Booking rules: slot holds, offers, payments, cancellations, check-in.
Views stay thin; everything that touches money or availability lives here."""
import hashlib
import hmac
import logging
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from .errors import BookingError, SlotUnavailable
from .models import BookedSlot, Booking, Offer, Station

log = logging.getLogger(__name__)


# ---------- time helpers ----------
def slot_start(day, hour):
    return timezone.make_aware(datetime.combine(day, time(hour=hour)))


def open_hours():
    return list(range(settings.CAFE_OPEN_HOUR, settings.CAFE_CLOSE_HOUR))


def hour_label(hour):
    return f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}"


# ---------- holds ----------
def release_expired(now=None):
    """Free slots of holds nobody paid for. Rows are kept (active=False) so a late payment can still claim them back."""
    now = now or timezone.now()
    with transaction.atomic():
        ids = list(
            Booking.objects.select_for_update()
            .filter(status=Booking.HELD, hold_expires_at__lt=now)
            .values_list("id", flat=True)
        )
        if ids:
            BookedSlot.objects.filter(booking_id__in=ids).update(active=False)
            Booking.objects.filter(id__in=ids).update(status=Booking.EXPIRED)
    return len(ids)


def hold_slots(user, day, picks):
    """picks = [(station_id, hour), ...]. All-or-nothing: either every slot is held or none is."""
    now = timezone.now()
    today = timezone.localdate()
    picks = sorted(set(picks))
    if not picks:
        raise BookingError("Pick at least one slot.")
    if len(picks) > settings.MAX_SLOTS_PER_BOOKING:
        raise BookingError(f"You can book up to {settings.MAX_SLOTS_PER_BOOKING} slots at once.")
    if not (today <= day <= today + timedelta(days=settings.BOOKING_WINDOW_DAYS)):
        raise BookingError(f"Choose a day within the next {settings.BOOKING_WINDOW_DAYS} days.")

    hours = set(open_hours())
    station_ids = {sid for sid, _ in picks}
    stations = {s.id: s for s in Station.objects.filter(id__in=station_ids, is_active=True)}
    if len(stations) != len(station_ids):
        raise BookingError("One of those stations isn't available.")
    for _, hour in picks:
        if hour not in hours:
            raise BookingError("That hour is outside opening time.")
        if slot_start(day, hour) <= now:
            raise BookingError("That hour has already started. Pick a later slot.")

    release_expired(now)
    subtotal = sum((stations[sid].hourly_rate for sid, _ in picks), Decimal("0"))
    try:
        with transaction.atomic():
            # Lock stations in id order so two guests grabbing overlapping sets can't deadlock.
            list(Station.objects.select_for_update().filter(id__in=station_ids).order_by("id"))
            old = list(
                Booking.objects.select_for_update()
                .filter(user=user, status=Booking.HELD)
                .values_list("id", flat=True)
            )
            if old:  # one live hold per guest
                BookedSlot.objects.filter(booking_id__in=old).update(active=False)
                Booking.objects.filter(id__in=old).update(status=Booking.EXPIRED)
            booking = Booking.objects.create(
                user=user,
                date=day,
                subtotal=subtotal,
                total=subtotal,
                hold_expires_at=now + timedelta(seconds=settings.HOLD_SECONDS),
            )
            BookedSlot.objects.bulk_create(
                [
                    BookedSlot(booking=booking, station_id=sid, start=slot_start(day, hour), price=stations[sid].hourly_rate)
                    for sid, hour in picks
                ]
            )
    except IntegrityError:
        raise SlotUnavailable("Someone just took one of those slots. Pick again.")
    return booking


# ---------- offers ----------
def _require_live_hold(booking):
    if booking.status != Booking.HELD or not booking.is_live_hold:
        raise BookingError("This hold has run out. Pick your slots again.")


def apply_offer(booking, code):
    _require_live_hold(booking)
    offer = Offer.objects.filter(code__iexact=(code or "").strip()).first()
    if not offer:
        raise BookingError("That code isn't valid right now.")
    offer.validate_for(booking.slots.filter(active=True).count())
    booking.offer = offer
    booking.discount = offer.discount_for(booking.subtotal)
    booking.total = booking.subtotal - booking.discount
    booking.razorpay_order_id = ""  # amount changed, so any earlier order is stale
    booking.save(update_fields=["offer", "discount", "total", "razorpay_order_id"])
    return booking


def remove_offer(booking):
    _require_live_hold(booking)
    booking.offer, booking.discount, booking.total, booking.razorpay_order_id = None, Decimal("0"), booking.subtotal, ""
    booking.save(update_fields=["offer", "discount", "total", "razorpay_order_id"])


# ---------- payments ----------
def razorpay_configured():
    return bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)


def dev_payments_enabled():
    """Local-only fake checkout so you can click through the flow before Razorpay keys exist."""
    return settings.DEBUG and not razorpay_configured()


def _client():
    import razorpay

    return razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))


def start_payment(booking):
    """Give the guest time to finish checkout and make sure a Razorpay order exists for the current total."""
    _require_live_hold(booking)
    booking.hold_expires_at = timezone.now() + timedelta(seconds=settings.PAYMENT_WINDOW_SECONDS)
    if razorpay_configured() and not booking.razorpay_order_id and booking.total > 0:
        order = _client().order.create(
            {
                "amount": int(booking.total * 100),
                "currency": "INR",
                "receipt": str(booking.ref)[:40],
                "notes": {"booking": str(booking.ref)},
            }
        )
        booking.razorpay_order_id = order["id"]
    booking.save(update_fields=["hold_expires_at", "razorpay_order_id"])
    return booking


def _sign(secret, message):
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify_signature(order_id, payment_id, signature):
    if not settings.RAZORPAY_KEY_SECRET:
        return False
    expected = _sign(settings.RAZORPAY_KEY_SECRET, f"{order_id}|{payment_id}".encode())
    return hmac.compare_digest(expected, signature or "")


def verify_webhook(body, signature):
    if not settings.RAZORPAY_WEBHOOK_SECRET:
        return False
    return hmac.compare_digest(_sign(settings.RAZORPAY_WEBHOOK_SECRET, body), signature or "")


def payment_is_genuine(booking, payment_id):
    """Ask Razorpay itself: right order, right amount, captured."""
    client = _client()
    payment = client.payment.fetch(payment_id)
    if payment.get("status") == "authorized":
        payment = client.payment.capture(payment_id, int(booking.total * 100))
    return (
        payment.get("status") == "captured"
        and payment.get("order_id") == booking.razorpay_order_id
        and int(payment.get("amount", 0)) == int(booking.total * 100)
    )


def confirm_payment(booking_id, payment_id, now=None):
    """Idempotent. A late payment (hold already released) tries to re-claim its slots;
    if someone else booked them in the meantime the booking becomes needs_refund."""
    now = now or timezone.now()
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking_id)
        if booking.status in (Booking.CONFIRMED, Booking.NEEDS_REFUND):
            return booking
        if booking.status not in (Booking.HELD, Booking.EXPIRED):
            return booking
        booking.razorpay_payment_id = payment_id
        booking.paid_at = now
        if booking.status == Booking.EXPIRED:
            lost = booking.slots.filter(start__lte=now).exists()
            if not lost:
                try:
                    with transaction.atomic():
                        booking.slots.update(active=True)
                except IntegrityError:
                    lost = True
            if lost:
                booking.status = Booking.NEEDS_REFUND
                booking.refund_amount = booking.total
                booking.save()
                return booking
        booking.status = Booking.CONFIRMED
        booking.hold_expires_at = None
        booking.save()
    transaction.on_commit(lambda: send_ticket_email(booking))
    return booking


def send_ticket_email(booking):
    try:
        lines = "\n".join(
            f"  {s.station.name}  {timezone.localtime(s.start):%a %d %b, %I:%M %p}" for s in booking.active_slots()
        )
        send_mail(
            f"Your {settings.CAFE_NAME} booking {booking.short_ref}",
            f"You're booked.\n\n{lines}\n\nTotal paid: ₹{booking.total}\n"
            f"Show this QR at the counter: {settings.SITE_URL}/ticket/{booking.ref}/\n",
            None,
            [booking.user.email] if booking.user.email else [],
            fail_silently=True,
        )
    except Exception:  # never let e-mail break a paid booking
        log.exception("ticket e-mail failed for %s", booking.ref)


# ---------- cancel / refund ----------
def refund_booking(booking):
    """Send the refund through Razorpay. Safe to call again if it failed before."""
    if booking.refunded or booking.refund_amount <= 0:
        return booking
    paid_online = razorpay_configured() and booking.razorpay_payment_id.startswith("pay_")
    if paid_online:
        try:
            _client().payment.refund(booking.razorpay_payment_id, {"amount": int(booking.refund_amount * 100)})
        except Exception:
            log.exception("refund failed for %s", booking.ref)
            return booking
    booking.refunded = True  # nothing was charged online (free or local test booking)
    booking.save(update_fields=["refunded"])
    return booking


def cancel_booking(booking, user):
    with transaction.atomic():
        booking = Booking.objects.select_for_update().get(pk=booking.pk)
        if booking.user_id != user.id and not user.is_staff:
            raise BookingError("That booking isn't yours.")
        if booking.status != Booking.CONFIRMED:
            raise BookingError("Only confirmed bookings can be cancelled.")
        first = booking.active_slots().first()
        if first and first.start - timezone.now() < timedelta(hours=settings.CANCEL_BEFORE_HOURS):
            raise BookingError(
                f"Bookings can be cancelled up to {settings.CANCEL_BEFORE_HOURS} hours before the first slot."
            )
        booking.slots.update(active=False)
        booking.status = Booking.CANCELLED
        booking.refund_amount = booking.total
        booking.save(update_fields=["status", "refund_amount"])
    return refund_booking(booking)


# ---------- counter check-in ----------
def check_in(ref):
    try:
        booking = Booking.objects.select_related("user").get(ref=ref)
    except (Booking.DoesNotExist, ValueError):
        raise BookingError("No booking found for that code.")
    if booking.status != Booking.CONFIRMED:
        raise BookingError(f"This booking is {booking.get_status_display().lower()}, not confirmed.")
    if booking.date != timezone.localdate():
        raise BookingError(f"This booking is for {booking.date:%a %d %b}, not today.")
    if booking.checked_in_at:
        raise BookingError(f"Already checked in at {timezone.localtime(booking.checked_in_at):%I:%M %p}.")
    booking.checked_in_at = timezone.now()
    booking.save(update_fields=["checked_in_at"])
    return booking
