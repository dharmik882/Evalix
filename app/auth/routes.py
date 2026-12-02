import re

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from app.auth import auth
from app.extensions import db
from app.models import Course, ExaminerProfile, StudentProfile, User


def valid_email(email):
    return (
        len(email) <= 254
        and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) is not None
    )


@auth.route("/")
def home():
    if current_user.is_authenticated:
        return redirect(url_for("auth.dashboard"))
    return render_template("home.html")


@auth.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("auth.dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()

        if user is None or not user.is_active or not user.check_password(password):
            flash("Invalid email or password.", "danger")
        else:
            login_user(user)
            return redirect(url_for("auth.dashboard"))

    return render_template("auth/login.html")


@auth.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.home"))


@auth.route("/dashboard")
@login_required
def dashboard():
    dashboard_endpoints = {
        "admin": "admin.dashboard",
        "examiner": "examiner.dashboard",
        "student": "student.dashboard",
    }
    return redirect(url_for(dashboard_endpoints[current_user.role]))


@auth.route("/register/student", methods=["GET", "POST"])
def register_student():
    if current_user.is_authenticated:
        return redirect(url_for("auth.dashboard"))

    courses = Course.query.filter_by(is_active=True).order_by(Course.name).all()
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        student_id = request.form.get("student_id", "").strip()
        contact_number = request.form.get("contact_number", "").strip()
        course_id = request.form.get("course_id", type=int)
        course = db.session.get(Course, course_id) if course_id else None

        if not all(
            (full_name, email, password, confirm_password, student_id, contact_number)
        ):
            flash("Please complete all required fields.", "danger")
        elif (
            len(full_name) > 120
            or len(student_id) > 40
            or len(contact_number) > 30
        ):
            flash("One or more fields exceed the allowed length.", "danger")
        elif not valid_email(email):
            flash("Enter a valid email address.", "danger")
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "danger")
        elif password != confirm_password:
            flash("The passwords do not match.", "danger")
        elif course is None or not course.is_active:
            flash("Select an available course.", "danger")
        elif User.query.filter(
            or_(User.email == email, User.username == email)
        ).first():
            flash("That email address is already registered.", "danger")
        elif StudentProfile.query.filter_by(student_id=student_id).first():
            flash("That student ID is already registered.", "danger")
        else:
            user = User(email=email, username=email, role="student")
            user.set_password(password)
            user.student_profile = StudentProfile(
                full_name=full_name,
                student_id=student_id,
                course=course,
                contact_number=contact_number,
            )
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash(
                    "That email address or student ID is already registered.",
                    "danger",
                )
            else:
                flash("Registration complete. You can now sign in.", "success")
                return redirect(url_for("auth.login"))

    return render_template("auth/register_student.html", courses=courses)


@auth.route("/register/examiner", methods=["GET", "POST"])
def register_examiner():
    if current_user.is_authenticated:
        return redirect(url_for("auth.dashboard"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        department = request.form.get("department", "").strip()
        contact_number = request.form.get("contact_number", "").strip()

        if not all(
            (full_name, email, password, confirm_password, department, contact_number)
        ):
            flash("Please complete all required fields.", "danger")
        elif (
            len(full_name) > 120
            or len(department) > 120
            or len(contact_number) > 30
        ):
            flash("One or more fields exceed the allowed length.", "danger")
        elif not valid_email(email):
            flash("Enter a valid email address.", "danger")
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "danger")
        elif password != confirm_password:
            flash("The passwords do not match.", "danger")
        elif User.query.filter(
            or_(User.email == email, User.username == email)
        ).first():
            flash("That email address is already registered.", "danger")
        else:
            user = User(email=email, username=email, role="examiner")
            user.set_password(password)
            user.examiner_profile = ExaminerProfile(
                full_name=full_name,
                department=department,
                contact_number=contact_number,
                is_approved=False,
            )
            db.session.add(user)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash("That email address is already registered.", "danger")
            else:
                flash(
                    "Registration submitted. An administrator must approve your "
                    "account before you can access the examiner dashboard.",
                    "info",
                )
                return redirect(url_for("auth.login"))

    return render_template("auth/register_examiner.html")


@auth.route("/examiner/pending")
@login_required
def pending_approval():
    if current_user.role != "examiner":
        abort(403)
    return render_template("auth/pending_approval.html")
