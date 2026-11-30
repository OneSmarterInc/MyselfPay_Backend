"""Email-owned center access, separate from patient and admin sessions."""
import hmac
import json
import re
import secrets
import time
from decimal import Decimal
import booking
import booking_mail
import booking_chat
import core
from directory_policy import visible_sql


def saved_zip(item):
    for value in [item.get('zip'),item.get('zip_code'),item.get('postal_code'),*[loc.get('zip') for loc in item.get('locations',[])]]:
        match=re.fullmatch(r'([0-9]{5})(?:-[0-9]{4})?',str(value or '').strip())
        if match:return match[1]
    match=re.search(r'\b([0-9]{5})(?:-[0-9]{4})?\s*$',str(item.get('address') or item.get('coverage') or ''))
    return match[1] if match else ''


def sqlite_connection(db):
    import sqlite3
    if isinstance(db,sqlite3.Connection):return True
    if db.__class__.__module__=='center_pro.integration':
        from django.db import connection
        return connection.vendor=='sqlite'
    return False

def profile_payload_sql(db):
    """Exclude workbook evidence before transferring owner profile data."""
    import sqlite3
    fields=('source_fields','supporting_source_records','location_review','current_offer_scope','zip_review','source_record')
    if sqlite_connection(db):
        return "json_remove(payload,"+','.join("'$."+field+"'" for field in fields)+")"
    return "CAST((payload::jsonb - ARRAY["+','.join("'"+field+"'" for field in fields)+"]) AS text)"


def centers(db, email):
    found = []
    predicate, values = visible_sql()
    import sqlite3
    email_sql = "json_extract(payload,'$.email')" if sqlite_connection(db) else "payload::jsonb->>'email'"
    for row in db.execute('SELECT entry_key,'+profile_payload_sql(db)+' AS payload FROM entries WHERE batch_id=? AND '+predicate+" AND LOWER(TRIM(COALESCE("+email_sql+",'')))=?", (core.active_batch(db),*values,email)).fetchall():
        item = json.loads(row['payload'])
        from center_email_policy import default_for
        active_email=default_for(row['entry_key'])
        if active_email and active_email.casefold()!=email.casefold():continue
        if active_email:item.update(email=active_email,default_email_managed=True)
        item['zip']=saved_zip(item)
        if str(item.get('email', '')).strip().lower() == email:
            found.append({'id': row['entry_key'], **{key: item.get(key, '') for key in
                ('name', 'area', 'states', 'address', 'zip', 'zip_code', 'phone', 'email', 'source', 'coverage', 'entity', 'mri', 'ct', 'other', 'is_test_center','default_email_managed')}})
    return found


def previous_emails(db, email):
    """Earlier login emails of this center, newest first, so open requests follow an email change."""
    found, current = [], email
    seen = {email.strip().lower()}
    for _ in range(10):
        row = db.execute('SELECT old_cipher FROM center_email_history WHERE new_hash=? ORDER BY changed DESC LIMIT 1', (booking.digest(current),)).fetchone()
        if not row:
            break
        current = booking.cipher().decrypt(row['old_cipher'].encode()).decode()
        if current.strip().lower() in seen:break
        seen.add(current.strip().lower())
        found.append(current)
    return found


def live_prices(db, keys):
    """Prices now published for these listings, so the center can see and change them."""
    out = []
    if not keys:
        return out
    marks = ','.join('?' * len(keys))
    for r in db.execute('SELECT id,entry_key,amount_cents,payload FROM offers WHERE batch_id=? AND amount_cents IS NOT NULL AND entry_key IN (' + marks + ')',
                        (core.active_batch(db), *keys)).fetchall():
        p = json.loads(r['payload'])
        if not str(p.get('mod','')).strip() or p.get('type') not in ('fixed', 'starting'):
            continue
        out.append({'id': r['id'], 'entry_key': r['entry_key'], 'exam': p['mod'], 'amount_cents': r['amount_cents'],
                    'price_type': 'from' if p['type'] == 'starting' else 'fixed',
                    'contrast': 'either' if p.get('contrast') == 'both' else p.get('contrast', 'unknown'),
                    'interpretation_included': p.get('interpretation_included', 'unknown'),
                    'confirmed': p.get('confirmed_by_center', ''), 'updated': p.get('updated_at', 0), 'source': p.get('source', '')})
    return out


