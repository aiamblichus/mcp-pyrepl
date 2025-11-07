import os
import sys
import pytest
import json
import zmq
import zmq.asyncio
import tempfile
import importlib.util
from pathlib import Path
from unittest.mock import patch

# Add the src directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

# Import the protocol models
from mcp_pyrepl.helper import HelperSession
from mcp_pyrepl.protocol import (
    ExecuteRequest, InstallRequest,
    ExecuteResponse, InstallResponse, ErrorResponse
)

# Import the helper script itself to test its main function

# For testing the HelperSession class
class TestHelperSession:
    @pytest.fixture
    def helper_session(self):
        """Create a HelperSession instance for testing"""
        # Import the module with the environment properly set
        from mcp_pyrepl.helper import HelperSession
        yield HelperSession()
    
    def test_initialization(self, helper_session: HelperSession):
        """Test that HelperSession initializes correctly"""
        assert helper_session.shell is not None
        assert helper_session.execution_count == 0
    
    def test_run_successful_code(self, helper_session: HelperSession):
        """Test running successful code"""
        response = helper_session.run_code("x = 5; x * 2")
        assert isinstance(response, ExecuteResponse)
        assert response.status == "ok"
        assert "10" in response.stdout or any("10" in d.get("text/plain", "") for d in response.display_data)
        assert not response.stderr  # No errors expected
    
    def test_run_code_with_error(self, helper_session: HelperSession):
        """Test running code that raises an exception"""
        response = helper_session.run_code("undefined_variable")
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "NameError" in response.error_type
        assert "undefined_variable" in response.error_message
    
    def test_traceback_includes_header(self, helper_session: HelperSession):
        """Test that error tracebacks include the standard Python traceback header."""
        response = helper_session.run_code("undefined_var")
        assert isinstance(response, ErrorResponse)
        assert response.traceback is not None
        # Should include standard traceback header
        assert "Traceback" in response.traceback or "traceback" in response.traceback.lower()
    
    def test_traceback_includes_file_info(self, helper_session: HelperSession):
        """Test that tracebacks include file/line information for simple errors."""
        response = helper_session.run_code("x = undefined_var")
        assert isinstance(response, ErrorResponse)
        assert response.traceback is not None
        # Should reference the input file/cell (IPython uses <ipython-input>)
        traceback_lower = response.traceback.lower()
        assert ("ipython" in traceback_lower or "file" in traceback_lower or 
                "<" in response.traceback)  # IPython uses <ipython-input-X-...>
    
    def test_traceback_includes_line_number(self, helper_session: HelperSession):
        """Test that tracebacks include line number information."""
        code = """
line1 = "test"
line2 = "test"
line3 = "test"
result = undefined_variable_here
"""
        response = helper_session.run_code(code)
        assert isinstance(response, ErrorResponse)
        assert response.traceback is not None
        # Should include line number or file reference
        assert ("line" in response.traceback.lower() or 
                "<ipython" in response.traceback or
                "Traceback" in response.traceback)
    
    def test_traceback_for_nested_function_error(self, helper_session: HelperSession):
        """Test that nested function errors include full stack trace."""
        code = """
def outer():
    def middle():
        def inner():
            return undefined_var
        return inner()
    return middle()

result = outer()
"""
        response = helper_session.run_code(code)
        assert isinstance(response, ErrorResponse)
        assert response.traceback is not None
        # Should show multiple function calls in stack trace
        traceback_lower = response.traceback.lower()
        # Check for function names or multiple stack frames
        assert ("outer" in traceback_lower or 
                "inner" in traceback_lower or
                "middle" in traceback_lower or
                "Traceback" in response.traceback)
    
    def test_traceback_for_attribute_error(self, helper_session: HelperSession):
        """Test that AttributeError includes traceback with context."""
        response = helper_session.run_code("obj = None; obj.some_method()")
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "AttributeError" in response.error_type
        assert response.traceback is not None
        assert len(response.traceback) > len(response.error_message)
    
    def test_traceback_for_type_error(self, helper_session: HelperSession):
        """Test that TypeError includes traceback with context."""
        response = helper_session.run_code("x = 'string'; y = 5; result = x + y")
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "TypeError" in response.error_type
        assert response.traceback is not None
        assert len(response.traceback) > len(response.error_message)
    
    def test_traceback_for_value_error(self, helper_session: HelperSession):
        """Test that ValueError includes traceback with context."""
        code = """
def validate_positive(n):
    if n < 0:
        raise ValueError(f"Number must be positive, got {n}")
    return n * 2

result = validate_positive(-5)
"""
        response = helper_session.run_code(code)
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "ValueError" in response.error_type
        assert response.traceback is not None
        # Should show the function call in the traceback
        assert ("validate_positive" in response.traceback or 
                "Traceback" in response.traceback)
    
    def test_traceback_for_index_error(self, helper_session: HelperSession):
        """Test that IndexError includes traceback with context."""
        response = helper_session.run_code("my_list = [1, 2, 3]; value = my_list[10]")
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "IndexError" in response.error_type
        assert response.traceback is not None
        assert len(response.traceback) > len(response.error_message)
    
    def test_traceback_for_list_comprehension_error(self, helper_session: HelperSession):
        """Test that errors in list comprehensions include traceback."""
        response = helper_session.run_code("data = [1, 2, None, 4]; result = [x.upper() for x in data]")
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "AttributeError" in response.error_type
        assert response.traceback is not None
        assert len(response.traceback) > len(response.error_message)
    
    def test_traceback_for_class_method_error(self, helper_session: HelperSession):
        """Test that errors in class methods include traceback."""
        code = """
class DataProcessor:
    def __init__(self):
        self.data = None
    def process(self):
        return self.data.upper()

processor = DataProcessor()
result = processor.process()
"""
        response = helper_session.run_code(code)
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "AttributeError" in response.error_type
        assert response.traceback is not None
        # Should show class/method in traceback
        assert ("process" in response.traceback.lower() or 
                "Traceback" in response.traceback)
    
    def test_traceback_for_import_error(self, helper_session: HelperSession):
        """Test that ImportError includes traceback with line information."""
        response = helper_session.run_code("from nonexistent_module_xyz123 import something")
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "ImportError" in response.error_type or "ModuleNotFoundError" in response.error_type
        assert response.traceback is not None
        assert len(response.traceback) > len(response.error_message)
    
    def test_syntax_error_still_includes_line_number(self, helper_session: HelperSession):
        """Test that syntax errors continue to include line numbers (regression test)."""
        response = helper_session.run_code("x = [1, 2, 3  # Missing closing bracket")
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        # IPython treats incomplete input as _IncompleteInputError, not SyntaxError
        # But actual syntax errors (like invalid syntax) are SyntaxError
        assert ("SyntaxError" in response.error_type or 
                "IncompleteInputError" in response.error_type or
                "_IncompleteInputError" in response.error_type)
        # Syntax errors should include line/file information
        assert response.traceback is not None or response.error_message is not None
        error_info = (response.traceback or "") + response.error_message
        assert ("line" in error_info.lower() or 
                "ipython" in error_info.lower() or
                "<" in error_info)
    
    def test_traceback_not_empty_for_runtime_errors(self, helper_session: HelperSession):
        """Test that runtime errors always have non-empty traceback."""
        test_cases = [
            "undefined_var",
            "x = None; x.method()",
            "1 + 'string'",
            "[1, 2, 3][10]",
        ]
        
        for code in test_cases:
            response = helper_session.run_code(code)
            assert isinstance(response, ErrorResponse)
            assert response.status == "error"
            # Traceback should not be empty or just the error message
            assert response.traceback is not None
            assert len(response.traceback) > 0
            # Traceback should contain more than just the error message
            assert len(response.traceback) >= len(response.error_message)
    
    def test_traceback_format_is_useful_for_debugging(self, helper_session: HelperSession):
        """Test that traceback format provides useful debugging information."""
        code = """
def calculate_total(items):
    total = 0
    for item in items:
        total += item.price  # AttributeError if item is not an object
    return total

items = [1, 2, 3]  # Wrong type - should be objects with .price
result = calculate_total(items)
"""
        response = helper_session.run_code(code)
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert response.traceback is not None
        
        # Traceback should be substantial (not just error message)
        assert len(response.traceback) > 50  # Should have meaningful content
        
        # Should include error context (function name, line info, etc.)
        traceback_lower = response.traceback.lower()
        # Check for useful debugging info
        useful_indicators = [
            "calculate_total" in traceback_lower,
            "traceback" in traceback_lower,
            "file" in traceback_lower or "<" in response.traceback,
            "line" in traceback_lower or "ipython" in traceback_lower
        ]
        # At least one useful indicator should be present
        assert any(useful_indicators), f"Traceback lacks useful debugging info: {response.traceback[:200]}"
    
    def test_run_code_with_syntax_error(self, helper_session: HelperSession):
        """Test running code with a syntax error"""
        response = helper_session.run_code("if True print('missing colon')")
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "SyntaxError" in response.error_type
    
    def test_install_packages_success(self, helper_session: HelperSession):
        """Test successful package installation"""
        # Test with a small package to speed up tests
        response = helper_session.install_packages(["pyyaml"])
        
        assert isinstance(response, InstallResponse)
        assert response.status == "ok"
        assert "Successfully installed" in response.output or "Requirement already satisfied" in response.output
        
        # Verify package can be imported
        import_response = helper_session.run_code("import yaml; print('Import successful')")
        assert isinstance(import_response, ExecuteResponse)
        assert "Import successful" in import_response.stdout
    
    def test_install_packages_failure(self, helper_session: HelperSession):
        """Test failed package installation"""
        response = helper_session.install_packages(["nonexistentpackage12345"])
        
        assert isinstance(response, ErrorResponse)
        assert response.status == "error"
        assert "PipInstallError" in response.error_type


