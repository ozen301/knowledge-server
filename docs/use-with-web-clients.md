# Use with web clients

Use the [Compose guide](v2/maintenance.md) to install and operate the HTTP
service. This guide covers Cloudflare Access, client connections and
proposal review. The [HTTP contract](http-contract.md) defines the server
checks. The [tool guide](use-with-local-hosts.md#how-the-tools-behave)
applies to web clients too.

```mermaid
flowchart TD
    Client["ChatGPT, Claude.ai or Gemini"] --> Access["Cloudflare Access"]
    Access -->|Owner sign-in with Managed OAuth| Tunnel["Cloudflare Tunnel"]
    Tunnel --> Connector
    subgraph VM["Linux host"]
        Connector["cloudflared"] -->|127.0.0.1:8000| Server["knowledge-server-http"]
        Server -->|Read notes| Vault["Dedicated checkout · /srv/knowledge-vault"]
    end
```

## Set up

### Prepare Cloudflare

Set up the edge as the [edge
configuration](design-decisions.md#edge-configuration) requires: a
self-hosted Access application with Managed OAuth for the MCP hostname only,
an allow policy for the vault owner's identity only, and a dashboard-managed
tunnel. Use a domain whose DNS Cloudflare manages, in the account that holds
the Zero Trust organization. In the Managed OAuth
settings:

- Add the redirect entries for the clients you use. Keep wildcards scoped
  to the listed paths and avoid allowlisting a whole site.
  - **ChatGPT** uses `https://chatgpt.com/connector/oauth/*`.
  - **Claude.ai** uses `https://claude.ai/api/mcp/auth_callback`.
  - **Gemini** needs more than the single URI from **Copy redirect URI** in
    its custom-app dialog. Add all six patterns listed in [Google's OAuth 2.1
    guide](https://developers.google.com/connected-apps/mcp/oauth).

    ```text
    https://oauth-redirect.googleusercontent.com/r/*
    https://oauth-redirect.googleusercontent.com/a/*
    https://oauth-redirect-sandbox.googleusercontent.com/r/*
    https://oauth-redirect-sandbox.googleusercontent.com/a/*
    https://oauth-redirect-test.googleusercontent.com/r/*
    https://oauth-redirect-test.googleusercontent.com/a/*
    ```
- Keep **Allow localhost clients** and **Allow loopback clients** disabled.
  They govern OAuth callbacks, not the server's loopback listener.
- Keep the default access token lifetime of 15 minutes.

Record these values for the server configuration:

| Value | Source |
|---|---|
| Team domain, `<team>.cloudflareaccess.com` | The Zero Trust organization |
| Application AUD tag | The Access application |
| MCP hostname | The hostname that the Access application covers |
| Owner subject | The vault owner's `sub` claim, established privately as [owner identity](http-contract.md#owner-identity) requires |

Do not paste assertions, claims, or credentials into a chat. Add the tunnel's
published route only after the server runs with the owner subject.

### Set up write proposals

The checkout uses HTTPS for synchronization even when proposals are off.
Use a read-only token for sync alone. To allow proposals, grant repository
write access and set `vault_remote` to the exact HTTPS clone URL without
credentials. To disable proposals, remove that setting and restrict the
token to reads. After changing settings, [recreate the server](v2/maintenance.md#change-settings)
and [check client tool access](#check-client-tool-access).

Before moving the remote, transfer outstanding `proposal/*` branches and
verify them. Update the checkout's origin, URL-specific credential helper,
credential file and server configuration together while sync and the
server are stopped.

#### Vault remote over HTTPS

Both the host and container must reach the Git service over HTTPS and
trust its certificate. Test proposal access from the container with a
disposable repository during staging.

1. Create an access token for the server. In Forgejo, open **Settings ->
   Applications** and generate a token. Under repository access, choose
   **Specific repositories** and select the vault remote; otherwise the
   token can reach other repositories on your account. Grant only the
   permissions described above.
2. Store your user name on the Git service and the token in a file that
   only the service account can read:

   ```sh
   # First installation only. For rotation, edit the existing file.
   sudo install -m 600 -o knowledge-server -g knowledge-server /dev/null \
     /etc/knowledge-server/vault-remote-credentials
   sudoedit /etc/knowledge-server/vault-remote-credentials
   ```

   Enter two lines, in Git's credential format:

   ```text
   username=<git-user>
   password=<token>
   ```

   `sudoedit` keeps the file's owner and mode. Do not give the token on a
   command line, where the shell history can keep it.
3. Check that the service account can reach the vault remote with the file
   and the Git settings that the server uses:

   ```sh
   sudo -u knowledge-server env GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 \
     git -C / -c http.followRedirects=false \
     -c 'credential.https://<git-host>/<path-to-vault.git>.helper=!f() { test "$1" = get && cat /etc/knowledge-server/vault-remote-credentials; }; f' \
     ls-remote 'https://<git-host>/<path-to-vault.git>' main
   ```

   Use the same URL in both places. Expect one line with a commit ID and
   `refs/heads/main`. An error means that the file, the token, or the URL is
   wrong; a redirect, for example after a repository rename, also fails, so
   use the URL that the redirect names. The check shows only that the server
   can read the vault remote; the test note in [Connect
   ChatGPT](#connect-chatgpt) shows that it can push.

### Configure the tunnel route

Add the route to the tunnel whose [connector runs on the server's
host](v2/maintenance.md#connect-the-tunnel). When moving from another host,
wait until handoff.

1. In the tunnel's published route for the MCP hostname, set the service to
   `http://127.0.0.1:8000`. Under **Additional application settings -> HTTP
   Settings**, set **HTTP Host Header** to the configured `public_host`.
   Cloudflare does not document which Host cloudflared sends when this
   setting is empty, and the server rejects any other Host. Use `127.0.0.1`,
   not `localhost`, which can resolve to IPv6 `::1`, where the server does
   not listen.
   Confirm that no Cache Rule or Page Rule covers the MCP hostname.
2. Check that cloudflared received the route. For a connector in a container:

   ```sh
   docker logs <cloudflared-container> 2>&1 | grep 'Updated to new configuration' | tail -1
   ```

   Expected result: the route entry contains
   `"service":"http://127.0.0.1:8000"` and `"httpHostHeader"` with the value
   of `public_host`. Then check the public endpoint:

   ```sh
   curl -si 'https://<mcp-hostname>/mcp'
   ```

   Expected result: status 401 from Cloudflare with a `www-authenticate`
   header that names the protected-resource metadata. Cloudflare sends this
   even when the server is down, so confirm the route with a signed-in call
   from a client.

### Check client tool access

Refresh the client's tool list after a server update or after enabling or
disabling write proposals. If the client uses an allowlist, include the
[four read tools](use-with-local-hosts.md#requirements).
With [write proposals](#set-up-write-proposals) enabled, add
`knowledge_list_proposals` to inspect branches and `knowledge_propose_note`
and `knowledge_propose_edit` to propose changes. Otherwise omit the proposal
instructions and write test below.

### Connect ChatGPT

1. In ChatGPT's developer mode, create a connector with OAuth
   authentication and the MCP server URL `https://<mcp-hostname>/mcp`. The
   URL must end in `/mcp`: it is the only path that serves MCP and the
   resource that the protected-resource metadata advertises. After
   authorization, the server answers every other path, including `/`, with
   404. ChatGPT registers itself with dynamic client registration.

   ChatGPT uses the connector's description to decide when to call the
   tools. Adapt this example to your notes.

   ```text
   Use my personal Markdown notes when I ask about them or about something I may have written down.

   Use knowledge_search_passages for questions. Try specific keywords and translations together. Check the numbered evidence. Use knowledge_search_literal for exact text. Pass content_sha256 as expected_sha256 to knowledge_read to verify the version.

   Use knowledge_propose_note when I ask you to save a new note. Propose an edit only when I ask for one and agree to the change. Before either action, check for AGENTS.md at the vault root and follow its note conventions if present. I review and merge proposals before they change my notes.

   Search and knowledge_list show the checkout. Use knowledge_list_proposals to find pending changes. Pass the branch as proposal to knowledge_read and reuse it for revisions. For knowledge_propose_edit, pass the selected version's content_sha256 as base_sha256.

   After GIT_FAILED or a lost reply, list proposals and read the note on the revised branch or each branch matching the topic and path. Rule out a duplicate before retrying.
   ```

2. Sign in as the vault owner when Cloudflare asks.
3. Ask a question that a known note answers and request a citation.
   Verify the answer, note and line numbers. Look for `status=200` in
   `journalctl -t knowledge-server`.
4. With proposals enabled on a disposable remote only, ask ChatGPT to
   save a short test note. Expect a new proposal branch. Accept or
   reject the test note as [Review proposals](#review-proposals) describes.

### Connect Claude.ai

1. In Claude.ai, open Customize -> Connectors and select Add custom
   connector.
2. Enter the MCP server URL `https://<mcp-hostname>/mcp`, and choose OAuth
   sign-in with Register automatically (dynamic client registration).
3. Select Connect and sign in as the vault owner when Cloudflare asks.
4. Check the connection as in step 3 of [Connect ChatGPT](#connect-chatgpt),
   with the connector turned on in the chat's + -> Connectors menu.

Claude.ai chooses when to call the tools from their names and descriptions.
To make it search the notes, mention them in the question or in your
Claude.ai instructions.

### Connect a Gemini custom app

1. In the Gemini web app, open Settings -> Connected Apps and add a custom app.
2. Enter the MCP server URL, for example `https://mcp.example.com/mcp`.
   Gemini uses dynamic client registration and requires no client secret.
3. Connect the app and sign in as the vault owner when Cloudflare asks.
4. Ask Gemini a question that a known note answers and ask for a citation.
   Expect the answer to cite the note and its lines, and the server log
   to show requests with `status=200`.

## Review and troubleshoot

### Synchronization

The next tool call sees pulled files even if the vector cache has not
caught up. Check the [timer and last successful pull](v2/maintenance.md#check-the-service).
If freshness is in doubt, pause new proposals. Each new branch
starts at the checkout's commit.

The sync job discards Git's output, so the manual fetch below also shows why
a pull fails. Check the working tree and compare the local and upstream
commits privately. Run `sudo systemctl stop knowledge-vault-sync.timer` and wait
for any running sync to finish. Fetch updates remote tracking references.
If it fails, check connectivity, credentials and the last successful pull before
trusting the comparison.

```sh
sudo -u knowledge-server git -C /srv/knowledge-vault fetch --prune
sudo -u knowledge-server git -C /srv/knowledge-vault status --short --branch --ignored
sudo -u knowledge-server git -C /srv/knowledge-vault rev-list --left-right --count 'HEAD...@{upstream}'
```

The first count is local-only commits and the second is upstream-only
commits. Preserve any local work, including untracked files. Files that Git
ignores, marked `!!`, also stop the sync job, because a pull can overwrite
them. Move them out of the checkout. If the first count is nonzero, have the
owner reconcile the histories before resuming sync. For a clean checkout
with only upstream changes, run
`sudo systemctl start knowledge-vault-sync.service`. Repeat the comparison.
Expect two zeros and a clean working tree before running
`sudo systemctl start knowledge-vault-sync.timer` and resuming proposals.

### Review proposals

Only the vault owner merges proposals. Use a clean local clone that
fetches `proposal/*` branches from `origin`. A squash merge lets you edit
the notes and their metadata before recording one commit on `main` with
your own message. Keep the server's checkout for synchronization only.

1. **Select the revision.** Start at the root of the clone. Stop if you
   have uncommitted work, local-only commits on `main` or a failed pull.

   ```sh
   git switch main
   git pull --ff-only --prune
   git status --short --branch
   git branch -r --list 'origin/proposal/*'
   ```

   Replace the example with the branch returned by the agent or
   `knowledge_list_proposals`. Record its tip and keep both values in the
   same shell through cleanup. Stop if the lookup fails.

   ```sh
   branch=proposal/sleep-notes-cleanup-3f9a
   reviewed=$(git rev-parse --verify "origin/$branch^{commit}")
   ```

   To see the agent's summary of each change in a proposal, run
   `git log "main..$reviewed"`. Each proposal commit message starts with
   `Unreviewed proposal:` followed by that summary.

   Compare both sides since their common ancestor. The first command
   lists the proposed files. The second shows what changed on `main`
   for an affected path. Substitute the note path and repeat for other
   relevant notes.

   ```sh
   git diff --name-only "main...$reviewed"
   git diff "$reviewed...main" -- 'Notes/Example.md'
   ```

2. **Review and edit.** Stage the combined changes from the recorded
   revision. Git leaves the commit to you.

   ```sh
   git merge --squash "$reviewed"
   git status --short
   ```

   Resolve any conflicts. Read the combined notes and related instructions
   even after a clean squash. Check reasons, exceptions, references and
   warnings where readers start. Edit the text or frontmatter in your
   usual editor. Stage each file you changed or resolved, then review
   the full staged diff.

   ```sh
   git add -- 'Notes/Example.md'
   git diff --cached
   ```

   To reject the proposal before committing, save any edits you want to
   keep. Restore only the affected paths, then skip to branch cleanup.
   For example, `git restore --source=HEAD --staged --worktree -- 'Notes/Example.md'`
   discards staged and unstaged changes to that file, including a proposed
   new file. A squash does not set up a merge for `git merge --abort`.

3. **Publish one commit.** Run `git commit` and replace Git's suggested
   message in the editor. Check the finished commit before pushing.

   ```sh
   git commit
   git show HEAD
   git push origin main
   ```

   If `main` advanced, fetch and rebase the single local commit with
   `git pull --rebase origin main`. Resolve any conflicts, review the
   combined notes again and retry the push. The next synchronization
   brings the reviewed notes to the server.

#### Remove the reviewed branch

After confirming the commit reached `main` or deciding to reject the
proposal, delete only the revision you reviewed. A squash leaves the
original proposal commits outside the history of `main`. Until deletion,
[`knowledge_list_proposals`](tool-contract.md#knowledge_list_proposals)
can still show all the proposed paths. Reuse `branch` and `reviewed`
from step 1.

```sh
case "${branch:?}" in
  proposal/?*)
    ref="refs/heads/$branch"
    git push --force-with-lease="$ref:${reviewed:?}" origin ":$ref"
    ;;
  *) echo "Expected a proposal branch" >&2 ;;
esac
```

The explicit lease tells Git to refuse deletion if the remote branch
has moved. If it has, fetch and inspect the later revisions with
`git diff "$reviewed" "origin/$branch"`. Check them against the edited
notes on `main` before deciding what remains to apply. Avoid repeating
the whole squash or substituting a new commit ID just to retry deletion.

The deleted branch disappears from the proposal list. Its text can
remain in Git history, backups and clones that fetched it.

### Troubleshooting

After a proposal write fails or loses its reply, follow the
[uncertain push checks](tool-contract.md#recover-after-an-uncertain-push)
before repeating the write. A repair to the service does not undo a push.

| Symptom | Check |
|---|---|
| `startup category=...` | Check the [log category](http-contract.md#logging). For `writable-root`, verify the read-only checkout mount. For `configuration`, check the [launch settings](http-contract.md#launch-configuration). For `vault-remote`, check the checkout's Git history, permissions and free space on the container's temporary filesystem. |
| A proposal tool returns `GIT_FAILED` | Check [HTTPS access](#vault-remote-over-https), token write permission and free space on tmpfs. If the temporary repository is damaged, [recreate the server](v2/maintenance.md#change-settings) and compare proposal listings with the remote. |
| Ranked search returns `bm25` unexpectedly | Check the [model and cache](local-embeddings.md#troubleshoot-the-fallback). A 200 response can also carry a tool error. Inspect the result privately. |
| 401 with `event category=key-fetch-failed` | The container cannot reach `https://<team>.cloudflareaccess.com`. After a failure, the server waits 30 seconds before it fetches again. |
| 401 with only `event category=assertion-rejected` | `team_domain`, `audience`, or `owner_subject` does not match the Access application, or another identity sent the request. |
| 421 | **HTTP Host Header** in the tunnel route is not `public_host`. |
| 403 | The request sent an `Origin` header that `allowed_origins` does not list. |
| Every client suddenly gets 503 | The shared [request gate](http-contract.md#listener-and-request-gate) already has 32 authorized requests in progress and refuses more. On the server, check established connections with `ss -tn state established '( sport = :8000 )'` and recent rejections with `journalctl -t knowledge-server --since "1 hour ago" \| grep status=503`. If requests stay stuck, run `docker compose restart server` to free the places. |
| Cloudflare cannot reach the origin | The server is stopped, or the route uses `localhost`, which can resolve to IPv6 `::1`; use `127.0.0.1`. |
| A client cannot connect | Check the redirect allowlist in [Prepare Cloudflare](#prepare-cloudflare) and Cloudflare's [security events](design-decisions.md#edge-configuration). |
| `event category=tool-failed` | Reproduce a read locally over stdio. Its log names the exception type and location. |

Check `docker compose ps` and `journalctl -t knowledge-server` for further
diagnostics. Keep logs private.

**Check without real notes.** Use the isolated [synthetic installation](v2/maintenance.md#prepare-the-host)
with the bundled sample notes. Ask the client "Which CPU does my NAS use?
Cite the note and line." Expect "AMD Ryzen 5 2600X", citing
`infrastructure/nas-configuration.md`, line 7.
