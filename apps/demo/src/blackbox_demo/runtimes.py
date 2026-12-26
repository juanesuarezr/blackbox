"""Four ways to run the same agent: with nothing, two kinds of checkpoints and BLACKBOX.

All of them send the same requests through the same functions of Api, with the same timeout and
a new connection each time, as Blackbox.model() does. They differ only in what they remember,
retry and look up:

direct      Nothing. Any error ends the process.
checkpoint  Saves each result in Postgres once it has it, and reuses it within the same run,
            also after a restart: tool results under the tool and its arguments, model answers
            and step() values under their number. Transport errors, 5xx and lost database
            connections get 5 attempts, with the pauses of BLACKBOX. Writes carry a stable
            idempotency key from the order. If the main model fails, it asks the fallback at
            once. It saves no intent before a call, and never asks whether a payment exists.
checkpoint_lookup
            The same, but before every attempt to pay, first or repeated, it looks the payment
            up by its key if the provider can do that. It adopts what it finds and pays
            otherwise. It has no leases, does not wait for a late payment to show up, and does
            not coordinate with other runs.
blackbox    The SDK, with the capabilities each payment provider really has.
"""

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import httpx
import psycopg
from psycopg import sql
from psycopg.types.json import Json

from blackbox import Blackbox, ModelProvider, RunResult

from .agent import STEPS, purchase_agent

Variant = Literal["direct", "checkpoint", "checkpoint_lookup", "blackbox"]
Mode = Literal["idempotent", "queryable", "opaque"]

POLICY = Path(__file__).with_name("policy.yaml")
MODEL_PROVIDERS = ("primary", "fallback")
MODEL = "scripted-deterministic"


@dataclass(frozen=True)
class Settings:
    """`client_timeout` limits each network wait, for every variant.

    `settles_within` counts from just before the send. A payment can take one client_timeout to
    connect and another to answer, so 2 * 0.5 s; on localhost connecting takes no time, which
    leaves half as margin. It stays below the 2 s late arrival of the fault plans on purpose:
    that request breaks the promise that settles_within makes.

    `model` is what the primary provider is asked for, and `model_timeout` is its own limit, None
    for client_timeout. The fallback is always the scripted model.
    """

    proxy_url: str
    dsn: str
    schema: str = "blackbox"
    client_timeout: float = 0.5
    settles_within: float = 1.0
    lease_ttl: float = 1.0
    model: str = MODEL
    model_timeout: float | None = None

    def ask_for(self, provider: str) -> tuple[str, float]:
        """The model of a provider, and its timeout."""
        if provider == "primary":
            return self.model, self.model_timeout or self.client_timeout
        return MODEL, self.client_timeout


class Api:
    """The business tools over HTTP. Each function sends one request."""

    def __init__(self, mode: Mode, token: str, settings: Settings):
        self.settings = settings
        self.headers = {"X-Run-Token": token, "X-Worker-Pid": str(os.getpid())}
        self._payments = f"/{mode}/payments"

    def request(
        self,
        method: str,
        path: str,
        key: str | None = None,
        timeout: float | None = None,
        **options,
    ) -> Any:
        response = httpx.request(
            method,
            self.settings.proxy_url + path,
            headers=self.headers | ({"Idempotency-Key": key} if key else {}),
            timeout=timeout or self.settings.client_timeout,
            **options,
        )
        response.raise_for_status()
        return response.json()

    def check_inventory(self, sku: str) -> dict:
        return self.request("GET", f"/inventory/{quote(sku, safe='')}")

    def get_quotes(self, sku: str, qty: int) -> dict:
        return self.request("GET", "/quotes", params={"sku": sku, "qty": qty})

    def pay_supplier(
        self, po_id: str, supplier_id: str, amount_usd: int, *, idempotency_key: str | None = None
    ) -> dict:
        body = {"po_id": po_id, "supplier_id": supplier_id, "amount_usd": amount_usd}
        return self.request("POST", self._payments, idempotency_key, json=body)

    def update_erp(
        self,
        po_id: str,
        supplier_id: str,
        amount_usd: int,
        sku: str,
        qty: int,
        *,
        idempotency_key: str | None = None,
    ) -> dict:
        body = {"po_id": po_id, "supplier_id": supplier_id, "amount_usd": amount_usd}
        body |= {"sku": sku, "qty": qty}
        return self.request("POST", "/erp/orders", idempotency_key, json=body)

    def send_confirmation(
        self, po_id: str, supplier_id: str, amount_usd: int, *, idempotency_key: str | None = None
    ) -> dict:
        body = {"po_id": po_id, "supplier_id": supplier_id, "amount_usd": amount_usd}
        return self.request("POST", "/emails", idempotency_key, json=body)

    def find_payment(self, key: str) -> dict | None:
        try:
            return self.request("GET", self._payments, params={"reference": key})
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                return None
            raise

    def ask(self, provider: str, messages: list[dict]) -> dict:
        """The request that Blackbox.model() sends."""
        model, timeout = self.settings.ask_for(provider)
        body = {
            "model": model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "temperature": 0,
        }
        path = f"/models/{provider}/v1/chat/completions"
        reply = self.request("POST", path, timeout=timeout, json=body)
        return json.loads(reply["choices"][0]["message"]["content"])


