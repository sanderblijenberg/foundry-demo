# The Foundry hosted agent (Responses protocol on :8088).
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY agent ./agent
RUN useradd --create-home --uid 10001 app
USER app
EXPOSE 8088
CMD ["python", "-m", "agent.main"]
