# Two images from one base, so training and serving always share library versions.
# The multi-stage layout is adapted from the workshop repository (see NOTICE.md).
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS base
WORKDIR /opt/program
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
ENV PYTHONUNBUFFERED=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
COPY schema.py .

# Runs the pipeline steps (prepare, train, evaluate) in AWS Lambda.
FROM base AS steps
COPY requirements-steps.txt .
RUN python -m pip install --no-cache-dir -r requirements-steps.txt
COPY prepare.py train.py evaluate.py steps.py ./
ENTRYPOINT ["python", "-m", "awslambdaric"]
CMD ["steps.handler"]

# Serves the approved model on the SageMaker endpoint.
FROM base AS serving
COPY serve.py .
EXPOSE 8080
ENTRYPOINT ["python", "/opt/program/serve.py"]
CMD ["serve"]
