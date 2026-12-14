BEGIN;

GRANT SELECT, INSERT, UPDATE
ON TABLE public.inspection_outbox
TO mlflow;

COMMIT;
