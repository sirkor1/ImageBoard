FROM ib-ansible:139
RUN apt-get update && apt-get install -y --no-install-recommends nginx openssl
CMD ["python", "proxy_trial.py"]
