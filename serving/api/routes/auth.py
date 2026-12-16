"""Session login, logout and identity endpoints."""

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from pydantic import BaseModel

import db
from auth import authenticate_user, create_session, revoke_session
from deps import get_current_user

router = APIRouter()


class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/auth/login")
def login(payload: LoginRequest, response: Response):
    with db.connect_db() as conn:
        user_id = authenticate_user(conn, payload.email, payload.password)
        if user_id is None:
            raise HTTPException(
                status_code=401,
                detail="이메일 또는 비밀번호가 올바르지 않습니다.",
            )

        session_token = create_session(conn, user_id)

    response.set_cookie(
        key="defectcatch_session",
        value=session_token,
        max_age=8 * 60 * 60,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return {"ok": True}


@router.get("/auth/grafana-proxy", include_in_schema=False)
def authorize_grafana(
    user: tuple[int, str] = Depends(get_current_user),
) -> Response:
    user_id, role = user
    if role not in {"admin", "worker"}:
        raise HTTPException(status_code=403, detail="Grafana 접근 권한이 없습니다.")
    return Response(
        status_code=204,
        headers={"X-DefectCatch-User": f"defectcatch-{user_id}"},
    )


@router.get("/auth/me")
def read_current_user(
    user: tuple[int, str] = Depends(get_current_user),
):
    user_id, role = user

    with db.connect_db() as conn:
        row = conn.execute(
            "SELECT u.email, EXISTS ("
            "SELECT 1 FROM platform_admins p "
            "WHERE p.user_id = u.id AND p.is_active"
            ") FROM users u WHERE u.id = %s",
            (user_id,),
        ).fetchone()

    if row is None:
        raise HTTPException(401, "로그인이 필요합니다.")

    return {
        "id": user_id,
        "role": role,
        "account_name": row[0].split("@", 1)[0],
        "platform_admin": bool(row[1]),
    }

@router.post("/auth/logout")
def logout(
    response: Response,
    defectcatch_session: str | None = Cookie(default=None),
):
    if defectcatch_session is not None:
        with db.connect_db() as conn:
            revoke_session(conn, defectcatch_session)

    response.delete_cookie(
        key="defectcatch_session",
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return {"ok": True}
