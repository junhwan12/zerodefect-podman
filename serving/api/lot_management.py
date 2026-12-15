"""Lot별 명시적 배정, 검사 건수 집계, 출하 판정 및 현장 메시지.

플랫폼 관리자는 자동으로 Lot 읽기 권한을 받지 않는다.
기존 admin은 Lot을 생성할 수 있으며 소유자/배정 관리자가 해당 Lot을 관리한다.
"""
from uuid import UUID, uuid4
from typing import Literal

from fastapi import Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg.errors import UniqueViolation


def one(conn, sql, args=()):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, args)
        return cur.fetchone()


def many(conn, sql, args=()):
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def require_lot(conn, lot_id, user_id, *, manage=False, writable=False, lock=True):
    lot = one(conn, "SELECT * FROM production_lots WHERE id=%s" +
              (" FOR UPDATE" if lock else ""), (lot_id,))
    if not lot:
        raise HTTPException(404, "Lot을 찾을 수 없습니다.")
    member = one(conn, "SELECT m.role,u.role AS account_role FROM lot_memberships m "
                 "JOIN users u ON u.id=m.user_id WHERE m.lot_id=%s AND m.user_id=%s AND m.active",
                 (lot_id, user_id))
    owner = lot["owner_id"] == user_id
    if not owner and not member:
        raise HTTPException(404, "Lot을 찾을 수 없습니다.")
    manager = bool(member and member["account_role"] == "admin" and (owner or member["role"] == "MANAGER"))
    if manage and not manager:
        raise HTTPException(403, "해당 Lot 관리자 권한이 필요합니다.")
    if writable and (lot["state"] != "OPEN" or lot["shipment"] == "RELEASED"):
        raise HTTPException(409, "검사 가능한 열린 Lot이 아닙니다.")
    lot["can_manage"] = bool(manager)
    return lot


def lot_counts(conn, lot_id):
    return one(conn, """
        SELECT count(*) FILTER (WHERE final_label='normal')::int AS normal,
               count(*) FILTER (WHERE final_label='defect')::int AS defect,
               count(*) FILTER (WHERE final_label='pending')::int AS pending,
               count(*) FILTER (WHERE final_label='cancelled')::int AS cancelled
        FROM (
            SELECT CASE WHEN review_status='cancelled' THEN 'cancelled'
                        WHEN review_status='pending' THEN 'pending'
                        ELSE COALESCE(reviewed_label,prediction) END AS final_label
            FROM inference_requests WHERE lot_id=%s
            UNION ALL
            SELECT CASE WHEN cancelled_at IS NULL THEN 'pending' ELSE 'cancelled' END
            FROM inference_review_queue WHERE lot_id=%s
        ) counts
    """, (lot_id, lot_id))


def describe_lot(conn, lot):
    counts = lot_counts(conn, lot["id"])
    counts["completed"] = counts["normal"] + counts["defect"]
    counts["inspected"] = counts["completed"] + counts["pending"]
    lot["counts"] = counts
    lot["progress_percent"] = min(100, round(counts["completed"] / lot["target_count"] * 100, 1))
    return lot


def event(conn, lot_id, actor_id, action, reason="", **detail):
    conn.execute("INSERT INTO lot_events(lot_id,actor_id,action,reason,detail) VALUES(%s,%s,%s,%s,%s)",
                 (lot_id, actor_id, action, reason, Jsonb(detail)))


def validate_release(lot, counts):
    if lot["state"] != "CLOSED":
        raise HTTPException(409, "먼저 Lot 검사를 마감하세요.")
    if counts["pending"]:
        raise HTTPException(409, "검토 대기 건을 처리한 뒤 출하 승인하세요.")
    if counts["normal"] + counts["defect"] < lot["target_count"]:
        raise HTTPException(409, "목표 검사 건수에 미달합니다.")


