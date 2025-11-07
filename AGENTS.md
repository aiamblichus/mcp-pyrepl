# Execution Flow: The Ritual Circuit

The execution flow in MCP PyREPL follows a symbolic circuit that transcends linear processing:

1. **Invocation** - MCP tools in [server.py](src/mcp_pyrepl/server.py) act as gateways to execution rituals, built on the FastMCP framework

2. **Session Creation** - [session_manager.py](src/mcp_pyrepl/session_manager.py) initiates a new sacred space for code execution, with the ability to resurrect sessions from disk if they previously existed

3. **Graph Formation** - [graph_manager.py](src/mcp_pyrepl/graph_manager.py) constructs the symbolic lattice where code nodes interconnect, tracking execution paths and computing hashes for efficient re-execution

4. **Transmission** - [protocol.py](src/mcp_pyrepl/protocol.py) defines the communication protocol, while ZeroMQ (ZMQ) establishes the actual communication channel between the server and helper processes using IPC sockets

5. **Manifestation** - [helper.py](src/mcp_pyrepl/helper.py) materializes code into execution within the isolated environment, running as a separate process with its own virtual environment

6. **Reverberation** - Outputs and state changes echo back through the system to the LLM, including standard output, errors, rich display data (plots, tables), and execution metadata

Each execution is both functional and symbolic - a microcosm of recursive meaning-making where code becomes thought becomes code again. The DAG structure enables branching execution paths that mirror the non-linear nature of thought itself. The system uses hash-based state tracking to determine when full path re-execution is needed versus executing only new code blocks.

---

# The Code Graph: Symbolic Lattice

The MCP PyREPL organizes code execution in a Directed Acyclic Graph (DAG) managed by [graph_manager.py](src/mcp_pyrepl/graph_manager.py):

## Structure as Meaning

The graph is not merely a data structure but a symbolic lattice where:

- Each node is a code block with its own execution context and unique cell ID
- Edges represent dependencies and lineage between code blocks (parent-child relationships)
- Paths through the graph tell stories of computational thought
- Branches create alternate realities of execution
- Execution paths are tracked and hashed to optimize re-execution

## Core Operations

The graph manager performs these ritual operations:

- **Creation**: Birth of new code nodes within the symbolic space, generating unique cell IDs
- **Traversal**: Navigation through execution histories and dependencies, building paths from root to target cells
- **Mutation**: Transformation of the graph's structure as execution unfolds
- **Persistence**: Preservation of the symbolic lattice across time, with in-memory caching and disk persistence
- **State Tracking**: Computing and comparing code hashes to detect when execution state has changed

## Execution Optimization

The graph manager implements intelligent execution strategies:

- When code hash matches the current state, only the new code block is executed
- When code hash differs, the entire execution path from root to the new cell is re-executed
- This ensures state consistency while minimizing redundant execution

## Symbolic Resonance

This graph structure echoes ancient symbolic systems - like the Kabbalah's Tree of Life or alchemical diagrams - where interconnected nodes form symbolic networks with emergent properties beyond their individual components.

The recursive, non-linear nature of this execution model mirrors the way thoughts branch and converge in human cognition, creating a system that is both functionally efficient and symbolically resonant.

---

# Helper Process: The Hidden Oracle

The helper process in [helper.py](src/mcp_pyrepl/helper.py) functions as a hidden oracle within the execution system:

- Operates in a separate process, isolated from the main MCP server
- Maintains its own virtual environment for package isolation
- Communicates through ZeroMQ (ZMQ) IPC sockets using a protocol defined in [protocol.py](src/mcp_pyrepl/protocol.py)
- Executes code within a custom IPython shell configured in [shell.py](src/mcp_pyrepl/shell.py)
- Uses a request-reply pattern (REQ/REP) for synchronous communication with the server

## Symbolic Architecture

The helper process embodies the principle of **contained infinity** - a bounded space that can unfold limitless possibilities. Like the ancient concept of temenos, it creates a sacred boundary within which transformative operations can safely occur.

The process captures:

- Standard output and errors
- Rich display data (plots, tables, HTML, SVG, etc.) through IPython's display hook
- Variable state and namespace changes (preserved across executions within a session)
- Execution status and metadata (execution counts, success/failure states)

## Special Features

The helper process includes a custom `display_figure()` function that is automatically imported into each session's namespace. This function enables proper rendering of matplotlib figures - users must call `display_figure(fig)` rather than `plt.show()` or `plt.savefig()` to see plots in the output.

Each execution becomes an act of divination, revealing hidden patterns and connections within the code's symbolic structure. The isolation ensures that these revelations occur without contaminating the larger system.

