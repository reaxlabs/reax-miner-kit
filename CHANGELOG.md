# Changelog

## 0.2.8 — 2026-12-16

- Run Mammoth and Blink from one opt-in Compose file with separate hotkeys and ports, using the
  pinned runtime images and manifests from the standalone Kit setups.
- Read `REAX_MODELS` from `miner.env` in the legacy Compose example. Report the model and a working
  setup path when the example has no sidecar for it.

## 0.2.7 — 2026-12-09

- Increase the TEE attestation listener backlog to 128 to absorb short bursts.
  The existing per-source and global admission limits still apply.

## 0.2.6 — 2026-12-09

- Apply the existing 90% RAM tolerance to global requirements in both `doctor` and model hardware checks.
  A nominal 32 GB host reporting 30.2 GiB now passes; 28.0 GiB still fails. Messages continue to show the
  nominal requirement, per-pool/model RAM overrides keep their tolerance, and CPU core requirements stay exact.

## 0.2.4 — 2026-12-04: pot miners start although the release has no self-check answers for pots

- `reaxctl up` and `reaxctl switch` no longer stop at the self-check for the pot models. Release
  `1.2.0rc11.post8.22-pot1` ships self-check reference answers only for s1-fast and s1-pro, so `reax-selfcheck`
  refused d3, karpo-31b, clef, blink-v03 and torchcast-4b ("no reference answers for <model> manifest <id> in this
  release") and the miner never started. Exactly that refusal now counts as *skipped* with a warning, as the EU answer
  test already did; every other self-check failure still stops before the miner. The validators check pot answers
  against the pinned reference (deferred verification), so run only the exact kit runtime.
- No miner or runtime image change, no release-descriptor change (`1.2.0rc11.post8.22-pot1`); nothing that is running
  is recreated. To update, rerun the one-line installer with `v0.2.4` in the URL, your usual options and
  `--commit <v0.2.4 commit>` (it reruns `up` and skips finished steps), or in the kit folder run
  `git fetch --tags && git checkout v0.2.4`, then `reaxctl up --model <pot>`. (`git pull` does not work in an
  installer checkout: it is a detached tag.)

## 0.2.3 — 2026-12-03: when a new pot slot starts earning

- Documentation only; no code or release-descriptor change. `docs/INFERENCE-MINING-V2.md` now explains, with the
  validator's actual settings, how long a new pot slot takes before it earns (about 4 passing rounds of 2 minutes, a
  priority check for the first 40 checked answers, otherwise the next four-hour boundary, payouts about every 72
  minutes) and why the runtime should be warm before the first probe. Found in the five-pot rehearsal on 3 December.
- Includes the pot setup, registration and localnet practice clarifications merged after 0.2.2.
- The one-line installer defaults to `v0.2.3`. The release descriptor is unchanged (`1.2.0rc11.post8.22-pot1`); kits
  0.2.1 and 0.2.2 keep working.

## 0.2.2 — 2026-12-02: answer-test keeps the ladder receipt

- `reaxctl answer-test` now keeps the `reax-answertest/1` concurrency ladder fields (admitted concurrency, levels, thresholds, golden items, cold starts) in its JSON receipt and summary. In 0.2.1 the summary showed `None/None` for ladder reports (BURST-K2). Pass/fail and exit codes are unchanged; output stays sanitized and marked untrusted.
- The one-line installer defaults to `v0.2.2`. The release descriptor is unchanged (`1.2.0rc11.post8.22-pot1`); kit 0.2.1 keeps working.

## 0.2.1 — 2026-12-02: pot-aware miner and the first five model pots

- Release descriptor `1.2.0rc11.post8.22-pot1`: miner `ghcr.io/reaxlabs/reax-miner@sha256:89312b12bd4417fb390135f10e1f1b5604118273d36ab67261ccb5cad5f7145c` (source f704451, not yet public). Inference Mining v2 pots `d3`, `karpo-31b`, `clef`, `blink-v03` and `torchcast-4b` are `live`; the other listed models are `coming`. Legacy pools, their runtime digests and manifests are unchanged.
- Packaged model runtimes (read-only weights, per-revision `.runtime.lock`, staged `compose.yml`/`miner.env`), as described under 0.2.0 below, are first released in this tag.
- This release is not applied by the daily update timer (`update.auto_safe: false`): set up a pot with `reaxctl up --model <id>` or `reaxctl switch --model <id>`. Legacy miners keep running unchanged.
- **Compatibility:** kits before 0.2.1 reject this descriptor (0.1.x: `models` key; 0.2.0: model weights fields) and keep their validated cached or bundled release with a warning. Update the kit (the one-line installer now defaults to `v0.2.1`) to see and mine pot models.
- The local-chain practice run (`--mode localnet`) needs `REAX_SOURCE_DIR` until the pot miner source is public; testnet/mainnet setups use the public image.

