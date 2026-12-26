"""Platform administration endpoints. No legacy admin privilege inheritance."""
from typing import Literal
from uuid import uuid4

from fastapi import Depends, HTTPException, Path, Query, Response
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from authorization import allows, load_scope


class OrganizationCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)


class MembershipRole(BaseModel):
    role: Literal["USER", "MANAGER"]


def require_platform(conn, user_id):
    # Keep revocation serialized with this short management transaction.
    row = conn.execute(
        "SELECT user_id FROM platform_admins WHERE user_id=%s AND is_active FOR SHARE",
        (user_id,),
    ).fetchone()
    if row is None or not allows(load_scope(conn, user_id), "platform.manage"):
        raise HTTPException(403, "최고 관리자 권한이 필요합니다.")


def page(rows, columns, limit):
    items = [dict(zip(columns, row)) for row in rows[:limit]]
    return {"items": items, "next_after_id": items[-1]["id"] if len(rows) > limit else None}


def install_admin_routes(app, db, get_current_user):
    @app.get("/admin/user-overview")
    def user_overview(response: Response, user=Depends(get_current_user)):
        with db.connect_db() as conn, conn.transaction():
            require_platform(conn, user[0])
            rows = conn.execute("""
                SELECT u.email, u.role,
                    EXISTS (SELECT FROM platform_admins p WHERE p.user_id=u.id AND p.is_active),
                    ARRAY(SELECT o.name FROM organization_memberships m
                          JOIN organizations o ON o.id=m.organization_id
                          WHERE m.user_id=u.id AND m.is_active AND o.is_active ORDER BY o.name),
                    ARRAY(SELECT l.name FROM line_memberships m
                          JOIN production_lines l ON l.id=m.line_id
                          WHERE m.user_id=u.id AND m.is_active AND l.is_active ORDER BY l.name)
                FROM users u ORDER BY u.id
            """).fetchall()
            overdue = conn.execute("""
                SELECT count(*) FROM (
                    SELECT request_id FROM inference_review_queue
                    WHERE cancelled_at IS NULL AND created_at < now() - interval '7 days'
                    UNION
                    SELECT id FROM inference_requests
                    WHERE review_status='pending' AND created_at < now() - interval '7 days'
                ) pending
            """).fetchone()[0]
            sessions = conn.execute("SELECT count(*) FROM sessions WHERE expires_at > now()").fetchone()[0]
        response.headers["Cache-Control"] = "no-store"
        keys = ("email", "role", "platform_admin", "organizations", "lines")
        return {"items": [dict(zip(keys, row)) for row in rows], "active_sessions": sessions, "overdue_reviews": overdue}

    @app.get("/admin/accounts")
    def list_accounts(response: Response, after_id: int = Query(0, ge=0, le=9223372036854775807),
                      limit: int = Query(50, ge=1, le=100), user=Depends(get_current_user)):
        with db.connect_db() as conn, conn.transaction():
            require_platform(conn, user[0])
            rows = conn.execute(
                "SELECT u.id,u.email,u.created_at, EXISTS (SELECT 1 FROM platform_admins p "
                "WHERE p.user_id=u.id AND p.is_active) FROM users u WHERE u.id > %s "
                "ORDER BY u.id LIMIT %s", (after_id, limit + 1),
            ).fetchall()
        response.headers["Cache-Control"] = "no-store"
        return page(rows, ("id", "email", "created_at", "platform_admin"), limit)

    @app.get("/admin/organizations")
    def list_organizations(response: Response, after_id: int = Query(0, ge=0, le=9223372036854775807),
                           limit: int = Query(50, ge=1, le=100), user=Depends(get_current_user)):
        with db.connect_db() as conn, conn.transaction():
            require_platform(conn, user[0])
            rows = conn.execute(
                "SELECT id,code,name,is_active,created_at FROM organizations WHERE id > %s "
                "ORDER BY id LIMIT %s", (after_id, limit + 1),
            ).fetchall()
        response.headers["Cache-Control"] = "no-store"
        return page(rows, ("id", "code", "name", "is_active", "created_at"), limit)

    @app.post("/admin/organizations", status_code=201)
    def create_organization(payload: OrganizationCreate, response: Response, user=Depends(get_current_user)):
        code, name = payload.code.strip(), payload.name.strip()
        request_id = uuid4()
        try:
            with db.connect_db() as conn, conn.transaction():
                require_platform(conn, user[0])
                if not code or not name:
                    raise HTTPException(422, "조직 코드와 이름이 필요합니다.")
                row = conn.execute(
                    "INSERT INTO organizations(code,name) VALUES (%s,%s) "
                    "RETURNING id,code,name,is_active,created_at", (code, name),
                ).fetchone()
                conn.execute(
                    "INSERT INTO audit_logs(actor_user_id,organization_id,action,target_type,target_id,"
                    "request_id,new_active) VALUES (%s,%s,'organization.create','organization',%s,%s,%s)",
                    (user[0], row[0], str(row[0]), request_id, row[3]),
                )
        except UniqueViolation as exc:
            raise HTTPException(409, "이미 존재하는 조직 코드입니다.") from exc
        response.headers["Cache-Control"] = "no-store"
        return {**dict(zip(("id", "code", "name", "is_active", "created_at"), row)),
                "request_id": str(request_id)}


    @app.put("/admin/organizations/{organization_id}/members/{member_id}")
    def set_member_role(
        payload: MembershipRole, response: Response,
        organization_id: int = Path(gt=0, le=9223372036854775807),
        member_id: int = Path(gt=0, le=9223372036854775807),
        user=Depends(get_current_user),
    ):
        request_id = None
        with db.connect_db() as conn, conn.transaction():
            require_platform(conn, user[0])
            # Serialize membership writers, including first insertion, per organization.
            org = conn.execute(
                "SELECT is_active FROM organizations WHERE id=%s FOR UPDATE",
                (organization_id,),
            ).fetchone()
            if org is None:
                raise HTTPException(404, "조직이 존재하지 않습니다.")
            if not org[0]:
                raise HTTPException(409, "비활성 조직입니다.")
            if conn.execute("SELECT id FROM users WHERE id=%s FOR SHARE", (member_id,)).fetchone() is None:
                raise HTTPException(404, "계정이 존재하지 않습니다.")
            before = conn.execute(
                "SELECT role,is_active FROM organization_memberships "
                "WHERE organization_id=%s AND user_id=%s FOR UPDATE",
                (organization_id, member_id),
            ).fetchone()
            if before is not None and not before[1]:
                raise HTTPException(409, "비활성 소속의 재활성화는 별도 절차가 필요합니다.")
            changed = before is None or before[0] != payload.role
            if changed:
                request_id = uuid4()
                if before is None:
                    conn.execute(
                        "INSERT INTO organization_memberships(organization_id,user_id,role) VALUES (%s,%s,%s)",
                        (organization_id, member_id, payload.role),
                    )
                    action = "organization.membership.create"
                else:
                    conn.execute(
                        "UPDATE organization_memberships SET role=%s WHERE organization_id=%s AND user_id=%s",
                        (payload.role, organization_id, member_id),
                    )
                    action = "organization.membership.role_change"
                conn.execute(
                    "INSERT INTO audit_logs(actor_user_id,organization_id,action,target_type,target_id,"
                    "request_id,old_role,new_role,old_active,new_active) "
                    "VALUES (%s,%s,%s,'organization_membership',%s,%s,%s,%s,%s,true)",
                    (user[0], organization_id, action, str(member_id), request_id,
                     before[0] if before else None, payload.role, before[1] if before else None),
                )
        response.headers["Cache-Control"] = "no-store"
        return {"organization_id": organization_id, "user_id": member_id,
                "role": payload.role, "is_active": True, "changed": changed,
                "request_id": str(request_id) if request_id else None}

    # These table and action names are fixed by server code, never request input.
    def install_scoped_resource(segment, table, target_type):
        prefix = f"/admin/organizations/{{organization_id}}/{segment}"

        @app.get(prefix, name=f"list_{table}")
        def list_resources(
            response: Response,
            organization_id: int = Path(gt=0, le=9223372036854775807),
            after_id: int = Query(0, ge=0, le=9223372036854775807),
            limit: int = Query(50, ge=1, le=100),
            user=Depends(get_current_user),
        ):
            with db.connect_db() as conn, conn.transaction():
                require_platform(conn, user[0])
                if conn.execute("SELECT id FROM organizations WHERE id=%s", (organization_id,)).fetchone() is None:
                    raise HTTPException(404, "조직이 존재하지 않습니다.")
                rows = conn.execute(
                    f"SELECT id,organization_id,code,name,is_active,created_at FROM {table} "
                    "WHERE organization_id=%s AND id>%s ORDER BY id LIMIT %s",
                    (organization_id, after_id, limit + 1),
                ).fetchall()
            response.headers["Cache-Control"] = "no-store"
            return page(rows, ("id", "organization_id", "code", "name", "is_active", "created_at"), limit)

        @app.post(prefix, status_code=201, name=f"create_{table}")
        def create_resource(
            payload: OrganizationCreate, response: Response,
            organization_id: int = Path(gt=0, le=9223372036854775807),
            user=Depends(get_current_user),
        ):
            code, name = payload.code.strip(), payload.name.strip()
            request_id = uuid4()
            try:
                with db.connect_db() as conn, conn.transaction():
                    require_platform(conn, user[0])
                    org = conn.execute(
                        "SELECT is_active FROM organizations WHERE id=%s FOR UPDATE", (organization_id,),
                    ).fetchone()
                    if org is None:
                        raise HTTPException(404, "조직이 존재하지 않습니다.")
                    if not org[0]:
                        raise HTTPException(409, "비활성 조직입니다.")
                    if not code or not name:
                        raise HTTPException(422, "코드와 이름이 필요합니다.")
                    row = conn.execute(
                        f"INSERT INTO {table}(organization_id,code,name) VALUES (%s,%s,%s) "
                        "RETURNING id,organization_id,code,name,is_active,created_at",
                        (organization_id, code, name),
                    ).fetchone()
                    conn.execute(
                        "INSERT INTO audit_logs(actor_user_id,organization_id,action,target_type,target_id,"
                        "request_id,new_active) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (user[0], organization_id, target_type + ".create", target_type, str(row[0]), request_id, row[4]),
                    )
            except UniqueViolation as exc:
                raise HTTPException(409, "조직 내에 이미 존재하는 코드입니다.") from exc
            response.headers["Cache-Control"] = "no-store"
            return {**dict(zip(("id", "organization_id", "code", "name", "is_active", "created_at"), row)),
                    "request_id": str(request_id)}

    install_scoped_resource("teams", "teams", "team")
    install_scoped_resource("lines", "production_lines", "production_line")
