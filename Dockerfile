FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

ARG PIP_INDEX_URL=https://pypi.org/simple

WORKDIR /app

COPY requirements.txt /app/requirements.txt

RUN pip install --no-cache-dir --index-url ${PIP_INDEX_URL} --upgrade pip setuptools wheel \
    && pip install --no-cache-dir --index-url ${PIP_INDEX_URL} -r /app/requirements.txt

COPY app.py customer_service.py project_settings.py run_server.py wechat_official.py /app/
COPY templates /app/templates
COPY static /app/static
COPY tests /app/tests
COPY knowledge_base /app/knowledge_base
COPY service_mock_data.json /app/service_mock_data.json

EXPOSE 8787

CMD ["python", "app.py"]
