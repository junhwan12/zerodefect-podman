"""기존 조직·생산 라인에 Lot을 연결한다. 플랫폼 관리 권한은 데이터 읽기 권한이 아니다."""
from uuid import UUID
from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from psycopg.errors import UniqueViolation
from lot_management import one, many, require_lot, describe_lot, nonempty, event


def require_line_manager(conn,line_id,user_id):
    row=one(conn,"""SELECT p.* FROM production_lines p JOIN organizations o ON o.id=p.organization_id
        JOIN organization_memberships m ON m.organization_id=o.id AND m.user_id=%s
        JOIN users u ON u.id=m.user_id WHERE p.id=%s AND p.is_active AND o.is_active
          AND m.is_active AND m.role='MANAGER' AND u.role='admin' FOR SHARE OF p,o,m,u""",(user_id,line_id))
    if not row:raise HTTPException(403,"해당 조직의 생산 라인 관리자 배정이 필요합니다.")
    return row


class LineCreate(BaseModel):
    organization_id:int|None=Field(None,ge=1)
    create_personal_organization:bool=False
    code:str=Field(min_length=1,max_length=64)
    name:str=Field(min_length=1,max_length=160)


class LotLineChange(BaseModel):
    line_id:int|None=Field(None,ge=1)
    revision:int=Field(strict=True,ge=1)


def install_line_routes(app,db,get_current_user):
    @app.get('/production-lines/organizations')
    def organizations(user=Depends(get_current_user)):
        with db.connect_db() as conn:
            return {'items':many(conn,"SELECT o.id,o.code,o.name FROM organizations o JOIN organization_memberships m "
                "ON m.organization_id=o.id JOIN users u ON u.id=m.user_id "
                "WHERE m.user_id=%s AND m.role='MANAGER' AND m.is_active AND o.is_active AND u.role='admin' ORDER BY o.id",(user[0],))}

    @app.post('/production-lines',status_code=201)
    def create(payload:LineCreate,user=Depends(get_current_user)):
        nonempty(payload.code,payload.name)
        try:
            with db.connect_db() as conn:
                organization_id=payload.organization_id
                if organization_id is None:
                    if not payload.create_personal_organization:
                        raise HTTPException(422,'관리 조직을 선택하거나 개인 조직 생성을 명시하세요.')
                    account=one(conn,"SELECT u.id FROM users u JOIN platform_admins p ON p.user_id=u.id "
                                "WHERE u.id=%s AND u.role='admin' AND p.is_active FOR SHARE OF u,p",(user[0],))
                    if not account:raise HTTPException(403,'최초 개인 조직 생성은 플랫폼 관리자가 수행합니다.')
                    code=f'personal-{user[0]}'
                    org=one(conn,'SELECT id FROM organizations WHERE code=%s FOR UPDATE',(code,))
                    if not org:
                        org=one(conn,'INSERT INTO organizations(code,name) VALUES(%s,%s) RETURNING id',(code,'개인 생산 작업장'))
                        conn.execute("INSERT INTO organization_memberships(organization_id,user_id,role) VALUES(%s,%s,'MANAGER')",(org['id'],user[0]))
                    organization_id=org['id']
                manager=one(conn,"SELECT m.organization_id FROM organization_memberships m JOIN organizations o ON o.id=m.organization_id "
                    "JOIN users u ON u.id=m.user_id WHERE m.organization_id=%s AND m.user_id=%s AND m.is_active "
                    "AND o.is_active AND m.role='MANAGER' AND u.role='admin' FOR SHARE OF m,o,u",(organization_id,user[0]))
                if not manager:raise HTTPException(403,'조직 관리자 배정이 필요합니다.')
                line=one(conn,'INSERT INTO production_lines(organization_id,code,name) VALUES(%s,%s,%s) RETURNING *',
                         (organization_id,payload.code.strip(),payload.name.strip()))
                conn.execute("INSERT INTO audit_logs(actor_user_id,organization_id,action,target_type,target_id) "
                             "VALUES(%s,%s,'line.create','production_line',%s)",(user[0],organization_id,str(line['id'])))
                return line
        except UniqueViolation:
            raise HTTPException(409,'중복된 조직 또는 생산 라인 코드입니다. 목록을 새로고침하세요.') from None

    @app.get('/production-lines')
    def overview(after_id:int=Query(0,ge=0),user=Depends(get_current_user)):
        with db.connect_db() as conn:
            lines=many(conn,"""SELECT p.*,o.name AS organization_name,
                EXISTS(SELECT 1 FROM organization_memberships m JOIN users u ON u.id=m.user_id
                  WHERE m.organization_id=p.organization_id AND m.user_id=%s AND m.is_active AND m.role='MANAGER' AND u.role='admin') AS can_manage
                FROM production_lines p JOIN organizations o ON o.id=p.organization_id
                WHERE p.id>%s AND p.is_active AND o.is_active AND (
                  EXISTS(SELECT 1 FROM organization_memberships m WHERE m.organization_id=p.organization_id AND m.user_id=%s AND m.is_active AND m.role='MANAGER')
                  OR EXISTS(SELECT 1 FROM production_lots l LEFT JOIN lot_memberships m ON m.lot_id=l.id AND m.user_id=%s AND m.active
                    WHERE l.line_id=p.id AND (l.owner_id=%s OR m.user_id IS NOT NULL)))
                ORDER BY p.id LIMIT 101""",(user[0],after_id,user[0],user[0],user[0]))
            for line in lines[:100]:
                lots=many(conn,"SELECT l.* FROM production_lots l LEFT JOIN lot_memberships m "
                    "ON m.lot_id=l.id AND m.user_id=%s AND m.active WHERE l.line_id=%s AND (l.owner_id=%s OR m.user_id IS NOT NULL) ORDER BY l.created_at DESC,l.id",(user[0],line['id'],user[0]))
                line['lots']=[describe_lot(conn,lot) for lot in lots]
                counts={key:sum(lot['counts'][key] for lot in line['lots']) for key in ['normal','defect','pending','cancelled','completed','inspected']}
                line['counts']=counts;line['target_count']=sum(lot['target_count'] for lot in line['lots'])
                line['progress_percent']=min(100,round(counts['completed']/line['target_count']*100,1)) if line['target_count'] else 0
            return {'items':lines[:100],'next_after':lines[99]['id'] if len(lines)>100 else None,
                    'scope':'현재 계정에 배정되거나 소유한 Lot 기준 집계'}

    @app.put('/lots/{lot_id}/line')
    def assign(lot_id:UUID,payload:LotLineChange,user=Depends(get_current_user)):
        with db.connect_db() as conn:
            lot=require_lot(conn,lot_id,user[0],manage=True)
            if lot['revision']!=payload.revision or lot['shipment']=='RELEASED':
                raise HTTPException(409,'Lot 상태가 변경됐거나 출하 승인됐습니다.')
            if payload.line_id is not None:require_line_manager(conn,payload.line_id,user[0])
            conn.execute('UPDATE production_lots SET line_id=%s,revision=revision+1,updated_at=now() WHERE id=%s',(payload.line_id,lot_id))
            event(conn,lot_id,user[0],'LINE',old_line=lot['line_id'],new_line=payload.line_id)
            return {'ok':True}
