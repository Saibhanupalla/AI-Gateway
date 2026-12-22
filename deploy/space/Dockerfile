FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/gateway \
    DEMO_MODE=true \
    PII_SPACY_MODEL=en_core_web_sm \
    TIKTOKEN_CACHE_DIR=/home/gateway/.cache/tiktoken

RUN useradd --create-home --uid 1000 gateway
USER gateway
# SQLite uses a relative path, so run from the user's writable home.
WORKDIR /home/gateway

COPY --chown=gateway:gateway requirements.txt ./
RUN python -m pip install --user --no-cache-dir --only-binary=:all: \
        -r requirements.txt \
        https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl \
    && python -m pip check \
    && python -c "import spacy, tiktoken; spacy.load('en_core_web_sm'); tiktoken.get_encoding('cl100k_base')"

# Use the matching allowlist .dockerignore at the Space repository root.
COPY --chown=gateway:gateway *.py ./
COPY --chown=gateway:gateway providers/*.py ./providers/

EXPOSE 7860
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1"]
