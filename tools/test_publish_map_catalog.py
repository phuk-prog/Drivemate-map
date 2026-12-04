import io
import json
from contextlib import redirect_stdout
import subprocess
import unittest
from unittest.mock import Mock, call

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

import map_catalog
from publish_map_catalog import NAMES, publish, read_pair


class MemoryFile:
    def __init__(self, files, name):
        self.files, self.name = files, name

    def open(self, mode):
        if mode != "rb":
            raise ValueError(f"Unexpected mode: {mode}")
        return io.BytesIO(self.files[self.name])

    def write_bytes(self, data):
        self.files[self.name] = data


class MemoryDirectory:
    def __init__(self, name):
        self.name, self.files = name, {}

    def __truediv__(self, name):
        return MemoryFile(self.files, name)


class CatalogPublicationTest(unittest.TestCase):
    def setUp(self):
        key = ec.generate_private_key(ec.SECP256R1())
        self.private_key = key.private_bytes(serialization.Encoding.PEM,
                                             serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption())
        self.public_key = key.public_key().public_bytes(serialization.Encoding.PEM,
                                                        serialization.PublicFormat.SubjectPublicKeyInfo)
        self.prior_dir, self.prior = self.pair("prior", 1)
        self.candidate_dir, self.candidate = self.pair("candidate", 2)
        self.external_dir, self.external = self.pair("external", 3)
        self.upload = Mock()
        self.sleep = Mock()

    def pair(self, name, stamp, asset="united-kingdom.pmtiles"):
        target = MemoryDirectory(name)
        raw = json.dumps({
            "format": map_catalog.FORMAT,
            "source": {"tag": "source", "sha256": "a" * 64},
            "tiles": {"tag": f"tiles-2026120{stamp}T1314Z", "asset": asset,
                      "sha256": "b" * 64, "bytes": 1_800_000_000},
            "regions": [],
        }).encode()
        signature = map_catalog.sign_bytes(raw, self.private_key).encode()
        for file, data in zip(NAMES, (raw, signature)):
            (target / file).write_bytes(data)
        return target, (raw, signature)

    def publish(self, observations):
        reader = Mock(side_effect=observations)
        with redirect_stdout(io.StringIO()):
            publish(self.prior_dir, self.candidate_dir, self.public_key, reader, self.upload, self.sleep)
        return reader

    def test_delayed_candidate_is_verified_after_replacement(self):
        reader = self.publish([self.prior, self.prior, self.candidate])
        self.upload.assert_called_once_with(self.candidate_dir)
        self.assertEqual(reader.call_count, 3)

    def test_nonzero_upload_result_with_verified_candidate_is_success(self):
        self.upload.side_effect = subprocess.CalledProcessError(1, "gh")
        self.publish([self.prior, self.candidate])
        self.upload.assert_called_once_with(self.candidate_dir)

    def test_partial_write_restores_prior_pair_once_and_reports_failure(self):
        with self.assertRaisesRegex(RuntimeError, "was restored and verified"):
            self.publish([self.prior, ValueError("bad signature"), OSError(), ValueError(), self.prior])
        self.assertEqual(self.upload.call_args_list, [call(self.candidate_dir), call(self.prior_dir)])

    def test_failed_rollback_cannot_enter_another_write_loop(self):
        with self.assertRaisesRegex(RuntimeError, "manual recovery"):
            self.publish([self.prior] + [OSError()] * 6)
        self.assertEqual(self.upload.call_args_list, [call(self.candidate_dir), call(self.prior_dir)])

    def test_unchanged_prior_pair_needs_no_rollback(self):
        with self.assertRaisesRegex(RuntimeError, "previous signed pair is still live"):
            self.publish([self.prior] * 4)
        self.upload.assert_called_once_with(self.candidate_dir)

    def test_invalid_backup_blocks_publication_without_network_observation(self):
        (self.prior_dir / "catalog.json.sig").write_bytes(self.candidate[1])
        with self.assertRaisesRegex(ValueError, "did not verify"):
            self.publish([])
        self.upload.assert_not_called()

    def test_changed_live_pair_before_upload_aborts_without_writing(self):
        with self.assertRaisesRegex(RuntimeError, "nothing was written"):
            self.publish([self.external])
        self.upload.assert_not_called()

    def test_different_valid_catalog_is_not_rolled_back(self):
        with self.assertRaisesRegex(RuntimeError, "refusing to overwrite"):
            self.publish([self.prior, self.external])
        self.upload.assert_called_once_with(self.candidate_dir)

    def test_signed_catalog_outside_android_contract_is_rejected(self):
        path, _ = self.pair("invalid-android-asset", 4, asset="other.pmtiles")
        with self.assertRaisesRegex(ValueError, "Android contract"):
            read_pair(path, self.public_key)
