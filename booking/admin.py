from django.contrib import admin, messages

from . import services
from .models import BookedSlot, Booking, Game, Offer, Station, Zone


class SlotInline(admin.TabularInline):
    model = BookedSlot
    extra = 0
    readonly_fields = ("station", "start", "price", "active")
    can_delete = False


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("short_ref", "user", "date", "status", "total", "refund_amount", "refunded", "checked_in_at")
    list_filter = ("status", "date", "refunded")
    search_fields = ("ref", "user__username", "user__email", "razorpay_payment_id")
    readonly_fields = ("ref", "razorpay_order_id", "razorpay_payment_id", "created_at", "paid_at")
    inlines = [SlotInline]
    actions = ["send_refunds"]

    @admin.action(description="Send refund for selected bookings")
    def send_refunds(self, request, queryset):
        done = 0
        for booking in queryset.filter(status__in=[Booking.CANCELLED, Booking.NEEDS_REFUND], refunded=False):
            if services.refund_booking(booking).refunded:
                done += 1
        self.message_user(request, f"{done} refund(s) sent.", messages.SUCCESS)


@admin.register(Station)
class StationAdmin(admin.ModelAdmin):
    list_display = ("name", "zone", "kind", "hourly_rate", "is_active")
    list_filter = ("zone", "kind", "is_active")
    list_editable = ("hourly_rate", "is_active")


admin.site.register(Zone)
admin.site.register(Game)


@admin.register(Offer)
class OfferAdmin(admin.ModelAdmin):
    list_display = ("code", "percent", "max_discount", "min_slots", "valid_to", "active")
