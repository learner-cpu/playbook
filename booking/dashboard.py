"""Staff dashboard numbers. Everything is grouped by *play date* so revenue and utilisation line up."""
from django.db.models import Count, Sum
from django.db.models.functions import ExtractHour

from . import services
from .models import BookedSlot, Booking, Station


def _pct(value, top):
    return round(100 * float(value or 0) / float(top), 1) if top else 0


def build(start, end):
    days = (end - start).days + 1
    confirmed = Booking.objects.filter(status=Booking.CONFIRMED, date__range=(start, end))
    slots = BookedSlot.objects.filter(active=True, booking__in=confirmed)

    totals = confirmed.aggregate(revenue=Sum("total"), count=Count("id"), discounts=Sum("discount"))
    slots_sold = slots.count()
    hours = services.open_hours()
    capacity = Station.objects.filter(is_active=True).count() * len(hours) * days

    by_day = list(confirmed.values("date").annotate(revenue=Sum("total"), bookings=Count("id")).order_by("date"))
    top_day = max((d["revenue"] for d in by_day), default=0)
    for d in by_day:
        d["pct"] = _pct(d["revenue"], top_day)

    by_zone = list(
        slots.values("station__zone__name").annotate(slots=Count("id"), revenue=Sum("price")).order_by("-revenue")
    )
    by_station = list(
        slots.values("station__name", "station__zone__name")
        .annotate(slots=Count("id"), revenue=Sum("price"))
        .order_by("-slots", "station__name")[:10]
    )
    top_station = max((s["slots"] for s in by_station), default=0)
    for s in by_station:
        s["pct"] = _pct(s["slots"], top_station)

    peak = {row["hour"]: row["n"] for row in slots.annotate(hour=ExtractHour("start")).values("hour").annotate(n=Count("id"))}
    top_hour = max(peak.values(), default=0)
    peak_hours = [
        {"label": services.hour_label(h), "n": peak.get(h, 0), "pct": _pct(peak.get(h, 0), top_hour)} for h in hours
    ]

    offers = list(
        confirmed.exclude(offer=None).values("offer__code").annotate(uses=Count("id"), given=Sum("discount")).order_by("-uses")
    )
    refunds_due = Booking.objects.filter(refund_amount__gt=0, refunded=False)

    return {
        "revenue": totals["revenue"] or 0,
        "bookings": totals["count"] or 0,
        "discounts": totals["discounts"] or 0,
        "slots_sold": slots_sold,
        "utilisation": _pct(slots_sold, capacity),
        "avg_booking": round(float(totals["revenue"] or 0) / totals["count"], 2) if totals["count"] else 0,
        "by_day": by_day,
        "by_zone": by_zone,
        "by_station": by_station,
        "peak_hours": peak_hours,
        "offers": offers,
        "refunds_due": refunds_due.count(),
        "refunds_due_amount": refunds_due.aggregate(t=Sum("refund_amount"))["t"] or 0,
        "checked_in": confirmed.exclude(checked_in_at=None).count(),
    }