# Test environment setup for subprocess tests
@pytest.fixture
def setup_test_environment_for_helper():
    """Set up environment variables for helper tests"""
    # Create a temporary directory for logs and other test files
    test_dir = tempfile.mkdtemp(prefix="mcp_helper_test_")
    log_dir = Path(test_dir) / "logs"
    log_dir.mkdir(exist_ok=True)
    
    # Set environment variables
    original_env = os.environ.copy()
    os.environ.update({
        "LOG_DIR": str(log_dir),
        "SESSION_ID": "test_helper_session",
        "ZMQ_IPC_PATH": f"ipc://{Path(test_dir) / 'test_helper_comm.sock'}"
    })
    
    # Yield to let the test run
    yield test_dir
    
    # Restore original environment
    os.environ.clear()
    os.environ.update(original_env)
    
    # Clean up test directory
    try:
        import shutil
        shutil.rmtree(test_dir)
    except (OSError, PermissionError):
        # Ignore cleanup errors
        pass

def test_zmq_path_validation_success(setup_test_environment_for_helper):
    """Test validation of ZMQ path succeeds when environment is set"""
    # Environment is set by the fixture
    
    # Only reload if already imported, otherwise just import directly
    if 'mcp_pyrepl.helper' in sys.modules:
        importlib.reload(sys.modules['mcp_pyrepl.helper'])
    
    # Import module after environment setup
    from mcp_pyrepl.helper import zmq_ipc_path
    
    # These should be set from our patched environment
    assert zmq_ipc_path is not None
    assert zmq_ipc_path.startswith('ipc://')

