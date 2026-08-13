from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import initialize
from .parsers.common import StatementParseError
from .schemas import (
    AccountCreate,
    AccountUpdate,
    ManualTransactionCreate,
    ManualTransactionUpdate,
    RetirementParameters,
    ScenarioCreate,
    SimpleFinLinkRequest,
    SimpleFinSetup,
    SnapshotCreate,
)
from .services.bank_connections import (
    disconnect_simplefin,
    discover_simplefin_accounts,
    link_simplefin_accounts,
    list_transactions,
    setup_simplefin,
    simplefin_status,
    sync_simplefin,
    update_transaction_group,
)
from .services.portfolio import (
    add_manual_snapshot,
    benchmark_history,
    create_account,
    create_account_with_statement,
    dashboard,
    delete_account,
    history,
    import_statement,
    list_accounts,
    list_holdings,
    list_imports,
    list_scenarios,
    rebuild_account_history,
    refresh_prices,
    save_scenario,
    update_account,
)
from .services.retirement import project_retirement
from .services.transactions import (
    create_manual_transaction,
    delete_manual_transaction,
    update_manual_transaction,
)


async def _daily_refresh_loop() -> None:
    while True:
        now = datetime.now().astimezone()
        target = now.replace(
            hour=settings.daily_price_refresh_hour,
            minute=0,
            second=0,
            microsecond=0,
        )
        if target <= now:
            target += timedelta(days=1)
        await asyncio.sleep((target - now).total_seconds())
        with suppress(Exception):
            await refresh_prices()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    initialize()
    task = (
        asyncio.create_task(_daily_refresh_loop())
        if settings.daily_price_refresh
        else None
    )
    yield
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def frontend_cache_headers(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/assets/"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif request.method == "GET" and not path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "app": settings.app_name, "version": "0.1.0"}


@app.get("/api/dashboard")
def get_dashboard() -> dict:
    return dashboard()


@app.get("/api/accounts")
def get_accounts() -> list[dict]:
    return list_accounts()


@app.post("/api/accounts", status_code=201)
def post_account(payload: AccountCreate) -> dict:
    return create_account(payload)


@app.put("/api/accounts/{account_id}")
def put_account(account_id: str, payload: AccountUpdate) -> dict:
    try:
        return update_account(account_id, payload)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.delete("/api/accounts/{account_id}")
def remove_account(account_id: str) -> dict:
    try:
        return delete_account(account_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.post("/api/accounts/{account_id}/snapshots", status_code=201)
def post_snapshot(account_id: str, payload: SnapshotCreate) -> dict:
    try:
        return add_manual_snapshot(account_id, payload)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/history")
def get_history(account_id: str | None = None) -> dict:
    try:
        return history(account_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/api/investments/history")
def get_investment_history(account_id: str | None = None) -> dict:
    try:
        return history(account_id, investment_only=True)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/api/benchmarks/spy")
async def get_spy_benchmark(start_date: str, end_date: str) -> dict:
    try:
        return await benchmark_history(start_date, end_date)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        raise HTTPException(
            status_code=502, detail=f"Yahoo benchmark request failed: {error}"
        ) from error


@app.get("/api/holdings")
def get_holdings(account_id: str | None = None) -> list[dict]:
    return list_holdings(account_id)


@app.get("/api/imports")
def get_imports() -> list[dict]:
    return list_imports()


@app.post("/api/imports", status_code=201)
async def post_import(
    account_id: str = Form(...),
    provider: str = Form(...),
    statement_date: str | None = Form(None),
    statement: UploadFile = File(...),
) -> dict:
    provider = provider.strip().lower()
    if provider not in {"robinhood", "fidelity", "schwab"}:
        raise HTTPException(status_code=400, detail="Unsupported brokerage provider.")
    if provider == "robinhood" and not (statement.filename or "").lower().endswith(
        ".pdf"
    ):
        raise HTTPException(status_code=400, detail="Robinhood imports require a PDF.")
    if provider in {"fidelity", "schwab"} and not (
        statement.filename or ""
    ).lower().endswith((".csv", ".txt")):
        raise HTTPException(
            status_code=400, detail="Fidelity and Schwab imports require CSV files."
        )
    try:
        result = import_statement(
            account_id,
            provider,
            statement.filename or "statement",
            await statement.read(),
            statement_date,
        )
        try:
            result["history_backfill"] = await rebuild_account_history(
                account_id, result["id"]
            )
        except Exception as error:
            result["history_backfill"] = {
                "status": "partial",
                "point_count": 0,
                "errors": [{"symbol": "history", "reason": str(error)}],
            }
        return result
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (StatementParseError, UnicodeDecodeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/accounts/from-statement", status_code=201)
async def post_account_from_statement(
    name: str = Form(...),
    institution: str = Form(""),
    account_type: str = Form(...),
    tax_treatment: str = Form("taxable"),
    provider: str = Form(...),
    statement_date: str | None = Form(None),
    statement: UploadFile = File(...),
) -> dict:
    provider = provider.strip().lower()
    filename = statement.filename or "statement"
    if provider not in {"robinhood", "fidelity", "schwab"}:
        raise HTTPException(status_code=400, detail="Unsupported brokerage provider.")
    if provider == "robinhood" and not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Robinhood imports require a PDF.")
    if provider in {"fidelity", "schwab"} and not filename.lower().endswith(
        (".csv", ".txt")
    ):
        raise HTTPException(
            status_code=400, detail="Fidelity and Schwab imports require CSV files."
        )
    try:
        payload = AccountCreate(
            name=name,
            institution=institution,
            account_type=account_type,
            account_kind="asset",
            tax_treatment=tax_treatment,
            currency="USD",
        )
        result = create_account_with_statement(
            payload,
            provider,
            filename,
            await statement.read(),
            statement_date,
        )
        try:
            result["import"]["history_backfill"] = await rebuild_account_history(
                result["account"]["id"], result["import"]["id"]
            )
        except Exception as error:
            result["import"]["history_backfill"] = {
                "status": "partial",
                "point_count": 0,
                "errors": [{"symbol": "history", "reason": str(error)}],
            }
        return result
    except (StatementParseError, UnicodeDecodeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/prices/refresh")
async def post_price_refresh() -> dict:
    return await refresh_prices()


@app.post("/api/planning/project")
def post_projection(parameters: RetirementParameters) -> dict:
    return project_retirement(parameters)


@app.get("/api/planning/scenarios")
def get_scenarios() -> list[dict]:
    return list_scenarios()


@app.post("/api/planning/scenarios", status_code=201)
def post_scenario(payload: ScenarioCreate) -> dict:
    return save_scenario(payload.name, payload.parameters.model_dump())


@app.get("/api/connections/simplefin/status")
def get_simplefin_status() -> dict:
    return simplefin_status()


@app.post("/api/connections/simplefin/setup")
async def post_simplefin_setup(payload: SimpleFinSetup) -> dict:
    try:
        return await setup_simplefin(payload.setup_token)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/api/connections/simplefin/accounts")
async def get_simplefin_accounts() -> list[dict]:
    try:
        return await discover_simplefin_accounts()
    except ValueError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.post("/api/connections/simplefin/link", status_code=201)
async def post_simplefin_link(payload: SimpleFinLinkRequest) -> dict:
    try:
        return await link_simplefin_accounts(payload.accounts)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/connections/simplefin/sync")
async def post_simplefin_sync(days: int = 90) -> dict:
    try:
        return await sync_simplefin(days=days)
    except ValueError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@app.post("/api/connections/simplefin/disconnect")
def post_simplefin_disconnect() -> dict:
    return disconnect_simplefin()


@app.get("/api/transactions")
def get_transactions(limit: int = 250) -> list[dict]:
    return list_transactions(limit)


@app.post("/api/transactions", status_code=201)
def post_transaction(payload: ManualTransactionCreate) -> dict:
    try:
        return create_manual_transaction(payload)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.patch("/api/transactions/{transaction_id}")
def patch_transaction(transaction_id: str, payload: ManualTransactionUpdate) -> dict:
    try:
        return update_manual_transaction(transaction_id, payload)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.delete("/api/transactions/{transaction_id}")
def remove_transaction(transaction_id: str) -> dict:
    try:
        return delete_manual_transaction(transaction_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.patch("/api/transactions/{transaction_id}/group")
def patch_transaction_group(transaction_id: str, group: str) -> dict:
    try:
        return update_transaction_group(transaction_id, group)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
if STATIC_DIR.exists():
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        candidate = STATIC_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")
