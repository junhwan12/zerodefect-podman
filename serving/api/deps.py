"""Shared request authentication dependency."""

from fastapi import Cookie, HTTPException

import db
from auth import get_session_user


def get_current_user(
    defectcatch_session: str | None = Cookie(default=None),
) -> tuple[int, str]:
    if defectcatch_session is None:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")

    with db.connect_db() as conn:
        user = get_session_user(conn, defectcatch_session)

    if user is None:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")

    return user
