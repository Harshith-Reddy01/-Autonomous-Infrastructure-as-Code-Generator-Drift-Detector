#!/bin/bash
set -e
echo "🚀 IaC Drift Detector - Setup"
command -v docker >/dev/null 2>&1 || { echo "❌ Install Docker"; exit 1; }
command -v docker compose >/dev/null 2>&1 || { echo "❌ Install docker compose"; exit 1; }
[ -f .env ] || cp .env.example .env
docker compose pull
docker compose build
docker compose up -d
echo "✅ Stack started. Visit http://localhost:3000"
