#!/usr/bin/env python3
"""Build, sign and verify the DriveMate map catalog that phones follow.

The catalog says which display-tile release and which UK region packs are current, with the exact size and
SHA-256 of every file. It is signed with ECDSA P-256 / SHA-256 (DER signature, base64 in catalog.json.sig),
which every Android version DriveMate supports can check. The phone only trusts a catalog whose signature
matches the public key built into the app, and then still checks every download against the catalog hashes.

  map_catalog.py build --tiles-tag T --tiles-asset A --tiles-bytes N --tiles-sha256 S \\
                       --source-tag U --source-sha256 V --regions-tag R --entries DIR --out catalog.json
  map_catalog.py sign   --key private.pem catalog.json      # writes catalog.json.sig
  map_catalog.py verify --public public.pem catalog.json    # exit 1 when the signature is wrong
  map_catalog.py keygen --out DIR                            # new key pair (keep the private one secret)
"""
import argparse, base64, datetime, json, re, sys
from pathlib import Path

FORMAT = "drivemate-map-catalog-v1"
SHA = re.compile(r"[0-9a-f]{64}")
TAG = re.compile(r"[A-Za-z0-9._-]{1,100}")
MAX_REGIONS = 5000


def _crypto():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    return hashes, serialization, ec


def check(catalog):
    """Raise ValueError unless the catalog is well formed (the same rules the phone applies)."""
    if catalog.get("format") != FORMAT:
        raise ValueError("Unknown catalog format")
    t = catalog.get("tiles") or {}
    if not TAG.fullmatch(str(t.get("tag", ""))) or not SHA.fullmatch(str(t.get("sha256", ""))):
        raise ValueError("Invalid tiles entry")
    if not isinstance(t.get("bytes"), int) or not 0 < t["bytes"] < 8_000_000_000:
        raise ValueError("Invalid tiles size")
    src = catalog.get("source") or {}
    if not TAG.fullmatch(str(src.get("tag", ""))) or not SHA.fullmatch(str(src.get("sha256", ""))):
        raise ValueError("Invalid source")
    timestamp=src.get("timestamp")
    if timestamp is not None:
        if not isinstance(timestamp,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z",timestamp):raise ValueError("Invalid source timestamp")
        try:datetime.datetime.fromisoformat(timestamp.replace("Z","+00:00"))
        except ValueError:raise ValueError("Invalid source timestamp")
    regions = catalog.get("regions")
    if not isinstance(regions, list) or len(regions) > MAX_REGIONS:
        raise ValueError("Invalid regions")
    seen = set()
    for r in regions:
        if not re.fullmatch(r"[a-z0-9-]{1,64}", str(r.get("id", ""))) or r["id"] in seen:
            raise ValueError("Invalid or repeated region id")
        seen.add(r["id"])
        if r.get("parentSourceSha256") != src["sha256"]:
            raise ValueError("Region %s is from another source" % r["id"])
        if not SHA.fullmatch(str(r.get("sha256", ""))) or not SHA.fullmatch(str(r.get("manifestSha256", ""))):
            raise ValueError("Invalid region hash")
        if not re.fullmatch(r"dmregion-[A-Za-z0-9._-]+", str(r.get("tag", ""))) or r.get("asset") != r["id"] + ".zip":
            raise ValueError("Invalid region asset")
        w, s, e, n = r.get("bounds") or (0, 0, 0, 0)
        if not (-9 <= w < e <= 3 and 49 <= s < n <= 61 and e - w <= .5 and n - s <= .3):
            raise ValueError("Invalid region bounds")
        if r.get("roadValidated") is not False:
            raise ValueError("Region packs are candidate data")
    return catalog


def build(a):
    entries = []
    folder = Path(a.entries)
    for f in sorted(folder.glob("*-catalog-entry.json")):
        entries.append(json.loads(f.read_text()))
    for f in sorted(folder.glob("shard-*.json")):
        report=json.loads(f.read_text())
        if report.get("failures") or ("complete" in report and report["complete"] is not True):
            raise ValueError("Cannot publish an incomplete shard checkpoint")
        entries += report.get("entries", [])
    by_id = {e["id"]: e for e in entries}
    if a.previous and Path(a.previous).is_file():
        # A partial run keeps the packs it did not rebuild, as long as they are from this same OSM source.
        prev = json.loads(Path(a.previous).read_text())
        for r in prev.get("regions", []):
            if r.get("parentSourceSha256") == a.source_sha256 and r["id"] not in by_id:
                by_id[r["id"]] = r
    catalog = {
        "format": FORMAT,
        "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": {"tag": a.source_tag, "sha256": a.source_sha256},
        "tiles": {"tag": a.tiles_tag, "asset": a.tiles_asset, "bytes": int(a.tiles_bytes), "sha256": a.tiles_sha256},
        "regionsTag": a.regions_tag,
        "regions": [by_id[k] for k in sorted(by_id)],
    }
    if getattr(a,"source_timestamp",None):catalog["source"]["timestamp"]=a.source_timestamp
    check(catalog)
    raw = json.dumps(catalog, indent=1, sort_keys=True).encode() + b"\n"
    Path(a.out).write_bytes(raw)
    print("Catalog: %d regions, tiles %s" % (len(catalog["regions"]), a.tiles_tag), flush=True)


def normalise_pem(raw):
    """Rebuild a PEM private key pasted through a phone or web form: surrounding quotes or spaces, Windows
    line ends, literal \\n, or the whole key on one line all become the standard 64-column layout."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    text = text.strip().strip('"').strip("'").replace("\\n", "\n").replace("\r", "")
    m = re.search(r"-----BEGIN ([A-Z ]+)-----(.*?)-----END \1-----", text, re.S)
    if not m and re.fullmatch(r"[A-Za-z0-9+/=\s]{100,}", text):
        # Only the base64 lines were pasted, without the BEGIN/END lines: that is the PKCS#8 body.
        m = re.match(r"(PRIVATE KEY)(.*)", "PRIVATE KEY" + text, re.S)
    if not m:
        raise ValueError("Signing key has no -----BEGIN ...----- / -----END ...----- lines "
                         "(%d characters, %d lines)" % (len(text), text.count("\n") + 1))
    label, body = m.group(1), re.sub(r"\s+", "", m.group(2))
    if not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", body):
        raise ValueError("Signing key body is not base64 (%d characters)" % len(body))
    lines = [body[i:i + 64] for i in range(0, len(body), 64)]
    return ("-----BEGIN %s-----\n%s\n-----END %s-----\n" % (label, "\n".join(lines), label)).encode()


def sign_bytes(data, private_pem):
    hashes, serialization, ec = _crypto()
    key = serialization.load_pem_private_key(normalise_pem(private_pem), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise ValueError("Signing key must be ECDSA P-256")
    return base64.b64encode(key.sign(data, ec.ECDSA(hashes.SHA256()))).decode() + "\n"


def verify_bytes(data, signature_b64, public_pem):
    hashes, serialization, ec = _crypto()
    from cryptography.exceptions import InvalidSignature
    key = serialization.load_pem_public_key(public_pem)
    try:
        key.verify(base64.b64decode(signature_b64.strip()), data, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError):
        return False


def keygen(out):
    hashes, serialization, ec = _crypto()
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    (out / "map-catalog-private.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    pub = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    (out / "map-catalog-public.pem").write_bytes(key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    print(base64.b64encode(pub).decode())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    for k in ("--tiles-tag", "--tiles-asset", "--tiles-bytes", "--tiles-sha256", "--source-tag",
              "--source-sha256", "--regions-tag", "--entries", "--out"):
        b.add_argument(k, required=True)
    b.add_argument("--source-timestamp",help="Actual source replication timestamp in UTC; omit if unknown")
    b.add_argument("--previous", help="catalog.json of the last publish (kept for sections not rebuilt now)")
    s = sub.add_parser("sign"); s.add_argument("--key", required=True); s.add_argument("catalog")
    v = sub.add_parser("verify"); v.add_argument("--public", required=True); v.add_argument("catalog")
    k = sub.add_parser("keygen"); k.add_argument("--out", required=True)
    a = p.parse_args(argv)
    if a.cmd == "build":
        build(a)
    elif a.cmd == "sign":
        data = Path(a.catalog).read_bytes(); check(json.loads(data))
        Path(a.catalog + ".sig").write_text(sign_bytes(data, Path(a.key).read_bytes()))
    elif a.cmd == "verify":
        ok = verify_bytes(Path(a.catalog).read_bytes(), Path(a.catalog + ".sig").read_text(), Path(a.public).read_bytes())
        print("Signature OK" if ok else "Signature INVALID"); sys.exit(0 if ok else 1)
    else:
        keygen(a.out)


if __name__ == "__main__":
    main()
