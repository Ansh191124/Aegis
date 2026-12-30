FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY aegis ./aegis
COPY models ./models
RUN useradd --create-home --uid 10001 aegis && mkdir /data && chown aegis /data
USER aegis
# Inside the container it must listen on all interfaces; compose publishes it on localhost only.
ENV AEGIS_HOST=0.0.0.0 AEGIS_PORT=8000 AEGIS_DATA_DIR=/data
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/readyz', timeout=4)"
CMD ["python", "-m", "aegis", "serve"]
