"""MLflow 서버의 기본 실행 설정."""
import os
import sys
from urllib.parse import quote

def main():
    password = os.environ.get("APP_DB_PASSWORD")
    if not password:
        raise SystemExit("APP_DB_PASSWORD가 필요합니다.")

    user = quote(os.environ.get("MLFLOW_DB_USER", "mlflow"), safe="")
    password = quote(password, safe="")
    host = os.environ.get("MLFLOW_DB_HOST", "postgres")
    port = os.environ.get("MLFLOW_DB_PORT", "5432")
    database = quote(os.environ.get("MLFLOW_DB_NAME", "mlflow"), safe="")
    backend = (
        f"postgresql+psycopg2://{user}:{password}"
        f"@{host}:{port}/{database}"
    )

    command = [
        "mlflow", "server",
        "--host", "0.0.0.0",
        "--port", "5000",
        "--backend-store-uri", backend,
        "--artifacts-destination", "/mlartifacts",
        "--serve-artifacts",
        "--allowed-hosts",
        os.environ.get(
            "MLFLOW_ALLOWED_HOSTS",
            "localhost:5000,127.0.0.1:5000,mlflow:5000",
        ),
    ]
    os.execvp(command[0], command + sys.argv[1:])

if __name__ == "__main__":
    main()
