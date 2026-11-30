"""Retired Secure Mail hooks retained for historical booking compatibility."""
import hashlib
import hmac
import json
import logging
import os
import secrets
import ssl
import time
import uuid
from urllib.parse import urlsplit, quote
from urllib.request import Request, build_opener, HTTPSHandler, HTTPRedirectHandler
from urllib.error import HTTPError, URLError


logger = logging.getLogger(__name__)


def log_handoff_failure(operation: str, error: Exception) -> None:
    """Report only fixed categories; exception text can contain patient tokens."""
    cause = error.reason if isinstance(error, URLError) else error
    status = error.code if isinstance(error, HTTPError) else 0
    if isinstance(error, HTTPError):
        category = 'http_rejected'
    elif isinstance(cause, ssl.SSLError):
        category = 'tls_failed'
    elif isinstance(cause, TimeoutError):
        category = 'timeout'
    elif isinstance(error, URLError):
        category = 'connection_failed'
    elif isinstance(error, (ValueError, KeyError)):
        category = 'configuration_or_response_invalid'
    else:
        category = 'unexpected_failure'
    logger.warning('secure_mail_handoff operation=%s category=%s http_status=%s',
                   operation, category, status)


def enabled():
    return False  # Retired: deployment flags cannot reactivate external notifications.


def enqueue(con, row):
    import booking
    if booking.unpack(row).get('delivery_route') != 'center_secure_mail':
        return
    if enabled() and row['status'] in ('requested', 'voicemail', 'scheduled'):
        con.execute("INSERT INTO booking_chat(request_id,created) VALUES(?,?) ON CONFLICT(request_id) DO NOTHING", (row['id'], time.time()))
        if row['status'] == 'scheduled':
            enqueue_confirmation(con, row)


def origin(name):
    value = os.environ[name].rstrip('/')
    parsed = urlsplit(value)
    local = os.getenv('SECURE_MAIL_ALLOW_LOOPBACK_HTTP') == 'true' and parsed.hostname in ('localhost', '127.0.0.1')
    if (parsed.scheme != 'https' and not (local and parsed.scheme == 'http')) or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path:
        raise ValueError('Invalid Secure Mail origin')
    return value


def link(thread_id):
    ident = str(uuid.UUID(thread_id))
    return origin('SECURE_MAIL_PORTAL_URL') + '/recipient/inbox?source=' + quote(os.environ['SECURE_MAIL_KEY_ID'], safe='') + '#thread/' + ident


def summary(con, row):
    if not enabled() or con is None:
        return {}
    chat = con.execute('SELECT state,thread_id FROM booking_chat WHERE request_id=?', (row['id'],)).fetchone()
    if chat and chat['state'] == 'ready':
        if os.getenv('SECURE_MAIL_TRANSPORT','hmac').lower()=='api':
            return {'secure_chat_status':'ready'}  # Recipient-bound invitation is sent by Secure Mail.
        return {'secure_chat_url': link(chat['thread_id']), 'secure_chat_status': 'ready'}
    return {'secure_chat_status': 'pending'} if chat else {}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Secure Mail redirects are not allowed')


def create_thread(ident, payload):
    raise RuntimeError('Secure Mail integration has been removed')


def signed_request(data):
    raise RuntimeError('Secure Mail integration has been removed')


def dispatch(path, ident):
    import booking
    if not enabled():
        return False
    lease = secrets.token_hex(16)
    with booking.connection(path, write=True) as con:
        row = booking.get_row(con, ident, lock=True)
        if booking.unpack(row).get('delivery_route') != 'center_secure_mail':
            # Retire unsupported historical jobs so they cannot starve new center requests.
            con.execute("UPDATE booking_chat SET state='retired',lease=NULL WHERE request_id=? AND state<>'ready'", (ident,))
            return False
        if row['status'] not in ('requested', 'voicemail', 'scheduled') or (row['status'] != 'scheduled' and row['link_expires'] <= time.time()):
            return False
        claimed = con.execute("UPDATE booking_chat SET state='sending',lease=?,attempts=attempts+1,next_attempt=? WHERE request_id=? AND state<>'ready' AND next_attempt<=? RETURNING request_id", (lease,time.time()+120,ident,time.time())).fetchone()
        if not claimed:
            return False
        payload = booking.unpack(row)
        payload['clinic_link_expires'] = row['link_expires']
    try:
        thread_id = create_thread(ident, payload)
    except Exception as error:
        log_handoff_failure('create_thread', error)
        # Retry with the same external ID: Secure Mail deduplicates both thread and initial emails.
        with booking.connection(path, write=True) as con:
            con.execute("UPDATE booking_chat SET state='retry',next_attempt=? WHERE request_id=? AND lease=?", (time.time()+60,ident,lease))
        return False
    with booking.connection(path, write=True) as con:
        con.execute("UPDATE booking_chat SET state='ready',thread_id=?,lease=NULL WHERE request_id=? AND lease=?", (thread_id,ident,lease))
    return True


def enqueue_confirmation(con, row):
    """Patient Secure Mail notifications are retired; status stays in MySelfPay."""
    return


def dispatch_confirmation(path, ident):
    return False
