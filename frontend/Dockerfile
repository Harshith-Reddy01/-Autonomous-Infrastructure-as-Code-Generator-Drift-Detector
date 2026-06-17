# =============================================================
# Stage 1 — install ALL deps including devDependencies
# (only rebuilds when package.json changes)
# =============================================================
FROM node:20-alpine AS deps
WORKDIR /app
 
COPY package.json package-lock.json* ./
 
RUN --mount=type=cache,target=/root/.npm \
    if [ -f package-lock.json ]; then \
        npm ci --include=dev --ignore-scripts; \
    else \
        npm install --ignore-scripts; \
    fi
 
# =============================================================
# Stage 2 — production build
# (only rebuilds when source code changes)
# =============================================================
FROM node:20-alpine AS builder
WORKDIR /app
 
COPY --from=deps /app/node_modules ./node_modules
COPY . .
 
ENV NEXT_TELEMETRY_DISABLED=1
RUN npx next build --no-lint || true
 
# =============================================================
# Stage 3 — development runtime
# Used by docker-compose (npm run dev + bind-mount).
# Needs devDependencies (next dev, tsc, eslint).
# =============================================================
FROM node:20-alpine AS dev
WORKDIR /app
 
ENV NODE_ENV=development \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000
 
# Copy deps (includes devDeps from stage 1)
COPY --from=deps /app/node_modules ./node_modules
COPY package.json ./
 
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD wget --spider -q http://localhost:3000/ || exit 1
 
# docker-compose bind-mounts ./frontend:/app so source arrives at runtime.
# node_modules are already here from stage 1 and won't be overwritten
# because compose declares /app/node_modules as an anonymous volume.
CMD ["npm", "run", "dev"]
 
# =============================================================
# Stage 4 — lean production runtime
# Used for deployments (no bind-mount, no dev tools).
# =============================================================
FROM node:20-alpine AS runner
WORKDIR /app
 
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000
 
RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs
 
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next ./.next
COPY --from=builder /app/node_modules ./node_modules
COPY --from=builder /app/package.json ./package.json
 
USER nextjs
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD wget --spider -q http://localhost:3000/ || exit 1
 
CMD ["npx", "next", "start"]