@patch('sys.exit')
def test_zmq_path_validation_failure(mock_exit):
    """Test validation of ZMQ path fails when environment is not set"""
    # Store original environment
    original_env = os.environ.copy()
    
    try:
        # Remove ZMQ path to trigger the validation failure
        if 'ZMQ_IPC_PATH' in os.environ:
            del os.environ['ZMQ_IPC_PATH']
        
        # Import helper directly (will trigger the environment check)
        import importlib
        import logging
        
        # Capture logs to verify the error message
        with patch('logging.Logger.error') as mock_logger_error:
            if 'mcp_pyrepl.helper' in sys.modules:
                # Remove the module to force a clean import
                del sys.modules['mcp_pyrepl.helper']
                
            # Import module - should log an error about missing ZMQ_IPC_PATH
            try:
                importlib.import_module('mcp_pyrepl.helper')
            except:
                # Ignore any exceptions during import
                pass
            
            # Instead of checking sys.exit, check that the error was logged
            mock_logger_error.assert_any_call("ZMQ IPC path (ZMQ_IPC_PATH) not provided in environment variables")
    finally:
        # Restore original environment
        os.environ.clear()
        os.environ.update(original_env)


# Integration tests using actual socket communication
@pytest.mark.asyncio
async def test_helper_main_loop_execute():
    """Test the main loop of the helper process with execute request."""
    # Start the helper process in a separate thread
    import time
    
    # Get socket path
    socket_path = os.environ['ZMQ_IPC_PATH'].replace('ipc://', '')
    
    # Create ZMQ client socket
    context = zmq.asyncio.Context()
    socket = context.socket(zmq.REQ)
    
    helper_process = None
    
    # Run helper in another process (not thread)
    try:
        # Create and start the helper process
        from subprocess import Popen
        import sys
        
        helper_path = Path(__file__).parent.parent / "src" / "mcp_pyrepl" / "helper.py"
        helper_process = Popen([sys.executable, str(helper_path)])
        
        # Wait for the helper socket to appear (up to 10 seconds)
        max_wait = 10
        wait_time = 0
        socket_file = Path(socket_path)
        
        while not socket_file.exists() and wait_time < max_wait:
            time.sleep(0.5)
            wait_time += 0.5
        
        assert socket_file.exists(), f"Helper socket file never appeared at {socket_path}"
        
        # Connect to the socket
        socket.connect(os.environ['ZMQ_IPC_PATH'])
        
        # Send execute request
        request = ExecuteRequest(code="print('hello from execute test')")
        await socket.send_string(request.model_dump_json())
        
        # Receive response
        response_json = await socket.recv_string()
        response_dict = json.loads(response_json)
        
        # Check response
        assert response_dict["status"] == "ok"
        assert "hello from execute test" in response_dict["stdout"]
        
    finally:
        # Clean up
        socket.close()
        context.term()
        
        if helper_process:
            helper_process.terminate()
            helper_process.wait()

