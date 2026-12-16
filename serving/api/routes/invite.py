"""Invitation issuance and account registration."""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from psycopg.errors import UniqueViolation

import db
from auth import create_invitation, hash_password, register_worker
from deps import get_current_user

router = APIRouter()


class InvitationRequest(BaseModel):
    email: str


@router.post("/auth/invitations", status_code=201)
def issue_invitation(
    payload: InvitationRequest,
    response: Response,
    user: tuple[int, str] = Depends(get_current_user),
):
    user_id, role = user
    if role != "admin":
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")

    email = payload.email.strip()
    local_part, _, domain = email.partition("@")
    if (
        not local_part
        or not domain
        or "@" in domain
        or len(email) > 254
        or any(char.isspace() for char in email)
    ):
        raise HTTPException(status_code=422, detail="이메일 형식을 확인하세요.")

    with db.connect_db() as conn:
        token = create_invitation(conn, user_id, email)

    if token is None:
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")

    response.headers["Cache-Control"] = "no-store"
    return {"invite_token": token}

class RegisterRequest(BaseModel):
    invite_token: str
    password: str


@router.post("/auth/register", status_code=201)
def register(payload: RegisterRequest):
    if not 15 <= len(payload.password) <= 128:
        raise HTTPException(
            status_code=422,
            detail="비밀번호는 15~128자로 입력하세요.",
        )

    password_hash = hash_password(payload.password)

    try:
        with db.connect_db() as conn:
            user_id = register_worker(conn, payload.invite_token, password_hash)
    except UniqueViolation as exc:
        raise HTTPException(
            status_code=409,
            detail="이미 등록된 계정입니다.",
        ) from exc

    if user_id is None:
        raise HTTPException(
            status_code=400,
            detail="유효하지 않거나 이미 사용된 초대입니다.",
        )

    return {"id": user_id}