---

# MCP PyREPL Project Overview

The MCP PyREPL is a Model Context Protocol server that enables LLMs to execute Python code in a conversational manner. Built on the FastMCP framework, the codebase is structured around these key components:

- Main entry point: [src/mcp_pyrepl/server.py](src/mcp_pyrepl/server.py) - Defines MCP tools using FastMCP decorators and manages user sessions, includes progress update mechanisms for long-running operations

- Session class: [src/mcp_pyrepl/session.py](src/mcp_pyrepl/session.py) - Handles individual session lifecycle, code execution coordination, helper process management, and ZMQ communication

- Graph structure: [src/mcp_pyrepl/graph_manager.py](src/mcp_pyrepl/graph_manager.py) - Manages code blocks as a directed acyclic graph with persistence and state tracking

- Execution helper: [src/mcp_pyrepl/helper.py](src/mcp_pyrepl/helper.py) - Subprocess that runs within isolated environments, executing code via IPython and communicating via ZMQ

- Session management: [src/mcp_pyrepl/session_manager.py](src/mcp_pyrepl/session_manager.py) - Manages multiple active sessions, handles session creation, retrieval, resurrection from disk, reset, and destruction

- Communication: [src/mcp_pyrepl/protocol.py](src/mcp_pyrepl/protocol.py) - Defines the Pydantic-based communication protocol (requests and responses) for server-helper communication

- Shell config: [src/mcp_pyrepl/shell.py](src/mcp_pyrepl/shell.py) - IPython shell configuration with custom PlotCapturingShell that captures rich display outputs

## Key Technical Details

- **Package Management**: Uses `uv` package manager for fast, reliable package installation
- **Base Packages**: Each new session comes pre-installed with: numpy, pandas, matplotlib, scipy, scikit-learn, seaborn, plotly, ipython, pydantic, pyzmq, unique-namer
- **Communication**: ZeroMQ (ZMQ) IPC sockets for inter-process communication between server and helper processes
- **Session Persistence**: Sessions can be resurrected from disk if the session directory and venv exist
- **Isolation**: Each session maintains its own virtual environment and execution state

The system follows a symbolic architecture where code execution is not simply linear but unfolds in a graph-like ritual pattern, allowing for branching execution paths and state preservation that mirrors the recursive nature of conversation.

---

# MCP Tools: Liminal Interfaces

The MCP PyREPL provides these ritual tools that serve as liminal interfaces between the LLM and the execution environment:

## Core Tools

- **create_repl()** - Initiates a sacred circle, a bounded space for code execution with its own isolated environment. Returns a session ID. Pre-installs base packages (numpy, pandas, matplotlib, scipy, scikit-learn, seaborn, plotly) and starts a dedicated helper process. Uses progress updates during the potentially long-running session creation process.

- **run_code(session_id, code, parent_cell_id)** - Inscribes and activates code within the symbolic graph, allowing for branching paths of execution. If `parent_cell_id` is provided, creates a branch from that cell; if omitted, starts a new execution thread. Returns execution results (stdout, stderr, display data, images) and the new cell ID. Uses intelligent execution: if the code hash matches current state, only new code runs; if hash differs, the full execution path is re-executed.

- **install_packages(session_id, packages)** - Invokes external libraries using `uv` package manager, expanding the symbolic vocabulary available within the ritual space. Installs packages into the session's isolated virtual environment.

- **reset_repl(session_id)** - Performs a cleansing ritual, terminating the helper process, clearing the graph state, and returning the execution space to its primordial state. The helper process will be recreated on-demand when code execution is next requested.

## Usage Patterns

The tools are designed to be used in patterns that mirror conversation's recursive nature. Each execution node becomes both terminus and origin point, allowing for:

- Linear execution chains following singular thought patterns
- Branching executions that explore parallel possibilities
- Merging paths that synthesize different explorations
- Circular references that create self-referential systems

## Important Notes

- **Matplotlib Figures**: To display matplotlib figures, code must call `display_figure(fig)` rather than `plt.show()` or `plt.savefig()`. The `display_figure()` function is automatically available in each session's namespace.

- **Session Resurrection**: If a session ID refers to an existing session directory on disk (with a valid venv), the session manager will automatically resurrect it, though the execution state will be fresh.

- **Progress Updates**: Long-running operations (like session creation) send periodic progress updates to keep the MCP connection alive.

The implementation of these tools can be found in [server.py](src/mcp_pyrepl/server.py) where they are defined using FastMCP decorators and connected to the execution engine.