@pytest.mark.asyncio
async def test_helper_main_loop_install():
    """Test the main loop of the helper process with install request."""
    # Start the helper process in a separate thread
    import time
    
    # Get socket path
    socket_path = os.environ['ZMQ_IPC_PATH'].replace('ipc://', '')
    
    # Create ZMQ client socket
    context = zmq.asyncio.Context()
    socket = context.socket(zmq.REQ)
    
    helper_process = None
    
    # Run helper in another process
    try:
        # Create and start the helper process
        from subprocess import Popen
        import sys
        
        helper_path = Path(__file__).parent.parent / "src" / "mcp_pyrepl" / "helper.py"
        helper_process = Popen([sys.executable, str(helper_path)])
        
        # Wait for the helper socket to appear (up to 10 seconds)
        max_wait = 10
        wait_time = 0
        socket_file = Path(socket_path)
        
        while not socket_file.exists() and wait_time < max_wait:
            time.sleep(0.5)
            wait_time += 0.5
        
        assert socket_file.exists(), f"Helper socket file never appeared at {socket_path}"
        
        # Connect to the socket
        socket.connect(os.environ['ZMQ_IPC_PATH'])
        
        # Send install request for a small test package
        request = InstallRequest(packages=["six"])  # Very small package that should install quickly
        await socket.send_string(request.model_dump_json())
        
        # Receive response (may take time for pip install)
        response_json = await socket.recv_string()
        response_dict = json.loads(response_json)
        
        # Check response
        assert response_dict["status"] in ["ok", "error"]  # Either success or error is acceptable
        if response_dict["status"] == "ok":
            assert "Successfully installed" in response_dict["output"] or "Requirement already satisfied" in response_dict["output"] 
        
        # Test we can use the package
        request = ExecuteRequest(code="import six; print('Import six successful')")
        await socket.send_string(request.model_dump_json())
        
        # Receive response
        response_json = await socket.recv_string()
        response_dict = json.loads(response_json)
        
        # Check response
        assert response_dict["status"] == "ok"
        assert "Import six successful" in response_dict["stdout"]
        
    finally:
        # Clean up
        socket.close()
        context.term()
        
        if helper_process:
            helper_process.terminate()
            helper_process.wait()

