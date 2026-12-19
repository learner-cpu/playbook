class BookingError(Exception):
    """A problem the guest can fix; the message is safe to show them."""


class SlotUnavailable(BookingError):
    pass
