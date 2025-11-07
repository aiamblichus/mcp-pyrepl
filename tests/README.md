# MCP Code Interpreter Tests

This directory contains tests for the MCP Code Interpreter server.

## Test Structure

- `test_session_manager.py`: Unit tests for the SessionManager class
- `test_helper.py`: Unit tests for the HelperSession class and helper.py functionality
- `test_integration.py`: Integration tests for the SessionManager and HelperSession interaction
- `conftest.py`: Common test fixtures and configuration

## Running the Tests

### Setup

First, install the package with development dependencies:

```bash
pip install -e ".[dev]"
```

### Running All Tests

```bash
pytest
```

### Running Specific Test Files

```bash
pytest tests/test_session_manager.py
pytest tests/test_helper.py
pytest tests/test_integration.py
```

### Running Tests with Coverage

```bash
pytest --cov=src
```

To generate an HTML coverage report:

```bash
pytest --cov=src --cov-report=html
```

Then open `htmlcov/index.html` in your browser.

### Running Only Unit Tests (Skipping Integration Tests)

```bash
pytest -m "not integration"
```

### Running Only Integration Tests

```bash
pytest -m integration
```

## Notes

1. Integration tests use real file system paths but mock the helper process to avoid starting actual subprocesses.
2. Some tests are skipped on Windows due to differences in named pipe implementation.
3. The test environment automatically sets up necessary environment variables in `conftest.py`.
4. Temporary directories are created for test sessions and cleaned up after tests.

## Adding New Tests

When adding new tests:

1. Follow the existing patterns for mocking external dependencies
2. Use pytest fixtures where appropriate to share setup code
3. Add integration tests for key functionality paths
4. For Windows-specific cases, use `@pytest.mark.skipif(sys.platform == "win32", reason="...")` 