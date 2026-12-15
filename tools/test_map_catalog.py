import json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import map_catalog

SRC = "a" * 64


def entry(rid, w=-2.2, s=53.3):
    return {"id": rid, "tag": "dmregion-uk-1", "asset": rid + ".zip", "bytes": 10, "sha256": "b" * 64,
            "manifestSha256": "c" * 64, "parentSourceSha256": SRC, "bounds": [w, s, w + .496, s + .296],
            "roadValidated": False}


class MapCatalogTest(unittest.TestCase):
    def build(self, folder, entries):
        Path(folder, "shard-00.json").write_text(json.dumps({"entries": entries, "failures": []}))
        out = Path(folder, "catalog.json")
        map_catalog.main(["build", "--tiles-tag", "tiles-20261201T0100Z", "--tiles-asset", "uk.pmtiles",
                          "--tiles-bytes", "1872336554", "--tiles-sha256", "d" * 64, "--source-tag", "uk-map-x",
                          "--source-sha256", SRC, "--regions-tag", "dmregion-uk-1", "--entries", folder, "--out", str(out)])
        return out

    def test_build_sign_verify_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            out = self.build(d, [entry("uk-12-11"), entry("uk-12-10")])
            cat = json.loads(out.read_text())
            self.assertEqual([r["id"] for r in cat["regions"]], ["uk-12-10", "uk-12-11"])
            map_catalog.keygen(Path(d, "keys"))
            priv = Path(d, "keys", "map-catalog-private.pem").read_bytes()
            pub = Path(d, "keys", "map-catalog-public.pem").read_bytes()
            sig = map_catalog.sign_bytes(out.read_bytes(), priv)
            self.assertTrue(map_catalog.verify_bytes(out.read_bytes(), sig, pub))
            self.assertFalse(map_catalog.verify_bytes(out.read_bytes().replace(b"1872336554", b"1872336555"), sig, pub))

    def test_signs_with_a_key_pasted_on_one_line_or_with_crlf(self):
        with tempfile.TemporaryDirectory() as d:
            map_catalog.keygen(Path(d))
            pem = Path(d, "map-catalog-private.pem").read_text()
            pub = Path(d, "map-catalog-public.pem").read_bytes()
            for pasted in (pem.replace("\n", " "), pem.replace("\n", "\r\n"), '"' + pem.replace("\n", "\\n") + '"', "  " + pem + "\n\n"):
                sig = map_catalog.sign_bytes(b"catalog", pasted.encode())
                self.assertTrue(map_catalog.verify_bytes(b"catalog", sig, pub))
            body = "\n".join(l for l in pem.splitlines() if l and not l.startswith("-----"))
            self.assertEqual(len(body), 186)              # what a phone paste of just the key lines looks like
            self.assertTrue(map_catalog.verify_bytes(b"catalog", map_catalog.sign_bytes(b"catalog", body.encode()), pub))
            with self.assertRaises(ValueError):
                map_catalog.sign_bytes(b"catalog", b"not a key")

    def test_rejects_region_from_another_source(self):
        bad = entry("uk-01-01"); bad["parentSourceSha256"] = "e" * 64
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            self.build(d, [bad])

    def kept(self, rid="uk-01-01"):
        e = entry(rid); e["parentSourceSha256"] = "e" * 64
        e.update(verifiedForSourceSha256=SRC, cellId="uk-01-01", cellContentSha256="f" * 64)
        return e

    def test_accepts_unchanged_pack_verified_for_the_new_source(self):
        with tempfile.TemporaryDirectory() as d:
            cat = json.loads(self.build(d, [self.kept(), entry("uk-02-02")]).read_text())
        self.assertEqual(len(cat["regions"]), 2)

    def test_rejects_kept_pack_without_fingerprint_or_for_other_source(self):
        no_fp = self.kept(); del no_fp["cellContentSha256"]
        other = self.kept(); other["verifiedForSourceSha256"] = "9" * 64
        for bad in (no_fp, other):
            with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
                self.build(d, [bad])

    def test_partial_run_keeps_previous_pack_verified_for_this_source(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "prev.json").write_text(json.dumps({"regions": [self.kept("uk-01-01")]}))
            Path(d, "shard-00.json").write_text(json.dumps({"entries": [entry("uk-02-02")]}))
            out = Path(d, "catalog.json")
            map_catalog.main(["build", "--tiles-tag", "tiles-20261201T0100Z", "--tiles-asset", "uk.pmtiles",
                              "--tiles-bytes", "1872336554", "--tiles-sha256", "d" * 64, "--source-tag", "uk-map-x",
                              "--source-sha256", SRC, "--regions-tag", "dmregion-uk-1", "--entries", d, "--out", str(out),
                              "--previous", str(Path(d, "prev.json"))])
            ids = [r["id"] for r in json.loads(out.read_text())["regions"]]
        self.assertEqual(ids, ["uk-01-01", "uk-02-02"])

    def test_rejects_oversized_or_validated_regions(self):
        big = entry("uk-01-01"); big["bounds"] = [-2.2, 53.3, -1.0, 53.6]
        ok = entry("uk-01-02"); ok["roadValidated"] = True
        for bad in (big, ok):
            with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
                self.build(d, [bad])


if __name__ == "__main__":
    unittest.main()
