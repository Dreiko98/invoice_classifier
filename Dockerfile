FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY invoice_classifier ./invoice_classifier
COPY main.py ./main.py
COPY web.py manage.py ./
COPY validate.py ./validate.py
COPY assets/comunidades.csv ./assets/comunidades.csv
COPY assets/esperado.csv ./assets/esperado.csv

RUN groupadd --gid 10001 invoice && useradd --uid 10001 --gid invoice --no-create-home invoice \
    && mkdir -p /app/data /app/state && chown -R invoice:invoice /app

USER invoice

CMD ["python", "main.py"]
