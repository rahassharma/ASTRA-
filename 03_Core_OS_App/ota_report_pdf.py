"""Build a modern blue gradient PDF from a frozen rollout snapshot."""
from datetime import datetime, timezone
from html import escape
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor('#F4FAFF')
MUTED = colors.HexColor('#C2D4E2')
TRACK = colors.HexColor('#38566B')
GOLD = colors.HexColor('#A6E4F1')
GREEN = colors.HexColor('#74DFC6')
AMBER = colors.HexColor('#F2C47C')
RED = colors.HexColor('#F49C9B')
BLUE = colors.HexColor('#82C9F1')


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC') if value else 'Not reported'


def label(value, limit=90):
    text = ' '.join(str(value if value is not None else '—').split())
    return text if len(text) <= limit else text[:limit-3]+'...'


def transfer_timing(device):
    """Return the reported preflight-to-download duration and whether transfer finished."""
    transfer = device.get('transfer') or {}
    elapsed = transfer.get('elapsed_ms')
    if type(elapsed) is not int or not 0 <= elapsed <= 3600000:
        return None, False
    size, count = transfer.get('size'), transfer.get('bytes')
    complete = (transfer.get('phase') == 'install' and type(size) is int and size > 0
                and type(count) is int and count == size)
    return elapsed, complete


def acknowledged_timing(device, report):
    """Queue to target-version check-in, not a device-side installation timer."""
    created, updated, finished = report.get('created'), device.get('updated'), report.get('finished')
    if (device.get('status') != 'Applied' or type(created) is not int or type(updated) is not int
            or type(finished) is not int or not created <= updated <= finished):
        return None
    return updated - created


def duration(seconds):
    if seconds is None:
        return 'Not reported'
    if seconds < 60:
        return f'{seconds:.1f} s'
    minutes, seconds = divmod(round(seconds), 60)
    if minutes < 60:
        return f'{minutes} min {seconds:02d} s'
    hours, minutes = divmod(minutes, 60)
    return f'{hours} h {minutes:02d} min {seconds:02d} s'


class Cover(Flowable):
    """A decorative editorial cover; all values are taken from the frozen report."""
    def __init__(self, report, width, height):
        super().__init__()
        self.report, self.width, self.height = report, width, height

    def draw(self):
        c = self.canv
        w, h = self.width, self.height
        c.saveState()
        # Editorial, left-aligned typography inspired by a modern presentation cover.
        c.setFillColor(GOLD); c.setFont('Helvetica-Bold', 8)
        c.drawString(0, h-20, 'ASTRA  /  FLEET INTELLIGENCE')
        c.setStrokeColor(colors.HexColor('#7DB4C7')); c.setLineWidth(0.5)
        c.line(0, h-34, w, h-34)
        c.setFillColor(MUTED); c.setFont('Helvetica-Bold', 9)
        c.drawString(0, h*0.70, 'UPDATE  /  FLEET REPORT')
        c.setFillColor(INK); c.setFont('Helvetica-Bold', 56)
        c.drawString(0, h*0.70-64, 'OTA')
        c.drawString(0, h*0.70-126, 'ROLLOUT')
        c.setFillColor(MUTED); c.setFont('Helvetica', 13)
        c.drawString(2, h*0.70-158, 'A snapshot of your connected fleet')
        # A dark information strip separates metadata from the atmospheric backdrop.
        c.setFillColor(PANEL); c.setStrokeColor(PANEL_BORDER); c.setLineWidth(0.5)
        c.roundRect(0, h*0.14, w, 62, 8, stroke=1, fill=1)
        c.setFillColor(GOLD); c.setFont('Helvetica-Bold', 7)
        c.drawString(14, h*0.14+41, 'TARGET RELEASE')
        c.drawString(w*0.40, h*0.14+41, 'REPORT SNAPSHOT')
        c.setFillColor(INK); c.setFont('Helvetica', 9)
        c.drawString(14, h*0.14+22, label(self.report['target'], 20))
        c.drawString(w*0.40, h*0.14+22, timestamp(self.report['finished']))
        c.setFillColor(MUTED); c.setFont('Helvetica', 8)
        c.drawString(0, h*0.14-23, 'BATCH  ' + label(self.report['batch'], 55))
        c.restoreState()


