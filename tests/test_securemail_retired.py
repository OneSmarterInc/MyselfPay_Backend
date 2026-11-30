import os
import unittest
from email.message import EmailMessage
from unittest.mock import patch, MagicMock
import booking_chat
import booking_mail
import securemail_api

class RetiredSecureMailTests(unittest.TestCase):
    @patch.dict(os.environ, {'SECURE_MAIL_ENABLED':'true','SECUREMAIL_MESSAGES_ENABLED':'true','SECURE_MAIL_TRANSPORT':'api'})
    def test_old_flags_cannot_send_external_notifications(self):
        self.assertFalse(booking_chat.enabled())
        db=MagicMock()
        self.assertEqual(booking_chat.summary(db, {}), {})
        self.assertFalse(booking_chat.dispatch('unused', 'unused'))
        db.execute.assert_not_called()
        with self.assertRaises(RuntimeError): booking_chat.create_thread('unused', {})
        with self.assertRaises(RuntimeError): booking_chat.signed_request({})
        with self.assertRaises(RuntimeError): securemail_api.request('/messages', {})

    @patch.dict(os.environ, {'SECUREMAIL_MESSAGES_ENABLED':'true'})
    def test_transactional_mail_uses_existing_smtp_only(self):
        message=EmailMessage();message['Subject']='Synthetic test';message.set_content('Test')
        with patch('booking_mail._deliver') as smtp, patch('securemail_api.send_message') as secure, patch('audit.log'):
            booking_mail.send_message(message, 'test@example.test')
        smtp.assert_called_once_with(message, 'test@example.test')
        secure.assert_not_called()