def issue(path, address):
    email = str(address).strip().lower()
    if len(email) > 254 or not booking.EMAIL.fullmatch(email):
        raise booking.BookingError('Enter a valid center email address.')
    with booking.connection(path, write=True) as db:
        if not centers(db, email):
            # The answer is the same for every email, so nobody can learn who is listed.
            return {'verification_id': secrets.token_urlsafe(32), 'expires_in': 600}
        ident, code = secrets.token_urlsafe(32), f'{secrets.randbelow(1000000):06d}'
        db.execute('DELETE FROM center_login_checks WHERE expires<?', (time.time(),))
        db.execute('INSERT INTO center_login_checks(id,email_hash,email_cipher,code_hash,expires) VALUES(?,?,?,?,?)',
                   (ident, booking.digest(email), booking.cipher().encrypt(email.encode()).decode(), booking.digest(ident + ':' + code), time.time() + 600))
    try:
        booking_mail.send_center_code(email, code)
    except booking_mail.MailUnavailable as exc:
        with booking.connection(path, write=True) as db:
            db.execute('DELETE FROM center_login_checks WHERE id=?', (ident,))
        raise booking.BookingError(str(exc), 503) from None
    return {'verification_id': ident, 'expires_in': 600}


SUPPORT_EMAIL = 'partners@onesmarter.com'


def _digits(value):
    return re.sub(r'\D', '', str(value or ''))


def find(path, query):
    """Listings that match a facility name or phone. Emails never leave the server."""
    text = ' '.join(str(query or '').split())[:80]
    digits = _digits(text)
    by_phone = len(digits) >= 7 and len(digits) >= len(re.sub(r'[\s().+-]', '', text)) - 1
    words = [w for w in re.split(r'[\s,]+', text.lower()) if w]
    if not by_phone and (len(text) < 3 or not words):
        raise booking.BookingError('Enter at least 3 letters of the facility name, or its phone number.')
    found = []
    predicate, values = visible_sql()
    with booking.connection(path) as db:
        for row in db.execute('SELECT entry_key,payload FROM entries WHERE batch_id=? AND '+predicate, (core.active_batch(db), *values)).fetchall():
            item = json.loads(row['payload'])
            if by_phone:
                ok = digits[-10:] in _digits(item.get('phone', ''))
            else:
                hay = ' '.join(str(item.get(k, '')) for k in ('name', 'area', 'states')).lower()
                ok = all(w in hay for w in words)
            if ok:
                found.append({'id': row['entry_key'], 'name': item.get('name', ''), 'area': item.get('area', ''), 'states': item.get('states', '')})
            if len(found) >= 6:
                break
    return {'matches': found[:5], 'more': len(found) > 5}


def issue_for_listing(path, entry_key):
    """Send the login code to the email on file for one listing, without showing that email."""
    key = str(entry_key or '')
    with booking.connection(path) as db:
        predicate, values = visible_sql()
        row = db.execute('SELECT payload FROM entries WHERE batch_id=? AND entry_key=? AND '+predicate, (core.active_batch(db), key, *values)).fetchone()
    if not row:
        raise booking.BookingError('We could not find that listing. Search again.', 404)
    address = str(json.loads(row['payload']).get('email', '')).strip().lower()
    if not address or not booking.EMAIL.fullmatch(address):
        return {'no_email': True, 'support_email': SUPPORT_EMAIL}
    with booking.connection(path, write=True) as db:
        # A code sent in the last minute is still valid: ask the center to wait instead of sending another.
        if db.execute('SELECT 1 FROM center_login_checks WHERE email_hash=? AND expires>?', (booking.digest(address), time.time() + 540)).fetchone():
            raise booking.BookingError('A code was just sent. Wait a minute before asking for another.', 429)
    result = issue(path, address)
    result['sent_to'] = mask_email(address)
    return result


