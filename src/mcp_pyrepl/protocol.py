from pydantic import BaseModel, Field
from typing import Any, Dict, List, Optional, Literal


class BaseRequest(BaseModel):
    request_type: str  # Instance field for serialization


class ExecuteRequest(BaseRequest):
    request_type: str = "execute"  # Instance field with default value
    code: str


class InstallRequest(BaseRequest):
    request_type: str = "install"  # Instance field with default value
    packages: List[str]


class ResetRequest(BaseRequest):
    request_type: str = "reset"  # Instance field with default value


# --- Responses (Helper -> Server) ---


class BaseResponse(BaseModel):
    status: Literal["ok", "error"]


class ExecuteResponse(BaseResponse):
    status: Literal["ok"] = "ok"
    stdout: str = ""
    stderr: str = ""
    # List of MIME bundles from IPython's display hook
    # e.g. [{"text/plain": "...", "image/png": "base64..."}]
    display_data: List[Dict[str, Any]] = Field(default_factory=list)
    execution_count: Optional[int] = None  # IPython's execution counter


class InstallResponse(BaseResponse):
    status: Literal["ok"] = "ok"
    output: str  # Combined stdout/stderr from pip


class ResetResponse(BaseResponse):
    status: Literal["ok"] = "ok"
    message: str = "Namespace reset successfully"


class ErrorResponse(BaseResponse):
    status: Literal["error"] = "error"
    error_type: str  # e.g., "ValueError", "RuntimeError", "ValidationError"
    error_message: str
    traceback: Optional[str] = None  # Optional full traceback string


# Type hint for union of possible responses might be useful
ResponseType = ExecuteResponse | InstallResponse | ResetResponse | ErrorResponse
