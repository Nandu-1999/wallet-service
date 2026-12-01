# Wallet API

Run with Python 3.11 or later and no third-party packages.

```sh
python wallet.py
```

The API listens on `http://127.0.0.1:8000` and stores accounts in `wallet.sqlite3`. Use `--port` or `--db` to override those defaults. Run the tests with `python -m unittest -v`.

Open [the local wallet page](http://127.0.0.1:8000/) to try the four operations from your browser.

| Method and path | JSON request body | Success response |
| --- | --- | --- |
| `POST /accounts` | None | `201` with `account_id` and `balance_paise` |
| `GET /accounts/{id}` | None | `200` with `account_id` and `balance_paise` |
| `POST /accounts/{id}/deposits` | `{"amount_paise": 100}` | `200` with `account_id` and `balance_paise` |
| `POST /transfers` | `{"from_account_id": "<source id>", "to_account_id": "<destination id>", "amount_paise": 40}` | `200` with `from_balance_paise` and `to_balance_paise` |

Use IDs returned by account creation and send JSON bodies with `Content-Type: application/json`. Amounts are positive integers in paise. Errors use an `error` field. A transfer with insufficient funds returns `409` and `{"error":"insufficient_funds"}`. An unknown account returns `404` when its balance is needed, and a transfer to the same account returns `400`.

Each transfer debits and credits within one SQLite transaction. The debit checks available funds in the update itself. If either write fails, SQLite rolls the transfer back. The tests exercise the HTTP handler and cover successful and refused transfers, rollback after a missing destination, concurrent transfers, and persistence after reopening the database.

## What I’d change next

I’d add idempotency keys to deposits and transfers so callers can retry after a lost response without moving money twice. I’d store the request fingerprint and response in the same SQLite transaction as the balance updates.
