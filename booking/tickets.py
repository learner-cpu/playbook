import io

import qrcode


def qr_png(text):
    """PNG bytes of a QR code. The ticket QR encodes Booking.ref (UUID), same as CineBook."""
    image = qrcode.make(text, box_size=8, border=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
