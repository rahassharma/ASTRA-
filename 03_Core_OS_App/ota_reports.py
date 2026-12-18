"""Frozen OTA rollout snapshots, built inside the fleet SQLite transaction.

This stores no credentials, grants or firmware bytes. SQLite is not durable on
Render Free. The optional scheduler cannot run while the host is asleep and
does not provide durable backup.
"""
import json

TERMINAL = frozenset(('Applied', 'Failed', 'Cancelled'))


def presence(seen, at):
    if seen is None:
        return 'Awaiting check-in'
    return 'Online' if 0 <= at - seen <= 720 else 'Offline'


def start_batch(db, batch, target, now, seconds):
    db.execute('INSERT INTO ota_report_batches(batch,target,created,deadline) VALUES(?,?,?,?)',
               (batch, target, now, now + seconds))


def add_device(db, job, node, now):
    farm = db.execute('SELECT name,owner,district FROM farms WHERE id=?', (node['farm'],)).fetchone()
    before = dict(firmware=node['firmware'], mode=node['mode'], seen=node['seen'],
                  presence=presence(node['seen'], now), vitals=json.loads(node['vitals'] or '{}'))
    db.execute('INSERT INTO ota_report_nodes(job,before,farm,owner,district) VALUES(?,?,?,?,?)',
               (job, json.dumps(before, separators=(',', ':')), farm['name'] if farm else '',
                farm['owner'] if farm else '', farm['district'] if farm else ''))


def freeze_due(db, now, started_at=None):
    """Freeze before subsequent writes at deadline or after the last terminal job."""
    batches = db.execute('''SELECT b.* FROM ota_report_batches b WHERE b.report IS NULL AND
        (b.deadline<=? OR (EXISTS(SELECT 1 FROM jobs j WHERE j.batch=b.batch)
        AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.batch=b.batch
                       AND j.status NOT IN ('Applied','Failed','Cancelled'))))''', (now,)).fetchall()
    for batch in batches:
        crossed = started_at is not None and started_at < batch['deadline'] <= now
        # A transaction that overlaps a deadline cannot expose its intermediate
        # state. Label the actual later commit snapshot instead of misdating it.
        at = now if crossed else min(now, batch['deadline'])
        reason = 'deadline-delayed' if crossed else ('deadline' if batch['deadline'] <= now else 'final')
        rows = db.execute('''SELECT j.id,j.device,j.target,j.status,j.updated,n.before,n.farm,n.owner,n.district,
                    d.seen,d.firmware,d.mode,d.vitals,e.code,e.source,e.native,t.bytes,t.size,t.phase,t.elapsed
               FROM jobs j JOIN ota_report_nodes n ON n.job=j.id JOIN devices d ON d.id=j.device
               LEFT JOIN ota_diagnostics e ON e.job=j.id LEFT JOIN ota_transfer t ON t.job=j.id
               WHERE j.batch=? AND j.rowid=(SELECT j2.rowid FROM jobs j2 WHERE j2.batch=j.batch AND j2.device=j.device ORDER BY j2.created DESC,j2.rowid DESC LIMIT 1) ORDER BY j.device''', (batch['batch'],)).fetchall()
        devices=[]
        for r in rows:
            after=dict(firmware=r['firmware'], mode=r['mode'], seen=r['seen'],
                       presence=presence(r['seen'],at), vitals=json.loads(r['vitals'] or '{}'))
            errors=[dict(event) for event in db.execute(
                'SELECT ts,code,source,native FROM ota_diagnostic_events WHERE job=? ORDER BY seq', (r['id'],))]
            devices.append(dict(device=r['device'],target=r['target'],job=r['id'],farm=r['farm'],owner=r['owner'],
                                district=r['district'],status=r['status'],updated=r['updated'],
                                before=json.loads(r['before']),after=after,
                                error=dict(code=r['code'],source=r['source'],native=r['native']) if r['code'] else None,
                                errors=errors, transfer=dict(bytes=r['bytes'],size=r['size'],phase=r['phase'],elapsed_ms=r['elapsed'])))
        payload=dict(batch=batch['batch'],target=batch['target'],created=batch['created'],
                     deadline=batch['deadline'],finished=at,reason=reason,devices=devices,
                     presence_definition='Authenticated check-in within 12 minutes; sensor-only activity excluded.')
        db.execute('UPDATE ota_report_batches SET report=? WHERE batch=? AND report IS NULL',
                   (json.dumps(payload,separators=(',', ':')),batch['batch']))
        # Freeze and notification outbox commit together; retries are idempotent.
        from fleet import notify_ota_report
        notify_ota_report(db, batch['batch'], payload, now)


def scheduler(fleet, stop, interval=5, on_error=None):
    """Freeze due snapshots while this process is alive; retry after storage errors.

    Fleet.connect serializes this transaction with check-ins and freezes before
    and after writes. The event permits clean shutdown without another scan.
    """
    while not stop.is_set():
        try:
            with fleet.connect():
                pass
        except Exception as error:
            # Never log database values, credentials, or exception messages.
            if on_error:
                on_error(type(error).__name__)
        if stop.wait(interval):
            break
