"""Add one synthetic center by cloning the published directory transactionally."""
import json
import os
import time
import uuid
import re
from decimal import Decimal, InvalidOperation
from datetime import date
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
import booking
import core
from geo import lookup

CENTER_KEY = 'portal-geetesh-pawar-test-center'
CENTER_NAME = 'Geetesh Pawar Test Imaging Center'


class Command(BaseCommand):
    center_key = CENTER_KEY
    center_name = CENTER_NAME
    offer_prefix = 'portal-geetesh-test-'
    include_website = True
    city = "Dayton"
    state = "OH"
    state_name = "Ohio"
    help = 'Preview a clearly labeled synthetic MRI/CT center; --publish adds it while preserving the active directory.'

    def add_arguments(self, parser):
        parser.add_argument('--publish', action='store_true')
        parser.add_argument('--email', default=None)
        parser.add_argument('--mri', default=None, help='Displayed MRI test price in USD.')
        parser.add_argument('--ct', default=None, help='Displayed CT test price in USD.')
        parser.add_argument('--zip', dest='zip_code', default='', help='Five-digit center ZIP code, stored exactly as provided.')

    def handle(self, **options):
        try:
            email = booking.email_address(options['email'] or os.getenv('TEST_CENTER_EMAIL', ''))
        except booking.BookingError as exc:
            raise CommandError('Set TEST_CENTER_EMAIL to the confirmed center booking recipient.') from exc
        amounts = {}
        for modality in ('MRI','CT'):
            raw=options.get(modality.lower())
            if raw is None:continue
            try:value=Decimal(str(raw))
            except InvalidOperation:raise CommandError('Enter a valid '+modality+' price.') from None
            if not value.is_finite() or value<=0 or value>Decimal('999999.99') or value.as_tuple().exponent < -2:
                raise CommandError('Prices must be positive USD amounts with at most two decimals.')
            amounts[modality]=value
        zip_code=str(options.get('zip_code') or '').strip()
        if zip_code and not re.fullmatch(r'\d{5}',zip_code):raise CommandError('Enter a five-digit ZIP code.')
        places = [p for p in lookup(f"{self.city}, {self.state}") if p['match'] == 'exact']
        if len(places) != 1:
            raise CommandError(f"The bundled {self.city} geography reference is unavailable.")
        place = places[0]
        center = {
            'name': self.center_name, 'area': self.city, 'states': self.state,
            'entity': 'Synthetic portal test center', 'category': 'TEST CENTER — not a medical facility',
            'mri': 'MRI test booking workflow only; no medical care is provided.',
            'ct': 'CT test booking workflow only; no medical care is provided.',
            'other': 'Appointment request, email verification and clinic status workflow testing.',
            'coverage': f"{self.city}, {self.state_name} — fictional test location. Do not travel to this center.",
            'notes': 'TEST CENTER. Synthetic booking workflow only. This center does not perform exams or provide medical care. Use synthetic patient details.',
            'source': settings.FRONTEND_ORIGIN if self.include_website else '', 'additional': '', 'checked': date.today().isoformat(),
            'email': email, 'email_scope': 'appointments and scheduling', 'appointment_email_approved': True,
            'is_test_center': True, 'location_type': 'site',
            'locations': [{'city': self.city, 'state': self.state, 'zip': '', 'latitude': place['latitude'], 'longitude': place['longitude'], 'precision': 'city'}],
        }
        for modality,amount in amounts.items():center[modality.lower()]=modality+' $'+format(amount,'f')
        if zip_code:
            center['zip']=zip_code
            candidates=[item for item in lookup(zip_code) if item['match']=='exact' and item['kind']=='zcta' and item['state']==self.state]
            if len(candidates)==1:
                point=candidates[0]
                center['locations']=[{'city':self.city,'state':self.state,'zip':zip_code,'latitude':point['latitude'],'longitude':point['longitude'],'precision':'zip'}]
        center_hash = core.digest(center)
        offers = [{
            'id': self.offer_prefix + mod.lower(), 'entry_name': self.center_name,
            'entry_hash': center_hash, 'mod': mod, 'contrast': 'unknown', 'type': 'fixed' if mod in amounts else 'quote',
            "region": f"{self.city}, {self.state}", 'scope': mod + ' test booking — no clinical exam',
            'included': 'Configured test price only. No clinical service is provided.' if mod in amounts else 'Synthetic appointment workflow only. No clinical service or price is offered.',
            'order': 'Use synthetic patient details. This is not a medical facility.',
            'source': settings.FRONTEND_ORIGIN if self.include_website else '',
        } for mod in ('MRI', 'CT')]
        db = settings.DOMAIN_DATABASE
        if not options['publish']:
            with core.connect(db) as con:
                active = core.active_batch(con)
                count = con.execute('SELECT COUNT(*) AS n FROM entries WHERE batch_id=?', (active,)).fetchone()['n']
            self.stdout.write(f'Preview only: {self.center_name}; {email}; ZIP {zip_code or "not provided"}; prices {amounts}; {self.city}, {self.state}; MRI/CT test services; current listings: {count}. No data changed. Use --publish after reviewing the target database and backup.')
            return
        with core.connect(db) as con:
            con.execute("INSERT INTO settings(key,value) VALUES('portal-test-center-lock','1') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
            active = core.active_batch(con)
            existing = con.execute('SELECT content_hash FROM entries WHERE batch_id=? AND entry_key=?', (active, self.center_key)).fetchone()
            if existing and existing['content_hash'] == center_hash:
                self.stdout.write('The test center is already published with these settings. No directory replacement needed.')
                return
            batch = str(uuid.uuid4())
            signature = core.digest({'parent': active, 'test_center': center, 'offers': offers})
            con.execute('INSERT INTO batches VALUES(?,?,?,?,?,?)', (batch, signature, 'Portal synthetic test center', time.time(), 'staged', '{}'))
            if active:
                con.execute('INSERT INTO entries(batch_id,entry_key,content_hash,payload) SELECT ?,entry_key,content_hash,payload FROM entries WHERE batch_id=? AND entry_key<>?', (batch, active, self.center_key))
                con.execute('INSERT INTO offers(batch_id,id,entry_key,amount_cents,max_cents,price_type,payload) SELECT ?,id,entry_key,amount_cents,max_cents,price_type,payload FROM offers WHERE batch_id=? AND entry_key<>?', (batch, active, self.center_key))
            con.execute('INSERT INTO entries VALUES(?,?,?,?)', (batch, self.center_key, center_hash, core.canonical(center)))
            for offer in offers:
                con.execute('INSERT INTO offers VALUES(?,?,?,?,?,?,?)', (batch, offer['id'], self.center_key, int(amounts[offer['mod']]*100) if offer['mod'] in amounts else None, None, offer['type'], core.canonical(offer)))
            count = con.execute('SELECT COUNT(*) AS n FROM entries WHERE batch_id=?', (batch,)).fetchone()['n']
            offer_count = con.execute('SELECT COUNT(*) AS n FROM offers WHERE batch_id=?', (batch,)).fetchone()['n']
            import spatial
            spatial.index_batch(con, batch)
            report = core.canonical({'entry_count': count, 'offer_count': offer_count, 'parent_batch': active, 'test_center_added': True})
            con.execute("UPDATE batches SET status='published',report=? WHERE id=?", (report, batch))
            con.execute("INSERT INTO settings VALUES('active_batch',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (batch,))
            con.execute('INSERT INTO publish_events(batch_id,previous_batch,created,action) VALUES(?,?,?,?)', (batch, active, time.time(), 'publish'))
        self.stdout.write(self.style.SUCCESS(f'Published {self.center_name}. Listings: {count}; offers: {offer_count}. Previous batch preserved: {active}.'))
