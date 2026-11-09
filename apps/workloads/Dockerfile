# One image for every MedCare workload; the command picks which one runs.
FROM python:3.12.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY medcare/ medcare/
COPY *.py ./

# Not root: none of the workloads needs it.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin medcare
USER 10001
