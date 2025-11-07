from concurrent.futures import ThreadPoolExecutor
import asyncio
import logging
from typing import Dict, List
import namer
import atexit

from mcp_pyrepl.session import SESSIONS_BASE_DIR, Session

# Configure logging
logger = logging.getLogger(__name__)

# Thread pool for running blocking operations
thread_pool = ThreadPoolExecutor()


class SessionManager:
    def __init__(self):
        self.active_sessions: Dict[str, Session] = {}
        self.sessions_lock = asyncio.Lock()
        self.logger = logger

    async def create_session(self, session_id: str | None = None) -> Session:
        """Create a new session and add it to active sessions.

        Args:
            session_id: Optional session ID. If not provided, a random ID will be generated.

        Returns:
            The created Session instance.
        """
        if session_id is None:
            session_id = namer.generate()

        async with self.sessions_lock:
            if session_id in self.active_sessions:
                self.logger.error(f"Session with ID {session_id} already exists")
                raise ValueError(f"Session with ID {session_id} already exists")

            session = Session(session_id, SESSIONS_BASE_DIR)
            # Create the session asynchronously
            await session.create()

            # Add to active sessions
            self.active_sessions[session_id] = session
            self.logger.info(f"Created and activated session: {session_id}")

            return session

    async def get_session(
        self, session_id: str, create_if_missing: bool = False
    ) -> Session:
        """Get an existing session, optionally creating it if missing."""
        async with self.sessions_lock:
            session = self.active_sessions.get(session_id)
            if not session:
                # Session not in memory - check if directory exists from a previous run
                session_dir = SESSIONS_BASE_DIR / session_id
                if session_dir.exists() and (session_dir / "venv").exists():
                    # Session directory exists with expected structure - resurrect it
                    self.logger.info(f"Resurrecting session {session_id} from disk...")
                    session = Session(session_id, SESSIONS_BASE_DIR)
                    # Don't call session.create() - it would error if dir exists
                    # When needed, _ensure_helper_running will start the helper process
                    self.active_sessions[session_id] = session
                    # Add a warning that the execution state is fresh/reset
                    self.logger.info(
                        f"Note: Session {session_id} resurrected with fresh execution state."
                    )
                elif create_if_missing:
                    # No existing directory and allowed to create
                    session = Session(session_id, SESSIONS_BASE_DIR)
                    # Use ThreadPoolExecutor to run the blocking session.create() in a background thread
                    await asyncio.get_event_loop().run_in_executor(
                        thread_pool, session.create
                    )
                    self.active_sessions[session_id] = session
                else:
                    # No existing directory and not allowed to create
                    self.logger.error(f"Session '{session_id}' not found.")
                    raise ValueError(
                        f"Session '{session_id}' not found. Please create it first."
                    )
            return session

    async def destroy_session(self, session_id: str) -> bool:
        """Destroy a session and remove it from active sessions."""
        async with self.sessions_lock:
            session = self.active_sessions.get(session_id)
            if not session:
                self.logger.warning(f"Session {session_id} not found for destruction")
                return False

            await session.destroy()
            del self.active_sessions[session_id]
            self.logger.info(
                f"Session {session_id} destroyed and removed from active sessions"
            )
            return True

    async def reset_session(self, session_id: str) -> bool:
        """Reset an existing session."""
        async with self.sessions_lock:
            session = self.active_sessions.get(session_id)
            if not session:
                self.logger.warning(f"Session {session_id} not found for reset")
                return False

            await session.reset()
            self.logger.info(f"Session {session_id} reset successfully")
            return True

    def list_active_sessions(self) -> List[str]:
        """Return a list of active session IDs."""
        return list(self.active_sessions.keys())

    def list_all_sessions(self) -> List[str]:
        """Return a list of all session IDs (including those on disk)."""
        # Get active sessions
        active_ids = set(self.active_sessions.keys())

        # Get sessions that exist on disk
        disk_ids = set()
        if SESSIONS_BASE_DIR.exists():
            for path in SESSIONS_BASE_DIR.iterdir():
                if path.is_dir() and (path / "venv").exists():
                    disk_ids.add(path.name)

        # Return combined list (no duplicates)
        return list(active_ids.union(disk_ids))

    # Cleanup logic for server shutdown using atexit
    async def cleanup_sessions(self):
        """Clean up all active sessions on shutdown."""
        logger.info("Server shutting down, cleaning up active sessions...")
        async with self.sessions_lock:
            for session_id, session in list(self.active_sessions.items()):
                try:
                    logger.info(f"Cleaning up session {session_id}")
                    await session.destroy()
                    del self.active_sessions[session_id]
                except Exception as e:
                    logger.error(f"Error cleaning up session {session_id}: {e}")

        # Shutdown thread pool
        thread_pool.shutdown(wait=True)
        logger.info("All sessions cleaned up.")


# Create a singleton instance
session_manager = SessionManager()


def shutdown_handler():
    """Run the async cleanup routine and block until it's done"""
    try:
        logger.info("Running shutdown cleanup")
        # Create a new event loop for cleanup that won't conflict with existing one
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        # Run the cleanup coroutine
        loop.run_until_complete(session_manager.cleanup_sessions())
        loop.close()
        logger.info("Cleanup completed during shutdown")
    except Exception as e:
        logger.error(f"Error during shutdown cleanup: {e}")


atexit.register(shutdown_handler)
