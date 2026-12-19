import threading
from datetime import timedelta
from decimal import Decimal
from unittest import skipUnless

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import services
from .errors import BookingError, SlotUnavailable
from .models import BookedSlot, Booking, Offer, Station, Zone


FAST_HASH = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


def make_world():
    zone = Zone.objects.create(name="PC Arena", order=1)
    pcs = [Station.objects.create(zone=zone, name=f"PC-{i}", kind="PC", hourly_rate=Decimal("100")) for i in range(3)]
    return pcs


def tomorrow():
    return timezone.localdate() + timedelta(days=1)


@FAST_HASH
class HoldTests(TestCase):
    def setUp(self):
        self.pcs = make_world()
        self.a = User.objects.create_user("a", "a@x.com", "pw12345!")
        self.b = User.objects.create_user("b", "b@x.com", "pw12345!")

    def test_hold_prices_and_blocks_second_guest(self):
        booking = services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15), (self.pcs[0].id, 16)])
        self.assertEqual(booking.total, Decimal("200"))
        with self.assertRaises(SlotUnavailable):
            services.hold_slots(self.b, tomorrow(), [(self.pcs[1].id, 15), (self.pcs[0].id, 16)])
        # all-or-nothing: the free half of b's request must not be held
        self.assertFalse(BookedSlot.objects.filter(station=self.pcs[1], active=True).exists())

    def test_same_station_other_hour_is_fine(self):
        services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15)])
        services.hold_slots(self.b, tomorrow(), [(self.pcs[0].id, 16)])

    def test_expired_hold_is_released(self):
        first = services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15)])
        Booking.objects.filter(pk=first.pk).update(hold_expires_at=timezone.now() - timedelta(seconds=1))
        services.hold_slots(self.b, tomorrow(), [(self.pcs[0].id, 15)])
        first.refresh_from_db()
        self.assertEqual(first.status, Booking.EXPIRED)

    def test_new_hold_replaces_guests_old_hold(self):
        first = services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15)])
        services.hold_slots(self.a, tomorrow(), [(self.pcs[1].id, 15)])
        first.refresh_from_db()
        self.assertEqual(first.status, Booking.EXPIRED)
        services.hold_slots(self.b, tomorrow(), [(self.pcs[0].id, 15)])  # freed

    def test_validation(self):
        pc = self.pcs[0].id
        with self.assertRaises(BookingError):
            services.hold_slots(self.a, tomorrow(), [])
        with self.assertRaises(BookingError):
            services.hold_slots(self.a, tomorrow(), [(pc, 3)])  # closed
        with self.assertRaises(BookingError):
            services.hold_slots(self.a, timezone.localdate() - timedelta(days=1), [(pc, 15)])
        with self.assertRaises(BookingError):
            services.hold_slots(self.a, tomorrow(), [(pc, h) for h in range(11, 20)])  # 9 > max 8


@FAST_HASH
class OfferTests(TestCase):
    def setUp(self):
        self.pcs = make_world()
        self.u = User.objects.create_user("u", "u@x.com", "pw12345!")
        Offer.objects.create(code="TEN", description="10%", percent=10, max_discount=Decimal("15"))
        Offer.objects.create(code="BIG", description="50% for 3h", percent=50, min_slots=3)

    def test_percent_is_capped(self):
        b = services.hold_slots(self.u, tomorrow(), [(p.id, 15) for p in self.pcs])  # 300
        services.apply_offer(b, "ten")
        self.assertEqual(b.discount, Decimal("15.00"))
        self.assertEqual(b.total, Decimal("285.00"))

    def test_minimum_slots_enforced(self):
        b = services.hold_slots(self.u, tomorrow(), [(self.pcs[0].id, 15)])
        with self.assertRaises(BookingError):
            services.apply_offer(b, "BIG")
        with self.assertRaises(BookingError):
            services.apply_offer(b, "NOPE")

    def test_remove_restores_total(self):
        b = services.hold_slots(self.u, tomorrow(), [(self.pcs[0].id, 15)])
        services.apply_offer(b, "TEN")
        services.remove_offer(b)
        self.assertEqual(b.total, Decimal("100"))


