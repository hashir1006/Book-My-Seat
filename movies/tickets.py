"""
movies/tickets.py
Professional cinema ticket PDF generation and QR-code integration using ReportLab and qrcode.
"""

import io
import os
from django.conf import settings
from django.utils import timezone
import qrcode
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage, KeepTogether
)
from reportlab.lib.units import inch

from .models import Booking, PaymentTransaction


def generate_ticket_qr_image_bytes(verification_url):
    """
    Generates a high-contrast QR code PNG byte stream for a verification URL.
    """
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(verification_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#111827", back_color="#FFFFFF")
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    buf.seek(0)
    return buf


def generate_ticket_pdf(booking, request=None):
    """
    Generates a polished, professional cinema ticket PDF in bytes for a given Booking.
    Groups related seat bookings sharing the same booking_reference or payment.
    Handles cancellations, refunds, and visual fallbacks safely.
    """
    # Authoritative status check: refresh from database
    booking = Booking.objects.select_related(
        'movie', 'theater__movie', 'seat', 'payment', 'user'
    ).prefetch_related('theater__screens', 'movie__genres', 'movie__languages').get(id=booking.id)

    # Group all seats for this booking reference
    if booking.booking_reference:
        related_bookings = list(
            Booking.objects.filter(
                booking_reference=booking.booking_reference
            ).select_related('seat', 'theater', 'movie').order_by('seat__seat_number')
        )
    else:
        related_bookings = [booking]

    seat_numbers = [b.seat.seat_number for b in related_bookings]
    seat_str = ", ".join(seat_numbers) if seat_numbers else booking.seat.seat_number
    ticket_count = len(related_bookings)

    # Verification URL from token
    verification_url = booking.get_verification_url(request=request)

    # Cancellation / validity state
    is_cancelled = (booking.status == Booking.STATUS_CANCELLED)
    is_refunded = (booking.payment and booking.payment.status == PaymentTransaction.STATUS_REFUNDED)
    is_valid_admission = (not is_cancelled and not is_refunded and booking.status == Booking.STATUS_CONFIRMED)

    # Buffer for PDF
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=54,
        leftMargin=54,
        topMargin=40,
        bottomMargin=40
    )

    styles = getSampleStyleSheet()

    # Custom typography styles
    title_style = ParagraphStyle(
        'MovieTitle',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=17,
        leading=21,
        textColor=colors.HexColor('#0F172A')
    )
    meta_style = ParagraphStyle(
        'MovieMeta',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9,
        leading=13,
        textColor=colors.HexColor('#64748B')
    )
    info_style = ParagraphStyle(
        'MovieInfo',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9,
        leading=14,
        textColor=colors.HexColor('#1E293B')
    )
    center_style = ParagraphStyle(
        'CenterText',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=10,
        leading=14,
        alignment=1
    )

    elements = []

    # 1. Header Banner above Card
    status_tag = "<font color='#16A34A' size='10'><b>&#10003; ACTIVE</b></font> <font color='#64748B' size='9'><b>E-Ticket</b></font>"
    if not is_valid_admission:
        status_tag = "<font color='#DC2626' size='10'><b>&#10007; CANCELLED</b></font> <font color='#64748B' size='9'><b>Pass</b></font>"

    header_table = Table([
        [
            Paragraph("<font color='#FF244F' size='12'><b>&#9632;</b></font> <font color='#0F172A' size='11'><b>Digital Admission Pass</b></font>", styles['Normal']),
            Paragraph(status_tag, ParagraphStyle('HRight', alignment=2))
        ]
    ], colWidths=[250, 250])
    elements.append(header_table)
    elements.append(Spacer(1, 10))

    # 2. Main Ticket Body: Movie Details & Poster
    movie = booking.movie
    theater = booking.theater

    # Format runtime & genres
    mins = movie.duration_minutes or 120
    hours = mins // 60
    rem_mins = mins % 60
    duration_str = f"{hours}h {rem_mins}m" if rem_mins else f"{hours}h"
    genres_str = ", ".join([g.name for g in movie.genres.all()[:2]]) or "Cinema Feature"

    # Format showtime
    show_time = theater.time
    if timezone.is_naive(show_time):
        show_time = timezone.make_aware(show_time)
    formatted_date = show_time.strftime("%a, %d %b %Y")
    formatted_time = show_time.strftime("%I:%M %p")
    first_screen = theater.screens.first() if hasattr(theater, 'screens') and theater.screens.exists() else None
    screen_display = first_screen.name if first_screen else "Screen 1 (Main Hall)"

    # Poster
    poster_cell = None
    if movie.image:
        try:
            if os.path.exists(movie.image.path):
                poster_cell = RLImage(movie.image.path, width=1.1 * inch, height=1.6 * inch)
        except Exception:
            poster_cell = None

    movie_info_lines = [
        Paragraph(movie.name, title_style),
        Spacer(1, 3),
        Paragraph(f"<font color='#DC2626'><b>{movie.age_certification}</b></font> &nbsp; {genres_str} &bull; {duration_str}", meta_style),
        Spacer(1, 8),
        Paragraph(f"&#128197; <b>{formatted_date}</b> &nbsp;&nbsp; &#128337; <b>{formatted_time}</b>", info_style),
        Paragraph(f"&#128205; {theater.name}, {theater.city}", info_style),
        Paragraph(f"&#128187; <font color='#0284C7'><b>{screen_display}</b></font>", info_style),
    ]

    if poster_cell:
        top_table = Table([[poster_cell, movie_info_lines]], colWidths=[90, 390])
    else:
        top_table = Table([[movie_info_lines]], colWidths=[480])

    top_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))

    # 3. Perforation Line with notches
    from reportlab.graphics.shapes import Drawing, Circle, Line
    d = Drawing(480, 16)
    line = Line(10, 8, 470, 8)
    line.strokeColor = colors.HexColor('#CBD5E1')
    line.strokeWidth = 1.5
    line.strokeDashArray = [4, 4]
    d.add(line)
    c_left = Circle(0, 8, 6)
    c_left.fillColor = colors.HexColor('#FFFFFF')
    c_left.strokeColor = colors.HexColor('#CBD5E1')
    d.add(c_left)
    c_right = Circle(480, 8, 6)
    c_right.fillColor = colors.HexColor('#FFFFFF')
    c_right.strokeColor = colors.HexColor('#CBD5E1')
    d.add(c_right)

    # 4. Stats Row (Seats, Total Seats, Total Amount)
    if booking.payment:
        amt_num = booking.payment.amount
        amount_str = f"{int(amt_num):,}" if amt_num == int(amt_num) else f"{amt_num:,.2f}"
    else:
        amount_str = "250"

    stats_table = Table([
        [
            Paragraph(f"<font color='#64748B' size='8'><b>SEATS</b></font><br/><font color='#DC2626' size='13'><b>{seat_str}</b></font>", center_style),
            Paragraph(f"<font color='#64748B' size='8'><b>TOTAL SEATS</b></font><br/><font color='#0F172A' size='13'><b>{ticket_count}</b></font>", center_style),
            Paragraph(f"<font color='#64748B' size='8'><b>TOTAL AMOUNT</b></font><br/><font color='#16A34A' size='13'><b>Rs. {amount_str}</b></font>", center_style),
        ]
    ], colWidths=[160, 160, 160])
    stats_table.setStyle(TableStyle([
        ('LINEAFTER', (0, 0), (0, -1), 1, colors.HexColor('#E2E8F0')),
        ('LINEAFTER', (1, 0), (1, -1), 1, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))

    # 5. QR Code & Booking Details
    qr_buffer = generate_ticket_qr_image_bytes(verification_url)
    qr_img = RLImage(qr_buffer, width=1.3 * inch, height=1.3 * inch)

    qr_box = Table([
        [qr_img],
        [Paragraph("<font color='#64748B' size='7'><b>ENTRANCE QR PASS</b></font>", center_style)]
    ], colWidths=[110])
    qr_box.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#E2E8F0')),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))

    gateway_ref = booking.payment.gateway_payment_id if booking.payment and booking.payment.gateway_payment_id else "VERIFIED"
    booked_on = booking.booked_at.strftime("%d %b %Y, %I:%M %p") if booking.booked_at else timezone.now().strftime("%d %b %Y, %I:%M %p")

    booking_details = [
        Paragraph(f"<font color='#64748B' size='8'><b># Booking ID</b></font><br/><font color='#0F172A' size='11'><b>{booking.booking_reference}</b></font>", styles['Normal']),
        Spacer(1, 6),
        Paragraph(f"<font color='#64748B' size='8'><b>Payment ID</b></font><br/><font color='#334155' size='9'><b>{gateway_ref}</b></font> &nbsp; <font color='#16A34A' size='8'><b>&#10003; Confirmed &amp; Paid</b></font>", styles['Normal']),
        Spacer(1, 6),
        Paragraph(f"<font color='#64748B' size='8'><b>Booked On</b></font><br/><font color='#334155' size='9'>{booked_on}</font>", styles['Normal']),
    ]

    bottom_table = Table([[qr_box, booking_details]], colWidths=[120, 360])
    bottom_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))

    # 6. Entrance Notice Banner
    notice_table = Table([
        [Paragraph("<font color='#991B1B' size='8'><b>&#9432; Show this QR code at the theater entrance for seamless gate entry.</b></font>", center_style)]
    ], colWidths=[480])
    notice_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FEF2F2')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#FECACA')),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))

    # Wrap inside Card
    card_content = [
        top_table,
        Spacer(1, 10),
        d,
        Spacer(1, 6),
        stats_table,
        Spacer(1, 10),
        bottom_table,
        Spacer(1, 12),
        notice_table,
    ]

    card_table = Table([[card_content]], colWidths=[500])
    card_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#FFFFFF')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#E2E8F0')),
        ('TOPPADDING', (0, 0), (-1, -1), 16),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 16),
        ('LEFTPADDING', (0, 0), (-1, -1), 16),
        ('RIGHTPADDING', (0, 0), (-1, -1), 16),
    ]))

    elements.append(card_table)

    # Build PDF document
    doc.build(elements)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes
