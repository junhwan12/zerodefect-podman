FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

EXPOSE 5000

COPY start_mlflow.py /app/start_mlflow.py
ENTRYPOINT ["python", "/app/start_mlflow.py"]
CMD []
