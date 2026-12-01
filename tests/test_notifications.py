import unittest
from tests import test_api as fixtures
from unittest.mock import patch

class NotificationTests(unittest.TestCase):
    setUp = fixtures.APITests.setUp
    tearDown = fixtures.APITests.tearDown
    post = fixtures.APITests.post

    def test_authenticated_updates_and_account_isolation(self):
        with patch("booking_delivery.mode", return_value="enabled"), patch("booking_delivery.enabled", return_value=True), patch("booking_delivery.deliver", return_value=False):
            fixtures.APITests.test_mobile_account_booking_create_tracking_and_center_approval(self)
        response = self.client.get('/api/notifications')
        self.assertEqual(response.status_code, 200)
        items = response.json()['notifications']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['status'], 'scheduled')
        self.assertEqual(items[0]['approved_slot']['period'], 'morning')
        self.assertTrue(items[0]['tracking_token'])
        self.assertNotIn('contact_phone', items[0])
        self.assertNotIn('clinic_token', items[0])
        self.assertGreater(items[0]['updated_at'], 0)
        self.post('logout')
        self.assertIn(self.client.get('/api/notifications').status_code, (401, 403))
        self.post('register', {'name':'Other user','email':'other-notifications@example.com','password':'Synthetic-only-passphrase!'})
        self.assertEqual(self.client.get('/api/notifications').json()['notifications'], [])
