# Center-entered exams

Self-pay prices supports Add exam with validated names (up to 80 characters) and up to 20 exam rows. MRI, CT, Ultrasound and X-ray remain available. Every row has without contrast, with contrast, same price with/without contrast, and contrast-not-specified inputs. Unused cells may remain blank.

Adding a row is immediate in the form. Enter its prices and use the existing confirmation checkbox and Submit prices for review to save it. Pending and approved exam names are included when reloading the table. Prices do not appear publicly before administrator approval. Approval preserves each submitted contrast and publishes custom exam offers, with non-MRI/CT text in Other imaging. The backend accepts up to 80 price cells per submission, rejects duplicate exam/protocol pairs, and retains existing price bounds and center authorization.

Deploy backend main and restart myselfpay-backend.service, then deploy frontend main. No migration or CSV import is needed because exam names are already stored as text. Validation: 71 backend tests including custom exam review/publication/reload and ultrasound protocol preservation; 196 frontend tests, production build and a browser test for adding an exam, all four price cells, explicit confirmation and submission.
