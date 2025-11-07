import argparse
import logging
import os
import sys
import asyncio
from typing import List, Union, Optional, Any, Callable, TypeVar, Coroutine
from typing_extensions import Annotated
from fastmcp import FastMCP, Context
from mcp.types import TextContent, ImageContent

from mcp_pyrepl.protocol import (
    ExecuteResponse,
    InstallResponse,
    ErrorResponse,
    ResponseType,
)
from mcp_pyrepl.session_manager import SessionManager

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(stream=sys.stderr)],
)
logger = logging.getLogger(__name__)

mcp = FastMCP("mcp-pyrepl")

session_manager = SessionManager()

T = TypeVar("T")


async def run_with_progress_updates(
    long_running_func: Callable[[], Coroutine[Any, Any, T]],
    context: Context,
    update_interval: float = 3.0,
) -> T:
    """
    Execute a long-running coroutine in the background while periodically
    sending progress updates to keep the connection alive.

    Args:
        long_running_func: The async function to execute
        context: The MCP context for sending progress updates
        update_interval: How often to send update messages (in seconds)
        update_message: The message to send as progress updates

    Returns:
        The result of the long_running_func
    """
    task = asyncio.create_task(long_running_func())
    update_count = 0

    while not task.done():
        update_count += 0.05
        await context.report_progress(update_count, 100)
        try:
            # Wait for either task completion or update interval
            await asyncio.wait_for(asyncio.shield(task), timeout=update_interval)
        except asyncio.TimeoutError:
            # This is expected when the task is still running
            pass

    # Get the result (or raise exception if it failed)
    return await task


@mcp.tool()
async def create_repl(context: Context) -> str:
    """Create a new REPL session. Returns a session ID that can be used
    to identify the REPL. Initializes a virtual environment and starts a dedicated
    REPL process for this session. The following packages are already available:
    - numpy
    - pandas
    - matplotlib
    - scipy
    - scikit-learn
    - seaborn
    - plotly
    """
    try:
        # Use the progress update wrapper for the long-running session creation
        session = await run_with_progress_updates(
            session_manager.create_session,
            context,
        )
        return session.session_id
    except Exception as e:
        raise RuntimeError(f"Failed to create session: {e}") from e


def _process_response_for_mcp(
    response: ResponseType,
) -> List[Union[TextContent, ImageContent]]:
    """Convert our protocol response to MCP content types."""
    outputs: List[Union[TextContent, ImageContent]] = []
    if isinstance(response, ErrorResponse):
        # Format errors clearly
        tb_info = f"\nTraceback:\n{response.traceback}" if response.traceback else ""
        outputs.append(
            TextContent(
                type="text",
                text=f"Error ({response.error_type}): {response.error_message}{tb_info}",
            )
        )
    elif isinstance(response, InstallResponse):
        outputs.append(
            TextContent(type="text", text=f"Installation Output:\n{response.output}")
        )
    elif isinstance(response, ExecuteResponse):
        if response.stdout:
            outputs.append(TextContent(type="text", text=f"Stdout:\n{response.stdout}"))
        if response.stderr:
            outputs.append(TextContent(type="text", text=f"Stderr:\n{response.stderr}"))
        # Process display data for images etc.
        if response.display_data:
            logging.info(f"Display data structure: {response.display_data}")
            for item in response.display_data:
                # IPython figures have both image/png and text/plain representations
                # Prioritize image formats over text formats
                if isinstance(item, dict):  # Ensure item is a dictionary
                    if "image/png" in item:
                        outputs.append(
                            ImageContent(
                                type="image",
                                data=item["image/png"],
                                mimeType="image/png",
                            )
                        )
                    elif "image/jpeg" in item:
                        outputs.append(
                            ImageContent(
                                type="image",
                                data=item["image/jpeg"],
                                mimeType="image/jpeg",
                            )
                        )
                    elif "image/svg+xml" in item:
                        outputs.append(
                            TextContent(
                                type="text",
                                text=f"SVG Output:\n{item['image/svg+xml']}",
                            )
                        )
                    elif "text/html" in item:
                        outputs.append(
                            TextContent(
                                type="text", text=f"HTML Output:\n{item['text/html']}"
                            )
                        )
                    elif "text/plain" in item:
                        # Only add text representation if we don't have an image already
                        # and it's not duplicating stdout
                        if item["text/plain"] != response.stdout:
                            outputs.append(
                                TextContent(
                                    type="text", text=f"Output:\n{item['text/plain']}"
                                )
                            )

    # If no other output, add a success message maybe?
    if not outputs and isinstance(response, (ExecuteResponse, InstallResponse)):
        outputs.append(TextContent(type="text", text="Success (no output)"))

    return outputs


