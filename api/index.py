import sys
from pathlib import Path

# Add project root directory to sys.path so modules like application, firms_service, and src are discoverable
root_dir = Path(__file__).resolve().parent.parent
if str(root_dir) not in sys.path:
    sys.path.insert(0, str(root_dir))

from application import app


class VercelPathFixer:
    """WSGI middleware to restore original requested path from Vercel rewrite headers."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        # When Vercel rewrites requests to /api/index.py, the client's actual path
        # is preserved in HTTP_X_MATCHED_PATH or HTTP_X_FORWARDED_URI
        forwarded_uri = (
            environ.get("HTTP_X_MATCHED_PATH")
            or environ.get("HTTP_X_FORWARDED_URI")
            or environ.get("HTTP_X_NOW_ROUTE_MATCHES")
        )
        if forwarded_uri and forwarded_uri != "/api/index.py":
            path_only = forwarded_uri.split("?")[0]
            environ["PATH_INFO"] = path_only

        return self.wsgi_app(environ, start_response)


# Wrap Flask's WSGI application with the Vercel path fixer middleware
app.wsgi_app = VercelPathFixer(app.wsgi_app)
