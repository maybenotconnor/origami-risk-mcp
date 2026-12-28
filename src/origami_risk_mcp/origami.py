"""Origami Risk REST client: sign-in, GET requests, errors, and the filter syntax.

Behavior here follows developers.origamirisk.com. Anything the docs do not
settle is listed under "Assumptions" in the README.
"""

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx2
from fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

# Origami keeps returning the cached token until about 15 minutes before it
# expires, so refreshing earlier than that would not produce a new one.
REFRESH_BEFORE_EXPIRY = timedelta(minutes=5)

# File records can include a DownloadURL that carries a working login token.
LOGIN_TOKEN = re.compile(r"(_logintoken(?:=|%3D))[^\"'&\s<>]+", re.IGNORECASE)

NAME = re.compile(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*")

# Values made only of these characters are sent as they are, which keeps plain
# dates, numbers and relative dates (+30) working. All others are quoted.
PLAIN_VALUE = re.compile(r"[A-Za-z0-9_.+-]([A-Za-z0-9_.+ -]*[A-Za-z0-9_.+-])?")

NO_VALUE = {"empty", "!empty", "true", "false", "trueorempty", "falseorempty"}
MANY_VALUES = {"eq", "!eq", "any", "all"}

Operator = Literal[
    "eq", "!eq", "lt", "gt", "lte", "gte", "between", "!between",
    "contains", "!contains", "startswith", "!startswith",
    "empty", "!empty", "true", "false", "trueorempty", "falseorempty",
    "any", "all",
]  # fmt: skip


class OrigamiError(ToolError):
    """An error the model can act on. The tool-call log line already records it."""

    def __init__(self, message: str):
        super().__init__(message, log_level=logging.DEBUG)


class Filter(BaseModel):
    field: str = Field(description="Case-sensitive field name from describe_domain.")
    operator: Operator
    value: str | int | float | list[str | int | float] | None = Field(
        default=None,
        description=(
            "One value. A list for eq, !eq, any, all (matches any listed value for eq) and exactly "
            "two values for between. Omit for empty, true, false and their variants. Dates are "
            "YYYY-MM-DD, or days from today such as +30 or -7. Do not quote or escape anything."
        ),
    )


def check_name(name: str, kind: str) -> str:
    """Return a domain or field name, or fail before anything reaches Origami."""
    if not NAME.fullmatch(name):
        raise OrigamiError(
            f"Invalid {kind} name {name!r}. Use only letters, digits, underscores, and dots between parts."
        )
    return name


def build_filter(filters: list[Filter]) -> str:
    return "&&".join(_expression(f) for f in filters)


def _expression(f: Filter) -> str:
    field = check_name(f.field, "field")
    values = f.value if isinstance(f.value, list) else [] if f.value is None else [f.value]
    if f.operator in NO_VALUE:
        if values:
            raise OrigamiError(f"The {f.operator} operator on {field} takes no value.")
        return f"{field}:{f.operator}"
    if f.operator in ("between", "!between"):
        if len(values) != 2:
            raise OrigamiError(f"The {f.operator} operator on {field} needs a list of two values.")
    elif not values:
        raise OrigamiError(f"The {f.operator} operator on {field} needs a value.")
    elif len(values) > 1 and f.operator not in MANY_VALUES:
        raise OrigamiError(f"The {f.operator} operator on {field} takes one value.")
    return f"{field}:{f.operator}:{','.join(_value(v) for v in values)}"


def _value(value: str | int | float) -> str:
    text = str(value)
    if not text:
        raise OrigamiError("A filter value cannot be blank. Use the empty or !empty operator.")
    if "\\" in text:
        # Origami documents \" but not how to write a backslash itself. A wrong
        # guess could end the quoted value early, so refuse.
        raise OrigamiError("Filter values cannot contain a backslash. Use contains with the text around it.")
    if PLAIN_VALUE.fullmatch(text):
        return text
    return '"' + text.replace('"', '\\"') + '"'


class Origami:
    def __init__(self, base_url: str, account: str, user: str, password: str, client_name: str):
        self._credentials = {
            "Account": account,
            "User": user,
            "Password": password,
            "ClientName": client_name,
        }
        self._http = httpx2.AsyncClient(base_url=base_url.rstrip("/"), timeout=60)
        self._token = ""
        self._expiry = datetime.fromtimestamp(0, UTC)
        self._lock = asyncio.Lock()

    async def get(self, path: str, **params: Any) -> Any:
        """GET a path. Callers build it only from fixed text, checked names and integers."""
        token = await self._get_token()
        response = await self._send("GET", path, params=params, headers={"Token": token})
        if response.status_code == 401:
            token = await self._get_token(rejected=token)
            response = await self._send("GET", path, params=params, headers={"Token": token})
        return self._read(response)

    async def _get_token(self, rejected: str | None = None) -> str:
        async with self._lock:
            expiring = datetime.now(UTC) >= self._expiry - REFRESH_BEFORE_EXPIRY
            if expiring or self._token == rejected:
                response = await self._send("POST", "/Authentication/Authenticate", json=self._credentials)
                try:
                    body = self._read(response)
                    expiry = datetime.fromisoformat(body["TokenExpiry"])
                    self._token = body["Token"]
                except ToolError as e:
                    raise OrigamiError(
                        f"This server could not sign in to Origami. Its administrator must fix this. {e}"
                    ) from None
                except (KeyError, TypeError, ValueError):
                    raise OrigamiError("Origami returned an unexpected sign-in response.") from None
                self._expiry = expiry if expiry.tzinfo else expiry.replace(tzinfo=UTC)
            return self._token

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx2.Response:
        try:
            return await self._http.request(method, path, **kwargs)
        except httpx2.TimeoutException:
            raise OrigamiError("Origami did not answer in time. Narrow the request or try again.") from None
        except httpx2.HTTPError as e:
            raise OrigamiError(f"Could not reach Origami ({type(e).__name__}).") from None

    def _read(self, response: httpx2.Response) -> Any:
        """Return the JSON body, or raise with Origami's own error text."""
        content = LOGIN_TOKEN.sub(r"\1[removed]", response.text)
        try:
            body = json.loads(content)
        except ValueError:
            body = None
        failed = isinstance(body, dict) and body.get("status") == "fail"
        if response.is_success and body is not None and not failed:
            return body

        text = ""
        if isinstance(body, dict):
            text = body.get("exception") or body.get("Message") or body.get("message") or ""
        elif isinstance(body, str):
            text = body
        elif "html" not in response.headers.get("content-type", ""):
            text = content
        text = str(text).strip()[:1000] or "No error text."
        for secret in (self._credentials["Password"], self._token):
            if secret:
                text = text.replace(secret, "[removed]")
        raise OrigamiError(f"Origami error (HTTP {response.status_code}): {text}")
