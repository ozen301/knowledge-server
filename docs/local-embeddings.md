# Set up hybrid search

Hybrid search finds passages by meaning as well as by keywords, for
example an English note for a Japanese question. It needs the Granite
model files and a vector cache for the notes. Without them,
`knowledge_search_passages` still works and ranks by keywords only.
All inference runs on the local CPU.

## Download the model

Use an x86-64 machine with AVX2. Run the following commands from the
project root. Choose a fresh private directory outside the project,
vault checkout and proposal repository. The two files require about
331 MiB. Keep the files read-only for the server account.

```sh
export KNOWLEDGE_MODEL_DIR="$HOME/.local/share/knowledge-server/granite-311m-r2"
export KNOWLEDGE_CACHE_DIR="$HOME/.cache/knowledge-server/example-root"
install -d -m 700 "$KNOWLEDGE_MODEL_DIR"
revision=44399559930365213510b1ee2eb15ded83374f0e
base="https://huggingface.co/ibm-granite/granite-embedding-311m-multilingual-r2/resolve/$revision"
curl -fL "$base/tokenizer.json" -o "$KNOWLEDGE_MODEL_DIR/tokenizer.json"
curl -fL "$base/onnx/model_quint8_avx2.onnx" -o "$KNOWLEDGE_MODEL_DIR/model_quint8_avx2.onnx"
chmod 400 "$KNOWLEDGE_MODEL_DIR/tokenizer.json" "$KNOWLEDGE_MODEL_DIR/model_quint8_avx2.onnx"
```

Give each authorized root its own private cache directory. Refreshing the
cache creates it.

## Check the model

Run this check with the locked environment. Granite verifies both file
hashes before loading. If verification fails, check the revision and
download both files again into a fresh directory.

```sh
uv run --locked python - <<'PY'
import os
from pathlib import Path
from knowledge_server.core.embeddings import Granite

model = Granite(Path(os.environ["KNOWLEDGE_MODEL_DIR"]))
query = model.embed_query("Where are the backups?")
passage = model.embed_passage("The nightly backups are on the NAS.")
assert query.shape == passage.shape == (768,)
print(float(query @ passage))
PY
```

Expect one finite similarity score between −1 and 1, allowing for
floating-point rounding. This checks model execution. Use the
[saved questions](v2/evaluation.md#everyday-questions) to judge retrieval.

## Build the cache for local hosts

Set `KNOWLEDGE_ROOT` to the same directory as your MCP host does, keep the
two variables from the download step, and build the cache:

```sh
export KNOWLEDGE_ROOT=/path/to/knowledge-vault
uv run --locked knowledge-server-refresh
```

The command prints how many vectors it computed and reused. The first run
embeds every passage and can take minutes for a large vault. Then add
`KNOWLEDGE_MODEL_DIR` and `KNOWLEDGE_CACHE_DIR`, with absolute paths, to
the server's environment in the
[host registration](use-with-local-hosts.md#register-with-claude-code) and
restart the host. A ranked search should now return `"method": "hybrid"`.

Run the command again after pulling or making many edits. The stdio server
never writes the cache. Search embeds new or changed passages itself, but
a search that needs dozens of them can run out of time and fall back to
keywords. Each running stdio server loads its own copy of the model, about
700 MiB of memory, at its first ranked search.

## Prepare the HTTP service

Copy the verified files to the host. Keep ownership with root and give
the service group read access.

```sh
model=/opt/knowledge-server-models
sudo install -d -o root -g knowledge-server -m 0750 "$model"
sudo install -o root -g knowledge-server -m 0640 \
  "$KNOWLEDGE_MODEL_DIR/tokenizer.json" \
  "$KNOWLEDGE_MODEL_DIR/model_quint8_avx2.onnx" "$model/"
```

Set the [container paths](v2/maintenance.md#enable-the-authorized-root)
and recreate the service. It [refreshes the cache in the background](http-contract.md#background-cache-refresh).
Ranked search uses keywords until the first refresh ends.

To diagnose a fallback, run the [Compose refresh command](v2/maintenance.md#repair-the-cache).
Allow disk space for both cache generations.

Refresh compares current inputs with the published cache and computes
missing or invalid vectors. Run it again with the same notes. Expect zero
computed and a reused count equal to the previous total. A refresh can
also drop obsolete entries without computing any new vectors.

## Troubleshoot the fallback

`"fallback": "semantic_unavailable"` means that a search ranked by
keywords only. Check the embedding settings and run the refresh command
to diagnose the model and cache.

| Message | What to do |
|---|---|
| `Set KNOWLEDGE_MODEL_DIR and KNOWLEDGE_CACHE_DIR.` | Set both variables. |
| `A pinned embedding asset is missing or unreadable.` or `... did not pass verification.` | [Download the files](#download-the-model) again and check their permissions. |
| `Another refresh of this vector cache is running.` | Wait for it to finish. |
| `Notes changed during the refresh. The previous cache was kept.` | Run the command again when the notes are not changing. |
| `The vector cache could not be written.` | Check the free space and the permissions of the cache directory. |

Refresh rebuilds a missing or corrupt cache or one whose model or runtime
fingerprint changed. An interruption before publication leaves the
previous generation in place. The next refresh removes abandoned staging
files. Keep the checkout and the proposal repository intact. For a change
of scope, follow [Narrow the root](#narrow-the-root) first.

After recovery, restart any service you stopped and repeat a short ranked
search. Check for `method: "hybrid"`, a null `fallback` and
`coverage: "current"`. If the cache is current but searches still fall
back, try one request with no competing work. The inference time budget
includes waiting for the model. Under sustained pressure, remove both
embedding settings and restart to use BM25 until capacity is available.

## Narrow the root

A cache holds vectors and hashes but no text or paths. Before you serve a
smaller part of the vault, still remove what was derived from the rest:

1. Stop every server and refresh that uses the cache.
2. Delete the cache directory.
3. Set the new root and, for local hosts, build the cache again.
4. Start the server.
