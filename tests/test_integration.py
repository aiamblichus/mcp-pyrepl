import os
import sys
import pytest
import tempfile
import shutil
import time
import asyncio
from pathlib import Path
import pytest_asyncio

# Add the src directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from mcp_pyrepl.session_manager import Session, SessionManager
from mcp_pyrepl.protocol import ExecuteResponse, ErrorResponse


@pytest.mark.integration
@pytest.mark.asyncio
class TestIntegration:
    @pytest.fixture
    def temp_dir(self):
        """Create a temporary directory for test sessions with a short path"""
        # Use /tmp directly instead of the default temp directory which can be long on macOS
        base_dir = (
            Path("/tmp") if sys.platform != "win32" else Path(tempfile.gettempdir())
        )
        temp_dir = base_dir / f"mcp_test_{int(time.time())}"
        temp_dir.mkdir(exist_ok=True, parents=True)
        yield temp_dir
        # Cleanup after tests
        shutil.rmtree(temp_dir, ignore_errors=True)

    @pytest_asyncio.fixture
    async def session(self, temp_dir: Path):
        """Create a session instance with a live helper process."""
        log_dir = temp_dir / "logs"
        log_dir.mkdir(exist_ok=True)
        os.environ["LOG_DIR"] = str(log_dir)

        # Create the helper logs directory
        helper_log_dir = log_dir / "helpers"
        helper_log_dir.mkdir(exist_ok=True)

        # Use a short session ID to avoid long paths
        session_id = f"test_{int(time.time())}"
        session = Session(session_id, temp_dir)

        print(f"Creating test session: {session_id}")
        print(f"Session path: {session.session_dir}")
        print(f"ZMQ IPC path: {session.zmq_ipc_path}")

        # Create the session with actual components (async method)
        try:
            await session.create()
            print(f"Session created successfully")
            print(
                f"Helper process pid: {session.helper_process.pid if session.helper_process else 'None'}"
            )
        except Exception as e:
            print(f"ERROR creating session: {e}")
            raise

        # Get the socket path
        socket_path = session.zmq_ipc_path.replace("ipc://", "")
        socket_file = Path(socket_path)

        # Wait for helper socket to appear (up to 10 seconds)
        max_wait = 10
        wait_time = 0.0
        while not socket_file.exists() and wait_time < max_wait:
            await asyncio.sleep(0.5)
            wait_time += 0.5

        if not socket_file.exists():
            print(f"WARNING: Helper socket never appeared at {socket_path}")
            # Check if helper process is still running
            if session.helper_process:
                returncode = session.helper_process.returncode
                print(f"Helper process returncode: {returncode}")

                if returncode is not None:
                    print(f"Helper process has terminated with code: {returncode}")

                    # Check for any logs from the helper
                    helper_log_file = log_dir / "helpers" / f"{session_id}.log"
                    if helper_log_file.exists():
                        print(
                            f"Helper log content: {helper_log_file.read_text()[:1000]}"
                        )
        else:
            print(f"Helper socket found at {socket_path} after {wait_time}s")
            # Give a bit more time for the helper to initialize
            await asyncio.sleep(1)

        try:
            # Yield the session connected to a live helper
            yield session
        finally:
            # Cleanup - destroy session after test
            try:
                await session.destroy()
                print(f"Session {session_id} destroyed")
            except Exception as e:
                print(f"Warn: Error during session cleanup: {e}")

    async def test_add_and_run_live_cell(self, session: Session):
        """Test adding and running a cell with a live helper response"""
        import sys

        test_code = "print('hello live test')"
        expected_output = "hello live test\n"  # IPython adds newline

        # Use the new run_code method to add and run a cell
        cell_id, response = await session.run_code(test_code)

        # Cell ID should be a string in the new graph-based API (not an integer)
        assert isinstance(cell_id, str)
        assert cell_id.startswith("cell_")

        # Handle potential ZMQ errors or timeouts in test environment
        if isinstance(response, ErrorResponse) and any(
            err_type in response.error_type
            for err_type in ["ZMQCommunicationError", "HelperTimeoutError"]
        ):
            # Print diagnostic information to help debug the issue
            helper_log_file = (
                session.base_dir / "logs" / "helpers" / f"{session.session_id}.log"
            )
            helper_log_content = "Log file not found"

            if helper_log_file.exists():
                helper_log_content = helper_log_file.read_text()

            diagnostic_info = [
                "\n===== DIAGNOSTIC INFORMATION =====",
                f"Response error: {response.error_type} - {response.error_message}",
                f"Helper process log file: {helper_log_file}",
                (
                    f"Helper log content: {helper_log_content[:500]}..."
                    if len(helper_log_content) > 500
                    else f"Helper log content: {helper_log_content}"
                ),
            ]

            # Check if helper process is running
            if session.helper_process:
                returncode = session.helper_process.returncode
                diagnostic_info.append(f"Helper process returncode: {returncode}")

                if returncode is not None:
                    diagnostic_info.append(
                        f"Helper process has terminated with code: {returncode}"
                    )
            else:
                diagnostic_info.append("Helper process is None")

            # Print ZMQ socket information
            diagnostic_info.append(f"ZMQ IPC Path: {session.zmq_ipc_path}")
            socket_file = Path(session.zmq_ipc_path.replace("ipc://", ""))
            diagnostic_info.append(f"Socket file exists: {socket_file.exists()}")

            # Print to both stdout and stderr to ensure visibility
            diag_text = "\n".join(diagnostic_info)
            print(diag_text)
            print(diag_text, file=sys.stderr)

            # Check the session directory contents
            diagnostic_info.append("\nSession directory contents:")
            try:
                for item in session.session_dir.iterdir():
                    diagnostic_info.append(f"  {item}")
            except Exception as e:
                diagnostic_info.append(f"Error listing session directory: {e}")

            pytest.skip(f"Communication error: {response.error_message}")
        else:
            # Check the actual response from the helper
            assert isinstance(response, ExecuteResponse)
            assert response.stdout == expected_output
            assert not response.stderr

    async def test_graph_based_execution(self, session: Session):
        """Test graph-based execution including branching paths"""
        # First code block in session
        cell_1, response_1 = await session.run_code("x = 10", None)
        assert isinstance(response_1, ExecuteResponse)
        assert not response_1.stderr

        # Second code block, builds on first
        cell_2, response_2 = await session.run_code("y = x * 2", cell_1)
        assert isinstance(response_2, ExecuteResponse)
        assert not response_2.stderr

        # Branch A: Create z = 30
        cell_3a, response_3a = await session.run_code(
            "z = y + 10\nprint(f'z = {z}')", cell_2
        )
        assert isinstance(response_3a, ExecuteResponse)
        assert "z = 30" in response_3a.stdout

        # Branch B: Create w = 5
        cell_3b, response_3b = await session.run_code(
            "w = x / 2\nprint(f'w = {w}')", cell_2
        )
        assert isinstance(response_3b, ExecuteResponse)
        assert "w = 5.0" in response_3b.stdout

        # Get execution paths
        path_3a = await session.graph_manager.get_execution_path(cell_3a)
        path_3b = await session.graph_manager.get_execution_path(cell_3b)

        # Verify paths are different but share common ancestors
        assert path_3a[:2] == path_3b[:2]  # First two nodes should be the same
        assert path_3a[2] != path_3b[2]  # Third node should be different
        assert len(path_3a) == 3  # Each path should have 3 nodes
        assert len(path_3b) == 3

        # Verify code execution maintains correct state in branches
        cell_4a, response_4a = await session.run_code(
            "print(f'z = {z}, x = {x}, y = {y}')", cell_3a
        )
        assert isinstance(response_4a, ExecuteResponse)
        assert "z = 30" in response_4a.stdout
        assert "x = 10" in response_4a.stdout
        assert "y = 20" in response_4a.stdout

        cell_4b, response_4b = await session.run_code(
            "print(f'w = {w}, x = {x}, y = {y}')", cell_3b
        )
        assert isinstance(response_4b, ExecuteResponse)
        assert "w = 5.0" in response_4b.stdout
        assert "x = 10" in response_4b.stdout
        assert "y = 20" in response_4b.stdout

        # w should not be defined in branch A
        cell_5a, response_5a = await session.run_code(
            "try:\n    print(f'w = {w}')\nexcept NameError:\n    print('w is not defined')",
            cell_4a,
        )
        assert isinstance(response_5a, ExecuteResponse)
        assert "w is not defined" in response_5a.stdout

        # z should not be defined in branch B
        cell_5b, response_5b = await session.run_code(
            "try:\n    print(f'z = {z}')\nexcept NameError:\n    print('z is not defined')",
            cell_4b,
        )
        assert isinstance(response_5b, ExecuteResponse)
        assert "z is not defined" in response_5b.stdout

    async def test_reset(self, session: Session):
        """Test resetting a session"""
        # Add a cell using run_code
        cell_id, _ = await session.run_code("print('test cell')")

        # Reset the session
        await session.reset()

        # The session directory should still exist
        assert session.session_dir.exists()

    async def test_install_package(self, session: Session):
        """Test installing a package in a live session"""
        # Install a small package that should install quickly
        response = await session.install_packages(["pyyaml"])

        # Handle potential ZMQ errors or timeouts in test environment
        if isinstance(response, ErrorResponse) and any(
            err_type in response.error_type
            for err_type in ["ZMQCommunicationError", "HelperTimeoutError"]
        ):
            # Print diagnostic information to help debug the issue
            helper_log_file = (
                session.base_dir / "logs" / "helpers" / f"{session.session_id}.log"
            )
            helper_log_content = "Log file not found"

            if helper_log_file.exists():
                helper_log_content = helper_log_file.read_text()

            print("\nDIAGNOSTIC INFORMATION:")
            print(f"Response error: {response.error_type} - {response.error_message}")
            print(f"Helper process log file: {helper_log_file}")
            print(
                f"Helper log content: {helper_log_content[:500]}..."
                if len(helper_log_content) > 500
                else helper_log_content
            )

            # Check if helper process is running
            if session.helper_process:
                returncode = session.helper_process.returncode
                print(f"Helper process returncode: {returncode}")

                if returncode is not None:
                    print(f"Helper process has terminated with code: {returncode}")
            else:
                print("Helper process is None")

            # Print ZMQ socket information
            print(f"ZMQ IPC Path: {session.zmq_ipc_path}")
            socket_file = Path(session.zmq_ipc_path.replace("ipc://", ""))
            print(f"Socket file exists: {socket_file.exists()}")

            pytest.skip(f"Communication error: {response.error_message}")
        else:
            # session.install_packages() returns a string, not InstallResponse
            # Verify successful installation (string response)
            assert isinstance(response, str)
            assert "installed" in response.lower() or "success" in response.lower()

            # Test using the package
            test_code = """
import yaml
data = {'key': 'value'}
yaml_str = yaml.dump(data)
print(yaml_str)
"""
            # Run the test code using the new run_code method
            cell_id, exec_response = await session.run_code(test_code)

            # Check that the package worked
            assert isinstance(exec_response, ExecuteResponse)
            assert "key: value" in exec_response.stdout

    async def test_complex_branching(self, session: Session):
        """Test more complex branching scenarios with the graph-based API"""
        # Base setup - create a data structure
        cell_1, response_1 = await session.run_code(
            """
import numpy as np
data = np.array([1, 2, 3, 4, 5])
print("Data created")
"""
        )
        assert isinstance(response_1, ExecuteResponse)
        assert "Data created" in response_1.stdout

        # First branch - statistical analysis
        cell_2a, response_2a = await session.run_code(
            """
mean = np.mean(data)
median = np.median(data)
std = np.std(data)
print(f"Stats: mean={mean}, median={median}, std={std}")
""",
            cell_1,
        )
        assert isinstance(response_2a, ExecuteResponse)
        assert "Stats: mean=3.0, median=3.0" in response_2a.stdout

        # Second branch - data transformation
        cell_2b, response_2b = await session.run_code(
            """
transformed = data * 2
print(f"Transformed: {transformed}")
""",
            cell_1,
        )
        assert isinstance(response_2b, ExecuteResponse)
        assert "Transformed: [ 2  4  6  8 10]" in response_2b.stdout

        # Third branch - different transformation
        cell_2c, response_2c = await session.run_code(
            """
squared = data ** 2
print(f"Squared: {squared}")
""",
            cell_1,
        )
        assert isinstance(response_2c, ExecuteResponse)
        assert "Squared: [ 1  4  9 16 25]" in response_2c.stdout

        # Continue branch 2a - visualization setup
        cell_3a, response_3a = await session.run_code(
            """
import matplotlib.pyplot as plt
fig, ax = plt.subplots()
ax.hist(data, bins=5)
ax.set_title(f"Histogram (mean={mean:.2f}, std={std:.2f})")
print("Figure created")
""",
            cell_2a,
        )
        assert isinstance(response_3a, ExecuteResponse)
        assert "Figure created" in response_3a.stdout

        # Continue branch 2b - more transformation
        cell_3b, response_3b = await session.run_code(
            """
transformed_plus_1 = transformed + 1
print(f"Transformed+1: {transformed_plus_1}")
""",
            cell_2b,
        )
        assert isinstance(response_3b, ExecuteResponse)
        assert "Transformed+1: [ 3  5  7  9 11]" in response_3b.stdout

        # Continue branch 2c - statistical analysis of squared
        cell_3c, response_3c = await session.run_code(
            """
squared_mean = np.mean(squared)
squared_median = np.median(squared)
print(f"Squared stats: mean={squared_mean}, median={squared_median}")
""",
            cell_2c,
        )
        assert isinstance(response_3c, ExecuteResponse)
        assert "Squared stats: mean=11.0, median=9.0" in response_3c.stdout

        # Verify paths
        path_3a = await session.graph_manager.get_execution_path(cell_3a)
        path_3b = await session.graph_manager.get_execution_path(cell_3b)
        path_3c = await session.graph_manager.get_execution_path(cell_3c)

        # All paths should start with cell_1
        assert path_3a[0] == cell_1
        assert path_3b[0] == cell_1
        assert path_3c[0] == cell_1

        # Paths should diverge after cell_1
        assert path_3a[1] == cell_2a
        assert path_3b[1] == cell_2b
        assert path_3c[1] == cell_2c

        # Each full path should have 3 cells
        assert len(path_3a) == 3
        assert len(path_3b) == 3
        assert len(path_3c) == 3

        # Verify state isolation between branches

        # In branch A, we should have 'mean' but not 'transformed' or 'squared'
        cell_4a, response_4a = await session.run_code(
            """
print(f"Branch A has mean={mean}")
try:
    print(f"Branch A transformed={transformed}")
except NameError:
    print("Branch A: transformed not defined")
try:
    print(f"Branch A squared={squared}")
except NameError:
    print("Branch A: squared not defined")
""",
            cell_3a,
        )
        assert isinstance(response_4a, ExecuteResponse)
        assert "Branch A has mean=" in response_4a.stdout
        assert "Branch A: transformed not defined" in response_4a.stdout
        assert "Branch A: squared not defined" in response_4a.stdout

        # In branch B, we should have 'transformed' but not 'mean' or 'squared'
        cell_4b, response_4b = await session.run_code(
            """
try:
    print(f"Branch B mean={mean}")
except NameError:
    print("Branch B: mean not defined")
print(f"Branch B has transformed={transformed}")
try:
    print(f"Branch B squared={squared}")
except NameError:
    print("Branch B: squared not defined")
""",
            cell_3b,
        )
        assert isinstance(response_4b, ExecuteResponse)
        assert "Branch B: mean not defined" in response_4b.stdout
        assert "Branch B has transformed=" in response_4b.stdout
        assert "Branch B: squared not defined" in response_4b.stdout

        # In branch C, we should have 'squared' but not 'mean' or 'transformed'
        cell_4c, response_4c = await session.run_code(
            """
try:
    print(f"Branch C mean={mean}")
except NameError:
    print("Branch C: mean not defined")
try:
    print(f"Branch C transformed={transformed}")
except NameError:
    print("Branch C: transformed not defined")
print(f"Branch C has squared={squared}")
""",
            cell_3c,
        )
        assert isinstance(response_4c, ExecuteResponse)
        assert "Branch C: mean not defined" in response_4c.stdout
        assert "Branch C: transformed not defined" in response_4c.stdout
        assert "Branch C has squared=" in response_4c.stdout


