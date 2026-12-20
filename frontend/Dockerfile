# Frontend (Next.js standalone server). Build from frontend/:
#   docker build --build-arg BACKEND_URL=http://backend:8000 -t voice-agent-frontend .
# LIVEKIT_PUBLIC_URL (CSP connect-src) is read by next.config.ts at build time and baked in: rebuild
# to change it. BACKEND_URL (where the /api proxy forwards) is read at run time.
FROM node:22-bookworm-slim@sha256:5ec23b7c622b00547753bc6ffd78085dd868a68aeb41c8e0a1418f033e13d96d AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG BACKEND_URL=http://backend:8000
ARG LIVEKIT_PUBLIC_URL=ws://localhost:7880
ARG NEXT_PUBLIC_BUSINESS_PROFILE=clinic
ENV BACKEND_URL=$BACKEND_URL LIVEKIT_PUBLIC_URL=$LIVEKIT_PUBLIC_URL NEXT_PUBLIC_BUSINESS_PROFILE=$NEXT_PUBLIC_BUSINESS_PROFILE \
    NEXT_OUTPUT=standalone NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:22-bookworm-slim@sha256:5ec23b7c622b00547753bc6ffd78085dd868a68aeb41c8e0a1418f033e13d96d
WORKDIR /app
ARG BACKEND_URL=http://backend:8000
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0 BACKEND_URL=$BACKEND_URL
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
USER node
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:3000/').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
CMD ["node", "server.js"]
