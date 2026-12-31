FROM golang:1.26-bookworm@sha256:d82c8c8dab5c865232fec0667bc1d1e7796800739ec1cac0c9ba88dd744adeb0 AS build
WORKDIR /work
COPY database/migrator/ .
RUN CGO_ENABLED=0 go build -mod=readonly -trimpath -o /migrator .
COPY src/Modules/ src/Modules/
RUN find src/Modules -path '*/Persistence/Migrations/*.sql' -exec cp --parents {} /tmp/ \;

FROM scratch
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/
COPY --from=build /migrator /migrator
COPY --from=build /tmp/src/ /sql/src/
COPY database/bootstrap/ /sql/database/bootstrap/
USER 65532:65532
ENTRYPOINT ["/migrator", "-root", "/sql"]
