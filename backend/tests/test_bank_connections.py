import base64
import json
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backend.app.config import settings
from backend.app.db import initialize
from backend.app.schemas import SimpleFinLinkAccount
from backend.app.services import bank_connections
from backend.app.services.bank_connections import (
    _decode_setup_token,
    _parse_access_url,
    link_simplefin_accounts,
    list_transactions,
    setup_simplefin,
    simplefin_status,
    sync_simplefin,
    update_transaction_group,
)
from backend.app.services.portfolio import list_accounts


@pytest.fixture(autouse=True)
def isolated_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "database_path", tmp_path / "test.sqlite3")
    monkeypatch.setattr(settings, "upload_dir", tmp_path / "uploads")
    settings.upload_dir.mkdir()
    initialize()


def test_decodes_setup_token_and_parses_access_url():
    assert _decode_setup_token("aHR0cHM6Ly9icmlkZ2UuZXhhbXBsZS9jbGFpbQ==") == (
        "https://bridge.example/claim"
    )
    assert _parse_access_url("https://user:p%40ss@bridge.example/simplefin") == (
        "https://bridge.example/simplefin",
        "user",
        "p@ss",
    )


def test_rejects_a_setup_token_that_is_not_a_claim_url():
    with pytest.raises(ValueError, match="claim URL"):
        _decode_setup_token("bm90IGEgdXJs")


@pytest.mark.asyncio
async def test_claims_simplefin_token_and_discovers_accounts_directly():
    balance_time = int(datetime(2026, 8, 4, tzinfo=UTC).timestamp())

    class SimpleFinHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/claim"
            access_url = (
                f"http://test-user:test-pass@127.0.0.1:{self.server.server_port}"
                "/simplefin"
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(access_url.encode())

        def do_GET(self):
            assert self.path == "/simplefin/accounts?balances-only=1"
            expected = base64.b64encode(b"test-user:test-pass").decode()
            assert self.headers["Authorization"] == f"Basic {expected}"
            body = json.dumps(
                {
                    "accounts": [
                        {
                            "id": "remote-1",
                            "name": "Everyday account",
                            "balance": "42.50",
                            "balance-date": balance_time,
                            "currency": "USD",
                            "org": {
                                "name": "Test Bank",
                                "domain": "test.invalid",
                            },
                        }
                    ],
                    "errors": [],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SimpleFinHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        claim_url = f"http://127.0.0.1:{server.server_port}/claim"
        token = base64.urlsafe_b64encode(claim_url.encode()).decode()
        result = await setup_simplefin(token)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert result["status"]["configured"] is True
    assert result["accounts"] == [
        {
            "external_id": "remote-1",
            "name": "Everyday account",
            "institution": "Test Bank",
            "organization_domain": "test.invalid",
            "currency": "USD",
            "balance": 42.5,
            "balance_date": "2026-08-04",
        }
    ]


@pytest.mark.asyncio
async def test_links_and_syncs_simplefin_accounts(monkeypatch: pytest.MonkeyPatch):
    balance_time = int(datetime(2026, 8, 4, tzinfo=UTC).timestamp())

    class FakeSimpleFin:
        async def discover_accounts(self):
            return [
                {
                    "external_id": "checking-1",
                    "name": "Daily checking",
                    "institution": "Example Credit Union",
                    "organization_domain": "example.test",
                    "currency": "USD",
                    "balance": 1250.5,
                    "balance_date": "2026-08-04",
                },
                {
                    "external_id": "card-1",
                    "name": "Rewards card",
                    "institution": "Example Bank",
                    "organization_domain": "example.test",
                    "currency": "USD",
                    "balance": -420.1,
                    "balance_date": "2026-08-04",
                },
            ]

        async def sync_accounts(self, external_ids, start_date):
            assert set(external_ids) == {"checking-1", "card-1"}
            return {
                "accounts": [
                    {
                        "id": "checking-1",
                        "balance": "1250.50",
                        "balance-date": balance_time,
                        "transactions": [
                            {
                                "id": "transaction-1",
                                "posted": balance_time,
                                "amount": "-12.34",
                                "payee": "Neighborhood market",
                                "description": "Groceries",
                            }
                        ],
                    },
                    {
                        "id": "card-1",
                        "balance": "-420.10",
                        "balance-date": balance_time,
                        "transactions": [],
                    },
                ],
                "errors": [],
            }

    monkeypatch.setattr(bank_connections, "_simplefin_provider", FakeSimpleFin)
    result = await link_simplefin_accounts(
        [
            SimpleFinLinkAccount(external_id="checking-1", account_type="checking"),
            SimpleFinLinkAccount(external_id="card-1", account_type="credit_card"),
        ]
    )
    assert result == {"accounts_linked": 2}
    accounts = list_accounts()
    assert [account["source"] for account in accounts] == ["simplefin", "simplefin"]
    card = next(
        account for account in accounts if account["account_type"] == "credit_card"
    )
    assert card["account_kind"] == "liability"
    assert card["net_worth_value"] == -420.1

    sync_result = await sync_simplefin()
    assert sync_result["accounts_synced"] == 2
    transactions = list_transactions()
    assert transactions[0]["amount"] == -12.34
    assert transactions[0]["source"] == "simplefin"

    update_transaction_group(transactions[0]["id"], "Groceries")
    await sync_simplefin()
    assert list_transactions()[0]["group"] == "Groceries"


def test_status_does_not_require_an_actual_budget_instance():
    assert simplefin_status() == {
        "provider": "SimpleFIN",
        "configured": False,
        "linked_accounts": 0,
        "message": "Enter a one-time SimpleFIN setup token to connect.",
    }
