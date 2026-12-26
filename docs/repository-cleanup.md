# 저장소 정리 기록

기준 커밋: `66d3380236d7eeb3d80852f0bffca342a2e1d146`. 실행 중인 서버 리소스가 아니라 Git의 이전 파일을 정리했다.

## 삭제 근거

| 대상 | 근거 | 유지하는 원본 |
|---|---|---|
| NCR 배포 스크립트·점검 workflow | 현재 Podman DEV와 다른 레지스트리·셀프 호스티드 러너 전용 | 레지스트리 없는 API·Web·MLflow 빌드 |
| infra/service | 이전 NCR 서비스 Compose·Nginx·모니터링·카카오 알림 도구. 현재 DEV 실행은 deploy/podman 기준 | deploy/podman, containers/web |
| infra/mlops/compose 및 DB·백업 도구 | 이전 NCR 스택 전용. SQL 4개는 현재 원본과 바이트가 동일 | deploy/podman/db/init/sql |
| Grafana 대시보드 사본 2개 | admins/backend-flow.json과 바이트 동일. provisioning은 admins/workers 경로만 사용 | dashboards/admins, dashboards/workers |
| console-check 이미지와 check.yaml | 실행 완료 후 삭제한 일회성 시험 Pod 전용 | RBAC와 실제 콘솔 API 빌드 |

## 삭제 파일

- `.github/scripts/deploy_stack.sh`
- `.github/workflows/ncr-check.yaml`
- `.github/workflows/runner-check.yaml`
- `containers/api/Containerfile.console-check`
- `deploy/kubeadm/console/check.yaml`
- `deploy/podman/grafana/dashboards/backend-flow.json`
- `deploy/podman/grafana/dashboards/legacy/backend-flow.json`
- `infra/mlops/.env.example`
- `infra/mlops/backup/pg_backup.sh`
- `infra/mlops/compose.mlops.yaml`
- `infra/mlops/db/001_inference_schema.sql`
- `infra/mlops/db/002_accounts.sql`
- `infra/mlops/db/003_grafana_reader.sql`
- `infra/mlops/db/004_inference_review.sql`
- `infra/mlops/db/README.md`
- `infra/service/README.md`
- `infra/service/compose.service.yaml`
- `infra/service/monitoring/README.md`
- `infra/service/monitoring/grafana/README.md`
- `infra/service/monitoring/grafana/backend_alerts.py`
- `infra/service/monitoring/grafana/dashboards/backend-flow.json`
- `infra/service/monitoring/kakao-relay/.env.example`
- `infra/service/monitoring/kakao-relay/compose.kakao-relay.yaml`
- `infra/service/monitoring/kakao-relay/get_kakao_token.py`
- `infra/service/monitoring/kakao-relay/relay.py`
- `infra/service/monitoring/prometheus/prometheus.yml`
- `infra/service/nginx/default.conf`

## 보존 범위

당시 001~015 DB 마이그레이션, API·Web·모델 코드, 비동기 큐, 기능 테스트, Podman 실행 설정, NFS 자동 검사·LLM 스크립트, MLflow 빌드 입력과 선택적 실험 UI를 보존했다. Jenkins·kind는 외부 참조 여부가 미확인이므로 실습 이력으로 남긴다. GPU 학습 workflow는 삭제하지 않고 실행 파일 경로를 저장소 변수로 분리했다.

## 검증

- 로컬 Python 3.12에서 CI와 같은 requirements-dev.txt를 설치한 뒤 pytest: 95 passed, 13 skipped.
- 생략된 13개는 별도 LOT_TEST_DSN이 필요한 DB 통합 검사다. 이번 정리에서 실행하지 않았다.
- Markdown 로컬 링크, 삭제 파일의 잔여 경로 참조, Git diff 형식을 검사했다.
- 새 이미지 빌드 workflow의 입력 경로와 Containerfile COPY 경로를 확인했다. 실제 이미지 빌드와 GPU·실험 UI 실행은 미검증이다.
- DEV·Kubernetes·NFS·DB·볼륨을 변경하지 않았다.

## 이력 복원

삭제 전 파일은 위 기준 커밋에 보존되어 있다. 필요한 파일만 `git restore --source=<기준 커밋> -- <파일 경로>`로 복원하고 변경을 검토한다. 전체 저장소 reset이나 실행 중인 서비스의 재배포는 필요하지 않다.

## 추가 정리

- 619d893 이후 개인 작업본에서 RabbitMQ 발행·소비 모듈, 비동기 작업 등록·조회 및 동기 작업 예측 API, 전용 패키지와 테스트를 제거했다. 브라우저 검사, NFS 워커, 이미지 저장 모듈 및 SQL 이력은 유지한다.

- 미사용 Streamlit 실험 UI 제거
- 중복 Nginx default.conf 제거
- 불필요한 MLflow .gitkeep 제거
- Nginx 설정 관리 원본은 containers/web/default.conf.template 유지
- 기존 MLflow 및 모델 학습 기능 유지
