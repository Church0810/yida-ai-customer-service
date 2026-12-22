"""One local Uvicorn process with file-controlled graceful shutdown."""
import argparse
import os
from pathlib import Path
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))


def load_settings(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8010)
    parser.add_argument('--database', type=Path)
    parser.add_argument('--attachments', type=Path)
    parser.add_argument('--clean', action='store_true')
    parser.add_argument('--allow-cloud', action='store_true',
                        help='Allow CLOUD_CALLS_ENABLED configuration; may incur model charges.')
    parser.add_argument('--stop-file', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.clean and not (args.database and args.attachments):
        parser.error('--clean requires explicit --database and --attachments')
    if args.database: os.environ['DATABASE_PATH'] = str(args.database.resolve())
    if args.attachments: os.environ['ATTACHMENTS_DIR'] = str(args.attachments.resolve())
    from app.config import Settings
    options = {'app_port': args.port,
               'allowed_origins': [f'http://127.0.0.1:{args.port}', f'http://localhost:{args.port}']}
    if not args.allow_cloud:
        options['cloud_calls_enabled'] = False
    if args.clean: options.update(_env_file=None, text_api_key=None, deepseek_api_key=None, text_model=None, deepseek_vision_model=None)
    settings = Settings(**options)
    return args, settings


def main():
    args, settings = load_settings()
    if not (settings.frontend_dist / 'index.html').is_file():
        raise SystemExit('frontend_build_missing_run_npm_build')
    from app.main import create_app
    import uvicorn
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=args.port, workers=1, log_level='warning'))
    done = threading.Event()
    def watch():
        while not done.wait(.2):
            if args.stop_file.exists():
                server.should_exit = True
                break
    worker = threading.Thread(target=watch, daemon=True); worker.start()
    try: server.run()
    finally:
        done.set(); worker.join(1)
        app.state.database.close()
        args.stop_file.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
