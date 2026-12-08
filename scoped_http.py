"""Explicit, single-project cognitive reader for trusted local HTTP hosts.

The scoped app has its own tool registry. It cannot dispatch owner tools,
including global graph, memory-ID and mutation tools. The host selects an
existing project ID; no request can choose a different database project.
"""
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from .cognitive_continuity import charter
from .cognitive_store import CognitiveIntegrityError
from .context_compiler import ContextBudgetError, compile_context

PROJECT_ENV = "MEMERY_HTTP_PROJECT_ID"


def scoped_project(db, project_id, token, transport):
    """Fail closed on invalid explicit scoped configuration."""
    if project_id is None:
        return None
    if transport != "streamable-http" or token is None:
        raise ValueError("Scoped HTTP requires HTTP transport and an explicit token")
    if not project_id or project_id != project_id.strip():
        raise ValueError("Invalid scoped HTTP project")
    project = db.get_project(project_id)
    if project is None:
        raise ValueError("Invalid scoped HTTP project")
    return project["id"], project["name"]


def build_scoped_app(db, store, scope, *, host, port, path,
                     json_response, stateless_http):
    project_id, project_name = scope
    service = FastMCP("CogContinuum scoped cognitive reader", host=host,
                      port=port, streamable_http_path=path,
                      json_response=json_response, stateless_http=stateless_http)

    def allowed(requested_name):
        if requested_name != project_name:
            return False
        try:
            current = db.get_project(project_id)
            return current is not None and current["name"] == project_name
        except Exception:
            # A failed grant lookup cannot authorize disclosure.
            return False

    def scoped_read(requested_name, read):
        if not allowed(requested_name):
            return {"error": "Project access denied"}
        try:
            result = read()
        except ContextBudgetError:
            result = {"error": "Required cognitive context exceeds byte budget"}
        except CognitiveIntegrityError:
            result = {"error": "Cognitive integrity check failed"}
        except ValueError:
            result = {"error": "Invalid cognitive read request"}
        except Exception:
            # Never forward internal exception text to a scoped reader.
            result = {"error": "Cognitive read failed"}
        # A project can be renamed or deleted while a read is in progress.
        # Discard its result if the original grant no longer matches.
        if not allowed(requested_name):
            return {"error": "Project access denied"}
        return result

    @service.custom_route("/health", methods=["GET"])
    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "mode": "scoped-cognitive-reader"})

    @service.tool()
    def recall_cognitive_assets(project_name: str, task: str, limit: int = 10) -> dict:
        """Read current cognition only within the host-authorized project."""
        return scoped_read(project_name, lambda: store.recall(project_id, task, limit))

    @service.tool()
    def compile_cognitive_context(project_name: str, task: str, max_bytes: int = 16384,
                                  candidate_limit: int = 100,
                                  output_format: str = "json") -> dict:
        """Compile cognition only within the host-authorized project."""
        return scoped_read(
            project_name,
            lambda: compile_context(store, project_id, task, max_bytes=max_bytes,
                                    candidate_limit=candidate_limit,
                                    output_format=output_format))

    @service.tool()
    def get_cognitive_charter() -> dict:
        """Read application-level principles, not an authorization grant."""
        return {"principles": charter()}

    return service.streamable_http_app()
