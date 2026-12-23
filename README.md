# Cloud run of the reproduction materials, version v2.0

This repository holds one workflow and one program. Together they take the published reproduction materials of

> Ananda Siva Kumar Kopalli Naga Venkata, "Constraint-Matched Calibration of Tracker Covariances for Chance-Constrained Planning" (manuscript, unpublished)

from Zenodo onto a fresh GitHub-hosted runner, check them, run the commands of their own guide, and keep the output.

| | |
|---|---|
| Materials, version v2.0 | https://doi.org/10.5281/zenodo.25555469 |
| Release v1.0, which the reruns need | https://doi.org/10.5281/zenodo.24048340 |
| The guide that is followed | `START-HERE.md` in the v2.0 record, sections 4 to 7 |

Nothing of the materials is stored here. Every run fetches them from the two records.

## What a run does

1. Fetches the 15 files of the v2.0 record. Checks each against the size and MD5 that Zenodo states, against the record's own `SHA256SUMS.txt`, and that list against the SHA-256 fixed in `exp.json`.
2. Extracts the archives into one new folder and compares all extracted files with `FILES.csv`.
3. Makes the Python environment as the package's `ENV.md` says: on Windows from `lock_win.txt`, which names the files by hash; on Linux from `requirements.txt`, which `ENV.md` calls not tested. The interpreter is chosen when a run is started: CPython 3.10.22, the version of the author's recorded runs (Astral's build, fetched with `uv`, as on the author's computer), or the newest Python 3.10 that the runner offers, which on the Windows runner is 3.10.11. The program also writes down which processor routines the linear-algebra libraries of numpy and scipy chose on the runner. A run can be started with those routines named (`OPENBLAS_CORETYPE`); such a run is a diagnostic, is marked so in its name and in its summary, and is not the published procedure.
4. Runs the commands of one plan and checks the exit code and the lines that `START-HERE.md`, section 6, asks for.
5. Writes the record of the run to `ev/`: the machine, the fetched files with their hashes, the installed versions, each command with its exit code, time and full output, and a summary. The record is kept as an artifact of the run.

| Plan | Commands | From the guide |
|---|---|---|
| `trial` | `run.py check`, `run.py tables`, `add.py quick`; the five long commands have to refuse without release v1.0; then release v1.0 is added and the check runs again | section 6, orders 1 to 3; section 5, step 6 |
| `main` | `run.py full --jobs 4 --watch`, `add.py full a19`, `add.py full grp`, in one folder | section 6, orders 4 to 6 |
| `added` | `add.py full a19`, `add.py full grp`, in a folder of their own, without `run.py full` before them. The author's recorded runs had them after `run.py full`. This plan is for the case that the six-hour limit leaves `main` no time for them | section 6, orders 5 and 6 |
| `stats` | `run.py stats --jobs 4 --watch`, in a folder of its own | section 6, order 7 |
| `again` | `run.py full`, then `run.py full --again` | section 6, "Two further commands" |
| `bplus` | `run.py bplus --jobs 4 --watch`, in a folder with `pkg.zip`, `bplus.zip` and release v1.0 only | section 6, "Two further commands" |

For `again` and `bplus` the guide names no line to print. The lines checked for them are those of the author's recorded runs, and `exp.json` says so.

## What a pass shows, and what it does not

A pass shows that a machine outside the author's own, with the files fetched from the two public records, printed what the guide asks for: the recomputed results agree with the stored ones under the comparison rules of `START-HERE.md`, section 7.

It does not show more than that. The runs are started by the author of the materials. They are not an independent validation, not a reproduction by a third party, and not a test of the method. How the prepared scenes were made (detector training, detection, tracking, tuning) is outside the materials; `LIMITS.md` in the record lists what is not rebuilt. Somebody outside the project can use `OUTSIDE.md` and `OUTSIDE-FORM.md` in the record.

A failed run stays in the list of runs as it is.

## Limits of the runner

A job on a GitHub-hosted runner is stopped after six hours. A long command starts only if the job has time left for it; otherwise the record says "not started". GitHub keeps logs and artifacts for 90 days.

## Licence

`rep.py`, `exp.json` and the workflow: MIT License (file `LICENSE`). The materials have their own licences, file by file: see `LICENSES.md` in the record.
