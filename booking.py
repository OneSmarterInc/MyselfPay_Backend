"""Email-verified appointment requests with encrypted details.

Clinic verification uses SMTP. Notifications use an explicit delivery switch
and committed outbox. Recipients come from the catalog or approved support.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.headerregistry import Address
from html import escape
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from typing import Any, Iterator
from zoneinfo import ZoneInfo
from urllib.parse import quote

from cryptography.fernet import Fernet
import core
import booking_mail
import booking_delivery
import booking_chat
import review_access
import contextvars

CLOSED_QUEUE: contextvars.ContextVar = contextvars.ContextVar('closed_queue', default=None)

ZONES = {
    'America/New_York': 'Eastern', 'America/Chicago': 'Central',
    'America/Denver': 'Mountain', 'America/Phoenix': 'Arizona',
    'America/Los_Angeles': 'Pacific', 'America/Anchorage': 'Alaska',
    'Pacific/Honolulu': 'Hawaii',
}
PERIODS = {'morning': 'Morning (8 am–12 pm)', 'afternoon': 'Afternoon (12–5 pm)'}
TERMINAL = {'scheduled', 'unable', 'expired', 'cancelled'}
OPEN_STATUSES = ('requested', 'voicemail')
REQUEST_LIFETIME = 7 * 86400
MAX_OPEN_REQUESTS = 3
UNABLE_REASONS = ('no_openings', 'not_offered', 'other')
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z")


class BookingError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def cipher() -> Fernet:
    key = os.environ.get('BOOKING_ENCRYPTION_KEY')
    if not key:
        raise BookingError('Appointment requests are not configured.', 503)
    return Fernet(key.encode())


@contextmanager
def connection(path: Any, *, write: bool = False) -> Iterator[Any]:
    con = core.connect(path)
    try:
        with con:
            if write and isinstance(con, sqlite3.Connection):
                con.execute('BEGIN IMMEDIATE')
            yield con
    finally:
        if isinstance(con, sqlite3.Connection):
            con.close()


def initialize_local(path: Any) -> None:
    """Only the loopback server calls this. Hosted schema changes are manual."""
    if str(path).startswith(('postgres://', 'postgresql://')):
        return
    key_path = Path(path).parent / 'booking.key'
    if not os.environ.get('BOOKING_ENCRYPTION_KEY'):
        try:
            with key_path.open('xb') as stream:
                stream.write(Fernet.generate_key())
            os.chmod(key_path, 0o600)
        except FileExistsError:
            pass
        os.environ['BOOKING_ENCRYPTION_KEY'] = key_path.read_text().strip()
    cipher()
    with connection(path) as con:
        con.executescript((core.ROOT / 'ops/booking-schema.sql').read_text())
        con.executescript((core.ROOT / 'ops/booking-outbox.sql').read_text())
        con.executescript((core.ROOT / 'ops/booking-phone.sql').read_text())
        con.executescript((core.ROOT / 'ops/booking-verified-email.sql').read_text())
        con.executescript((core.ROOT / 'ops/center-portal.sql').read_text())
        con.executescript((core.ROOT / 'ops/center-prices.sql').read_text())
        con.executescript((core.ROOT / 'ops/center-contact.sql').read_text())
        con.executescript((core.ROOT / 'ops/center-inboxes.sql').read_text())
        con.executescript((core.ROOT / 'ops/center-profile.sql').read_text())
        con.executescript((core.ROOT / 'ops/booking-chat.sql').read_text())
        con.executescript((core.ROOT / 'ops/booking-chat-events.sql').read_text())


def appointment_email(center: dict) -> str:
    scope = str(center.get('email_scope', ''))
    excluded = r'not (?:intended for |for )?(?:patient |branch |local )?schedul|not intended for prescriptions|billing|financial|business|referral|prescriptions|feedback|advocacy|privacy|media'
    if center.get('appointment_email_approved') is not True and (
        not re.search(r'scheduling|appointments?', scope, re.I)
        or re.search(excluded, scope, re.I)
    ):
        return ''
    address = str(center.get('email', '')).strip()
    return address if len(address) <= 254 and EMAIL.fullmatch(address) else ''


def center_email_is_listing(center: dict, recipient: str) -> bool:
    """A request inbox applies only to the facility's own listing email, never to the support mailbox."""
    return bool(appointment_email(center)) and recipient == appointment_email(center)


def request_recipient(center: dict) -> str:
    """Use a scheduling contact or the operator-approved support mailbox."""
    return appointment_email(center) or 'patientcare@onesmarterhealthweb.com'


def delivery_address(payload: dict) -> str:
    """Where mail for this request goes: the center's verified request inbox, else the listing email."""
    return payload.get('inbox') or payload.get('recipient', '')


