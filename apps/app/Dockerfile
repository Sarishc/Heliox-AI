# The web app. Build from the repository root: docker build -f apps/app/Dockerfile .
FROM node:22-alpine AS build
WORKDIR /repo
RUN corepack enable
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/app/package.json apps/app/
COPY packages/config/package.json packages/config/
RUN pnpm install --frozen-lockfile --filter app...
COPY packages packages
COPY apps/app apps/app
# Fixed when the app is built: rebuild after changing one
ARG API_PROXY_TARGET=http://api:8000
ARG NEXT_PUBLIC_SITE_URL
ARG NEXT_PUBLIC_HCAPTCHA_SITE_KEY
ARG NEXT_PUBLIC_LEGAL_NAME
ARG NEXT_PUBLIC_LEGAL_EMAIL
ARG NEXT_PUBLIC_LEGAL_LAW
ENV NEXT_TELEMETRY_DISABLED=1 STANDALONE=1
# Docker passes the arguments above to this command as environment variables
RUN pnpm --filter app build

FROM node:22-alpine
WORKDIR /repo
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000 API_PROXY_TARGET=http://api:8000
COPY --from=build /repo/apps/app/.next/standalone ./
COPY --from=build /repo/apps/app/.next/static apps/app/.next/static
COPY --from=build /repo/apps/app/public apps/app/public
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s CMD wget -qO /dev/null http://127.0.0.1:3000/login || exit 1
CMD ["node", "apps/app/server.js"]
