"""Local offline maintenance; errors are fixed summaries, never raw secret data."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from app.config import Settings
from app import maintenance as ops
from app.local_runtime import RuntimeBusy
from app.probes.errors import ProbeError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--attachments', type=Path, required=True)
    parser.add_argument('--model', type=Path, default=Path(__file__).resolve().parents[1] / 'data/models/bge-small-zh-v1.5')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('inspect')
    commands.add_parser('backup').add_argument('--output', type=Path, required=True)
    restore = commands.add_parser('restore')
    restore.add_argument('--bundle', type=Path, required=True)
    restore.add_argument('--output', type=Path, required=True)
    for name in ('register-demo', 'cleanup'):
        command = commands.add_parser(name)
        command.add_argument('--conversation', action='append', required=True)
        if name == 'cleanup':
            command.add_argument('--apply-plan', help='Exact SHA256 from a reviewed dry-run; omit for preview')
    args = parser.parse_args()
    settings = Settings(_env_file=None, database_path=args.database, attachments_dir=args.attachments, embedding_model_path=args.model)
    try:
        if args.command == 'inspect': result = ops.inspect(settings)
        elif args.command == 'backup': result = ops.backup(settings, args.output)
        elif args.command == 'restore': result = ops.restore(args.bundle, args.output, args.model)
        elif args.command == 'register-demo': result = ops.register_demo(settings, args.conversation)
        else: result = ops.cleanup(settings, args.conversation, args.apply_plan)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (ops.MaintenanceError, RuntimeBusy, ProbeError) as exc:
        print(json.dumps({'passed': False, 'error': getattr(exc, 'code', str(exc)), 'cloud_calls': 0}))
    except PermissionError:
        print(json.dumps({'passed': False, 'error': 'filesystem_permission_denied', 'cloud_calls': 0}))
    except Exception:
        print(json.dumps({'passed': False, 'error': 'maintenance_failed_check_paths_and_bundle', 'cloud_calls': 0}))
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