def verified_inbox(con: Any, recipient: str) -> str:
    row = con.execute('SELECT inbox_cipher FROM center_inboxes WHERE email_hash=?', (digest(recipient.strip().lower()),)).fetchone()
    return cipher().decrypt(row['inbox_cipher'].encode()).decode() if row else ''


def resolve_center(con: Any, key: str) -> dict:
    row = con.execute(
        'SELECT payload FROM entries WHERE batch_id=? AND entry_key=?',
        (core.active_batch(con), key),
    ).fetchone()
    from directory_policy import blocked
    if not row or blocked(row['payload']):
        raise BookingError('This listing is no longer available. Refresh the directory.', 409)
    value=json.loads(row['payload'])
    from center_email_policy import default_for
    address=default_for(key)
    if address:value.update(email=address,default_email_managed=True,appointment_email_approved=True)
    return value


CONFIRM_LINE = 'The facility confirms the final price when it calls.'


def dollars(cents: int) -> str:
    amount = cents / 100
    return f"${amount:,.0f}" if amount == int(amount) else f"${amount:,.2f}"


def price_snapshot(con: Any, key: str, offer_id: str, service: str = '') -> str:
    if not offer_id:
        return 'The facility confirms the exact total when it calls.'
    row = con.execute('SELECT payload,amount_cents,max_cents FROM offers WHERE batch_id=? AND entry_key=? AND id=?',
                      (core.active_batch(con), key, offer_id)).fetchone()
    from directory_policy import blocked
    if not row or blocked(row['payload']):
        raise BookingError('This price offer changed. Refresh the listing.', 409)
    offer = json.loads(row['payload'])
    if service and offer.get('mod') != service:
        return 'The facility confirms the exact total for the selected service when it calls.'
    amount = row['amount_cents']
    label = dollars(amount) if amount is not None else 'Quote required'
    kind = offer.get('type', 'quote')
    if kind in ('quote', 'conflict'):
        label = 'Quote required'
    elif kind == 'range' and row['max_cents'] is not None:
        label += f"–{dollars(row['max_cents'])}"
    elif kind == 'starting':
        label = 'From ' + label
    elif kind == 'maximum':
        label = 'Up to ' + label
    elif kind == 'average':
        label = 'Published average ' + label
    included = str(offer.get('included') or '').strip().rstrip('.')
    if not included or included.lower().startswith('confirm'):
        return f"{label}. {CONFIRM_LINE}"
    return f"{label} · {included}. {CONFIRM_LINE}"


def default_timezone(center: dict) -> str:
    explicit = center.get('timezone') or center.get('time_zone')
    if explicit in ZONES:
        return explicit
    states = center.get('states', [])
    if isinstance(states, str):
        states = re.findall(r'\b[A-Z]{2}\b', states)
    state = states[0] if len(states) == 1 else ''
    zones = {'HI':'Pacific/Honolulu','AK':'America/Anchorage','AZ':'America/Phoenix',
             'CA':'America/Los_Angeles','WA':'America/Los_Angeles','OR':'America/Los_Angeles','NV':'America/Los_Angeles',
             'CO':'America/Denver','UT':'America/Denver','NM':'America/Denver','MT':'America/Denver','WY':'America/Denver','ID':'America/Denver'}
    if state in zones:
        return zones[state]
    if state in ('AL','AR','IL','IA','KS','LA','MN','MS','MO','NE','ND','OK','SD','TN','TX','WI'):
        return 'America/Chicago'
    return 'America/New_York'


def options(path: Any, key: str, offer_id: str = '') -> dict:
    with connection(path) as con:
        center = resolve_center(con, key)
        price_text = price_snapshot(con, key, offer_id)
    import center_schedule
    schedule=center_schedule.saved(key)
    return {
        **(schedule or {}),
        'name': center['name'], 'location': center.get('area', ''),
        'timezone': schedule['timezone'] if schedule else default_timezone(center),
        'price_text': price_text,
        'delivery': 'enabled' if booking_chat.enabled() else booking_delivery.mode(request_recipient(center)),
        'recipient_available': True,
        'notification_target': 'center' if appointment_email(center) else 'support',
        'is_test_center': bool(center.get('is_test_center')),
        'zones': ZONES, 'periods': PERIODS,
        'today': {z: datetime.now(ZoneInfo(z)).date().isoformat() for z in ZONES},
    }


def text_field(data: dict, field: str, limit: int) -> str:
    value = data.get(field)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise BookingError(f'Enter a valid {field.replace("_", " ")}.')
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise BookingError(f'Enter a valid {field.replace("_", " ")}.')
    return value.strip()


