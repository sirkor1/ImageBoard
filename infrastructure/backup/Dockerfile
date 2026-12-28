FROM ib-ansible:139
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    age openssh-server sudo systemd && rm -f /etc/ssh/ssh_host_* && rm -rf /var/lib/apt/lists/*
RUN test -x /usr/bin/python3 || ln -s /usr/local/bin/python3 /usr/bin/python3
WORKDIR /work/infrastructure/backup
CMD ["bash","trial.sh"]
