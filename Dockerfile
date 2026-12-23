# The web demo: python -m uvicorn app.web:app. The database runs elsewhere (DATABASE_URL).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY docs ./docs
COPY db ./db

# Download the embedding model at build time, so the first question isn't slow.
RUN python -c "from app.retrieval.embeddings import get_embedding_model; get_embedding_model()"

RUN useradd --create-home --uid 10001 app && chown -R app /srv
USER app

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.web:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