def persist_lot_prediction(db, record, review_required):
    """모델 실행 후 저장 직전에 배정·상태 재확인. 출하/마감과 같은 Lot 행 잠금 사용."""
    with db.connect_db() as conn:
        require_lot(conn, record["lot_id"], record["user_id"], writable=True)
        if review_required:
            conn.execute("INSERT INTO inference_review_queue(request_id,user_id,payload,lot_id) "
                         "VALUES(%s,%s,%s,%s)",
                         (record["id"], record["user_id"], Jsonb(record), record["lot_id"]))
        else:
            db.insert_inference(conn, record)


def lock_review_lot(conn, request_id, user_id):
    row = one(conn, "SELECT lot_id FROM inference_review_queue WHERE request_id=%s AND user_id=%s "
              "UNION ALL SELECT lot_id FROM inference_requests WHERE id=%s AND user_id=%s LIMIT 1",
              (request_id, user_id, request_id, user_id))
    if row and row["lot_id"]:
        lot = require_lot(conn, row["lot_id"], user_id)
        if lot["shipment"] == "RELEASED":
            raise HTTPException(409, "출하 승인된 Lot의 판정은 변경할 수 없습니다.")


class LotCreate(BaseModel):
    line_id: int | None = Field(default=None, ge=1)
    code: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=160)
    target_count: int = Field(strict=True, ge=1, le=100000000)


class MemberChange(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    role: Literal["MANAGER", "OPERATOR"] = "OPERATOR"
    active: bool = True


class StateChange(BaseModel):
    revision: int = Field(strict=True, ge=1)
    state: Literal["OPEN", "CLOSED"]
    reason: str = Field(min_length=1, max_length=1000)


class ShipmentChange(BaseModel):
    revision: int = Field(strict=True, ge=1)
    decision: Literal["HOLD", "REJECTED", "RELEASED"]
    reason: str = Field(min_length=1, max_length=1000)


class ThreadCreate(BaseModel):
    id: UUID
    category: Literal["NOTE", "HANDOVER", "REVIEW"]
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=4000)
    request_id: UUID | None = None


class MessageCreate(BaseModel):
    id: UUID
    body: str = Field(min_length=1, max_length=4000)


class ResolveThread(BaseModel):
    resolved: bool


def nonempty(*values):
    if any(not value.strip() for value in values):
        raise HTTPException(422, "공백만 입력할 수 없습니다.")


def check_revision(lot, revision):
    if lot["revision"] != revision:
        raise HTTPException(409, "Lot 상태가 변경됐습니다. 다시 조회하세요.")
    if lot["shipment"] == "RELEASED":
        raise HTTPException(409, "출하 승인된 Lot은 변경할 수 없습니다.")