def mask_email(address):
    name, _, domain = str(address).partition('@')
    return (name[:1] + '***@' + domain) if name and domain else ''


def verify(path, ident, code):
    failure = None
    with booking.connection(path, write=True) as db:
        sql = 'SELECT * FROM center_login_checks WHERE id=?'
        if not isinstance(db, __import__('sqlite3').Connection):
            sql += ' FOR UPDATE'
        row = db.execute(sql, (ident,)).fetchone()
        if not row or not row['code_hash'] or row['expires'] <= time.time():
            raise booking.BookingError('Code expired or already used. Request a new code.', 410)
        if row['attempts'] >= 5:
            raise booking.BookingError('Too many incorrect codes. Request a new code.', 429)
        if not hmac.compare_digest(booking.digest(ident + ':' + str(code)), row['code_hash']):
            db.execute('UPDATE center_login_checks SET attempts=attempts+1 WHERE id=?', (ident,))
            failure = booking.BookingError('Incorrect code. Please try again.')
        else:
            email = booking.cipher().decrypt(row['email_cipher'].encode()).decode()
            if not centers(db, email):
                raise booking.BookingError('This email is no longer listed. Please contact support.', 403)
            token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            db.execute('UPDATE center_login_checks SET code_hash=NULL WHERE id=?', (ident,))
            db.execute('DELETE FROM center_portal_sessions WHERE expires<?', (time.time(),))
            db.execute('INSERT INTO center_portal_sessions(token_hash,email_cipher,csrf,expires) VALUES(?,?,?,?)',
                       (booking.digest(token), row['email_cipher'], csrf, time.time() + 28800))
    if failure:
        raise failure
    return token, csrf


def identity(db, token, csrf=None):
    if token.startswith("owner-session:"):
        from center_pro.integration_auth import owner_portal_identity
        return owner_portal_identity(db, token, csrf)
    row = db.execute('SELECT * FROM center_portal_sessions WHERE token_hash=?', (booking.digest(token),)).fetchone()
    if not row or row['expires'] <= time.time():
        raise booking.BookingError('Your center session has expired. Log in again.', 401)
    if csrf is not None and not hmac.compare_digest(str(csrf), row['csrf']):
        raise booking.BookingError('Please refresh your center dashboard and try again.', 403)
    email = booking.cipher().decrypt(row['email_cipher'].encode()).decode()
    listings = centers(db, email)
    if not listings:
        raise booking.BookingError('This email is no longer listed. Please contact support.', 403)
    return email, listings, row['csrf']


def actor_email(path, token):
    """The signed-in center email for the audit trail, or '' when there is no valid session."""
    try:
        if token.startswith('owner-session:'):
            from django.core import signing
            from django.contrib.auth import get_user_model
            value=signing.loads(token.split(':',1)[1],salt='center-owner-portal',max_age=28800)
            return get_user_model().objects.get(pk=value['user'],is_active=True).email
        with booking.connection(path) as db:
            row = db.execute('SELECT * FROM center_portal_sessions WHERE token_hash=?', (booking.digest(token),)).fetchone()
            if row and row['expires'] > time.time():
                return booking.cipher().decrypt(row['email_cipher'].encode()).decode()
    except Exception:
        pass
    return ''


def center_extras(p):
    """Fields only the center sees. They are never part of the patient's receipt."""
    return {'note': p.get('center_note', ''), 'order_received': bool(p.get('order_received')),
            'exam_completed': p.get('exam_completed', ''), 'responded': p.get('responded')}


def median_response(requests):
    """Median seconds from a request arriving to the center's first outcome."""
    gaps = sorted(r['responded'] - r['created'] for r in requests if r.get('responded') and r.get('created'))
    if not gaps:
        return None
    mid = len(gaps) // 2
    return gaps[mid] if len(gaps) % 2 else (gaps[mid - 1] + gaps[mid]) / 2


