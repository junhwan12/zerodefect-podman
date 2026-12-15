"""DEV에 CPU Ollama를 구성하고 기존 API/Web Compose에 연결한다. 백업·커밋 없음."""
import argparse,json,os,re,shutil,subprocess,time
from pathlib import Path
p=argparse.ArgumentParser()
p.add_argument('--repository',default=str(Path(__file__).resolve().parents[1]))
p.add_argument('--deployment-root',default='/opt/bulryangzero-dev')
p.add_argument('--state-directory',default='/opt/zerodefect-llm')
p.add_argument('--network',default='zerodefect-dev-net')
p.add_argument('--image',default='docker.io/ollama/ollama:latest')
p.add_argument('--model',default='qwen2.5:1.5b')
p.add_argument('--allow-low-memory',action='store_true')
a=p.parse_args();root=Path(a.repository).resolve();deploy=Path(a.deployment_root);state=Path(a.state_directory)
if not re.fullmatch(r'[A-Za-z0-9_./:-]+',a.model):raise SystemExit('모델 이름 형식을 확인하세요.')
def run(*args,**kwargs):return subprocess.run(list(args),check=True,**kwargs)
def capture(*args):return subprocess.check_output(list(args),text=True)
if not (deploy/'db/.env').is_file():raise SystemExit('기존 DEV DB 환경 파일이 없습니다.')
for path in [deploy/'api/compose.yaml',deploy/'web/compose.yaml',root/'deploy/podman/api/compose.source.json',root/'deploy/podman/web/compose.source.json']:
    if not path.is_file():raise SystemExit(f'기존 DEV 소스 연결 설정이 필요합니다: {path}')
run('podman','network','exists',a.network)
meminfo=dict(line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines())
available=int(meminfo['MemAvailable'].split()[0])*1024
info=json.loads(capture('podman','info','--format','json'))
space=shutil.disk_usage(info['store']['graphRoot']).free
print(f'여유 메모리 {available/2**30:.1f} GiB / 컨테이너 저장소 여유 {space/2**30:.1f} GiB',flush=True)
if available<3*2**30 and not a.allow_low_memory:
    raise SystemExit('사용 가능한 메모리가 3 GiB 미만입니다. 자원을 확보하거나 더 작은 모델과 --allow-low-memory를 명시하세요.')
if space<6*2**30:raise SystemExit('컨테이너 저장소 여유 공간이 6 GiB 미만입니다. 이미지/모델을 임의 삭제하지 않고 중단합니다.')
run('podman','pull',a.image)
image_info=json.loads(capture('podman','image','inspect',a.image))[0]
digests=image_info.get('RepoDigests',[])
if not digests:raise SystemExit('이미지 digest를 확인할 수 없어 실행하지 않았습니다.')
env=dict(os.environ,PROJECT_ROOT=str(root),DEV_NETWORK=a.network,OLLAMA_IMAGE=digests[0],LLM_MODEL=a.model)
state.mkdir(parents=True,exist_ok=True);os.chmod(state,0o700)
runtime=state/'runtime.env'
runtime.write_text('OLLAMA_IMAGE='+digests[0]+'\nLLM_MODEL='+a.model+'\nDEV_NETWORK='+a.network+'\n')
os.chmod(runtime,0o600)
run('podman','compose','--env-file',str(runtime),'-f',str(root/'deploy/podman/llm/compose.yaml'),'up','-d','ollama',env=env)
for _ in range(30):
    result=subprocess.run(['podman','exec','zerodefect-llm','ollama','list'],capture_output=True)
    if result.returncode==0:break
    time.sleep(1)
else:raise SystemExit('Ollama 시작을 확인하지 못했습니다. podman logs zerodefect-llm을 확인하세요.')
run('podman','exec','zerodefect-llm','ollama','pull',a.model)
api=json.loads(capture('podman','inspect','zerodefect-dev-api_api_1'))[0]
current=dict(value.split('=',1) for value in api['Config'].get('Env',[]) if '=' in value)
env['ZD_CONSOLE_WORKSPACES']=current.get('ZD_CONSOLE_WORKSPACES','{}')
console=next((mount['Source'] for mount in api.get('Mounts',[]) if mount['Destination']=='/etc/console'),'/opt/zerodefect-console')
env['CONSOLE_CONFIG_DIR']=console
env['DEV_API_IMAGE']=api.get('ImageName') or api['Config']['Image']
folder_args=['-f','/opt/zerodefect-folder/compose.folder.json'] if Path('/opt/zerodefect-folder/compose.folder.json').is_file() else []
run('podman','compose','--env-file',str(deploy/'db/.env'),'-f',str(deploy/'api/compose.yaml'),'-f',str(root/'deploy/podman/api/compose.source.json'),*folder_args,'-f',str(root/'deploy/podman/api/compose.llm.json'),'up','-d','--no-deps','api',env=env)
run('podman','compose','-f',str(deploy/'web/compose.yaml'),'-f',str(root/'deploy/podman/web/compose.source.json'),'-f',str(root/'deploy/podman/web/compose.llm.json'),'up','-d','--no-deps','web',env=env)
print('LLM 연결 구성 완료. 모델 다운로드는 완료됐으며 실제 한국어 질의의 지연·품질은 웹에서 확인하세요.')
print('실행 이미지:',digests[0]);print('모델:',a.model)
