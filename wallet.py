import argparse
import json
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4


MAX_BALANCE = 2**63 - 1
ACCOUNT_ID = re.compile(r"[0-9a-f]{32}")
ACCOUNT_ROUTE = re.compile(r"/accounts/([0-9a-f]{32})(/deposits)?")


class WalletError(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


class Wallet:
    def __init__(self, database):
        self.database = database
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY NOT NULL,
                    balance_paise INTEGER NOT NULL DEFAULT 0
                        CHECK (typeof(balance_paise) = 'integer' AND balance_paise >= 0)
                )
            """)

    def connect(self):
        return sqlite3.connect(self.database, timeout=5, isolation_level="IMMEDIATE")

    def create_account(self):
        account_id = uuid4().hex
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO accounts (id) VALUES (?)", (account_id,))
        return {"account_id": account_id, "balance_paise": 0}

    def balance(self, account_id):
        with closing(self.connect()) as db:
            return {
                "account_id": account_id,
                "balance_paise": self.read_balance(db, account_id),
            }

    @staticmethod
    def read_balance(db, account_id):
        row = db.execute(
            "SELECT balance_paise FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row is None:
            raise WalletError(404, "account_not_found")
        return row[0]

    def credit(self, db, account_id, amount):
        updated = db.execute(
            """UPDATE accounts SET balance_paise = balance_paise + ?
               WHERE id = ? AND balance_paise <= ?""",
            (amount, account_id, MAX_BALANCE - amount),
        )
        balance = self.read_balance(db, account_id)
        if updated.rowcount == 0:
            raise WalletError(409, "balance_limit_exceeded")
        return balance

    def deposit(self, account_id, amount):
        with closing(self.connect()) as db, db:
            balance = self.credit(db, account_id, amount)
        return {"account_id": account_id, "balance_paise": balance}

    def transfer(self, source, destination, amount):
        with closing(self.connect()) as db, db:
            # The first write acquires SQLite's write lock. Both writes commit together.
            debited = db.execute(
                """UPDATE accounts SET balance_paise = balance_paise - ?
                   WHERE id = ? AND balance_paise >= ?""",
                (amount, source, amount),
            )
            source_balance = self.read_balance(db, source)
            if debited.rowcount == 0:
                raise WalletError(409, "insufficient_funds")
            destination_balance = self.credit(db, destination, amount)
        return {
            "from_balance_paise": source_balance,
            "to_balance_paise": destination_balance,
        }


class WalletHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in {"/", "/accounts"}:
            page = Path(__file__).with_name("index.html").read_bytes()
            self.send_body(200, "text/html; charset=utf-8", page)
            return
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def handle_request(self):
        try:
            status, payload = self.route()
        except WalletError as error:
            status, payload = error.status, {"error": error.code}
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_BUSY:
                raise
            status, payload = 503, {"error": "database_busy"}
        self.send_body(status, "application/json", json.dumps(payload).encode("utf-8"))

    def send_body(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def route(self):
        wallet = self.server.wallet
        account = ACCOUNT_ROUTE.fullmatch(self.path)
        if self.command == "GET" and account and account[2] is None:
            return 200, wallet.balance(account[1])
        if self.command == "POST":
            if self.path == "/accounts":
                return 201, wallet.create_account()
            if account and account[2]:
                return 200, wallet.deposit(account[1], self.read_amount()[1])
            if self.path == "/transfers":
                data, amount = self.read_amount()
                source = data.get("from_account_id")
                destination = data.get("to_account_id")
                if not all(
                    isinstance(value, str) and ACCOUNT_ID.fullmatch(value)
                    for value in (source, destination)
                ):
                    raise WalletError(400, "invalid_account_id")
                if source == destination:
                    raise WalletError(400, "same_account")
                return 200, wallet.transfer(source, destination, amount)
        raise WalletError(404, "route_not_found")

    def read_amount(self):
        if self.headers.get_content_type() != "application/json":
            raise WalletError(415, "expected_json")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                raise ValueError
            if length > 4096:
                raise WalletError(413, "body_too_large")
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, RecursionError):
            raise WalletError(400, "invalid_json") from None
        amount = data.get("amount_paise") if isinstance(data, dict) else None
        if type(amount) is not int or not 0 < amount <= MAX_BALANCE:
            raise WalletError(400, "invalid_amount")
        return data, amount


class WalletServer(ThreadingHTTPServer):
    def __init__(self, address, database):
        self.wallet = Wallet(database)
        super().__init__(address, WalletHandler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


def main():
    parser = argparse.ArgumentParser(description="Run the wallet API")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="wallet.sqlite3")
    args = parser.parse_args()
    with WalletServer(("127.0.0.1", args.port), args.db) as server:
        print(f"Wallet API listening on http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
