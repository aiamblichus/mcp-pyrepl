import os
import sys
import json
import shutil
import subprocess
import tempfile
import threading
import asyncio
import zmq
import zmq.asyncio
import logging
import traceback
from pathlib import Path
import time
from typing import List, Optional, Tuple
from asyncio.subprocess import Process

from mcp_pyrepl.protocol import (
    BaseRequest,
    ExecuteRequest,
    ResetRequest,
    ExecuteResponse,
    InstallResponse,
    ErrorResponse,
    ResponseType,
)
from mcp_pyrepl.graph_manager import GraphManager

# --- Configuration ---
# Use absolute path instead of relative path to avoid path resolution issues
base_dir = os.getenv("SESSIONS_BASE_DIR")
if base_dir is not None:
    SESSIONS_BASE_DIR = Path(base_dir)
else:
    SESSIONS_BASE_DIR = Path.home() / ".local" / "share" / "mcp-pyrepl"

# Ensure the session directory exists
SESSIONS_BASE_DIR.mkdir(parents=True, exist_ok=True)

HELPER_SCRIPT_PATH = (
    Path(__file__).parent / "helper.py"
)  # Assumes helper.py is in the same dir

# Configure logging
logger = logging.getLogger(__name__)

# ZMQ Configuration
ZMQ_CONTEXT = zmq.asyncio.Context()
REQ_TIMEOUT_MS = 500000  # Timeout for waiting for a reply from helper (500 seconds)
LINGER_PERIOD_MS = 0  # Discard messages immediately on socket close

_BASE_PACKAGES = [
    "ipython",
    "pydantic",
    "pyzmq",
    "unique-namer",
    "matplotlib",
    "pandas",
    "numpy",
    "scipy",
    "scikit-learn",
    "seaborn",
    "plotly",
]