def validate(data: dict, working_hours=None) -> dict:
    name = data.get('first_name', '')
    if name:
        name = text_field(data, 'first_name', 80)
    elif name is None:
        name = ''
    if not isinstance(name, str):
        raise BookingError('Enter a valid first name or leave it blank.')
    phone = text_field(data, 'phone', 30) if data.get('phone') else ''
    if phone and (not re.fullmatch(r'\+?[0-9 ()\-.]+', phone) or not 8 <= len(re.sub(r'\D', '', phone)) <= 15):
        raise BookingError('Enter a valid phone number, including area code.')
    zone = data.get('timezone')
    if zone not in ZONES:
        raise BookingError('Choose the clinic’s time zone.')
    service = data.get('service')
    if service not in ('MRI', 'CT', 'Other imaging', 'Please contact me'):
        raise BookingError('Choose an imaging service.')
    exam = str(data.get('exam', '')).strip()
    if len(exam) > 100 or any(ord(c) < 32 for c in exam):
        raise BookingError('Keep the exam description under 100 characters.')
    contrast = data.get('contrast', 'unknown')
    if contrast not in ('unknown', 'without', 'with', 'both'):
        raise BookingError('Choose a valid contrast preference.')
    if data.get('consent') is not True:
        raise BookingError('Please consent to the clinic contacting you about this request.')
    slots = data.get('slots')
    if not isinstance(slots, list) or not 1 <= len(slots) <= 3:
        raise BookingError('Choose between one and three preferred times.')
    normalized = []
    now = datetime.now(ZoneInfo(zone))
    for slot in slots:
        if not isinstance(slot, dict) or slot.get('period') not in PERIODS:
            raise BookingError('Choose a valid time window.')
        try:
            raw = slot['date']
            day = datetime.strptime(raw, '%Y-%m-%d').date()
            if day.isoformat() != raw:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise BookingError('Choose a valid date.') from None
        if working_hours is not None:
            import center_schedule
            window=center_schedule.bounds(working_hours,day,slot['period'])
            if not window:raise BookingError('The center is closed during a selected time. Refresh the available times.',409)
            start=datetime.combine(day,window[0],ZoneInfo(zone))
        else:
            start = datetime(day.year, day.month, day.day,
                             8 if slot['period'] == 'morning' else 12, tzinfo=ZoneInfo(zone))
        if start <= now or day > now.date() + timedelta(days=90):
            raise BookingError('Choose future times within the next 90 days.')
        item = {'date': raw, 'period': slot['period']}
        if item in normalized:
            raise BookingError('Each preferred time must be different.')
        normalized.append(item)
    return {'first_name': name, 'phone': phone, 'timezone': zone, 'service': service,
            'exam': exam, 'contrast': contrast, 'slots': sorted(normalized, key=lambda s: (s['date'], 0 if s['period']=='morning' else 1)),
            'consent': True, 'consent_version': 'booking-v1'}


def unpack(row: Any) -> dict:
    return json.loads(cipher().decrypt(row['payload'].encode()))


def pack(payload: dict) -> str:
    return cipher().encrypt(core.canonical(payload).encode()).decode()


def notification(payload: dict, ident: str) -> EmailMessage:
    """Center summary with an email-verified request link; no patient contacts."""
    message = EmailMessage()
    message['From'] = Address('MySelfPay', addr_spec=os.environ.get('SMTP_FROM', 'info@kormic.ai'))
    if delivery_address(payload):
        message['To'] = delivery_address(payload)
    message['Subject'] = f'New self-pay request — {payload["clinic_name"]} — {ident}'
    message['Message-ID'] = f'<selfpay-{ident}@{os.environ.get("SMTP_FROM", "no-reply@example.invalid").rsplit("@", 1)[-1]}>'
    zone = ZONES[payload['timezone']] + ' time'
    slots = [datetime.strptime(slot['date'], '%Y-%m-%d').strftime('%a, %d %b %Y') + ' · ' + PERIODS[slot['period']] for slot in payload['slots']]
    slot_html = ''.join('<div style="padding:12px 14px;margin:8px 0;background:#f5f5f4;border-radius:8px;font-size:15px;line-height:1.6">' + escape(slot) + '</div>' for slot in slots)
    request_url = payload['clinic_url']
    description = ('MySelfPay Patient Care: contact this center to confirm availability before approving the request.'
                   if payload.get('notification_target') == 'support' else
                   'MySelfPay connects patients with imaging centers for self-pay appointment requests.')
    message.set_content('MySelfPay\nPreferred appointment times (' + zone + '):\n' + '\n'.join(slots)
                        + '\n\nOpen request: ' + request_url + '\n\n' + description + '\n')
    message.add_alternative(f'''<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;background:#f4f5f7;color:#202429;font-family:Arial,sans-serif;-webkit-text-size-adjust:100%">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:20px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px;background:white;border:1px solid #e2e4e7;border-radius:14px"><tr><td style="padding:28px 22px">
<div style="font-size:25px;font-weight:bold;margin-bottom:26px">MySelf<span style="color:#b51d2b">Pay</span></div>
<h1 style="font-size:21px;margin:0 0 8px;line-height:1.4">Preferred appointment times</h1><p style="font-size:13px;color:#626974;margin:0 0 16px">{escape(zone)}</p>{slot_html}
<a href="{escape(request_url,quote=True)}" style="display:block;text-align:center;margin:24px 0;padding:15px 18px;background:#b51d2b;color:white;text-decoration:none;border-radius:8px;font-size:16px;font-weight:bold">Open request</a>
<p style="font-size:13px;color:#626974;line-height:1.7;margin:0">{escape(description)}</p>
</td></tr></table></td></tr></table></body></html>''', subtype='html')
    return message


