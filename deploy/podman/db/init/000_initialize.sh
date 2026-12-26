#!/usr/bin/env bash
set -euo pipefail

# 관리자와 별도로 애플리케이션용 역할 생성
psql -v ON_ERROR_STOP=1 \
  -U "$POSTGRES_USER" -d postgres \
  --set=app_password="$APP_DB_PASSWORD" <<'SQL'
CREATE ROLE mlflow LOGIN PASSWORD :'app_password'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
CREATE DATABASE mlflow OWNER mlflow;
CREATE DATABASE inference OWNER mlflow;
SQL

# 테이블은 애플리케이션용 역할 소유로 생성
for name in \
  001_inference_schema.sql \
  002_accounts.sql \
  004_inference_review.sql \
  005_detector_threshold.sql \
  006_inspection_jobs.sql \
  007_inspection_jobs_grants.sql \
  008_async_inspection_jobs.sql \
  009_inspection_outbox.sql \
  010_inspection_outbox_grants.sql \
  011_organization_foundation.sql \
  012_audit_logs.sql \
  013_lots_communication.sql \
  014_production_lines.sql \
  015_folder_ingestion.sql \
  016_inspection_images.sql \
  017_retention_events.sql
do
  PGPASSWORD="$APP_DB_PASSWORD" \
    psql -h /var/run/postgresql -U mlflow -d inference \
    -v ON_ERROR_STOP=1 \
    -f "/docker-entrypoint-initdb.d/sql/$name"
done

# Grafana용 역할 생성에는 관리자 사용
psql -U "$POSTGRES_USER" -d inference \
  -v ON_ERROR_STOP=1 \
  -f /docker-entrypoint-initdb.d/sql/003_grafana_reader.sql
