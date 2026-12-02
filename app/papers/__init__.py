from flask import Blueprint


papers = Blueprint("papers", __name__, url_prefix="/papers")

from app.papers import routes
