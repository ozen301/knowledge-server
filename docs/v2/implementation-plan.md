# Knowledge Server v2 implementation plan

The [roadmap](../roadmap.md#active-tasks) tracks the current task in
the [v2 design](design.md). Keep development separate from the checkouts
that [local clients](../use-with-local-hosts.md) launch for everyday use.

## Implementation order

Follow the [repository workflow](../../AGENTS.md#workflow). Split large
tasks into reviewable changes. Specify behavior in the relevant contract,
show the expected failure, implement, then run `make check` and update
affected guides. Keep the core independent of MCP. Each step must leave
literal lookup usable.

Use the [saved questions](evaluation.md#everyday-questions) and the
[BM25 fallback](../tool-contract.md#knowledge_search_passages) to
evaluate hybrid retrieval. Preserve [source verification](../architecture.md#ranked-search)
and keep the synthetic manifest synchronized with the sample notes.

- **B10. Verify the handoff.** Deployment requires a separate owner decision.
  [Prepare the real checkout](#prepare-the-real-checkout), then
  [switch](#switch-and-roll-back) and roll back if checks fail. Retire the
  old installation only after the observation period and owner sign-off.

## Operations and migration

Keep the development NAS serving clients while preparing a separate
installation on the services NAS. Move the HTTP service and its public
route together. Keep the public hostname, Access application,
authorized vault scope and Git remote unchanged. Local stdio clients
have their own installations and need separate upgrade and rollback
checks.

### Check the target first

The [documented setup](maintenance.md#first-installation)
uses Compose on Linux, systemd, a loopback listener and a dedicated checkout.
[Staging](evaluation.md#staging-on-the-target-host) showed enough spare CPU
and memory beside the existing services.

1. Record the working revision, locked environment, units and overrides,
   private configuration, sync schedule, tunnel route and client settings
   privately. Include tool allowlists and connector instructions. Identify
   the last working revision for each client. Check which clients use
   HTTP and which launch stdio.
2. Allow about 1.5 GiB for the candidate. It peaked at 904 MiB in staging,
   and the temporary Git repository grows with the vault's history. Budget
   disk space for the source and vault checkouts, model files, the current
   and previous images, the Docker build cache and two vector cache
   generations.
3. Record every setting of the MCP hostname's route in the old host's tunnel.
   The target's existing connector [takes over the route](maintenance.md#connect-the-tunnel)
   at handoff. Keep the old tunnel's token off the target:
   [Cloudflare replicas](https://developers.cloudflare.com/tunnel/configuration/)
   of one tunnel can all receive live traffic.

### Run and diagnose the candidate

For each local stdio installation, build the cache before first use
and rerun refresh after syncing or making substantial edits. Keep this
a separate local command. Small changes can use inline inference until
refresh. Each stdio process loads its own model. Check memory with the
usual clients open and run refresh when idle. Separate processes do
not share an inference slot.

Use one HTTP process and one model session with two CPU threads
and one inference at a time. Test two simultaneous ranked requests
first. Keep the [HTTP gate](../http-contract.md#listener-and-request-gate)
unchanged. Its 32 slots are shared by all tools. Bound ranked work
separately and keep it off the event loop.

- The [background refresh](../http-contract.md#background-cache-refresh)
  runs at startup and 15 minutes after each completion. It yields between
  passages to waiting queries. Keep pulls on their own schedule under
  owner control. A refresh can run late without hiding a new note.
- Use the [shared inference budget](design.md#one-ranked-request).
  Test an active refresh, several missing passages and a second caller.
  Verify that completed queries resume refresh, cancelled requests leave
  no queued work and late results cannot change an answer. Keep literal
  lookup and reads independent.
- Keep [HTTP logging](../http-contract.md#logging) unchanged. Use existing
  request latency, status and event categories for transport problems.
  A 200 can carry a tool error. For retrieval issues, run an on-demand
  local check on fixed invented questions and inspect elapsed time,
  method, number of hits, response bytes and coverage. Check cache
  readiness with the [refresh command](../local-embeddings.md#prepare-the-http-service).
  It compares current input keys with the active generation and repairs
  missing or invalid entries. Report only counts. No stored query
  history, per-note diagnostics or monitoring service. Check native
  runtime output as well as Python logs. Capture stderr from a fresh
  process through startup, first inference and shutdown. Reject any
  line outside the allowlist, including native device warnings.

| Symptom | Recovery |
|---|---|
| Sync failed or freshness unknown | Pause new proposals. Follow the [synchronization checks](../use-with-web-clients.md#synchronization) before resuming. |
| Model missing or incompatible | Serve lexical results. Restore the pinned files locally and verify the fingerprint before reuse. Check that runtime diagnostics stay within the log policy. |
| Cache lost, corrupt or refresh interrupted | [Rebuild and verify the cache](../local-embeddings.md#troubleshoot-the-fallback) using the authorized root. Leave proposal state untouched. |
| Resource pressure | Defer manual refresh and limit simultaneous requests from clients. Compare neighboring service latency and memory pressure with baseline. Use BM25 while investigating. Resolve sustained pressure before cutover. |

### Prepare the real checkout

[Staging](evaluation.md#staging-on-the-target-host) passed with invented
notes and a disposable remote. The owner chose to skip the trials of a host
reboot, credential rotation, repeated setup and the real vault. The real
vault therefore first reaches the candidate here, while the old host still
serves every client.

1. [Provision a fresh checkout](maintenance.md#replace-the-staging-checkout)
   of the same authorized scope, with independent sync and a new private
   proposal repository. Preserve the
   [container safeguards](../http-contract.md#compose-deployment). Keep model
   files read-only and the private vector cache separate from `vault.git`.
2. Verify the scope and checkout revision. Measure the cold import time, tmpfs
   usage, first refresh and peak memory. If the 128 MiB temporary filesystem
   fills and the host has memory to spare, raise its size in the Compose file
   and repeat the checks. If the import approaches its 30-second deadline or
   memory pressure is excessive, stop the migration. The contract keeps the
   proposal repository in temporary storage, so moving it to a persistent
   volume needs an owner decision and a contract change first.
3. Compare proposal listings and existing branch reads with the old
   installation. Keep requests behind the gate. If authenticated checks
   require the live route, run them immediately after switching before
   resuming writes. Use no production test writes. Verify that both
   installations remain current until the switch.

### Switch and roll back

Plan a short interruption of the MCP hostname. Pause proposal work,
finish in-flight writes and record outstanding branches privately. Confirm
both checkouts are current. Remove the route from the old tunnel, then
[add it to the target's tunnel](maintenance.md#connect-the-tunnel). Keep the
old server, its sync and its tunnel ready. Confirm that the public route
reaches only the candidate and that the target's other services still answer.

Check the public unauthenticated challenge and owner sign-in. Refresh
tool definitions, instructions and allowlists in each active client.
Check the expected tool set, a numbered read, literal search, ranked
coverage with `method: "hybrid"` and pending proposals. Resume proposal work
only after successful checks.

During handoff, check ChatGPT, Claude.ai and Gemini with the owner.
Confirm that clients accept the proposal descriptions and expose the
expected tools. Keep evaluations on invented notes. The
[local host comparison](evaluation.md#local-host-comparison) did not cover
Hermes. Include a smaller local model through Hermes when available.
Run [host comparisons](../sample-notes.md#check-a-retrieval-change) only
on request.

**Roll back** on wrong access or scope, lost proposal visibility, stale
evidence, failed sync, persistent client breakage or unacceptable impact
on other services. For an access failure, stop exposure first and verify
the old route is safe before reopening it. Pause writes, remove the new
route, confirm the old checkout and service are healthy, then restore the
recorded route in the old tunnel and the client settings. Refresh tools
and repeat the checks with the old contract. Account for every pending
branch, including revisions made after cutover. Never roll back the
vault remote or copy the new cache onto the old server.

**Observe seven consecutive days of normal use.**
Require a successful restart, scheduled sync of an actual change,
search during refresh, working active clients and verified proposal
continuity. Extend the window for missing checks or unresolved incidents.
After owner sign-off, retire the old units, connector and sync job.
Remove obsolete private state and revoke only credentials no longer
needed by the new installation. Preserve the remote and pending branches.
Replace the old HTTP unit instructions with the verified Compose guide,
including log inspection and manual cache refresh.
