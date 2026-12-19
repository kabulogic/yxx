FROM node:22.19-bookworm-slim

WORKDIR /app

COPY pi-agent-service/package*.json ./pi-agent-service/
RUN cd pi-agent-service && npm ci --omit=dev

COPY pi-agent-service/src ./pi-agent-service/src
COPY pi-runtime ./pi-runtime

WORKDIR /app/pi-agent-service

EXPOSE 8090

CMD ["node", "src/server.mjs"]