class Session:
    def __init__(self, session_id: str, base_dir: Path = SESSIONS_BASE_DIR):
        self.session_id = session_id
        self.base_dir = base_dir
        self.session_dir = self.base_dir / self.session_id
        self.venv_path = self.session_dir / "venv"
        self.helper_process: Optional[Process] = None
        self._lock = threading.Lock()  # Crucial for serializing access to helper pipes

        # Graph manager for the new API
        self.graph_manager = GraphManager(self.session_dir)

        # ZeroMQ IPC path is a tempfile in /tmp/mcp-pyrepl
        ipc_dir = Path("/tmp/mcp-pyrepl")
        ipc_dir.mkdir(parents=True, exist_ok=True)
        fd, ipc_path = tempfile.mkstemp(dir=ipc_dir, suffix=".sock")
        os.close(fd)
        self.zmq_ipc_path = f"ipc://{ipc_path}"  # Use absolute path for IPC
        # Ensure the socket path is properly accessible
        try:
            # Clean up any old socket file
            if os.path.exists(ipc_path):
                os.unlink(ipc_path)
            # Make sure directory is writable
            if not os.access(os.path.dirname(ipc_path), os.W_OK):
                logger.warning(
                    f"ZMQ socket directory is not writable: {os.path.dirname(ipc_path)}"
                )
                # Try to fix permissions
                os.chmod(os.path.dirname(ipc_path), 0o777)
        except Exception as e:
            logger.error(f"Error preparing ZMQ socket path: {e}")

        # Logger for this session
        self.logger = logging.getLogger(f"{__name__}.{session_id}")

    def _get_python_executable(self) -> str:
        # Handles windows/unix paths for venv python
        if sys.platform == "win32":
            return str(self.venv_path / "Scripts" / "python.exe")
        else:
            return str(self.venv_path / "bin" / "python")

    def _get_uv_executable(self) -> str:
        # Handles windows/unix paths for venv python
        uv_path = os.getenv("UV_BINARY_PATH")
        if uv_path is None and sys.platform == "darwin":
            uv_path = "/opt/homebrew/bin/uv"
        if uv_path is None:
            raise RuntimeError("UV_BINARY_PATH environment variable not set")
        return uv_path

    async def create(self):
        with self._lock:  # Ensure thread safety during creation
            if self.session_dir.exists():
                # Decide policy: error, or reuse? Let's error for now.
                self.logger.error(
                    f"Session directory already exists: {self.session_dir}"
                )
                raise FileExistsError(
                    f"Session directory already exists: {self.session_dir}"
                )

            self.logger.info(f"Creating session directory: {self.session_dir}")
            self.session_dir.mkdir(parents=True, exist_ok=True)

            # Copy protocol.py to the session directory for the helper to import
            protocol_path = Path(__file__).parent / "protocol.py"
            if protocol_path.exists():
                self.logger.info("Copying protocol.py to session directory")
                shutil.copy2(protocol_path, self.session_dir / "protocol.py")
            else:
                self.logger.warning(
                    f"Warning: protocol.py not found at {protocol_path}"
                )

            # Create venv
            self.logger.info(f"Creating virtual environment at: {self.venv_path}")
            venv_cmd = [sys.executable, "-m", "venv", str(self.venv_path)]
            self.logger.debug(f"Running command: {' '.join(venv_cmd)}")
            try:
                result = await asyncio.create_subprocess_shell(
                    " ".join(venv_cmd),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await result.communicate()
                self.logger.info("Virtual environment created successfully")
                if stdout:
                    self.logger.debug(f"venv stdout: {stdout}")
            except subprocess.CalledProcessError as e:
                await self.destroy()  # Clean up partial creation
                error_msg = f"Failed to create virtualenv: {e.stderr}"
                self.logger.error(f"Error: {error_msg}")
                raise RuntimeError(error_msg) from e

            # Install essential packages (ipython, pydantic) into the venv *now*
            try:
                await self._install_packages_with_uv(
                    _BASE_PACKAGES, "Failed to install base packages in venv"
                )
            except RuntimeError as e:
                await self.destroy()  # Clean up partial creation
                raise RuntimeError(str(e)) from e

            # Start the helper process
            self.logger.info("Starting helper process...")
            await self._start_helper()

            # Initialize graph manager
            await self.graph_manager.initialize()

    async def _start_helper(self):
        if self.helper_process and self.helper_process.returncode is None:
            return  # Already running

        python_exe = self._get_python_executable()

        # Debug info for troubleshooting
        self.logger.info(f"Starting helper for session {self.session_id}")
        self.logger.debug(f"Session directory: {self.session_dir}")
        self.logger.debug(f"Venv path: {self.venv_path}")
        self.logger.debug(f"Python executable: {python_exe}")
        self.logger.debug(f"Helper script: {HELPER_SCRIPT_PATH}")
        self.logger.debug(f"ZMQ IPC Path: {self.zmq_ipc_path}")  # Log ZMQ path

        # Check if venv directory exists
        if not self.venv_path.exists():
            self.logger.error(
                f"Virtual environment directory does not exist: {self.venv_path}"
            )
            raise RuntimeError(
                f"Virtual environment directory does not exist: {self.venv_path}"
            )

        # Check if python executable exists
        if not Path(python_exe).exists():
            self.logger.error(f"Python executable not found at: {python_exe}")
            raise RuntimeError(f"Python executable not found at: {python_exe}")

        # Verify IPython is installed in the venv
        try:
            self.logger.info("Checking if IPython is installed in the venv")
            result = await asyncio.create_subprocess_shell(
                f'{python_exe} -c "import IPython"',
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await result.communicate()
            if result.returncode != 0:
                self.logger.warning(
                    f"IPython not found in venv: {stderr.decode('utf-8', errors='replace')}"
                )
                self.logger.info("Installing IPython and dependencies in the venv")

                # Use the new function to install IPython and dependencies
                try:
                    await self._install_packages_with_uv(
                        _BASE_PACKAGES, "Failed to install IPython"
                    )
                    self.logger.info("Successfully installed IPython and dependencies")
                except RuntimeError as e:
                    self.logger.error(f"Error installing IPython: {e}")
                    raise RuntimeError(f"Failed to install IPython: {e}") from e
        except Exception as e:
            self.logger.error(f"Error checking/installing IPython: {e}")
            # Continue - we'll let the helper process handle this error

        # Set environment variables for the subprocess
        # Most importantly, make sure the helper can import our protocol module
        env = os.environ.copy()
        package_dir = Path(__file__).parent.parent  # src/ directory
        env["PYTHONPATH"] = str(package_dir) + ":" + env.get("PYTHONPATH", "")
        # Pass ZMQ path to the helper instead of pipes
        env["ZMQ_IPC_PATH"] = self.zmq_ipc_path
        env["SESSION_ID"] = self.session_id
        env["VIRTUAL_ENV"] = str(self.venv_path)
        env["MPLBACKEND"] = "agg"  # Force matplotlib to use Agg backend

        # Create a debug log file for direct output
        debug_log_path = self.session_dir / "helper_debug.log"
        env["PYREPL_DEBUG_LOG"] = str(debug_log_path)

        self.logger.debug(f"Setting PYTHONPATH: {env['PYTHONPATH']}")
        self.logger.debug(
            f"Setting VIRTUAL_ENV: {env.get('VIRTUAL_ENV')}"
        )  # Log the new var

        try:
            # Create log directory if not exists
            log_dir = self.session_dir / "logs"
            log_dir.mkdir(exist_ok=True, parents=True)

            # Create process with pipes
            command = f"{python_exe} {str(HELPER_SCRIPT_PATH)}"
            self.logger.info(f"Starting helper process with command: {command}")

            self.helper_process = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.session_dir,  # Run helper with session dir as CWD
                env=env,  # Pass the environment variables
            )

            self.logger.info(
                f"Helper process started with PID: {self.helper_process.pid if self.helper_process else 'Unknown'}"
            )

            # Create background tasks to read stdout/stderr
            if (
                self.helper_process
                and self.helper_process.stdout
                and self.helper_process.stderr
            ):
                # Start background tasks to continuously read and log output
                asyncio.create_task(
                    self._log_stream(self.helper_process.stdout, "stdout")
                )
                asyncio.create_task(
                    self._log_stream(self.helper_process.stderr, "stderr")
                )

            # Give the helper a moment to start and bind the ZMQ socket
            time.sleep(0.5)  # Increased sleep slightly for ZMQ bind

            # Check if process is still running after startup
            if self.helper_process and self.helper_process.returncode is not None:
                stderr_data = bytes()
                stdout_data = bytes()
                if self.helper_process.stderr:
                    stderr_data = await self.helper_process.stderr.read()
                if self.helper_process.stdout:
                    stdout_data = await self.helper_process.stdout.read()
                self.logger.error(
                    f"Helper process exited immediately with code: {self.helper_process.returncode}"
                )
                self.logger.error(
                    f"Helper stderr: {stderr_data.decode('utf-8', errors='replace')}"
                )
                self.logger.error(
                    f"Helper stdout: {stdout_data.decode('utf-8', errors='replace')}"
                )
                raise RuntimeError(
                    f"Helper process exited immediately with code {self.helper_process.returncode}"
                )

            # Try to monitor for early process completion by reading any available output
            # without blocking (this allows us to catch crashes during startup)
            if self.helper_process and self.helper_process.stderr:
                try:
                    # Set a timeout to wait for any immediate errors
                    stderr_task = asyncio.create_task(
                        self.helper_process.stderr.readline()
                    )
                    try:
                        # Wait briefly for any immediate error output
                        early_error = await asyncio.wait_for(stderr_task, timeout=0.1)
                        if early_error:
                            self.logger.warning(
                                f"Helper stderr during startup: {early_error.decode('utf-8', errors='replace')}"
                            )
                    except asyncio.TimeoutError:
                        # No immediate stderr output is good
                        pass
                except Exception as e:
                    self.logger.error(f"Error checking helper early output: {e}")

            # Verify the process exists in the system
            try:
                # Use OS-specific method to check if process exists
                import signal

                os.kill(
                    self.helper_process.pid, 0
                )  # Signal 0 doesn't kill but checks existence
                self.logger.info(
                    f"Verified helper process {self.helper_process.pid} exists"
                )
            except ProcessLookupError:
                self.logger.error(
                    f"Helper process with PID {self.helper_process.pid} not found in system!"
                )
                raise RuntimeError(
                    f"Helper process with PID {self.helper_process.pid} not found in system"
                )
            except Exception as e:
                self.logger.error(f"Error verifying helper process: {e}")

        except Exception as e:
            self.logger.error(f"Failed to start helper process: {e}")
            raise RuntimeError(
                f"Failed to start helper process for session {self.session_id}: {e}"
            )

    async def _ensure_helper_running(self):
        # Checks if helper is running, restarts if not (basic resilience)
        with self._lock:  # Protect access to self.helper_process
            if (
                self.helper_process is None
                or self.helper_process.returncode is not None
            ):
                self.logger.info(
                    f"Helper for session {self.session_id} not running or terminated. Restarting..."
                )
                await self._start_helper()
            if (
                self.helper_process is None
                or self.helper_process.returncode is not None
            ):  # Check again after attempting start
                self.logger.error("Failed to start or restart helper")
                raise RuntimeError(
                    f"Failed to start or restart helper for session {self.session_id}"
                )

    async def _send_request_receive_response_async(
        self, request: BaseRequest
    ) -> ResponseType:
        await self._ensure_helper_running()  # Make sure helper process *exists*

        socket: Optional[zmq.asyncio.Socket] = None  # Define socket type
        try:
            socket = ZMQ_CONTEXT.socket(zmq.REQ)
            socket.setsockopt(zmq.LINGER, LINGER_PERIOD_MS)  # Avoid blocking on close
            socket.connect(self.zmq_ipc_path)
            self.logger.debug(f"REQ socket connected to {self.zmq_ipc_path}")

            # Make sure the request is properly serialized with all required fields
            request_json = request.model_dump_json()
            self.logger.debug(
                f"Server -> Helper ({self.session_id}): {request_json[:100]}..."
            )

            await socket.send_string(request_json)

            # Wait for the reply with timeout
            poller = zmq.asyncio.Poller()
            poller.register(socket, zmq.POLLIN)

            if await poller.poll(
                REQ_TIMEOUT_MS
            ):  # Wait for REQ_TIMEOUT_MS milliseconds
                response_json = await socket.recv_string()
                self.logger.debug(
                    f"Helper -> Server ({self.session_id}): {response_json[:100]}..."
                )
            else:
                self.logger.error(
                    f"Timeout waiting for reply from helper ({self.session_id}) after {REQ_TIMEOUT_MS}ms"
                )
                raise TimeoutError(
                    f"Timeout waiting for reply from helper session {self.session_id}"
                )

            if not response_json:
                self.logger.error("Helper didn't respond (empty message)")
                raise RuntimeError(
                    "Helper didn't respond or connection closed unexpectedly"
                )

            try:
                response_data = json.loads(response_json)
            except json.JSONDecodeError as e:
                self.logger.error(f"Failed to parse helper response: {e}")
                self.logger.error(f"Raw response: {response_json[:200]}")
                raise RuntimeError(f"Failed to parse helper response as JSON: {e}")

            # Determine response type based on status field
            if not isinstance(response_data, dict) or "status" not in response_data:
                self.logger.error(
                    f"Invalid response format from helper: {response_data}"
                )
                raise RuntimeError(
                    "Invalid response format from helper: missing 'status' field"
                )

            status = response_data.get("status")
            if status == "ok":
                if "stdout" in response_data:
                    return ExecuteResponse.model_validate(response_data)
                elif "output" in response_data:
                    return InstallResponse.model_validate(response_data)
                else:
                    self.logger.error(f"Unknown 'ok' response type: {response_data}")
                    raise ValueError(f"Unknown 'ok' response type: {response_data}")
            elif status == "error":
                return ErrorResponse.model_validate(response_data)
            else:
                self.logger.error(f"Unknown response status: {status}")
                raise ValueError(f"Unknown response status: {status}")

        except TimeoutError as e:  # Catch specifically the timeout we raised
            self.logger.error(f"ZMQ TimeoutError: {e}")
            return ErrorResponse(
                error_type="HelperTimeoutError", error_message=str(e), traceback=None
            )
        except zmq.ZMQError as e:
            self.logger.error(f"ZMQError communicating with helper: {e}")
            # Check if helper is alive after ZMQ error
            helper_alive = (
                self.helper_process and self.helper_process.returncode is None
            )
            if not helper_alive:
                self.logger.error(
                    "Helper process likely terminated during ZMQ communication."
                )
            return ErrorResponse(
                error_type="ZMQCommunicationError",
                error_message=f"ZMQ Error: {e}",
                traceback=(
                    traceback.format_exc()
                    if helper_alive
                    else "Helper process terminated."
                ),
            )
        except Exception as e:
            self.logger.error(
                f"Unexpected error communicating with helper: {e}", exc_info=True
            )
            # If helper died, report it
            helper_alive = (
                self.helper_process and self.helper_process.returncode is None
            )
            if not helper_alive:
                self.logger.error("Helper process has terminated")

            return ErrorResponse(
                error_type="HelperCommunicationError",
                error_message=f"Failed to communicate with helper process: {e}",
                traceback=traceback.format_exc(),
            )
        finally:
            if socket:
                socket.close()
                self.logger.debug("REQ socket closed")

    async def install_packages(self, packages: List[str]) -> str:
        return await self._install_packages_with_uv(
            packages, "Failed to install packages"
        )

    async def reset(self):
        """Reset the session, terminating the helper process and cleaning up state."""
        self.logger.info(f"Resetting session {self.session_id}")
        with self._lock:
            # Terminate the helper process if running
            if self.helper_process and self.helper_process.returncode is None:
                try:
                    # Attempt graceful termination first
                    self.helper_process.terminate()
                    # Wait briefly for termination
                    await asyncio.wait_for(self.helper_process.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    self.logger.warning(
                        "Helper process did not terminate gracefully, killing."
                    )
                    self.helper_process.kill()  # Force kill if terminate fails
                except Exception as e:
                    self.logger.error(f"Error terminating helper process: {e}")
                    # Ensure it's killed if termination fails for other reasons
                    if self.helper_process and self.helper_process.returncode is None:
                        self.helper_process.kill()
                self.helper_process = None

            # Remove the ZMQ socket file if it exists
            socket_file = Path(self.zmq_ipc_path.replace("ipc://", ""))
            if socket_file.exists():
                try:
                    socket_file.unlink()
                    self.logger.info(f"Removed ZMQ socket file: {socket_file}")
                except OSError as e:
                    self.logger.error(
                        f"Error removing ZMQ socket file {socket_file}: {e}"
                    )

            # Reset graph state - clear all cells and reinitialize
            await self.graph_manager.clear()

            # We don't recreate the helper process immediately
            # It will be created on demand when needed
            return "Session reset successfully."

    async def destroy(self):
        """Completely destroy the session, removing all files."""
        self.logger.info(f"Destroying session {self.session_id}")
        with self._lock:
            # Terminate helper process
            if self.helper_process and self.helper_process.returncode is None:
                try:
                    self.helper_process.terminate()
                    await asyncio.wait_for(self.helper_process.wait(), timeout=1)
                except TimeoutError:
                    self.logger.warning(
                        "Helper process did not terminate gracefully, killing."
                    )
                    self.helper_process.kill()
                except Exception as e:
                    self.logger.error(f"Error terminating helper process: {e}")
                    if self.helper_process.returncode is None:
                        self.helper_process.kill()
                self.helper_process = None

            # Remove the entire session directory
            if self.session_dir.exists():
                try:
                    shutil.rmtree(self.session_dir)
                    self.logger.info(f"Removed session directory: {self.session_dir}")
                except Exception as e:
                    self.logger.error(f"Error removing session directory: {e}")
                    raise

    async def run_code(
        self, code: str, parent_cell_id: Optional[str] = None
    ) -> Tuple[str, ResponseType]:
        """Execute code with branch awareness using the GraphManager.

        Args:
            code: The Python code to execute
            parent_cell_id: Optional ID of parent cell (None for first cell)

        Returns:
            Tuple of (cell_id, execution_response)
        """
        self.logger.info(f"Running code with parent: {parent_cell_id}")

        # Make sure helper is running
        await self._ensure_helper_running()

        # Add to graph using graph manager
        cell_id = await self.graph_manager.add_node(code, parent_cell_id)

        # Get execution path
        path = await self.graph_manager.get_execution_path(cell_id)

        # Get hashes for determining execution strategy
        new_hash = await self.graph_manager.compute_code_hash(path)
        current_hash = await self.graph_manager.get_current_hash()

        # Get last executed path to detect branch switches
        last_path = await self.graph_manager.get_last_executed_path()

        try:
            # Check if we're switching branches (path changed but hash might be same or different)
            is_branch_switch = last_path and path != last_path

            if current_hash != new_hash or is_branch_switch:
                # State mismatch or branch switch, need full rerun
                if is_branch_switch:
                    self.logger.info(
                        f"Branch switch detected, resetting namespace before running path: {path}"
                    )
                    # Reset namespace when switching branches
                    reset_request = ResetRequest()
                    reset_response = await self._send_request_receive_response_async(
                        reset_request
                    )
                    if isinstance(reset_response, ErrorResponse):
                        self.logger.warning(
                            f"Failed to reset namespace: {reset_response.error_message}"
                        )
                    else:
                        self.logger.info("Namespace reset successfully")

                self.logger.info(
                    f"State changed or branch switch, running full path: {path}"
                )

                # Concatenate all code in path
                full_code = await self.graph_manager.get_code_for_path(path)

                # Execute the full code
                response = await self.execute_code(full_code)

                # Update state hash
                await self.graph_manager.update_current_hash(new_hash, path)
            else:
                # State matches, just run the new code
                self.logger.info("State unchanged, running only new code")
                response = await self.execute_code(code)

            return cell_id, response

        except Exception as e:
            self.logger.error(f"Error in run_code: {e}", exc_info=True)
            return cell_id, ErrorResponse(
                error_type=type(e).__name__,
                error_message=str(e),
                traceback=traceback.format_exc(),
            )

    async def execute_code(self, code: str) -> ResponseType:
        """Execute Python code in this session.

        This is a wrapper around the ZeroMQ request to the helper process to execute code.

        Args:
            code: The Python code to execute

        Returns:
            Response from the helper process (ExecuteResponse or ErrorResponse)
        """
        self.logger.info(f"Executing code (length: {len(code)})")

        # Make sure helper is running
        await self._ensure_helper_running()

        # Create execution request
        request = ExecuteRequest(code=code)

        # Send request to helper process
        try:
            response = await self._send_request_receive_response_async(request)
            return response
        except Exception as e:
            self.logger.error(f"Error executing code: {e}", exc_info=True)
            return ErrorResponse(
                error_type=type(e).__name__,
                error_message=str(e),
                traceback=traceback.format_exc(),
            )

    async def _log_stream(self, stream, name):
        """Log output from a stream (stdout/stderr) to our logger."""
        log_file = self.session_dir / "logs" / f"helper_{name}.log"
        with open(log_file, "ab") as f:
            while True:
                line = await stream.readline()
                if not line:
                    break
                line_str = line.decode("utf-8", errors="replace").rstrip()
                self.logger.info(f"Helper {name}: {line_str}")
                f.write(line)
                f.flush()

    async def _install_packages_with_uv(
        self, packages: List[str], error_msg_prefix: str = "Failed to install packages"
    ) -> str:
        """Install packages in the virtual environment using uv.

        Args:
            packages: List of package names to install
            error_msg_prefix: Custom prefix for error messages

        Raises:
            RuntimeError: If package installation fails
        """
        uv_executable = self._get_uv_executable()
        self.logger.info(f"Installing packages using uv: {uv_executable}")
        uv_cmd = [
            uv_executable,
            "pip",
            "install",
            "--python",
            str(self.venv_path / "bin" / "python"),
            "--project",
            str(self.venv_path),
        ] + packages

        self.logger.debug(f"Running command: {' '.join(uv_cmd)}")
        try:
            result = await asyncio.create_subprocess_shell(
                " ".join(uv_cmd),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await result.communicate()
            self.logger.info("Packages installed successfully")
            if stdout:
                self.logger.debug(
                    f"uv stdout: {stdout[:200]}..."
                )  # Show first 200 chars
        except subprocess.CalledProcessError as e:
            error_msg = f"{error_msg_prefix}: {e.stderr}"
            self.logger.error(f"Error: {error_msg}")
            raise RuntimeError(error_msg) from e

        # Check if there was an error (result.returncode != 0)
        if result.returncode != 0:
            error_msg = (
                f"{error_msg_prefix}: {stderr.decode('utf-8', errors='replace')}"
            )
            self.logger.error(f"Error: {error_msg}")
            raise RuntimeError(error_msg)

        return "Packages installed successfully"
