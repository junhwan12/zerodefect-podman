"""Validate a protected workspace-console token against DEV before atomic install."""
import base64
import datetime
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time

CONFIG = Path('/opt/zerodefect-console/kubeconfig')
TOKEN = Path('/run/workspace-console.token')
API = 'zerodefect-dev-api_api_1'


def rotate():
    with os.fdopen(os.open(TOKEN, os.O_RDONLY | os.O_NOFOLLOW)) as source:
        info = os.fstat(source.fileno())
        if info.st_uid or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
            raise SystemExit('root 소유의 0600 일반 파일이 필요합니다.')
        token = source.read().strip()
    try:
        _, payload, _ = token.split('.')
        claims = json.loads(base64.urlsafe_b64decode(payload + '==='))
        expires = int(claims['exp'])
        if claims['sub'] != 'system:serviceaccount:zerodefect:workspace-console' or expires <= time.time():
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise SystemExit('서비스 계정과 유효 기간을 확인하세요.') from None
    config = json.loads(CONFIG.read_text())
    user, = config['users']
    if user['name'] != 'console' or set(user['user']) != {'token'}:
        raise SystemExit('DEV console 설정을 확인하세요.')
    user['user']['token'] = token
    with tempfile.NamedTemporaryFile('w', dir=CONFIG.parent, delete=False) as output:
        candidate = Path(output.name)
        try:
            json.dump(config, output)
            output.flush()
            if 'security.selinux' in os.listxattr(CONFIG):
                os.setxattr(candidate, 'security.selinux', os.getxattr(CONFIG, 'security.selinux'))
            for kind in ('deployments', 'pods', 'services', 'persistentvolumeclaims'):
                subprocess.run(['podman', 'exec', API, 'kubectl', '--context', 'console',
                                '--kubeconfig', '/etc/console/' + candidate.name,
                                '--request-timeout=5s', '-n', 'zerodefect', 'get', kind, '-o', 'name'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=True)
                print(kind, 'OK')
            os.replace(candidate, CONFIG)
        finally:
            candidate.unlink(missing_ok=True)
    TOKEN.unlink()
    print('expires UTC', datetime.datetime.fromtimestamp(expires, datetime.timezone.utc).isoformat())


if __name__ == '__main__':
    rotate()
