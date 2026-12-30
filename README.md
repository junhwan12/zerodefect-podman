# ZeroDefect Infrastructure

생산 라인 이미지를 검사하고 작업자가 AI 판정을 검토하는 웹 서비스입니다. Nginx가 화면과 API 요청을 연결하고 FastAPI가 모델을 호출해 검사 이력을 PostgreSQL에 저장합니다.

이 저장소는 팀 서비스의 개인 인프라 실습 버전입니다. **화면 미리보기와 단위 테스트**는 로컬에서 진행할 수 있습니다. 실제 검사는 DB와 등록 모델이 필요합니다.

<a id="quickstart"></a>

## 빠른 시작

```bash
git clone https://github.com/junhwan12/zerodefect-podman.git
cd zerodefect-podman
python3 -m http.server 18081 --bind 127.0.0.1 --directory serving/web
```

[검사 화면 열기](http://127.0.0.1:18081/zerodefect-ui.html) · 정적 파일만 제공합니다. 로그인과 검사는 동작하지 않으며 세션 확인 오류가 표시될 수 있습니다. 서버는 Ctrl+C로 종료합니다.

## 코드 구조

| 확인 대상 | 코드와 설정 |
|---|---|
| API 진입점·로그인·현재 사용자 응답 | [main.py](serving/api/main.py) |
| 세션·비밀번호 처리 | [auth.py](serving/api/auth.py) |
| 플랫폼 관리자 검사 | [admin_management.py](serving/api/admin_management.py), [authorization.py](serving/api/authorization.py) |
| 작업장 목록·Kubernetes 상태 조회 | [workspace_console.py](serving/api/workspace_console.py) |
| 웹 화면·메뉴 권한·작업장 조회 | [HTML](serving/web/zerodefect-ui.html), [session.js](serving/web/assets/zerodefect-ui/session.js) |
| Kubernetes 최소 조회 권한 | [rbac.yaml](deploy/kubeadm/console/rbac.yaml) |
| 컨테이너 빌드 | [기본 API](containers/api/Containerfile), [콘솔 API](containers/api/Containerfile.console), [Web](containers/web/Containerfile) |
| 자동 검사 | [CI 설정](.github/workflows/ci.yaml), [테스트](tests/) |

작업장 조회는 브라우저 → Nginx `/api/` → FastAPI 세션 확인 → 활성 플랫폼 관리자 검사 → 서버에 등록된 namespace → Kubernetes 조회 순서다. 브라우저의 메뉴 숨김과 별도로 서버가 모든 콘솔 요청을 검사한다.

## 테스트

Python 3.11과 가상환경을 사용한다. 아래는 Linux 명령이며 전체 서비스를 기동하지 않는다.

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
PYTHONPATH="$PWD/serving/api" python -m pytest -q
```

테스트 통과는 실제 DB·모델·Kubernetes·브라우저 통합 성공을 의미하지 않는다. 셸 기반 DB 통합 시험은 별도의 컨테이너와 선행 설정이 필요하다.

## 전체 서비스 실행

[Podman 실행 가이드](deploy/podman/README.md)에 따라 DB와 MLflow를 준비한 후 API와 웹을 연결합니다. 기본 Compose에는 작업장 조회용 콘솔 설정이 포함되지 않습니다.

먼저 가이드의 이미지 빌드와 환경변수 설정을 완료하세요. 예시 주소와 비밀번호를 교체하고 기존 배포와 이름이 충돌하지 않는지 확인합니다. 각 명령은 `deploy/podman/` 아래 해당 디렉터리에서 이전 서비스가 준비된 뒤 실행합니다.

| 순서 | 디렉터리 | 명령 |
| --- | --- | --- |
| 1 | db | `podman compose --env-file .env -f compose.yaml up -d` |
| 2 | mlflow | `podman compose --env-file ../db/.env -f compose.yaml up -d` |
| 3 | api | `podman compose --env-file ../db/.env -f compose.yaml up -d` |
| 4 | monitoring | `podman compose -f compose.yaml up -d` |
| 5 | grafana | `podman compose --env-file .env -f compose.yaml up -d` |
| 6 | web | `podman compose -f compose.yaml up -d` |

### 로그인·검사·작업장 조회 준비

전체 실행에는 다음 항목이 선행돼야 한다.

| 항목 | 필요한 준비 |
|---|---|
| PostgreSQL | DB·계정·스키마·마이그레이션. 기존 DB에는 초기화 스크립트가 자동 재적용되지 않음 |
| 로그인 계정 | 실제 서비스 계정과 비밀번호. 소스에 기본 비밀번호를 제공하지 않음 |
| 플랫폼 관리자 | 대상 계정의 활성 `platform_admins` 등록. 기존 `users.role=admin`만으로 콘솔 권한이 생기지 않음 |
| 모델 추론 | MLflow 서버, 등록 모델, 아티팩트 및 정확한 모델 URI |
| 작업장 조회 | 접근 가능한 Kubernetes, 조회 전용 RBAC, kubeconfig·CA·토큰의 안전한 마운트 |
| Web | `/api/` 프록시와 API 연결 주소. 원격 사용은 HTTPS와 Secure 쿠키 동작 확인 |
| Grafana | 별도 Grafana 서버와 `/grafana/` 인증 프록시 |
| 데이터 보존 | 모델·DB·검사 이미지 백업. clone만으로 복구되지 않음 |

| 환경변수 | 의미 |
|---|---|
| `INFERENCE_DB_HOST/PORT/NAME/USER/PASSWORD` | API가 사용하는 실제 PostgreSQL 연결 |
| `MLFLOW_TRACKING_URI` | MLflow 연결 주소 |
| `MODEL_URI`, `CLASSIFIER_MODEL_URI` | 탐지·분류 모델 URI |
| `MODEL_CACHE_DIR` | 실행 UID가 쓸 수 있는 모델 캐시 경로 |
| `ZD_CONSOLE_WORKSPACES` | 서버에서 관리하는 작업장 ID와 namespace 매핑. 예시 `{"personal":"zerodefect"}` |
| `ZD_CONSOLE_KUBECONFIG` | 컨테이너에 마운트한 kubeconfig 경로 |
| `ZD_CONSOLE_CONTEXT` | 해당 kubeconfig의 context 이름 |
| `WEB_API_UPSTREAM` | Web 템플릿에서 사용할 API 주소 |
| `WEB_DNS_RESOLVER` | Web 실행 네트워크에서 접근 가능한 DNS |
| `WEB_GRAFANA_UPSTREAM` | Web 템플릿에서 사용할 Grafana 주소 |

[Podman 구성 가이드](deploy/podman/README.md)의 준비·기동 순서를 함께 확인한다. 공개 사본의 `192.0.2.*`, `example.invalid` 등은 예시값이다. 실제 네트워크·DNS·이미지 주소로 바꾸기 전에는 그대로 실행하지 않는다. 현재 Podman Compose는 기본 API 이미지와 기존 설정을 사용하며, 콘솔 API 이미지·연결 변수·인증 볼륨을 자동 구성하지 않는다.

[RBAC](deploy/kubeadm/console/rbac.yaml)는 등록 namespace의 Deployment·Pod·Service·PVC 조회만 허용한다. 이전 일회성 시험 Pod와 시험용 이미지는 제거했다. 실제 API 컨테이너에 `kubectl`과 조회 전용 kubeconfig·CA·토큰을 준비한다. 관리자 kubeconfig나 토큰을 Git에 넣지 않는다. 실제 DEV에서는 컨테이너에서 `get deployments` 조회 성공을 확인했으며, 이 사실이 다른 환경의 연결까지 보장하지는 않는다.

### 7. 이번에 실제 확인한 범위

PR #4까지의 콘솔 변경은 별도 시험 API·기존 DB·Kubernetes를 연결해 확인했다.

| 검증 | 결과 |
|---|---|
| 미로그인 콘솔 요청 | 401 |
| 작업자 로그인·관리자 여부 | 로그인 성공, `platform_admin=false` |
| 작업자 콘솔 접근 | 403 |
| 관리자 로그인·관리자 여부 | `platform_admin=true` |
| 관리자 작업장 목록·자원 조회 | 200, Deployment·Pod·Service·PVC 표시 |
| 로그아웃한 세션 재사용 | 401 |
| 브라우저 | 관리자 메뉴 표시·조회, 작업자 메뉴 숨김, 탭 재조회·새로고침 확인 |
| Kubernetes 권한 | 등록 namespace의 조회 허용, Secret·다른 namespace 조회 거부 |
| CI | 테스트·API 빌드 성공. 배포 작업은 건너뜀 |

시험 API는 `uvicorn main:app --host 127.0.0.1 --port 8000 --lifespan off`로 모델 초기화를 생략했다. 이 명령은 인증·콘솔 시험용이며 정상 추론 서비스 실행 명령이 아니다. 시험 Web은 정적 파일과 API 프록시만 제공했으므로 모델 준비 오류와 Grafana 404가 관찰됐다. 이를 전체 서비스 회귀 검증 통과로 기록하지 않는다.

현재 시험 구성은 기존 환경의 별도 Pod와 SSH 터널에 의존한다. Git에 단일 실행 명령이나 전체 시험 환경 자동 구성 파일이 제공된 상태는 아니다. 새 환경의 재현 완료 기준은 빈 DB 구축·관리자 생성·모델 복원·검사 결과 저장·콘솔 조회·백업 복구까지 별도로 검증하는 것이다.

남은 작업은 콘솔 운영 배포, 예외 상황의 브라우저 검증, 전체 서비스 회귀·재구축 자동화다. 작업장 생성·재생성·재배포, 야간모드, LLM 연결은 이번 PR의 완료 범위에 포함되지 않는다.

## 개인 인프라 구성

![kind 배포 실습과 kubeadm 클러스터 구성](docs/zerodefect-kubeadm.png)

**아직 검증하지 않은 것:** 워커 장애 시 자동 복구, 이미지·모델 파일을 포함한 전체 복구, 빈 환경에서의 재구축. CI는 테스트와 이미지 빌드까지만 하며 자동 배포는 하지 않습니다.

<details>
<summary>소스 갱신과 환경별 실행 안내</summary>

### 2. 소스 내려받기

Git이 설치된 터미널에서 실행한다.

```bash
git clone https://github.com/junhwan12/zerodefect-podman.git
cd zerodefect-podman
git switch main
git log -3 --oneline
```

이미 clone했다면 작업 내용을 먼저 확인하고 갱신한다.

```bash
git status -sb
git fetch origin
git switch main
git merge --ff-only origin/main
```

이 예시의 원격 이름은 새 clone의 기본값인 `origin`이다. 기존 작업본에서 `github` 등의 이름을 사용한다면 `git remote -v`로 확인해 맞춘다. 미커밋 변경이 있으면 먼저 별도로 보존한다.

### 3. 정적 화면만 열기

Python 3가 있는 개인 PC에서 저장소 루트 기준으로 실행한다.

```bash
python3 -m http.server 18081 --bind 127.0.0.1 --directory serving/web
```

Windows에서 `python3` 명령이 없다면 설치된 Python 실행 명령인 `py -3` 또는 `python`으로 바꾼다.

브라우저에서 [정적 화면](http://localhost:18081/zerodefect-ui.html)을 연다. 이 서버는 HTML·CSS·JavaScript만 제공한다. `/api/` 프록시가 없으므로 로그인·검사·작업장 조회는 동작하지 않으며, 로그인 상태 확인 오류가 표시될 수 있다. 기능 시험은 아래 서비스 연결이 필요하다.

### 5. API·Web 이미지 빌드

Podman과 이미지·패키지 다운로드 연결이 필요하다. 저장소 루트에서 실행한다.

```bash
podman build -f containers/api/Containerfile \
  -t localhost/ksdd2/api:v5 serving/api

podman build -f containers/api/Containerfile.console \
  --build-arg API_BASE=localhost/ksdd2/api:v5 \
  -t localhost/ksdd2/api:console-local .

podman build -f containers/web/Containerfile \
  -t localhost/ksdd2/web:v3 .
```

기본 API는 Python·PyTorch·MLflow 등의 의존성을 설치한다. 콘솔 API는 기본 이미지에 `kubectl`과 UID/GID 10001 사용자를 추가한다. 첫 빌드에는 다운로드 시간과 디스크 공간이 필요하다. 위 명령은 현재 파일의 빌드 컨텍스트에 맞춘 절차이며, 빈 새 환경에서 전체 스택을 재구축하는 검증은 아직 완료하지 않았다.

</details>

## 실습 기록

- **접속 복구** · 이전 kind 환경을 가리키던 HAProxy의 전달 대상을 변경해 HTTP와 HTTPS 모두 200 응답을 확인했습니다.

<details>
<summary>해결한 문제와 관련 코드</summary>

## 해결한 문제

| 문제 | 해결 | 코드 |
|---|---|---|
| API가 재시작되거나 여러 개 떠 있으면 같은 파일이 중복 저장될 수 있음 | 폴더·파일명·내용 해시로 작업을 식별하고, advisory lock과 유일 제약으로 중복 저장 차단. 검사 결과와 처리 기록은 한 트랜잭션으로 저장 | [folder_ingestion.py](serving/api/folder_ingestion.py) |
| 재검토 중 AI의 원래 판정이나 작업자의 결정이 사라질 수 있음 | 원래 판정과 최종 판정을 따로 보관하고, 결과 저장과 대기 해제를 한 트랜잭션으로 처리 | [db.py](serving/api/db.py) |
| 디스크 정리 중 필요한 이미지까지 지울 수 있음 | 재검토·재학습·처리 중인 이미지는 보호하고, 삭제 직전에 해시와 상태를 다시 확인한 뒤 이력 기록 | [retention_policy.py](serving/api/retention_policy.py) |
| 관리 화면에 클러스터 권한을 과하게 줄 수 있음 | 지정한 namespace의 Deployment·Pod·Service·PVC 목록 조회만 허용 | [rbac.yaml](deploy/kubeadm/console/rbac.yaml) |

</details>

<details>
<summary>Podman 개발 환경 보기</summary>

```mermaid
flowchart LR
  U[작업자·관리자] --> W[Nginx]
  W --> A[FastAPI<br/>추론·인증·이력]
  F[NFS 입력 폴더] -->|2초 주기 스캔| A
  A -->|모델 로드| M[MLflow]
  A -->|결과·재검토| D[(PostgreSQL)]
  A -->|이미지 사본| V[(보관 볼륨)]
  T[systemd 타이머] -->|5분마다 만료분 정리| V
  T -->|5분마다 만료분 정리| F
  A -->|메트릭| P[Prometheus]
  P --> G[Grafana]
```

DEV(Podman) 기준입니다. kubeadm 구성은 [운영 실습 구성](#architecture)에 있습니다.

</details>

<details>
<summary>개인 역할과 검증 결과</summary>

## 맡은 역할

- **배포:** Podman 개발 환경 정리, kubeadm 배포 기준선 관리
- **네트워크:** kubeadm 전환 후 HAProxy가 이전 주소를 참조해 생긴 외부 접속 장애를 찾아 복구
- **데이터:** NFS 공유 볼륨, PostgreSQL 역할별 권한, 백업 복원 시험

이상 탐지·결함 분류 모델은 팀이 KolektorSDD2 데이터셋으로 함께 만들었습니다.

## 검증 결과

| 항목 | 결과 |
|---|---|
| 이미지 자동 정리 (DEV) | 사본 91건 중 24건 삭제, 67건 보호, 실패 0건 |
| DB 복원 | 격리된 PostgreSQL에 덤프를 복원해 검사 기록 247건 확인 |
| 접근 제어 | 미로그인 401, 작업자의 관리 화면 접근 403, 다른 namespace와 Secret 조회 거부 |

</details>



---

<details>
<summary>1. 운영 실습 구성</summary>

<a id="architecture"></a>
## 1. 운영 실습 구성

```mermaid
flowchart TD
  U[작업자 브라우저] --> E[외부 연결]
  E --> H[워커 HAProxy]
  H --> W[Web Service와 Nginx]
  W -->|API 요청| A[API Service와 FastAPI]
  A -->|검사 기록| P[(PostgreSQL)]
  A -->|모델 조회| M[MLflow]
  P --> L[Local PV]
  M --> N[모델 아티팩트 NFS]
  A -->|마운트 설정| I[검사 이미지 NFS]
  A --> C[Pod 내 모델 캐시]
```

Web Pod의 Nginx는 정적 파일을 제공하고 API 요청을 클러스터 DNS로 전달한다. 검사 이미지 PVC는 API Deployment에 연결했다. 실제 업로드부터 NFS 저장과 재조회까지는 추가 검증이 필요하다.

| 구분 | 확인한 구성 | 다음 검증 |
|---|---|---|
| 실행 환경 | Podman 개발, kind 사전 검증, kubeadm 제어 노드 1대와 워커 1대 | 독립 STAGE·PROD 구축 |
| 네트워크 | Cilium과 kube-proxy, CoreDNS, ClusterIP | 정책 차단 및 장애 시 경로 검증 |
| 검사 | 브라우저에서 직접 추론 요청 | NFS 폴더 자동 검사와 재시도 |
| 관측성 | API 메트릭 경로와 Grafana용 DB 권한 테스트 | kubeadm에서 수집 및 패널 표시 |
| 데이터 | PostgreSQL Local PV와 NFS 공유 볼륨 | 워커 장애 시 복원, 모델 파일 복구 |

### 역할과 기술 선택

| 범위 | 작업과 판단 |
|---|---|
| 팀 공동 | KolektorSDD2 기반 이상 탐지·유형 분류와 검사 서비스를 통합했다. 모델 학습 성과는 팀 범위로 구분한다. |
| 장준환 · 배포 | Podman 개발 환경을 정리하고 kubeadm 서비스 배포 기준선을 Git으로 관리했다. 이미지 태그와 실행 이미지 식별자를 별도로 기록했다. |
| 장준환 · 네트워크 | 워커 인증서 신뢰 문제와 외부 프록시의 이전 대상 주소를 점검했다. Pod IP, Service IP, DNS 이름으로 통신 구간을 나눠 검증했다. |
| 장준환 · 데이터 | NFS CSI 공유 볼륨, PostgreSQL 역할별 권한과 복원 시험을 구성했다. NFS는 Pod 간 파일 공유를 위해 선택했다. 현재 노드 지정은 배치 유연성을 제한한다. |

</details>

<details>
<summary>2. 검사와 데이터 흐름</summary>

<a id="inspection"></a>
## 2. 검사와 데이터 흐름

```mermaid
sequenceDiagram
  actor User as 작업자
  participant Web as Web
  participant API as FastAPI
  participant DB as PostgreSQL
  User->>Web: 로그인 후 이미지 선택
  Web->>API: POST /predict
  API->>API: 이상 탐지 및 유형 분류
  API->>DB: 검사 요청과 결과 저장
  API-->>Web: 판정과 상세 결과
  opt 재검토 필요
    User->>Web: 최종 판정 선택
    Web->>API: PUT /inference/{request_id}/review
    API->>DB: 검토 결과 기록
  end
```

### 주요 테이블 관계

집계 SQL에서 확인한 조인 키를 표시했다. 결과 행의 유일성 및 물리 FK 제약은 실제 DDL에서 확인한다.

```mermaid
erDiagram
  INFERENCE_REQUESTS ||--o{ DETECTOR_RESULTS : request_id
  INFERENCE_REQUESTS ||--o{ CLASSIFIER_RESULTS : request_id
  INFERENCE_REQUESTS {
    bigint id
    string prediction
    string reviewed_label
    string review_status
  }
  DETECTOR_RESULTS {
    bigint request_id
    string model_version
  }
  CLASSIFIER_RESULTS {
    bigint request_id
    string defect_type
    float confidence
  }
```

위 관계는 요청별 결과를 묶는 논리적 표현이다. 실제 컬럼 자료형과 카디널리티는 배포 DB 대조 전이다.

### 자동 검사 API 변경

Web 프록시 기준 `POST /api/automation/jobs/{job_id}/submit`, `GET /api/automation/jobs/{job_id}`, `POST /api/automation/jobs/{job_id}/predict`를 폐지했다. 자동 검사는 NFS 폴더 워커와 `folder_jobs`를 사용한다. 기존 DB 마이그레이션 이력은 유지한다.

### 검사 이미지 사본 보관

복원 DB는 기존 스키마를 대조해 누락된 016, 017 SQL만 순차 적용한다. 빈 DB용 초기화 스크립트를 재실행하지 않는다.
DEV는 [이미지 보관 및 자동 정리 절차](docs/dev-ai-retention.md)에 따라 실행한다. STAGE 적용은 별도 검증이 필요하다.

</details>

<details>
<summary>3. 빌드와 배포</summary>

<a id="delivery"></a>
## 3. 빌드와 배포

현재 GitHub Actions는 PR과 `main` 변경에서 Python 테스트 및 API·Web·MLflow 이미지 빌드를 수행한다. 빌드 이미지를 레지스트리에 Push하거나 서버에 배포하지 않는다. 이전 NCR 로그인·배포·러너 점검 워크플로는 제거했다. `ENABLE_LEGACY_NCR_DEPLOY` 변수는 더 이상 사용하지 않는다. 실제 DEV 반영은 소스 마운트와 `scripts/start-dev-folder.py`·`scripts/start-dev-llm.py`를 사용한다.

아래는 현재 자동 배포가 아닌 이전 Jenkins·kind 실습 이력이다.

```mermaid
flowchart TD
  G[Gitea 소스] --> J[Jenkins]
  J --> B[Buildah 빌드]
  B --> T[Trivy 검사]
  T -->|업로드 허용 시| Z[Zot]
  Z -->|배포 설정 갱신 시| V[Git의 Helm values]
  V --> A[Argo CD]
  A --> K[kind Web 배포]
```

과거 kind Web 실습 경로다. 현재 kubeadm 배포와 분리해 관리한다. [Jenkinsfile](Jenkinsfile)과 [API 배포 검증](Jenkinsfile.deploy)은 앱 개발본을 유지했다. [Argo CD 설정](deploy/kind/argocd/zerodefect-web.yaml)과 [Helm 차트](deploy/kind/charts/zerodefect-web/)는 GitOps 브랜치에서 가져왔다. 공개용 사본의 원격 주소와 대상 브랜치를 확인한 뒤 별도 환경에서 검증해야 한다.

</details>

<details>
<summary>4. 디렉터리와 실행 준비</summary>

<a id="run"></a>
## 4. 디렉터리와 실행 준비

| 위치 | 용도 |
|---|---|
| [serving/api](serving/api/README.md) · [serving/web](serving/web/README.md) | 추론 API와 작업자 화면 |
| [containers](containers/) · [deploy/podman](deploy/podman/README.md) | 이미지 빌드 및 개발 환경 |
| [deploy/kind](deploy/kind/) | 과거 Kubernetes 사전 검증 |
| [infra/mlops](infra/mlops/README.md) | MLflow 이미지 빌드 입력 |
| [model](model/) · [tests](tests/) | 모델 관련 코드 및 기능별 테스트 |
| [deploy/kubeadm/console](deploy/kubeadm/console/) | 작업장 조회 전용 RBAC |
| 별도 팀 저장소의 과거 `junhwan/project2-infra` 스냅샷 | 기존 kubeadm 매니페스트·DB 권한 SQL·NFS·HAProxy 자료. 이 저장소 `main`에 전체 통합됐다고 가정하지 않는다. |

공개용 예시 주소는 실제 환경에 맞게 바꾼다. 원본 VM의 DB 덤프, 이미지 파일, 레지스트리 인증정보, 모델 아티팩트는 별도 준비한다.

1. 개발 환경은 [Podman 가이드](deploy/podman/README.md)를 기준으로 준비한다. 기존 하위 문서는 각 환경의 작성 시점에 따라 내용이 다를 수 있다.
2. kubeadm에서는 이미지 저장소, 노드 이름, NFS export, PVC와 Secret 참조를 검토한다. PostgreSQL과 MLflow를 먼저 준비하고 등록한 모델 버전이 내려받아지는지 확인한다.
3. API의 `MLFLOW_TRACKING_URI`, `MODEL_URI`, `CLASSIFIER_MODEL_URI`, `MODEL_CACHE_DIR`와 `INFERENCE_DB_*` 연결 설정을 맞춘다. DB 비밀번호는 Secret으로 주입한다.
4. API와 Web 배포 후 아래 명령으로 준비 상태를 확인한다. 이 절차는 새 환경의 전체 재구축 검증 전이다.

```bash
kubectl config current-context
kubectl -n zerodefect get pods,svc,pvc
kubectl -n zerodefect port-forward svc/api 18080:8000
```

다른 터미널에서 실행한다.

```bash
curl -fsS http://127.0.0.1:18080/health
curl -fsS http://127.0.0.1:18080/ready
```

로그인과 초대 기반 가입, 관리자·작업자 구분을 사용한다. Grafana 조회용 역할은 4개 테이블의 19개 컬럼으로 직접 권한을 제한했다. 공유 역할의 조직별 행 격리와 실제 패널 권한은 별도 검증 대상이다.

</details>

<details>
<summary>5. 검증과 복구</summary>

<a id="recovery"></a>
## 5. 검증과 복구

| 검증 범위 | 확인한 결과 | 남은 한계 |
|---|---|---|
| API | 두 모델 로딩 및 준비 응답 확인 | 비루트 전환 후 실제 추론 재검증 필요 |
| 재검토 | 최종 판정 DB 저장 및 해당 요청의 대기 해소 | 전체 고객사 격리 미검증 |
| DB | 기존 환경에서 통합 테스트 7/7 통과 | 빈 DB에서 순차 구축 미검증 |
| 저장소 | 임시 Pod에서 UID 10001로 이미지 경로와 캐시 읽기·쓰기 통과 | 실제 Consumer 통합 필요 |
| 복구 | 격리된 PostgreSQL에서 주요 건수와 판정·모델 등록 정보 대조 | 모델 파일 복구 및 두 DB의 동일 시점 일관성 미검증 |

```mermaid
flowchart TD
  S[장애 확인] --> D{증상}
  D -->|외부 접근 실패| P[HAProxy 대상과 Web EndpointSlice 확인]
  D -->|준비 응답 실패| M[모델 URI와 캐시 권한 확인]
  D -->|데이터 유실 의심| B[백업 해시 확인 후 격리 복원]
  P --> V[동일 요청으로 재검증]
  M --> V
  B --> R[주요 건수와 판정 및 아티팩트 대조]
```

**외부 접속 장애** · kind에서 kubeadm으로 전환한 후 워커 HAProxy가 이전 주소를 계속 참조해 외부 접속이 지연됐다. Web Service로 연결 대상을 변경하고 외부 화면 접속을 확인했다.

**복구 한계** · API는 단일 복제본과 Recreate 전략을 사용해 교체 시 중단될 수 있다. 워커 한 대에 앱이 집중되어 있고 PostgreSQL은 Local PV를 사용한다. 다른 워커에서의 자동 복구는 확인하지 않았다.

<!-- LOT_FIELD_FEATURE_START -->
## Lot 관리와 현장 소통

### 구현 범위와 정책

- Lot 생성, 사용자 배정, 검사 마감/재개, 양품·불량·검토 대기·취소 집계, 관리자 수동 출하 판정과 이력을 제공한다.
- Lot 생성 화면의 목표 검사 건수는 기본 100건이며 수정할 수 있다. API 호출 시 target_count를 지정한다. 재검토는 같은 기록을 갱신하며 별도 재검사 요청은 새 건이다. 취소 건은 완료·목표 달성에서 제외한다.
- 출하 승인은 Lot 마감, 검토 대기 0건, 확정 검사 건수의 목표 달성이 필요하다. 불량 0건을 자동 강제하는 정책은 아니다. 관리자가 불량 건수를 확인하고 사유를 남긴다.
- 승인 후에는 검사 추가·재검토·재개를 막는다. 모델 실행 전과 저장 직전에 권한·상태를 확인하며, 검사 저장·재검토·Lot 변경은 같은 Lot 행 잠금으로 직렬화한다.
- Lot을 선택하지 않은 기존 검사는 유지하며 Lot 집계에 포함하지 않는다. 목표를 달성해도 다음 Lot으로 자동 전환하지 않는다.
- 기존 검사 admin이 Lot을 생성하고 소유자가 된다. 소유자 또는 해당 Lot에 배정된 관리자만 배정·마감·출하를 관리한다. MANAGER 배정은 기존 admin 계정만 가능하다. 플랫폼 관리자 권한만으로 Lot 접근을 허용하지 않는다.
- 작업자는 배정된 Lot의 집계를 읽고 검사한다. Lot별 개별 검사 이력은 작성자 또는 Lot 관리자에게 제공한다. 기존 전체 검사 이력 화면의 관리자/작업자 범위는 유지한다.
- 현장 소통은 Lot 배정자끼리 공유하는 특이사항·교대 인수인계·재검토 요청 스레드다. 개인 비공개 대화나 조직 전체 채팅은 포함하지 않는다. 현재 개인 실습 환경의 Lot 배정 경계이며, 기존 조직·팀·생산라인 권한과 자동 매핑하지 않는다.
- 메시지는 PostgreSQL에 저장하고 보조 패널이 보일 때 10초마다 갱신한다. UUID 요청 ID로 동일 내용 재전송의 중복 저장을 방지한다. 스레드 작성자 또는 Lot 관리자가 종료/재개한다.
- AI 보조 탭은 기존 활성 화면 설명·모델·추론 상태·규격·결함 분류 요약을 사용한다. 실제 LLM 호출은 아래 새 실행 구성을 사용한다.
- 재학습은 기존 시작/중단·등록 체크박스·진행률·이력·선택 작업 로그를 재사용한다. `GPU_TRAINING_URL`, `GPU_TRAINING_TOKEN`과 실제 GPU 학습 서비스가 필요하며 새 패키지에서 학습 인프라를 생성하지 않는다. 로그에 수치가 없으면 진행률을 임의 생성하지 않는다.

### 주요 코드

| 파일 | 역할 |
|---|---|
| `serving/api/lot_management.py` | Lot 권한·집계·상태·출하·메시지 API |
| `serving/api/main.py`, `serving/api/db.py` | 선택 Lot을 검사·재검토 저장 및 이력 필터에 연결 |
| `deploy/podman/db/init/sql/013_lots_communication.sql` | 새 테이블·기존 검사 테이블 Lot FK·관리 이력 보호 |
| `serving/web/assets/zerodefect-ui/lot.js` | Lot 생성·선택·배정·집계·상태·출하·이력 화면 |
| `serving/web/assets/zerodefect-ui/communication.js` | AI/현장 소통 탭·메시지·스레드·갱신 |
| `tests/test_lot_operations.py` | 출하 규칙 및 선택적으로 실행하는 격리 DB 통합 검사 |

### DEV 적용과 사용

1. 기존 001~012 스키마가 있는 inference DB에 **013을 먼저** 적용한다. 현재 실습 환경은 `mlflow`가 관련 테이블 소유자다. 다른 환경은 실제 소유 역할과 API 역할 권한을 확인한다. DB 초기화 디렉터리는 이미 존재하는 볼륨에 자동 재적용되지 않는다.
2. API와 웹 파일을 반영한다. 현재 DEV는 소스 마운트와 Uvicorn reload를 사용하므로 Python 변경 시 재시작·모델 재로딩이 발생한다. 서버 재기동이 완료된 뒤 브라우저를 강력 새로고침한다.
3. admin 로그인 → Lot 관리 → 코드·이름·목표 검사 건수로 생성 → Lot 상세에서 기존 계정 이메일로 작업자 배정.
4. 작업자 로그인 → 이미지 검사에서 배정된 열린 Lot 선택 → 검사. 검사 배치 중에는 Lot 선택을 잠근다.
5. Lot 상세에서 집계·대기·검사 이력을 확인한다. 관리자 마감 후 사유와 출하 판정을 기록한다. 일반 검사 이력으로 이동하면 Lot 필터가 표시되며 해제할 수 있다.
6. Lot 상세의 현장 소통 열기 또는 오른쪽 현장 소통 탭에서 Lot을 선택해 스레드와 답글을 작성한다. 요청 ID를 지정하는 재검토 스레드는 접근 가능한 해당 Lot의 검사에만 연결한다.

운영 이미지 빌드에는 새 API 모듈이 포함돼야 한다. 업데이트한 `containers/api/Containerfile`은 이를 포함한다. 소스 반영과 Git 커밋만으로 kubeadm 운영 이미지가 교체되지는 않는다.

### 검증과 남은 확인

- 별도 로컬 PostgreSQL에서 실제 DDL, 검사/재검토 집계, 접근 배정/해제, 출하 조건·이력 보호, 메시지 영속 저장·중복 전송, 실제 `/predict`와 이력 필터 연결을 검사했다. 추론 엔진과 인증 세션은 연결 검사에서 대체했다.
- JavaScript 구문과 응답 대체 DOM 검사로 메뉴, Lot 선택/상세, 스레드 요청·메시지 표시, 탭, 테마와 세션 초기화를 확인했다. 실제 브라우저 렌더링과 사용자 DEV 데이터에서의 전체 기능은 적용 후 확인해야 한다.
- 실제 GPU 학습, 사용자 환경의 LLM 모델 생성, kubeadm 신규 배포, 사용자 환경의 출하 동시 실행 부하 시험은 수행하지 않았다. 기존 DEV→Kubernetes 6443 연결 시간 초과는 별도 네트워크 문제로 남아 있다.
- CI에서는 DB 연결을 지정하지 않으면 DB 통합 검사를 건너뛴다. `LOT_TEST_DSN` 검사는 `application_name=zerodefect-lot-test`인 일회성 DB에서만 실행하며, 기존 스키마·시험 계정 초기화가 선행돼야 한다. 운영 DB를 지정하지 않는다.



### 생산 라인 전체 조회·인프라 구분

- `작업장 · 생산 라인`은 기존 `production_lines`와 조직 테이블을 사용한다. 모든 접근 가능한 라인을 카드와 Lot 표로 처음부터 표시한다. 현재 계정의 소유·배정 Lot만 합산하므로 권한 밖 Lot은 합계에도 포함하지 않는다.
- 조직 MANAGER이면서 기존 admin인 계정이 라인을 생성·연결한다. 최초 플랫폼 관리자는 화면의 명시적 체크박스로 개인 조직을 생성하고 본인을 MANAGER로 배정할 수 있다. 다른 사용자는 자동 배정하지 않는다.
- 기존 Lot은 라인 미지정 상태를 유지한다. Lot 생성 시 라인을 고르거나 상세에서 연결한다. 출하 승인 후 라인 연결 변경은 차단한다.
- Kubernetes namespace 조회는 `인프라 상태`로 분리했다. 등록 대상은 버튼 없이 모두 자동 조회하며 동시 요청은 2개로 제한한다. 한 대상이 실패해도 다른 결과는 표시한다.
- 오른쪽 세로 탭은 마우스 150ms 머무름·키보드 포커스로 임시 열리고, 벗어나면 닫힌다. 클릭/터치하면 고정한다. 닫기·Escape로 해제한다. 기존 폰트·테마 토큰을 유지한다.

### 새 LLM 환경 실행

CPU 실행용 Ollama Compose와 실제 `/assistant/chat` API를 제공한다. 기본 모델은 `qwen2.5:1.5b`다. 외부 유료 API 키는 필요하지 않으며, 이미지·모델 최초 다운로드에는 인터넷과 저장 공간이 필요하다. 기본 스크립트는 여유 RAM 3 GiB·컨테이너 저장소 6 GiB 미만이면 시작 전에 중단한다. 이는 운영 보장이 아닌 보수적 시작 조건이다.

```bash
python3 scripts/start-dev-llm.py --repository "$PWD"
```

현재 실습 서버의 기본 배포 루트는 `/opt/bulryangzero-dev`이며 다른 환경에서는 `--deployment-root`로 지정한다. 필요하면 `--model`, `--image`, `--network`를 지정한다. 이미지의 실제 digest와 모델 이름은 `/opt/zerodefect-llm/runtime.env`에 기록한다. API·Web만 재생성하며 DB·모델 캐시는 삭제하지 않는다. Web은 Git의 Nginx 템플릿을 사용해 AI 응답 대기 시간을 120초로 설정한다.

Ollama는 별도 컨테이너의 `ollama:11434`로 내부 통신하며 호스트 공개 포트는 만들지 않는다. 모델 데이터는 전용 named volume에 저장한다. API는 현재 권한으로 다시 조회한 Lot·검사 기록과 모델 준비 여부만 문맥에 넣는다. 질문은 텍스트 전용이며 이미지 자체를 LLM에 보내지 않는다. 응답은 설명용이고 명령 실행·검사 최종 판정·출하 승인 도구는 없다. 생성이 끝난 뒤에도 자료 접근 권한을 재확인한다.

서버는 프로세스당 생성 1개·사용자당 분당 6회로 제한한다. 생성 제한 시간은 90초다. CPU 성능과 모델 품질은 사용자 환경에서 확인해야 하며 응답 시간이나 정확성을 보장하지 않는다. 대화는 현재 브라우저 메모리에만 유지하고 Lot·화면·계정 변경 시 비운다. 현장 소통 메시지의 DB 영속 저장과 별개다.

다른 실행기로 바꾸려면 `LLM_PROVIDER=openai_compatible`, `LLM_BASE_URL`(예: 해당 서버의 `/v1`까지), `LLM_MODEL`, 필요 시 `LLM_API_KEY`를 서버 환경으로 지정한다. 브라우저가 LLM 주소·모델·키를 지정하지 않는다. 기존 DEV API를 다시 띄울 때는 Git의 `compose.source.json`과 `compose.llm.json`을 함께 사용해야 한다.

참고 공식 문서
- https://docs.ollama.com/api/chat
- https://docs.ollama.com/docker
- https://ollama.com/library/qwen2.5:1.5b

### DEV→Kubernetes 504의 SSH 경로 우회

원래 DEV→control-plane 6443 TCP 연결은 미해결 상태다. 다음 명령은 기존에 허용된 SSH 경로로 TLS 연결을 전달한다. 방화벽을 해제하거나 인증서 검증을 끄지 않는다.

```bash
python3 scripts/dev-console-tunnel.py \
  --ssh-target USER@CONTROL_PLANE_HOST \
  --tls-server-name API_CERT_SAN
```

대문자 값은 자리표시자이며 실제 SSH 대상과 API 인증서 SAN으로 바꾼다. 스크립트는 현재 Podman 네트워크의 게이트웨이에만 터널을 바인딩한다. 새 조회 전용 토큰은 Git 밖 kubeconfig에 저장하고 만료 시각을 표시한다. 실행 터미널을 유지해야 하며 토큰 만료·SSH 종료 시 다시 연결해야 한다. 원래 6443 네트워크 문제의 근본 해결이나 영구 자동 갱신 구성은 아니다.
<!-- LOT_FIELD_FEATURE_END -->

<!-- FOLDER_INGESTION_START -->
## 폴더 자동 검사와 왼쪽 메뉴

왼쪽 상단 `≡` 버튼에 마우스를 올리면 접힌 메뉴가 잠시 펼쳐진다. 메뉴로 이동하면 유지되고, 버튼과 메뉴 밖으로 나가면 접힌다. 클릭하면 고정하며 다시 클릭하면 접는다. 오른쪽은 기존 보조 패널 버튼으로 열고 닫는다. 기존 검사 상세 스크롤 고정과 화면명 숨김 CSS는 유지한다.

### 등록 순서

1. 관리자 로그인 → 작업장·생산 라인에서 조직과 라인 등록.
2. Lot 관리에서 라인·코드·이름·목표 검사 건수 지정. 작업자는 Lot 상세에서 배정.
3. Lot 상세 → 폴더 자동 검사 → 입력 폴더 등록.
4. 등록된 UUID 하위 폴더로 생산 측이 PNG/JPEG를 전달.
5. API가 약 2초 주기로 스캔하며 최소 5초 동안 크기·수정 시각 등이 바뀌지 않은 파일을 읽는다.
6. 기존 champion 탐지·분류 모델로 검사하고 Lot 결과와 수집 기록을 동일 DB 트랜잭션에 저장한다.
7. 재검토 대상은 기존 검토 흐름에서 처리한다. Lot 마감과 출하 판정 정책은 유지한다.

폴더는 Lot·생산 라인·등록 관리자 계정에 고정된다. Lot의 라인을 바꾸면 이전 폴더는 수집하지 않으므로 현재 라인에 다시 등록해야 한다. 등록 계정의 Lot 접근 권한은 저장 전에 재확인한다. 권한 없는 계정과 닫힌 Lot에는 결과를 저장하지 않는다. 플랫폼 관리자라는 이유만으로 다른 Lot을 읽지 않는다.

### DEV 실행

코드 적용은 `install.py --dev`로 DB 015 마이그레이션 후 수행한다. 013·014가 선행되어야 한다. 새 이미지 다운로드나 LLM은 필요 없다. 기존 소스 마운트 API를 재생성하면 기존 모델 캐시를 사용한다.

```bash
# NFS 입력 전용 디렉터리가 이미 마운트된 경우
python3 scripts/start-dev-folder.py --input-directory /YOUR/NFS/INPUT

# NFS 없이 DEV 로컬 디렉터리에서 기능을 먼저 사용할 경우
mkdir -p /opt/zerodefect-input
python3 scripts/start-dev-folder.py --input-directory /opt/zerodefect-input --allow-local
```

NFS 마운트는 이 명령으로 생성하지 않는다. `findmnt -t nfs,nfs4`로 실제 마운트를 확인하고 입력 전용 경로를 지정한다. NFS 서버의 export 주소는 환경별 설정이며 코드에 고정하지 않는다. 입력 루트는 컨테이너 내부 `/folder-input`에 쓰기 가능하게 마운트된다. API 실행 UID/GID와 NFS 디렉터리의 생성·읽기 권한을 맞춰야 한다. SELinux 차단은 별도 확인하며 스크립트는 SELinux를 비활성화하지 않는다.

실행 설정은 서버의 `/opt/zerodefect-folder/compose.folder.json`에 0600으로 저장한다. 현재 실행 중인 API 환경을 보존하므로 비밀정보가 포함될 수 있으며 Git에 추가하지 않는다. 이후 API Compose를 기본 파일만으로 실행하면 폴더 마운트가 빠질 수 있다. 위 시작 스크립트를 다시 실행한다. 제공한 LLM 시작 스크립트는 폴더 설정이 존재하면 함께 적용한다.

### 파일 전달 계약

UI에 `/folder-input/UUID`가 보이면, 호스트 입력 루트의 같은 UUID 디렉터리에 파일을 넣는다. NFS 서버에서도 해당 export의 같은 하위 디렉터리에 저장한다. 컨테이너 경로와 NFS 서버 경로가 같다고 가정하지 않는다.

```bash
# DIR을 등록한 UUID 폴더의 실제 호스트 경로로 지정
DIR=/YOUR/NFS/INPUT/REGISTERED_SOURCE_UUID
cp /path/to/image.png "$DIR/.capture-001.png.part"
mv "$DIR/.capture-001.png.part" "$DIR/capture-001.png"
```

반드시 같은 디렉터리에서 임시 `.part` 이름으로 복사한 후 최종 이름으로 rename하는 생산 측 계약을 사용한다. 시간 기반 안정 검사만으로 복사 완료를 완전히 보장할 수 없다. 허용 입력은 PNG/JPEG, 이미지 크기 184×597, 파일당 최대 5 MiB다. 빈 파일·용량 초과·지원하지 않는 확장자는 스캔 대상에서 제외한다. 하위 디렉터리와 심볼릭 링크는 수집하지 않는다.

동일 입력 폴더·파일명·내용 해시는 재시작 후에도 한 번만 집계한다. 같은 파일을 다른 이름으로 복사하면 새 검사이며, 같은 이름의 내용을 바꾸어도 새 검사다. 같은 이름과 내용으로 재검사를 원하면 새 이름으로 전달한다. 이미지 해시는 파일 중복 확인에만 쓰며 제품을 식별하지 않는다.

검사 과정에서는 원본 입력 파일을 삭제·이동하지 않는다. [보관 타이머](docs/dev-ai-retention.md)를 켜면 보관 기간이 지난 원본을 정리하며, 켜지 않은 환경에서는 생산 측이 보존 기간을 관리한다. 파일이 DB에 기록된 뒤 없어져도 기존 검사 결과는 유지한다. 다만 원본 이미지를 웹 이력에서 다시 보는 영구 저장 기능은 이번 변경에 포함하지 않는다.

실패는 30초 간격으로 최대 5회 시도하며 Lot 상세에서 오류와 최근 20개 처리 기록을 볼 수 있다. 관리자 수동 재시도는 실패 건만 다시 허용한다. Lot 마감·비활성 입력 폴더는 수집을 중지한다. 수집 중지 요청은 현재 추론 트랜잭션이 완료된 후 적용될 수 있다. 검토 대상으로 저장된 수집 상태는 최초 처리 결과이며 이후 수동 판정의 현재 상태는 검사 이력에서 확인한다.

### 동작 범위와 한계

브라우저가 닫혀도 API 프로세스와 DB가 실행 중이면 수집한다. API 재시작 동안은 수집이 멈추며 재시작 후 입력 폴더를 다시 스캔한다. 각 API 프로세스는 한 번에 한 파일을 처리하고 기존 모델을 재사용한다. PostgreSQL advisory lock과 유일 제약으로 여러 API에서 동일 파일의 중복 저장을 방지한다. 추론 자체는 장애 후 다시 실행될 수 있으나 성공 결과와 중복 방지 기록은 함께 commit된다.

카메라 영상 스트리밍이나 지연 시간 보장 기능은 아니다. 입력 파일 안정 대기와 추론 시간이 더해지는 폴더 기반 자동 검사다. 처리량과 NFS 성능은 실제 환경에서 측정해야 한다. Kubernetes 인프라 조회 504나 LLM 디스크 부족 문제를 해결하는 기능도 아니다.
<!-- FOLDER_INGESTION_END -->

## 저장소 파일 정리 기준

현재 실행 설정은 `deploy/podman/`, DB 스키마는 `deploy/podman/db/init/sql/`, Grafana 대시보드는 `dashboards/workers/`와 `dashboards/admins/`를 관리 원본으로 사용한다. 기존 서버의 `/opt` 실행 설정과 저장소 파일이 자동 동기화된다고 가정하지 않는다.

이전 NCR 배포 스택·중복 SQL·중복 대시보드·일회성 콘솔 시험 파일은 제거했다. Jenkins와 kind 설정은 서로 참조하고 외부 작업의 사용 여부를 확인하지 못했으므로 과거 실습 자료로 유지한다. GPU 학습·테스트·001~015 마이그레이션은 현재 실행하지 않는다는 이유만으로 삭제하지 않는다. GPU 수동 워크플로는 `GPU_TRAINING_PYTHON` 저장소 변수로 실행 파일 경로를 지정한다.

이 정리는 Git 파일과 참조만 변경하며 서버 컨테이너·namespace·PV/PVC·NFS 파일·DB를 삭제하지 않는다. 제거된 파일은 Git 이력으로 복원할 수 있다.

삭제 파일별 근거와 복원 기준은 [저장소 정리 기록](docs/repository-cleanup.md)을 참고한다.

</details>