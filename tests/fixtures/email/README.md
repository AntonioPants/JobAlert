Synthetic alert e-mails
=======================

These .eml files were written by hand to mirror the structure of LinkedIn and
Indeed job-alert e-mails (job links, title / company / location per card,
noise badges such as "Easy Apply"). They are NOT real e-mails.

If the parser misses jobs in your real alerts: in Gmail open the alert, use
"Download message" (three-dots menu), save the .eml here, remove personal data
(your address, tracking tokens), and add a test case in
tests/test_email_alerts.py.