@FAST_HASH
@override_settings(RAZORPAY_KEY_SECRET="sekret", RAZORPAY_WEBHOOK_SECRET="hook")
class PaymentTests(TestCase):
    def setUp(self):
        self.pcs = make_world()
        self.a = User.objects.create_user("a", "a@x.com", "pw12345!")
        self.b = User.objects.create_user("b", "b@x.com", "pw12345!")

    def test_signature_checks(self):
        good = services._sign("sekret", b"order_1|pay_1")
        self.assertTrue(services.verify_signature("order_1", "pay_1", good))
        self.assertFalse(services.verify_signature("order_1", "pay_2", good))
        self.assertFalse(services.verify_signature("order_1", "pay_1", ""))
        self.assertTrue(services.verify_webhook(b"{}", services._sign("hook", b"{}")))
        self.assertFalse(services.verify_webhook(b"{}", "bad"))

    def test_confirm_is_idempotent(self):
        b = services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15)])
        services.confirm_payment(b.pk, "pay_1")
        again = services.confirm_payment(b.pk, "pay_2")
        self.assertEqual(again.status, Booking.CONFIRMED)
        self.assertEqual(again.razorpay_payment_id, "pay_1")

    def test_late_payment_reclaims_free_slots(self):
        b = services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15)])
        Booking.objects.filter(pk=b.pk).update(hold_expires_at=timezone.now() - timedelta(seconds=1))
        services.release_expired()
        self.assertEqual(services.confirm_payment(b.pk, "pay_1").status, Booking.CONFIRMED)
        with self.assertRaises(SlotUnavailable):  # and the slot is really theirs again
            services.hold_slots(self.b, tomorrow(), [(self.pcs[0].id, 15)])

    def test_late_payment_after_slot_resold_needs_refund(self):
        b = services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15)])
        Booking.objects.filter(pk=b.pk).update(hold_expires_at=timezone.now() - timedelta(seconds=1))
        services.hold_slots(self.b, tomorrow(), [(self.pcs[0].id, 15)])
        result = services.confirm_payment(b.pk, "pay_1")
        self.assertEqual(result.status, Booking.NEEDS_REFUND)
        self.assertEqual(result.refund_amount, Decimal("100"))

    def test_cancel_rules_and_slot_release(self):
        b = services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15)])
        services.confirm_payment(b.pk, "dev_payment")
        with self.assertRaises(BookingError):
            services.cancel_booking(b, self.b)  # not theirs
        cancelled = services.cancel_booking(b, self.a)
        self.assertEqual(cancelled.status, Booking.CANCELLED)
        self.assertTrue(cancelled.refunded)  # nothing was charged online in tests
        services.hold_slots(self.b, tomorrow(), [(self.pcs[0].id, 15)])

    def test_too_late_to_cancel(self):
        soon = timezone.localtime() + timedelta(hours=1)
        if soon.date() != timezone.localdate() or soon.hour not in services.open_hours():
            self.skipTest("needs a bookable hour inside the cancellation window")
        b = services.hold_slots(self.a, soon.date(), [(self.pcs[0].id, soon.hour)])
        services.confirm_payment(b.pk, "dev_payment")
        with self.assertRaises(BookingError):
            services.cancel_booking(b, self.a)

    def test_check_in_once_and_only_today(self):
        b = services.hold_slots(self.a, tomorrow(), [(self.pcs[0].id, 15)])
        services.confirm_payment(b.pk, "dev_payment")
        with self.assertRaises(BookingError):
            services.check_in(b.ref)  # tomorrow's booking


