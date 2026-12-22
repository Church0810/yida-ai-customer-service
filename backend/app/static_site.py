"""Only known SPA entry points and compiled assets are public."""
from pathlib import Path
from fastapi import HTTPException
from fastapi.responses import FileResponse, RedirectResponse

SPA_PATHS = ('/chat', '/admin/login', '/admin/knowledge', '/admin/conversations', '/admin/workbench', '/admin/settings','/admin/metrics','/admin/trace','/admin/orders','/admin/refunds','/admin/inventory','/admin/customers')


def install_site(app, directory: Path):
    root = directory.resolve()

    def entry():
        index = root / 'index.html'
        if not index.is_file() or index.is_symlink():
            raise HTTPException(503, 'frontend_build_missing_run_npm_build')
        return FileResponse(index, headers={'Cache-Control': 'no-store'})

    app.add_api_route('/', lambda: RedirectResponse('/chat'), methods=['GET', 'HEAD'], include_in_schema=False)
    for path in SPA_PATHS:
        app.add_api_route(path, entry, methods=['GET', 'HEAD'], include_in_schema=False)

    @app.api_route('/assets/{name:path}', methods=['GET', 'HEAD'], include_in_schema=False)
    def asset(name: str):
        # Do not mount the project, attachments, or an arbitrary dist file tree.
        if not name or '\\' in name or any(part.startswith('.') for part in name.split('/')):
            raise HTTPException(404, 'asset_not_found')
        target = (root / 'assets' / name).resolve()
        if not target.is_relative_to(root / 'assets') or not target.is_file():
            raise HTTPException(404, 'asset_not_found')
        # Windows registry may map .js to text/plain, which browsers reject for
        # ES modules even when HTTP is 200. Do not use the host registry here.
        media = {'.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
                 '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.wasm': 'application/wasm'}.get(target.suffix.lower())
        return FileResponse(target, media_type=media or 'application/octet-stream',
                            headers={'Cache-Control': 'public, max-age=31536000, immutable', 'X-Content-Type-Options': 'nosniff'})