def suppress(message: EmailMessage) -> None:
    """Deliberate null transport: never connect, print, spool or enqueue mail."""
    # Validate construction without retaining patient data or claiming delivery.
    message.as_bytes()


def email_address(value: Any) -> str:
    if not isinstance(value, str):
        raise BookingError('Enter a valid personal email address.')
    value = value.strip()
    if len(value) > 254 or not EMAIL.fullmatch(value):
        raise BookingError('Enter a valid personal email address.')
    local, domain = value.rsplit('@', 1)
    return local + '@' + domain.lower()


def code_digest(ident: str, code: str) -> str:
    cipher()  # Fail closed if encryption is unconfigured.
    return hmac.new(os.environ['BOOKING_ENCRYPTION_KEY'].encode(),
                    (ident + ':' + code).encode(), hashlib.sha256).hexdigest()


def request_patient_code(path: Any, owner: str, email: Any) -> dict:
    email = email_address(email)
    owner_hash, email_hash = digest(owner), digest(email.casefold())
    now = time.time()
    code = f'{secrets.randbelow(1000000):06d}'
    ident = secrets.token_urlsafe(24)
    with connection(path, write=True) as con:
        query = 'SELECT * FROM booking_email_checks WHERE owner_hash=? AND email_hash=?'
        if not isinstance(con, sqlite3.Connection):
            query += ' FOR UPDATE'
        prior = con.execute(query, (owner_hash, email_hash)).fetchone()
        encrypted = cipher().encrypt(email.encode()).decode()
        attempts, created = 0, now
        # A rotated challenge invalidates previous codes and verification proofs.
        con.execute('''INSERT INTO booking_email_checks
            (id,owner_hash,email_hash,email_encrypted,code_hash,state,attempts,created,last_sent,expires)
            VALUES(?,?,?,?,?,'sending',?,?,?,?)
            ON CONFLICT(owner_hash,email_hash) DO UPDATE SET
            id=excluded.id,email_encrypted=excluded.email_encrypted,code_hash=excluded.code_hash,
            proof_hash=NULL,state='sending',attempts=excluded.attempts,created=excluded.created,
            last_sent=excluded.last_sent,expires=excluded.expires''',
            (ident, owner_hash, email_hash, encrypted, code_digest(ident, code), attempts, created, now, now + 600))
    try:
        booking_mail.send_patient_code(email, code)
    except booking_mail.MailUnavailable as exc:
        with connection(path, write=True) as con:
            con.execute("UPDATE booking_email_checks SET state='failed',code_hash=NULL WHERE id=?", (ident,))
        raise BookingError(str(exc), 503) from None
    with connection(path, write=True) as con:
        con.execute("UPDATE booking_email_checks SET state='sent' WHERE id=? AND state='sending'", (ident,))
    return {'verification_id': ident, 'expires_in': 600, 'resend_after': 0,
            'message': 'Verification email submitted. Check your inbox and spam folder.'}


def verify_patient_code(path: Any, owner: str, ident: Any, code: Any) -> dict:
    if not isinstance(ident, str) or not isinstance(code, str) or not re.fullmatch(r'\d{6}', code):
        raise BookingError('Enter the six-digit code from your email.')
    now, failure = time.time(), None
    with connection(path, write=True) as con:
        query = 'SELECT * FROM booking_email_checks WHERE id=? AND owner_hash=?'
        if not isinstance(con, sqlite3.Connection):
            query += ' FOR UPDATE'
        row = con.execute(query, (ident, digest(owner))).fetchone()
        if not row or row['state'] != 'sent' or row['expires'] <= now:
            raise BookingError('Code expired or already used. Request another code.', 410)
        if not hmac.compare_digest(code_digest(ident, code), row['code_hash'] or ''):
            con.execute('UPDATE booking_email_checks SET attempts=attempts+1 WHERE id=?', (ident,))
            failure = BookingError('Incorrect code. Check your email and try again.')
        else:
            proof = secrets.token_urlsafe(32)
            con.execute("UPDATE booking_email_checks SET state='verified',proof_hash=?,code_hash=NULL,expires=? WHERE id=?",
                        (digest(proof), now + 900, ident))
            con.execute("""INSERT INTO booking_verified_emails(owner_hash,email_hash,email_encrypted,verified_at)
                VALUES(?,?,?,?) ON CONFLICT(owner_hash,email_hash) DO UPDATE SET
                email_encrypted=excluded.email_encrypted,verified_at=excluded.verified_at""",
                (digest(owner), row['email_hash'], row['email_encrypted'], now))
    if failure:
        raise failure
    return {'verification_id': ident, 'verification_token': proof, 'expires_in': 900, 'email_verified': True}