PANEL = colors.HexColor('#102C43')
PANEL_BORDER = colors.HexColor('#43667B')
STATUS_COLORS = (GREEN, RED, MUTED, AMBER, colors.HexColor('#78D3BF'), BLUE, colors.HexColor('#C0B7EF'), colors.HexColor('#91A7B6'))


class Metrics(Flowable):
    def __init__(self, total, applied, failed, width):
        super().__init__()
        self.total, self.applied, self.failed = total, applied, failed
        self.width, self.height = width, 72

    def draw(self):
        c = self.canv
        gap = 9
        block = (self.width - gap*2)/3
        for i, (heading, value, sub) in enumerate((
            ('SCOPE', self.total, 'devices in batch'),
            ('APPLIED', self.applied, 'confirmed applied'),
            ('FAILED', self.failed, 'reported failed'),
        )):
            x = i*(block+gap)
            c.setFillColor(PANEL); c.setStrokeColor(PANEL_BORDER); c.setLineWidth(0.5)
            c.roundRect(x, 0, block, self.height, 5, stroke=1, fill=1)
            c.setFillColor(GOLD); c.setFont('Helvetica-Bold', 7); c.drawString(x+12, 53, heading)
            c.setFillColor(INK); c.setFont('Helvetica-Bold', 22); c.drawString(x+12, 27, str(value))
            c.setFillColor(MUTED); c.setFont('Helvetica', 7); c.drawString(x+12, 12, sub)


class StatusChart(Flowable):
    """Status distribution of this batch; no values are inferred or omitted."""
    def __init__(self, counts, total, width):
        super().__init__()
        self.counts, self.total, self.width = counts, total, width
        self.height = 153

    def draw(self):
        c = self.canv
        c.setFillColor(PANEL); c.setStrokeColor(PANEL_BORDER); c.setLineWidth(0.5)
        c.roundRect(0, 0, self.width, self.height, 6, stroke=1, fill=1)
        cx, cy, radius = 82, 80, 49
        c.setFillColor(TRACK); c.circle(cx, cy, radius, stroke=0, fill=1)
        if self.total:
            start = 90
            for (name, value), color in zip(self.counts.items(), STATUS_COLORS):
                angle = 360 * value / self.total
                if angle:
                    c.setFillColor(color)
                    c.wedge(cx-radius, cy-radius, cx+radius, cy+radius, start, angle, stroke=0, fill=1)
                    start += angle
        c.setFillColor(PANEL); c.circle(cx, cy, 34, stroke=0, fill=1)
        c.setFillColor(INK); c.setFont('Helvetica-Bold', 19); c.drawCentredString(cx, cy-1, str(self.total))
        c.setFillColor(MUTED); c.setFont('Helvetica', 7); c.drawCentredString(cx, cy-14, 'DEVICES')
        x, right = 158, self.width-18
        for i, ((name, value), color) in enumerate(zip(self.counts.items(), STATUS_COLORS)):
            y = self.height - 22 - i*18
            c.setFillColor(color); c.circle(x, y+2, 3, stroke=0, fill=1)
            c.setFillColor(INK); c.setFont('Helvetica', 8); c.drawString(x+10, y, name)
            c.setFont('Helvetica-Bold', 8); c.drawRightString(right, y, str(value))


class ConnectivityChart(Flowable):
    """Two separate snapshot counts, not a continuous connectivity time series."""
    def __init__(self, before, after, total, width):
        super().__init__()
        self.before, self.after, self.total, self.width = before, after, total, width
        self.height = 88

    def draw(self):
        c = self.canv
        c.setFillColor(PANEL); c.setStrokeColor(PANEL_BORDER); c.setLineWidth(0.5)
        c.roundRect(0, 0, self.width, self.height, 6, stroke=1, fill=1)
        left, right = 120, self.width-73
        span = right-left
        for label_text, value, y, color in (('BEFORE', self.before, 57, GREEN), ('AT SNAPSHOT', self.after, 28, BLUE)):
            c.setFillColor(MUTED); c.setFont('Helvetica-Bold', 7); c.drawString(14, y-2, label_text)
            c.setStrokeColor(TRACK); c.setLineWidth(5); c.setLineCap(1); c.line(left, y, right, y)
            if self.total and value:
                c.setStrokeColor(color); c.line(left, y, left + span*value/self.total, y)
            c.setFillColor(INK); c.setFont('Helvetica-Bold', 9); c.drawRightString(self.width-15, y-3, f'{value} / {self.total}')


