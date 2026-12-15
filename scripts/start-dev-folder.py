"""현재 DEV API 설정을 유지하며 입력 폴더 마운트·자동 검사만 활성화한다."""
import argparse,json,os,subprocess
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--input-directory',required=True);p.add_argument('--allow-local',action='store_true');p.add_argument('--deployment-root',default='/opt/bulryangzero-dev');a=p.parse_args()
def output(*cmd):return subprocess.check_output(cmd,text=True)
folder=Path(a.input_directory).resolve()
if not folder.is_dir() or str(folder) in ('/','/root','/var','/opt','/tmp'):raise SystemExit('전용 입력 디렉터리를 지정하세요.')
fs=output('findmnt','-n','-o','FSTYPE','-T',str(folder)).strip()
if fs not in ('nfs','nfs4') and not a.allow_local:raise SystemExit('NFS 마운트가 아닙니다. 로컬 폴더를 의도했다면 --allow-local을 지정하세요.')
info=json.loads(output('podman','inspect','zerodefect-dev-api_api_1'))[0]
mounts={m['Destination']:m['Source'] for m in info['Mounts']}
app_mount=mounts.get('/app')
if not app_mount:
    raise SystemExit('API 컨테이너에 /app 소스 마운트가 없습니다.')
source=Path(app_mount).resolve().parent.parent
if not (source/'deploy/podman/api/compose.source.json').is_file():raise SystemExit('현재 API의 소스 마운트를 확인하세요.')
base=Path(a.deployment_root);env=dict(os.environ,PROJECT_ROOT=str(source),DEV_API_IMAGE=info['Config']['Image'])
if '/etc/console' in mounts:env['CONSOLE_CONFIG_DIR']=mounts['/etc/console']
current=dict(item.split('=',1) for item in info['Config']['Env'] if '=' in item)
env['ZD_CONSOLE_WORKSPACES']=current.get('ZD_CONSOLE_WORKSPACES','{}')
# Preserve the actual running environment, including LLM settings, without printing secrets.
settings={**current,'FOLDER_WATCH_ENABLED':'true','FOLDER_INPUT_ROOT':'/folder-input'}
config={'services':{'api':{'environment':settings,'volumes':[str(folder)+':/folder-input:rw']}}}
state=Path('/opt/zerodefect-folder');state.mkdir(mode=0o700,exist_ok=True)
path=state/'compose.folder.json';fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
with os.fdopen(fd,'w') as f:json.dump(config,f,ensure_ascii=False,indent=2);f.write('\n')
os.chmod(path,0o600)
subprocess.run(['podman','compose','--env-file',str(base/'db/.env'),'-f',str(base/'api/compose.yaml'),'-f',str(source/'deploy/podman/api/compose.source.json'),'-f',str(path),'up','-d','--no-deps','api'],env=env,cwd=base/'api',check=True)
subprocess.run(['podman','exec','zerodefect-dev-api_api_1','python','-c',"import os; assert os.path.isdir('/folder-input') and os.access('/folder-input',os.W_OK), '입력 루트 쓰기 권한을 확인하세요.'"],check=True)
print('자동 검사 활성화. 웹 Lot 상세에서 입력 폴더를 등록하세요.')
print('호스트 입력 루트:',folder,'/ 파일시스템:',fs)
print('실제 NFS 수집·모델 결과는 파일 투입 후 확인해야 합니다.')
