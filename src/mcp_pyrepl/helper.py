from mcp_pyrepl.shell import PlotCapturingShell

from pathlib import Path
import sys
import json
import subprocess
import traceback
import logging
import os
import asyncio
import zmq
import zmq.asyncio
from typing import List, Optional
from IPython.utils.capture import capture_output
import time


session_id = os.environ.get("SESSION_ID", "unknown_session")
base_dir = os.getenv("SESSIONS_BASE_DIR")
if base_dir is not None:
    SESSIONS_BASE_DIR = Path(base_dir)
else:
    SESSIONS_BASE_DIR = Path(__file__).parent.parent.parent / "pyrepl_sessions"
SESSION_DIR = SESSIONS_BASE_DIR / session_id

# Configure logging
LOG_DIR = SESSION_DIR / "logs"
LOG_FILE = LOG_DIR / f"helper_{session_id}.log"
os.makedirs(LOG_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    filename=LOG_FILE,
    filemode="a",
)

# Also log to a debug file that's easily accessible
debug_log_path = os.environ.get("PYREPL_DEBUG_LOG")
if debug_log_path:
    debug_handler = logging.FileHandler(debug_log_path)
    debug_handler.setLevel(logging.INFO)
    debug_formatter = logging.Formatter(
        "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    debug_handler.setFormatter(debug_formatter)
    logging.getLogger().addHandler(debug_handler)

    # Write some initial debugging info
    with open(debug_log_path, "w") as f:
        f.write(f"Helper process starting at {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"Python: {sys.executable} {sys.version}\n")
        f.write(f"Session ID: {session_id}\n")
        f.write(f"Session dir: {SESSION_DIR}\n")
        f.write(f"ZMQ IPC path: {os.environ.get('ZMQ_IPC_PATH')}\n")
        f.write(f"PYTHONPATH: {os.environ.get('PYTHONPATH')}\n")
        f.write(f"PID: {os.getpid()}\n")
        f.flush()

# redirect stdout and stderr to the log file
sys.stdout = open(LOG_FILE, "a")
sys.stderr = open(LOG_FILE, "a")

logger = logging.getLogger(__name__)

# Get ZMQ IPC path from environment
zmq_ipc_path: Optional[str] = os.environ.get("ZMQ_IPC_PATH")

if not zmq_ipc_path:
    logger.error("ZMQ IPC path (ZMQ_IPC_PATH) not provided in environment variables")
    if __name__ == "__main__":
        sys.exit(1)

logger.info(f"Starting helper for session {session_id}")
logger.info(f"Binding ZMQ REP socket to: {zmq_ipc_path}")

# Import our protocol definitions
# First try to import from a local file (protocol.py in the same dir)
# This is the file we copied to the session directory
try:
    # Try local file
    logger.info("Attempting to import protocol from local file...")
    from mcp_pyrepl.protocol import (
        BaseResponse,
        ExecuteRequest,
        InstallRequest,
        ResetRequest,
        ExecuteResponse,
        InstallResponse,
        ResetResponse,
        ErrorResponse,
    )

    logger.info("Successfully imported protocol from local file")
except ImportError as e:
    # If that fails, try the package import (using PYTHONPATH)
    logger.error(f"Failed to import protocol from local file: {e}")
    try:
        from mcp_pyrepl.protocol import (
            BaseResponse,
            ExecuteRequest,
            InstallRequest,
            ResetRequest,
            ExecuteResponse,
            InstallResponse,
            ResetResponse,
            ErrorResponse,
        )

        logger.info("Successfully imported protocol from package")
    except ImportError as e:
        logger.error(f"Failed to import protocol from package: {e}")
        logger.error(f"Current directory: {os.getcwd()}")
        logger.error(f"Python path: {sys.path}")
        if __name__ == "__main__":
            sys.exit(1)


class HelperSession:
    def __init__(self):
        # Configure IPython for use in a non-interactive environment
        # with focus on rich display / plotting capabilities
        self.shell = PlotCapturingShell()

        # Disable other potential warnings (keep existing simplefilter if desired)
        # import warnings # Already imported above
        # warnings.simplefilter('ignore') # General catch-all, keep or remove as needed

        # Keep track of execution counter
        self.execution_count = 0
        logger.info("HelperSession initialized successfully")

    def reset_namespace(self) -> ResetResponse | ErrorResponse:
        """Reset the IPython shell namespace by clearing all user-defined variables."""
        try:
            logger.info("Resetting IPython shell namespace")
            # Get all user-defined names (excluding IPython internals)
            user_ns = self.shell.user_ns
            # Create a list of keys to delete (avoid modifying dict during iteration)
            # Keep only essential builtins and IPython internals
            keys_to_delete = []
            protected_keys = {
                "__builtins__",
                "__name__",
                "__doc__",
                "__package__",
                "__loader__",
                "__spec__",
                "__file__",
                "__cached__",
                "display_figure",
            }

            for key in list(user_ns.keys()):
                if key not in protected_keys and not key.startswith("__"):
                    keys_to_delete.append(key)

            for key in keys_to_delete:
                try:
                    del user_ns[key]
                except KeyError:
                    pass  # Key might have been deleted already

            # Reset execution count
            self.execution_count = 0
            self.shell.execution_count = 0

            logger.info(
                f"Namespace reset successfully, deleted {len(keys_to_delete)} variables"
            )
            return ResetResponse(
                message=f"Namespace reset successfully, deleted {len(keys_to_delete)} variables"
            )
        except Exception as e:
            logger.error(f"Error resetting namespace: {e}", exc_info=True)
            return ErrorResponse(
                error_type=type(e).__name__,
                error_message=str(e),
                traceback=traceback.format_exc(),
            )

    def run_code(self, code: str) -> ExecuteResponse | ErrorResponse:

        # capture_output redirects stdout/stderr and catches display hook data
        logger.info(f"Running code (length: {len(code)})")
        try:
            with capture_output() as captured:
                # run_cell executes the code in the shell's namespace
                result = self.shell.run_cell(code, store_history=True)
                self.execution_count = self.shell.execution_count

            # Process results
            stdout = captured.stdout
            stderr = captured.stderr
            display_data = [o.data for o in captured.outputs]
            logger.info(f"Captured display data: {display_data}")

            if result.success:
                logger.info("Code execution succeeded")
                return ExecuteResponse(
                    stdout=stdout,
                    stderr=stderr,
                    display_data=display_data,
                    execution_count=self.execution_count,
                )
            else:
                # IPython might have already printed error info to stderr
                # Extract specific error details if possible from result.error_before_exec or result.error_in_exec
                tb = ""
                error_in_exec = getattr(result, "error_in_exec", None)
                if error_in_exec:
                    try:
                        err_type = type(error_in_exec).__name__
                        err_msg = str(error_in_exec)

                        # Try getting formatted traceback list directly (newer IPython)
                        traceback_list = getattr(result, "traceback", None)
                        # Try getting the exception tuple (older IPython)
                        exc_tuple = getattr(result, "exc_tuple", None)

                        if traceback_list:
                            # IPython provides formatted traceback as a list of strings
                            tb = "\n".join(traceback_list)
                        elif exc_tuple and len(exc_tuple) >= 3:
                            # Use the InteractiveTB formatter if we have the tuple
                            tb = "\n".join(
                                self.shell.InteractiveTB.structured_traceback(
                                    error_in_exec, exc_tuple[1], exc_tuple[2]  # type: ignore
                                )
                            )  # type: ignore
                        else:
                            # Fallback: Use Python's traceback module to format the exception
                            # Get the traceback from the exception object
                            exc_type = type(error_in_exec)
                            exc_value = error_in_exec
                            exc_traceback = getattr(
                                error_in_exec, "__traceback__", None
                            )

                            if exc_traceback is not None:
                                # Format the full traceback using Python's traceback module
                                tb_lines = traceback.format_exception(
                                    exc_type, exc_value, exc_traceback
                                )
                                tb = "".join(tb_lines)
                            else:
                                # Try to use IPython's InteractiveTB to format the exception
                                # Even without exc_tuple, we can try to format it
                                try:
                                    # Use IPython's InteractiveTB to format the exception
                                    # This should work even without the full tuple
                                    formatted_tb = (
                                        self.shell.InteractiveTB.format_exception(
                                            exc_type, exc_value, None
                                        )
                                    )
                                    if formatted_tb:
                                        tb = "".join(formatted_tb)
                                    else:
                                        raise ValueError("InteractiveTB returned empty")
                                except Exception:
                                    # Last resort: check if stderr has the traceback
                                    # IPython might have printed it there
                                    if stderr and "Traceback" in stderr:
                                        tb = stderr
                                    else:
                                        # Create a basic traceback message
                                        tb = f"Traceback (most recent call last):\n  <ipython-input>\n{err_type}: {err_msg}"

                    except Exception as tb_error:
                        logger.error(
                            f"Error extracting traceback: {tb_error}", exc_info=True
                        )
                        # Fallback if traceback extraction itself fails
                        err_type = type(error_in_exec).__name__
                        err_msg = str(error_in_exec)
                        # Try to format the exception anyway using Python's traceback
                        try:
                            exc_type = type(error_in_exec)
                            exc_value = error_in_exec
                            exc_traceback = getattr(
                                error_in_exec, "__traceback__", None
                            )
                            if exc_traceback is not None:
                                tb_lines = traceback.format_exception(
                                    exc_type, exc_value, exc_traceback
                                )
                                tb = "".join(tb_lines)
                            else:
                                tb = stderr or f"Error occurred: {error_in_exec}"
                        except Exception:
                            tb = stderr or f"Error occurred: {error_in_exec}"
                elif getattr(result, "error_before_exec", None):
                    error_before_exec = getattr(result, "error_before_exec")
                    # Usually SyntaxError
                    err_type = type(error_before_exec).__name__
                    err_msg = str(error_before_exec)
                    # Syntax errors might not have a full traceback in the same way
                    # But try to format it if possible
                    try:
                        exc_type = type(error_before_exec)
                        exc_value = error_before_exec
                        exc_traceback = getattr(
                            error_before_exec, "__traceback__", None
                        )
                        if exc_traceback is not None:
                            tb_lines = traceback.format_exception(
                                exc_type, exc_value, exc_traceback
                            )
                            tb = "".join(tb_lines)
                        else:
                            tb = stderr  # Often the best info is already in stderr
                    except Exception:
                        tb = stderr
                else:
                    err_type = "UnknownExecutionError"
                    err_msg = "IPython execution failed without specific error details."
                    tb = stderr or "No error details available"

                logger.info(f"Code execution failed: {err_type}: {err_msg}")
                # Combine traceback sources: prefer extracted tb, but also include stderr if it has additional info
                # IPython might print traceback to stderr even when we extract it, so check both
                if tb:
                    final_tb = tb
                    # If stderr has traceback info that's not in tb, append it
                    if stderr and "Traceback" in stderr and stderr not in tb:
                        final_tb = f"{tb}\n\n--- Also from stderr ---\n{stderr}"
                elif stderr:
                    final_tb = stderr
                else:
                    final_tb = f"Error occurred: {err_msg}"

                return ErrorResponse(
                    error_type=err_type, error_message=err_msg, traceback=final_tb
                )

        except Exception as e:
            # Catch errors in our own handling logic
            logger.error(f"Error in run_code: {e}", exc_info=True)
            return ErrorResponse(
                error_type=type(e).__name__,
                error_message=str(e),
                traceback=traceback.format_exc(),
            )

    def install_packages(self, packages: List[str]) -> InstallResponse | ErrorResponse:
        if not packages:
            logger.info("No packages requested for installation")
            return InstallResponse(output="No packages requested.")

        logger.info(f"Installing packages: {', '.join(packages)}")
        # Ensure using the pip from *this* venv
        pip_executable = sys.executable.replace(
            "python", "pip"
        )  # Simple heuristic, might need refinement

        command = [pip_executable, "install"] + packages
        try:
            # Run pip install, capture output
            process = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,  # Don't raise error automatically, check status below
            )
            output = (
                f"--- STDOUT ---\n{process.stdout}\n--- STDERR ---\n{process.stderr}"
            )

            if process.returncode == 0:
                logger.info(f"Successfully installed packages: {', '.join(packages)}")
                return InstallResponse(output=output)
            else:
                logger.error(f"Failed to install packages: {process.returncode}")
                logger.error(f"Pip stderr: {process.stderr}")
                return ErrorResponse(
                    error_type="PipInstallError",
                    error_message=f"Pip install failed with return code {process.returncode}",
                    traceback=output,  # Provide pip logs as traceback context
                )

        except FileNotFoundError:
            logger.error(f"Pip not found at: {pip_executable}")
            return ErrorResponse(
                error_type="PipNotFoundError",
                error_message=f"Could not find pip executable at '{pip_executable}'. Is pip installed in the environment?",
            )
        except Exception as e:
            logger.error(f"Error during package installation: {e}", exc_info=True)
            return ErrorResponse(
                error_type=type(e).__name__,
                error_message=str(e),
                traceback=traceback.format_exc(),
            )


# --- Main Helper Loop (Async with ZMQ) ---
async def main():
    # Ensure zmq_ipc_path is not None before proceeding
    if not zmq_ipc_path:
        logger.critical("ZMQ_IPC_PATH is None, cannot start helper main loop.")
        return  # Exit the async function

    context = zmq.asyncio.Context()
    socket = context.socket(zmq.REP)  # REP socket for Request-Reply pattern

    # Ensure the directory for the IPC socket exists (it should, but defensively check)
    socket_path = zmq_ipc_path.replace("ipc://", "")
    socket_dir = os.path.dirname(socket_path)
    os.makedirs(socket_dir, exist_ok=True)

    # Clean up any old socket file before binding
    if os.path.exists(socket_path):
        try:
            os.unlink(socket_path)
            logger.info(f"Removed existing ZMQ socket file: {socket_path}")
        except OSError as e:
            logger.error(f"Error removing existing socket file {socket_path}: {e}")
            # Decide if this is fatal - perhaps it is if we can't bind
            if __name__ == "__main__":
                sys.exit(1)

    try:
        socket.bind(zmq_ipc_path)
        logger.info(f"ZMQ REP socket bound to {zmq_ipc_path}")
        session = HelperSession()
        logger.info("Helper ready, waiting for requests via ZMQ")

        while True:
            try:
                # Wait for the next request from the client
                request_json = await socket.recv_string()
                logger.debug(f"Received request: {request_json[:100]}...")

                try:
                    request_data = json.loads(request_json)
                    # Use string literals instead of class variables
                    req_type_val = request_data.get("request_type")
                    response: BaseResponse  # Type hint

                    if req_type_val == "execute":
                        request = ExecuteRequest.model_validate(request_data)
                        response = session.run_code(request.code)
                    elif req_type_val == "install":
                        request = InstallRequest.model_validate(request_data)
                        response = session.install_packages(request.packages)
                    elif req_type_val == "reset":
                        request = ResetRequest.model_validate(request_data)
                        response = session.reset_namespace()
                    else:
                        logger.error(f"Unknown request type value: {req_type_val}")
                        response = ErrorResponse(
                            error_type="UnknownRequestTypeError",
                            error_message=f"Unknown request type value received: {req_type_val}",
                        )

                except json.JSONDecodeError as e:
                    logger.error(f"Failed to decode request JSON: {e}")
                    response = ErrorResponse(
                        error_type="JSONDecodeError",
                        error_message=f"Failed to parse request JSON: {e}",
                    )
                except Exception as e:
                    # Catch errors during request processing or validation
                    logger.error(f"Error processing request: {e}", exc_info=True)
                    response = ErrorResponse(
                        error_type=type(e).__name__,
                        error_message=f"Error processing request: {e}",
                        traceback=traceback.format_exc(),
                    )

                # Send the response back to the client
                response_json = response.model_dump_json()
                logger.debug(f"Sending response: {response_json[:100]}...")
                await socket.send_string(response_json)
                logger.debug("Response sent successfully")

            except zmq.ZMQError as e:
                logger.error(f"ZMQError in main loop: {e}", exc_info=True)
                # Decide if ZMQ errors are recoverable or if we should exit
                # For now, log and continue, hoping the connection recovers
                # Consider adding a retry or exit mechanism if errors persist
                await asyncio.sleep(1)  # Avoid tight loop on persistent errors
            except Exception as e:
                # Catch unexpected errors in the main loop itself
                logger.error(
                    f"Unexpected error in helper main loop: {e}", exc_info=True
                )
                # Send an error response if possible, otherwise just log and potentially exit
                try:
                    error_response = ErrorResponse(
                        error_type="HelperInternalError",
                        error_message=f"Unexpected internal error in helper: {e}",
                        traceback=traceback.format_exc(),
                    )
                    await socket.send_string(error_response.model_dump_json())
                except Exception as send_err:
                    logger.error(
                        f"Could not even send error response after main loop error: {send_err}"
                    )
                # Consider exiting the helper if the main loop fails unexpectedly
                # break

    except Exception as e:
        # Errors during setup (binding, etc.)
        logger.error(f"Fatal error during helper setup: {e}", exc_info=True)
    finally:
        logger.info("Closing ZMQ socket and context")
        socket.close()
        context.term()
        logger.info("Helper process shutting down")


if __name__ == "__main__":
    try:
        # Add startup marker to help diagnose process startup issues
        print(f"Helper process for session {session_id} starting", flush=True)
        sys.stdout.flush()

        # Check critical requirements before starting
        if not zmq_ipc_path:
            print(
                "ERROR: ZMQ_IPC_PATH not set in environment variables",
                file=sys.stderr,
                flush=True,
            )
            sys.exit(1)

        if not os.path.exists(SESSION_DIR):
            print(
                f"ERROR: Session directory {SESSION_DIR} does not exist",
                file=sys.stderr,
                flush=True,
            )
            sys.exit(1)

        if not os.access(os.path.dirname(zmq_ipc_path.replace("ipc://", "")), os.W_OK):
            print(
                f"ERROR: Cannot write to ZMQ socket directory {os.path.dirname(zmq_ipc_path.replace('ipc://', ''))}",
                file=sys.stderr,
                flush=True,
            )
            sys.exit(1)

        print("Helper process validated environment, starting main loop", flush=True)
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Helper process received KeyboardInterrupt, shutting down.")
    except Exception as e:
        logger.critical(
            f"Helper process failed to start or crashed at top level: {e}",
            exc_info=True,
        )
        print(f"FATAL ERROR in helper process: {e}", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        sys.exit(1)
