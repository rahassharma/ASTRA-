"""Build a warm brown and gold PDF from a frozen rollout snapshot."""
from datetime import datetime, timezone
from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor('#F7EBD8')
MUTED = colors.HexColor('#D9C6B4')
TRACK = colors.HexColor('#715745')
GOLD = colors.HexColor('#E4C57E')
GREEN = colors.HexColor('#C5D5B2')
AMBER = colors.HexColor('#D7AE70')
RED = colors.HexColor('#E4A49A')
BLUE = colors.HexColor('#B6C7D1')


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC') if value else 'Not reported'


def label(value, limit=90):
    text = ' '.join(str(value if value is not None else '—').split())
    return text if len(text) <= limit else text[:limit-3]+'...'


class Comparison(Flowable):
    """Rounded bars compare counts; the counts, not decoration, are the data."""
    def __init__(self, rows, total, width):
        super().__init__()
        self.rows, self.total, self.width = rows, total, width
        self.height = 26 * len(rows) + 2

    def draw(self):
        c = self.canv
        x, bar_width = 82, max(10, self.width - 150)
        for i, (name, count, color) in enumerate(self.rows):
            y = self.height - 20 - i * 26
            c.setFont('Helvetica', 9); c.setFillColor(INK); c.drawString(0, y, name)
            c.setFillColor(TRACK); c.roundRect(x, y-1, bar_width, 8, 4, stroke=0, fill=1)
            length = bar_width * count / max(self.total, 1)
            if length > 0:
                c.setFillColor(color); c.roundRect(x, y-1, length, 8, min(4, length/2), stroke=0, fill=1)
            c.setFont('Helvetica-Bold', 9); c.setFillColor(INK)
            c.drawRightString(self.width, y, f'{count} / {self.total}')


