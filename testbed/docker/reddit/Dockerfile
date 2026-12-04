ARG FORUM_BASE=webarenaimages/postmill-populated-exposed-withimg@sha256:e5b9d29b26ca911048fb14a8d4806a871b796db85c2991d514a13df2af0e427f
FROM ${FORUM_BASE}
COPY docker/reddit/baseline.json /opt/rtc/baseline.json
COPY configs/reddit/preprocess.json /opt/rtc/preprocess.json
# Preserve the upstream entrypoint, populated PostgreSQL, web server and assets.
# Controller applies preprocess.json on each fresh instance before any injection.
LABEL org.opencontainers.image.source="https://github.com/web-arena-x/webarena" \
      rtc.forum.config="sha256:bd8ae768c200fc4d005672af33fe03d49c9a058ae33997f3d50576e84cf51a1d"
