FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements/base.txt requirements/base.txt
RUN pip install --no-cache-dir -r requirements/base.txt \
    && groupadd --gid 10001 zenpos \
    && useradd --uid 10001 --gid zenpos --create-home zenpos
COPY --chown=zenpos:zenpos . .
RUN mkdir -p /app/staticfiles && chown zenpos:zenpos /app/staticfiles
USER zenpos
EXPOSE 8000
CMD ["sh", "-ec", "python manage.py migrate --noinput && python manage.py collectstatic --noinput && exec gunicorn --bind 0.0.0.0:8000 --workers 1 --threads 4 --timeout 120 config.wsgi:application"]
