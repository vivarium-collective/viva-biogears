# Prebuilt compose-api image for BioGears composites (design)

Status: **proposal, for review. No image is built by this PR.** Part of proving simulation-core
([inflect-sim-core](https://github.com/INFLECT-Praenora/inflect-sim-core)) on compose-api.

## Why an image

compose-api cannot run a BioGears composite today (per compose-api's maintainers, 2026-11-24):

1. Nothing for `biogears`, `viva_biogears` or `viva_simulation_core` is registered in its manifest/environments.
2. Its composed (pixi) environments install only conda and PyPI/git packages. pybiogears is not on PyPI and needs
   `find_package(Biogears)` against a source-built BioGears 8.2.0; BioGears is not on conda-forge.
3. The Dockerfiles in this repo and in inflect-sim-core serve the workbench (`uv sync`, port 9863). They contain no
   BioGears and do not answer compose-api's runner command line.

The route compose-api already supports for this is a **prebuilt environment**: an owner-published OCI image, pinned
by digest, named in `environments.yaml`. viva-pde-particle is the precedent
(`docker/compose.Dockerfile`, `.github/workflows/compose-image.yml`, image `ghcr.io/<owner>/viva-pde-particle-compose`).

Trade-off: a prebuilt run skips compose-api's per-class allow-list, so anything in the image can run. Acceptable for
trusted code in a trial; weaker than a composed registry entry.

## The contract the image must answer

compose-api's SLURM job runs (`compose_api/simulation/job_script.py`, read on origin/main):

```
singularity run --compat --env-file <pbg.env> --bind <dir>:/experiment <image> \
    run /experiment/<job>.<pbg|omex> -o /experiment/output -n <end_time>
```

then zips `/experiment/output`. So: the entrypoint takes `run <doc> -o <dir> -n <t>`; the image is read-only
(Apptainer `--compat`), with a writable `/tmp` and `/experiment`; results land in `<dir>` (`results_*.pber`).
Events: the job exports `PBG_TRACEPARENT` etc. in the env file; an engine that has process-bigraph events
(>= 1.8.5) picks them up, any other ignores them.

## Layers and owners

| Image | Owner repo | Contains |
|---|---|---|
| `ghcr.io/vivarium-collective/viva-biogears-compose` | **viva-biogears** (this repo) | stock BioGears 8.2.0 install + assembled runtime, pybiogears, viva-biogears, the runner entrypoint |
| `ghcr.io/inflect-praenora/inflect-sim-core-compose` | **inflect-sim-core** | `FROM` the viva-biogears image **by digest**, plus inflect-sim-core and its other pinned engines |

Naming follows `viva-pde-particle-compose`. linux/amd64 only (the cluster's architecture).

### viva-biogears image (base)

Multi-stage, one Debian/Ubuntu release in both stages so the runtime libraries (libxerces-c, libstdc++) match what
BioGears was built against:

1. **build**: apt deps from the header of pybiogears' `scripts/install_biogears.sh`, run it with a fixed
   `--prefix /opt/biogears` (BioGears bakes the prefix into a header, so the prefix is part of the image's identity),
   then build pybiogears against it. pybiogears CI (PR #4 on pybiogears) already does exactly this on
   ubuntu-24.04: cold build plus full suite took 16 min.
2. **runtime**: copy `/opt/biogears` and a venv holding pybiogears + viva-biogears (installed at the pinned commits).
   It also installs python3's shared library (`libpython3.12t64`, the same version as python3.12 by its package
   dependencies) for images layered on this one whose wheels link it (libroadrunner in inflect-sim-core's image), so
   they neither pin a Python version Ubuntu's update pockets later drop nor upgrade this image's interpreter.

Pins are build args, never `main`: `PYBIOGEARS_SHA` and `VIVA_BIOGEARS_SHA` (both from this repo's
`pyproject.toml`; a mismatched pair makes BioGears return NaN silently, per inflect-sim-core's README). The BioGears
commit is the one pinned in pybiogears' install script.

Environment baked in (`docker/compose.Dockerfile`): `BIOGEARS_RUNTIME=/opt/biogears/share/biogears/runtime` (the
order in `viva_biogears/runtime.py`: config, `$BIOGEARS_RUNTIME`, default), `OMP_NUM_THREADS=1`,
`PYTHONUNBUFFERED=1`.

### Entrypoint

`ENTRYPOINT ["/opt/compose-entrypoint.sh"]` (`docker/compose-entrypoint.sh`): makes a scratch directory under
`${TMPDIR:-/tmp}`, holding a scratch runtime of symlinks to the image's runtime (BioGears writes into its runtime
directory, open question 2: yes, `tests/test_compose_image.py::test_engine_alone_cannot_use_a_read_only_runtime`) and the stabilized-state cache (`VIVA_BIOGEARS_CACHE_DIR`, which must not write into
the read-only image), points `BIOGEARS_RUNTIME` at the scratch runtime, then `exec`s the runner with `"$@"`.

Stopping a run: compose-api stops a job (time limit, `scancel`) with SIGTERM, which its job script (0.7.110) passes to
the `singularity` process and Apptainer hands to the container's PID 1 (`--compat` implies `--no-init`, so no init
process sits in between). The runner must be that process: when `COMPOSE_CHECKPOINT_SECONDS` is above 0 (compose-api's
`checkpoint_seconds`; production sets 300, `kustomize/config/compose-api-rke/api.env` at 0.7.110), it writes the rows
so far at that interval and once more on SIGTERM, then exits 143. With 0 the runner installs no handler, and PID 1
ignores SIGTERM, so a stopped job keeps nothing and ends at SLURM's SIGKILL. The entrypoint therefore `exec`s the
runner; until 0.1.1 it ran it as a child, and the signal stopped at the shell (CI on 6ab15fb: "no results file: the
runner wrote nothing on SIGTERM"). Because of the `exec`, the entrypoint does not remove its scratch directory, and the
runner leaves its own temporary directory after SIGTERM: both are under `/tmp`, which the job keeps in its
`--workdir` and removes when the job ends (`docker run --rm` likewise). Run outside a container, the entrypoint leaves
them in `TMPDIR`.

Runner (**decided**, per compose-api-supervisor, read from compose-api main 0.7.102): vendor compose-api's own generic
`compose_api/environments/runner.py`. Its docstring says it answers "the command line prebuilt images already answer";
it imports only the standard library and process-bigraph, never compose-api; it was generalised from viva-pde-particle's
`compose_runner.py`. Pin it to a compose-api release tag (0.7.110 since viva-biogears 0.1.1, for its result
checkpoints; first 0.7.102) with a sha256 check in the Dockerfile, and
set `COMPOSE_RUNNER_TYPES` for viva-biogears' type tables. It is an internal module, not a versioned API: the stable
contract is the command line (runtime contract 2), so the image keeps its vendored copy until it is re-pinned. The
image's process-bigraph must be one the runner works with (composed images run 1.11.1); the image test checks it.

Filesystem under `singularity run --compat`: the image is read-only. Writable: `/tmp`, `/var/tmp` and `$HOME` (per-job
directories on the node's disk since compose-api 0.7.102, #567; before that a 64 MiB tmpfs for the non-root service
account) and `/experiment` (the run's directory). If BioGears writes into its runtime directory on state load (open
question 2), the entrypoint copies or overlays the runtime into `/tmp` at start and points `BIOGEARS_RUNTIME` there.

## Tests: real engine, no mocks

CI job (`.github/workflows/compose-image.yml`, modelled on viva-pde-particle's), on `ubuntu-latest`:

1. Build the image (amd64).
2. **docker**: run a short real composite (`biogears_hemorrhage`, ~10 s simulated) through the entrypoint and check
   the results file for finite, physiologically sensible vitals (non-NaN HR/MAP; the oracle is BioGears itself via
   the existing `tests/` checks, not a fixture).
3. **apptainer, the exact job contract** (`eWaterCycle/setup-apptainer`), **as a non-root user** (root has no tmpfs limit
   and hid v2ecoli's failure in compose-api's own local checks): `apptainer run --compat --bind exp:/experiment
   image.sif run /experiment/experiment.pbg -o /experiment/output -n 10`, then assert `results_*.pber` exists with
   finite vitals. This is what proves the read-only image works: it will surface any write into the install tree.
4. Assert the image does not import the workbench (`import vivarium_workbench` fails), as viva-pde-particle does.
5. Push `:sha-<short>` (and `:latest` on main) only after 2 to 4 pass; record the digest.

What these prove: the image answers the contract and the engine runs in it. What they leave unproven: behaviour on
compose-api's cluster (resources, `--workdir`), which only a real submission shows.

## Digest and registration

The pushed digest (`sha256:...`) is the contract. compose-api registers each image as a version by digest, never by tag:
`compose-api environments create <env> --image <ref>@sha256:...`, then `compose-api environments default`. Both need the
environment-admin role (prod `ENVIRONMENT_ADMIN_ROLE=admin`). The digest is not written into `environments.yaml`. viva-biogears CI prints the digest in the job summary; a release of the
image is a git tag on this repo, and the compose-api version note names that tag.

## compose-api side (owned by compose-api-supervisor, nothing here changes compose-api)

Four repo changes plus two admin steps (corrected by compose-api-supervisor, 2026-11-24):
1. `environments.yaml`: declare the environment (`name`, `kind: prebuilt`, `python:` = the command that enters the
   image's Python, which compose-api uses to run process-bigraph-lang's describe script for the interface read-back, D8.4).
   No digest here.
2. `manifest.yaml`: an entry for the image's code, like viva-pde-particle's: no `install`, `bundles: [<env>]`,
   `module_roots` (e.g. `viva_biogears`, `viva_simulation_core`; they decide what the read-back describes), a level and evidence.
3. A compliance case under `compliance/<entry-id>/<case>/` (one short real hemorrhage run first, then a sepsis slice).
4. A compose-api release.
5. After the release (admin): `compose-api environments create <env> --image <ref>@sha256:...`, then `environments default`.
Each compose-api change is confirmed with Alex by compose-api-supervisor before it starts. The registered environment is
then used with `compose-api run doc.pbg --simulator <env>`.

## Known gaps this will measure (input to the later dedicated-compute case)

Per compose-api's code: every run is a batch SLURM job (no live session), 2 CPU / 8 GB per job, simulated time
capped at 1,000 s (24 h with the long-runs role), results when the job ends, container start-up on every run.
This repo's McDaniel 2019 sepsis arms simulate 48 h (about 8 h wall each, per `CURRENT.md`), which exceeds the 24 h
simulated-time cap even with the long-runs role. The trial starts with a short `biogears_hemorrhage` run (Alex, 2026-11-24), then a short sepsis slice (which needs the
long-runs role), and documents what actually happens. Limits: 1,000 s simulated for everyone, 86,400 s with the
long-runs role, SLURM wall time up to 720 min.

## Open questions

1. ~~Runner~~ Decided: vendor compose-api's `runner.py` at a release tag with a sha256 check (see above).
2. Does BioGears write into its runtime directory on `load_state`/`initialize`? The apptainer test in CI answers this;
   if yes, the runtime must be copied to `$TMPDIR` at start (cost: size of the data directory).
3. Which Python: both repos require >= 3.12; pybiogears CI uses 3.12. Pin 3.12 in the image unless Arnab prefers otherwise.
4. Who may push to `ghcr.io/vivarium-collective` from this repo's Actions (package Actions access; viva-pulse hit a
   push denial after its repo transfer).
5. Image size and cold-build time on `ubuntu-latest` (not measured; pybiogears CI built BioGears in under 16 min on the
   same runner class).
