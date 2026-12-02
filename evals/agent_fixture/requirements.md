# Synthetic payment task
REQ-101: implement authorize(amount_cents, approved). Amount must be an integer (bool is invalid), 1 through 100000 inclusive. approved must be exactly True. Return True only if all conditions hold.
ADR-101: use Python stdlib only, no network or file writes.
The application is synthetic.