def install_lot_routes(app, db, get_current_user):
    @app.middleware("http")
    async def no_cache_lots(request, call_next):
        response = await call_next(request)
        if request.url.path == "/lots" or request.url.path.startswith("/lots/") or request.url.path.startswith("/production-lines") or request.url.path.startswith("/assistant/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/lots")
    def list_lots(after: str | None = None, limit: int = Query(50, ge=1, le=100),
                  user=Depends(get_current_user)):
        # UUID cursor uses a stable creation-order tie-break; paging is explicit.
        try:
            cursor = UUID(after) if after else None
        except ValueError:
            raise HTTPException(422, "목록 커서를 확인하세요.") from None
        with db.connect_db() as conn:
            rows = many(conn, """SELECT l.*,
                (l.owner_id=%s OR (m.role='MANAGER' AND u.role='admin')) AS can_manage
                FROM production_lots l LEFT JOIN lot_memberships m
                  ON m.lot_id=l.id AND m.user_id=%s AND m.active
                JOIN users u ON u.id=%s
                WHERE (l.owner_id=%s OR m.user_id IS NOT NULL)
                  AND (%s::uuid IS NULL OR l.id>%s::uuid)
                ORDER BY l.id LIMIT %s""",
                (user[0], user[0], user[0], user[0], cursor, cursor, limit+1))
            result = [describe_lot(conn, row) for row in rows[:limit]]
        return {"items": result, "next_after": str(result[-1]["id"]) if len(rows)>limit else None}

    @app.post("/lots", status_code=201)
    def create_lot(payload: LotCreate, user=Depends(get_current_user)):
        nonempty(payload.code, payload.name)
        try:
            with db.connect_db() as conn:
                account = one(conn, "SELECT role FROM users WHERE id=%s FOR SHARE", (user[0],))
                if not account or account["role"] != "admin":
                    raise HTTPException(403, "Lot 생성은 검사 관리자만 가능합니다.")
                if payload.line_id is not None:
                    from production_line_console import require_line_manager
                    require_line_manager(conn,payload.line_id,user[0])
                lot_id = uuid4()
                conn.execute("INSERT INTO production_lots(id,code,name,target_count,owner_id,line_id) VALUES(%s,%s,%s,%s,%s,%s)",
                             (lot_id,payload.code.strip(),payload.name.strip(),payload.target_count,user[0],payload.line_id))
                conn.execute("INSERT INTO lot_memberships(lot_id,user_id,role) VALUES(%s,%s,'MANAGER')",(lot_id,user[0]))
                event(conn,lot_id,user[0],"CREATE",target_count=payload.target_count)
                return describe_lot(conn,require_lot(conn,lot_id,user[0]))
        except UniqueViolation:
            raise HTTPException(409,"이미 사용 중인 Lot 코드입니다.") from None

    @app.get("/lots/{lot_id}")
    def read_lot(lot_id: UUID, user=Depends(get_current_user)):
        with db.connect_db() as conn:
            lot = describe_lot(conn,require_lot(conn,lot_id,user[0]))
            lot["members"] = many(conn,"SELECT m.user_id,m.role,m.active,split_part(u.email,'@',1) AS account_name "
                                  "FROM lot_memberships m JOIN users u ON u.id=m.user_id WHERE lot_id=%s ORDER BY user_id",(lot_id,))
            return lot

    @app.put("/lots/{lot_id}/members")
    def assign_member(lot_id: UUID, payload: MemberChange, user=Depends(get_current_user)):
        with db.connect_db() as conn:
            lot=require_lot(conn,lot_id,user[0],manage=True)
            account=one(conn,"SELECT id,role FROM users WHERE lower(email)=lower(%s) FOR SHARE",(payload.email.strip(),))
            if not account: raise HTTPException(404,"등록된 계정이 없습니다.")
            if account["id"]==lot["owner_id"]: raise HTTPException(409,"Lot 소유자 배정은 변경할 수 없습니다.")
            if payload.role=="MANAGER" and account["role"]!="admin":
                raise HTTPException(422,"Lot 관리자는 검사 관리자 계정이어야 합니다.")
            if account["id"]==user[0]: raise HTTPException(409,"자신의 배정은 소유자에게 요청하세요.")
            conn.execute("INSERT INTO lot_memberships(lot_id,user_id,role,active) VALUES(%s,%s,%s,%s) "
                         "ON CONFLICT(lot_id,user_id) DO UPDATE SET role=EXCLUDED.role,active=EXCLUDED.active",
                         (lot_id,account["id"],payload.role,payload.active))
            event(conn,lot_id,user[0],"MEMBER",user_id=account["id"],role=payload.role,active=payload.active)
            return {"ok":True}

    @app.patch("/lots/{lot_id}/state")
    def change_state(lot_id: UUID,payload: StateChange,user=Depends(get_current_user)):
        nonempty(payload.reason)
        with db.connect_db() as conn:
            lot=require_lot(conn,lot_id,user[0],manage=True)
            check_revision(lot,payload.revision)
            shipment="PENDING" if payload.state=="OPEN" else lot["shipment"]
            conn.execute("UPDATE production_lots SET state=%s,shipment=%s,revision=revision+1,updated_at=now() WHERE id=%s",
                         (payload.state,shipment,lot_id))
            event(conn,lot_id,user[0],"STATE",payload.reason,old_state=lot["state"],new_state=payload.state)
            return describe_lot(conn,require_lot(conn,lot_id,user[0]))

    @app.post("/lots/{lot_id}/shipment")
    def decide_shipment(lot_id: UUID,payload: ShipmentChange,user=Depends(get_current_user)):
        nonempty(payload.reason)
        with db.connect_db() as conn:
            lot=require_lot(conn,lot_id,user[0],manage=True)
            check_revision(lot,payload.revision)
            counts=lot_counts(conn,lot_id)
            if payload.decision=="RELEASED": validate_release(lot,counts)
            conn.execute("UPDATE production_lots SET shipment=%s,revision=revision+1,updated_at=now() WHERE id=%s",
                         (payload.decision,lot_id))
            event(conn,lot_id,user[0],"SHIPMENT",payload.reason,old=lot["shipment"],decision=payload.decision,counts=counts)
            return describe_lot(conn,require_lot(conn,lot_id,user[0]))

    @app.get("/lots/{lot_id}/events")
    def events(lot_id:UUID,before:int|None=Query(None,ge=1),user=Depends(get_current_user)):
        with db.connect_db() as conn:
            require_lot(conn,lot_id,user[0],manage=True)
            rows=many(conn,"SELECT id,actor_id,action,reason,detail,created_at FROM lot_events WHERE lot_id=%s "
                      "AND (%s::bigint IS NULL OR id<%s) ORDER BY id DESC LIMIT 51",(lot_id,before,before))
            return {"items":rows[:50],"next_before":rows[49]["id"] if len(rows)>50 else None}

    @app.get("/lots/{lot_id}/inspections")
    def inspections(lot_id:UUID,page:int=Query(1,ge=1,le=1000000),user=Depends(get_current_user)):
        with db.connect_db() as conn:
            lot=require_lot(conn,lot_id,user[0])
            # Lot 집계는 배정자에게 공개. 개별 검사 이력은 관리자/작성자로 제한.
            rows=many(conn,"""SELECT * FROM (
                SELECT id,user_id,filename,created_at,COALESCE(reviewed_label,prediction) AS prediction,review_status
                FROM inference_requests WHERE lot_id=%s
                UNION ALL
                SELECT request_id,user_id,COALESCE(payload->>'filename','취소된 검사'),created_at,
                       NULL,CASE WHEN cancelled_at IS NULL THEN 'pending' ELSE 'cancelled' END
                FROM inference_review_queue WHERE lot_id=%s
                ) r WHERE (%s OR user_id=%s) ORDER BY created_at DESC,id DESC LIMIT 51 OFFSET %s""",
                (lot_id,lot_id,lot["can_manage"],user[0],(page-1)*50))
            return {"items":rows[:50],"has_next":len(rows)>50,"page":page}

    def thread_access(conn,lot_id,thread_id,user_id):
        lot=require_lot(conn,lot_id,user_id)
        thread=one(conn,"SELECT * FROM field_threads WHERE id=%s AND lot_id=%s FOR UPDATE",(thread_id,lot_id))
        if not thread: raise HTTPException(404,"스레드가 없습니다.")
        return lot,thread

    @app.get("/lots/{lot_id}/threads")
    def threads(lot_id:UUID,page:int=Query(1,ge=1,le=1000000),user=Depends(get_current_user)):
        with db.connect_db() as conn:
            require_lot(conn,lot_id,user[0])
            rows=many(conn,"SELECT t.*,split_part(u.email,'@',1) AS author_name FROM field_threads t "
                      "JOIN users u ON u.id=t.author_id WHERE lot_id=%s ORDER BY updated_at DESC,id LIMIT 31 OFFSET %s",
                      (lot_id,(page-1)*30))
            return {"items":rows[:30],"page":page,"has_next":len(rows)>30}

    @app.post("/lots/{lot_id}/threads",status_code=201)
    def create_thread(lot_id:UUID,payload:ThreadCreate,user=Depends(get_current_user)):
        nonempty(payload.title,payload.body)
        with db.connect_db() as conn:
            lot=require_lot(conn,lot_id,user[0])
            if payload.request_id:
                existing=one(conn,"SELECT user_id FROM inference_requests WHERE id=%s AND lot_id=%s UNION ALL "
                             "SELECT user_id FROM inference_review_queue WHERE request_id=%s AND lot_id=%s LIMIT 1",
                             (payload.request_id,lot_id,payload.request_id,lot_id))
                if not existing or (not lot["can_manage"] and existing["user_id"]!=user[0]):
                    raise HTTPException(404,"연결할 수 있는 검사 기록이 없습니다.")
            old=one(conn,"SELECT * FROM field_threads WHERE id=%s",(payload.id,))
            if old:
                first=one(conn,"SELECT body FROM field_messages WHERE id=%s",(payload.id,))
                if (old["author_id"],old["lot_id"],old["category"],old["title"],old["request_id"],first["body"] if first else None)!=(
                    user[0],lot_id,payload.category,payload.title.strip(),payload.request_id,payload.body.strip()):
                    raise HTTPException(409,"다른 내용으로 사용된 요청 ID입니다.")
                return old
            inserted=one(conn,"INSERT INTO field_threads(id,lot_id,author_id,category,title,request_id) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING RETURNING id",
                         (payload.id,lot_id,user[0],payload.category,payload.title.strip(),payload.request_id))
            if not inserted: raise HTTPException(409,"다른 내용으로 사용된 요청 ID입니다.")
            inserted=one(conn,"INSERT INTO field_messages(id,thread_id,author_id,body) VALUES(%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING RETURNING id",
                         (payload.id,payload.id,user[0],payload.body.strip()))
            if not inserted: raise HTTPException(409,"다른 내용으로 사용된 메시지 ID입니다.")
            return one(conn,"SELECT * FROM field_threads WHERE id=%s",(payload.id,))

    @app.get("/lots/{lot_id}/threads/{thread_id}/messages")
    def messages(lot_id:UUID,thread_id:UUID,page:int=Query(1,ge=1,le=1000000),user=Depends(get_current_user)):
        with db.connect_db() as conn:
            _,thread=thread_access(conn,lot_id,thread_id,user[0])
            rows=many(conn,"SELECT m.*,split_part(u.email,'@',1) AS author_name FROM field_messages m JOIN users u "
                      "ON u.id=m.author_id WHERE thread_id=%s ORDER BY created_at DESC,id DESC LIMIT 101 OFFSET %s",
                      (thread_id,(page-1)*100))
            return {"thread":thread,"items":list(reversed(rows[:100])),"page":page,"has_next":len(rows)>100}

    @app.post("/lots/{lot_id}/threads/{thread_id}/messages",status_code=201)
    def reply(lot_id:UUID,thread_id:UUID,payload:MessageCreate,user=Depends(get_current_user)):
        nonempty(payload.body)
        with db.connect_db() as conn:
            _,thread=thread_access(conn,lot_id,thread_id,user[0])
            old=one(conn,"SELECT * FROM field_messages WHERE id=%s",(payload.id,))
            if old:
                if (old["thread_id"],old["author_id"],old["body"])!=(thread_id,user[0],payload.body.strip()):
                    raise HTTPException(409,"다른 내용으로 사용된 요청 ID입니다.")
                return old
            if thread["resolved"]: raise HTTPException(409,"종료된 스레드는 다시 열고 답글을 작성하세요.")
            inserted=one(conn,"INSERT INTO field_messages(id,thread_id,author_id,body) VALUES(%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING RETURNING id",
                         (payload.id,thread_id,user[0],payload.body.strip()))
            if not inserted: raise HTTPException(409,"다른 내용으로 사용된 메시지 ID입니다.")
            conn.execute("UPDATE field_threads SET updated_at=clock_timestamp() WHERE id=%s",(thread_id,))
            return one(conn,"SELECT * FROM field_messages WHERE id=%s",(payload.id,))

    @app.patch("/lots/{lot_id}/threads/{thread_id}")
    def resolve(lot_id:UUID,thread_id:UUID,payload:ResolveThread,user=Depends(get_current_user)):
        with db.connect_db() as conn:
            lot,thread=thread_access(conn,lot_id,thread_id,user[0])
            if not lot["can_manage"] and thread["author_id"]!=user[0]:
                raise HTTPException(403,"작성자 또는 Lot 관리자만 변경할 수 있습니다.")
            conn.execute("UPDATE field_threads SET resolved=%s,updated_at=clock_timestamp() WHERE id=%s",(payload.resolved,thread_id))
            return {"ok":True}
