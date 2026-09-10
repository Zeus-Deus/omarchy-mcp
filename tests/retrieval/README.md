# Documentation retrieval evaluation

Twenty English questions check whether `search_documentation` returns the expected source, page, section, version **and answer-bearing text in the same result**, within the first five results. A matching title alone does not pass. The questions and evidence were written before running retrieval; failed questions were retained.

The fixture uses only this repository's committed `omarchy-4.0.0-processed` snapshot at `eb858b334947094009b79fab7d55b068b0c6c83b`: 50 manual files and 62 release-note files. This is a historical snapshot, not a claim that these instructions describe current Omarchy. No private knowledge, credentials or user configuration is used. The dataset references existing documents rather than copying the corpus.

## Run

Validate the questions, source metadata, evidence and snapshot digest without installing dependencies:

```sh
python tests/retrieval/run.py --validate-only
```

For semantic evaluation, use Python 3.11 and an isolated environment. For example, with `uv` on Linux:

```sh
uv venv --python 3.11 venv
uv pip install --python venv/bin/python torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu
uv pip install --python venv/bin/python -r tests/retrieval/requirements.txt
venv/bin/python tests/retrieval/run.py --report /tmp/omarchy-retrieval.json
```

On Windows, replace `venv/bin/python` with `venv\Scripts\python.exe`, add `-X utf8` when invoking Python, and choose a writable report path. The first run downloads the pinned public `all-MiniLM-L6-v2` model; later runs can reuse the model cache. No paid API, Docker, GPU or live Chroma service is required. These optional dependency pins reproduce the tested environment; they are not a lockfile for every transitive dependency or a change to production requirements.

The default mode passes both `source_filter="omarchy"` and `omarchy_version="4.0.0"`. This reproduces [issue #1](https://github.com/Zeus-Deus/omarchy-mcp/issues/1) on the unpatched server. To assess source-only retrieval, use `--filter-mode source`. This mode currently has three misses and deliberately exits nonzero. A miss is not silently converted into a passing baseline.

`--server-file /path/to/main.py` can evaluate another copy of the server implementation against the same fixture. This makes comparisons possible without replacing the working file.

## What runs

The runner restores the public snapshot into a temporary directory and invokes the actual `scripts/7_ingest_to_chroma.py` pipeline. It uses the real SentenceTransformer, real CPU embeddings, a real ephemeral Chroma collection with cosine similarity, and the actual `search_documentation` function imported from `mcp_server/main.py`. Only the modules' startup constructors are redirected to the already-created model and local database. No fixed vectors or mocked query results are used.

The resulting index has 286 documents: 86 Omarchy manual chunks and 200 release-note chunks. Historical releases remain present, so the version filter has real older material to exclude. The evaluation verifies that every expected answer exists in an ingested chunk before measuring retrieval. All returned rows must respect the requested filters.

The report records dependency versions, model revision and token limit, source/fixture/corpus hashes, result metadata, per-question ranks, query errors, Hit@5 and MRR@5. Hashes normalize CRLF to LF so Windows checkouts and Git blobs agree. The corpus hash is SHA-256 of sorted `filename<TAB>file_sha256<LF>` entries. The corpus is checked before and after execution.

## Recorded results

Runs on Windows, Python 3.11.15, CPU Torch 2.6.0, Chroma 0.5.23 and the dependency/model versions recorded in `observed-results.json`:

| Server and query filters | Answer found | Misses | Query errors | MRR@5 |
| --- | ---: | ---: | ---: | ---: |
| Upstream, source only | 17/20 | 3 | 0 | 0.6475 |
| Upstream, source and version | 0/20 | 0 | 20 | 0 |
| Filter fix, source and version, first run | 20/20 | 0 | 0 | 0.7375 |
| Filter fix, source and version, second run | 19/20 | 1 | 0 | 0.6875 |
| Filter fix, source only | 17/20 | 3 | 0 | 0.6475 |

The fix enables the existing version filter; it does not change the embedding model or ranking algorithm. Source-only and version-filtered scores measure different query modes and must not be presented as a pure ranking improvement. The source-only misses are `workspace-move`, `windows-vm-resources` and `ocr`.

The repeated combined-filter run missed `ssh-port-forward`, which ranked first in the initial run. Both runs used the same source, corpus and model hashes and completed all 20 queries without filter violations. The root cause of the retrieval variation is not established. The fixture retains the failure and exits nonzero for that run; do not use it as a deterministic CI gate yet. For a focused regression check of the filter fix, run `python tests/test_search_filters.py` with the same dependencies. Its eight cases use real Chroma and fixed vectors to check exact membership, without measuring semantic retrieval.

## Limits and maintenance

This is an initial retrieval fixture, not a comprehensive quality score or performance benchmark. It does not test generated answers, MCP stdio/HTTP transport, Docker networking, live downloads, rolling Arch/Hyprland documentation, desktop behavior, every supported Chroma release, or repeated-run/cross-platform stability. It also does not establish that older release notes are always wrong: the assertions target the pinned manual because that is what these particular questions ask for.

The direct function call runs after normal MCP tool registration, but does not exercise a remote MCP client. The import emits an upstream Pydantic settings warning with the recorded dependencies; the measured function calls still complete.

To extend the fixture, add a question with an independently checked reference page and short evidence anchors. Keep misses visible. Changing the corpus or model requires an explicit version/hash update and a new result record; do not change expected answers merely to fit retrieval output. Keep the fixture an optional evaluation until maintainers decide which cases should gate CI.
