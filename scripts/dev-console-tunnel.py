"""허용된 SSH 경로로 DEV Podman 네트워크에서 K8s API 접근. 원래 6443 경로의 수정은 아님."""
import argparse,base64,datetime,ipaddress,json,os,subprocess
from pathlib import Path
from urllib.parse import urlsplit
p=argparse.ArgumentParser()
p.add_argument('--ssh-target',required=True,help='기존 control-plane SSH 계정@주소')
p.add_argument('--ssh-port',type=int,default=22)
p.add_argument('--network',default='zerodefect-dev-net')
p.add_argument('--local-port',type=int,default=16443)
p.add_argument('--config-directory',default='/opt/zerodefect-console')
p.add_argument('--tls-server-name',required=True,help='Kubernetes 인증서 SAN의 IP/DNS')
a=p.parse_args()
if a.ssh_target.startswith('-') or not 1<=a.ssh_port<=65535 or not 1024<=a.local_port<=65535:
    raise SystemExit('SSH 대상·포트를 확인하세요.')
network=json.loads(subprocess.check_output(['podman','network','inspect',a.network],text=True))[0]
gateway=network['subnets'][0]['gateway'];ipaddress.ip_address(gateway)
ssh=['ssh','-p',str(a.ssh_port),'-o','ExitOnForwardFailure=yes','-o','ServerAliveInterval=30','-o','ServerAliveCountMax=3',a.ssh_target]
remote=r'''
import json,subprocess
command=['kubectl','--kubeconfig=/etc/kubernetes/admin.conf','-n','zerodefect']
ca=json.loads(subprocess.check_output(command+['get','configmap','kube-root-ca.crt','-o','json'],text=True))['data']['ca.crt']
token=subprocess.check_output(command+['create','token','workspace-console','--duration=8h'],text=True).strip()
print(json.dumps({'ca':ca,'token':token}))
'''
credentials=json.loads(subprocess.check_output(ssh+['sudo -n python3 -'],input=remote,text=True))
config={'apiVersion':'v1','kind':'Config','clusters':[{'name':'personal','cluster':{
    'server':f'https://{gateway}:{a.local_port}','tls-server-name':a.tls_server_name,
    'certificate-authority-data':base64.b64encode(credentials['ca'].encode()).decode()}}],
    'users':[{'name':'console','user':{'token':credentials['token']}}],
    'contexts':[{'name':'console','context':{'cluster':'personal','user':'console','namespace':'zerodefect'}}],
    'current-context':'console'}
directory=Path(a.config_directory);directory.mkdir(parents=True,exist_ok=True);os.chmod(directory,0o700)
path=directory/'kubeconfig.new'
fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
with os.fdopen(fd,'w') as file:json.dump(config,file)
os.chmod(path,0o600);os.replace(path,directory/'kubeconfig')
try:
    token_data=credentials['token'].split('.')[1];token_data+='='*(-len(token_data)%4)
    expiry=json.loads(base64.urlsafe_b64decode(token_data))['exp']
    print('발급 토큰 만료 시각(UTC):',datetime.datetime.fromtimestamp(expiry,datetime.timezone.utc).isoformat(),flush=True)
except (ValueError,KeyError,IndexError):print('토큰 만료 시각은 발급 정책을 확인하세요.',flush=True)
print(f'Podman 내부 게이트웨이 {gateway}:{a.local_port}에만 터널을 엽니다. 이 터미널을 유지하세요.',flush=True)
subprocess.run(ssh[:-1]+['-N','-T','-L',f'{gateway}:{a.local_port}:127.0.0.1:6443',a.ssh_target],check=True)
