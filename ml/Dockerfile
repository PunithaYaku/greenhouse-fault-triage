# Two images from one base, so training and serving always share library versions.
# The multi-stage layout is adapted from the workshop repository (see NOTICE.md).
FROM public.ecr.aws/docker/library/python:3.13-slim AS base
WORKDIR /opt/program
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
ENV PYTHONUNBUFFERED=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
COPY schema.py .

FROM base AS training
COPY prepare.py train.py evaluate.py ./
ENTRYPOINT ["python", "/opt/program/train.py"]

FROM base AS serving
COPY serve.py .
EXPOSE 8080
ENTRYPOINT ["python", "/opt/program/serve.py"]
CMD ["serve"]
