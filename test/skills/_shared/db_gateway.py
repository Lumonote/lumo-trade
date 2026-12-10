"""Compatibility wrapper for the production agent query runtime."""
from pathlib import Path
import sys
_project_root = str(Path(__file__).resolve().parents[3])
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)
from webui.services.agent_query.db_gateway import *  # noqa: F401,F403,E402
