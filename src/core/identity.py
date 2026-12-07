"""The signed-in user, as passed by Azure Container Apps authentication (Microsoft Entra ID).

When sign-in is enabled on the container app, the platform validates the user's session
before the request reaches this app and adds identity headers. Clients cannot forge them:
the platform strips any incoming X-MS-CLIENT-PRINCIPAL-* headers. When sign-in is off (local
development), there is no user.
"""
from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request

PRINCIPAL_HEADER = "x-ms-client-principal"
NAME_HEADER = "x-ms-client-principal-name"
ID_HEADER = "x-ms-client-principal-id"
IDP_HEADER = "x-ms-client-principal-idp"
LOGOUT_URL = "/.auth/logout?post_logout_redirect_uri=/console"


@dataclass(frozen=True)
class User:
    name: str
    id: str
    identity_provider: str
    claims: dict[str, list[str]] = field(default_factory=dict)

    def claim(self, claim_type: str) -> str | None:
        values = self.claims.get(claim_type)
        return values[0] if values else None

    @property
    def display_name(self) -> str:
        return self.claim("name") or self.name

    def public(self) -> dict[str, Any]:
        return {"name": self.display_name, "username": self.name,
                "id": self.id, "provider": self.identity_provider}


def _decode_claims(encoded: str | None) -> dict[str, list[str]]:
    if not encoded:
        return {}
    try:
        payload = json.loads(base64.b64decode(encoded + "=" * (-len(encoded) % 4)))
    except (ValueError, binascii.Error):
        return {}
    claims: dict[str, list[str]] = {}
    for item in payload.get("claims", []):
        typ, val = item.get("typ"), item.get("val")
        if typ and val is not None:
            claims.setdefault(str(typ), []).append(str(val))
    return claims


def current_user(request: Request) -> User | None:
    """FastAPI dependency: the signed-in user, or None when sign-in isn't enabled."""
    name = request.headers.get(NAME_HEADER)
    if not name:
        return None
    return User(
        name=name,
        id=request.headers.get(ID_HEADER, ""),
        identity_provider=request.headers.get(IDP_HEADER, ""),
        claims=_decode_claims(request.headers.get(PRINCIPAL_HEADER)),
    )