def saved_verified_email(path: Any, owner: str) -> str:
    with connection(path) as con:
        row = con.execute('SELECT email_encrypted FROM booking_verified_emails WHERE owner_hash=? ORDER BY verified_at DESC LIMIT 1', (digest(owner),)).fetchone()
        return cipher().decrypt(row['email_encrypted'].encode()).decode() if row else ''


def require_saved_email(con: Any, owner_hash: str, email: Any) -> str:
    if not isinstance(email, str) or not EMAIL.fullmatch(email.strip()):
        raise BookingError('Verify your email before submitting this request.', 403)
    email = email.strip().lower()
    row = con.execute('SELECT email_encrypted FROM booking_verified_emails WHERE owner_hash=? AND email_hash=?', (owner_hash, digest(email))).fetchone()
    if not row:
        raise BookingError('Verify this email before submitting this request.', 403)
    return cipher().decrypt(row['email_encrypted'].encode()).decode()


def verified_patient_email(con: Any, owner_hash: str, ident: Any, proof: Any) -> str:
    if not isinstance(ident, str) or not isinstance(proof, str):
        raise BookingError('Verify your personal email before submitting this request.', 403)
    query = 'SELECT * FROM booking_email_checks WHERE id=? AND owner_hash=?'
    if not isinstance(con, sqlite3.Connection):
        query += ' FOR UPDATE'
    row = con.execute(query, (ident, owner_hash)).fetchone()
    if (not row or row['state'] != 'verified' or row['expires'] <= time.time()
            or not hmac.compare_digest(digest(proof), row['proof_hash'] or '')):
        raise BookingError('Email verification expired or was already used. Verify your email again.', 403)
    return cipher().decrypt(row['email_encrypted'].encode()).decode()


def create(path: Any, owner: str, data: dict, base_url: str, *, account_contact: dict | None = None) -> dict:
    import mobile_accounts
    with connection(path) as con:
        data = {**data, 'phone': mobile_accounts.booking_phone_for(con, owner)}
        if not data.get('timezone'):
            data['timezone'] = default_timezone(resolve_center(con, data.get('clinic_id', '')))
    import center_schedule
    schedule=center_schedule.saved(data.get('clinic_id',''))
    if schedule:data={**data,'timezone':schedule['timezone']}
    validated = validate(data,schedule['working_hours'] if schedule else None)
    key = text_field(data, 'idempotency_key', 80)
    center_key = text_field(data, 'clinic_id', 200)
    owner_hash, key_hash = digest(owner), digest(key)
    offer_id = data.get('offer_id', '')
    if not isinstance(offer_id, str) or len(offer_id) > 200:
        raise BookingError('Invalid price offer.')
    input_hash = digest(core.canonical({'clinic': center_key, 'offer_id': offer_id,
                                      **validated}))
    now = time.time()
    with connection(path, write=True) as con:
        # Unique owner/key and the transaction make retries safe on SQLite and Postgres.
        prior = con.execute('SELECT * FROM booking_requests WHERE owner_hash=? AND idempotency_hash=?',
                            (owner_hash, key_hash)).fetchone()
        if prior:
            if prior['input_hash'] != input_hash:
                raise BookingError('This submission key was already used for different details.', 409)
            return receipt(prior, con)
        # Recheck verification in the submission transaction.
        validated['phone'] = mobile_accounts.booking_phone_for(con, owner)
        center = resolve_center(con, center_key)
        latest_schedule=center_schedule.saved(center_key)
        if latest_schedule:
            validated=validate({**data,'timezone':latest_schedule['timezone']},latest_schedule['working_hours'])
        recipient = request_recipient(center)
        inbox = verified_inbox(con, recipient) if center_email_is_listing(center, recipient) and not center.get('default_email_managed') else ''
        # App Store review accounts are fictional: save their requests, never route them to a center.
        app_review = validated['phone'] in review_access.PHONES
        if not app_review and not booking_chat.enabled() and booking_delivery.mode(inbox or recipient) == 'unavailable':
            raise BookingError('Online booking email is not enabled for this center. Please contact the facility directly.', 503)
        price_text = price_snapshot(con, center_key, offer_id, validated['service'])
        open_rows = con.execute("SELECT payload FROM booking_requests WHERE owner_hash=? AND status IN ('requested','voicemail') AND link_expires>?",
                                (owner_hash, now)).fetchall()
        if len(open_rows) >= MAX_OPEN_REQUESTS:
            raise BookingError(f'You have {MAX_OPEN_REQUESTS} open requests. Cancel one to add another.', 409)
        if con.execute('SELECT COUNT(*) AS n FROM booking_requests WHERE owner_hash=? AND created>?',
                       (owner_hash, now - 3600)).fetchone()['n'] >= 5:
            raise BookingError('Request limit reached. Please try again in an hour.', 429)
        ident = 'MSP-' + secrets.token_hex(8).upper()
        patient_token, clinic_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        payload = {**validated, 'clinic_id': center_key, 'clinic_name': center['name'],
                   'delivery_route': 'app_review' if app_review else 'center_secure_mail' if booking_chat.enabled() else 'center_email',
                   'reply_phone': validated['phone'],
                   'price_text': price_text,
                   'location': center.get('area', ''), 'recipient': recipient, 'inbox': inbox,
                   'notification_target': 'center' if appointment_email(center) else 'support',
                   'phone_clinic': center.get('phone', ''),
                   'is_test_center': bool(center.get('is_test_center')),
                   'patient_token': patient_token, 'clinic_token': clinic_token,
                   'clinic_url': f'{base_url}/#clinic/{ident}/{clinic_token}'}
        # Only server catalog values may become clinic routing destinations.
        if not app_review and not booking_chat.enabled() and not booking_delivery.enabled():
            suppress(notification(payload, ident))
        con.execute('''INSERT INTO booking_requests
            (id,owner_hash,idempotency_hash,input_hash,payload,patient_hash,clinic_hash,
             status,delivery,created,link_expires) VALUES(?,?,?,?,?,?,?,'requested','suppressed',?,?)
            ON CONFLICT(owner_hash,idempotency_hash) DO NOTHING''',
            (ident, owner_hash, key_hash, input_hash, pack(payload), digest(patient_token),
             digest(clinic_token), now, now + REQUEST_LIFETIME))
        row = con.execute('SELECT * FROM booking_requests WHERE owner_hash=? AND idempotency_hash=?',
                          (owner_hash, key_hash)).fetchone()
        if row['input_hash'] != input_hash:
            raise BookingError('This submission key was already used for different details.', 409)
        if not app_review:
            con.execute('INSERT INTO center_request_routes(request_id,clinic_id,email_hash) VALUES(?,?,?) ON CONFLICT(request_id) DO NOTHING',
                        (row['id'], center_key, digest(payload['recipient'].strip().lower())))
            if booking_chat.enabled():
                booking_chat.enqueue(con, row)
            elif booking_delivery.enabled():
                booking_delivery.enqueue(con, row['id'])
    # SMTP runs after the booking and outbox commit, never inside the write lock.
    if not app_review and not booking_chat.enabled() and booking_delivery.enabled():
        booking_delivery.deliver(path, row['id'])
    with connection(path) as con:
        return receipt(get_row(con, row['id']), con)


