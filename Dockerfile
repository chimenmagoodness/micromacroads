# syntax=docker/dockerfile:1
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DEFAULT_TIMEOUT=300
WORKDIR /app
COPY requirements/ /app/requirements/
RUN --mount=type=cache,target=/root/.cache/pip pip install --retries 5 -r requirements/production.txt
COPY . /app/
RUN DJANGO_SETTINGS_MODULE=config.settings.production python manage.py collectstatic --noinput
ENV DJANGO_SETTINGS_MODULE=config.settings.production
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000"]
