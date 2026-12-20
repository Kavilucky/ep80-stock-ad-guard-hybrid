FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "psycopg[binary]>=3.2,<4"
COPY core.py guard.py /app/
ENV PYTHONUNBUFFERED=1
CMD ["python","guard.py"]
