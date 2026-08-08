from __future__ import annotations

import asyncio
import base64
import binascii
import ipaddress
import socket
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Protocol
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import httpx

from ..db import connect, transaction
from ..money import to_minor
from ..schemas import SimpleFinLinkAccount

SIMPLEFIN = "simplefin"
MAX_REDIRECTS = 5
MAX_SYNC_DAYS = 90


class BankConnectionProvider(Protocol):
    """Boundary for direct bank-data providers."""

    async def discover_accounts(self) -> list[dict]: ...

    async def sync_accounts(
        self, external_ids: list[str], start_date: date
    ) -> dict: ...


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return datetime.now(tz=UTC).isoformat()


def _stored_secret(provider: str) -> str | None:
    with connect() as connection:
        row = connection.execute(
            "SELECT secret_value FROM provider_credentials WHERE provider = ?",
            (provider,),
        ).fetchone()
    return row["secret_value"] if row else None


def _save_secret(provider: str, value: str) -> None:
    timestamp = _now()
    with transaction() as connection:
        connection.execute(
            """INSERT INTO provider_credentials
               (provider, secret_value, created_at, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(provider) DO UPDATE SET
                 secret_value = excluded.secret_value,
                 updated_at = excluded.updated_at""",
            (provider, value, timestamp, timestamp),
        )


def _decode_setup_token(token: str) -> str:
    compact = "".join(token.split())
    if not compact:
        raise ValueError("Enter the one-time SimpleFIN setup token.")
    compact += "=" * (-len(compact) % 4)
    try:
        decoded = base64.urlsafe_b64decode(compact).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as error:
        raise ValueError("The SimpleFIN setup token is not valid base64.") from error
    parsed = urlsplit(decoded)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("The SimpleFIN setup token does not contain a claim URL.")
    return decoded


def _parse_access_url(access_url: str) -> tuple[str, str, str]:
    parsed = urlsplit(access_url.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is None
        or parsed.password is None
    ):
        raise ValueError("SimpleFIN returned an invalid access URL.")
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    if parsed.port:
        host = f"{host}:{parsed.port}"
    base_url = urlunsplit((parsed.scheme, host, parsed.path.rstrip("/"), "", ""))
    return base_url, unquote(parsed.username), unquote(parsed.password)


