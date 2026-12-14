-- Current lab API database role: mlflow.
-- Apply after 006_inspection_jobs.sql using the table owner.
BEGIN;
GRANT SELECT, INSERT, UPDATE
ON TABLE public.inspection_jobs
TO mlflow;
COMMIT;
