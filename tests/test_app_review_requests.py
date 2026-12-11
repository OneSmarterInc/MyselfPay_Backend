"""Requests from the fictional App Store review numbers never reach a center."""
import os
import unittest
from unittest.mock import patch

import booking
import booking_delivery
import core
import review_access
import test_booking


class AppReviewRequestTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_booking.BookingTests()
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def use_phone(self, phone):
        with core.connect(self.fixture.db) as db:
            db.execute('UPDATE mobile_accounts SET phone=? WHERE member_id=?', (phone, 'guest-owner'))

    @patch.dict(os.environ, {'BOOKING_EMAIL_ENABLED': 'true', 'BOOKING_EMAIL_ALLOWED_RECIPIENTS': ''})
    def test_review_request_is_saved_but_never_sent_or_routed(self):
        self.assertIn('+12025550147', review_access.PHONES)
        self.use_phone('+12025550147')
        with patch('booking_mail.send_message') as send:
            item = self.fixture.create()
            self.assertFalse(booking_delivery.deliver(self.fixture.db, item['id']))
            booking.cancel(self.fixture.db, 'guest-owner', item['id'])
            booking.notify_center_closed(self.fixture.db, item['id'], 'patient_cancelled')
        send.assert_not_called()
        with booking.connection(self.fixture.db) as con:
            payload = booking.unpack(booking.get_row(con, item['id']))
            self.assertEqual(payload['delivery_route'], 'app_review')
            for table in ('center_request_routes', 'booking_outbox'):
                n = con.execute(f'SELECT COUNT(*) AS n FROM {table} WHERE request_id=?', (item['id'],)).fetchone()['n']
                self.assertEqual(n, 0, table)
        self.assertEqual(booking.patient(self.fixture.db, item['id'], item['tracking_token'])['status'], 'cancelled')

    @patch.dict(os.environ, {'BOOKING_EMAIL_ENABLED': 'true', 'BOOKING_EMAIL_ALLOWED_RECIPIENTS': ''})
    def test_ordinary_request_still_reaches_the_center(self):
        with patch('booking_mail.send_message') as send:
            item = self.fixture.create()
        self.assertEqual(item['delivery'], 'sent')
        self.assertEqual(send.call_args.args[1], 'appointments@example.test')
        with booking.connection(self.fixture.db) as con:
            n = con.execute('SELECT COUNT(*) AS n FROM center_request_routes WHERE request_id=?', (item['id'],)).fetchone()['n']
            self.assertEqual(n, 1)


if __name__ == '__main__':
    unittest.main()
