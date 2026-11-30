# Secure Mail removed

This supersedes the previous Secure Mail setup guides. Both booking handoff transports and the transactional email adapter are retired. Legacy SECURE_MAIL_ENABLED and SECUREMAIL_MESSAGES_ENABLED values cannot enable them. The old API adapter rejects calls without opening a connection. Historical requests and queue records are preserved, not replayed.

Existing direct SMTP OTP login and configured transactional email continue. New bookings use the existing direct SMTP delivery path when booking email is enabled. No new mail credentials or migration is needed.

Pull main and restart myselfpay-backend.service. Restart any existing supervised process_booking_chats worker so its old Python process cannot continue external handoffs. That command now exits without sending. Disable the old worker in its supervisor to avoid restart loops. Existing messages already accepted by the independent Secure Mail service are outside MySelfPay's control and are not recalled by this update.
