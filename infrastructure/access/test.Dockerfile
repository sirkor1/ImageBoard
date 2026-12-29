FROM ib-backup:139
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    iproute2 nftables wireguard-tools python3-jwt python3-cryptography && rm -rf /var/lib/apt/lists/*
WORKDIR /work
CMD ["bash", "infrastructure/access/check-vpn.sh"]
