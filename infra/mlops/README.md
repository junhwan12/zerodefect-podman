# MLflow 빌드와 선택적 실험 화면

현재 DEV의 실행 원본은 `deploy/podman/`이다. 이전 NCR 전용 Compose와 중복 DB 초기화 사본은 제거했다. 삭제 전 내용은 Git 이력에서 확인할 수 있다.

## 유지하는 파일

- `mlflow/requirements.txt`, `mlflow/start_mlflow.py`: `containers/mlflow/Containerfile`의 실제 빌드 입력. `APP_DB_PASSWORD`를 비롯한 DB 연결값을 실행 환경에서 주입한다.
- `experiments-ui/`: MLflow API를 조회하는 선택적 Streamlit 화면. 기본 DEV 서비스나 자동 배포 대상이 아니며 실제 실행 여부는 별도 확인한다.

```bash
podman build -f containers/mlflow/Containerfile -t localhost/ksdd2/mlflow:v2 infra/mlops/mlflow
podman compose -f infra/mlops/experiments-ui/compose.yaml up -d --build
```

실험 화면의 기본 네트워크는 `zerodefect-dev-net`이고 `DEV_NETWORK`로 변경한다. MLflow 주소는 해당 네트워크의 `http://mlflow:5000`이다. 이미지 빌드·실험 화면 실행은 명시적으로 수행하며 이 문서 작성 시 실행 검증하지 않았다.

DB 스키마의 관리 원본은 [deploy/podman/db/init/sql](../../deploy/podman/db/init/sql/)이다. 기존 DB에는 초기화 파일이 자동 재적용되지 않으므로 필요한 후속 마이그레이션만 별도로 적용한다. 볼륨·DB·모델 아티팩트는 Git 파일 정리로 삭제되지 않는다.