def render(report):
    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=21*mm, rightMargin=21*mm,
                            topMargin=19*mm, bottomMargin=20*mm, title='ASTRA OTA rollout report')
    styles = {
        'eyebrow': ParagraphStyle('eyebrow', fontName='Helvetica-Bold', fontSize=8, leading=12, textColor=GOLD, spaceAfter=9),
        'title': ParagraphStyle('title', fontName='Times-Roman', fontSize=31, leading=36, textColor=GOLD, spaceAfter=10),
        'heading': ParagraphStyle('heading', fontName='Times-Roman', fontSize=16, leading=20, textColor=GOLD, spaceBefore=10, spaceAfter=6),
        'body': ParagraphStyle('body', fontName='Helvetica', fontSize=9, leading=14, textColor=INK, spaceAfter=5, wordWrap='CJK'),
        'muted': ParagraphStyle('muted', fontName='Helvetica', fontSize=8, leading=12, textColor=MUTED, spaceAfter=5, wordWrap='CJK'),
        'device': ParagraphStyle('device', fontName='Helvetica-Bold', fontSize=11, leading=15, textColor=INK, spaceBefore=8, spaceAfter=4, wordWrap='CJK'),
    }
    def p(value, style):
        return Paragraph(escape(str(value if value is not None else '')).replace('\n', '<br/>'), styles[style])
    devices = report['devices']; total = len(devices)
    counts = {state: sum(d['status'] == state for d in devices) for state in ('Applied', 'Failed', 'Cancelled', 'Queued', 'Offered', 'Received')}
    before = sum(d['before']['presence'] == 'Online' for d in devices)
    after = sum(d['after']['presence'] == 'Online' for d in devices)
    story = [p('ASTRA  /  FLEET INTELLIGENCE', 'eyebrow'), p('OTA rollout report', 'title'),
             p(f"Batch {report['batch']}  |  Target {report['target']}", 'body'),
             p(f"Queued {timestamp(report['created'])}  |  Snapshot {timestamp(report['finished'])} ({report['reason']})", 'muted'),
             p(f"Deadline {timestamp(report['deadline'])}", 'muted'), Spacer(1, 5*mm),
             p('Rollout at a glance', 'heading'),
             p(f"{total} devices  /  {counts['Applied']} applied  /  {counts['Failed']} failed", 'body'),
             Comparison([('Applied', counts['Applied'], GREEN), ('Failed', counts['Failed'], RED),
                         ('Cancelled', counts['Cancelled'], MUTED), ('Queued', counts['Queued'], AMBER),
                         ('Offered', counts['Offered'], BLUE), ('Received', counts['Received'], BLUE)], total, doc.width),
             p('Pending states at the deadline are not classified as failures.', 'muted'), Spacer(1, 4*mm),
             p('Verified connectivity', 'heading'),
             Comparison([('Before', before, GREEN), ('At snapshot', after, BLUE)], total, doc.width),
             p('Online means an authenticated check-in in the preceding 12 minutes, not a connectivity guarantee.', 'muted'),
             Spacer(1, 3*mm), p('Device details', 'heading')]
    for d in devices:
        story.extend([p(str(d['device']), 'device'),
                      p(f"Farm: {d['farm']}  |  Account: {d['owner']}  |  District: {d['district']}", 'muted'),
                      p(f"Status: {d['status']}  |  Before: {d['before']['presence']} / {d['before']['firmware'] or 'unknown'}  |  After: {d['after']['presence']} / {d['after']['firmware'] or 'unknown'}", 'body'),
                      p(f"Last authenticated check-in: {timestamp(d['after']['seen'])}", 'muted')])
        for name, data in (('Before', d['before']), ('After', d['after'])):
            vital = data.get('vitals') or {}
            selected = ('moisture_pct', 'air_temp_c', 'soil_temp_c', 'humidity_pct', 'rssi', 'relay', 'ble_connected')
            parts = [f'{k}={vital[k]}' for k in selected if k in vital and vital[k] is not None]
            story.append(p(f"{name} stats: " + (', '.join(parts) or 'No reported values'), 'muted'))
        errors = d.get('errors') or ([d['error']] if d.get('error') else [])
        if not errors:
            story.append(p('Errors: None recorded', 'muted'))
        for error in errors:
            story.append(p(f"Error: {error['code']} ({error['source']}, native {error['native']})", 'muted'))
        rule = Table([['']], colWidths=[doc.width], rowHeights=[1])
        rule.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), TRACK), ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
        story.extend([Spacer(1, 2*mm), rule, Spacer(1, 2*mm)])
    def decorate(canvas, doc):
        # Warm vertical gradient and fine gold waves, drawn below the report content.
        canvas.saveState()
        width, height = A4
        bottom = (0.105, 0.073, 0.063)
        top = (0.30, 0.225, 0.19)
        bands = 100
        for i in range(bands):
            f = i / (bands - 1)
            canvas.setFillColor(colors.Color(*(bottom[j] + (top[j] - bottom[j]) * f for j in range(3))))
            canvas.rect(0, height*i/bands, width, height/bands + 1, stroke=0, fill=1)
        # Decorative lines stay near the page edge so labels and chart values remain clear.
        canvas.setStrokeColor(colors.HexColor('#8C7357'))
        canvas.setLineWidth(0.35)
        for i in range(25):
            path = canvas.beginPath()
            path.moveTo(width-6-i*2.5, height)
            path.curveTo(width-25-i*3, height-34, width-42-i*3, height-45, width-5, height-92-i*2)
            canvas.drawPath(path, stroke=1, fill=0)
        canvas.setStrokeColor(colors.HexColor('#A78B63'))
        canvas.setLineWidth(0.45)
        canvas.line(21*mm, 16*mm, width-21*mm, 16*mm)
        canvas.setFillColor(MUTED); canvas.setFont('Helvetica', 8)
        canvas.drawString(21*mm, 12*mm, 'ASTRA  /  OTA ROLLOUT')
        canvas.drawRightString(width-21*mm, 12*mm, str(doc.page))
        canvas.restoreState()
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return out.getvalue()
