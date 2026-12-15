# ZeroDefect | 제조 이미지 검사 서비스

생산 라인에서 수집한 이미지를 검사하고 작업자가 AI 판정을 검토해 최종 결과를 기록하는 서비스다. 모델이 준비되기 전에 들어오는 요청, 재검토 결과의 유실, 배포 환경마다 달라지는 설정을 인프라 관점에서 다뤘다.

**현재 코드 기준 · PR #4 병합 커밋 `0044e94`** · 관리자 작업장 조회 기능과 권한 응답이 `main`에 반영됐다. 별도 kubeadm 시험 API에서 실제 DB 인증·Kubernetes 조회와 브라우저 동작을 확인했다. 운영 API에는 이번 변경을 아직 배포하지 않았다. 비동기 검사·조직 권한 관련 코드가 존재하지만 전체 운영 통합 검증은 남아 있다.

[구성](#architecture) · [검사 흐름](#inspection) · [배포](#delivery) · [실행 준비](#run) · [검증과 복구](#recovery)


<a id="quickstart"></a>
## GitHub에서 코드 확인하고 실행하기

GitHub의 Code 화면은 소스를 보여준다. 저장소를 열거나 clone하는 것만으로 서버·DB·모델·웹 서비스가 실행되지는 않는다. 아래 절차는 확인 목적별로 구분한다.

### 1. 코드 확인

기본 브랜치는 `main`이다. 완료된 기능 브랜치는 PR 병합 후 삭제하며, 과거 기준본은 `archive/...` 태그로 보존한다.

| 확인 대상 | 코드와 설정 |
|---|---|
| API 진입점·로그인·현재 사용자 응답 | [main.py](serving/api/main.py) |
| 세션·비밀번호 처리 | [auth.py](serving/api/auth.py) |
| 플랫폼 관리자 검사 | [admin_management.py](serving/api/admin_management.py), [authorization.py](serving/api/authorization.py) |
| 작업장 목록·Kubernetes 상태 조회 | [workspace_console.py](serving/api/workspace_console.py) |
| 웹 화면·메뉴 권한·작업장 조회 | [HTML](serving/web/zerodefect-ui.html), [session.js](serving/web/assets/zerodefect-ui/session.js) |
| Kubernetes 최소 조회 권한·연결 시험 | [rbac.yaml](deploy/kubeadm/console/rbac.yaml), [check.yaml](deploy/kubeadm/console/check.yaml) |
| 컨테이너 빌드 | [기본 API](containers/api/Containerfile), [콘솔 API](containers/api/Containerfile.console), [Web](containers/web/Containerfile) |
| 자동 검사 | [CI 설정](.github/workflows/ci.yaml), [테스트](tests/) |

작업장 조회는 브라우저 → Nginx `/api/` → FastAPI 세션 확인 → 활성 플랫폼 관리자 검사 → 서버에 등록된 namespace → Kubernetes 조회 순서다. 브라우저의 메뉴 숨김과 별도로 서버가 모든 콘솔 요청을 검사한다.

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

### 4. CI와 같은 Python 테스트 실행

Python 3.11과 가상환경을 사용한다. 아래는 Linux 명령이며 전체 서비스를 기동하지 않는다.

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
PYTHONPATH="$PWD/serving/api" python -m pytest -q
```

테스트 통과는 실제 DB·모델·Kubernetes·브라우저 통합 성공을 의미하지 않는다. 셸 기반 DB 통합 시험은 별도의 컨테이너와 선행 설정이 필요하다.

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

### 6. 로그인·검사·작업장 조회까지 실행하기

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

[콘솔 연결 시험](deploy/kubeadm/console/check.yaml)은 API 웹서버 배포 파일이 아닌 일회성 조회 시험 Pod이다. 이미지 자리표시자를 실제 시험 이미지로 바꾸고 [RBAC](deploy/kubeadm/console/rbac.yaml)를 준비해야 한다. 토큰은 projected ServiceAccount 볼륨으로 제공하며, 관리자 kubeconfig나 토큰 값을 Git에 넣지 않는다. `kubectl` 버전과 대상 클러스터 버전의 호환성도 확인한다.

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
| 검사 | 브라우저에서 직접 추론 요청 | 비동기 작업과 재처리 |
| 관측성 | API 메트릭 경로와 Grafana용 DB 권한 테스트 | kubeadm에서 수집 및 패널 표시 |
| 데이터 | PostgreSQL Local PV와 NFS 공유 볼륨 | 워커 장애 시 복원, 모델 파일 복구 |

### 역할과 기술 선택

| 범위 | 작업과 판단 |
|---|---|
| 팀 공동 | KolektorSDD2 기반 이상 탐지·유형 분류와 검사 서비스를 통합했다. 모델 학습 성과는 팀 범위로 구분한다. |
| 장준환 · 배포 | Podman 개발 환경을 정리하고 kubeadm 서비스 배포 기준선을 Git으로 관리했다. 이미지 태그와 실행 이미지 식별자를 별도로 기록했다. |
| 장준환 · 네트워크 | 워커 인증서 신뢰 문제와 외부 프록시의 이전 대상 주소를 점검했다. Pod IP, Service IP, DNS 이름으로 통신 구간을 나눠 검증했다. |
| 장준환 · 데이터 | NFS CSI 공유 볼륨, PostgreSQL 역할별 권한과 복원 시험을 구성했다. NFS는 Pod 간 파일 공유를 위해 선택했다. 현재 노드 지정은 배치 유연성을 제한한다. |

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

### 비동기 추론 목표 구조

```mermaid
flowchart TD
  A[API] -->|이미지 저장| F[공유 스토리지]
  A --> J[(검사 작업과 Outbox)]
  J --> P[Publisher]
  P --> Q[메시지 큐]
  Q --> C[Consumer]
  F -->|읽기| C
  C --> R[(처리 결과 기록)]
  R --> K[처리 성공 후 ACK]
  C -->|처리 실패| T[재시도 조건 확인]
```

[작업 관리](serving/api/async_jobs.py), [Publisher](serving/api/outbox_publisher.py), [Consumer](serving/api/inspection_consumer.py)와 [SQL](deploy/podman/db/init/sql/)을 함께 확인한다. 재전송 시 중복 처리, DB 커밋과 ACK 순서, 실패한 작업의 복구는 통합 시험 대상이다.

<a id="delivery"></a>
## 3. 빌드와 배포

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

<a id="run"></a>
## 4. 디렉터리와 실행 준비

| 위치 | 용도 |
|---|---|
| [serving/api](serving/api/README.md) · [serving/web](serving/web/README.md) | 추론 API와 작업자 화면 |
| [containers](containers/) · [deploy/podman](deploy/podman/README.md) | 이미지 빌드 및 개발 환경 |
| [deploy/kind](deploy/kind/) | 과거 Kubernetes 사전 검증 |
| [infra/service](infra/service/README.md) · [infra/mlops](infra/mlops/README.md) | 기존 서비스와 MLOps 구성 |
| [model](model/) · [tests](tests/) | 모델 관련 코드 및 기능별 테스트 |
| [deploy/kubeadm/console](deploy/kubeadm/console/) | 작업장 조회 전용 RBAC와 Kubernetes 연결 시험 Pod |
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
