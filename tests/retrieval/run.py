#!/usr/bin/env python3
"""Evaluate search_documentation against the repository's public snapshot."""

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import platform
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).with_name("questions.json")
TOP_K = 5


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def corpus_digest(snapshot: Path) -> str:
    manifest = "".join(f"{p.name}\t{digest(p)}\n" for p in sorted(snapshot.glob("*.json")))
    return hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def normalize(text: str) -> str:
    return " ".join(text.split())


def load_fixture() -> tuple[dict, Path]:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    if fixture["schema_version"] != 1:
        raise ValueError("Unsupported fixture schema")
    snapshot = (ROOT / fixture["corpus"]["path"]).resolve()
    if not snapshot.is_relative_to(ROOT / "data" / "snapshots"):
        raise ValueError("Corpus must be a committed snapshot")
    if corpus_digest(snapshot) != fixture["corpus"]["manifest_sha256"]:
        raise ValueError("Snapshot digest changed: review the corpus before updating expectations")
    cases = fixture["cases"]
    if not isinstance(cases, list) or not cases:
        raise ValueError("At least one case is required")
    seen_ids, seen_queries = set(), set()
    for case in cases:
        for key in ("id", "query", "file"):
            if not isinstance(case[key], str) or not case[key].strip():
                raise ValueError(f"Invalid {key} in fixture")
        query = normalize(case["query"]).casefold()
        if case["id"] in seen_ids or query in seen_queries:
            raise ValueError(f"Duplicate case ID or question: {case['id']}")
        seen_ids.add(case["id"])
        seen_queries.add(query)
        reference = (snapshot / case["file"]).resolve()
        if reference.parent != snapshot or not reference.name.startswith("manual_"):
            raise ValueError(f"Invalid manual reference: {case['file']}")
        document = json.loads(reference.read_text(encoding="utf-8"))
        expected = case["expected"]
        for key in ("source", "page", "section", "version"):
            if not isinstance(expected[key], str) or document.get(key) != expected[key]:
                raise ValueError(f"{case['id']}: reference metadata disagrees on {key}")
        anchors = expected["contains"]
        if not isinstance(anchors, list) or not anchors:
            raise ValueError(f"{case['id']}: missing answer evidence")
        for anchor in anchors:
            if not isinstance(anchor, str) or not anchor.strip():
                raise ValueError(f"{case['id']}: invalid evidence")
            if normalize(anchor) not in normalize(document["content"]):
                raise ValueError(f"{case['id']}: evidence absent from reference: {anchor}")
    return fixture, snapshot


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def matches(result: dict, expected: dict) -> bool:
    return (
        all(result.get(key) == expected[key] for key in ("source", "page", "section", "version"))
        and all(normalize(anchor) in normalize(result["content"]) for anchor in expected["contains"])
    )


