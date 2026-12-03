FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /app

# 先装依赖，利用 Docker 层缓存
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# 只拷贝应用包（模板与静态资源在包内）
COPY paperproof /app/paperproof

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=6s --retries=5 \
    CMD python -c "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2); sys.exit(0 if r.status == 200 else 1)"

# 单 worker + 多线程：会话保存在进程内存中，避免多 worker 会话不一致
CMD ["gunicorn", "--workers", "1", "--threads", "8", "--timeout", "60", "--bind", "0.0.0.0:8000", "paperproof.server:app"]
