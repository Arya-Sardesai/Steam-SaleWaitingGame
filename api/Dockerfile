# Sale Waiting Game API. Runs on Hugging Face Spaces (port 7860) or anywhere Docker runs.
FROM python:3.12-slim

RUN useradd -m -u 1000 app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY store.py app.py ./
USER app

EXPOSE 7860
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "7860"]