def same_exam(a: dict, b: dict) -> bool:
    """Match exam details when closing alternative requests after confirmation."""
    return (a.get('service') == b.get('service')
            and str(a.get('exam', '')).strip().casefold() == str(b.get('exam', '')).strip().casefold())


def close_cancelled(con: Any, row: Any, reason: str) -> None:
    """Close a request without a facility outcome and keep the reason with it."""
    payload = unpack(row)
    payload['closed_reason'] = reason
    con.execute("UPDATE booking_requests SET status='cancelled',closed=?,payload=? WHERE id=?",
                (time.time(), pack(payload), row['id']))


def close_other_requests(con: Any, row: Any) -> list:
    """When one facility confirms, the patient's other open requests for the same exam close."""
    confirmed = unpack(row)
    closed = []
    for other in con.execute("SELECT * FROM booking_requests WHERE owner_hash=? AND id<>? AND status IN ('requested','voicemail') AND link_expires>?",
                             (row['owner_hash'], row['id'], time.time())).fetchall():
        earlier = unpack(other)
        if same_exam(earlier, confirmed):
            close_cancelled(con, other, 'scheduled_elsewhere')
            closed.append(other['id'])
    return closed


def cancel(path: Any, owner: str, ident: str) -> dict:
    """The patient withdraws a request. A confirmed one can be withdrawn too."""
    with connection(path, write=True) as con:
        row = get_row(con, ident, lock=True)
        if not hmac.compare_digest(digest(owner), row['owner_hash']):
            raise BookingError('This request is unavailable or has expired.', 404)
        if row['status'] == 'cancelled':
            return receipt(row, con)
        if row['status'] in ('unable', 'expired') or (row['status'] in OPEN_STATUSES and row['link_expires'] <= time.time()):
            raise BookingError('This request is already closed.', 409)
        close_cancelled(con, row, 'patient_cancelled')
        result = receipt(get_row(con, ident), con)
    notify_center_closed(path, ident, 'patient_cancelled')
    return result


