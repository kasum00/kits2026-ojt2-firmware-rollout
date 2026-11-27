"""Roles and authentication (RBAC), login, audit trail (requirements 1 and 7, slide 11).

Owner: Thao. Part of the Firmware Rollout Platform demo (KITS 2026 OJT2, DASAN, Team 1)."""
import secrets
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .core import ApiError, DB, errs, iso, ok, paginate
from .schemas import LoginIn

router = APIRouter()


bearer = HTTPBearer(auto_error=False, description="Token from POST /api/auth/login")



def current_user(cred: Optional[HTTPAuthorizationCredentials] = Security(bearer)) -> dict:
    if not cred or cred.credentials not in DB["tokens"]:
        raise ApiError(401, "missing or invalid token")
    return DB["users"][DB["tokens"][cred.credentials]]


def require(*roles: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in roles:
            raise ApiError(403, f"role {user['role']} is not allowed, need one of {list(roles)}")
        return user
    return dep


def audit(actor: Optional[str], action: str, target_type: str, target_id: str, detail: Any = None) -> None:
    DB["audit"].append({"id": len(DB["audit"]) + 1, "actorId": actor or "SYSTEM", "action": action, "targetType": target_type,
                        "targetId": target_id, "detail": detail, "createdAt": iso()})



# ---------------------------------------------------------------- Auth
@router.post("/api/auth/login", tags=["Auth"], summary="Log in and get a token", responses=errs(400, 401))
def login(body: LoginIn):
    u = next((x for x in DB["users"].values() if x["email"] == body.email and x["password"] == body.password), None)
    if not u:
        raise ApiError(401, "wrong email or password")
    token = secrets.token_urlsafe(24)
    DB["tokens"][token] = u["id"]
    audit(u["id"], "LOGIN", "member", u["id"])
    return ok({"token": token, "tokenType": "Bearer", "expiresInSeconds": 900,
               "member": {k: u[k] for k in ("id", "email", "name", "role")}})



# ---------------------------------------------------------------- Audit
@router.get("/api/audit-logs", tags=["Audit"], summary="Who did what, and when (ADMIN)", responses=errs(401, 403))
def audit_logs(actorId: Optional[str] = None, targetType: Optional[str] = None, action: Optional[str] = None,
               page: int = Query(1, ge=1), pageSize: int = Query(50, ge=1, le=200), _=Depends(require("ADMIN"))):
    rows = [a for a in reversed(DB["audit"]) if (not actorId or a["actorId"] == actorId) and (not targetType or a["targetType"] == targetType)
            and (not action or a["action"] == action)]
    return ok(paginate(rows, page, pageSize))
