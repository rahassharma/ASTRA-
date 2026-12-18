"""Fieldnote-styled PDF of recorded farm-level crop advisories."""
from datetime import datetime, timezone
from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle


def render(farms, advisories, selected_device=None):
    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=22*mm, rightMargin=22*mm,
                            topMargin=19*mm, bottomMargin=20*mm, title='ASTRA crop advisories')
    ink, stone, clay = colors.HexColor('#171614'), colors.HexColor('#5E5A53'), colors.HexColor('#C04B2D')
    styles = {
        'eyebrow': ParagraphStyle('eyebrow', fontName='Helvetica-Bold', fontSize=8, leading=12, textColor=clay, spaceAfter=9),
        'title': ParagraphStyle('title', fontName='Times-Roman', fontSize=30, leading=34, textColor=ink, spaceAfter=8),
        'body': ParagraphStyle('body', fontName='Helvetica', fontSize=10, leading=15, textColor=ink, spaceAfter=6, alignment=TA_LEFT, wordWrap='CJK'),
        'muted': ParagraphStyle('muted', fontName='Helvetica', fontSize=8, leading=12, textColor=stone, spaceAfter=6, wordWrap='CJK'),
        'heading': ParagraphStyle('heading', fontName='Times-Bold', fontSize=15, leading=19, textColor=ink, spaceBefore=8, spaceAfter=5, wordWrap='CJK'),
    }
    def p(value, style):
        return Paragraph(escape(str(value if value is not None else '')).replace('\n', '<br/>'), styles[style])
    def stamp(value):
        return datetime.fromtimestamp(value, timezone.utc).strftime('%d %b %Y · %H:%M UTC') if value else 'Not reported'
    by_id = {farm['id']: farm for farm in farms}
    story = [p('ASTRA  /  FIELDNOTE', 'eyebrow'), p('Crop advisories', 'title'),
             p('Farm decision record', 'muted'),
             p('Generated ' + stamp(datetime.now(timezone.utc).timestamp()), 'muted'),
             p('Farm: ' + (', '.join(f['name'] for f in farms) if farms else 'No selected farm'), 'body'),
             p('Selected device: ' + (selected_device or 'All devices'), 'body'),
             p('Advisories are recorded at farm level, not per device. Device selection does not attribute or filter these records. Firebase decision history is not included.', 'muted'),
             Spacer(1, 6*mm)]
    for index, item in enumerate(advisories, 1):
        farm = by_id.get(item.get('farm'), {})
        story += [p(f"{index:02d} / {item.get('crop') or 'Crop not reported'}", 'heading'),
                  p(f"{farm.get('name', 'Unknown farm')}  |  {stamp(item.get('issued'))}", 'muted'),
                  p(item.get('message') or 'No advice recorded.', 'body')]
        rule = Table([['']], colWidths=[doc.width], rowHeights=[1])
        rule.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#E6E2DA')),
                                  ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
        story += [Spacer(1, 3*mm), rule, Spacer(1, 3*mm)]
    if not advisories:
        story.append(p('No advisories recorded for this selection.', 'body'))
    def footer(canvas, doc):
        canvas.setFillColor(stone); canvas.setFont('Helvetica', 8)
        canvas.drawString(22*mm, 12*mm, 'ASTRA  /  CROP ADVISORIES')
        canvas.drawRightString(A4[0]-22*mm, 12*mm, str(doc.page))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()
