"""Explicit publisher download, trusted-manifest import, and offline CPU encoding."""

from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import tempfile
from unittest.mock import patch

import httpx

from .errors import ProbeError

MODEL_ID = "BAAI/bge-small-zh-v1.5"
PREFIX = "为这个句子生成表示以用于检索相关文章："
SOURCE = "https://huggingface.co/BAAI/bge-small-zh-v1.5"
REQUIRED = {
    "config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json",
    "special_tokens_map.json", "vocab.txt", "modules.json", "sentence_bert_config.json",
    "1_Pooling/config.json", "README.md",
}
ALLOWED = REQUIRED | {"LICENSE", "LICENSE.txt"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(root: Path) -> dict:
    if not root.is_dir() or not (root / "manifest.json").is_file():
        raise ProbeError("local_model_missing")
    if root.is_symlink() or (root / "manifest.json").is_symlink():
        raise ProbeError("local_model_corrupt")
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if (manifest["schema"] != 1 or manifest["model_id"] != MODEL_ID
                or manifest["source"] != SOURCE or manifest["license"] != "mit"
                or not re.fullmatch(r"[a-f0-9]{40}", manifest["revision"])
                or manifest["dimensions"] != 512 or manifest["max_tokens"] != 512
                or manifest["query_prefix"] != PREFIX or manifest["normalized"] is not True):
            raise ValueError("invalid manifest metadata")
        files = manifest["files"]
        if not isinstance(files, dict) or not REQUIRED <= files.keys() or not files.keys() <= ALLOWED:
            raise ValueError("invalid manifest files")
        for name, entry in files.items():
            rel = PurePosixPath(name)
            if rel.is_absolute() or ".." in rel.parts or "\\" in name:
                raise ValueError("unsafe path")
            file = root.joinpath(*rel.parts)
            if any(p.is_symlink() for p in [file, *file.parents] if p != root.parent):
                raise ValueError("symlink")
            if (not re.fullmatch(r"[a-f0-9]{64}", entry["sha256"]) or type(entry["size"]) is not int
                    or entry["size"] <= 0 or not file.is_file() or file.stat().st_size != entry["size"]
                    or sha256(file) != entry["sha256"]):
                raise ValueError("integrity mismatch")
        actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
        if actual != set(files) | {"manifest.json"}:
            raise ValueError("unexpected model files")
        # Only standard, known SentenceTransformer modules may be loaded.
        modules = json.loads((root / "modules.json").read_text(encoding="utf-8"))
        standard_modules = [
            ("", "sentence_transformers.models.Transformer"),
            ("1_Pooling", "sentence_transformers.models.Pooling"),
        ]
        published_modules = standard_modules + [
            ("2_Normalize", "sentence_transformers.models.Normalize"),
        ]
        if [(m["path"], m["type"]) for m in modules] not in (standard_modules, published_modules):
            raise ValueError("unsupported modules")
        config = json.loads((root / "config.json").read_text(encoding="utf-8"))
        pool = json.loads((root / "1_Pooling/config.json").read_text(encoding="utf-8"))
        if (config.get("model_type") != "bert" or config.get("hidden_size") != 512 or config.get("auto_map")
                or pool.get("pooling_mode_cls_token") is not True
                or any(v is True for k, v in pool.items() if k.startswith("pooling_mode_") and k != "pooling_mode_cls_token")):
            raise ValueError("unexpected encoder configuration")
        return manifest
    except ProbeError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ProbeError("local_model_corrupt") from None


def import_model(source: Path, destination: Path, trusted_manifest_sha256: str) -> dict:
    if not re.fullmatch(r"[a-f0-9]{64}", trusted_manifest_sha256):
        raise ProbeError("manifest_trust_required")
    read_manifest(source)
    if sha256(source / "manifest.json") != trusted_manifest_sha256:
        raise ProbeError("manifest_untrusted")
    if destination.exists():
        raise ProbeError("destination_exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bge-import-", dir=destination.parent) as temporary:
        stage = Path(temporary) / "model"
        shutil.copytree(source, stage)
        manifest = read_manifest(stage)
        stage.rename(destination)
    return {"status": "prepared", "revision": manifest["revision"], "manifest_sha256": trusted_manifest_sha256}


def prepare_model(destination: Path, revision: str, *, transport: httpx.BaseTransport | None = None) -> dict:
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ProbeError("fixed_revision_required")
    if destination.exists():
        raise ProbeError("destination_exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.Client(timeout=httpx.Timeout(60, connect=12), follow_redirects=True, transport=transport) as client:
            response = client.get(f"https://huggingface.co/api/models/{MODEL_ID}/revision/{revision}?blobs=true")
            response.raise_for_status()
            metadata = response.json()
            if metadata.get("sha") != revision or metadata.get("cardData", {}).get("license") != "mit":
                raise ProbeError("publisher_metadata_invalid")
            siblings = {f["rfilename"]: f for f in metadata["siblings"]}
            if not REQUIRED <= siblings.keys():
                raise ProbeError("publisher_files_missing")
            with tempfile.TemporaryDirectory(prefix="bge-download-", dir=destination.parent) as temporary:
                stage = Path(temporary) / "model"
                stage.mkdir()
                entries = {}
                for name in sorted(ALLOWED & siblings.keys()):
                    target = stage / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with client.stream("GET", f"{SOURCE}/resolve/{revision}/{name}") as file_response:
                        file_response.raise_for_status()
                        with target.open("wb") as file:
                            for chunk in file_response.iter_bytes(1024 * 1024):
                                file.write(chunk)
                    info = siblings[name]
                    if target.stat().st_size != info["size"]:
                        raise ProbeError("download_integrity_failed")
                    lfs = info.get("lfs")
                    if lfs:
                        if sha256(target) != lfs["sha256"]:
                            raise ProbeError("download_integrity_failed")
                    else:
                        blob = target.read_bytes()
                        git_hash = hashlib.sha1(f"blob {len(blob)}\0".encode() + blob).hexdigest()
                        if git_hash != info["blobId"]:
                            raise ProbeError("download_integrity_failed")
                    entries[name] = {"size": target.stat().st_size, "sha256": sha256(target)}
                manifest = {
                    "schema": 1, "model_id": MODEL_ID, "source": SOURCE, "revision": revision,
                    "license": "mit", "dimensions": 512, "max_tokens": 512,
                    "query_prefix": PREFIX, "normalized": True, "files": entries,
                }
                (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
                read_manifest(stage)
                fingerprint = sha256(stage / "manifest.json")
                stage.rename(destination)
        return {"status": "prepared", "revision": revision, "manifest_sha256": fingerprint}
    except ProbeError:
        raise
    except httpx.TimeoutException:
        raise ProbeError("model_download_timeout") from None
    except httpx.HTTPError:
        raise ProbeError("model_download_failed") from None
    except (KeyError, TypeError, ValueError):
        raise ProbeError("publisher_metadata_invalid") from None


@contextmanager
def offline_network():
    """CLI-only process-wide guard: both libraries' offline flags and socket blocking."""
    flags = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
    def blocked(*args, **kwargs):
        raise ProbeError("offline_network_attempt")
    with patch.dict(os.environ, flags), patch.object(socket.socket, "connect", blocked), \
            patch.object(socket.socket, "connect_ex", blocked), patch.object(socket, "create_connection", blocked):
        yield


def encode_local(root: Path) -> dict:
    manifest = read_manifest(root)
    with offline_network():
        try:
            import numpy as np
            from sentence_transformers import SentenceTransformer
        except ImportError:
            raise ProbeError("local_runtime_missing") from None
        try:
            model = SentenceTransformer(str(root.resolve()), device="cpu", local_files_only=True,
                                        trust_remote_code=False, model_kwargs={"use_safetensors": True})
            model.max_seq_length = 512
            inputs = [PREFIX + "衣服尺码不合可以换货吗？", "尺码不合的换货需要核对已发布政策。"]
            if any(len(ids) > 512 for ids in model.tokenizer(inputs)["input_ids"]):
                raise ProbeError("local_input_too_long")
            vectors = model.encode(inputs, normalize_embeddings=True, convert_to_numpy=True,
                                   show_progress_bar=False, batch_size=2)
            norms = np.linalg.norm(vectors, axis=1)
            if vectors.shape != (2, 512) or not np.isfinite(vectors).all() or not np.allclose(norms, 1, atol=1e-5):
                raise ProbeError("local_vector_invalid")
            similarity = float(vectors[0] @ vectors[1])
            if not math.isfinite(similarity):
                raise ProbeError("local_vector_invalid")
        except ProbeError:
            raise
        except Exception:
            raise ProbeError("local_inference_failed") from None
    return {"status": "passed", "validation": "real_local_offline", "revision": manifest["revision"],
            "device": "cpu", "shape": [2, 512], "norms": norms.tolist(), "pair_cosine": similarity,
            "network_disabled": True, "retrieval_accuracy_evaluated": False}
