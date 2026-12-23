from dataclasses import dataclass

import jwt
from jwt import PyJWKClient
from jwt.exceptions import InvalidTokenError, PyJWKClientError, PyJWKClientConnectionError
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


ISSUER = "https://10.3.7.87/auth/realms/epl"
AUDIENCE = "epl-api"

jwks = PyJWKClient(
    "http://keycloak:8080/auth/realms/epl/protocol/openid-connect/certs",
    lifespan=300,
    timeout=5,
)

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class User:
    sub: str
    roles: frozenset[str]

    @property
    def is_admin(self):
        return "admin" in self.roles


def unauthorized():
    return HTTPException(
        status_code=401,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
) -> User:
    if credentials is None:
        raise unauthorized()

    token = credentials.credentials

    try:
        key = jwks.get_signing_key_from_jwt(token)

        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "sub"]},
        )

    except PyJWKClientConnectionError:
        raise HTTPException(503, "Identity provider unavailable")

    except (InvalidTokenError, PyJWKClientError):
        raise unauthorized()

    if claims.get("azp") != "epl-web":
        raise unauthorized()

    roles = frozenset(
        claims.get("realm_access", {}).get("roles", [])
    )

    if not roles.intersection({"viewer", "analyst", "admin"}):
        raise HTTPException(403, "Access denied")

    return User(sub=claims["sub"], roles=roles)


def require_writer(user: User = Depends(current_user)) -> User:
    if not user.roles.intersection({"analyst", "admin"}):
        raise HTTPException(403, "Insufficient permissions")

    return user
