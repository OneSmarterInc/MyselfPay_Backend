"""Add the requested state-only listing without inventing clinical or address data."""
import json
import sqlite3
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
import core
import main_data

NAME = 'Pawar Imaging Center'
EMAIL = 'giteshpawar2611@gmail.com'


def add_center(db):
    if isinstance(db, sqlite3.Connection):
        db.execute('BEGIN IMMEDIATE')
    else:
        db.execute('LOCK TABLE myselfpay_main_data IN SHARE ROW EXCLUSIVE MODE')
        db.execute("SELECT value FROM settings WHERE key='directory-source' FOR UPDATE")
    source = db.execute("SELECT value FROM settings WHERE key='directory-source'").fetchone()
    if not source or source['value'] != 'myselfpay_main_data':
        raise ValueError('The main-data directory must be enabled before adding this listing.')
    rows = db.execute('SELECT * FROM myselfpay_main_data WHERE LOWER(TRIM(center_name))=? AND UPPER(TRIM(center_state)) IN (?,?)', (NAME.lower(), 'MICHIGAN MI', 'MI')).fetchall()
    if len(rows) > 1:
        raise ValueError('Multiple matching Pawar listings exist. No changes made; resolve them first.')
    active = core.active_batch(db)
    published = db.execute('SELECT entry_key,payload FROM entries WHERE batch_id=?', (active,)).fetchall()
    matches = [r for r in published if json.loads(r['payload']).get('name','').strip().casefold() == NAME.casefold() and json.loads(r['payload']).get('states') == 'MI']
    if len(matches) > 1:
        raise ValueError('Multiple matching published listings exist. No changes made.')
    row = dict(rows[0]) if rows else {**dict.fromkeys(main_data.STORAGE_FIELDS), 'record_key':core.digest(['manual-center', NAME.lower(), 'MI']), 'center_name':NAME, 'center_state':'Michigan MI'}
    key = row.get('entry_key') or (matches[0]['entry_key'] if matches else 'main-' + row['record_key'])
    if matches and matches[0]['entry_key'] != key:
        raise ValueError('Existing listing keys disagree. No changes made.')
    row['center_email'] = EMAIL
    columns = ('record_key',) + main_data.STORAGE_FIELDS + ('entry_key',)
    row['entry_key'] = key
    db.execute('INSERT INTO myselfpay_main_data ('+','.join(columns)+') VALUES ('+','.join('?' for _ in columns)+') ON CONFLICT(record_key) DO UPDATE SET center_email=excluded.center_email,entry_key=excluded.entry_key', tuple(row.get(k) for k in columns))
    payload = json.loads(matches[0]['payload']) if matches else main_data.row_entry(row)
    changed_email = payload.get('email') != EMAIL
    payload.update(email=EMAIL)
    if changed_email:
        for field in ('appointment_email_approved','default_email_managed','email_scope'):
            payload.pop(field, None)
    if matches and not changed_email:
        return 'Already exists. No duplicate added.'
    from center_contact import _clone_batch
    _clone_batch(db, 'add-pawar-center', {key:payload}, {'center_default_email':key})
    return 'Published Pawar Imaging Center in Michigan. Existing listings preserved.'


class Command(BaseCommand):
    help = 'Add/update Pawar Imaging Center, Michigan, once; preserve existing address and prices.'

    def handle(self, *args, **options):
        try:
            with core.connect(settings.DOMAIN_DATABASE) as db:
                result = add_center(db)
        except ValueError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(self.style.SUCCESS(result))
