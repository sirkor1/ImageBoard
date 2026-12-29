FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
COPY requirements.txt /tmp/
RUN pip install --no-cache-dir --disable-pip-version-check -r /tmp/requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client openssl iproute2 wireguard-tools age \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONDONTWRITEBYTECODE=1 ANSIBLE_NOCOLOR=1 ANSIBLE_RETRY_FILES_ENABLED=false
WORKDIR /work/infrastructure/ansible