def render(report):
    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=21*mm, rightMargin=21*mm,
                            topMargin=19*mm, bottomMargin=20*mm, title='ASTRA OTA rollout report')
    styles = {
        'eyebrow': ParagraphStyle('eyebrow', fontName='Helvetica-Bold', fontSize=8, leading=12, textColor=GOLD, spaceAfter=9),
        'title': ParagraphStyle('title', fontName='Helvetica-Bold', fontSize=30, leading=36, textColor=INK, spaceAfter=10),
        'heading': ParagraphStyle('heading', fontName='Helvetica-Bold', fontSize=15, leading=20, textColor=INK, spaceBefore=10, spaceAfter=6),
        'body': ParagraphStyle('body', fontName='Helvetica', fontSize=9, leading=14, textColor=INK, spaceAfter=5, wordWrap='CJK'),
        'muted': ParagraphStyle('muted', fontName='Helvetica', fontSize=8, leading=12, textColor=MUTED, spaceAfter=5, wordWrap='CJK'),
        'device': ParagraphStyle('device', fontName='Helvetica-Bold', fontSize=11, leading=15, textColor=INK, spaceBefore=8, spaceAfter=4, wordWrap='CJK'),
        'cell': ParagraphStyle('cell', fontName='Helvetica', fontSize=8, leading=11, textColor=INK, wordWrap='CJK'),
        'cellhead': ParagraphStyle('cellhead', fontName='Helvetica-Bold', fontSize=7, leading=10, textColor=GOLD, wordWrap='CJK'),
    }
    def p(value, style):
        return Paragraph(escape(str(value if value is not None else '')).replace('\n', '<br/>'), styles[style])
    devices = report['devices']; total = len(devices)
    counts = {state: sum(d['status'] == state for d in devices) for state in ('Applied', 'Failed', 'Cancelled', 'Queued', 'Paused', 'Offered', 'Received')}
    counts['Other'] = total - sum(counts.values())
    before = sum(d['before']['presence'] == 'Online' for d in devices)
    after = sum(d['after']['presence'] == 'Online' for d in devices)
    transfer_times = [ms/1000 for d in devices for ms, complete in [transfer_timing(d)] if complete]
    acknowledged_times = [seconds for d in devices for seconds in [acknowledged_timing(d, report)] if seconds is not None]
    average_transfer = sum(transfer_times)/len(transfer_times) if transfer_times else None
    average_ack = sum(acknowledged_times)/len(acknowledged_times) if acknowledged_times else None
    story = [Cover(report, doc.width, doc.height-14), PageBreak(),
             p('ASTRA  /  FLEET INTELLIGENCE   /   01', 'eyebrow'), p('Rollout overview', 'title'),
             p(f"Batch {report['batch']}  |  Target {report['target']}", 'body'),
             p(f"Queued {timestamp(report['created'])}  |  Snapshot {timestamp(report['finished'])} ({report['reason']})", 'muted'),
             p(f"Deadline {timestamp(report['deadline'])}", 'muted'), Spacer(1, 5*mm),
             Metrics(total, counts['Applied'], counts['Failed'], doc.width), Spacer(1, 4*mm),
             p('01  /  Rollout status', 'heading'),
             p('Distribution of device states at the report snapshot.', 'muted'),
             StatusChart(counts, total, doc.width),
             p('Queued, Paused, Offered and Received are pending; they are not classified as failures.', 'muted'),
             Spacer(1, 3*mm), p('02  /  Verified connectivity', 'heading'),
             p('Two snapshots, before rollout and at report time.', 'muted'),
             ConnectivityChart(before, after, total, doc.width),
             p('Online means an authenticated check-in in the preceding 12 minutes; it is not a connectivity guarantee.', 'muted'),
             PageBreak(), p('ASTRA  /  FLEET INTELLIGENCE   /   02', 'eyebrow'),
             p('Update efficiency', 'title'),
             p('Two distinct timings. Neither proves when installation finished.', 'muted'),
             p(f'Average preflight to download: {duration(average_transfer)}  |  {len(transfer_times)} completed reports of {total} devices', 'body'),
             p(f'Average queue to target-version check-in: {duration(average_ack)}  |  {len(acknowledged_times)} applied records of {total} devices', 'body'),
             p('The download timer is device-reported: it starts at OTA preflight and stops when all bytes are downloaded, before verification, installation and reboot. The average includes only complete install-phase transfer reports.', 'muted'),
             p('Queue to check-in uses server timestamps for devices marked Applied; it includes queueing, offline time and reboot/check-in delays. It is not an installation stopwatch and a target-version check-in is not proof of a fresh install.', 'muted'),
             Spacer(1, 4*mm), p('03  /  Device timings', 'heading')]
    table_rows = [[p('DEVICE / STATUS', 'cellhead'), p('PREFLIGHT TO DOWNLOAD', 'cellhead'), p('QUEUED TO CHECK-IN', 'cellhead')]]
    for d in devices:
        ms, completed = transfer_timing(d)
        transfer_label = duration(ms / 1000) if ms is not None else 'Not reported'
        if ms is not None and not completed:
            transfer_label += ' (partial; ' + str((d.get('transfer') or {}).get('phase') or 'unknown phase') + ')'
        table_rows.append([p(str(d['device']) + ' / ' + str(d['status']), 'cell'),
                           p(transfer_label, 'cell'), p(duration(acknowledged_timing(d, report)), 'cell')])
    if not devices:
        table_rows.append([p('No devices in batch', 'cell'), p('Not reported', 'cell'), p('Not reported', 'cell')])
    timing_table = Table(table_rows, colWidths=[doc.width*.34, doc.width*.33, doc.width*.33], repeatRows=1, hAlign='LEFT')
    timing_table.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), PANEL),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [PANEL, colors.HexColor('#173850')]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8), ('LEFTPADDING', (0, 0), (-1, -1), 9),
        ('LINEBELOW', (0, 0), (-1, 0), 0.5, PANEL_BORDER)]))
    story += [timing_table, Spacer(1, 4*mm), p('Missing or partial timings are excluded from the completed-transfer average. Older frozen reports may not contain transfer data.', 'muted'),
              PageBreak(), p('ASTRA  /  FLEET INTELLIGENCE   /   03', 'eyebrow'),
              p('Device details', 'title'), p('Reported status, check-ins, sensor snapshots and recorded errors.', 'muted')]
    for d in devices:
        story.extend([p(str(d['device']) + (('  /  Target ' + str(d['target'])) if d.get('target') else ''), 'device'),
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
        # Vector gradient with translucent, soft blue/teal glows; no raster assets.
        canvas.saveState()
        width, height = A4
        bottom = (0.018, 0.055, 0.095)
        top = (0.07, 0.16, 0.24)
        bands = 100
        for i in range(bands):
            f = i / (bands - 1)
            canvas.setFillColor(colors.Color(*(bottom[j] + (top[j] - bottom[j]) * f for j in range(3))))
            canvas.rect(0, height*i/bands, width, height/bands + 1, stroke=0, fill=1)
        if doc.page == 1:
            # Overlapping low-opacity ellipses create a gradual atmospheric bloom.
            for i in range(55, 0, -1):
                f = i / 55
                canvas.setFillColor(colors.Color(0.12, 0.48, 0.67, alpha=0.008 + (1-f)*0.012))
                canvas.ellipse(width*.31-width*.47*f, height*.64-height*.22*f,
                               width*.31+width*.47*f, height*.64+height*.22*f, stroke=0, fill=1)
                canvas.setFillColor(colors.Color(0.36, 0.75, 0.76, alpha=0.006 + (1-f)*0.008))
                canvas.ellipse(width*.88-width*.32*f, height*.81-height*.18*f,
                               width*.88+width*.32*f, height*.81+height*.18*f, stroke=0, fill=1)
        else:
            for i in range(35, 0, -1):
                f = i / 35
                canvas.setFillColor(colors.Color(0.10, 0.38, 0.53, alpha=0.006))
                canvas.ellipse(width*.92-width*.40*f, height*.94-height*.20*f,
                               width*.92+width*.40*f, height*.94+height*.20*f, stroke=0, fill=1)
        canvas.setStrokeColor(colors.HexColor('#527485'))
        canvas.setLineWidth(0.45)
        canvas.line(21*mm, 16*mm, width-21*mm, 16*mm)
        canvas.setFillColor(MUTED); canvas.setFont('Helvetica', 8)
        canvas.drawString(21*mm, 12*mm, 'ASTRA  /  OTA ROLLOUT')
        canvas.drawRightString(width-21*mm, 12*mm, str(doc.page))
        canvas.restoreState()
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return out.getvalue()