def annotate(db, row, note, order_received, exam_completed):
    payload = booking.unpack(row)
    if note is not None:
        payload['center_note'] = note.strip()[:500]
    if order_received is not None:
        payload['order_received'] = bool(order_received)
    if exam_completed:
        if row['status'] != 'scheduled':
            raise booking.BookingError('Record the exam after you confirm a time.')
        payload['exam_completed'] = exam_completed
    db.execute('UPDATE booking_requests SET payload=? WHERE id=?', (booking.pack(payload), row['id']))
    return booking.get_row(db, row['id'])


def dashboard(path, token):
    import audit
    import center_profile
    with booking.connection(path) as db:
        email, listings, csrf = identity(db, token)
        keys = {item['id'] for item in listings}
        owned = [email, *previous_emails(db, email)]
        hashes = [booking.digest(x) for x in owned]
        rows = db.execute('SELECT b.* FROM booking_requests b JOIN center_request_routes r ON r.request_id=b.id WHERE r.email_hash IN (' + ','.join('?' * len(hashes)) + ') ORDER BY b.created DESC', hashes).fetchall()
        requests = []
        for row in rows:
            p = booking.unpack(row)
            if p['clinic_id'] not in keys or p['recipient'].strip().lower() not in owned:
                continue
            if (row['closed'] or row['link_expires']) + 30 * 86400 <= time.time():
                continue
            item = booking.receipt(row, db)
            item.pop('tracking_token', None)
            item.update(center_extras(p))
            if row['status'] not in booking.TERMINAL and row['link_expires'] <= time.time():
                item['status'] = 'expired'
            elif row['status'] not in booking.TERMINAL:
                item.update(first_name=p['first_name'], phone=p['phone'])
            requests.append(item)
        prices = [dict(r) for r in db.execute(
            'SELECT id,entry_key,exam,amount_cents,price_type,contrast,interpretation_included,note,submitted,status,decided FROM center_price_submissions '
            'WHERE email_hash IN (' + ','.join('?' * len(hashes)) + ') ORDER BY submitted DESC LIMIT 200', hashes).fetchall()]
        prices = [p for p in prices if p['entry_key'] in keys]
        contact_history = [{'field': r['field'], 'old_value': r['old_value'], 'new_value': r['new_value'], 'changed': r['changed'], 'entry_keys': json.loads(r['entry_keys'])}
                           for r in db.execute('SELECT field,old_value,new_value,entry_keys,changed FROM center_contact_changes ORDER BY changed DESC LIMIT 500').fetchall()
                           if keys & set(json.loads(r['entry_keys']))][:100]
        return {'email': email, 'request_inbox': booking.verified_inbox(db, email), 'centers': listings, 'requests': requests, 'center_csrf': csrf, 'price_submissions': prices,
                'median_response_seconds': median_response(requests),
                'live_prices': live_prices(db, sorted(keys)), 'contact_history': contact_history,
                'profile_edits': center_profile.listing(db, hashes),
                'activity': audit.for_center(keys, owned)}


def open_request(path, token, csrf, ident, status=None, appointment=None, reason='', note=None, order_received=None, exam_completed=None):
    queue = []
    marker = booking.CLOSED_QUEUE.set(queue)
    try:
        return _open_request(path, token, csrf, ident, status, appointment, reason, queue, (note, order_received, exam_completed))
    finally:
        booking.CLOSED_QUEUE.reset(marker)


