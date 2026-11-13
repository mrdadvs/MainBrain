#!/bin/bash
#
# Build VideoDB MCP Docker image
# Usage: bash build-mcp.sh
#

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"

echo "📦 Building VideoDB MCP Docker image..."
echo "   Project root: $PROJECT_ROOT"
echo "   Dockerfile: $SCRIPT_DIR/Dockerfile.mcp"

# Build the image
docker build \
  --file "$SCRIPT_DIR/Dockerfile.mcp" \
  --tag "mainbrain-videodb-mcp:1.0" \
  --tag "mainbrain-videodb-mcp:latest" \
  --progress=plain \
  "$PROJECT_ROOT"

echo ""
echo "✅ Build complete!"
echo ""
echo "To test the MCP service independently:"
echo ""
echo "  1. Start the container:"
echo "     docker run -it --rm mainbrain-videodb-mcp:latest"
echo ""
echo "  2. Check health:"
echo "     docker run --rm mainbrain-videodb-mcp:1.0 python3 -c 'from db import SessionLocal; SessionLocal().close(); print(\"✅ OK\")'"
echo ""
echo "To use with docker-compose:"
echo ""
echo "  docker compose -f infra/openclaw/docker-compose.yml build videodb-mcp"
echo "  docker compose -f infra/openclaw/docker-compose.yml up -d videodb-mcp"
echo ""
