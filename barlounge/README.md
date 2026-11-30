# Velvet Lounge & Bar, Karen

Hotel, lounge and grill. **Frontend:** plain HTML + CSS, no JavaScript at all (`frontend/`). **Backend:** Python only, Flask + SQLite (`backend/`).

## Run it
```bash
cd backend
pip install -r requirements.txt
python run.py                    # http://localhost:8000
python manage.py demo-staff      # optional: one test account per role (passwords saved to instance/demo_credentials.txt)
python -m pytest -q              # 12 tests: role isolation, CSRF, lockout, stock, deposits, payments
```
The first start prints the administrator password once. Set `ADMIN_EMAIL` in `backend/.env` first (copy `.env.example`).

## Who can open what
Every panel is locked to exactly one role, so an administrator gets a 403 on `/manager`, and a manager gets a 403 on `/admin`. Blocked attempts are written to the security log.

| Role | Path | Does |
|---|---|---|
| Administrator | /admin | staff accounts, roles, password resets, security log |
| Manager | /manager | takings, reports, menu & prices, rooms/tables, bookings, refunds, feedback, settings |
| Reception | /reception | arrivals, check-in/out, bookings for phone guests, phone/WhatsApp orders, pickups |
| Waiter | /waiter | floor map, open tables, add items, serve, request bill |
| Bartender / Kitchen | /bar, /kitchen | their own queue only; mark sold out |
| Cashier | /cashier | settle bills (cash, M-Pesa prompt or code, card POS, Airtel, bank), deposit credit, receipts, shift report |
| Storekeeper | /stock | levels, receive, issue/write-off, closing count, expiry, suppliers, ledger |
| Delivery rider | /delivery | claim ready orders, deliver, collect cash |
| Guest | /account | orders, bookings, receipts |

## Security
scrypt password hashing; Google sign-in (server-side OAuth); account lockout after 5 failures; rate limits on login, orders, bookings; CSRF token on every POST; role read from the database on each request; session fixation protection and idle timeouts (staff 30 min); parameterised SQL only; CSP with `script-src 'none'`, HSTS, nosniff, frame denial; same-site redirects only; payment callbacks authenticated by secret path / HMAC signature; amounts re-checked server side; audit log.

## Money
- **M-Pesa**: Daraja STK push + callback + status query (`MPESA_MODE=sandbox|live`).
- **Visa / Mastercard**: Paystack hosted checkout, card data never reaches this server (`CARD_MODE=live`).
- Cash, card POS, Airtel Money, bank transfer: recorded by cashier/reception with a unique reference.
- In `simulate` mode (the default) no real money moves; a test panel completes payments.

## Going live checklist
1. HTTPS domain, set `BASE_URL`, `TRUST_PROXY=1` behind nginx, run with `gunicorn -w 3 'run:app'`.
2. Google OAuth client: redirect URI `BASE_URL/login/google/callback`.
3. Daraja go-live (shortcode, passkey, callback URL); Paystack account with KES enabled.
4. **KRA eTIMS**: receipts here are not tax invoices. Integrate your eTIMS-compliant invoicing (field `orders.etims_ref` is ready).
5. Delete demo accounts; back up `backend/instance/velvet.db`.
6. Replace the supplied photos with higher-resolution ones (see below).
