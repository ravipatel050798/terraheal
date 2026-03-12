#!/bin/bash

# Ensure we are stopping on first error
set -e

echo "Building TerraHeal Docker Images..."
docker build -t terraheal-api:latest -f Dockerfile.api .
docker build -t terraheal-worker:latest -f Dockerfile.worker .
docker build -t terraheal-tester:latest -f Dockerfile.tester .

echo "Starting TerraHeal Architecture via Docker Compose..."
# Remove any old containers
docker-compose down

# Start the services in detached mode
docker-compose up -d

echo ""
echo "================================================="
echo "Deployment successful! 🚀"
echo "TerraHeal API is available at: http://localhost:8000/docs"
echo "================================================="
echo "To view system logs, run:"
echo "docker-compose logs -f worker"
echo "================================================="
