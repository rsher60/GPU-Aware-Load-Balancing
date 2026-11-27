FROM python:3.11-slim
WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn httpx
COPY server.py /app/app/server.py
COPY index.html /app/app/index.html
CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8000"]