def evaluate(fixture: dict, snapshot: Path, server_file: Path, mode: str) -> dict:
    # Deferred imports let --validate-only run with the Python standard library.
    import chromadb
    import torch
    from chromadb.config import Settings
    from sentence_transformers import SentenceTransformer

    torch.set_num_threads(4)
    torch.manual_seed(0)
    model = SentenceTransformer(
        fixture["model"]["name"], revision=fixture["model"]["revision"], device="cpu"
    )
    client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    with tempfile.TemporaryDirectory(prefix="omarchy-retrieval-") as temporary:
        processed = Path(temporary)
        for name in ("omarchy", "omarchy_releases"):
            (processed / name).mkdir()
        for path in sorted(snapshot.glob("*.json")):
            destination = "omarchy" if path.name.startswith("manual_") else "omarchy_releases"
            shutil.copyfile(path, processed / destination / path.name)

        # Only replace startup dependency construction. Ingestion, embeddings,
        # Chroma queries, MCP registration and result formatting remain real.
        with patch("sentence_transformers.SentenceTransformer", return_value=model), patch(
            "chromadb.HttpClient", return_value=client
        ):
            ingestion = load_module("retrieval_ingestion", ROOT / "scripts" / "7_ingest_to_chroma.py")
            ingestion.PROCESSED_DIR = processed
            ingestion.main()
            server = load_module("retrieval_server", server_file)

        collection = client.get_collection("omarchy_docs")
        indexed = collection.get(include=["documents", "metadatas"])
        indexed_documents = [
            dict(metadata, content=document)
            for document, metadata in zip(indexed["documents"], indexed["metadatas"])
        ]
        for case in fixture["cases"]:
            if not any(matches(row, case["expected"]) for row in indexed_documents):
                raise ValueError(f"{case['id']}: expected evidence is not present in an ingested chunk")

        rows = []
        for case in fixture["cases"]:
            expected = case["expected"]
            arguments = {"query": case["query"], "source_filter": "omarchy", "top_k": TOP_K}
            if mode == "combined":
                arguments["omarchy_version"] = expected["version"]
            row = {"id": case["id"], "arguments": arguments, "expected": expected}
            try:
                results = json.loads(server.search_documentation(**arguments))
                rank = next((i for i, item in enumerate(results, 1) if matches(item, expected)), None)
                violations = [
                    i for i, item in enumerate(results, 1)
                    if item["source"] not in ("omarchy", "omarchy_releases")
                    or (mode == "combined" and item["version"] != expected["version"])
                ]
                row.update(
                    status="pass" if rank and not violations and len(results) <= TOP_K else "miss",
                    rank=rank, filter_violations=violations,
                    results=[{k: v for k, v in item.items() if k != "content"} for item in results],
                )
            except Exception as error:
                # A failed query is evidence, not a skipped test. Continue to
                # measure how many questions fail; the final exit code is nonzero.
                row.update(status="error", rank=None, error_type=type(error).__name__, error=str(error))
            print(f"{case['id']}: {row['status']} (rank={row['rank']})", flush=True)
            rows.append(row)

        if corpus_digest(snapshot) != fixture["corpus"]["manifest_sha256"]:
            raise ValueError("Corpus changed during the run")
        counts = {status: sum(row["status"] == status for row in rows) for status in ("pass", "miss", "error")}
        return {
            "schema_version": 1,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "corpus": fixture["corpus"],
            "fixture_sha256": digest(FIXTURE),
            "runner_sha256": digest(Path(__file__)),
            "server_sha256": digest(server_file),
            "ingestion_sha256": digest(ROOT / "scripts" / "7_ingest_to_chroma.py"),
            "model": dict(fixture["model"], max_seq_length=model.max_seq_length),
            "environment": {
                "python": platform.python_version(), "platform": platform.platform(),
                "packages": {name: importlib.metadata.version(name) for name in (
                    "chromadb", "sentence-transformers", "transformers", "torch", "numpy", "mcp"
                )},
            },
            "indexed_documents": collection.count(),
            "indexed_sources": {
                source: sum(row["source"] == source for row in indexed_documents)
                for source in sorted({row["source"] for row in indexed_documents})
            },
            "filter_mode": mode, "top_k": TOP_K, "counts": counts,
            "hit_at_5": counts["pass"] / len(rows),
            "mrr_at_5": sum(1 / row["rank"] for row in rows if row["status"] == "pass") / len(rows),
            "cases": rows,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--filter-mode", choices=("source", "combined"), default="combined")
    parser.add_argument("--server-file", type=Path, default=ROOT / "mcp_server" / "main.py")
    parser.add_argument("--report", type=Path, help="Write JSON evidence to this file")
    args = parser.parse_args()
    fixture, snapshot = load_fixture()
    print(f"Validated {len(fixture['cases'])} questions against the pinned public snapshot", flush=True)
    if args.validate_only:
        return 0
    report = evaluate(fixture, snapshot, args.server_file.resolve(), args.filter_mode)
    if args.report:
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("counts", "hit_at_5", "mrr_at_5")}, indent=2))
    return 0 if report["counts"]["pass"] == len(fixture["cases"]) else 1


if __name__ == "__main__":
    sys.exit(main())