## 0.2.0 (unreleased): one-line setup and one-line model switch

- `install.sh`: the one-line bootstrap (`curl -fsSL .../<tag>/install.sh | bash -s -- --model <id> [--eu]`). It checks OS, Python, git, Docker and the NVIDIA container toolkit and prints exact fix commands, clones the kit at a pinned tag, checks the commit (`--commit`, from a second place) and the bundled release descriptor, then runs `reaxctl up`. No sudo unless `--install-deps` (apt packages `git python3 python3-venv ca-certificates` only). It never touches a coldkey, never pays and never registers a hotkey. Running it again changes nothing.
- `reaxctl up --model <id> [--gpu N] [--eu] [--dry-run]`: doctor, install (weights and runtime image by digest), runtime start, selfcheck, wallet check, miner start, service install, registration handoff. Stops at the first failure with one next step; every step is idempotent; a finished setup only prints its status.
- `reaxctl switch --model <id> [--purge-old] [--dry-run]`: fetches the new model next to the old one, swaps the runtime, runs the check, restarts the miner (it publishes the new commitment itself) and restores the old setup if the check fails. Old weights stay unless `--purge-old`.
- `reaxctl models [--json] [--all] [--status S]`: the models from the release descriptor with status (`live`, `coming`, `retired`), hardware need and whether this machine fits.
- `reaxctl answer-test`: EU operator check (stub): runs `reax-answertest` from PATH or the miner image when it exists and explains otherwise. `up --eu` and `switch` use it instead of the bit-identity selfcheck for EU operators.
- Release descriptor: optional top-level `models[]` (one entry per model pot: pot id, weights repo@revision, runtime image digest, env, GPU class and minimum VRAM, unit throughput, status) and optional `status`/`pot`/`unit_throughput` on legacy `pools[]`. `releases/portfolio-v1.json` contains the 14 planned `coming` models with pinned weight revisions; runtime pins, manifests, weight sizes and disk requirements remain placeholders. See [the inference mining v2 rules](docs/INFERENCE-MINING-V2.md). **Compatibility:** kits older than 0.2.0 reject a descriptor with a `models` key ("unknown release descriptor fields") and fall back to their validated cache or bundled descriptor with a warning; publish 0.2.0 before `releases/current.json` carries `models`.
- Packaged runtimes: the weight cache is mounted read-only (`/weights:ro`) and only the per-revision `.runtime.lock` file the runtime flocks is bind-mounted writable (created by install, never through a symlink); Docker Engine 28.3.3 or later is required (CVE-2025-54388 affects 28.2.0 to 28.3.2) and `doctor` warns about older engines; every listed weight file is checked after download (present, regular, not a symlink, not empty); `compose.yml` and `miner.env` are written only after images and weights are staged (`compose.next.yml` and `miner.env.next` until then, then promoted with an atomic rename before `config.json`), so a failed install keeps the previous setup.
- `install --gpu N` pins the runtime sidecar to one GPU (`device_ids`). The miner port may not be any sidecar port listed in the descriptor's `never_publish_ports`.

## 0.1.9 — 2026-11-02

- Install the active s1-pro mammoth-1 manifest with its digest-pinned engine, public weights, strict pinned FLA configs and read-only runtime contract.
- Check config hashes before installation, isolate weights by revision, refuse the unverified Rune CC fix, and warn for every unmeasured GPU.
- Keep other pool runtime pins at post7. The shared miner image changes only on install/update apply.
- Fail closed for s1-pro on kit 0.1.8; upgrade the controller before applying the manifest change.


## Unreleased

- The Mammoth Triton seed is no longer used by new s1-pro setups. A setup installed from main between 4 Nov 2026 10:03 UTC and this change keeps its seed mount after `git pull` and keeps working, so the seed files stay; rerun install (or use the current compose template and unit) to drop the mount. Nothing needs to be done otherwise.

## 0.1.8

