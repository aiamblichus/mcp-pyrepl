import json
import asyncio
import hashlib
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any, cast
import uuid
import logging


class AsyncFileWrapper:
    def __init__(self, file_obj):
        self.file_obj = file_obj

    async def read(self):
        return self.file_obj.read()

    async def write(self, data):
        return self.file_obj.write(data)


class AsyncFileContextManager:
    def __init__(self, path, mode):
        self.path = path
        self.mode = mode
        self.file = None
        self.async_wrapper = None

    async def __aenter__(self):
        self.file = open(self.path, self.mode)
        self.async_wrapper = AsyncFileWrapper(self.file)
        return self.async_wrapper

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.file:
            self.file.close()


class AsyncFilesModule:
    @staticmethod
    def open(path, mode):
        return AsyncFileContextManager(path, mode)


aiofiles = cast(Any, AsyncFilesModule())

logger = logging.getLogger(__name__)


class GraphManager:
    """Manages code graph persistence with memory caching."""

    def __init__(self, session_dir: Path):
        self.session_dir = session_dir
        self.graph_path = session_dir / "graph.json"
        self.state_path = session_dir / "state.json"
        self._graph_cache: Dict[str, Any] = {"cells": {}, "last_cell_id": None}
        self._state_cache: Dict[str, Any] = {
            "current_execution_hash": "",
            "last_executed_path": [],
        }
        self._lock = asyncio.Lock()  # For thread safety
        self.logger = logging.getLogger(f"{__name__}.{session_dir.name}")

    async def initialize(self):
        """Initialize graph and state storage."""
        self.logger.info(f"Initializing graph manager for {self.session_dir}")
        async with self._lock:
            # Initialize graph structure if needed
            if not self.graph_path.exists():
                await self._write_graph()
                self.logger.info(f"Created new graph file at {self.graph_path}")
            else:
                await self._load_graph()
                self.logger.info(f"Loaded existing graph from {self.graph_path}")

            # Initialize state tracking if needed
            if not self.state_path.exists():
                await self._write_state()
                self.logger.info(f"Created new state file at {self.state_path}")
            else:
                await self._load_state()
                self.logger.info(f"Loaded existing state from {self.state_path}")

    async def _load_graph(self):
        """Load graph from disk into memory."""
        try:
            async with aiofiles.open(self.graph_path, "r") as f:
                content = await f.read()
                self._graph_cache = json.loads(content)
        except Exception as e:
            self.logger.error(f"Error loading graph: {e}")
            # Initialize with empty graph if loading fails
            self._graph_cache = {"cells": {}, "last_cell_id": None}

    async def _write_graph(self):
        """Write in-memory graph to disk."""
        try:
            async with aiofiles.open(self.graph_path, "w") as f:
                await f.write(json.dumps(self._graph_cache, indent=2))
        except Exception as e:
            self.logger.error(f"Error writing graph: {e}")

    async def _load_state(self):
        """Load state from disk into memory."""
        try:
            async with aiofiles.open(self.state_path, "r") as f:
                content = await f.read()
                self._state_cache = json.loads(content)
        except Exception as e:
            self.logger.error(f"Error loading state: {e}")
            # Initialize with empty state if loading fails
            self._state_cache = {"current_execution_hash": "", "last_executed_path": []}

    async def _write_state(self):
        """Write in-memory state to disk."""
        try:
            async with aiofiles.open(self.state_path, "w") as f:
                await f.write(json.dumps(self._state_cache, indent=2))
        except Exception as e:
            self.logger.error(f"Error writing state: {e}")

    async def add_node(self, code: str, parent_id: Optional[str] = None) -> str:
        """Add a new code node to the graph."""
        async with self._lock:
            # Generate unique cell ID
            cell_id = f"cell_{uuid.uuid4().hex[:8]}"

            # Update in-memory cache first
            self._graph_cache["cells"][cell_id] = {
                "code": code,
                "parent": parent_id,
                "timestamp": datetime.utcnow().isoformat() + "Z",
            }
            self._graph_cache["last_cell_id"] = cell_id

            # Then persist to disk
            await self._write_graph()
            self.logger.info(f"Added new node {cell_id} with parent {parent_id}")
            return cell_id

    async def get_execution_path(self, cell_id: str) -> List[str]:
        """Get execution path from root to specified cell."""
        async with self._lock:
            # Use cached graph data
            path = []
            current = cell_id

            # Traverse backwards from target cell to root
            while current is not None:
                # Check if current cell exists in the graph
                if current not in self._graph_cache["cells"]:
                    self.logger.error(f"Cell {current} not found in graph")
                    break

                path.insert(0, current)
                current = self._graph_cache["cells"][current]["parent"]

            self.logger.info(f"Computed path for {cell_id}: {path}")
            return path

    async def get_code_for_path(self, path: List[str]) -> str:
        """Get concatenated code for all cells in path."""
        async with self._lock:
            code_concat = ""
            for cell_id in path:
                if cell_id in self._graph_cache["cells"]:
                    code_concat += self._graph_cache["cells"][cell_id]["code"] + "\n"
                else:
                    self.logger.warning(
                        f"Cell {cell_id} not found when building code path"
                    )
            return code_concat

    async def compute_code_hash(self, path: List[str]) -> str:
        """Compute hash based on code in path."""
        code_concat = await self.get_code_for_path(path)
        hash_value = "sha256:" + hashlib.sha256(code_concat.encode()).hexdigest()
        self.logger.debug(f"Computed hash {hash_value} for path of length {len(path)}")
        return hash_value

    async def get_current_hash(self) -> str:
        """Get current execution hash."""
        async with self._lock:
            return self._state_cache["current_execution_hash"]

    async def get_last_executed_path(self) -> List[str]:
        """Get the last executed path."""
        async with self._lock:
            return self._state_cache.get("last_executed_path", [])

    async def update_current_hash(self, hash_value: str, path: List[str]):
        """Update current execution hash and path."""
        async with self._lock:
            self._state_cache["current_execution_hash"] = hash_value
            self._state_cache["last_executed_path"] = path
            await self._write_state()
            self.logger.info(
                f"Updated hash to {hash_value} for path of length {len(path)}"
            )

    async def get_cell(self, cell_id: str) -> Optional[Dict[str, Any]]:
        """Get a specific cell by ID."""
        async with self._lock:
            return self._graph_cache["cells"].get(cell_id)

    async def get_all_cells(self) -> Dict[str, Dict[str, Any]]:
        """Get all cells."""
        async with self._lock:
            return self._graph_cache["cells"].copy()

    async def clear(self):
        """Clear all cells and reset state."""
        async with self._lock:
            self._graph_cache = {"cells": {}, "last_cell_id": None}
            self._state_cache = {"current_execution_hash": "", "last_executed_path": []}
            await self._write_graph()
            await self._write_state()
            self.logger.info("Graph and state cleared")
