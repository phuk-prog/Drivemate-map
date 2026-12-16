"""Routing-pack integrity helpers retained from the retired journey audit.

No test corpus, route search, benchmark, workflow or audit runner.
"""
import hashlib
from pathlib import Path

FORMAT = "drivemate-uk-routing-v1"


class VerificationError(RuntimeError):
    pass


def sha_file(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(8*1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()


def check_manifest(data):
    if data.get("format")!=FORMAT or data.get("licence")!="ODbL-1.0":
        raise VerificationError("Wrong format/licence")
    if not data.get("source_tag","").startswith("uk-map-"):
        raise VerificationError("Unpinned UK source tag")
    for key in ("source_sha256","builder_sha256","database_sha256","gzip_sha256"):
        value=data.get(key,"")
        if not isinstance(value,str) or len(value)!=64 or any(c not in "0123456789abcdef" for c in value):
            raise VerificationError("Bad SHA-256 field: "+key)
    raw=data.get("database_bytes")
    gz=data.get("gzip_bytes")
    if not isinstance(raw,int) or raw<1024 or not isinstance(gz,int) or gz<100:
        raise VerificationError("Invalid UK graph sizes")
    parts=data.get("parts")
    if not isinstance(parts,list) or not 1<=len(parts)<=100:
        raise VerificationError("Wrong routing part list")
    total=0
    for index,part in enumerate(parts):
        if part.get("name")!=f"uk-routing.sqlite.gz.part-{index:03d}":
            raise VerificationError("Missing/reordered routing part")
        if not isinstance(part.get("bytes"),int) or not 0<part["bytes"]<=850_000_000:
            raise VerificationError("Invalid part size")
        sha=part.get("sha256","")
        if len(sha)!=64 or any(c not in "0123456789abcdef" for c in sha):
            raise VerificationError("Invalid part SHA-256")
        total+=part["bytes"]
    if total!=gz:
        raise VerificationError("Routing parts do not sum to compressed length")
    return parts