def _open_request(path, token, csrf, ident, status, appointment, reason, queue, notes=(None, None, None)):
    with booking.connection(path, write=True) as db:
        email, listings, _ = identity(db, token, csrf)
        row = booking.get_row(db, ident, lock=True)
        p = booking.unpack(row)
        if p['clinic_id'] not in {item['id'] for item in listings} or p['recipient'].strip().lower() not in [email, *previous_emails(db, email)]:
            raise booking.BookingError('Request unavailable.', 404)
        if status is not None:
            if row['link_expires'] <= time.time():
                raise booking.BookingError('This request has expired.', 410)
            import appointment_slots
            row = appointment_slots.update(db, row, status, appointment, reason)
            booking_chat.enqueue(db, row)
        if any(value is not None for value in notes):
            row = annotate(db, row, *notes)
        p = booking.unpack(row)
        result = booking.receipt(row, db)
        result.pop('tracking_token', None)
        result.update(center_extras(p))
        if row['status'] not in booking.TERMINAL and row['link_expires'] > time.time():
            result.update(first_name=p['first_name'], phone=p['phone'])
        else:
            result['contact_hidden'] = True
            if row['status'] not in booking.TERMINAL:
                result['status'] = 'expired'
    booking.flush_closed(path, queue)
    return result


def submit_prices(path, token, csrf, entry_key, prices, consent):
    """Store center-entered prices as pending. They never change the published directory."""
    if consent is not True:
        raise booking.BookingError('Confirm that these are your current self-pay prices.')
    from center_exams import clean_exam
    prices=[{**item,'exam':clean_exam(item.get('exam'))} for item in prices]
    if not prices or len(prices)>80 or len({item['exam'].casefold() for item in prices})>20:
        raise booking.BookingError('Submit up to 20 exams with four prices per exam.')
    keys=[(item['exam'].casefold(),item['contrast']) for item in prices]
    if len(set(keys))!=len(keys):raise booking.BookingError('Enter each exam and contrast price only once.')

    with booking.connection(path, write=True) as db:
        email, listings, _ = identity(db, token, csrf)
        if entry_key not in {item['id'] for item in listings}:
            raise booking.BookingError('Listing unavailable.', 404)
        now, saved = time.time(), []
        for item in prices:
            cents = int((Decimal(str(item['amount'])) * 100).to_integral_value())
            db.execute("UPDATE center_price_submissions SET status='replaced',decided=? WHERE entry_key=? AND exam=? AND contrast=? AND status='pending'",
                       (now, entry_key, item['exam'], item['contrast']))
            ident = secrets.token_urlsafe(12)
            db.execute('INSERT INTO center_price_submissions(id,entry_key,email_hash,exam,amount_cents,price_type,contrast,interpretation_included,note,submitted) '
                       'VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (ident, entry_key, booking.digest(email), item['exam'], cents, item['price_type'],
                        item['contrast'], item['interpretation_included'], item.get('note', '').strip(), now))
            saved.append({'id': ident, 'exam': item['exam'], 'amount_cents': cents, 'status': 'pending'})
        center_name = next((x.get('name') for x in listings if x['id'] == entry_key), entry_key)
        summary = '\n'.join(f"{p['exam']} ${p['amount']}" + ('' if p['contrast'] == 'unknown' else f" ({p['contrast']} contrast)") for p in prices)
    import admin_alerts
    admin_alerts.notify('prices', center_name, summary)
    return {'saved': saved, 'message': 'Thank you. Your prices will appear after review.'}


