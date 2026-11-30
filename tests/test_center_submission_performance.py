import json
import unittest
from unittest.mock import patch
import booking
import center_portal
import test_booking

class CenterSubmissionPerformanceTests(unittest.TestCase):
    setUp=test_booking.BookingTests.setUp
    tearDown=test_booking.BookingTests.tearDown
    verify_email=test_booking.BookingTests.verify_email
    verify_phone=test_booking.BookingTests.verify_phone

    def test_identity_loads_only_owned_center_without_import_evidence(self):
        with booking.connection(self.db) as db:
            original=db.execute("SELECT payload FROM entries WHERE entry_key='clinic-1'").fetchone()
            item=json.loads(original['payload']);item['source_fields']={'large':'x'*1000000}
            db.execute("UPDATE entries SET payload=? WHERE entry_key='clinic-1'",(json.dumps(item),))
            other={**item,'email':'unrelated@example.test'}
            db.execute('INSERT INTO entries VALUES(?,?,?,?)',('batch','other','hash',json.dumps(other)))
            loads=json.loads
            with patch('center_portal.json.loads',wraps=loads) as decode:
                owned=center_portal.centers(db,'appointments@example.test')
            self.assertEqual([item['id'] for item in owned],['clinic-1'])
            self.assertEqual(decode.call_count,1)
            self.assertLess(len(decode.call_args.args[0]),10000)
            self.assertIn('source_fields',loads(db.execute("SELECT payload FROM entries WHERE entry_key='clinic-1'").fetchone()['payload']))
