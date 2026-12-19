import csv
import json
from datetime import date, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required, user_passes_test
from django.db.models import Prefetch
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import dashboard as dash
from . import services
from .errors import BookingError
from .forms import RegisterForm
from .models import BookedSlot, Booking, Game, KINDS, Offer, Station
from .tickets import qr_png

staff_required = user_passes_test(lambda u: u.is_active and u.is_staff, login_url="login")


def _parse_day(raw):
    today = timezone.localdate()
    try:
        day = date.fromisoformat(raw or "")
    except ValueError:
        # No day chosen: if today's last slot has already started, open on tomorrow instead.
        if timezone.localtime().hour >= settings.CAFE_CLOSE_HOUR - 1:
            return today + timedelta(days=1)
        return today
    last = today + timedelta(days=settings.BOOKING_WINDOW_DAYS)
    return min(max(day, today), last)


def _own_booking(request, ref):
    booking = get_object_or_404(Booking.objects.select_related("offer"), ref=ref)
    if booking.user_id != request.user.id and not request.user.is_staff:
        raise Http404
    return booking


# ---------- browsing ----------
def _taken_map(day, user):
    """{(station_id, hour): 'taken' | 'mine'} for every active slot that day."""
    hours = services.open_hours()
    lo = services.slot_start(day, hours[0])
    hi = services.slot_start(day, hours[-1]) + timedelta(hours=1)
    rows = BookedSlot.objects.filter(active=True, start__gte=lo, start__lt=hi).select_related("booking")
    taken = {}
    for row in rows:
        mine = user.is_authenticated and row.booking.user_id == user.id
        taken[(row.station_id, timezone.localtime(row.start).hour)] = "mine" if mine else "taken"
    return taken


def _grid(day, user):
    services.release_expired()
    now = timezone.now()
    taken = _taken_map(day, user)
    hours = services.open_hours()
    zones = {}
    stations = Station.objects.filter(is_active=True).select_related("zone")
    for station in stations:
        cells = []
        for hour in hours:
            if (station.id, hour) in taken:
                state = taken[(station.id, hour)]
            elif services.slot_start(day, hour) <= now:
                state = "past"
            else:
                state = "free"
            cells.append({"hour": hour, "key": f"{station.id}:{hour}", "state": state})
        zones.setdefault(station.zone_id, {"zone": station.zone, "rows": []})["rows"].append(
            {"station": station, "cells": cells}
        )
    return list(zones.values())


def home(request):
    day = _parse_day(request.GET.get("date"))
    today = timezone.localdate()
    tabs = [today + timedelta(days=i) for i in range(7)]
    now = timezone.now()
    offers = [
        o
        for o in Offer.objects.filter(active=True)
        if (not o.valid_from or o.valid_from <= now) and (not o.valid_to or o.valid_to >= now)
    ]
    games = {}
    for game in Game.objects.all():
        games.setdefault(game.get_platform_display(), []).append(game)
    return render(
        request,
        "home.html",
        {
            "day": day,
            "tabs": tabs,
            "today": today,
            "hours": [{"hour": h, "label": services.hour_label(h)} for h in services.open_hours()],
            "zones": _grid(day, request.user),
            "max_slots": settings.MAX_SLOTS_PER_BOOKING,
            "offers": offers,
            "games": games,
        },
    )


@require_GET
def availability(request):
    day = _parse_day(request.GET.get("date"))
    services.release_expired()
    taken = _taken_map(day, request.user)
    return JsonResponse({"states": {f"{sid}:{hour}": state for (sid, hour), state in taken.items()}})


# ---------- booking flow ----------
@login_required
@require_POST
def hold(request):
    day = _parse_day(request.POST.get("date"))
    picks = []
    try:
        for raw in request.POST.getlist("slots"):
            sid, hour = raw.split(":")
            picks.append((int(sid), int(hour)))
        booking = services.hold_slots(request.user, day, picks)
    except ValueError:
        messages.error(request, "Something was off with that selection. Pick your slots again.")
        return redirect(f"/?date={day.isoformat()}")
    except BookingError as exc:
        messages.error(request, str(exc))
        return redirect(f"/?date={day.isoformat()}")
    return redirect("summary", ref=booking.ref)