def remove_prices(path, token, csrf, entry_key, offer_ids, submission_ids):
    """Withdraw selected prices immediately; new prices still require review."""
    import uuid
    offer_ids, submission_ids = set(offer_ids), set(submission_ids)
    if not (offer_ids or submission_ids) or len(offer_ids)>200 or len(submission_ids)>80:
        raise booking.BookingError('Select prices to remove.')
    with booking.connection(path, write=True) as db:
        email, listings, _ = identity(db, token, csrf)
        if entry_key not in {item['id'] for item in listings}:
            raise booking.BookingError('Listing unavailable.', 404)
        active = core.active_batch(db)
        offers = db.execute('SELECT id,payload FROM offers WHERE batch_id=? AND entry_key=?', (active,entry_key)).fetchall()
        pending = db.execute("SELECT id,exam,contrast FROM center_price_submissions WHERE entry_key=? AND status='pending'", (entry_key,)).fetchall()
        if not offer_ids.issubset({row['id'] for row in offers}) or not submission_ids.issubset({row['id'] for row in pending}):
            raise booking.BookingError('Prices changed. Refresh the page and try again.',409)
        removed = [json.loads(row['payload']) for row in offers if row['id'] in offer_ids]
        if any(item.get('amount') is None or item.get('type') not in ('fixed','starting') for item in removed):
            raise booking.BookingError('Only published numeric prices can be removed.')
        now = time.time()
        pairs={(item['mod'].casefold(), 'either' if item.get('contrast')=='both' else item.get('contrast','unknown')) for item in removed}
        for row in pending:
            if row['id'] in submission_ids or (row['exam'].casefold(),row['contrast']) in pairs:
                db.execute("UPDATE center_price_submissions SET status='replaced',decided=?,decided_by=? WHERE id=? AND status='pending'",(now,email,row['id']))
        batch = active
        if offer_ids:
            center=json.loads(db.execute('SELECT payload FROM entries WHERE batch_id=? AND entry_key=?',(active,entry_key)).fetchone()['payload'])
            remaining=[json.loads(row['payload']) for row in offers if row['id'] not in offer_ids]
            # Rebuild affected price summaries so stale source text cannot restore a withdrawn amount.
            bucket=lambda item: item.get('mod','').lower() if item.get('mod','').upper() in ('MRI','CT') else 'other'
            from center_price_apply import CONTRAST_TEXT
            for field in {bucket(item) for item in removed}:
                lines=[]
                for item in remaining:
                    if bucket(item)!=field or item.get('amount') is None or item.get('type') not in ('fixed','starting'):continue
                    protocol=CONTRAST_TEXT.get(item.get('contrast'),'') if item.get('contrast')!='unknown' else ''
                    lines.append(f"{item['mod']} {'from ' if item['type']=='starting' else ''}${item['amount']:g} {protocol}".strip())
                center[field]='; '.join(lines)
            batch=str(uuid.uuid4())
            db.execute('INSERT INTO batches VALUES(?,?,?,?,?,?)',(batch,core.digest({'parent':active,'removed_prices':sorted(offer_ids)}),'Center price removal',now,'staged','{}'))
            db.execute('INSERT INTO entries(batch_id,entry_key,content_hash,payload) SELECT ?,entry_key,content_hash,payload FROM entries WHERE batch_id=?',(batch,active))
            db.execute('DELETE FROM entries WHERE batch_id=? AND entry_key=?',(batch,entry_key))
            db.execute('INSERT INTO entries VALUES(?,?,?,?)',(batch,entry_key,core.digest(center),core.canonical(center)))
            db.execute('INSERT INTO offers(batch_id,id,entry_key,amount_cents,max_cents,price_type,payload) SELECT ?,id,entry_key,amount_cents,max_cents,price_type,payload FROM offers WHERE batch_id=?',(batch,active))
            for ident in offer_ids:db.execute('DELETE FROM offers WHERE batch_id=? AND id=?',(batch,ident))
            import spatial
            spatial.clone_index(db,active,batch)
            report={'parent_batch':active,'removed_prices':sorted(offer_ids),'entry_key':entry_key}
            db.execute("UPDATE batches SET status='published',report=? WHERE id=?",(core.canonical(report),batch))
            db.execute("INSERT INTO settings VALUES('active_batch',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(batch,))
            db.execute('INSERT INTO publish_events(batch_id,previous_batch,created,action) VALUES(?,?,?,?)',(batch,active,now,'publish'))
        import audit
        audit.log('center.price.remove',scope=entry_key,target_type='price',target_id=entry_key,actor=email,actor_type='center',old='; '.join(f"{p['mod']} ${p['amount']:g} ({p.get('contrast','unknown')})" for p in removed),detail={'batch':batch,'offer_ids':sorted(offer_ids),'submission_ids':sorted(submission_ids)})
    return {'removed':len(offer_ids),'message':'Prices removed from your listing.','batch':batch}
