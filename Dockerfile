FROM python:3.13 AS dependencies
WORKDIR /build
COPY backend/requirements.txt scripts/pillow_backport.py ./
RUN python -m venv /opt/training && /opt/training/bin/pip install --no-cache-dir -r requirements.txt && /opt/training/bin/python pillow_backport.py

FROM python:3.13-slim
COPY --from=dependencies /opt/training /opt/training
ENV PATH="/opt/training/bin:${PATH}"
ARG BRAND=default
ENV BRAND=$BRAND
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN useradd --uid 10001 --create-home app
COPY backend/ .
COPY shared/ ./shared/
ENV LOCALE_ROOT=/app/shared/locales
RUN mkdir -p media staticfiles && chown -R app:app /app
USER app
RUN DEBUG=true python manage.py collectstatic --noinput
EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "120"]
