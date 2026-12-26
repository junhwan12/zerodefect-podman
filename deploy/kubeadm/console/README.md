# DEV 인프라 조회 인증 복구

## Control Plane에서 기존 바인딩 확인

저장소 루트에서 실행한다. 서버 주소와 클러스터가 DEV 대상인지 확인한다.
관리자 kubeconfig는 Control Plane에만 둔다.

```bash
ctx=kubernetes-admin@kubernetes
sa=system:serviceaccount:zerodefect:workspace-console
kubectl --context "$ctx" cluster-info
kubectl --context "$ctx" -n zerodefect get sa workspace-console
kubectl --context "$ctx" -n zerodefect get role,rolebinding workspace-console-reader -o yaml
for resource in deployments.apps pods services persistentvolumeclaims events; do
  kubectl --context "$ctx" auth can-i list "$resource" --as="$sa" -n zerodefect
done
kubectl --context "$ctx" auth can-i list nodes --as="$sa"
kubectl --context "$ctx" auth can-i list secrets --as="$sa" -n zerodefect
kubectl --context "$ctx" auth can-i delete pods --as="$sa" -n zerodefect
```

기본 네 종류의 list 허용과 마지막 두 검사 거부를 확인한다. 누락된 경우
`kubectl --context "$ctx" diff -f deploy/kubeadm/console/rbac.yaml`로 차이를 검토하고
필요한 경우에만 같은 경로로 apply 한다. 401은 토큰 갱신 대상이다.
403일 때 해당 리소스 바인딩을 점검한다.

이벤트가 필요하면 기존 Role의 core 리소스 목록에 events만 추가한다.
Node는 클러스터 전체에 해당하므로 별도 승인 시에만 아래 두 객체를 생성한다.
기본 Role에는 쓰기 권한이나 Secret 접근을 추가하지 않는다.

```bash
kubectl --context "$ctx" create clusterrole workspace-console-nodes --verb=list --resource=nodes
kubectl --context "$ctx" create clusterrolebinding workspace-console-nodes \
  --clusterrole=workspace-console-nodes --serviceaccount=zerodefect:workspace-console
```

## 단기 토큰 교체

Control Plane에서 셸 추적을 끄고 보호된 임시 파일에만 발급한다.

```bash
set +x
umask 077
tokenfile=$(mktemp "$HOME/workspace-console.XXXXXXXX")
kubectl --context "$ctx" -n zerodefect create token workspace-console --duration=8h >"$tokenfile" && test -s "$tokenfile" && printf '%s\n' "$tokenfile"
```

MobaXterm의 SFTP로 출력된 경로의 파일을 DEV 사용자 홈의 비공개 디렉터리에
workspace-console.token 이름으로 전송한다. 터미널이나 클립보드에 내용을 표시하지 않는다.
전송 후 Control Plane에서 `rm -- "$tokenfile"`을 실행하고 중간 복사본을 삭제한다.
DEV의 해당 디렉터리에서 다음을 실행한다. 스크립트는 기존 JSON kubeconfig의
서버와 CA를 보존하고 후보 파일로 기본 네 종류의 조회가 성공할 때만 교체한다.
실패 시 기존 파일을 유지하며 /run의 후보 토큰은 재시도 후 삭제한다.

```bash
sudo install -m 600 -o root -g root workspace-console.token /run/workspace-console.token &&
  rm -- workspace-console.token
sudo python3 /root/zerodefect-refactor/deploy/kubeadm/console/rotate_dev.py
sudo podman exec zerodefect-dev-api_api_1 sh -c '
  for kind in deployments pods services persistentvolumeclaims nodes events; do
    kubectl --kubeconfig /etc/console/kubeconfig --context console -n zerodefect get "$kind" -o name --request-timeout=5s
  done'
```

관리자 로그인 후 개발자 도구에서 /api/admin/workspaces 및
/api/admin/workspaces/personal/status 응답 200을 확인한다. 일반 계정은 403,
앱 세션이 없으면 401이어야 한다. Kubernetes 인증 실패는 앱에서 502로 전달한다.
Node 또는 이벤트 list가 거부돼도 기본 목록은 표시된다.


## 갱신 주기

8시간 토큰은 6시간마다 발급과 교체를 반복한다. 서버가 더 짧게 발급하면
실제 수명의 75% 시점에 갱신한다. 교체 성공 시 출력되는 UTC 만료 시각을
운영 기록에 남기고 만료 1시간 전까지 성공 기록이 없으면 담당자에게 알린다.
자동화할 경우 Control Plane의 승인된 작업이 발급하고 보안 전달 경로로 DEV에
전달한다. DEV에 관리자 자격증명이나 토큰 발급 권한을 부여하지 않는다.
이 절차 자체는 예약 작업을 설치하지 않는다.
