import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPResponse
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

from wallet import Wallet, WalletHandler


class QuietWalletHandler(WalletHandler):
    def log_message(self, format, *args):
        pass


class WalletAPITests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database = Path(directory) / "test.sqlite3"
        self.server = SimpleNamespace(wallet=Wallet(self.database))
        self.source = self.create_account()
        self.destination = self.create_account()
        status, payload = self.request(
            "POST", f"/accounts/{self.source}/deposits", {"amount_paise": 100}
        )
        self.assertEqual((status, payload["balance_paise"]), (200, 100))

    def request(self, method, path, data=None):
        # Feed raw HTTP through the standard library handler without a listening socket.
        request_line = f"{method} {path} HTTP/1.0\r\n".encode()
        body = json.dumps(data).encode() if data is not None else b""
        headers = b""
        if body:
            headers = f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n".encode()
        output = BytesIO()
        client = Mock()
        client.makefile.return_value = BytesIO(request_line + headers + b"\r\n" + body)
        client.sendall.side_effect = output.write
        QuietWalletHandler(client, ("127.0.0.1", 0), self.server)
        output.seek(0)
        with HTTPResponse(SimpleNamespace(makefile=lambda *_: output)) as response:
            response.begin()
            body = response.read()
            if response.headers.get_content_type() == "text/html":
                return response.status, body.decode("utf-8")
            return response.status, json.loads(body)

    def create_account(self):
        status, payload = self.request("POST", "/accounts")
        self.assertEqual((status, payload["balance_paise"]), (201, 0))
        return payload["account_id"]

    def balance(self, account):
        status, payload = self.request("GET", f"/accounts/{account}")
        self.assertEqual(status, 200)
        return payload["balance_paise"]

    def transfer(self, amount, destination=None):
        return self.request("POST", "/transfers", {
            "from_account_id": self.source,
            "to_account_id": self.destination if destination is None else destination,
            "amount_paise": amount,
        })

    def test_preview_serves_wallet_forms(self):
        for path in ("/", "/accounts"):
            with self.subTest(path=path):
                status, page = self.request("GET", path)
                self.assertEqual(status, 200)
                for action in ("create", "balance", "deposit", "transfer"):
                    self.assertIn(f'data-action="{action}"', page)

    def test_transfer_moves_paise(self):
        self.assertEqual(self.transfer(40), (200, {
            "from_balance_paise": 60, "to_balance_paise": 40,
        }))
        self.assertEqual((self.balance(self.source), self.balance(self.destination)), (60, 40))

    def test_transfer_refused_when_funds_are_insufficient(self):
        self.assertEqual(self.transfer(101), (409, {"error": "insufficient_funds"}))
        self.assertEqual((self.balance(self.source), self.balance(self.destination)), (100, 0))

    def test_missing_destination_rolls_back_debit(self):
        self.assertEqual(self.transfer(25, "0" * 32), (404, {"error": "account_not_found"}))
        self.assertEqual(self.balance(self.source), 100)

    def test_concurrent_transfers_conserve_money(self):
        barrier = Barrier(4)

        def send():
            barrier.wait(timeout=5)
            return self.transfer(30)[0]

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(lambda _: send(), range(4)))
        self.assertCountEqual(statuses, [200, 200, 200, 409])
        self.assertEqual((self.balance(self.source), self.balance(self.destination)), (10, 90))

    def test_balances_survive_reopening_database(self):
        self.assertEqual(self.transfer(40)[0], 200)
        self.server = SimpleNamespace(wallet=Wallet(self.database))
        self.assertEqual((self.balance(self.source), self.balance(self.destination)), (60, 40))