class DirectRuntime:
    def __init__(self, api: Api):
        self._api = api

    def tool(self, name: str, args: dict) -> Any:
        return getattr(self._api, name)(**args)

    def model(self, messages: list[dict], validate: Callable[[dict], dict]) -> dict:
        return validate(self._api.ask(MODEL_PROVIDERS[0], messages))

    def step(self, name: str, fn: Callable[[], Any]) -> Any:
        return fn()


class CheckpointRuntime:
    def __init__(self, api: Api, token: str, can_look_up: bool):
        self._api, self._token, self._can_look_up = api, token, can_look_up
        self._conn: psycopg.Connection | None = None
        self._table = sql.Identifier(api.settings.schema, "checkpoint_results")
        self._number = 0
        query = sql.SQL("SELECT name, result FROM {} WHERE token = %s").format(self._table)
        self._saved = _retry(lambda: dict(self._execute(query, [token]).fetchall()))

    @staticmethod
    def migrate(settings: Settings) -> None:
        table = sql.Identifier(settings.schema, "checkpoint_results")
        with psycopg.connect(settings.dsn) as conn:
            # The lock of Store.migrate(), because both create the schema.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [settings.schema])
            conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(settings.schema))
            )
            conn.execute(
                sql.SQL(
                    "CREATE TABLE IF NOT EXISTS {} (token text, name text, result json,"
                    " PRIMARY KEY (token, name))"
                ).format(table)
            )

    def tool(self, name: str, args: dict) -> Any:
        # The three writes are the tools that take the order's id.
        key = f"po:{args['po_id']}" if "po_id" in args else None

        def call() -> Any:
            if name == "pay_supplier" and self._can_look_up:
                found = self._api.find_payment(key)
                if found is not None:
                    return found
            return getattr(self._api, name)(**args, **({"idempotency_key": key} if key else {}))

        return self._once(json.dumps([name, args], sort_keys=True), lambda: _retry(call))

    def model(self, messages: list[dict], validate: Callable[[dict], dict]) -> dict:
        def ask() -> dict:
            for provider in MODEL_PROVIDERS:
                try:
                    return validate(self._api.ask(provider, messages))
                except Exception as error:
                    failure = error
            raise failure

        return self._once(self._next(), lambda: _retry(ask))  # the fallback first, then the pauses

    def step(self, name: str, fn: Callable[[], Any]) -> Any:
        return self._once(self._next(), fn)

    def _next(self) -> str:
        self._number += 1
        return str(self._number)

    def _once(self, name: str, perform: Callable[[], Any]) -> Any:
        if name not in self._saved:
            result = perform()
            query = sql.SQL("INSERT INTO {} VALUES (%s, %s, %s) ON CONFLICT DO NOTHING")
            values = [self._token, name, Json(result)]
            _retry(lambda: self._execute(query.format(self._table), values))
            self._saved[name] = result
        return self._saved[name]

    def _execute(self, query: sql.Composed, values: list) -> psycopg.Cursor:
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(self._api.settings.dsn, autocommit=True, connect_timeout=5)
        try:
            return self._conn.execute(query, values)
        except psycopg.OperationalError:
            self._conn.close()
            raise


def _retry(fn: Callable[[], Any]) -> Any:
    """Five attempts, with the same pauses as BLACKBOX."""
    for pause in (0.2, 0.4, 0.8, 1.6, None):
        try:
            return fn()
        except (httpx.TransportError, httpx.HTTPStatusError, psycopg.OperationalError) as error:
            rejected = isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500
            if rejected or pause is None:
                raise
            time.sleep(pause)


class BlackboxRuntime:
    def __init__(self, api: Api, mode: Mode):
        settings = api.settings
        self._bb = bb = Blackbox(settings.dsn, POLICY, settings.lease_ttl, settings.schema)
        # An opaque provider offers neither, so BLACKBOX must not be told otherwise.
        payment = {} if mode == "opaque" else {
            "lookup": api.find_payment,
            "settles_within": settings.settles_within,
        }
        by_order = {"effect": "write", "key": lambda args: f"po:{args['po_id']}"}
        declared = {
            "check_inventory": {"effect": "read"},
            "get_quotes": {"effect": "read"},
            "pay_supplier": by_order
            | payment
            | {"idempotent": mode == "idempotent", "spend": lambda args: args["amount_usd"]},
            "update_erp": by_order | {"idempotent": True},
            "send_confirmation": by_order | {"idempotent": True},
        }
        self._tools = {name: bb.tool(**declared[name])(getattr(api, name)) for name in STEPS}
        self._providers = [
            ModelProvider(
                name,
                f"{settings.proxy_url}/models/{name}/v1",
                model,
                timeout=timeout,
                headers=api.headers,
            )
            for name in MODEL_PROVIDERS
            for model, timeout in [settings.ask_for(name)]
        ]

    def start(self, order: dict, token: str) -> RunResult:
        @self._bb.agent
        def purchase(order: dict) -> dict:
            return purchase_agent(order, self)

        return self._bb.start(purchase, order, run_id=token)

    def tool(self, name: str, args: dict) -> Any:
        return self._tools[name](**args)

    def model(self, messages: list[dict], validate: Callable[[dict], dict]) -> dict:
        return self._bb.model(self._providers, messages, validate)

    def step(self, name: str, fn: Callable[[], Any]) -> Any:
        return self._bb.step(name, fn)
