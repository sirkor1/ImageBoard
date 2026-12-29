# Загружаемый диск Ubuntu. ВМ запускаются отдельно без внешней сети.
FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09 AS guest
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    linux-image-virtual initramfs-tools systemd-sysv dbus openssh-server sudo \
    iproute2 python3 nftables wireguard-tools iputils-ping && \
    rm -f /etc/ssh/ssh_host_* && rm -rf /var/lib/apt/lists/* && \
    systemctl enable systemd-networkd ssh && systemctl disable ssh.socket && \
    systemctl mask systemd-networkd-wait-online.service && \
    truncate -s 0 /etc/machine-id && \
    cp /boot/vmlinuz-* /kernel && cp /boot/initrd.img-* /initrd

# Локальный источник APT. До Install на диске нет Docker, Nginx и сервисов стенда.
RUN apt-get update && mkdir /packages && \
    apt-get -y --download-only -o Dir::Cache::archives=/packages install \
      ca-certificates chrony unattended-upgrades docker.io docker-compose-v2 python3-apt \
      python3-jwt python3-cryptography gh git nginx certbot age && \
    cd /packages && for f in *.deb; do dpkg-deb -f "$f"; echo "Filename: ./$f"; \
      echo "Size: $(stat -c %s "$f")"; echo "SHA256: $(sha256sum "$f" | cut -d' ' -f1)"; echo; done > Packages && \
    rm /etc/apt/sources.list.d/ubuntu.sources && echo 'deb [trusted=yes] file:/packages ./' >/etc/apt/sources.list && \
    rm -rf /var/lib/apt/lists/* && apt-get update
FROM ib-ansible:139 AS disk
RUN apt-get update && apt-get install -y --no-install-recommends e2fsprogs
COPY --from=guest / /guest/
RUN mkdir -p /guest/dev /guest/proc /guest/sys /guest/run /guest/root/.ssh && \
    chmod 700 /guest/root/.ssh && \
    mke2fs -q -t ext4 -F -d /guest /ubuntu.ext4 4G && gzip -1 /ubuntu.ext4

FROM ib-ansible:139
RUN apt-get update && apt-get install -y --no-install-recommends \
    qemu-system-x86 qemu-utils e2fsprogs iproute2 wireguard-tools iputils-ping && \
    rm -rf /var/lib/apt/lists/*
COPY --from=guest /kernel /initrd /vm/
COPY --from=disk /ubuntu.ext4.gz /vm/
WORKDIR /work/infrastructure/bootstrap
CMD ["python", "-u", "-m", "lab.trial"]
