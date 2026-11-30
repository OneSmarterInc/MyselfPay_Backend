# Center submission performance

Profile and price review submissions no longer send administrator email notices synchronously. Pending records remain in the admin review queue and audit trail. This also honors removal of unwanted email notifications; direct SMTP OTP login is unchanged.

Legacy center identity queries filter by normalized email in SQL before returning directory rows. Both legacy and owner profiles exclude workbook evidence in SQL, preserving stored evidence. Owner portal token resolution is reused only within the same HTTP request, avoiding a duplicate membership check. Each new request still checks current membership and each domain mutation still validates owner identity and CSRF.

Validation: 78 tests covering center submissions, approval, ownership isolation, owner integration and performance. The synthetic evidence test verifies one owned row is decoded, unrelated rows are excluded, a payload containing 1 MB evidence transfers less than 10 KB, and evidence remains stored. No production latency measurements are implied.

Deploy backend main and restart myselfpay-backend.service. No frontend change, migration, data import or new worker is required.
