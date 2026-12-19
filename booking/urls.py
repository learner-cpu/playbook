from django.urls import include, path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("api/availability/", views.availability, name="availability"),
    path("hold/", views.hold, name="hold"),
    path("booking/<uuid:ref>/", views.summary, name="summary"),
    path("booking/<uuid:ref>/offer/", views.offer, name="offer"),
    path("booking/<uuid:ref>/pay/", views.pay, name="pay"),
    path("booking/<uuid:ref>/dev-pay/", views.dev_pay, name="dev_pay"),
    path("booking/<uuid:ref>/cancel/", views.cancel, name="cancel"),
    path("payments/callback/", views.payment_callback, name="payment_callback"),
    path("payments/webhook/", views.payment_webhook, name="payment_webhook"),
    path("ticket/<uuid:ref>/", views.ticket, name="ticket"),
    path("ticket/<uuid:ref>/qr.png", views.ticket_qr, name="ticket_qr"),
    path("bookings/", views.my_bookings, name="my_bookings"),
    path("staff/checkin/", views.checkin, name="checkin"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("dashboard/export.csv", views.dashboard_export, name="dashboard_export"),
    path("accounts/register/", views.register, name="register"),
    path("accounts/", include("django.contrib.auth.urls")),
]
