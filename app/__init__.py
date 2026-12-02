import os

from flask import Flask
from sqlalchemy import inspect
from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import generate_password_hash

from app.extensions import csrf, db, login_manager


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object("config.Config")
    if test_config:
        app.config.update(test_config)

    if not app.config.get("SECRET_KEY"):
        raise RuntimeError(
            "Set EXAMSPHERE_SECRET_KEY before starting ExamSphere."
        )

    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "info"
    csrf.init_app(app)

    from app import models
    from app.auth import auth
    from app.admin import admin
    from app.examiner import examiner
    from app.papers import papers
    from app.student import student

    app.register_blueprint(auth)
    app.register_blueprint(admin)
    app.register_blueprint(examiner)
    app.register_blueprint(papers)
    app.register_blueprint(student)

    with app.app_context():
        db.create_all()
        add_missing_examination_columns()
        create_admin_account(app.config, models.User)

    return app


def add_missing_examination_columns():
    columns = {
        column["name"] for column in inspect(db.engine).get_columns("examination")
    }
    new_columns = {
        "duration_minutes": "INTEGER NOT NULL DEFAULT 30",
        "total_marks": "FLOAT NOT NULL DEFAULT 100",
        "question_paper_releases_at": "DATETIME",
    }
    with db.engine.begin() as connection:
        for column_name, column_definition in new_columns.items():
            if column_name not in columns:
                connection.exec_driver_sql(
                    f"ALTER TABLE examination ADD COLUMN "
                    f"{column_name} {column_definition}"
                )


def create_admin_account(config, user_model):
    username = config.get("ADMIN_USERNAME")
    email = config.get("ADMIN_EMAIL")
    password = config.get("ADMIN_PASSWORD")
    if username:
        username = username.strip()
    if email:
        email = email.strip().lower()

    if not username or not email or not password:
        raise RuntimeError(
            "Set EXAMSPHERE_ADMIN_USERNAME, EXAMSPHERE_ADMIN_EMAIL, and "
            "EXAMSPHERE_ADMIN_PASSWORD before starting ExamSphere."
        )
    if len(password) < 12:
        raise RuntimeError(
            "The configured admin password must be at least 12 characters."
        )

    existing_users = user_model.query.filter(
        or_(user_model.username == username, user_model.email == email)
    ).all()
    if existing_users:
        if (
            len(existing_users) == 1
            and existing_users[0].username == username
            and existing_users[0].email == email
            and existing_users[0].role == "admin"
        ):
            return
        raise RuntimeError(
            "The configured admin username or email is already assigned to "
            "a different account."
        )

    admin = user_model(username=username, email=email, role="admin")
    admin.set_password(password)
    db.session.add(admin)
    try:
        db.session.commit()
    except SQLAlchemyError as error:
        db.session.rollback()
        raise RuntimeError("Could not create the configured admin account.") from error