@login_required
def summary(request, ref):
    booking = _own_booking(request, ref)
    if booking.status == Booking.CONFIRMED:
        return redirect("ticket", ref=booking.ref)
    if not booking.is_live_hold:
        services.release_expired()
        messages.error(request, "Your hold ran out and the slots were released. Pick them again.")
        return redirect(f"/?date={booking.date.isoformat()}")
    return render(request, "summary.html", {"booking": booking, "slots": booking.active_slots()})


@login_required
@require_POST
def offer(request, ref):
    booking = _own_booking(request, ref)
    try:
        if request.POST.get("remove"):
            services.remove_offer(booking)
            messages.success(request, "Code removed.")
        else:
            services.apply_offer(booking, request.POST.get("code"))
            messages.success(request, f"{booking.offer.code} applied. You save ₹{booking.discount}.")
    except BookingError as exc:
        messages.error(request, str(exc))
    return redirect("summary", ref=booking.ref)


@login_required
def pay(request, ref):
    booking = _own_booking(request, ref)
    if booking.status == Booking.CONFIRMED:
        return redirect("ticket", ref=booking.ref)
    try:
        services.start_payment(booking)
    except BookingError as exc:
        messages.error(request, str(exc))
        return redirect(f"/?date={booking.date.isoformat()}")
    except Exception:
        messages.error(request, "We couldn't reach the payment provider. Try again in a moment.")
        return redirect("summary", ref=booking.ref)

    if booking.total <= 0:  # fully discounted
        services.confirm_payment(booking.pk, "free")
        return redirect("ticket", ref=booking.ref)
    if not services.razorpay_configured() and not services.dev_payments_enabled():
        messages.error(request, "Online payment isn't set up yet. Please ask the cafe.")
        return redirect("summary", ref=booking.ref)
    return render(
        request,
        "pay.html",
        {
            "booking": booking,
            "slots": booking.active_slots(),
            "razorpay_key": settings.RAZORPAY_KEY_ID,
            "amount_paise": int(booking.total * 100),
            "dev_mode": services.dev_payments_enabled(),
        },
    )


@login_required
@require_POST
def dev_pay(request, ref):
    if not services.dev_payments_enabled():
        raise Http404
    booking = _own_booking(request, ref)
    try:
        services.start_payment(booking)
    except BookingError as exc:
        messages.error(request, str(exc))
        return redirect("summary", ref=booking.ref)
    services.confirm_payment(booking.pk, "dev_payment")
    messages.success(request, "Test payment accepted (local mode).")
    return redirect("ticket", ref=booking.ref)


@login_required
@require_POST
def payment_callback(request):
    order_id = request.POST.get("razorpay_order_id", "")
    payment_id = request.POST.get("razorpay_payment_id", "")
    booking = Booking.objects.filter(razorpay_order_id=order_id).first() if order_id else None
    if not booking or booking.user_id != request.user.id:
        messages.error(request, "We couldn't match that payment to a booking. If you were charged, it will be refunded.")
        return redirect("my_bookings")
    ok = services.verify_signature(order_id, payment_id, request.POST.get("razorpay_signature"))
    try:
        ok = ok and services.payment_is_genuine(booking, payment_id)
    except Exception:
        ok = False
    if not ok:
        messages.error(request, "We couldn't verify that payment. If you were charged, it will be refunded.")
        return redirect("my_bookings")
    booking = services.confirm_payment(booking.pk, payment_id)
    if booking.status == Booking.NEEDS_REFUND:
        messages.error(request, "Payment received, but those slots were taken meanwhile. We'll refund you in full.")
        return redirect("my_bookings")
    return redirect("ticket", ref=booking.ref)


