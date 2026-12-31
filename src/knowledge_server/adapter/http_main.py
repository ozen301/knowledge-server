"""Launch the protected loopback HTTP server in an explicit mode."""

import argparse
import logging
import os
import shutil
from pathlib import Path
from typing import Never

import uvicorn

from knowledge_server.adapter.http import create_http_app
from knowledge_server.adapter.http_config import load_launch_config
from knowledge_server.adapter.http_logging import STARTUP_FORMAT, configure_http_logging
from knowledge_server.adapter.synthetic import verify_synthetic_root
from knowledge_server.config import ConfigurationError
from knowledge_server.core.models import KnowledgeError
from knowledge_server.core.paths import PathPolicy
from knowledge_server.core.vector_cache import LocalEmbeddings

_logger = logging.getLogger("knowledge_server.http")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        # argparse's default diagnostics echo untrusted argument values.
        raise ConfigurationError("HTTP configuration is required.")


def main(argv: list[str] | None = None) -> int:
    """Validate the configuration and root, then run on IPv4 loopback.

    In `synthetic` mode, the root must hold exactly the packaged sample notes.
    In `vault` mode, the process must not be able to write to the root
    directory. With vault_remote configured, the server initializes its
    internal object store under STATE_DIRECTORY and imports the checkout's
    HEAD without contacting the remote. The server runs until it receives a
    signal. After SIGINT (Ctrl-C), Uvicorn shuts down gracefully and this
    function returns zero. After SIGTERM, Uvicorn shuts down gracefully and
    then re-raises the signal, so the process ends by SIGTERM instead of
    returning.

    Args:
        argv: Optional explicit command arguments; None uses process arguments.

    Returns:
        Zero after a SIGINT shutdown or a help request, or one after a startup
        or runtime failure, which logs only a fixed category.
    """
    configure_http_logging()
    parser = _Parser(description="Run the protected loopback HTTP server.")
    parser.add_argument("--config", required=True, type=Path)
    try:
        args = parser.parse_args(argv)
        launch = load_launch_config(args.config)
        if launch.mode == "synthetic":
            verify_synthetic_root(launch.root)
        elif os.access(launch.root, os.W_OK):
            _logger.error(STARTUP_FORMAT, "writable-root")
            return 1
        policy = PathPolicy(launch.root)
        ripgrep = shutil.which("rg")
        if ripgrep is None:
            _logger.error(STARTUP_FORMAT, "missing-ripgrep")
            return 1
        try:
            app = create_http_app(
                policy,
                launch.http,
                ripgrep=ripgrep,
                embeddings=LocalEmbeddings.from_directories(
                    launch.model_dir, launch.cache_dir
                ),
                vault_remote=launch.vault_remote,
            )
        except KnowledgeError, OSError, ValueError:
            if launch.vault_remote is None:
                raise
            _logger.error(STARTUP_FORMAT, "vault-remote")
            return 1
        uvicorn.run(
            app,
            host="127.0.0.1",
            port=launch.http.port,
            access_log=False,
            proxy_headers=False,
            log_config=None,
            server_header=False,
            lifespan="on",
        )
    except SystemExit as error:
        # Uvicorn exits directly after startup failures; keep its status and
        # diagnostics consistent with the rest of this launcher. Help exits
        # successfully through argparse before any server starts.
        if error.code == 0:
            return 0
        _logger.error(STARTUP_FORMAT, "runtime")
        return 1
    except ConfigurationError, OSError, ValueError:
        _logger.error(STARTUP_FORMAT, "configuration")
        return 1
    except Exception:  # noqa: BLE001
        _logger.error(STARTUP_FORMAT, "runtime")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
