"""Refresh the vector cache of a stdio installation.

Run it as `knowledge-server-refresh` with the server's environment variables.
The stdio server itself never writes the cache.
"""

import logging
import sys

from knowledge_server.config import ConfigurationError, load_config
from knowledge_server.core.embedding_inputs import EmbeddingError
from knowledge_server.core.models import KnowledgeError
from knowledge_server.core.paths import PathPolicy
from knowledge_server.core.vector_cache import LocalEmbeddings, refresh_cache

_logger = logging.getLogger("knowledge_server")


def main() -> int:
    """Refresh the cache once and report how many vectors were computed.

    Returns:
        The process exit status: 0 if the cache is current, 1 if the
        configuration is unusable or the refresh failed.
    """
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        format="knowledge-server-refresh %(levelname)s: %(message)s",
    )
    try:
        config = load_config()
        policy = PathPolicy(config.root)
    except ConfigurationError as error:
        _logger.error("%s", error)
        return 1
    except OSError:
        _logger.error("KNOWLEDGE_ROOT could not be opened.")
        return 1
    embeddings = LocalEmbeddings.from_directories(config.model_dir, config.cache_dir)
    if embeddings is None:
        _logger.error("Set KNOWLEDGE_MODEL_DIR and KNOWLEDGE_CACHE_DIR.")
        return 1
    try:
        result = refresh_cache(policy, embeddings)
    except (EmbeddingError, KnowledgeError) as error:
        _logger.error("%s", error)
        return 1
    print(f"Vectors computed: {result.computed}, reused: {result.reused}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
