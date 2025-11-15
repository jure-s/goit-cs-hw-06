FROM python:3.13-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app

ENV HTTP_HOST=0.0.0.0
ENV HTTP_PORT=3000
ENV SOCK_HOST=127.0.0.1
ENV SOCK_PORT=5000

EXPOSE 3000

CMD ["python", "-u", "main.py"]
