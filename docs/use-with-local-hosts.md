# Use with local MCP hosts

This guide explains how to connect Knowledge Server to a local MCP host, such
as Claude Code or Codex, over stdio. Its last section, [how the tools
behave](#how-the-tools-behave), applies to every client. The
[README](../README.md#quick-start) has the short version, and the [tool
contract](tool-contract.md) defines the exact tool behavior.

The MCP host starts the server as a subprocess and talks to it over stdin and
stdout; you do not start it yourself. Web clients such as ChatGPT use the same
tools through a separate, protected HTTP service; the
[Compose](deploy-with-compose.md) and [web client](use-with-web-clients.md)
guides cover that setup.

## Requirements

- A clone of this repository. The examples use `/path/to/knowledge-server`;
  replace it with the absolute path of your clone.
- uv. It installs Python 3.14 and the locked dependencies when the command
  first runs.
- ripgrep (`rg`) on the `PATH` that the host gives the server.
- A local vault checkout. The examples use `/path/to/knowledge-vault`;
  replace it with its absolute path.
- For ranked search, Python must include SQLite FTS5. An unavailable
  FTS5 module causes `SEARCH_FAILED` on ranked requests.
- To find passages by meaning as well as by keywords, also
  [set up hybrid search](local-embeddings.md).

If the host restricts tool access, allow `knowledge_search_passages`,
`knowledge_search_literal`, `knowledge_read` and `knowledge_list`.
Stdio exposes only these four tools. [Write proposals](use-with-web-clients.md#set-up-write-proposals)
require an HTTP server with a configured vault remote.

Use a separate checkout for development so tests and edits do not
affect the server your host launches for everyday use.

## Register with Claude Code

```sh
claude mcp add --scope user knowledge \
  -e KNOWLEDGE_ROOT=/path/to/knowledge-vault \
  -- uv run --project /path/to/knowledge-server --locked knowledge-server
```

`--scope user` makes the server available in every directory and stores it in
`~/.claude.json`. Without it, the server is available only in the directory
where you ran the command. Do not use `--scope project` in this repository,
because it writes an `.mcp.json` file into the working directory. `claude mcp
list` starts the server and shows `✔ Connected` when it works; in a session,
`/mcp` shows the same status.

Claude Code asks for permission before it calls a tool. The tool names have
the prefix `mcp__knowledge__`, for example
`mcp__knowledge__knowledge_search_passages` for questions and
`mcp__knowledge__knowledge_search_literal` for exact text.

To remove the server: `claude mcp remove --scope user knowledge`.

## Register with Codex

```sh
codex mcp add knowledge \
  --env KNOWLEDGE_ROOT=/path/to/knowledge-vault \
  -- uv run --project /path/to/knowledge-server --locked knowledge-server
```

This adds the following entry to `~/.codex/config.toml`, which you can also
write by hand:

```toml
[mcp_servers.knowledge]
command = "uv"
args = ["run", "--project", "/path/to/knowledge-server", "--locked", "knowledge-server"]

[mcp_servers.knowledge.env]
KNOWLEDGE_ROOT = "/path/to/knowledge-vault"
```

`codex mcp list` shows the configured servers, but not whether the server
starts, so check the connection with a question as described below. To remove
the server: `codex mcp remove knowledge`.

## Check the connection

Ask the agent a question whose answer is in one of your notes. With the
sample notes in `tests/fixtures/vault/` as the root, ask: "Using my knowledge
vault, which CPU does my NAS use? Cite the note and line." A working setup
searches with `knowledge_search_passages`, checks the numbered lines and
answers "AMD Ryzen 5 2600X", citing `infrastructure/nas-configuration.md`,
line 7. If it does not, see [Troubleshooting](#troubleshooting).

## Troubleshooting

Check the launch command by running it from any directory, with stdin closed:

```sh
KNOWLEDGE_ROOT=/path/to/knowledge-vault \
  uv run --project /path/to/knowledge-server --locked knowledge-server \
  < /dev/null
echo $?
```

Expected result: no output, and exit status `0`. The server stops when stdin
closes. If the configuration is wrong, the server writes one line to stderr,
in the form `knowledge-server ERROR knowledge_server: <message>`, and exits
with status `1`:

| Message | Cause |
|---|---|
| `KNOWLEDGE_ROOT must name an absolute readable directory.` | The variable is not set, is empty, or is a relative path. |
| `KNOWLEDGE_ROOT must name an existing readable directory.` | The path does not exist, is not a directory, or cannot be read and entered. |
| `KNOWLEDGE_ROOT could not be opened.` | The directory passed the checks above but could not be opened. |
| `Configure separate absolute model and cache directories ...` | Only one of the [hybrid search](local-embeddings.md) directories is set, or one is relative or overlaps the other, the project or the vault. |
| `ripgrep (rg) was not found on PATH.` | `rg` is not installed or not on `PATH`. |

If the command works by hand but not in the host:

- If the host cannot find `uv`, use its absolute path as the command.
- If the server reports that `rg` is missing, add a `PATH` value that
  contains `rg` to the server's environment.

## How the tools behave

- **The live working tree.** The server reads the files in the local vault
  checkout as they are now, including uncommitted and untracked notes. An
  edit is visible in the next tool call without a restart. The server does
  not search Git history or keep note text between calls. The root is resolved once at
  startup, so restart the host, or the HTTP service, after moving the vault.
- **No note changes.** The server never changes a note. Over stdio it
  writes no files and runs no Git commands; over HTTP, web clients can save
  [write proposals](use-with-web-clients.md#set-up-write-proposals) as
  branches of the vault remote for you to review. You synchronize the local
  vault checkout with Git yourself. Results during a pull or checkout can
  mix old and new files; repeat the question afterwards.
- **Visible notes only.** All tools see regular files with a `.md` suffix
  (any letter case) in non-hidden directories. They exclude hidden names that
  start with `.`, such as `.git` and `.obsidian`, symlinks, special files, and
  other file types. Git ignore rules do not hide a note.
- **Questions.** With [hybrid search](local-embeddings.md) configured,
  `knowledge_search_passages` ranks Markdown sections by meaning and keywords
  and reports `method: "hybrid"`. If embeddings are not configured, are
  unavailable, or time out, it falls back to `method: "bm25"` and matches
  only keywords in the wording and language of the notes. Agents can send up
  to five phrasings or translations in one call, check numbered evidence and
  omitted context before answering, and retry later on incomplete coverage.
  On follow-up reads, agents pass `content_sha256` as `expected_sha256` and
  search again if `STALE_CONTENT` reports an edit.
- **Literal search.** `knowledge_search_literal` finds lines containing text
  exactly, ignoring letter case unless the caller asks otherwise. It does not
  split words, rank results, or find synonyms, so an agent tries several
  wordings. One call accepts up to five queries and returns the lines that
  contain any of them, with one result limit for all. Visually identical Unicode
  text in different forms, such as a precomposed and a combining accent,
  matches. Full-width and half-width forms, such as `＋` and `+`, do not match
  each other.
- **Numbered lines.** `knowledge_read` returns each line as its line number,
  a tab, and the text, such as `7\t- **CPU:** AMD Ryzen 5 2600X`. Agents cite
  these numbers. Literal matches carry their line number in a separate field.
- **Limits.** Notes larger than 1 MiB are listed but not read or searched. A
  literal search returns at most 50 matches (20 by default) in 10 seconds.
  Ranked search allows 30 seconds and 32 KiB of compact JSON. A read returns
  at most 200 lines and 32 KiB of line text, excluding number prefixes. The
  [contract](tool-contract.md#limits) lists every limit.