@FAST_HASH
class FlowTests(TestCase):
    """Walks the real pages like a guest would (local test-payment mode)."""

    def setUp(self):
        self.pcs = make_world()
        self.user = User.objects.create_user("gamer", "g@x.com", "pw12345!")
        self.other = User.objects.create_user("other", "o@x.com", "pw12345!")
        self.staff = User.objects.create_user("boss", "b@x.com", "pw12345!", is_staff=True)
        self.c = Client()

    def test_home_loads_for_anonymous(self):
        r = self.c.get(reverse("home"))
        self.assertContains(r, "Pick your station")
        self.assertContains(r, "PC-0")

    def test_hold_requires_login(self):
        r = self.c.post(reverse("hold"), {"date": tomorrow().isoformat(), "slots": f"{self.pcs[0].id}:15"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/accounts/login/", r["Location"])

    @override_settings(DEBUG=True)
    def test_full_booking_flow(self):
        self.c.login(username="gamer", password="pw12345!")
        r = self.c.post(reverse("hold"), {"date": tomorrow().isoformat(), "slots": [f"{self.pcs[0].id}:15", f"{self.pcs[0].id}:16"]})
        booking = Booking.objects.get(user=self.user)
        self.assertRedirects(r, reverse("summary", args=[booking.ref]))
        self.assertContains(self.c.get(reverse("summary", args=[booking.ref])), "₹200")
        self.assertContains(self.c.get(reverse("pay", args=[booking.ref])), "Confirm test payment")
        r = self.c.post(reverse("dev_pay", args=[booking.ref]))
        self.assertRedirects(r, reverse("ticket", args=[booking.ref]))
        self.assertContains(self.c.get(reverse("ticket", args=[booking.ref])), "You're booked")
        qr = self.c.get(reverse("ticket_qr", args=[booking.ref]))
        self.assertEqual(qr["Content-Type"], "image/png")
        self.assertTrue(qr.content.startswith(b"\x89PNG"))
        self.assertContains(self.c.get(reverse("my_bookings")), "PC-0")

    def test_taken_slots_show_in_availability_api(self):
        services.hold_slots(self.other, tomorrow(), [(self.pcs[0].id, 15)])
        self.c.login(username="gamer", password="pw12345!")
        data = self.c.get(reverse("availability"), {"date": tomorrow().isoformat()}).json()
        self.assertEqual(data["states"][f"{self.pcs[0].id}:15"], "taken")

    def test_other_guests_cannot_see_ticket(self):
        b = services.hold_slots(self.other, tomorrow(), [(self.pcs[0].id, 15)])
        services.confirm_payment(b.pk, "dev_payment")
        self.c.login(username="gamer", password="pw12345!")
        self.assertEqual(self.c.get(reverse("ticket", args=[b.ref])).status_code, 404)
        self.assertEqual(self.c.get(reverse("ticket_qr", args=[b.ref])).status_code, 404)

    def test_dev_pay_disabled_without_debug(self):
        b = services.hold_slots(self.user, tomorrow(), [(self.pcs[0].id, 15)])
        self.c.login(username="gamer", password="pw12345!")
        with override_settings(DEBUG=False):
            self.assertEqual(self.c.post(reverse("dev_pay", args=[b.ref])).status_code, 404)

    def test_staff_pages_are_staff_only(self):
        self.c.login(username="gamer", password="pw12345!")
        for name in ("dashboard", "checkin", "dashboard_export"):
            self.assertEqual(self.c.get(reverse(name)).status_code, 302, name)
        self.c.login(username="boss", password="pw12345!")
        for name in ("dashboard", "checkin", "dashboard_export"):
            self.assertEqual(self.c.get(reverse(name)).status_code, 200, name)

    def test_dashboard_counts_revenue(self):
        b = services.hold_slots(self.user, tomorrow(), [(self.pcs[0].id, 15), (self.pcs[1].id, 15)])
        services.confirm_payment(b.pk, "dev_payment")
        self.c.login(username="boss", password="pw12345!")
        r = self.c.get(reverse("dashboard"), {"start": timezone.localdate().isoformat(), "end": tomorrow().isoformat()})
        self.assertContains(r, "₹200")
        self.assertEqual(r.context["d"]["slots_sold"], 2)

    def test_webhook_rejects_bad_signature(self):
        r = self.c.post(reverse("payment_webhook"), data="{}", content_type="application/json", HTTP_X_RAZORPAY_SIGNATURE="nope")
        self.assertEqual(r.status_code, 400)


@skipUnless(connection.vendor == "postgresql", "needs PostgreSQL for real concurrent connections")
class ConcurrencyTests(TransactionTestCase):
    def test_ten_guests_one_slot(self):
        pcs = make_world()
        users = [User.objects.create_user(f"u{i}", f"u{i}@x.com", "pw12345!") for i in range(10)]
        results, lock = [], threading.Lock()

        def grab(user):
            try:
                services.hold_slots(user, tomorrow(), [(pcs[0].id, 15)])
                outcome = "won"
            except SlotUnavailable:
                outcome = "lost"
            finally:
                connection.close()
            with lock:
                results.append(outcome)

        threads = [threading.Thread(target=grab, args=(u,)) for u in users]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results.count("won"), 1)
        self.assertEqual(results.count("lost"), 9)
