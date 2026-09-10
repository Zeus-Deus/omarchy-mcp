"""Check filter membership with real Chroma and fixed, non-semantic vectors."""

import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import chromadb
import numpy as np
from chromadb.config import Settings

ROOT = Path(__file__).resolve().parents[1]


class FixedEmbedder:
    def encode(self, _query):
        return np.array([1.0, 0.0, 0.0])


class SearchFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        client = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
        collection = client.create_collection("omarchy_docs", metadata={"hnsw:space": "cosine"})
        records = [
            ("manual-4", "omarchy", "4.0.0"),
            ("release-4", "omarchy_releases", "4.0.0"),
            ("manual-3", "omarchy", "3.2.3"),
            ("release-3", "omarchy_releases", "3.2.3"),
            ("arch-any", "arch", "any"),
            ("hyprland-any", "hyprland", "any"),
            ("legacy", "omarchy", None),
        ]
        collection.add(
            ids=[record[0] for record in records],
            documents=[record[0] for record in records],
            embeddings=[[1.0, 0.0, 0.0]] * len(records),
            metadatas=[dict(source=source, **({"version": version} if version else {}))
                       for _, source, version in records],
        )
        with patch("sentence_transformers.SentenceTransformer", return_value=FixedEmbedder()), patch(
            "chromadb.HttpClient", return_value=client
        ):
            spec = importlib.util.spec_from_file_location("filter_server", ROOT / "mcp_server" / "main.py")
            cls.server = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.server)
        cls.client = client

    @classmethod
    def tearDownClass(cls):
        cls.client.delete_collection("omarchy_docs")

    def test_filter_membership(self):
        cases = [
            ({}, {"manual-4", "release-4", "manual-3", "release-3", "arch-any", "hyprland-any", "legacy"}),
            ({"source_filter": "omarchy"}, {"manual-4", "release-4", "manual-3", "release-3", "legacy"}),
            ({"omarchy_version": "4.0.0"}, {"manual-4", "release-4"}),
            ({"source_filter": "omarchy", "omarchy_version": "4.0.0"}, {"manual-4", "release-4"}),
            ({"source_filter": "arch", "omarchy_version": "any"}, {"arch-any"}),
            ({"source_filter": "unknown"}, set()),
            ({"omarchy_version": "9.9.9"}, set()),
            ({"source_filter": "omarchy", "omarchy_version": "any"}, set()),
        ]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                rows = json.loads(self.server.search_documentation("fixture", top_k=20, **arguments))
                self.assertEqual({row["content"] for row in rows}, expected)
                self.assertEqual(len(rows), len(expected))


if __name__ == "__main__":
    unittest.main()
