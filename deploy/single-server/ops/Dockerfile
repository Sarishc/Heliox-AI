# The database's own version, so that its dump and restore tools match
FROM postgres:15-alpine
RUN apk add --no-cache curl openssl python3
COPY heliox_ops.py /usr/local/bin/heliox_ops.py
RUN mkdir /backups && chown postgres:postgres /backups
USER postgres
ENTRYPOINT ["python3", "/usr/local/bin/heliox_ops.py"]
CMD ["run"]
HEALTHCHECK NONE
