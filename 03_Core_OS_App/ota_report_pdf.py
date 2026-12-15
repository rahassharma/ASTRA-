"""Build a downloadable report from a frozen, sanitized rollout snapshot."""
from datetime import datetime, timezone
from io import BytesIO
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC') if value else 'Not reported'


def label(value, limit=90):
    text = ' '.join(str(value if value is not None else '—').split())
    return text if len(text) <= limit else text[:limit-3]+'...'


def render(report):
    out=BytesIO()
    pdf=canvas.Canvas(out,pagesize=A4,pageCompression=1)
    pdf.setTitle('ASTRA OTA rollout report')
    width,height=A4
    y=height-42
    def line(text,size=9):
        nonlocal y
        if y<55:
            pdf.showPage();y=height-42
        pdf.setFont('Helvetica',size)
        pdf.setFillColor(HexColor('#17252a'))
        pdf.drawString(40,y,label(text,105)); y-=size+5
    line('ASTRA | OTA rollout report',17)
    line(f"Batch: {report['batch']}    Target: {report['target']}")
    line(f"Queued: {timestamp(report['created'])}")
    line(f"Report snapshot: {timestamp(report['finished'])} ({report['reason']})")
    line(f"Deadline: {timestamp(report['deadline'])}")
    line('Presence: authenticated check-in in the preceding 12 minutes; not a connectivity guarantee.',8)
    devices=report['devices']; total=len(devices)
    y-=8
    line('Online devices before and at report time',11)
    for stage in ('before','after'):
        count=sum(d[stage]['presence']=='Online' for d in devices)
        pdf.setFillColor(HexColor('#d8e5e2'));pdf.rect(110,y-2,330,11,fill=1,stroke=0)
        pdf.setFillColor(HexColor('#2e766a'));pdf.rect(110,y-2,330*count/max(total,1),11,fill=1,stroke=0)
        pdf.setFillColor(HexColor('#17252a'));pdf.setFont('Helvetica',9)
        pdf.drawString(40,y,stage.title());pdf.drawString(450,y,f'{count} / {total}')
        y-=20
    counts={state:sum(d['status']==state for d in devices) for state in ('Applied','Failed','Cancelled','Queued','Offered','Received')}
    line('Results: ' + ' | '.join(f'{k}: {v}' for k,v in counts.items()),8)
    line('Pending states at the deadline are not classified as failures.',8)
    y-=6
    for d in devices:
        if y<120:
            pdf.showPage();y=height-42
        line(f"{d['device']}  |  {d['farm']}  |  Account: {d['owner']}  |  {d['district']}",10)
        line(f"Status: {d['status']}    Before: {d['before']['presence']} / {d['before']['firmware'] or 'unknown'}    After: {d['after']['presence']} / {d['after']['firmware'] or 'unknown'}",8)
        line(f"Last authenticated check-in: {timestamp(d['after']['seen'])}",8)
        for name, data in (('Before',d['before']),('After',d['after'])):
            vital=data.get('vitals') or {}
            selected=('moisture_pct','air_temp_c','soil_temp_c','humidity_pct','rssi','relay','ble_connected')
            parts=[f'{k}={vital[k]}' for k in selected if k in vital and vital[k] is not None]
            line(f"{name} stats: " + (', '.join(parts) or 'No reported values'),8)
        errors=d.get('errors') or ([d['error']] if d.get('error') else [])
        if not errors:
            line('Errors: None recorded',8)
        for error in errors:
            line(f"Error: {error['code']} ({error['source']}, native {error['native']})",8)
        y-=6
    pdf.save()
    return out.getvalue()
