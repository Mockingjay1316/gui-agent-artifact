FROM node:24.9.0-bookworm-slim
WORKDIR /opt/harness
RUN npm install --omit=dev --save-exact @deepseek-ai/dsh@0.2.2-rc.3 @deepseek-ai/dsh-mcp-client@0.2.2-rc.3
COPY docker/harness/ /opt/harness/config/
ENV DSH_HOME=/output/dsh DSH_TELEMETRY_DISABLED=1 DSH_PERMISSION_MODE=danger-full-access
RUN mkdir -p /output /work /input
WORKDIR /work
ENTRYPOINT ["node", "/opt/harness/config/entrypoint.mjs"]