def notify_center_closed(path: Any, ident: str, reason: str) -> None:
    """Tell the facility's scheduling inbox to stop calling. No patient details are sent."""
    try:
        with connection(path) as con:
            row = get_row(con, ident)
            payload = unpack(row)
        recipient = delivery_address(payload)
        if payload.get('delivery_route') != 'center_email' or booking_delivery.mode(recipient) != 'enabled':
            return
        wording = {'patient_cancelled': 'The patient cancelled this request.',
                   'scheduled_elsewhere': 'The patient scheduled this exam at another facility.'}.get(reason, 'This request is closed.')
        message = EmailMessage()
        message['From'] = Address('MySelfPay', addr_spec=os.environ.get('SMTP_FROM', 'info@kormic.ai'))
        message['To'] = recipient
        message['Subject'] = f'Request closed: {ident}'
        message.set_content(f'{wording} Please stop calling about reference {ident}.\n\nMySelfPay')
        booking_mail.send_message(message, recipient)
    except Exception:
        # The facility still sees the closed status in its portal. Mail trouble never blocks the patient.
        return


def receipt(row: Any, con: Any = None) -> dict:
    p = unpack(row)
    delivery = booking_delivery.status(con, row['id'], row['delivery']) if con is not None else row['delivery']
    # Historical handoffs remain diagnosable, without exposing patient chat links.
    if con is not None and p.get('delivery_route') != 'center_email':
        prior = con.execute('SELECT state FROM booking_chat WHERE request_id=?', (row['id'],)).fetchone()
        if prior:
            delivery = 'sent' if prior['state'] == 'ready' else 'queued'
    return { 'id': row['id'], 'status': row['status'], 'delivery': delivery,
            'is_test_center': bool(p.get('is_test_center')),
            'notification_target': p.get('notification_target', 'center'),
            'approved_slot': p.get('approved_slot'),
            'closed_reason': p.get('closed_reason', ''),
            'clinic_name': p['clinic_name'], 'location': p['location'], 'clinic_phone':p.get('phone_clinic',''),
            'price_text': p['price_text'],
            'service': p['service'], 'exam': p['exam'], 'contrast': p['contrast'],
            'slots': p['slots'], 'timezone': p['timezone'],
            'created': row['created'], 'closed': row['closed'],
            'tracking_token': p['patient_token']}


def get_row(con: Any, ident: str, *, lock: bool = False) -> Any:
    sql = 'SELECT * FROM booking_requests WHERE id=?'
    if lock and not isinstance(con, sqlite3.Connection):
        sql += ' FOR UPDATE'
    row = con.execute(sql, (ident,)).fetchone()
    if not row or (row['closed'] or row['link_expires']) + 30 * 86400 <= time.time():
        raise BookingError('This request is unavailable or has expired.', 404)
    return row


def authorize(row: Any, value: Any, field: str) -> None:
    if not isinstance(value, str) or not value or not hmac.compare_digest(digest(value), row[field] or ''):
        raise BookingError('This request is unavailable or access has expired.', 404)


def patient(path: Any, ident: str, token: str, *, preview: bool = False, owner: str = '') -> dict:
    with connection(path) as con:
        row = get_row(con, ident)
        authorize(row, token, 'patient_hash')
        result = receipt(row, con)
        # The signed-in owner sees the number the facility will call. A shared link does not carry it.
        if owner and hmac.compare_digest(owner, row['owner_hash'] or ''):
            result['contact_phone'] = unpack(row).get('phone', '')
        if row['status'] not in TERMINAL and row['link_expires'] <= time.time():
            result['status'] = 'expired'
        if preview:
            p = unpack(row)
            result['clinic_url'] = p['clinic_url']
            result['notification'] = notification(p, ident).as_string()
        return result


def clinic_link(row: Any, token: str) -> None:
    authorize(row, token, 'clinic_hash')
    if row['link_expires'] <= time.time():
        raise BookingError('This clinic link has expired.', 410)


def issue_code(path: Any, ident: str, token: str, *, preview: bool = False) -> dict:
    now = time.time()
    with connection(path, write=True) as con:
        row = get_row(con, ident, lock=True)
        clinic_link(row, token)
        recipient = delivery_address(unpack(row))
        if not preview and booking_delivery.mode(recipient) != 'enabled':
            raise BookingError('Clinic verification email delivery is not enabled for this request.', 503)
        if row['otp_sent'] and row['otp_sent'] > now - 60:
            raise BookingError('Wait 60 seconds before requesting another code.', 429)
        # A new code does not reset the failed-attempt budget for this link.
        if row['otp_attempts'] >= 5:
            raise BookingError('Too many incorrect codes. Contact the service operator.', 429)
        code = f'{secrets.randbelow(1000000):06d}'
        con.execute('UPDATE booking_requests SET otp_hash=?,otp_expires=?,otp_sent=? WHERE id=?',
                    (digest(token + ':' + code), now + 600, now, ident))
        result = {'delivery': 'suppressed', 'expires_in': 600, 'resend_after': 60}
        if preview:
            result['preview_code'] = code
    if preview:
        return result
    try:
        booking_mail.send_clinic_code(recipient, ident, code)
    except booking_mail.MailUnavailable as exc:
        with connection(path, write=True) as con:
            con.execute('UPDATE booking_requests SET otp_hash=NULL,otp_expires=NULL WHERE id=? AND otp_sent=?', (ident, now))
        raise BookingError(str(exc), 503) from None
    return {'delivery': 'sent', 'expires_in': 600, 'resend_after': 60}