@mcp.tool()
async def install_packages(
    session_id: Annotated[str, "The session ID"],
    packages: Annotated[List[str], "The packages to install"],
) -> str:  # Returns simple status string
    """Install the given packages in the code interpreter session using pip."""
    try:
        session = await session_manager.get_session(session_id)
        # Call the async method directly, no ThreadPoolExecutor needed for ZMQ communication
        return await session.install_packages(packages)

    except Exception as e:
        raise RuntimeError(f"Server error during installation: {e}") from e


@mcp.tool()
async def reset_repl(session_id: Annotated[str, "The REPL ID"]) -> str:
    """Reset the REPL session: terminate kernel, delete all cells and state."""
    try:
        session = await session_manager.get_session(session_id)

        await session.reset()

        return f"Session {session_id} reset successfully."
    except ValueError:
        return f"Error: Session {session_id} not found."
    except Exception as e:
        return f"Server error resetting session: {e}"


@mcp.tool()
async def run_code(
    session_id: Annotated[str, "The session ID"],
    code: Annotated[str, "The code to execute"],
    parent_cell_id: Annotated[
        Optional[str],
        "ID of parent cell (leave out if you want to start a new execution thread)",
    ] = None,
) -> List[Union[TextContent, ImageContent]]:
    """Execute code in the specified session, with optional parent cell reference if you want to continue an existing thread of execution. If you leave it blank, it will start a new session.

    IMPORTANT: If you want to see a matplotlib figure, you need to call `display_figure(fig)` in your code, NOT `plt.show()` or `plt.savefig()`. `display_figure()` is a custom function that has already been imported into the session by the helper process.

    Returns the execution results and the new cell ID.
    """

    outputs: List[Union[TextContent, ImageContent]] = []

    try:
        session = await session_manager.get_session(session_id)

        # Run code with GraphManager-based session
        cell_id, response = await session.run_code(code, parent_cell_id)

        # Add response content
        outputs.extend(_process_response_for_mcp(response))

        # Always include cell ID in output
        outputs.append(TextContent(type="text", text=f"[Cell ID: {cell_id}]"))

        return outputs

    except Exception as e:
        logger.error(f"Error in run_code: {e}", exc_info=True)
        outputs.append(TextContent(type="text", text=f"Error: {str(e)}"))
        return outputs


async def run_server_async(transport: str, port: int):
    """Run the server using the async API with uvicorn config workaround."""
    # Workaround for FastMCP 2.13.0.2 bug: override websocket protocol
    # The bug tries to use 'websockets-sansio' which doesn't exist
    uvicorn_config = {"ws": "websockets"}  # Use standard websockets protocol

    if transport == "sse":
        await mcp.run_sse_async(port=port, uvicorn_config=uvicorn_config)
    elif transport == "http":
        await mcp.run_http_async(
            transport="http", port=port, uvicorn_config=uvicorn_config
        )
    else:
        # stdio transport doesn't need uvicorn
        await mcp.run_stdio_async()


def main():
    # get command line arguments
    transport = os.getenv("MCP_PYREPL_TRANSPORT", "stdio")
    port = int(os.getenv("MCP_PYREPL_PORT", "8200"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--transport", type=str, default=transport)
    parser.add_argument("--port", type=int, default=port)
    args = parser.parse_args()

    # Use async API with uvicorn config workaround for FastMCP 2.13.0.2 bug
    asyncio.run(run_server_async(args.transport, args.port))


if __name__ == "__main__":
    main()
