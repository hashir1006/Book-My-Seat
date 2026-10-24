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
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36
    )

    styles = getSampleStyleSheet()

    # Custom typography styles
    brand_style = ParagraphStyle(
        'TicketBrand',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=20,
        leading=24,
        textColor=colors.HexColor('#DC2626')
    )
    tagline_style = ParagraphStyle(
        'TicketTagline',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9,
        leading=12,
        textColor=colors.HexColor('#6B7280')
    )
    title_style = ParagraphStyle(
        'MovieTitle',
        parent=styles['Heading1'],
        fontName='Helvetica-Bold',
        fontSize=18,
        leading=22,
        textColor=colors.HexColor('#111827')
    )
    meta_style = ParagraphStyle(
        'MovieMeta',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=10,
        leading=14,
        textColor=colors.HexColor('#4B5563')
    )
    label_style = ParagraphStyle(
        'FieldLabel',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=8,
        leading=10,
        textColor=colors.HexColor('#9CA3AF')
    )
    value_style = ParagraphStyle(
        'FieldValue',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=11,
        leading=15,
        textColor=colors.HexColor('#1F2937')
    )
    alert_style = ParagraphStyle(
        'AlertBanner',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=12,
        leading=16,
        textColor=colors.white,
        alignment=1  # Center
    )
    footer_note_style = ParagraphStyle(
        'FooterNote',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8,
        leading=11,
        textColor=colors.HexColor('#9CA3AF'),
        alignment=1
    )

    elements = []

    # 1. Header Banner: Brand & Reference
    header_data = [
        [
            Paragraph("<b>BOOKMYSEAT</b>", brand_style),
            Paragraph(f"<b>BOOKING PASS</b><br/><font color='#6B7280' size='8'>Ref: {booking.booking_reference or str(booking.id)[:8]}</font>", ParagraphStyle('HRight', parent=styles['Normal'], fontName='Helvetica-Bold', fontSize=12, leading=15, alignment=2))
        ]
    ]
    header_table = Table(header_data, colWidths=[270, 270])
    header_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('LINEBELOW', (0, 0), (-1, -1), 1.5, colors.HexColor('#DC2626')),
    ]))
    elements.append(header_table)
    elements.append(Spacer(1, 10))

    # 2. Validity / Cancellation Status Banner
    if not is_valid_admission:
        status_text = "CANCELLED TICKET — NOT VALID FOR ADMISSION"
        if is_refunded:
            status_text += f" (REFUND PROCESSED: {booking.payment.refund_id or 'YES'})"
        banner_table = Table([[Paragraph(status_text, alert_style)]], colWidths=[540])
        banner_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#DC2626')),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(banner_table)
        elements.append(Spacer(1, 10))
    else:
        valid_table = Table([[Paragraph("CONFIRMED E-TICKET — PRESENT AT CINEMA ENTRANCE", alert_style)]], colWidths=[540])
        valid_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#16A34A')),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(valid_table)
        elements.append(Spacer(1, 10))

    # 3. Main Ticket Body: Movie Details & QR Code
    movie = booking.movie
    theater = booking.theater

    # Movie details text
    movie_genre_str = ", ".join([g.name for g in movie.genres.all()]) if movie.genres.exists() else "Cinema Release"
    movie_lang_str = ", ".join([l.name for l in movie.languages.all()]) if movie.languages.exists() else "Standard"
    first_screen = theater.screens.first() if hasattr(theater, 'screens') and theater.screens.exists() else None
    screen_display = first_screen.name if first_screen else "Screen 1 (Main Hall)"

    # Format showtime in configured timezone
    show_time = theater.time
    if timezone.is_naive(show_time):
        show_time = timezone.make_aware(show_time)
    formatted_showtime = show_time.strftime("%A, %b %d, %Y at %I:%M %p")

    # Generate QR Code image
    qr_buffer = generate_ticket_qr_image_bytes(verification_url)
    qr_img = RLImage(qr_buffer, width=1.5 * inch, height=1.5 * inch)

    movie_col_content = [
        Paragraph(movie.name, title_style),
        Spacer(1, 4),
        Paragraph(f"{movie.age_certification} &bull; {movie_lang_str} &bull; {movie.duration_minutes} Mins &bull; {movie_genre_str}", meta_style),
        Spacer(1, 12),
        Table([
            [Paragraph("THEATER & AUDITORIUM", label_style), Paragraph("SCREEN", label_style)],
            [Paragraph(f"{theater.name}<br/><font color='#6B7280' size='9'>{theater.city}</font>", value_style), Paragraph(screen_display, value_style)],
            [Paragraph("SHOW DATE & TIME", label_style), Paragraph("SEAT NUMBER(S)", label_style)],
            [Paragraph(formatted_showtime, value_style), Paragraph(f"<font color='#DC2626'>{seat_str}</font> ({ticket_count} Ticket{'' if ticket_count == 1 else 's'})", value_style)],
        ], colWidths=[240, 160], rowHeights=[14, 30, 14, 30]),
    ]

    body_table = Table([[movie_col_content, qr_img]], colWidths=[400, 140])
    body_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ALIGN', (1, 0), (1, 0), 'CENTER'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))
    elements.append(body_table)
    elements.append(Spacer(1, 12))

    # 4. Payment & Verification Details Box
    amount_paid = f"₹{booking.payment.amount}" if booking.payment else "Paid"
    payment_status = booking.payment.status if booking.payment else "CONFIRMED"
    gateway_ref = booking.payment.gateway_payment_id if booking.payment and booking.payment.gateway_payment_id else "VERIFIED"
    booked_on = booking.booked_at.strftime("%b %d, %Y %I:%M %p") if booking.booked_at else timezone.now().strftime("%b %d, %Y")

    payment_info_data = [
        [
            Paragraph("PAYMENT STATUS", label_style),
            Paragraph("TOTAL AMOUNT", label_style),
            Paragraph("GATEWAY REF", label_style),
            Paragraph("BOOKED ON", label_style),
        ],
        [
            Paragraph(f"<font color='{'#16A34A' if payment_status == 'PAID' else '#DC2626'}'>{payment_status}</font>", value_style),
            Paragraph(amount_paid, value_style),
            Paragraph(str(gateway_ref)[:16], value_style),
            Paragraph(booked_on, value_style),
        ]
    ]
    payment_table = Table(payment_info_data, colWidths=[135, 135, 135, 135])
    payment_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F9FAFB')),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#E5E7EB')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E5E7EB')),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
    ]))
    elements.append(payment_table)
    elements.append(Spacer(1, 16))

    # 5. Terms & Security Instructions
    terms_text = (
        "<b>Important Instructions:</b> 1. Please arrive at the cinema 15 minutes before showtime. "
        "2. Present the digital or printed QR code at the ticket scanner. "
        "3. Tickets once confirmed are subject to BookMySeat cancellation terms. "
        "4. Outside food and beverages are not allowed inside the auditorium. "
        "5. This is an authentic digital pass issued by BookMySeat."
    )
    elements.append(Paragraph(terms_text, footer_note_style))
    elements.append(Spacer(1, 8))
    elements.append(Paragraph(f"Verification URL: {verification_url}", footer_note_style))

    # Build PDF document
    doc.build(elements)
    pdf_bytes = buffer.getvalue()
    buffer.close()
    return pdf_bytes