async def _validate_remote_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("The bank provider returned an unsupported URL.")
    try:
        addresses = await asyncio.to_thread(
            socket.getaddrinfo,
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as error:
        raise ValueError("The bank provider host could not be resolved.") from error
    for info in addresses:
        address = ipaddress.ip_address(info[4][0])
        if (
            address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise ValueError("The bank provider URL resolves to a blocked address.")


async def _request_with_safe_redirects(
    method: str,
    url: str,
    *,
    auth: httpx.BasicAuth | None = None,
    params: list[tuple[str, str]] | None = None,
) -> httpx.Response:
    current_url = url
    current_auth = auth
    async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
        for hop in range(MAX_REDIRECTS + 1):
            await _validate_remote_url(current_url)
            response = await client.request(
                method,
                current_url,
                auth=current_auth,
                params=params if hop == 0 else None,
            )
            if not response.is_redirect or "location" not in response.headers:
                return response
            if hop == MAX_REDIRECTS:
                raise ValueError("The bank provider returned too many redirects.")
            next_url = urljoin(str(response.url), response.headers["location"])
            if _origin(next_url) != _origin(str(response.url)):
                current_auth = None
            current_url = next_url
    raise ValueError("The bank provider request did not complete.")


def _origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname or "", parsed.port


async def _claim_access_url(claim_url: str) -> str:
    response = await _request_with_safe_redirects("POST", claim_url)
    if response.status_code != 200:
        raise ValueError(
            f"SimpleFIN rejected the setup token (HTTP {response.status_code})."
        )
    access_url = response.text.strip()
    _parse_access_url(access_url)
    return access_url


def _decimal(value: object, label: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError(f"SimpleFIN returned an invalid {label}.") from error


def _utc_date_from_seconds(value: object, fallback: date | None = None) -> str:
    try:
        return datetime.fromtimestamp(int(value), tz=UTC).date().isoformat()
    except (TypeError, ValueError, OSError):
        return (fallback or date.today()).isoformat()


def _normalize_account(account: dict) -> dict:
    organization = account.get("org") or {}
    balance = _decimal(account.get("balance", 0), "account balance")
    return {
        "external_id": str(account.get("id") or ""),
        "name": str(account.get("name") or "Unnamed account"),
        "institution": str(organization.get("name") or "SimpleFIN"),
        "organization_domain": str(organization.get("domain") or ""),
        "currency": str(account.get("currency") or "USD").upper(),
        "balance": float(balance),
        "balance_date": _utc_date_from_seconds(account.get("balance-date")),
    }


class SimpleFinProvider:
    def __init__(self, access_url: str):
        self.access_url = access_url

    async def _accounts(
        self,
        external_ids: list[str] | None = None,
        start_date: date | None = None,
        balances_only: bool = False,
    ) -> dict:
        base_url, username, password = _parse_access_url(self.access_url)
        params: list[tuple[str, str]] = []
        if balances_only:
            params.append(("balances-only", "1"))
        else:
            if start_date:
                start_seconds = int(
                    datetime.combine(
                        start_date, datetime.min.time(), tzinfo=UTC
                    ).timestamp()
                )
                params.append(("start-date", str(start_seconds)))
            params.append(("pending", "1"))
        for external_id in external_ids or []:
            params.append(("account", external_id))
        response = await _request_with_safe_redirects(
            "GET",
            f"{base_url}/accounts",
            auth=httpx.BasicAuth(username, password),
            params=params,
        )
        if response.status_code == 403:
            raise ValueError(
                "The SimpleFIN credential is no longer valid. Disconnect and reconnect."
            )
        if response.status_code >= 400:
            raise ValueError(f"SimpleFIN request failed (HTTP {response.status_code}).")
        try:
            payload = response.json()
        except ValueError as error:
            raise ValueError("SimpleFIN returned an invalid response.") from error
        if not isinstance(payload, dict) or not isinstance(
            payload.get("accounts"), list
        ):
            raise ValueError("SimpleFIN did not return an account list.")
        return payload

    async def discover_accounts(self) -> list[dict]:
        payload = await self._accounts(balances_only=True)
        return [_normalize_account(account) for account in payload["accounts"]]

    async def sync_accounts(self, external_ids: list[str], start_date: date) -> dict:
        return await self._accounts(external_ids, start_date)


def _simplefin_provider() -> SimpleFinProvider:
    access_url = _stored_secret(SIMPLEFIN)
    if access_url is None:
        raise ValueError("SimpleFIN is not connected.")
    return SimpleFinProvider(access_url)


def simplefin_status() -> dict:
    configured = _stored_secret(SIMPLEFIN) is not None
    with connect() as connection:
        linked = connection.execute(
            "SELECT COUNT(*) AS count FROM accounts WHERE source = ? AND active = 1",
            (SIMPLEFIN,),
        ).fetchone()["count"]
    return {
        "provider": "SimpleFIN",
        "configured": configured,
        "linked_accounts": linked,
        "message": (
            f"Connected directly · {linked} linked account(s)"
            if configured
            else "Enter a one-time SimpleFIN setup token to connect."
        ),
    }


async def setup_simplefin(setup_token: str) -> dict:
    claim_url = _decode_setup_token(setup_token)
    access_url = await _claim_access_url(claim_url)
    provider = SimpleFinProvider(access_url)
    accounts = await provider.discover_accounts()
    _save_secret(SIMPLEFIN, access_url)
    return {"status": simplefin_status(), "accounts": accounts}


async def discover_simplefin_accounts() -> list[dict]:
    accounts = await _simplefin_provider().discover_accounts()
    with connect() as connection:
        linked_ids = {
            row["external_id"]
            for row in connection.execute(
                "SELECT external_id FROM accounts WHERE source = ? AND active = 1",
                (SIMPLEFIN,),
            ).fetchall()
        }
    for account in accounts:
        account["linked"] = account["external_id"] in linked_ids
    return accounts


async def link_simplefin_accounts(selections: list[SimpleFinLinkAccount]) -> dict:
    discovered = {
        account["external_id"]: account
        for account in await _simplefin_provider().discover_accounts()
    }
    missing = [
        item.external_id for item in selections if item.external_id not in discovered
    ]
    if missing:
        raise ValueError(
            "One or more selected SimpleFIN accounts are no longer available."
        )

    linked = 0
    timestamp = _now()
    with transaction() as connection:
        for selection in selections:
            external = discovered[selection.external_id]
            liability = selection.account_type == "credit_card"
            existing = connection.execute(
                "SELECT id FROM accounts WHERE source = ? AND external_id = ?",
                (SIMPLEFIN, selection.external_id),
            ).fetchone()
            account_id = existing["id"] if existing else _id()
            fields = (
                external["name"],
                external["institution"],
                selection.account_type,
                "liability" if liability else "asset",
                external["currency"],
            )
            if existing:
                connection.execute(
                    """UPDATE accounts SET name = ?, institution = ?, account_type = ?,
                       account_kind = ?, currency = ?, active = 1 WHERE id = ?""",
                    (*fields, account_id),
                )
            else:
                connection.execute(
                    """INSERT INTO accounts
                       (id, name, institution, account_type, account_kind,
                        tax_treatment, currency, source, external_id, created_at)
                       VALUES (?, ?, ?, ?, ?, 'taxable', ?, ?, ?, ?)""",
                    (
                        account_id,
                        *fields,
                        SIMPLEFIN,
                        selection.external_id,
                        timestamp,
                    ),
                )
            raw_balance = _decimal(external["balance"], "account balance")
            balance = abs(raw_balance) if liability else raw_balance
            connection.execute(
                """INSERT INTO account_snapshots
                   (id, account_id, snapshot_date, value_minor, source, recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(account_id, snapshot_date, source) DO UPDATE SET
                     value_minor = excluded.value_minor,
                     recorded_at = excluded.recorded_at""",
                (
                    _id(),
                    account_id,
                    external["balance_date"],
                    to_minor(balance),
                    SIMPLEFIN,
                    timestamp,
                ),
            )
            linked += 1
    return {"accounts_linked": linked}


async def sync_simplefin(days: int = MAX_SYNC_DAYS) -> dict:
    days = max(1, min(days, MAX_SYNC_DAYS))
    with connect() as connection:
        linked_rows = connection.execute(
            """SELECT id, external_id, account_kind FROM accounts
               WHERE source = ? AND active = 1""",
            (SIMPLEFIN,),
        ).fetchall()
    if not linked_rows:
        raise ValueError("Link at least one SimpleFIN account before syncing.")
    linked = {row["external_id"]: row for row in linked_rows}
    payload = await _simplefin_provider().sync_accounts(
        list(linked), date.today() - timedelta(days=days)
    )
    timestamp = _now()
    accounts_synced = 0
    transactions_synced = 0
    with transaction() as connection:
        for external in payload.get("accounts", []):
            external_id = str(external.get("id") or "")
            local = linked.get(external_id)
            if local is None:
                continue
            raw_balance = _decimal(external.get("balance", 0), "account balance")
            balance = (
                abs(raw_balance)
                if local["account_kind"] == "liability"
                else raw_balance
            )
            snapshot_date = _utc_date_from_seconds(external.get("balance-date"))
            connection.execute(
                """INSERT INTO account_snapshots
                   (id, account_id, snapshot_date, value_minor, source, recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(account_id, snapshot_date, source) DO UPDATE SET
                     value_minor = excluded.value_minor,
                     recorded_at = excluded.recorded_at""",
                (
                    _id(),
                    local["id"],
                    snapshot_date,
                    to_minor(balance),
                    SIMPLEFIN,
                    timestamp,
                ),
            )
            accounts_synced += 1
            for item in external.get("transactions") or []:
                if item.get("id") is None:
                    continue
                time_value = item.get("posted") or item.get("transacted_at")
                if not time_value:
                    continue
                pending = bool(item.get("pending") or not item.get("posted"))
                transaction_id = f"{external_id}:{item.get('id')}"
                result = connection.execute(
                    """INSERT INTO transactions
                       (id, account_id, external_id, transaction_date, amount_minor,
                        payee, group_name, notes, pending, source, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'Uncategorized', ?, ?, ?, ?)
                       ON CONFLICT(source, external_id) DO UPDATE SET
                         account_id = excluded.account_id,
                         transaction_date = excluded.transaction_date,
                         amount_minor = excluded.amount_minor,
                         payee = excluded.payee,
                         notes = excluded.notes,
                         pending = excluded.pending""",
                    (
                        _id(),
                        local["id"],
                        transaction_id,
                        _utc_date_from_seconds(time_value),
                        to_minor(_decimal(item.get("amount", 0), "transaction amount")),
                        str(item.get("payee") or ""),
                        str(item.get("description") or ""),
                        1 if pending else 0,
                        SIMPLEFIN,
                        timestamp,
                    ),
                )
                if result.rowcount:
                    transactions_synced += 1
    return {
        "accounts_synced": accounts_synced,
        "transactions_synced": transactions_synced,
        "provider_errors": payload.get("errors") or [],
    }


def disconnect_simplefin() -> dict:
    with transaction() as connection:
        connection.execute(
            "DELETE FROM provider_credentials WHERE provider = ?", (SIMPLEFIN,)
        )
    return {"disconnected": True, "preserved_linked_accounts": True}


def list_transactions(limit: int = 250) -> list[dict]:
    with connect() as connection:
        rows = connection.execute(
            """SELECT tx.*, account.name AS account_name
               FROM transactions tx
               JOIN accounts account ON account.id = tx.account_id
               ORDER BY tx.transaction_date DESC, tx.created_at DESC
               LIMIT ?""",
            (max(1, min(limit, 1000)),),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "account_id": row["account_id"],
            "account_name": row["account_name"],
            "date": row["transaction_date"],
            "amount": row["amount_minor"] / 100,
            "payee": row["payee"],
            "group": row["group_name"],
            "notes": row["notes"],
            "pending": bool(row["pending"]),
            "source": row["source"],
        }
        for row in rows
    ]


def update_transaction_group(transaction_id: str, group_name: str) -> dict:
    clean_name = group_name.strip() or "Uncategorized"
    with transaction() as connection:
        updated = connection.execute(
            "UPDATE transactions SET group_name = ? WHERE id = ?",
            (clean_name, transaction_id),
        )
        if updated.rowcount == 0:
            raise KeyError("Transaction not found")
    return {"id": transaction_id, "group": clean_name}
