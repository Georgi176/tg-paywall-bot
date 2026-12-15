FROM python:3.12-slim

WORKDIR /app
COPY paywall_bot ./paywall_bot
COPY main.py ./

ENV PYTHONUNBUFFERED=1
ENV PAYWALL_DB_PATH=/data/paywall.db
ENV WEBHOOK_PORT=8080

EXPOSE 8080
VOLUME ["/data"]
CMD ["python", "main.py", "--seed"]