def verify_code(path: Any, ident: str, token: str, code: str) -> dict:
    now = time.time()
    failure = None
    with connection(path, write=True) as con:
        row = get_row(con, ident, lock=True)
        clinic_link(row, token)
        if row['otp_attempts'] >= 5:
            raise BookingError('Too many incorrect codes.', 429)
        if not row['otp_hash'] or not row['otp_expires'] or row['otp_expires'] <= now:
            raise BookingError('Code expired or already used. Request another code.', 410)
        if not isinstance(code, str) or not hmac.compare_digest(digest(token + ':' + code), row['otp_hash']):
            con.execute('UPDATE booking_requests SET otp_attempts=otp_attempts+1 WHERE id=?', (ident,))
            failure = BookingError('Incorrect code. Please try again.', 400)
        else:
            session = secrets.token_urlsafe(32)
            con.execute('''UPDATE booking_requests SET otp_hash=NULL,otp_expires=NULL,
                clinic_session_hash=?,clinic_session_expires=? WHERE id=?''',
                (digest(session), now + 900, ident))
    if failure:
        raise failure
    return {'session': session, 'expires_at': now + 900}


def flush_closed(path: Any, queue: list) -> None:
    """After the commit, email each facility whose request closed because the patient booked elsewhere."""
    for ident, reason in queue:
        notify_center_closed(path, ident, reason)


def clinic_details(path: Any, ident: str, session: str, status: str | None = None, appointment=None, reason: str = '') -> dict:
    queue: list = []
    token = CLOSED_QUEUE.set(queue)
    try:
        return _clinic_details(path, ident, session, status, appointment, reason, queue)
    finally:
        CLOSED_QUEUE.reset(token)


def _clinic_details(path, ident, session, status, appointment, reason, queue) -> dict:
    with connection(path, write=status is not None) as con:
        row = get_row(con, ident, lock=status is not None)
        authorize(row, session, 'clinic_session_hash')
        if not row['clinic_session_expires'] or row['clinic_session_expires'] <= time.time():
            raise BookingError('Your session has expired. Verify a new code.', 401)
        if row['link_expires'] <= time.time():
            raise BookingError('This request link has expired.', 410)
        if status is not None:
            import appointment_slots
            row = appointment_slots.update(con, row, status, appointment, reason)
            booking_chat.enqueue(con, row)
        p = unpack(row)
        result = receipt(row, con)
        result.pop('tracking_token')
        result['expires_at'] = row['clinic_session_expires']
        if row['status'] not in TERMINAL:
            result.update(first_name=p['first_name'], phone=p['phone'])
        else:
            result['contact_hidden'] = True
    flush_closed(path, queue)
    return result


def cleanup(path: Any) -> int:
    now = time.time()
    with connection(path, write=True) as con:
        con.execute("UPDATE booking_requests SET status='expired',closed=link_expires WHERE closed IS NULL AND link_expires<=?", (now,))
        result = con.execute('DELETE FROM booking_requests WHERE closed<=?', (now - 30 * 86400,))
        con.execute('DELETE FROM booking_email_checks WHERE expires<?', (now - 86400,))
        con.execute('DELETE FROM booking_phone_checks WHERE expires<?', (now - 86400,))
        con.execute("DELETE FROM booking_sms_limits WHERE key<>'global-day' AND window_id<?", (int(now // 3600) - 48,))
        con.execute("DELETE FROM booking_sms_limits WHERE key='global-day' AND window_id<?", (int(now // 86400) - 2,))
        con.execute("DELETE FROM booking_mail_limits WHERE key<>'global-day' AND window_id<?", (int(now // 3600) - 48,))
        con.execute("DELETE FROM booking_mail_limits WHERE key='global-day' AND window_id<?", (int(now // 86400) - 2,))
        return result.rowcount


def lock_session(path: Any, ident: str, session: str) -> dict:
    with connection(path, write=True) as con:
        row = get_row(con, ident, lock=True)
        authorize(row, session, 'clinic_session_hash')
        con.execute('UPDATE booking_requests SET clinic_session_hash=NULL,clinic_session_expires=NULL WHERE id=?', (ident,))
    return {'locked': True}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Purge appointment details after retention expires.')
    parser.add_argument('--cleanup', action='store_true', required=True)
    parser.parse_args()
    print(f'Deleted {cleanup(core.DB)} expired booking requests.')

