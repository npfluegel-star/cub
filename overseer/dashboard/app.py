from pathlib import Path
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from .routes import register_routes

_TEMPLATES_DIR = str(Path(__file__).parent / "templates")


def create_app(db_path: str) -> FastAPI:
    app = FastAPI()
    app.state.db_path = db_path
    app.state.templates = Jinja2Templates(directory=_TEMPLATES_DIR)
    register_routes(app)
    return app
