import os
import sys
import pytest
from pathlib import Path
from unittest.mock import patch
import tempfile
import shutil

# Add the src directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


# Create consistent environment variables for testing
@pytest.fixture(autouse=True)
def setup_test_environment():
    """Set up environment variables for all tests"""
    # Create a temporary directory for logs and other test files
    test_dir = tempfile.mkdtemp(prefix="mcp_test_")

    # Set environment variables
    original_env = os.environ.copy()
    os.environ.update({
        "SESSION_ID": "test_session",
        "ZMQ_IPC_PATH": f"ipc://{Path(test_dir) / 'test_comm.sock'}"
    })
    
    # Yield to let the test run
    yield test_dir
    
    # Restore original environment
    os.environ.clear()
    os.environ.update(original_env)
    
    # Clean up test directory
    try:
        shutil.rmtree(test_dir)
    except (OSError, PermissionError):
        # Ignore cleanup errors on Windows
        pass 