- Release descriptor 1.2.0rc11.post7 (reax-subnet commit eadfb336be40ebdc45f9c6a971fa518754d9e2da, tag `v1.2.0-rc11.post7`): refreshed image digests and live chain snapshot. The bundled descriptor in the tarball matches the release descriptor. Pool manifests, pinned weights and minimum release 1.1.0rc2 are unchanged.
- Per-model miner defaults (per-caller concurrency / per minute / max concurrent): s1-pro 64 / 728 / 16, s1-fast 64 / 888 / 16, pending per IP 128; s1-lite and s1-cpu stay at 32 / 456 / 8, pending 64. `reaxctl install` inherits these from the pinned image. Manual Compose examples and setup docs follow this release; remove older lower environment overrides.
- From Tue 27 Oct 2026 16:00 UTC, when REAX validators switch, per-hotkey caps become 640 decisions/s for s1-pro and 2560 decisions/s for s1-fast. Update miners before the switch; validator and competition changes require no new miner command.

## 0.1.7

- Release descriptor 1.2.0rc10.post1 (reax-subnet commit f61fe79, tag `v1.2.0-rc10.post1`; validator-only change on top of 1.2.0rc10, the miner and runtimes behave as in 1.2.0rc10): new image digests for the miner and all five runtimes. Manifests, pool commitments, hardware and the miner defaults (32 concurrent / 456 per minute per caller, 8 in flight) are unchanged; `minimum_release` stays 1.1.0rc2 (the single-model protocol `reax-s1/1` is unchanged). The descriptor `status` block is the live block (live true, from PR #4); the bundled copy in the release tarball now matches it.
- Several models on one hotkey and one competition entry next to inference, both from chain block 9331987 (about 13:00 UTC on 21 Oct 2026): new `docs/MULTIMODEL.md` (exact commands: `REAX_MODELS`, one sidecar per model, `reax-commit show|set|withdraw` and `reax-selfcheck` through `docker compose run --no-deps --entrypoint ...` of the miner image) and `service/docker-compose.multimodel.example.yml`. The start block is enforced by the miner image and `reax-commit`; the kit adds no block gate and no new command.
- `reaxctl verify` accepts the multi-model `/health` (`{"models": {model: manifest_id}}`, no single `model` / `manifest_id`): the installed pool must be one of the served models with this release's manifest.

## 0.1.6

- Release descriptor 1.2.0rc9.post6 (reax-subnet commit d5d551e): new image digests for the miner and all five runtimes. The miner image defaults to 32 concurrent / 456 per minute per caller (was 16 / 240 in 1.2.0rc3); the limits grow further when the miner serves several backends. `reaxctl update check` / `update apply` moves an installed miner to the new images.

- Release descriptor 1.2.0rc3 (reax-subnet commit 6f12faa): capacity scoring v2. Pay inside a pool follows verified throughput (linear, up to a cap far above one machine); the miner image raises the per-caller limits to 16 concurrent / 240 per minute so a probe can measure full speed. `reaxctl update check` / `update apply` moves an installed miner to the new images.

- Merged the tiered-pools kit branch into the 1.2.0rc1 descriptor: `releases/current.json` now enables four pools (s1-fast, s1-pro, s1-lite, s1-cpu). s1-lite (Plumb-4B GGUF, 8 GB NVIDIA GPU or Jetson Orin, manifest `8c7297e14e5e89bf`) and s1-cpu (Gutsy 0.8B GGUF, no GPU, manifest `f2c9981f0766f2a6`) are `enabled_at_launch` and no longer `dev_only`; the `dev_only` mechanism stays for future pools. Images `reax-s1-lite-runtime`, `reax-s1-lite-runtime-jetson`, `reax-s1-cpu-runtime` carry `sha256:TBD-*` placeholders (now six in total).
- `doctor` checks the selected pool (default s1-fast) for host-wide blockers; per-pool hardware eligibility (`hardware_ok`, `tier`, `dev_only`) and `recommended_pool` (s1-fast, else s1-lite, else s1-cpu) are reported for all pools. A host that only fits s1-cpu is not reported ready while s1-fast is selected. Jetson detection (`/etc/nv_tegra_release`) and aarch64 CPU hosts are supported.
- `install --pool s1-lite|s1-cpu` renders the llama.cpp sidecar (ports 8103/8104, `runtime: nvidia` on Jetson, no GPU reservation for s1-cpu), downloads only the listed GGUF file, and sets `REAX_FEATURE_TIERED_POOLS=1`. Sidecar ports 8101-8104 and 8000 are never miner ports.
- Release 1.2.0rc1 descriptor (`releases/current.json`): s1-pro pool enabled (Surogate Rune 26B-A4B v3, manifest `5b11440bf57b5434`, commitment `reax-s1/1:s1-pro:5b11440bf57b5434`, 80 GB+ GPU, deterministic runtime, gated HF weights from the miner's own account); s1-fast unchanged (`ff6e01b983d48024`). Image digests are `sha256:TBD-*` placeholders until the images are published; validation refuses placeholders once images are public or the release is live. The 1.1.0-rc2 descriptor is kept as `releases/1.1.0rc2.json`.
- `doctor` for s1-pro: unmeasured-GPU warning (A100/H200/B200), confidential-compute detection with the UVA-fix hint, Hugging Face gate check (`--check-hf`; the token is never printed). Only the selected pool (default s1-fast) can raise capacity blockers, so an s1-fast host is not blocked by s1-pro.
- `install --pool s1-pro` renders `RUNE_DETERMINISTIC=1`; `--cc-fix` adds `REAX_VLLM_DISABLE_UVA=1` and a read-only mount of `runtimes/vllm-ccfix` from a reviewed subnet checkout.
- New `service/docker-compose.s1-pro.yml`, `docker-compose.s1-pro-ccfix.yml`, `miner.env.example` and `reax-s1-pro.service`; README s1-pro quickstart and competitions links; `docs/S1-PRO.md`. "Disabled at launch" wording removed.
- Fresh-machine fixes: README apt line includes `python3-venv`; `doctor` reports missing venv support and Pythons without tarfile extraction filters (needed by the rehearsal) before anything is installed; a pip-less venv from an earlier failed attempt is recreated instead of failing every retry.
- Failures of git, pip and the weights download show their reason (`detail`), with tokens and URL credentials masked.
- Text output shows plan steps, failed `verify` checks and localnet processes; `localnet up` suggests the next commands; `net-policy` lists the ghcr.io and PyPI downloads of the first rehearsal.
- Release descriptor pins the current subnet source commit.
- New `reaxctl selfcheck` for testnet/mainnet: runs the subnet release's reference self-check against the runtime sidecar before registration; `plan` lists it after `install`, `verify --selfcheck` adds it as a checklist item.

## 0.1.5

Trust the `reaxlabs` GitHub organisation as the source and image owner. Update the bundled source and image references for the repository move. The default descriptor URL is the `main` branch of this repository.

## 0.1.3

New `reaxctl uninstall` (stops miner/service/timer, removes the state directory, keeps model weights unless `--purge-weights`, never touches wallets, needs `--yes`); a fetched descriptor may only name code and images owned by trusted GitHub owners and a public source needs an exact commit; `doctor` reports `rehearsal_possible` only when the source is available (`rehearsal_capable` separately); pool display names are the plain model names; vulnerabilities are reported privately through GitHub.

## 0.1.2

Found by running the docker path on a real RTX 4090 host (Ubuntu 24.04, Docker 27, NVIDIA toolkit): `install --mode mainnet` built both images from the pinned source, downloaded the pinned weights, rendered the hardened compose file; the runtime sidecar became healthy as a non-root user with all capabilities dropped and was unreachable from the host's own address.

- doctor: no longer crashes when `docker info` reports `"Runtimes": null` (unreachable daemon); probe timeouts are realistic (a cold `nvidia-smi` or Docker CLI takes seconds); an unverifiable clock (containers have no timedatectl/chrony) is a warning, not a blocker.
- install: weights download uses its own HF cache directory (an inherited, unwritable `HF_HOME` made hf_xet fail); the failure carries a short detail line; source origin is compared as the raw configured URL (git `insteadOf` rewrites no longer cause a false mismatch).
- Unexpected errors print the exception type and location on stderr (never the message); `REAX_DEBUG=1` prints a traceback.

## 0.1.1

Harden descriptor validation and refresh (one-hour cache, offline mode, bounded same-origin
HTTPS fetch and fallback warnings). Close the install manifest gate bypass. Isolate Python
helpers and restrict child environments. Protect hotkey creation, state directories and atomic
file writes; honour wallet overrides. Harden systemd and compose, redact and label untrusted
logs/health, validate external-IP probes, contain single-member tar extraction and guard PID
reuse. Localnet registration now explains its throw-away registration flow. Document policy
flag limitations, rollback locking/pruning and rehearsal RPC restrictions. Add offline regressions.

## 0.1.0

First release of the REAX miner kit. Native localnet rehearsal works with access to the pinned subnet source. Real-network operations stay blocked until the release descriptor opens them. Includes read-only diagnosis, setup plans, hotkey-only wallet tooling, pinned installation, runtime verification, service management and confirmed manifest updates. Images and subnet source are used once the descriptor marks them public.