@csrf_exempt
@require_POST
def payment_webhook(request):
    """Razorpay calls this for payments that finish after the guest has left the page."""
    if not services.verify_webhook(request.body, request.headers.get("X-Razorpay-Signature")):
        return HttpResponse(status=400)
    try:
        event = json.loads(request.body)
        if event.get("event") == "payment.captured":
            entity = event["payload"]["payment"]["entity"]
            booking = Booking.objects.filter(razorpay_order_id=entity.get("order_id")).first()
            if booking and int(entity.get("amount", 0)) == int(booking.total * 100):
                services.confirm_payment(booking.pk, entity["id"])
    except (KeyError, ValueError, TypeError):
        return HttpResponse(status=400)
    return HttpResponse("ok")


# ---------- tickets ----------
@login_required
def ticket(request, ref):
    booking = _own_booking(request, ref)
    if booking.status == Booking.HELD:
        return redirect("summary", ref=booking.ref)
    return render(request, "ticket.html", {"booking": booking, "slots": booking.slots.filter(active=True).select_related("station").order_by("start")})


@login_required
def ticket_qr(request, ref):
    booking = _own_booking(request, ref)
    return HttpResponse(qr_png(str(booking.ref)), content_type="image/png")


@login_required
def my_bookings(request):
    services.release_expired()
    now = timezone.now()
    bookings = list(
        Booking.objects.filter(user=request.user)
        .exclude(status__in=[Booking.EXPIRED])
        .prefetch_related(Prefetch("slots", queryset=BookedSlot.objects.select_related("station").order_by("start")))
    )
    for b in bookings:
        active = [s for s in b.slots.all() if s.active]
        b.slot_list = active
        b.can_cancel = (
            b.status == Booking.CONFIRMED
            and bool(active)
            and active[0].start - now >= timedelta(hours=settings.CANCEL_BEFORE_HOURS)
        )
    return render(request, "my_bookings.html", {"bookings": bookings, "cancel_hours": settings.CANCEL_BEFORE_HOURS})


@login_required
@require_POST
def cancel(request, ref):
    booking = _own_booking(request, ref)
    try:
        booking = services.cancel_booking(booking, request.user)
        messages.success(request, "Booking cancelled. Your refund is on its way." if booking.refunded else "Booking cancelled. Your refund will be processed shortly.")
    except BookingError as exc:
        messages.error(request, str(exc))
    return redirect("my_bookings")


# ---------- accounts ----------
def register(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, f"Welcome to {settings.CAFE_NAME}, {user.username}.")
        return redirect("home")
    return render(request, "registration/register.html", {"form": form})


# ---------- staff ----------
@staff_required
def checkin(request):
    result = None
    if request.method == "POST":
        try:
            result = services.check_in(request.POST.get("ref", "").strip())
            messages.success(request, f"Checked in {result.user.username}.")
        except BookingError as exc:
            messages.error(request, str(exc))
    return render(request, "checkin.html", {"result": result, "slots": result.active_slots() if result else []})


def _range(request):
    today = timezone.localdate()
    try:
        start = date.fromisoformat(request.GET.get("start", ""))
        end = date.fromisoformat(request.GET.get("end", ""))
    except ValueError:
        start, end = today - timedelta(days=6), today
    if end < start:
        start, end = end, start
    return start, min(end, start + timedelta(days=366))


@staff_required
def dashboard(request):
    start, end = _range(request)
    return render(request, "dashboard.html", {"start": start, "end": end, "d": dash.build(start, end)})


@staff_required
def dashboard_export(request):
    start, end = _range(request)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="bookings_{start}_{end}.csv"'
    writer = csv.writer(response)
    writer.writerow(["ref", "guest", "play_date", "slots", "subtotal", "discount", "total", "status", "offer", "checked_in"])
    for b in Booking.objects.filter(date__range=(start, end)).exclude(status__in=[Booking.HELD, Booking.EXPIRED]).select_related("user", "offer").order_by("date"):
        writer.writerow([b.ref, b.user.username, b.date, b.slots.filter(active=True).count(), b.subtotal, b.discount, b.total, b.status, b.offer.code if b.offer else "", "yes" if b.checked_in_at else "no"])
    return response