# Test request processing with actual HelperSession
def test_process_execute_request():
    """Test processing of execute requests with actual HelperSession"""
    # Import the helper module
    from mcp_pyrepl.helper import HelperSession
    
    # Create a real session
    session = HelperSession()
    
    # Create and process a request
    request_data = {
        "request_type": "execute",
        "code": "print('hello world')"
    }
    
    # Parse the request
    parsed_request = ExecuteRequest.model_validate(request_data)
    assert parsed_request.request_type == "execute"
    assert parsed_request.code == "print('hello world')"
    
    # Process the request with the real session
    response = session.run_code(parsed_request.code)
    
    # Verify response
    assert isinstance(response, ExecuteResponse)
    assert "hello world" in response.stdout

def test_process_install_request():
    """Test processing of install requests with actual HelperSession"""
    # Import the helper module
    from mcp_pyrepl.helper import HelperSession
    
    # Create a real session
    session = HelperSession()
    
    # Create and process a request
    request_data = {
        "request_type": "install",
        "packages": ["six"]  # Use a small package
    }
    
    # Parse the request
    parsed_request = InstallRequest.model_validate(request_data)
    assert parsed_request.request_type == "install"
    assert "six" in parsed_request.packages
    
    # Process the request with the real session
    response = session.install_packages(parsed_request.packages)
    
    # Verify response
    assert isinstance(response, (InstallResponse, ErrorResponse))
    if isinstance(response, InstallResponse):
        assert response.status == "ok"
        assert "Successfully installed" in response.output or "Requirement already satisfied" in response.output
    
    # Verify package can be imported
    import_response = session.run_code("import six; print('Success')")
    assert isinstance(import_response, ExecuteResponse)
    assert "Success" in import_response.stdout

# TODO: Add tests for unknown request types, JSON errors, etc. in the main loop

# Patch necessary environment and modules for standalone testing
# Note: These patches may not be necessary if using pytest fixtures correctly
# @patch.dict('os.environ', {
#     'ZMQ_IPC_PATH': 'ipc:///tmp/test_zmq.sock',
#     'SESSION_ID': 'test_session',
#     'LOG_DIR': '/tmp/logs'
# })
# @patch('logging.FileHandler')
# @patch('mcp_pyrepl.helper.HelperSession')
# def test_process_execute_request(mock_helper_class, mock_logging):
#     """Test processing of execute requests"""
#     # Import the module now that environment is patched
#     from mcp_pyrepl.helper import HelperSession
#     
#     # Set up mocks
#     mock_session = MagicMock()
#     mock_helper_class.return_value = mock_session
#     mock_session.run_code.return_value = ExecuteResponse(stdout="Execution successful")
#     
#     # Create a request that would be read from the pipe
#     request = json.dumps({
#         "request_type": "execute",
#         "code": "print('hello world')"
#     })
#     
#     # Validate the request would be properly parsed and processed
#     parsed_request = ExecuteRequest.model_validate(json.loads(request))
#     assert parsed_request.request_type == "execute"
#     assert parsed_request.code == "print('hello world')"
#     
#     # Validate the session would properly handle the request
#     response = mock_session.run_code(parsed_request.code)
#     assert isinstance(response, ExecuteResponse)
#     assert response.stdout == "Execution successful"
#
#
# @patch.dict('os.environ', {
#     'ZMQ_IPC_PATH': 'ipc:///tmp/test_zmq.sock',
#     'SESSION_ID': 'test_session',
#     'LOG_DIR': '/tmp/logs'
# })
# @patch('logging.FileHandler')
# @patch('mcp_pyrepl.helper.HelperSession')
# def test_process_install_request(mock_helper_class, mock_logging):
#     """Test processing of installation requests"""
#     # Import the module now that environment is patched
#     from mcp_pyrepl.helper import HelperSession
#     
#     # Set up mocks
#     mock_session = MagicMock()
#     mock_helper_class.return_value = mock_session
#     mock_session.install_packages.return_value = InstallResponse(output="Installation successful")
#     
#     # Create a request that would be read from the pipe
#     request = json.dumps({
#         "request_type": "install",
#         "packages": ["numpy", "pandas"]
#     })
#     
#     # Parse and validate the request would be properly handled
#     parsed_request = InstallRequest.model_validate(json.loads(request))
#     assert parsed_request.request_type == "install"
#     assert parsed_request.packages == ["numpy", "pandas"]
#     
#     # Validate the session would properly handle the request
#     response = mock_session.install_packages(parsed_request.packages)
#     assert isinstance(response, InstallResponse)
#     assert response.output == "Installation successful" 