# MLflow 이미지 빌드

DEV 배포 설정은 deploy/podman/에서 관리한다.

## 구성

- mlflow/requirements.txt: Python 의존성
- mlflow/start_mlflow.py: MLflow 실행 진입점

## 이미지 빌드

저장소 루트에서 실행한다.

    podman build -f containers/mlflow/Containerfile \
      -t localhost/ksdd2/mlflow:v2 infra/mlops/mlflow

DB 연결 정보는 실행 환경에서 주입한다.

DB 스키마의 관리 원본은 deploy/podman/db/init/sql/이다.
기존 DB에는 초기화 SQL이 자동 재적용되지 않는다.
DB 데이터와 모델 아티팩트는 별도로 관리한다.
