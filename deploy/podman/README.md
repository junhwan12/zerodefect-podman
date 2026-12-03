# Podman dev 배포 구성

## 목적

기존 불량제로 서비스를 단일 VM의 Podman 컨테이너로 분리한다.
웹·API·데이터 계층을 논리적으로 분리하고 공통 내부 네트워크로 연결한다.
계층별 VM 분리와 세부 네트워크 접근 통제는 아직 구현하지 않았다.

## 설정 위치

- 실행 중인 배포 설정: /opt/bulryangzero-dev
- 저장소의 배포 설정 사본: deploy/podman
- 저장소 사본을 수정해도 실행 중인 서비스에 자동 반영되지 않는다.

## 구성

| 디렉터리 | 역할 |
| --- | --- |
| db | PostgreSQL·역할·DB·추론 스키마 초기화 |
| mlflow | Tracking·Registry·아티팩트 저장 |
| api | FastAPI·모델·추론 DB 연결 |
| web | 정적 웹·API 프록시·Grafana 인증 프록시 |
| monitoring | Prometheus API 지표 수집 |
| grafana | 데이터소스·대시보드·프록시 인증 |

## 이미지 빌드

저장소 루트에서 각각 실행한다.

- 웹: `podman build -f Containerfile.web -t localhost/ksdd2/web:v2 .`
- API: `podman build -f serving/api/Dockerfile -t localhost/ksdd2/api:v5 serving/api`
- MLflow: `podman build -f infra/mlops/mlflow/Dockerfile -t localhost/ksdd2/mlflow:v1 infra/mlops/mlflow`

실행 웹 설정은 web/default.conf 마운트가 이미지 내부 설정보다 우선한다.

## 환경변수 준비

db/.env.example과 grafana/.env.example을 참고해 각 .env를 준비한다.
예시의 대체 문자열을 실제 비밀번호로 사용하지 않는다.

- 비밀번호 생성 예: `openssl rand -hex 24`
- APP_DB_PASSWORD는 API·MLflow에서 함께 사용한다.
- GRAFANA_DB_PASSWORD는 DB의 grafana_reader 비밀번호와 일치해야 한다.
- 실제 .env·개인키·모델·DB 데이터는 커밋하지 않는다.

## 실행 순서

각 디렉터리에서 실행하며 이전 서비스가 준비됐는지 확인한다.

| 순서 | 디렉터리 | 명령 |
| --- | --- | --- |
| 1 | db | `podman compose --env-file .env -f compose.yaml up -d` |
| 2 | mlflow | `podman compose --env-file ../db/.env -f compose.yaml up -d` |
| 3 | api | `podman compose --env-file ../db/.env -f compose.yaml up -d` |
| 4 | monitoring | `podman compose -f compose.yaml up -d` |
| 5 | grafana | `podman compose --env-file .env -f compose.yaml up -d` |
| 6 | web | `podman compose -f compose.yaml up -d` |

DB가 공통 네트워크를 생성한다.
서브넷 172.29.240.0/24가 배포 대상의 네트워크와 충돌하지 않아야 한다.
현재 배포와 이름을 공유하므로 저장소 사본을 별도 환경처럼 동시에 실행하지 않는다.
DB 초기화는 빈 볼륨의 최초 실행에서만 적용된다.
초기화 스크립트 수정 후 새 볼륨에서의 전체 재현은 아직 미검증이다.

## 별도 준비 작업

다음 작업은 Compose 실행만으로 자동 완료되지 않는다.

- 최초 서비스 관리자 생성
- grafana_reader 비밀번호 설정
- GitHub Release 모델 다운로드·해시 검증·MLflow 등록

모델 출처는 GitHub Release assets-v1이다.
원본 탐지 모델은 운영 v5, 분류 모델은 운영 v2다.
현재 dev MLflow에는 각각 v1로 등록돼 있다.
새 환경에서는 실제 등록 결과에 맞춰 API의 모델 URI를 설정한다.
모델 다운로드·로딩 중 API 시작이 지연될 수 있다.

## 접근 범위

| 서비스 | 호스트 접근 |
| --- | --- |
| 웹 | 8080 → 컨테이너 HTTP 80 |
| MLflow | 127.0.0.1:5000 |
| API·DB·Prometheus·Grafana | 호스트 공개 포트 없음 |

Grafana는 웹 /grafana/에서 서비스 세션 인증 후 제공한다.
웹 고정 IP 172.29.240.6만 프록시 사용자 헤더 전달자로 신뢰한다.
서비스 관리자 역할과 Grafana 관리자 역할은 자동 매핑되지 않는다.
신규 프록시 사용자의 기본 조직 역할 설정은 Viewer다.