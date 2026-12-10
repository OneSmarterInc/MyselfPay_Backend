import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import core
import center_price_apply as prices


class GroupedPriceTests(unittest.TestCase):
    def setUp(self):
        handle,self.path=tempfile.mkstemp(suffix='.sqlite3');os.close(handle)
        self.addCleanup(lambda:os.unlink(self.path))
        with core.connect(self.path) as db:
            db.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT); CREATE TABLE center_price_submissions(id TEXT PRIMARY KEY,entry_key TEXT,status TEXT);")
            db.executemany('INSERT INTO center_price_submissions VALUES(?,?,?)',[('mri','one','pending'),('ct','one','pending'),('other','two','pending')])

    def test_grouping_keeps_one_row_per_center_and_each_price(self):
        rows=[dict(id='mri',entry_key='one',center='One',status='pending'),dict(id='ct',entry_key='one',center='One',status='approved'),dict(id='other',entry_key='two',center='Two',status='pending')]
        grouped=prices.group_prices(rows)
        self.assertEqual(len(grouped),2)
        self.assertEqual([r['id'] for r in grouped[0]['prices']],['mri','ct'])
        self.assertEqual([r['id'] for r in grouped[0]['pending']],['mri'])

    def approve(self,path,ident,by,*,_db):
        _db.execute("UPDATE center_price_submissions SET status='approved' WHERE id=?",(ident,))

    def test_all_confirms_only_the_displayed_center_prices(self):
        with patch.object(prices,'approve',side_effect=self.approve):
            self.assertEqual(prices.approve_all(self.path,'one',['mri','ct'],'reviewer'),2)
        with core.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM center_price_submissions WHERE status='approved'").fetchone()['n'],2)
            self.assertEqual(db.execute("SELECT status FROM center_price_submissions WHERE id='other'").fetchone()['status'],'pending')

    def test_foreign_stale_and_missing_prices_cannot_be_bulk_confirmed(self):
        for ids in (['mri','other'],['mri','missing'],[]):
            with patch.object(prices,'approve') as approve:
                with self.assertRaises(prices.PriceError):prices.approve_all(self.path,'one',ids,'reviewer')
                approve.assert_not_called()
        with core.connect(self.path) as db:db.execute("UPDATE center_price_submissions SET status='approved' WHERE id='ct'")
        with self.assertRaises(prices.PriceError):prices.approve_all(self.path,'one',['mri','ct'],'reviewer')

    def test_any_failure_rolls_back_all_prices(self):
        def fail(path,ident,by,*,_db):
            self.approve(path,ident,by,_db=_db)
            if ident=='ct':raise prices.PriceError('Cannot publish')
        with patch.object(prices,'approve',side_effect=fail):
            with self.assertRaises(prices.PriceError):prices.approve_all(self.path,'one',['mri','ct'],'reviewer')
        with core.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM center_price_submissions WHERE status='approved'").fetchone()['n'],0)
