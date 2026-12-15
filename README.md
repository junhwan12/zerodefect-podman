# ZeroDefect | 제조 이미지 검사 서비스

생산 라인에서 수집한 이미지를 검사하고 작업자가 AI 판정을 검토해 최종 결과를 기록하는 서비스다. 모델이 준비되기 전에 들어오는 요청, 재검토 결과의 유실, 배포 환경마다 달라지는 설정을 인프라 관점에서 다뤘다.

**2026-12-14 기준** · kubeadm 실습 환경에서 추론과 최종 판정 저장을 검증했다. 비동기 검사와 조직별 권한 관리는 개발 브랜치에 있으며 kubeadm 통합 검증이 남았다.

[구성](#architecture) · [검사 흐름](#inspection) · [배포](#delivery) · [실행 준비](#run) · [검증과 복구](#recovery)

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
| 같은 저장소의 `junhwan/project2-infra` 브랜치 | kubeadm 매니페스트, DB 권한 SQL, NFS, HAProxy 및 복원 관련 설정 |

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

<!-- LOT_FIELD_FEATURE_START -->
## Lot 관리와 현장 소통

### 구현 범위와 정책

- Lot 생성, 사용자 배정, 검사 마감/재개, 양품·불량·검토 대기·취소 집계, 관리자 수동 출하 판정과 이력을 제공한다.
- 집계 단위는 제품 수량이 아니라 검사 건수다. 재검토는 같은 기록을 갱신하며 별도 재검사 요청은 새 건이다. 취소 건은 완료·목표 달성에서 제외한다.
- 출하 승인은 Lot 마감, 검토 대기 0건, 확정 검사 건수의 목표 달성이 필요하다. 불량 0건을 자동 강제하는 정책은 아니다. 관리자가 불량 건수를 확인하고 사유를 남긴다.
- 승인 후에는 검사 추가·재검토·재개를 막는다. 모델 실행 전과 저장 직전에 권한·상태를 확인하며, 검사 저장·재검토·Lot 변경은 같은 Lot 행 잠금으로 직렬화한다.
- Lot을 선택하지 않은 기존 검사는 유지하며 Lot 집계에 포함하지 않는다. 비동기 자동 검사 경로에 Lot을 자동 배정하지 않는다.
- 기존 검사 admin이 Lot을 생성하고 소유자가 된다. 소유자 또는 해당 Lot에 배정된 관리자만 배정·마감·출하를 관리한다. MANAGER 배정은 기존 admin 계정만 가능하다. 플랫폼 관리자 권한만으로 Lot 접근을 허용하지 않는다.
- 작업자는 배정된 Lot의 집계를 읽고 검사한다. Lot별 개별 검사 이력은 작성자 또는 Lot 관리자에게 제공한다. 기존 전체 검사 이력 화면의 관리자/작업자 범위는 유지한다.
- 현장 소통은 Lot 배정자끼리 공유하는 특이사항·교대 인수인계·재검토 요청 스레드다. 개인 비공개 대화나 조직 전체 채팅은 포함하지 않는다. 현재 개인 실습 환경의 Lot 배정 경계이며, 기존 조직·팀·생산라인 권한과 자동 매핑하지 않는다.
- 메시지는 PostgreSQL에 저장하고 보조 패널이 보일 때 10초마다 갱신한다. UUID 요청 ID로 동일 내용 재전송의 중복 저장을 방지한다. 스레드 작성자 또는 Lot 관리자가 종료/재개한다.
- AI 보조 탭은 기존 활성 화면 설명·모델·추론 상태·규격·결함 분류 요약을 사용한다. LLM 생성 답변은 아직 연결하지 않았다.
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
3. admin 로그인 → Lot 관리 → 코드·이름·목표 건수로 생성 → Lot 상세에서 기존 계정 이메일로 작업자 배정.
4. 작업자 로그인 → 이미지 검사에서 배정된 열린 Lot 선택 → 검사. 검사 배치 중에는 Lot 선택을 잠근다.
5. Lot 상세에서 집계·대기·검사 이력을 확인한다. 관리자 마감 후 사유와 출하 판정을 기록한다. 일반 검사 이력으로 이동하면 Lot 필터가 표시되며 해제할 수 있다.
6. Lot 상세의 현장 소통 열기 또는 오른쪽 현장 소통 탭에서 Lot을 선택해 스레드와 답글을 작성한다. 요청 ID를 지정하는 재검토 스레드는 접근 가능한 해당 Lot의 검사에만 연결한다.

운영 이미지 빌드에는 새 API 모듈이 포함돼야 한다. 업데이트한 `containers/api/Containerfile`은 이를 포함한다. 소스 반영과 Git 커밋만으로 kubeadm 운영 이미지가 교체되지는 않는다.

### 검증과 남은 확인

- 별도 로컬 PostgreSQL에서 실제 DDL, 검사/재검토 집계, 접근 배정/해제, 출하 조건·이력 보호, 메시지 영속 저장·중복 전송, 실제 `/predict`와 이력 필터 연결을 검사했다. 추론 엔진과 인증 세션은 연결 검사에서 대체했다.
- JavaScript 구문과 응답 대체 DOM 검사로 메뉴, Lot 선택/상세, 스레드 요청·메시지 표시, 탭, 테마와 세션 초기화를 확인했다. 실제 브라우저 렌더링과 사용자 DEV 데이터에서의 전체 기능은 적용 후 확인해야 한다.
- 실제 GPU 학습, LLM 연결, kubeadm 신규 배포, 사용자 환경의 출하 동시 실행 부하 시험은 수행하지 않았다. 기존 DEV→Kubernetes 6443 연결 시간 초과는 별도 네트워크 문제로 남아 있다.
- CI에서는 DB 연결을 지정하지 않으면 DB 통합 검사를 건너뛴다. `LOT_TEST_DSN` 검사는 `application_name=zerodefect-lot-test`인 일회성 DB에서만 실행하며, 기존 스키마·시험 계정 초기화가 선행돼야 한다. 운영 DB를 지정하지 않는다.
<!-- LOT_FIELD_FEATURE_END -->
