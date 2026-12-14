"""Read-only platform console. Only server-configured workspaces are visible."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from fastapi import Depends, HTTPException, Response


def workspace_catalog():
    try:
        items = json.loads(os.getenv('ZD_CONSOLE_WORKSPACES', '{}'))
        if not isinstance(items, dict):
            raise ValueError()
        for name, ns in items.items():
            if (not isinstance(name, str) or not isinstance(ns, str)
                or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}', name)
                or not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', ns)):
                raise ValueError()
        return items
    except (ValueError, TypeError):
        raise HTTPException(503, '작업장 등록 설정을 확인하세요.') from None


def collect_status(namespace):
    binary = shutil.which('kubectl')
    config = os.getenv('ZD_CONSOLE_KUBECONFIG', '')
    context = os.getenv('ZD_CONSOLE_CONTEXT', '')
    if not binary or not config or not context or not Path(config).is_file():
        raise HTTPException(503, '작업장 조회 연결이 설정되지 않았습니다.')
    result = {}
    try:
        for resource in ('deployments', 'pods', 'services', 'persistentvolumeclaims'):
            run = subprocess.run(
                [binary, '--kubeconfig', config, '--context', context,
                 '--namespace', namespace, '--request-timeout=5s',
                 'get', resource, '-o', 'json'],
                capture_output=True, text=True, timeout=8, check=False,
            )
            if run.returncode:
                raise HTTPException(502, '클러스터 연결 또는 조회 권한을 확인하세요.')
            payload = json.loads(run.stdout)
            rows = []
            for item in payload['items']:
                spec, status = item.get('spec', {}), item.get('status', {})
                row = {'name': item['metadata']['name']}
                if resource == 'deployments':
                    row.update(desired=spec.get('replicas', 1), ready=status.get('readyReplicas', 0))
                elif resource == 'pods':
                    states = status.get('containerStatuses', [])
                    row.update(phase=status.get('phase', 'Unknown'),
                               ready=sum(bool(x.get('ready')) for x in states),
                               containers=len(spec.get('containers', [])),
                               restarts=sum(x.get('restartCount', 0) for x in states))
                elif resource == 'services':
                    row.update(type=spec.get('type', 'ClusterIP'))
                else:
                    row.update(phase=status.get('phase', 'Unknown'),
                               capacity=status.get('capacity', {}).get('storage'))
                rows.append(row)
            result[resource] = rows
    except subprocess.TimeoutExpired:
        raise HTTPException(504, '작업장 조회 시간이 초과됐습니다.') from None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(502, '클러스터 응답을 확인할 수 없습니다.') from None
    return result


def install_workspace_routes(app, db, get_current_user, require_platform):
    def platform_user(user=Depends(get_current_user)):
        with db.connect_db() as conn, conn.transaction():
            require_platform(conn, user[0])
        return user

    @app.get('/admin/workspaces', dependencies=[Depends(platform_user)])
    def list_workspaces(response: Response):
        response.headers['Cache-Control'] = 'no-store'
        return {'items': [{'id': key, 'namespace': ns}
                          for key, ns in workspace_catalog().items()]}

    @app.get('/admin/workspaces/{workspace_id}/status', dependencies=[Depends(platform_user)])
    def workspace_status(workspace_id: str, response: Response):
        namespace = workspace_catalog().get(workspace_id)
        if namespace is None:
            raise HTTPException(404, '등록된 작업장이 없습니다.')
        response.headers['Cache-Control'] = 'no-store'
        return {'id': workspace_id, 'namespace': namespace,
                'resources': collect_status(namespace)}
