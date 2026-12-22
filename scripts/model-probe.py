"""Run from the project root; JSON output deliberately excludes requests and responses."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.config import Settings
from app.probes.cloud import call_cloud, check_cloud_config, mock_probe
from app.probes.errors import ProbeError
from app.probes.video import check_video_config
from app.probes.local_model import encode_local, import_model, prepare_model, read_manifest, sha256


def main() -> int:
    parser = argparse.ArgumentParser(description="衣答 step 02：独立工程探针，不启动应用能力")
    sub = parser.add_subparsers(dest="command", required=True)
    cloud = sub.add_parser("cloud")
    cloud.add_argument("mode", choices=["text", "vision"])
    selection = cloud.add_mutually_exclusive_group(required=True)
    selection.add_argument("--mock", action="store_true")
    selection.add_argument("--check", action="store_true", help="Check local cloud routing configuration without network")
    selection.add_argument("--real", action="store_true")
    cloud.add_argument("--image", type=Path, default=ROOT / "tests/fixtures/garment-probe.png")
    video = sub.add_parser("video", help="Check DeepSeek keyframe routing locally; no video decoding or API calls")
    video.add_argument("--check", action="store_true", required=True)
    for name in ["local", "verify-model", "prepare-model", "import-model"]:
        command = sub.add_parser(name)
        command.add_argument("--model-dir", type=Path, default=ROOT / "data/models/bge-small-zh-v1.5")
        if name == "prepare-model":
            command.add_argument("--revision", required=True, help="40-character immutable publisher commit SHA")
        if name == "import-model":
            command.add_argument("--source", type=Path, required=True)
            command.add_argument("--manifest-sha256", required=True, help="Fingerprint obtained through a trusted channel")
    args = parser.parse_args()
    try:
        if args.command == "cloud":
            if args.mock:
                result = mock_probe(args.mode, args.image)
            elif args.check:
                result = check_cloud_config(args.mode, Settings())
            else:
                result = call_cloud(args.mode, Settings(), real=args.real, image=args.image)
        elif args.command == "video":
            result = check_video_config(Settings())
        elif args.command == "local":
            result = encode_local(args.model_dir)
        elif args.command == "prepare-model":
            result = prepare_model(args.model_dir, args.revision)
        elif args.command == "import-model":
            result = import_model(args.source, args.model_dir, args.manifest_sha256)
        else:
            manifest = read_manifest(args.model_dir)
            result = {"status": "verified", "revision": manifest["revision"],
                      "manifest_sha256": sha256(args.model_dir / "manifest.json"), "inference_executed": False}
    except ProbeError as exc:
        result = {"status": "failed", "error": exc.code}
        code = 2
    except Exception:
        # Configuration validation / local IO errors must not leak configuration values.
        result = {"status": "failed", "error": "probe_configuration_or_io_error"}
        code = 2
    else:
        code = 0
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
