import json
import os
import sqlite3
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
import booking
import center_profile
import core
import main_data


class CenterNameTests(unittest.TestCase):
    def test_name_validation(self):
        self.assertEqual(center_profile.clean('name','  Pawar   Imaging Center  '),'Pawar Imaging Center')
        for value in ('','A','1234','x'*181):
            with self.assertRaises(booking.BookingError):center_profile.clean('name',value)

    def test_approval_updates_main_directory_workspace_and_offer_without_changing_key(self):
        handle,path=tempfile.mkstemp();os.close(handle);self.addCleanup(lambda:os.unlink(path))
        with core.connect(path) as db:
            db.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);CREATE TABLE batches(id TEXT PRIMARY KEY,content_hash TEXT,source_name TEXT,created REAL,status TEXT,report TEXT);CREATE TABLE entries(batch_id TEXT,entry_key TEXT,content_hash TEXT,payload TEXT);CREATE TABLE offers(batch_id TEXT,id TEXT,entry_key TEXT,amount_cents INTEGER,max_cents INTEGER,price_type TEXT,payload TEXT);CREATE TABLE publish_events(batch_id TEXT,previous_batch TEXT,created REAL,action TEXT);CREATE TABLE center_pro_center(name TEXT,directory_key TEXT);")
            db.executescript(Path('ops/center-profile.sql').read_text())
            db.executescript(Path('ops/myselfpay-main-data.sql').read_text())
            db.execute("INSERT INTO settings VALUES('directory-source','myselfpay_main_data')")
            db.execute('INSERT INTO batches VALUES(?,?,?,?,?,?)',('old','hash','myselfpay_main_data',1,'published','{}'))
            payload=dict(name='Old center',states='MI',main_data_record_key='record',address='Existing address')
            db.execute('INSERT INTO entries VALUES(?,?,?,?)',('old','stable-key','hash',json.dumps(payload)))
            db.execute('INSERT INTO center_pro_center VALUES(?,?)',('Old center','stable-key'))
            db.execute('INSERT INTO offers VALUES(?,?,?,?,?,?,?)',('old','mri','stable-key',10000,None,'fixed',json.dumps(dict(entry_name='Old center',amount=100))))
            db.execute('INSERT INTO myselfpay_main_data(record_key,entry_key,center_name,center_state,center_address) VALUES(?,?,?,?,?)',('record','stable-key','Old center','Michigan MI','Existing address'))
            db.execute("INSERT INTO center_profile_edits(id,entry_key,email_hash,field,value,old_value,submitted) VALUES(?,?,?,?,?,?,?)",('edit','stable-key','owner','name','Pawar Imaging Center','Old center',2))
        def row_entry(row):
            return dict(name=row['center_name'],states='MI',address=row['center_address'],main_data_record_key=row['record_key'])
        with patch.dict('sys.modules',{'spatial':types.SimpleNamespace(clone_index=lambda *args:None)}),patch('main_data.row_entry',side_effect=row_entry),patch('audit.log'):
            result=center_profile.approve(path,'edit','Reviewer')
        with core.connect(path) as db:
            self.assertEqual(db.execute('SELECT name FROM center_pro_center').fetchone()['name'],'Pawar Imaging Center')
            main=db.execute('SELECT * FROM myselfpay_main_data').fetchone()
            self.assertEqual((main['center_name'],main['entry_key'],main['center_address']),('Pawar Imaging Center','stable-key','Existing address'))
            entry=json.loads(db.execute('SELECT payload FROM entries WHERE batch_id=?',(result['batch'],)).fetchone()['payload'])
            self.assertEqual(entry['name'],'Pawar Imaging Center')
            offer=json.loads(db.execute('SELECT payload FROM offers WHERE batch_id=?',(result['batch'],)).fetchone()['payload'])
            self.assertEqual(offer['entry_name'],'Pawar Imaging Center')
            self.assertEqual(db.execute('SELECT status FROM center_profile_edits').fetchone()['status'],'approved')
