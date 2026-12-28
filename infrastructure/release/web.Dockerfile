FROM node:24-bookworm-slim AS build
WORKDIR /app
COPY frontend/web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/web/ .
ENV IMAGEBOARD_API_URL=http://api:8080 NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:24-bookworm-slim
WORKDIR /app
ENV IMAGEBOARD_API_URL=http://api:8080 NEXT_TELEMETRY_DISABLED=1 NODE_ENV=production
COPY --from=build /app/package.json /app/next.config.ts ./
COPY --from=build /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/.next ./.next
USER node
CMD ["node", "node_modules/next/dist/bin/next", "start", "-H", "0.0.0.0"]
