.PHONY: build install dev run test clean

# Build the package and Docker image
build:
	uv build

# Install the package as a tool
install: build
	uv tool install --python 3.13 --reinstall .

# Run server with MCP Inspector for development/testing
dev:
	uv run fastmcp dev src/mcp_pyrepl/server.py

# Run server directly (stdio transport by default)
run:
	uv run fastmcp run src/mcp_pyrepl/server.py

# Run server with HTTP transport
run-http:
	uv run python -m mcp_pyrepl.server --transport http --port 8484

# Run tests
test:
	uv run pytest

# Clean build artifacts
clean:
	rm -rf dist/ build/ *.egg-info
	find . -type d -name __pycache__ -exec rm -r {} +
	find . -type f -name "*.pyc" -delete
