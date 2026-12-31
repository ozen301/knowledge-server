# Deploy with Docker Compose

This guide installs and operates the HTTP service, which web clients use, on a
Linux host. For a new host, follow [Build a release](#build-a-release) and
then [First installation](#first-installation). For day-to-day checks, updates,
and rollback on a running host, skip to
[Routine operations](#routine-operations).

The [web client guide](use-with-web-clients.md) covers Cloudflare Access,
client setup, and proposal review. The
[HTTP contract](http-contract.md#compose-deployment) specifies the safeguards
that the deployment must keep.

## Build a release

Run `make check` for the reviewed commit on a development machine or
[in CI](../AGENTS.md#validation). Then build the image on the service host.
The host needs Docker, Git, and network access, but not Python or uv. Check
out that commit and run from the project root:

```sh
image="knowledge-server:$(git rev-parse --short HEAD)-$(date +%Y%m%d%H%M%S)"
git archive HEAD | docker build --pull -f deploy/Dockerfile \
  --label "org.opencontainers.image.revision=$(git rev-parse HEAD)" -t "$image" - &&
  deploy/check-image "$image" && echo "$image"
```

`git archive` sends only committed files to the build, so the image matches
the commit in its label. If the build and check succeed, the last line is the
value for `SERVER_IMAGE`. The build time in the tag keeps a rebuild from
replacing an earlier image. `--pull` fetches current base images. To pick up
base image updates, build the same commit again and
[update](#update-or-roll-back) to the new image. Building never changes the
running server.

`deploy/check-image` runs inside a disposable Compose project and isolated
network namespace, starting in synthetic mode and then recreating the server
with an invented checkout and an unreachable remote. It verifies native
imports without running inference, prints logs from the disposable server on
failure, and removes its container and test volume on exit.

## First installation

Use a Linux x86-64 host with AVX2 for hybrid search, systemd, Git, Docker
Engine with Compose, and journald. Use a trusted host because host networking
gives the process access to other loopback services. Add the public route last,
after the server passes its local checks.

Allow about 1.5 GiB of memory for the server. It peaked at 904 MiB in the
[staging trial](retrieval/evaluation.md#staging-on-the-target-host), and its
temporary Git repository uses more as the vault's history grows. Budget disk
space for the source clone and vault checkout, the model files, the current and
previous images, the Docker build cache, and two generations of the vector
cache.

Work in the **Compose directory** on the service host, such as
`/opt/services/knowledge-server`. It contains `compose.yaml` and the private
`.env`. Keep it separate from the source clone, which only supplies releases.
Checking out another commit then cannot change the running configuration. Keep
the project name stable. Only a trusted operator needs Docker access.

### Prepare the host

Clone this repository to an operator-owned directory outside the vault, check
out the reviewed commit, and [build its image](#build-a-release). Work as a
non-root Docker operator. On repeat installation, inspect accounts,
directories, and files before reuse. Skip creation steps for existing
resources. Never overwrite private settings or clone over an existing checkout.

1. In the clone's `deploy/` directory, create the service identity, empty bind
   sources, and Compose directory on a new host. Keep the configuration
   directory dedicated to this application.

   ```sh
   sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin knowledge-server
   sudo install -d -m 0750 -g knowledge-server /etc/knowledge-server /opt/knowledge-server-models
   sudo install -d -m 0700 -o knowledge-server -g knowledge-server /srv/knowledge-vault
   sudo install -m 0640 -g knowledge-server config.example.toml /etc/knowledge-server/config.toml
   sudoedit /etc/knowledge-server/config.toml
   sudo install -d -o "$(id -un)" -g "$(id -gn)" /opt/services/knowledge-server
   cp compose.yaml /opt/services/knowledge-server/
   ```

2. Keep `mode = "synthetic"`. Set `root = "/sample"` for the bundled fixtures.
   Supply the [Access settings](use-with-web-clients.md#prepare-cloudflare)
   and leave the remote unset. In the Compose directory, create a private
   `.env`. Replace `<image>` with the last line printed by the build.

   ```sh
   (
     umask 077
     set -C
     cat > .env <<EOF
   SERVER_IMAGE=<image>
   SERVER_UID=$(id -u knowledge-server)
   SERVER_GID=$(id -g knowledge-server)
   EOF
   )
   ```

3. [Check the release](#check-the-release) and run `docker compose up -d server`.
   Check the listener and gate. Sync is not installed yet. Stop the server with
   `docker compose stop server` before changing scope.

### Vault remote over HTTPS

Both the host sync job (`sync-vault`) and the container (when
[write proposals](use-with-web-clients.md#set-up-write-proposals) are enabled)
reach the Git service over HTTPS and read the same credential file. Use a
read-only token for synchronization alone, or grant repository write access
when enabling proposals. Both the host and container must trust the Git
service's certificate.

1. Create an access token for the server. In Forgejo, open **Settings ->
   Applications** and generate a token. Under repository access, choose
   **Specific repositories** and select the vault remote; otherwise the token
   can reach other repositories on your account. Grant only the permissions
   needed above.
2. Store your user name on the Git service and the token in a file that only
   the service account can read:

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
   command line, where shell history can keep it.
3. Check that the service account can reach the vault remote with the file and
   the Git settings that the server uses:

   ```sh
   sudo -u knowledge-server env GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 \
     git -C / -c http.followRedirects=false \
     -c 'credential.https://<git-host>/<path-to-vault.git>.helper=!f() { test "$1" = get && cat /etc/knowledge-server/vault-remote-credentials; }; f' \
     ls-remote 'https://<git-host>/<path-to-vault.git>' main
   ```

   Use the same URL in both places. Expect one line with a commit ID and
   `refs/heads/main`. An error means that the file, the token, or the URL is
   wrong; a redirect, for example after a repository rename, also fails, so use
   the URL that the redirect names. This host check verifies read access only;
   the test note in [Connect ChatGPT](use-with-web-clients.md#connect-chatgpt)
   (run against a disposable remote during staging) verifies push access from
   the container.

### Connect the checkout

Use the same canonical HTTPS URL without credentials for the clone, credential
helper, and `vault_remote`.

```sh
remote='https://git.example.org/owner/vault.git'
helper='!f() { test "$1" = get && cat /etc/knowledge-server/vault-remote-credentials; }; f'
sudo -u knowledge-server env GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null \
  git -C / clone --single-branch --branch main --no-tags \
  -c http.followRedirects=false -c "credential.$remote.helper=$helper" \
  "$remote" /srv/knowledge-vault
```

Keep the full history of `main`. The application fetches proposal branches
independently. Run Git in this checkout only as the service account. A `.git`
directory owned by another user can make a later pull fail.

In the clone's `deploy/` directory, install the script and both units together.
Use only one sync job per checkout.

```sh
sudo install -D -m 0755 sync-vault /usr/local/libexec/knowledge-server/sync-vault
sudo install -m 0644 knowledge-vault-sync.service knowledge-vault-sync.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start knowledge-vault-sync.service
```

Verify the pull and timestamp before running
`sudo systemctl enable --now knowledge-vault-sync.timer`. The
[sync job](http-contract.md#compose-deployment) waits 30 seconds after each
run. A slow pull can delay visibility. The next search sees pulled files even
before the next embedding refresh.

### Enable the authorized root

Edit the [private launch file](http-contract.md#launch-configuration) to
select `vault` mode and set `root` to `/srv/knowledge-vault` or the
authorized subtree. For hybrid search,
[verify](local-embeddings.md#check-the-model) and
[install](local-embeddings.md#prepare-the-http-service) the Granite model
files, then set `model_dir` to `/opt/knowledge-server-models` and
`cache_dir` to `/cache/vectors` (without them, ranked search uses BM25
keywords). Set `vault_remote` when enabling proposals, then
[recreate and verify the server](#change-settings).

The container sees the entire checkout read-only, while the configured root
limits tool access. When `vault_remote` is set, startup initializes or reuses
`/tmp/state/vault.git` and imports the checkout's Git `HEAD` and history.
Pushed proposals live on the remote, and the vault owner
[reviews them in a local clone](use-with-web-clients.md#review-proposals). The
named cache volume survives container replacement. A cold cache can give
keyword-only results until background refresh finishes.

If startup fails with `vault-remote`, check whether the vault's history still
fits in the 128 MiB temporary filesystem. If the host has memory to spare,
raise the `/tmp` size in the Compose file and recreate the server. The
[HTTP contract](http-contract.md#compose-deployment) keeps this repository in
temporary storage.

#### Replace a staging checkout

`synthetic` mode already validates the container and gate without real notes.
If you also staged `vault` mode against a disposable checkout and remote first,
replace it before bringing real notes onto the host (without adding a public
route yet):

1. Stop all manual refreshes, run
   `sudo systemctl disable --now knowledge-vault-sync.timer`, wait for any
   active `knowledge-vault-sync.service` run to finish, and run
   `docker compose stop server`. Verify the Compose project owns only its
   disposable staging cache before running `docker compose down -v`.
2. Confirm the checkout holds only invented data, move it outside all
   mounts, recreate the empty checkout directory with the service owner and
   mode from [Prepare the host](#prepare-the-host), and remove
   `/var/lib/knowledge-vault-sync/last-success`.
3. Replace the disposable credentials with the scoped production credentials
   and revoke the test token. Repeat [Connect the checkout](#connect-the-checkout)
   with the real URL, run `knowledge-vault-sync.service` once, and check the
   timestamp, branch, and revision before re-enabling the timer.
4. Configure the authorized root, replace or remove the staging
   `vault_remote`, verify the cache paths before starting the server, and
   [check the service](#check-the-service) (including sync) before adding
   the public route.

### Connect the tunnel

Use the `cloudflared` instance that already serves the host. If there is none,
[install one](https://developers.cloudflare.com/tunnel/setup/) outside this
Compose project. A connector in a container needs host networking to reach the
server on `127.0.0.1`. Keep its token outside all application mounts. Do not
restart or reconfigure a shared connector for this change, because the
dashboard sends it the new route.

After the local checks pass,
[add the route](use-with-web-clients.md#configure-the-tunnel-route) in the
Cloudflare dashboard. Cloudflare rejects a tunnel hostname whose
[DNS record already exists](https://developers.cloudflare.com/cloudflare-one/troubleshooting/tunnel/),
so record and remove any earlier route for the hostname first.

## Routine operations

Run these commands from the Compose directory (for example,
`/opt/services/knowledge-server`).

### Check the service

```sh
docker compose ps
docker inspect --format '{{.Config.Image}} {{.Image}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$(docker compose ps -q server)"
sudo ss -ltnp 'sport = :8000'
curl -si http://127.0.0.1:8000/mcp
systemctl status knowledge-vault-sync.timer knowledge-vault-sync.service
sudo stat -c %y /var/lib/knowledge-vault-sync/last-success
journalctl -t knowledge-server --since '1 hour ago' --no-pager
```

- Compare the running image reference, image ID, and revision label with the
  selected release, and confirm a single listener on `127.0.0.1` (adjusting
  the port if needed). An unsigned probe to `/mcp` should return `401` with
  `Cache-Control: no-store`, confirming that the
  [request gate](http-contract.md#listener-and-request-gate) is up; retry if
  the container is still starting. Check recent `status=503` log lines as
  well, since in-flight authorized requests can fill all 32 slots while an
  unsigned probe still receives `401`.
- Confirm that `knowledge-vault-sync.timer` is active (the one-shot service
  is normally inactive between runs) and check both its last exit status and
  the `last-success` timestamp. Sync runs roughly every 30 seconds, so treat
  a missing timestamp or one older than two minutes as stale. On a stale or
  failed sync, pause new proposals, follow the
  [Git checks](use-with-web-clients.md#synchronization), and start
  `knowledge-vault-sync.service` after resolving the cause. Never reset
  local work automatically.
- If an unprivileged health monitor runs on the host, limit it to checks its
  existing permissions allow (such as the loopback `401` probe or the
  `last-success` timestamp) rather than granting it Docker access or
  unrestricted journal access, or triggering pulls or cache refreshes.

### Check the release

Run these checks on first install and after editing `.env` or Compose. Stop if
any command fails. Shell variables can override `.env`.

```sh
docker compose config --images
docker image inspect --format '{{.Id}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$(docker compose config --images)"
docker compose config | grep -Fx "    user: $(id -u knowledge-server):$(id -g knowledge-server)"
```

The first command must print the image from the [build](#build-a-release), and
the second must print the full commit you reviewed. Confirm both IDs in the
last line are nonzero and match the vault checkout's owner.

### Change settings

After editing `/etc/knowledge-server/config.toml`, finish any writes, run
`docker compose up -d --no-deps --force-recreate server`, and
[check the service](#check-the-service). Compose cannot detect changes inside a
bind mount. For scope changes, [remove the old cache](#repair-the-cache) before
starting the server.

For Git token rotation, replace the `password=` line with `sudoedit` in
`/etc/knowledge-server/vault-remote-credentials`. Verify access and revoke the
old token. Sync and proposals read the file on each operation.

### Update or roll back

1. In the Compose directory, record the running release's commit for rollback:

   ```sh
   docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$(docker compose ps -q server)"
   ```

   Stop if this prints no commit or one missing from the source clone. Save
   `compose.yaml`, `.env`, and any settings you will change privately.
2. In the clone, stop if `git status --short` shows unexplained local edits.
   Check out the reviewed commit and [build its image](#build-a-release).
   Review `git diff <recorded-commit> HEAD -- deploy/` for required
   configuration or host unit updates. If the build fails or the settings are
   incompatible, stop. The running server is unaffected.
3. Copy the clone's `deploy/compose.yaml` to the Compose directory and set
   `SERVER_IMAGE` in `.env` to the new image.
   [Check the release](#check-the-release), bind paths, permissions, and free
   disk space before interrupting service. If a check fails, restore the saved
   files and stop.
4. Finish in-flight proposals. Allow a brief interruption and run
   `docker compose up -d --no-deps --force-recreate server`. Repeat the service
   checks and confirm a signed-in read before marking the release successful.
   After a lost write reply,
   [check the remote](tool-contract.md#recover-after-an-uncertain-push) before
   retrying.
5. If step 4 fails, restore the saved files. If the previous image was deleted,
   check out the recorded commit in the clone,
   [build it again](#build-a-release), and set `SERVER_IMAGE` to the new image.
   [Check the release](#check-the-release), then run
   `docker compose up -d --no-deps --force-recreate server` and repeat the
   service checks. Leave the vault checkout, sync, connector, and proposal
   branches alone.

Keep the previous image until the new one has proved itself. Then list the
images with `docker image ls knowledge-server` and remove old tags with
`docker image rm`.

### Repair the cache

Stop the server before loading a second model on a small host. Match the paths
to the authorized configuration, including any subtree. If pulls interrupt
refresh, stop the timer and wait for sync to finish. Restart the timer and
verify freshness before resuming proposals.

```sh
docker compose stop server
docker compose run --rm --no-deps -e KNOWLEDGE_ROOT=/srv/knowledge-vault \
  -e KNOWLEDGE_MODEL_DIR=/opt/knowledge-server-models \
  -e KNOWLEDGE_CACHE_DIR=/cache/vectors server knowledge-server-refresh
docker compose up -d server
```

Before narrowing scope, stop the server and all manual refreshes. Remove the
previous cache and staging files before changing the root. For the supplied
single-volume project only, `docker compose down -v` deletes the entire cache
volume. Verify the project and its volumes before using it. Never reuse a
staging cache for production.

### Emergency stop

Run `docker compose down` in the Compose directory. This closes the listener,
and the server stays down after a reboot. Leave `cloudflared` running if it
serves other services. Verify that the listener is gone and that a signed-in
call fails. An unsigned request still gets 401, because Cloudflare answers it
before it reaches the server. Keep the named cache volume. To resume, run
`docker compose up -d server` and verify the local gate and sync.