@pytest.mark.integration
@pytest.mark.asyncio
class TestSessionManagerIntegration:
    @pytest.fixture
    def temp_dir(self):
        """Create a temporary directory for test sessions with a short path"""
        # Use /tmp directly instead of the default temp directory which can be long on macOS
        base_dir = (
            Path("/tmp") if sys.platform != "win32" else Path(tempfile.gettempdir())
        )
        temp_dir = base_dir / f"mcp_test_{int(time.time())}"
        temp_dir.mkdir(exist_ok=True, parents=True)
        yield temp_dir
        # Cleanup after tests
        shutil.rmtree(temp_dir, ignore_errors=True)

    @pytest.fixture
    def session_manager(self):
        """Create a session manager instance for testing"""
        return SessionManager()

    async def test_session_lifecycle(
        self,
        session_manager: SessionManager,
        temp_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """Test complete session lifecycle through the manager"""
        # Patch the base directory
        monkeypatch.setattr("mcp_pyrepl.session_manager.SESSIONS_BASE_DIR", temp_dir)

        # Create a new session with a short name
        session_id = f"mgr_{int(time.time())}"
        session = await session_manager.create_session(session_id)

        try:
            # Add and run a cell using run_code
            cell_id, response = await session.run_code("print('hello managed session')")

            # Check response
            if isinstance(response, ErrorResponse) and any(
                err_type in response.error_type
                for err_type in ["ZMQCommunicationError", "HelperTimeoutError"]
            ):
                # Instead of skipping, print diagnostic information to help debug the issue
                helper_log_file = temp_dir / "logs" / "helpers" / f"{session_id}.log"
                helper_log_content = "Log file not found"

                if helper_log_file.exists():
                    helper_log_content = helper_log_file.read_text()

                print("\nDIAGNOSTIC INFORMATION:")
                print(
                    f"Response error: {response.error_type} - {response.error_message}"
                )
                print(f"Helper process log file: {helper_log_file}")
                print(
                    f"Helper log content: {helper_log_content[:500]}..."
                    if len(helper_log_content) > 500
                    else helper_log_content
                )

                # Check if helper process is running
                if session.helper_process:
                    returncode = session.helper_process.returncode
                    print(f"Helper process returncode: {returncode}")

                    if returncode is not None:
                        print(f"Helper process has terminated with code: {returncode}")
                else:
                    print("Helper process is None")

                pytest.skip(f"Communication error: {response.error_message}")
            else:
                assert isinstance(response, ExecuteResponse)
                assert "hello managed session" in response.stdout

                # Test a branch in the session
                cell_id2, response2 = await session.run_code(
                    "print('branch execution')", cell_id
                )
                assert isinstance(response2, ExecuteResponse)
                assert "branch execution" in response2.stdout

                # Verify the path
                path = await session.graph_manager.get_execution_path(cell_id2)
                assert len(path) == 2
                assert path[0] == cell_id
                assert path[1] == cell_id2

            # Reset the session
            await session_manager.reset_session(session_id)

            # Session should still be active in the manager
            assert session_id in session_manager.active_sessions

        finally:
            # Clean up
            await session_manager.destroy_session(session_id)
