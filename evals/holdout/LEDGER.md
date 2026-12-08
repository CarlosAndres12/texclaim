# Ledger of the held-out link set

Appended by `evals/holdout/score.py` itself, one line per scoring of a configuration. A second
scoring of the same configuration hash is refused unless `--burn` is given (and then recorded).

| Date (UTC) | Configuration | Hash | Manifest | Runs | Burn | Commit | Model | CLI |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-08 17:23 | primary | `d93a792cc5da5ab4` | `b3d891f34dda8bc0` | 3 | no | e8d3a10 | cli:codex/gpt-6-luna | 0.1.0 |

## Scorings with the answer bank

Appended by `evals/holdout/score.py` (answer bank and fast tier, PLAN_LINKS "Fast tier"). Mode
`fast` scores the fixed sample whose hash is in Sample; `full` scores every document and link.
Bank: answers found in the bank / answers asked of the model. Complete `no`: the deadline or a
failed call left answers missing; a later scoring of the same configuration and sample
continues it. A second complete scoring of the same configuration (full) or configuration and
sample (fast) is refused unless `--burn`.

| Date (UTC) | Configuration | Hash | Mode | Sample | Manifest | Runs | Burn | Commit | Model | CLI | Bank hits | Bank misses | Complete |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-08 20:32 | fallback_c_strict | `68201b985e963a6e` | fast | `c49311ce3ced7eda` | `b3d891f34dda8bc0` | 3 | no | 3257cce | cli:claude, cli:codex/gpt-6-luna | 0.1.0 | 0 | 1071 | yes |
