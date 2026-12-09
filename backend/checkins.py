"""Check-in timer: "I'll be back at the hotel by 7 pm."

GPS cannot follow a phone that is dead, smashed, taken or switched off, and a browser cannot follow a locked phone.
A check-in does not need the phone at all: the traveller says where they are going and when they will be back, and if
they have not tapped "I'm safe" by then (plus GRACE_S), the server opens a CHECKIN_MISSED incident with everything it
last knew. Any later answer from the traveller (I'm safe, extend, cancel) closes that incident again.

Only an explicit tap counts as checking in. A phone that is still sending its location does not, because someone else
may be holding it.
"""
import os
from datetime import datetime, timedelta, timezone
from . import models as m, watchdog
from .scoring import as_utc
from .service import audit, finish, iso, open_incident

GRACE_S = int(os.getenv('CHECKIN_GRACE_S', '120'))
MAX_MINUTES = 24 * 60


def active(db, tourist_id):
    return (db.query(m.CheckIn).filter(m.CheckIn.tourist_id == tourist_id, m.CheckIn.closed_at.is_(None))
            .order_by(m.CheckIn.id.desc()).first())


def out(c, now=None):
    if c is None:
        return None
    now = now or datetime.now(timezone.utc)
    due = as_utc(c.due_at)
    return dict(id=c.id, note=c.note, due_at=iso(due), created_at=iso(c.created_at), alert_at=iso(due + timedelta(seconds=GRACE_S)),
                overdue=now >= due, alerted=c.alerted_at is not None)


def _answer(db, c, why):
    """The traveller answered: close the missed-check-in incident, if one was raised."""
    if c.alerted_at is None or c.incident_id is None:
        return
    inc = db.get(m.Incident, c.incident_id)
    if inc is not None and inc.status != 'RESOLVED':
        inc.status, inc.resolved_at = 'RESOLVED', datetime.now(timezone.utc)
        audit(db, inc, 'RESOLVED', 'traveller', {'reason': why})


def start(db, tourist_id, minutes, note=None):
    now = datetime.now(timezone.utc)
    old = active(db, tourist_id)
    if old is not None:  # one timer at a time: a new one replaces the old
        _answer(db, old, 'set a new check-in time')
        old.closed_at, old.closed_how = now, 'replaced'
    c = m.CheckIn(tourist_id=tourist_id, note=(note or '').strip()[:80] or None, created_at=now,
                  due_at=now + timedelta(minutes=minutes))
    db.add(c)
    finish(db)
    return c


def extend(db, c, minutes):
    now = datetime.now(timezone.utc)
    _answer(db, c, f'extended by {minutes} min')
    c.due_at = max(as_utc(c.due_at), now) + timedelta(minutes=minutes)
    c.alerted_at = c.incident_id = None  # can alert again at the new time
    finish(db)
    return c


def close(db, c, how):
    _answer(db, c, {'safe': "tapped I'm safe", 'cancelled': 'cancelled the check-in'}.get(how, how))
    c.closed_at, c.closed_how = datetime.now(timezone.utc), how
    finish(db)


def _phone(st, status, now):
    sig = watchdog.signal(st, status, now)
    if sig is None:
        return 'Live tracking is off'
    silent = watchdog.silent_for(st, now)
    if sig == 'LIVE':
        return 'Phone is still sending its location (someone else may have it)'
    if sig == 'BACKGROUND':
        return f'Safe Tour in the background for {watchdog.ago(silent)} (phone locked or another app open)'
    return f'Phone silent for {watchdog.ago(silent)}'


def check(db, now=None):
    """Open a CHECKIN_MISSED incident for every check-in more than GRACE_S overdue. Returns them for logging and tests."""
    now = now or datetime.now(timezone.utc)
    late = (db.query(m.CheckIn).filter(m.CheckIn.closed_at.is_(None), m.CheckIn.alerted_at.is_(None),
                                       m.CheckIn.due_at <= now - timedelta(seconds=GRACE_S)).all())
    opened = []
    for c in late:
        t = db.get(m.Tourist, c.tourist_id)
        st = db.get(m.TouristState, c.tourist_id)
        reg = db.query(m.Registration).filter_by(tourist_id=c.tourist_id).first()
        tz = watchdog._tz(t.location_slug)
        due = as_utc(c.due_at)
        first = (reg.full_name if reg else t.display_name or 'The traveller').split()[0]
        parts = [f'Missed check-in: {first} planned' + (f' "{c.note}"' if c.note else ' to check in') +
                 f', due {due.astimezone(tz).strftime("%H:%M")} ({watchdog.ago((now - due).total_seconds())} ago)',
                 _phone(st, t.status, now)]
        if st is not None and st.latitude is not None:
            parts.append(f'Last location {st.latitude:.5f}, {st.longitude:.5f} at '
                         f'{watchdog.last_heard(st).astimezone(tz).strftime("%H:%M")}')
        batt = watchdog.battery(st)
        if batt is not None:
            parts.append(f'Battery {batt}%')
        parts.append(f'Call {first}, then their emergency contact')
        inc = open_incident(db, c.tourist_id, 'CHECKIN_MISSED', 'HIGH',
                            st.latitude if st else None, st.longitude if st else None, '. '.join(parts) + '.')
        c.alerted_at, c.incident_id = now, inc.id
        opened.append(dict(tourist_id=c.tourist_id, incident_id=inc.id, description=inc.description))
    finish(db)
    return opened
