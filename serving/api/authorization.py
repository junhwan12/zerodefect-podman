"""Tenant-scoped authorization primitives; no legacy-role privilege inheritance.

Call with a session-authenticated user ID and server-loaded resource metadata.
A scope is a point-in-time snapshot, not a reusable session credential.
"""
from dataclasses import dataclass
from typing import Optional, FrozenSet


@dataclass(frozen=True)
class Scope:
    user_id: int
    organization_id: Optional[int] = None
    role: Optional[str] = None
    platform_admin: bool = False
    team_ids: FrozenSet[int] = frozenset()
    line_ids: FrozenSet[int] = frozenset()


@dataclass(frozen=True)
class Resource:
    organization_id: int
    owner_id: int
    team_id: Optional[int] = None
    line_id: Optional[int] = None
    visibility: str = "PRIVATE"


# One statement: organization, membership and assignment activity are evaluated
# in the same DB snapshot. No legacy users.role fallback.
SCOPE_SQL = """
SELECT EXISTS (SELECT 1 FROM platform_admins p
               WHERE p.user_id = u.id AND p.is_active),
       m.role,
       ARRAY(SELECT tm.team_id FROM team_memberships tm
             JOIN teams t ON (t.organization_id,t.id) = (tm.organization_id,tm.team_id)
             WHERE tm.organization_id = m.organization_id AND tm.user_id = u.id
               AND tm.is_active AND t.is_active),
       ARRAY(SELECT lm.line_id FROM line_memberships lm
             JOIN production_lines l ON (l.organization_id,l.id) = (lm.organization_id,lm.line_id)
             WHERE lm.organization_id = m.organization_id AND lm.user_id = u.id
               AND lm.is_active AND l.is_active)
FROM users u
LEFT JOIN organization_memberships m ON m.user_id = u.id
    AND m.organization_id = %s AND m.is_active
    AND EXISTS (SELECT 1 FROM organizations o WHERE o.id=m.organization_id AND o.is_active)
WHERE u.id = %s
"""


def load_scope(conn, user_id: int, organization_id: Optional[int] = None) -> Scope:
    row = conn.execute(SCOPE_SQL, (organization_id, user_id)).fetchone()
    if row is None:
        return Scope(user_id)
    platform, role, teams, lines = row
    if role not in ("USER", "MANAGER"):
        return Scope(user_id, platform_admin=bool(platform))
    return Scope(user_id, organization_id, role, bool(platform), frozenset(teams), frozenset(lines))


def _same_tenant(scope: Scope, resource: Resource) -> bool:
    return (scope.role in ("USER", "MANAGER") and scope.organization_id is not None
            and scope.organization_id == resource.organization_id)


def _assigned(scope: Scope, resource: Resource) -> bool:
    # For a record with both scopes, require both assignments; never widen scope.
    return ((resource.team_id is not None or resource.line_id is not None)
            and (resource.team_id is None or resource.team_id in scope.team_ids)
            and (resource.line_id is None or resource.line_id in scope.line_ids))


def allows(scope: Scope, action: str, resource: Optional[Resource] = None) -> bool:
    """Default deny. Platform management is not business-data read permission.

    Only these explicitly modeled read actions are supported in this phase.
    Resource metadata must come from trusted persisted data, not a request body.
    List queries must also enforce tenant/visibility filters in SQL.
    """
    if action == "platform.manage":
        return resource is None and scope.platform_admin
    if resource is None or not _same_tenant(scope, resource):
        return False
    owner = scope.user_id == resource.owner_id
    if action == "chat.read":
        visibility = resource.visibility
        if visibility not in ("PRIVATE", "MANAGER", "LINE", "TEAM", "ORGANIZATION"):
            return False
        if visibility == "LINE" and resource.line_id is None:
            return False
        if visibility == "TEAM" and resource.team_id is None:
            return False
        if owner:
            return True
        if visibility == "PRIVATE":
            return False
        if visibility == "MANAGER":
            return scope.role == "MANAGER" and _assigned(scope, resource)
        if visibility == "LINE":
            return resource.line_id in scope.line_ids
        if visibility == "TEAM":
            return resource.team_id in scope.team_ids
        return visibility == "ORGANIZATION"
    if action == "inspection.read" or action == "work_log.official.read":
        # Official data: explicit line assignment, plus team if one is recorded.
        return (resource.line_id is not None and _assigned(scope, resource)
                and (owner or scope.role == "MANAGER"))
    return False
