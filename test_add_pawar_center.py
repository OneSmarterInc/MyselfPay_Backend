import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch
from api.management.commands.add_pawar_center import add_center, NAME, EMAIL


class PawarCenterTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript(Path('ops/myselfpay-main-data.sql').read_text())
        self.db.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT); CREATE TABLE batches(id TEXT,source_name TEXT,status TEXT,created REAL); CREATE TABLE entries(batch_id TEXT,entry_key TEXT,payload TEXT); INSERT INTO settings VALUES('directory-source','myselfpay_main_data'); INSERT INTO batches VALUES('active','myselfpay_main_data','published',1);")
        def publish(db,ident,edits,report):
            for key,value in edits.items():
                db.execute('DELETE FROM entries WHERE entry_key=?',(key,))
                db.execute('INSERT INTO entries VALUES(?,?,?)',('active',key,json.dumps(value)))
        self.publisher=patch('center_contact._clone_batch',side_effect=publish).start()
        self.addCleanup(patch.stopall)
        patch('main_data.row_entry',side_effect=lambda r:dict(name=r['center_name'],states='MI',email=r['center_email'],address=r.get('center_address') or '')).start()

    def test_rerun_keeps_one_record_and_one_listing(self):
        add_center(self.db);self.db.commit();add_center(self.db)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM myselfpay_main_data').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM entries').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT center_email FROM myselfpay_main_data').fetchone()[0],EMAIL)
        self.publisher.assert_called_once()

    def test_reuses_existing_listing_and_preserves_address_and_price(self):
        self.db.execute('INSERT INTO myselfpay_main_data(record_key,entry_key,center_name,center_state,center_address,center_price) VALUES(?,?,?,?,?,?)',('existing','existing-key',NAME,'Michigan MI','Existing address','Existing price'))
        self.db.commit();add_center(self.db)
        row=self.db.execute('SELECT * FROM myselfpay_main_data').fetchone()
        self.assertEqual((row['record_key'],row['entry_key'],row['center_address'],row['center_price']),('existing','existing-key','Existing address','Existing price'))

    def test_existing_duplicates_stop_without_writing(self):
        for key in ('one','two'):
            self.db.execute('INSERT INTO myselfpay_main_data(record_key,center_name,center_state) VALUES(?,?,?)',(key,NAME,'Michigan MI'))
        self.db.commit()
        with self.assertRaisesRegex(ValueError,'Multiple matching'):
            add_center(self.db)
        self.publisher.assert_not_called()
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM myselfpay_main_data WHERE center_email IS NOT NULL').fetchone()[0],0)
