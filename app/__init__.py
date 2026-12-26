from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

# Import models so Flask-Migrate sees them in db.metadata.
from . import models as models
from .config import Config
from .extensions import register_extensions
from .routers import register_blueprints


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config())

    # Trust forwarded client addresses only from the configured number of proxies.
    if proxy_count := app.config["TRUSTED_PROXY_COUNT"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxy_count, x_proto=0)

    register_extensions(app)
    register_blueprints(app)

    return app
