# opendatapipeline

Private source repository for building the public [open-matchday](https://github.com/oladeeayo/open-matchday) CSV dataset. This repository contains the fetchers, merge logic, validation, and scheduled GitHub Actions workflow. The public repository keeps the generated data and its reader-facing documentation, not this build pipeline.

## Daily publishing

The workflow runs daily at 00:00 UTC and can also be started manually from **Actions → Daily data build and publish → Run workflow**. It builds and validates the dataset here, then syncs generated CSVs and the generated league index into `open-matchday`. It preserves `data/README.md` and the unrelated `data/harry-kane/` directory in the public repository.

### Publishing credential (already configured)

Cross-repository publishing uses a **deploy key**: an SSH key whose public half is registered as a write-enabled deploy key on `open-matchday`, with the private half stored as the repository secret `OPEN_MATCHDAY_DEPLOY_KEY`. The enable flag is the Actions variable `OPEN_MATCHDAY_PUBLISH_ENABLED` (`true`).

To rotate: generate a new `ssh-keygen -t ed25519` pair, replace the deploy key on `open-matchday`, and update the secret with `gh secret set OPEN_MATCHDAY_DEPLOY_KEY --repo oladeeayo/opendatapipeline < keyfile`.

## Local run

Requires Python 3.10 or later; the pipeline uses only the Python standard library.

```bash
python build.py
python scripts/gen_index.py
python scripts/check_data.py
```

To limit a local build to selected competitions:

```bash
python build.py --only ENG_1_premier-league GER_1_bundesliga
```

`data/` and the FotMob response cache are generated locally and are not tracked in this private repository. The CSV schema, usage notes, and provider disclaimer remain documented in the public repository.
