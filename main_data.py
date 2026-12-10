"""Exact eight-column CSV storage and atomic publication to the existing catalog."""
import csv
import datetime as dt
import hashlib
import json
import re
import sqlite3
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path
import core

FIELDS = ('center_name', 'center_state', 'center_zip', 'center_address', 'center_website', 'center_email', 'center_phone_no', 'center_price')
STORAGE_FIELDS = FIELDS + ('scraper_date',)
CODES = set('AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY AS GU MP PR VI'.split())

PUBLICATION_POLICY = 'email-or-price-v1'


def has_value(value):
    return str(value or '').strip().casefold() not in ('', 'null', 'none', 'n/a', 'not found', 'not available')


def visible_row(row):
    return has_value(row['center_email']) or has_value(row['center_price'])



def read_csv(filename):
    csv.field_size_limit(10000000)
    result = []
    occurrences = Counter()
    with open(filename, encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        headers = tuple(reader.fieldnames or ())
        if headers not in (FIELDS, STORAGE_FIELDS):
            raise ValueError('CSV headers must be exactly: ' + ','.join(FIELDS) + ' (optionally followed by scraper_date)')
        for number, raw in enumerate(reader, 2):
            if None in raw or any(v is None for v in raw.values()):
                raise ValueError(f'Invalid CSV column count on row {number}')
            row = {key: None if not raw[key].strip() or raw[key].strip().casefold() == 'null' else raw[key] for key in FIELDS}
            if 'scraper_date' in headers:
                value = raw['scraper_date'].strip()
                try:
                    parsed = dt.datetime.strptime(value, '%m/%d/%Y')
                    if parsed.strftime('%m/%d/%Y') != value: raise ValueError()
                except ValueError:
                    raise ValueError(f'Expected scraper_date in MM/DD/YYYY format on CSV row {number}') from None
                row['scraper_date'] = value
            state = row['center_state'] or ''
            if not re.fullmatch(r'[^;]+ [A-Z]{2}', state) or state[-2:] not in CODES:
                raise ValueError(f'Expected one state per row on CSV row {number}')
            identity = [(row[key] or '').strip().casefold() for key in FIELDS[:3]]
            signature = core.canonical(identity)
            ordinal = occurrences[signature]
            occurrences[signature] += 1
            row['record_key'] = hashlib.sha256(core.canonical([identity, ordinal]).encode()).hexdigest()
            result.append(row)
    if not result:
        raise ValueError('CSV has no records')
    return result


def row_entry(row):
    from facility_locations import enrich
    state = row['center_state'][-2:]
    text = row['center_price'] or ''
    grouped = defaultdict(list)
    active = 'other'
    for line in text.splitlines():
        if re.match(r'^MRI\b', line, re.I): active = 'mri'
        elif re.match(r'^CT\b', line, re.I): active = 'ct'
        elif re.match(r'^(?:X[ -]?ray|Ultrasound|Mammogram|PET|DEXA|Other scans)\b', line, re.I): active = 'other'
        grouped[active].append(line)
    urls = re.findall(r'https?://[^\s;<>"|]+', row['center_website'] or '')
    zips = re.findall(r'(?<!\d)\d{5}(?!\d)', row['center_zip'] or '')
    entry = dict(name=row['center_name'] or 'Unnamed imaging center', states=state,
                 area=row['center_state'], entity='Imaging center', category='Imported source listing',
                 coverage=row['center_address'] or row['center_state'], address=row['center_address'] or '',
                 zip=zips[0] if len(zips)==1 else '', zip_codes=row['center_zip'] or '',
                 phone=row['center_phone_no'] or '', email=row['center_email'] or '',
                 website=urls[0] if urls else '', source=urls[0] if urls else '',
                 additional=' '.join(urls[1:]), checked='', notes='',
                 mri='\n'.join(grouped['mri']).strip(), ct='\n'.join(grouped['ct']).strip(),
                 other='\n'.join(grouped['other']).strip(),
                 main_data_record_key=row['record_key'], price_verification='unverified', workbook_prices=True,
                 main_data_values={key:row.get(key) for key in STORAGE_FIELDS})
    # A state-only record must not be located at an invented city or ZIP.
    entry['locations'] = [{'city':'', 'state':state, 'zip':z} for z in zips]
    entry, _ = enrich(entry)
    return entry


def publish(db):
    import spatial
    rows = db.execute('SELECT * FROM myselfpay_main_data ORDER BY record_key').fetchall()
    if not rows: raise ValueError('Cannot publish an empty main data table')
    previous = core.active_batch(db)
    old = {r['entry_key']:json.loads(r['payload']) for r in db.execute('SELECT entry_key,payload FROM entries WHERE batch_id=?', (previous,)).fetchall()} if previous else {}
    matches = defaultdict(list)
    for key, entry in old.items():
        for state in re.split(r'[;,]', entry.get('states','')):
            matches[(entry.get('name','').strip().casefold(), state.strip().upper())].append(key)
    # An unmapped row must never borrow a key already owned by another main row,
    # even when that owner sorts later or is currently hidden from publication.
    reserved = {r['entry_key'] for r in rows if r['entry_key']}
    used = set()
    mapped = []
    for raw in rows:
        row = dict(raw)
        if not visible_row(row):
            continue
        entry = row_entry(row)
        key = row['entry_key']
        if not key:
            candidates = [k for k in matches[(entry['name'].strip().casefold(),entry['states'])] if k not in used and k not in reserved]
            exact = [k for k in candidates if (old[k].get('zip_codes') or old[k].get('zip') or '') == entry['zip_codes']]
            candidates = exact or candidates
            key = candidates[0] if len(candidates)==1 else 'main-' + row['record_key']
        if key in used: raise ValueError('Duplicate published center key')
        used.add(key)
        # Preserve scheduling-contact approvals only when the old listing email is unchanged.
        prior = old.get(key, {})
        if entry['email'] and entry['email'] == prior.get('email'):
            for field in ('email_scope','appointment_email_approved','default_email_managed'):
                if field in prior: entry[field]=prior[field]
        mapped.append((key,entry,row['record_key']))
    version = str(uuid.uuid4())
    content_hash = core.digest([(key,entry) for key,entry,_ in mapped])
    current_hash = db.execute('SELECT content_hash FROM batches WHERE id=?',(previous,)).fetchone() if previous else None
    if current_hash and current_hash['content_hash']==content_hash:
        return {'batch':previous,'published_centers':len(mapped),'publication_changed':False}
    # Include the parent so publishing a previously-used dataset remains possible.
    report = {'published_centers':len(mapped),'source':'myselfpay_main_data','previous_batch':previous}
    db.execute('INSERT INTO batches VALUES(?,?,?,?,?,?)',(version,core.digest([content_hash,version]),'myselfpay_main_data',time.time(),'staged','{}'))
    db.executemany('INSERT INTO entries VALUES(?,?,?,?)',[(version,key,core.digest(entry),core.canonical(entry)) for key,entry,_ in mapped])
    # Mapped offers are not copied: imported source quotes must not become confirmed numeric offers.
    db.executemany('UPDATE myselfpay_main_data SET entry_key=? WHERE record_key=?',[(key,rkey) for key,_,rkey in mapped])
    spatial.index_batch(db, version)
    report['spatial_rows']=db.execute('SELECT COUNT(*) AS n FROM spatial_locations WHERE batch_id=?',(version,)).fetchone()['n']
    db.execute('UPDATE batches SET status=?,report=? WHERE id=?',('published',core.canonical(report),version))
    db.execute("INSERT INTO settings(key,value) VALUES('active_batch',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(version,))
    db.execute('INSERT INTO publish_events(batch_id,previous_batch,created,action) VALUES(?,?,?,?)',(version,previous,time.time(),'publish'))
    # Separate marker supports no-op repeat publication without colliding with historical batch hashes.
    db.execute("INSERT INTO settings(key,value) VALUES('main-data-published-hash',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(core.digest([PUBLICATION_POLICY, sorted((dict(r)['record_key'], [dict(r).get(k) for k in STORAGE_FIELDS]) for r in rows)]),))
    return {**report,'batch':version,'publication_changed':True}


def run(filename, path, *, apply=False, replace=False, publish_rows=False, backup_dir='backups', preserve_missing=False):
    incoming = read_csv(filename)
    with core.connect(path) as db:
        if apply:
            if isinstance(db,sqlite3.Connection): db.execute('BEGIN IMMEDIATE')
            else: db.execute('LOCK TABLE myselfpay_main_data IN SHARE ROW EXCLUSIVE MODE')
        old = {r['record_key']:dict(r) for r in db.execute('SELECT * FROM myselfpay_main_data').fetchall()}
        for row in incoming:
            existing = old.get(row['record_key'], {})
            row.setdefault('scraper_date', existing.get('scraper_date'))
            if preserve_missing:
                for field in FIELDS:
                    if not has_value(row[field]) and has_value(existing.get(field)):
                        row[field] = existing[field]
        keys={row['record_key'] for row in incoming}
        changed=[row for row in incoming if row['record_key'] not in old or any(old[row['record_key']].get(key)!=row[key] for key in STORAGE_FIELDS)]
        stale=set(old)-keys if replace else set()
        report={'csv_rows':len(incoming),'new_rows':sum(r['record_key'] not in old for r in incoming),'changed_rows':len(changed),'removed_rows':len(stale),'total_table_rows':len(keys) if replace else len(set(old)|keys),'dry_run':not apply,'website_visible_rows':sum(visible_row(row) for row in incoming)}
        if not apply: return report
        if (changed or stale) and old:
            folder=Path(backup_dir);folder.mkdir(parents=True,exist_ok=True)
            backup=folder/('myselfpay-main-data-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]+'.json')
            backup.write_text(core.canonical(list(old.values())),encoding='utf-8')
            report['backup_file']=str(backup)
        if changed:
            columns=('record_key',)+STORAGE_FIELDS
            update=','.join(f'{k}=excluded.{k}' for k in STORAGE_FIELDS)
            db.executemany('INSERT INTO myselfpay_main_data('+','.join(columns)+') VALUES('+','.join('?' for _ in columns)+') ON CONFLICT(record_key) DO UPDATE SET '+update,[tuple(r[k] for k in columns) for r in changed])
        for key in stale: db.execute('DELETE FROM myselfpay_main_data WHERE record_key=?',(key,))
        if publish_rows:
            previous=core.active_batch(db)
            marker=db.execute("SELECT value FROM settings WHERE key='main-data-published-hash'").fetchone()
            if not changed and not stale and marker and previous and marker['value']==core.digest([PUBLICATION_POLICY, sorted((key,[row.get(k) for k in STORAGE_FIELDS]) for key,row in old.items())]):
                batch=db.execute('SELECT source_name FROM batches WHERE id=?',(previous,)).fetchone()
                if batch and batch['source_name']=='myselfpay_main_data':
                    report.update(batch=previous,publication_changed=False,published_centers=sum(visible_row(row) for row in old.values()))
                    db.execute("INSERT INTO settings(key,value) VALUES('directory-source','myselfpay_main_data') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
                    return report
            report.update(publish(db))
            db.execute("INSERT INTO settings(key,value) VALUES('directory-source','myselfpay_main_data') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
        return report


def sync_approved_edits(db, edits, report):
    """Persist approved profile/contact edits within the caller's publication transaction."""
    selected = report.get('center_profile') or report.get('center_contact')
    if report.get('center_default_email'): selected = 'email'
    columns = {'name':'center_name','address':'center_address','website':'center_website','zip':'center_zip',
               'state':'center_state','phone':'center_phone_no','email':'center_email'}
    for key, payload in edits.items():
        raw = db.execute('SELECT * FROM myselfpay_main_data WHERE entry_key=?',(key,)).fetchone()
        if not raw:
            if payload.get('main_data_record_key'):
                raise ValueError('The main data row for this listing is missing.')
            continue
        row = dict(raw)
        fields = report.get('approved_fields',{}).get(key, [selected] if selected else [])
        for field in fields:
            if field not in columns: continue
            if field=='website': value=payload.get('source') or payload.get('website')
            elif field=='state':
                import geo
                code=payload.get('states','').strip()
                state=next((v for v in geo.lookup(code) if v['kind']=='state' and v['state']==code),None)
                value=(state['name']+' '+code) if state else code
            else:value=payload.get(field)
            row[columns[field]]=value or None
            # Address approval may explicitly resolve a previously missing ZIP.
            if field=='address' and payload.get('zip'):row['center_zip']=payload['zip']
        db.execute('UPDATE myselfpay_main_data SET '+','.join(k+'=?' for k in FIELDS)+' WHERE record_key=?',
                   tuple(row[k] for k in FIELDS)+(row['record_key'],))
        payload.update(row_entry(row))
    db.execute("DELETE FROM settings WHERE key='main-data-published-hash'")


def reconcile_approved_profiles(path, *, apply=False):
    """Repair profile approvals made after main-table publication began; never apply pending requests."""
    import center_contact, center_profile
    with core.connect(path) as db:
        source=db.execute("SELECT value FROM settings WHERE key='directory-source'").fetchone()
        if not source or source['value']!='myselfpay_main_data':
            raise ValueError('The main data source must be enabled first.')
        if apply:
            if isinstance(db,sqlite3.Connection): db.execute('BEGIN IMMEDIATE')
            else: db.execute("SELECT value FROM settings WHERE key='directory-source' FOR UPDATE")
        since=db.execute("SELECT MIN(created) AS first FROM batches WHERE source_name='myselfpay_main_data' AND status='published'").fetchone()['first']
        if since is None:raise ValueError('No main data publication exists.')
        active=core.active_batch(db)
        current={r['entry_key']:json.loads(r['payload']) for r in db.execute('SELECT entry_key,payload FROM entries WHERE batch_id=?',(active,)).fetchall()}
        def resolve_key(key):
            if key in current:return key
            history=db.execute('SELECT e.payload FROM entries e JOIN batches b ON b.id=e.batch_id WHERE e.entry_key=? ORDER BY b.created DESC LIMIT 1',(key,)).fetchone()
            if not history:return None
            old=json.loads(history['payload']);name=old.get('name','').strip().casefold()
            states={v.strip() for v in old.get('states','').split(';')}
            matches=[k for k,v in current.items() if v.get('name','').strip().casefold()==name and v.get('states') in states]
            return matches[0] if len(matches)==1 else None
        latest={}
        unresolved=0
        for raw in db.execute("SELECT * FROM center_profile_edits WHERE status='approved' ORDER BY decided,id",()).fetchall():
            target=resolve_key(raw['entry_key'])
            if target:latest[(target,raw['field'])]=dict(raw)
            else:unresolved+=1
        edits={};fields=defaultdict(list)
        mapping={'name':'center_name','website':'center_website','address':'center_address','zip':'center_zip','state':'center_state'}
        for (key,field),request in sorted(latest.items(),key=lambda x:(x[1]['decided'],x[1]['id'])):
            if field not in mapping or key not in current:continue
            main=db.execute('SELECT * FROM myselfpay_main_data WHERE entry_key=?',(key,)).fetchone()
            if not main:continue
            actual=main[mapping[field]] or ''
            if field=='state':actual=actual[-2:]
            snapshot=(current[key].get('main_data_values') or {}).get(mapping[field]) or ''
            if field=='state':snapshot=snapshot[-2:]
            if actual==request['value'] and snapshot==request['value']:continue
            payload=edits.setdefault(key,dict(current[key]));value=center_profile.clean(field,request['value'])
            if field=='name':payload['name']=value
            elif field=='website':payload['source']=value
            elif field=='zip':center_profile.apply_zip(payload,value)
            elif field=='state':center_profile.apply_state(payload,value)
            else:
                payload['address']=value
                match=re.search(r'\b([0-9]{5})(?:-[0-9]{4})?\s*$',value)
                if match:center_profile.apply_zip(payload,match[1])
            fields[key].append(field)
        price_latest={}
        for raw in db.execute("SELECT * FROM center_price_submissions WHERE status='approved' ORDER BY decided,id").fetchall():
            target=resolve_key(raw['entry_key'])
            if target:price_latest[target]={**dict(raw),'source_entry_key':raw['entry_key'],'entry_key':target}
        price_centers=0
        for key,submission in price_latest.items():
            # Use a savepoint so preview can run the exact synchronization without persisting it.
            db.execute('SAVEPOINT price_repair_preview')
            before=db.execute('SELECT center_price FROM myselfpay_main_data WHERE entry_key=?',(key,)).fetchone()
            fresh=sync_approved_price(db,submission)
            changed=bool(fresh and (not before or before['center_price']!=fresh['main_data_values']['center_price'] or current[key].get('main_data_values',{}).get('center_price')!=fresh['main_data_values']['center_price']))
            if not apply:db.execute('ROLLBACK TO SAVEPOINT price_repair_preview')
            db.execute('RELEASE SAVEPOINT price_repair_preview')
            if changed:
                target=edits.setdefault(key,dict(current[key]))
                for field in ('mri','ct','other'):target[field]=fresh[field]
                target['main_data_values']={**target.get('main_data_values',{}),'center_price':fresh['main_data_values']['center_price']}
                price_centers+=1
        report={'affected_centers':len(edits),'approved_fields':sum(len(v) for v in fields.values()),'approved_price_centers':price_centers,'unresolved_approved_profiles':unresolved,'dry_run':not apply}
        if apply and edits:
            batch,previous=center_contact._clone_batch(db,'reconcile-'+uuid.uuid4().hex,edits,{'main_data_reconcile':True,'approved_fields':dict(fields)})
            report.update(batch=batch,previous_batch=previous)
        return report


def sync_approved_price(db, submission):
    """Maintain authoritative starting summaries and protocol details in the main price column."""
    raw=db.execute('SELECT * FROM myselfpay_main_data WHERE entry_key=?',(submission['entry_key'],)).fetchone()
    if not raw:return None
    row=dict(raw)
    latest={}
    for item in db.execute("SELECT * FROM center_price_submissions WHERE entry_key IN (?,?) AND status='approved' ORDER BY decided,id",(submission['entry_key'],submission.get('source_entry_key',submission['entry_key']))).fetchall():
        latest[(item['exam'],item['contrast'])]=dict(item)
    latest[(submission['exam'],submission['contrast'])]=dict(submission)
    marker='\n\n[Approved center prices]\n'
    base=(row['center_price'] or '').split(marker,1)[0]
    exams={key[0] for key in latest}
    summaries=[];details=[]
    for line in base.splitlines():
        match=re.match(r'^(.+) starts at \$[\d,.]+$',line.strip())
        if match:
            if match[1] not in exams:summaries.append(line.strip())
        else:details.append(line)
    order={'MRI':0,'CT':1,'X-ray':2,'Ultrasound':3,'Mammogram':4,'DEXA':5}
    def money(cents):return ('$'+format(cents/100,',.2f')).removesuffix('.00')
    for exam in sorted(exams,key=lambda x:(order.get(x,10),x)):
        summaries.append(exam+' starts at '+money(min(v['amount_cents'] for k,v in latest.items() if k[0]==exam)))
    summaries.sort(key=lambda line:(order.get(line.split(' starts at ')[0],10),line))
    protocol={'without':'without contrast','with':'with contrast','either':'with or without contrast','both':'with and without contrast','unknown':'contrast not specified'}
    approved=[]
    for (exam,contrast),value in sorted(latest.items(),key=lambda x:(order.get(x[0][0],10),x[0])):
        kind='fixed price' if value['price_type']=='fixed' else 'starting price'
        approved.append(exam+' '+money(value['amount_cents'])+' — '+protocol.get(contrast,contrast)+'; '+kind)
    reference='\n'.join(details).strip()
    text='\n'.join(summaries)+(('\n\n'+reference) if reference else '')+marker+'\n'.join(approved)
    if text!=row['center_price']:
        db.execute('UPDATE myselfpay_main_data SET center_price=? WHERE record_key=?',(text,row['record_key']))
        db.execute("DELETE FROM settings WHERE key='main-data-published-hash'")
    row['center_price']=text
    return row_entry(row)
