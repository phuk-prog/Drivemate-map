import sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import uk_region_packs as uk


class UkRegionPacksTest(unittest.TestCase):
    def test_grid_covers_uk_without_gaps(self):
        cells = uk.base_cells()
        self.assertEqual(len(cells), 21 * 37)
        self.assertEqual(len({c for c, _ in cells}), len(cells))
        w = min(b[0] for _, b in cells); s = min(b[1] for _, b in cells)
        e = max(b[2] for _, b in cells); n = max(b[3] for _, b in cells)
        self.assertLessEqual((w, s), (uk.UK[0], uk.UK[1])); self.assertGreaterEqual((e, n), (uk.UK[2], uk.UK[3]))
        stockport = [c for c, b in cells if b[0] <= -2.157 < b[2] and b[1] <= 53.409 < b[3]]
        self.assertEqual(len(stockport), 1)

    def test_shards_partition_the_grid(self):
        seen = []
        for i in range(16):
            seen += [c for c, _ in uk.shard_cells(i, 16)]
        self.assertEqual(sorted(seen), sorted(c for c, _ in uk.base_cells()))

    def test_extracts_run_in_small_batches(self):
        cells = uk.shard_cells(0, 16)
        groups = uk.batches(cells)
        self.assertTrue(all(len(g) <= uk.EXTRACT_BATCH for g in groups))
        self.assertEqual([c for g in groups for c in g], cells)

    def test_depth_and_memory_retry_limit(self):
        self.assertEqual(uk.depth_of("uk-03-04"), 0)
        self.assertEqual(uk.depth_of("uk-03-04-2-1"), 2)
        self.assertGreater(uk.RETRY_DEPTH, uk.MAX_DEPTH)

    def test_leaf_bbox_cannot_be_read_as_an_option(self):
        # Western cells start with "-"; passed as "--bbox -2.2,..." argparse reads it as an option.
        src = Path(uk.__file__).read_text()
        self.assertIn('"--bbox=" + bbox_text(lbox)', src)

    def test_quarters_tile_the_parent(self):
        parts = uk.quarters("uk-01-02", (-2.25, 53.15, -1.75, 53.45))
        self.assertEqual([p for p, _ in parts], ["uk-01-02-0", "uk-01-02-1", "uk-01-02-2", "uk-01-02-3"])
        area = sum((b[2] - b[0]) * (b[3] - b[1]) for _, b in parts)
        self.assertAlmostEqual(area, 0.5 * 0.3)

    def test_plan_skips_sea_and_splits_dense_cells(self):
        def decide(clip, depth):
            name = clip.name.split(".")[0]
            if name == "uk-00-00-1": return "skip"
            if depth == 0 or name == "uk-00-00-0": return "split"
            return "build"
        def fake_extract(src, parts, folder):
            folder.mkdir(parents=True, exist_ok=True)
            return {pid: folder / (pid + ".osm.pbf") for pid, _ in parts}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(uk, "multi_extract", fake_extract):
            leaves = uk.plan("uk-00-00", (0, 0, .5, .3), Path(d, "uk-00-00.osm.pbf"), Path(d), 0, decide)
        ids = [l[0] for l in leaves]
        self.assertNotIn("uk-00-00-1", ids)
        self.assertEqual(ids, ["uk-00-00-0-0", "uk-00-00-0-1", "uk-00-00-0-2", "uk-00-00-0-3", "uk-00-00-2", "uk-00-00-3"])
        for lid, _, _ in leaves:
            self.assertRegex(lid, r"^[a-z0-9-]{1,64}$")


class BuildKeepsLeafClipTests(unittest.TestCase):
    """Regression (4 Dec 2026 daily refresh): a cell that needs no splitting is itself the leaf to build; its
    extract must still exist when the pack is built, or osmium fails and the shard is rejected."""
    def test_unsplit_cell_clip_exists_when_its_pack_is_built(self):
        seen = {}
        def fake_extract(src, cells, folder):
            folder.mkdir(parents=True, exist_ok=True)
            out = {}
            for cid, _ in cells:
                f = folder / (cid + ".osm.pbf"); f.write_bytes(b"x"); out[cid] = f
            return out
        def fake_leaf(leaf, lbox, lclip, work, args):
            seen[leaf] = Path(lclip).exists()
            return "ok", {"id": leaf}
        with tempfile.TemporaryDirectory() as d:
            args = mock.Mock(out=d, shard=0, shards=1000, pbf="x", hints=None)
            with mock.patch.object(uk, "multi_extract", fake_extract), \
                 mock.patch.object(uk, "osmium_decide", lambda clip, depth: "build"), \
                 mock.patch.object(uk, "build_leaf", fake_leaf), \
                 mock.patch.object(uk, "shard_cells", lambda shard, shards: [("uk-11-01", (-2.75, 50.15, -2.25, 50.45))]):
                uk.build(args)
        self.assertEqual({"uk-11-01": True}, seen)


if __name__ == "__main__":
    unittest.main()


class LearnedSplitTests(unittest.TestCase):
    def test_missing_hints_file_means_none(self):
        import uk_region_packs as uk
        self.assertEqual(uk.load_hints("/nonexistent/hints.json"), set())

    def test_hints_round_trip(self):
        import json, tempfile, uk_region_packs as uk
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"splitLeaves": ["uk-1-2-0", "uk-1-2-0-1"]}, f)
        self.assertEqual(uk.load_hints(f.name), {"uk-1-2-0", "uk-1-2-0-1"})

    def test_merge_is_union_and_sorted(self):
        import uk_region_packs as uk
        self.assertEqual(uk.merge_hints({"b"}, {"a", "b"}), ["a", "b"])

    def test_depth_counts_split_levels(self):
        import uk_region_packs as uk
        self.assertEqual(uk.depth_of("uk-1-2"), 0)
        self.assertEqual(uk.depth_of("uk-1-2-0-1"), 2)
