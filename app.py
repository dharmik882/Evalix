import os
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import wraps
from zoneinfo import ZoneInfo

import click
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import (
    LoginManager,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import and_, or_
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from models import (
    Booking,
    Course,
    ExaminerProfile,
    Examination,
    ExaminationSlot,
    Evaluation,
    EvaluationDetail,
    RubricCriterion,
    StudentProfile,
    User,
    db,
)

IST = ZoneInfo("Asia/Kolkata")


def application_now():
    """Return the current application time as a naive IST datetime."""
    return datetime.now(timezone.utc).astimezone(IST).replace(tzinfo=None)


app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL", "sqlite:///evalix.db"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["QUESTION_PAPER_UPLOAD_FOLDER"] = os.path.join(
    app.root_path, "uploads", "question_papers"
)

secret_key = os.environ.get("SECRET_KEY")
if not secret_key:
    if os.environ.get("EVALIX_ENV", "development").lower() != "development":
        raise RuntimeError("Set the SECRET_KEY environment variable.")
    secret_key = "dev-only-change-this-secret-key"
app.config["SECRET_KEY"] = secret_key

csrf = CSRFProtect(app)

db.init_app(app)

login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.login_message = "Please log in to access that page."
login_manager.init_app(app)


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


def role_required(required_role, require_approved_examiner=False):
    def decorator(view_function):
        @login_required
        @wraps(view_function)
        def wrapped_view(*args, **kwargs):
            if current_user.role != required_role:
                abort(403)

            if require_approved_examiner:
                profile = current_user.examiner_profile
                if profile is None or not profile.is_approved:
                    abort(403)

            return view_function(*args, **kwargs)

        return wrapped_view

    return decorator


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()

        if user is None or not check_password_hash(user.password_hash, password):
            flash("Incorrect username or password.", "error")
        elif not user.is_active:
            flash("This account is inactive. Please contact an administrator.", "error")
        else:
            login_user(user)
            if user.role == "admin":
                return redirect(url_for("admin_dashboard"))
            if user.role == "examiner":
                return redirect(url_for("examiner_dashboard"))
            return redirect(url_for("student_dashboard"))

    return render_template("login.html")


@app.route("/register/student", methods=["GET", "POST"])
def register_student():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        student_id = request.form.get("student_id", "").strip()
        full_name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()

        if not all((username, email, student_id, full_name)) or not password.strip():
            flash("Please fill in all required fields.", "error")
            return render_template("register_student.html")

        if User.query.filter_by(username=username).first():
            flash("That username is already registered.", "error")
            return render_template("register_student.html")
        if User.query.filter_by(email=email).first():
            flash("That email address is already registered.", "error")
            return render_template("register_student.html")
        if StudentProfile.query.filter_by(student_id=student_id).first():
            flash("That student ID is already registered.", "error")
            return render_template("register_student.html")

        user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(password),
            role="student",
        )
        profile = StudentProfile(
            user=user,
            student_id=student_id,
            full_name=full_name,
            phone=phone or None,
        )

        try:
            db.session.add_all([user, profile])
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Student registration failed.")
            flash("Registration could not be completed. Please try again.", "error")
            return render_template("register_student.html")

        flash("Student registration complete. You can now log in.", "success")
        return redirect(url_for("login"))

    return render_template("register_student.html")


@app.route("/register/examiner", methods=["GET", "POST"])
def register_examiner():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        employee_id = request.form.get("employee_id", "").strip()
        full_name = request.form.get("full_name", "").strip()
        department = request.form.get("department", "").strip()

        if (
            not all((username, email, employee_id, full_name, department))
            or not password.strip()
        ):
            flash("Please fill in all required fields.", "error")
            return render_template("register_examiner.html")

        if User.query.filter_by(username=username).first():
            flash("That username is already registered.", "error")
            return render_template("register_examiner.html")
        if User.query.filter_by(email=email).first():
            flash("That email address is already registered.", "error")
            return render_template("register_examiner.html")
        if ExaminerProfile.query.filter_by(employee_id=employee_id).first():
            flash("That employee ID is already registered.", "error")
            return render_template("register_examiner.html")

        user = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(password),
            role="examiner",
        )
        profile = ExaminerProfile(
            user=user,
            employee_id=employee_id,
            full_name=full_name,
            department=department,
            is_approved=False,
        )

        try:
            db.session.add_all([user, profile])
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Examiner registration failed.")
            flash("Registration could not be completed. Please try again.", "error")
            return render_template("register_examiner.html")

        flash(
            "Examiner registration complete. An administrator must approve your account.",
            "success",
        )
        return redirect(url_for("login"))

    return render_template("register_examiner.html")


@app.route("/admin/dashboard")
@role_required("admin")
def admin_dashboard():
    total_examiners = User.query.filter_by(role="examiner").count()
    approved_examiners = (
        ExaminerProfile.query.join(User)
        .filter(User.role == "examiner", ExaminerProfile.is_approved.is_(True))
        .count()
    )
    pending_examiners = (
        ExaminerProfile.query.join(User)
        .filter(
            User.role == "examiner",
            User.is_active.is_(True),
            ExaminerProfile.is_approved.is_(False),
        )
        .count()
    )
    statistics = {
        "students": User.query.filter_by(role="student").count(),
        "examiners": total_examiners,
        "approved_examiners": approved_examiners,
        "pending_examiners": pending_examiners,
        "courses": Course.query.count(),
        "examinations": Examination.query.count(),
    }
    return render_template("admin/dashboard.html", statistics=statistics)


def _get_course_or_404(course_id):
    course = db.session.get(Course, course_id)
    if course is None:
        abort(404)
    return course


def _get_examination_or_404(examination_id):
    examination = db.session.get(Examination, examination_id)
    if examination is None:
        abort(404)
    return examination


def _get_rubric_criterion_or_404(examination_id, criterion_id):
    criterion = db.session.get(RubricCriterion, criterion_id)
    if criterion is None or criterion.examination_id != examination_id:
        abort(404)
    return criterion


def _course_form_values(course=None):
    course_code = request.form.get(
        "course_code", course.course_code if course else ""
    ).strip()
    course_name = request.form.get(
        "course_name", course.course_name if course else ""
    ).strip()
    description = (
        request.form.get("description", course.description if course else "") or ""
    ).strip()

    if not course_code or not course_name:
        return None, "Course code and course name are required."

    duplicate = Course.query.filter(
        Course.course_code == course_code,
        Course.id != (course.id if course else -1),
    ).first()
    if duplicate:
        return None, "That course code is already in use."

    return {
        "course_code": course_code,
        "course_name": course_name,
        "description": description or None,
    }, None


def _examination_form_values(examination=None):
    course_id_value = request.form.get(
        "course_id", str(examination.course_id) if examination else ""
    ).strip()
    title = request.form.get("title", examination.title if examination else "").strip()
    description = (
        request.form.get(
            "description", examination.description if examination else ""
        )
        or ""
    ).strip()
    slot_start_value = request.form.get("slot_creation_start", "").strip()
    slot_end_value = request.form.get("slot_creation_end", "").strip()
    booking_start_value = request.form.get("booking_start", "").strip()
    booking_end_value = request.form.get("booking_end", "").strip()
    exam_date_value = request.form.get("examination_date", "").strip()

    if examination:
        slot_start_value = slot_start_value or examination.slot_creation_start.strftime(
            "%Y-%m-%dT%H:%M"
        )
        slot_end_value = slot_end_value or examination.slot_creation_end.strftime(
            "%Y-%m-%dT%H:%M"
        )
        booking_start_value = booking_start_value or examination.booking_start.strftime(
            "%Y-%m-%dT%H:%M"
        )
        booking_end_value = booking_end_value or examination.booking_end.strftime(
            "%Y-%m-%dT%H:%M"
        )
        exam_date_value = exam_date_value or examination.examination_date.isoformat()

    if not all(
        (
            course_id_value,
            title,
            slot_start_value,
            slot_end_value,
            booking_start_value,
            booking_end_value,
            exam_date_value,
        )
    ):
        return None, "Course, title, timelines, and examination date are required."

    try:
        course_id = int(course_id_value)
        slot_start = datetime.fromisoformat(slot_start_value)
        slot_end = datetime.fromisoformat(slot_end_value)
        booking_start = datetime.fromisoformat(booking_start_value)
        booking_end = datetime.fromisoformat(booking_end_value)
        exam_date = date.fromisoformat(exam_date_value)
    except (TypeError, ValueError):
        return None, "Enter valid course, date, and time values."

    course = db.session.get(Course, course_id)
    if course is None:
        return None, "Select an existing course."
    if not title:
        return None, "Examination title is required."
    if any(
        value.tzinfo is not None
        for value in (slot_start, slot_end, booking_start, booking_end)
    ):
        return None, "Use local date and time values without a timezone offset (IST)."
    if slot_end <= slot_start:
        return None, "Slot creation end must be after its start."
    if booking_end <= booking_start:
        return None, "Booking end must be after its start."
    if slot_end > booking_start:
        return None, "Slot creation must finish before booking begins."
    if exam_date <= booking_end.date():
        return None, "The examination date must be after the booking period ends."

    return {
        "course_id": course.id,
        "title": title,
        "description": description or None,
        "slot_creation_start": slot_start,
        "slot_creation_end": slot_end,
        "booking_start": booking_start,
        "booking_end": booking_end,
        "examination_date": exam_date,
    }, None


def _save_question_paper(upload):
    if upload is None or not upload.filename:
        return None, None

    original_name = secure_filename(upload.filename)
    if not original_name or not original_name.lower().endswith(".pdf"):
        return None, "Question paper must be a PDF file."

    file_signature = upload.stream.read(5)
    upload.stream.seek(0)
    if file_signature != b"%PDF-":
        return None, "The uploaded file does not appear to be a valid PDF."

    os.makedirs(app.config["QUESTION_PAPER_UPLOAD_FOLDER"], exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}_{original_name}"
    absolute_path = os.path.join(
        app.config["QUESTION_PAPER_UPLOAD_FOLDER"], stored_name
    )
    try:
        upload.save(absolute_path)
    except OSError:
        app.logger.exception("Question paper upload failed.")
        return None, "The question paper could not be saved."

    return f"uploads/question_papers/{stored_name}", None


def _remove_question_paper(relative_path):
    prefix = "uploads/question_papers/"
    if not relative_path or not relative_path.startswith(prefix):
        return

    filename = secure_filename(os.path.basename(relative_path))
    if not filename:
        return

    absolute_path = os.path.join(
        app.config["QUESTION_PAPER_UPLOAD_FOLDER"], filename
    )
    try:
        if os.path.isfile(absolute_path):
            os.remove(absolute_path)
    except OSError:
        app.logger.exception("Could not remove question paper %s.", filename)


@app.route("/admin/courses")
@role_required("admin")
def admin_courses():
    search = request.args.get("q", "").strip()
    courses = Course.query
    if search:
        pattern = f"%{search}%"
        courses = courses.filter(
            or_(
                Course.course_code.ilike(pattern),
                Course.course_name.ilike(pattern),
            )
        )
    return render_template(
        "admin/courses.html", courses=courses.order_by(Course.course_code).all(), search=search
    )


@app.route("/admin/courses/new", methods=["GET", "POST"])
@role_required("admin")
def admin_course_create():
    if request.method == "POST":
        values, error = _course_form_values()
        if error:
            flash(error, "danger")
        else:
            db.session.add(Course(**values))
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Course creation failed.")
                flash("The course could not be saved.", "danger")
            else:
                flash("Course created.", "success")
                return redirect(url_for("admin_courses"))

    return render_template("admin/course_form.html", course=None)


@app.route("/admin/courses/<int:course_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def admin_course_edit(course_id):
    course = _get_course_or_404(course_id)
    if request.method == "POST":
        values, error = _course_form_values(course)
        if error:
            flash(error, "danger")
        else:
            for field, value in values.items():
                setattr(course, field, value)
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Course update failed.")
                flash("The course could not be updated.", "danger")
            else:
                flash("Course updated.", "success")
                return redirect(url_for("admin_courses"))

    return render_template("admin/course_form.html", course=course)


@app.route("/admin/courses/<int:course_id>/delete", methods=["POST"])
@role_required("admin")
def admin_course_delete(course_id):
    course = _get_course_or_404(course_id)
    if course.examinations:
        flash("This course cannot be deleted because it has examinations.", "danger")
    else:
        db.session.delete(course)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Course deletion failed.")
            flash("The course could not be deleted.", "danger")
        else:
            flash("Course deleted.", "success")
    return redirect(url_for("admin_courses"))


@app.route("/admin/examinations")
@role_required("admin")
def admin_examinations():
    examinations = Examination.query.join(Course).order_by(
        Examination.examination_date, Examination.title
    )
    return render_template(
        "admin/examinations.html", examinations=examinations.all()
    )


@app.route("/admin/examinations/new", methods=["GET", "POST"])
@role_required("admin")
def admin_examination_create():
    if request.method == "POST":
        values, error = _examination_form_values()
        upload_path = None
        if not error:
            upload_path, error = _save_question_paper(
                request.files.get("question_paper")
            )

        if error:
            flash(error, "danger")
        else:
            examination = Examination(**values, question_paper_path=upload_path)
            db.session.add(examination)
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                _remove_question_paper(upload_path)
                app.logger.exception("Examination creation failed.")
                flash("The examination could not be saved.", "danger")
            else:
                flash("Examination created.", "success")
                return redirect(url_for("admin_examinations"))

    return render_template(
        "admin/examination_form.html",
        examination=None,
        courses=Course.query.order_by(Course.course_code).all(),
    )


@app.route("/admin/examinations/<int:examination_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def admin_examination_edit(examination_id):
    examination = _get_examination_or_404(examination_id)
    if request.method == "POST":
        values, error = _examination_form_values(examination)
        upload_path = None
        if not error:
            upload_path, error = _save_question_paper(
                request.files.get("question_paper")
            )

        if error:
            flash(error, "danger")
        else:
            old_upload_path = examination.question_paper_path
            for field, value in values.items():
                setattr(examination, field, value)
            if upload_path:
                examination.question_paper_path = upload_path
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                _remove_question_paper(upload_path)
                app.logger.exception("Examination update failed.")
                flash("The examination could not be updated.", "danger")
            else:
                if upload_path:
                    _remove_question_paper(old_upload_path)
                flash("Examination updated.", "success")
                return redirect(url_for("admin_examinations"))

    return render_template(
        "admin/examination_form.html",
        examination=examination,
        courses=Course.query.order_by(Course.course_code).all(),
    )


@app.route(
    "/admin/examinations/<int:examination_id>/delete", methods=["POST"]
)
@role_required("admin")
def admin_examination_delete(examination_id):
    examination = _get_examination_or_404(examination_id)
    if examination.bookings or examination.examination_slots or examination.rubric_criteria:
        flash(
            "This examination cannot be deleted while it has bookings, slots, or rubrics.",
            "danger",
        )
    else:
        upload_path = examination.question_paper_path
        db.session.delete(examination)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Examination deletion failed.")
            flash("The examination could not be deleted.", "danger")
        else:
            _remove_question_paper(upload_path)
            flash("Examination deleted.", "success")
    return redirect(url_for("admin_examinations"))


@app.route(
    "/admin/examinations/<int:examination_id>/publish", methods=["POST"]
)
@role_required("admin")
def admin_examination_publish(examination_id):
    examination = _get_examination_or_404(examination_id)
    if not examination.is_published:
        required_values = (
            examination.course_id,
            examination.title,
            examination.slot_creation_start,
            examination.slot_creation_end,
            examination.booking_start,
            examination.booking_end,
            examination.examination_date,
        )
        if not all(required_values):
            flash("Complete all required examination details before publishing.", "danger")
            return redirect(url_for("admin_examinations"))
        if (
            examination.slot_creation_end <= examination.slot_creation_start
            or examination.booking_end <= examination.booking_start
            or examination.slot_creation_end > examination.booking_start
            or examination.examination_date <= examination.booking_end.date()
        ):
            flash("Correct the examination timelines before publishing.", "danger")
            return redirect(url_for("admin_examinations"))

    examination.is_published = not examination.is_published
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Examination publish status update failed.")
        flash("The examination status could not be updated.", "danger")
    else:
        status = "published" if examination.is_published else "unpublished"
        flash(f"Examination {status}.", "success")
    return redirect(url_for("admin_examinations"))


@app.route("/admin/examinations/<int:examination_id>/question-paper")
@role_required("admin")
def admin_question_paper(examination_id):
    examination = _get_examination_or_404(examination_id)
    if not examination.question_paper_path:
        abort(404)

    filename = secure_filename(os.path.basename(examination.question_paper_path))
    if not filename:
        abort(404)
    return send_from_directory(
        app.config["QUESTION_PAPER_UPLOAD_FOLDER"], filename, as_attachment=True
    )


@app.route("/admin/examinations/<int:examination_id>/rubrics")
@role_required("admin")
def admin_rubrics(examination_id):
    examination = _get_examination_or_404(examination_id)
    return render_template(
        "admin/rubrics.html",
        examination=examination,
        criteria=examination.rubric_criteria,
    )


def _rubric_form_values():
    criterion_name = request.form.get("criterion_name", "").strip()
    description = request.form.get("description", "").strip()
    maximum_marks_value = request.form.get("maximum_marks", "").strip()

    if not criterion_name or not maximum_marks_value:
        return None, "Criterion name and maximum marks are required."
    try:
        maximum_marks = Decimal(maximum_marks_value)
    except InvalidOperation:
        return None, "Maximum marks must be a valid number greater than zero."
    if not maximum_marks.is_finite() or maximum_marks <= 0:
        return None, "Maximum marks must be greater than zero."

    return {
        "criterion_name": criterion_name,
        "description": description or None,
        "maximum_marks": maximum_marks,
    }, None


@app.route(
    "/admin/examinations/<int:examination_id>/rubrics/new", methods=["GET", "POST"]
)
@role_required("admin")
def admin_rubric_create(examination_id):
    examination = _get_examination_or_404(examination_id)
    if request.method == "POST":
        values, error = _rubric_form_values()
        if error:
            flash(error, "danger")
        else:
            db.session.add(RubricCriterion(examination=examination, **values))
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Rubric criterion creation failed.")
                flash("The rubric criterion could not be saved.", "danger")
            else:
                flash("Rubric criterion added.", "success")
                return redirect(url_for("admin_rubrics", examination_id=examination.id))

    return render_template(
        "admin/rubric_form.html", examination=examination, criterion=None
    )


@app.route(
    "/admin/examinations/<int:examination_id>/rubrics/<int:criterion_id>/edit",
    methods=["GET", "POST"],
)
@role_required("admin")
def admin_rubric_edit(examination_id, criterion_id):
    examination = _get_examination_or_404(examination_id)
    criterion = _get_rubric_criterion_or_404(examination_id, criterion_id)
    if request.method == "POST":
        values, error = _rubric_form_values()
        if error:
            flash(error, "danger")
        else:
            for field, value in values.items():
                setattr(criterion, field, value)
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Rubric criterion update failed.")
                flash("The rubric criterion could not be updated.", "danger")
            else:
                flash("Rubric criterion updated.", "success")
                return redirect(url_for("admin_rubrics", examination_id=examination.id))

    return render_template(
        "admin/rubric_form.html", examination=examination, criterion=criterion
    )


@app.route(
    "/admin/examinations/<int:examination_id>/rubrics/<int:criterion_id>/delete",
    methods=["POST"],
)
@role_required("admin")
def admin_rubric_delete(examination_id, criterion_id):
    examination = _get_examination_or_404(examination_id)
    criterion = _get_rubric_criterion_or_404(examination_id, criterion_id)
    if criterion.evaluation_details:
        flash(
            "This criterion cannot be deleted because evaluations already use it.",
            "danger",
        )
    else:
        db.session.delete(criterion)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Rubric criterion deletion failed.")
            flash("The rubric criterion could not be deleted.", "danger")
        else:
            flash("Rubric criterion deleted.", "success")
    return redirect(url_for("admin_rubrics", examination_id=examination.id))


@app.route("/admin/examiners")
@role_required("admin")
def admin_examiners():
    search = request.args.get("q", "").strip()
    examiners = User.query.join(ExaminerProfile).filter(User.role == "examiner")
    if search:
        pattern = f"%{search}%"
        examiners = examiners.filter(
            or_(
                ExaminerProfile.full_name.ilike(pattern),
                ExaminerProfile.employee_id.ilike(pattern),
            )
        )
    examiners = examiners.order_by(ExaminerProfile.full_name).all()
    return render_template("admin/examiners.html", examiners=examiners, search=search)


@app.route("/admin/examiners/<int:user_id>")
@role_required("admin")
def admin_examiner_detail(user_id):
    examiner = db.session.get(User, user_id)
    if examiner is None or examiner.role != "examiner":
        abort(404)
    return render_template("admin/examiner_detail.html", examiner=examiner)


@app.route("/admin/examiners/<int:user_id>/<action>", methods=["POST"])
@role_required("admin")
def admin_examiner_action(user_id, action):
    examiner = db.session.get(User, user_id)
    if examiner is None or examiner.role != "examiner":
        abort(404)
    profile = examiner.examiner_profile
    if profile is None:
        abort(404)

    if action == "approve" and not profile.is_approved:
        profile.is_approved = True
        examiner.is_active = True
        message = "Examiner approved."
    elif action == "reject" and not profile.is_approved:
        examiner.is_active = False
        message = "Pending examiner rejected and account deactivated."
    elif action == "deactivate" and profile.is_approved and examiner.is_active:
        examiner.is_active = False
        message = "Examiner account deactivated."
    elif action == "reactivate" and profile.is_approved and not examiner.is_active:
        examiner.is_active = True
        message = "Examiner account reactivated."
    else:
        abort(400)

    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Examiner status update failed.")
        flash("The examiner status could not be updated.", "danger")
    else:
        flash(message, "success")
    return redirect(url_for("admin_examiner_detail", user_id=examiner.id))


@app.route("/admin/students")
@role_required("admin")
def admin_students():
    search = request.args.get("q", "").strip()
    students = User.query.join(StudentProfile).filter(User.role == "student")
    if search:
        pattern = f"%{search}%"
        students = students.filter(
            or_(
                StudentProfile.full_name.ilike(pattern),
                StudentProfile.student_id.ilike(pattern),
            )
        )
    students = students.order_by(StudentProfile.full_name).all()
    return render_template("admin/students.html", students=students, search=search)


@app.route("/admin/students/<int:user_id>")
@role_required("admin")
def admin_student_detail(user_id):
    student = db.session.get(User, user_id)
    if student is None or student.role != "student":
        abort(404)
    return render_template("admin/student_detail.html", student=student)


@app.route("/admin/evaluations")
@role_required("admin")
def admin_evaluations():
    evaluations = (
        Evaluation.query.join(Booking)
        .join(ExaminationSlot)
        .order_by(Evaluation.evaluated_at.desc())
        .all()
    )
    return render_template("admin/evaluations.html", evaluations=evaluations)


@app.route(
    "/admin/evaluations/<int:evaluation_id>/publish", methods=["POST"]
)
@role_required("admin")
def admin_evaluation_publish(evaluation_id):
    evaluation = db.session.get(Evaluation, evaluation_id)
    if evaluation is None:
        abort(404)

    evaluation.is_published = True
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Evaluation publish status update failed.")
        flash("The evaluation result could not be published.", "danger")
    else:
        flash("Evaluation result published.", "success")
    return redirect(url_for("admin_evaluations"))


@app.route(
    "/admin/evaluations/<int:evaluation_id>/unpublish", methods=["POST"]
)
@role_required("admin")
def admin_evaluation_unpublish(evaluation_id):
    evaluation = db.session.get(Evaluation, evaluation_id)
    if evaluation is None:
        abort(404)

    evaluation.is_published = False
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Evaluation unpublish status update failed.")
        flash("The evaluation result could not be unpublished.", "danger")
    else:
        flash("Evaluation result unpublished.", "success")
    return redirect(url_for("admin_evaluations"))


@app.route("/examiner/dashboard")
@role_required("examiner", require_approved_examiner=True)
def examiner_dashboard():
    assigned_examinations = (
        db.session.query(Examination.id)
        .join(ExaminationSlot)
        .filter(ExaminationSlot.examiner_id == current_user.id)
        .distinct()
        .count()
    )
    active_bookings = Booking.query.join(ExaminationSlot).filter(
        ExaminationSlot.examiner_id == current_user.id,
        Booking.booking_status == "active",
    )
    pending_evaluations = active_bookings.outerjoin(Evaluation).filter(
        Evaluation.id.is_(None)
    ).count()
    completed_evaluations = (
        Evaluation.query.join(Booking)
        .join(ExaminationSlot)
        .filter(ExaminationSlot.examiner_id == current_user.id)
        .count()
    )
    statistics = {
        "examinations": assigned_examinations,
        "slots": ExaminationSlot.query.filter_by(examiner_id=current_user.id).count(),
        "booked_students": active_bookings.count(),
        "pending_evaluations": pending_evaluations,
        "completed_evaluations": completed_evaluations,
    }
    return render_template(
        "examiner/dashboard.html",
        statistics=statistics,
        examinations=_available_examinations(),
    )


def _assigned_examinations():
    return (
        Examination.query.join(ExaminationSlot)
        .filter(ExaminationSlot.examiner_id == current_user.id)
        .distinct()
        .order_by(Examination.examination_date, Examination.title)
        .all()
    )


def _available_examinations():
    now = application_now()
    has_owned_slot = Examination.examination_slots.any(
        ExaminationSlot.examiner_id == current_user.id
    )
    slot_window_is_open = and_(
        Examination.is_published.is_(True),
        Examination.slot_creation_start <= now,
        Examination.slot_creation_end >= now,
    )
    return (
        Examination.query.filter(or_(slot_window_is_open, has_owned_slot))
        .order_by(Examination.examination_date, Examination.title)
        .all()
    )


def _get_assigned_examination_or_404(examination_id):
    examination = (
        Examination.query.join(ExaminationSlot)
        .filter(
            Examination.id == examination_id,
            ExaminationSlot.examiner_id == current_user.id,
        )
        .first()
    )
    if examination is None:
        abort(404)
    return examination


def _get_owned_slot_or_404(slot_id):
    slot = db.session.get(ExaminationSlot, slot_id)
    if slot is None or slot.examiner_id != current_user.id:
        abort(404)
    return slot


def _slot_form_values(slot=None):
    examination_id_value = request.form.get(
        "examination_id", str(slot.examination_id) if slot else ""
    ).strip()
    start_time_value = request.form.get("start_time", "").strip()
    end_time_value = request.form.get("end_time", "").strip()
    capacity_value = request.form.get(
        "capacity", str(slot.capacity) if slot else ""
    ).strip()

    if slot:
        start_time_value = start_time_value or slot.start_time.strftime(
            "%Y-%m-%dT%H:%M"
        )
        end_time_value = end_time_value or slot.end_time.strftime("%Y-%m-%dT%H:%M")

    if not all(
        (examination_id_value, start_time_value, end_time_value, capacity_value)
    ):
        return None, "Examination, start time, end time, and capacity are required."

    try:
        examination_id = int(examination_id_value)
        start_time = datetime.fromisoformat(start_time_value)
        end_time = datetime.fromisoformat(end_time_value)
        capacity = int(capacity_value)
    except (TypeError, ValueError):
        return None, "Enter valid examination, date, time, and capacity values."

    if start_time.tzinfo is not None or end_time.tzinfo is not None:
        return None, "Use local date and time values without a timezone offset."

    if slot:
        examination = _get_assigned_examination_or_404(examination_id)
    else:
        examination = db.session.get(Examination, examination_id)
        if examination is None:
            abort(404)
        if not examination.is_published:
            return None, "Only published examinations can have new slots."
        if not _slot_creation_is_open(examination):
            return None, "The slot creation period for this examination is closed."

    if end_time <= start_time:
        return None, "Slot end time must be after its start time."
    if (
        start_time.date() != examination.examination_date
        or end_time.date() != examination.examination_date
    ):
        return None, "Slots must take place on the examination date."
    if start_time <= application_now():
        return None, "Slot start time must be in the future."
    if start_time <= examination.booking_start:
        return None, "Slot start time must be after the booking window starts."
    if capacity <= 0:
        return None, "Slot capacity must be greater than zero."

    overlapping_slot = ExaminationSlot.query.filter(
        ExaminationSlot.examiner_id == current_user.id,
        ExaminationSlot.start_time < end_time,
        ExaminationSlot.end_time > start_time,
    )
    if slot:
        overlapping_slot = overlapping_slot.filter(ExaminationSlot.id != slot.id)
    if overlapping_slot.first():
        return None, "This slot overlaps another slot assigned to you."

    return {
        "examination_id": examination.id,
        "start_time": start_time,
        "end_time": end_time,
        "capacity": capacity,
    }, None


def _slot_creation_is_open(examination):
    now = application_now()
    return examination.slot_creation_start <= now <= examination.slot_creation_end


@app.route("/examiner/examinations")
@role_required("examiner", require_approved_examiner=True)
def examiner_examinations():
    return render_template(
        "examiner/examinations.html",
        examinations=_available_examinations(),
    )


@app.route("/examiner/slots")
@role_required("examiner", require_approved_examiner=True)
def examiner_slots():
    slots = (
        ExaminationSlot.query.filter_by(examiner_id=current_user.id)
        .join(Examination)
        .order_by(ExaminationSlot.start_time)
        .all()
    )
    return render_template("examiner/slots.html", slots=slots)


@app.route("/examiner/slots/new", methods=["GET", "POST"])
@role_required("examiner", require_approved_examiner=True)
def examiner_slot_create():
    examinations = _available_examinations()
    if request.method == "POST":
        values, error = _slot_form_values()

        if error:
            flash(error, "danger")
        else:
            db.session.add(ExaminationSlot(examiner_id=current_user.id, **values))
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Examiner slot creation failed.")
                flash("The slot could not be saved.", "danger")
            else:
                flash("Examination slot created.", "success")
                return redirect(url_for("examiner_slots"))

    return render_template(
        "examiner/slot_form.html", slot=None, examinations=examinations
    )


@app.route("/examiner/slots/<int:slot_id>/edit", methods=["GET", "POST"])
@role_required("examiner", require_approved_examiner=True)
def examiner_slot_edit(slot_id):
    slot = _get_owned_slot_or_404(slot_id)
    examinations = _assigned_examinations()
    if any(booking.booking_status == "active" for booking in slot.bookings):
        flash("A slot with active bookings cannot be modified.", "danger")
        return redirect(url_for("examiner_slots"))

    if request.method == "POST":
        values, error = _slot_form_values(slot)
        if error:
            flash(error, "danger")
        else:
            for field, value in values.items():
                setattr(slot, field, value)
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Examiner slot update failed.")
                flash("The slot could not be updated.", "danger")
            else:
                flash("Examination slot updated.", "success")
                return redirect(url_for("examiner_slots"))

    return render_template(
        "examiner/slot_form.html", slot=slot, examinations=examinations
    )


@app.route("/examiner/slots/<int:slot_id>/delete", methods=["POST"])
@role_required("examiner", require_approved_examiner=True)
def examiner_slot_delete(slot_id):
    slot = _get_owned_slot_or_404(slot_id)
    if any(booking.booking_status == "active" for booking in slot.bookings):
        flash("A slot with active bookings cannot be deleted.", "danger")
    elif slot.bookings:
        flash("A slot with booking history cannot be deleted.", "danger")
    else:
        db.session.delete(slot)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Examiner slot deletion failed.")
            flash("The slot could not be deleted.", "danger")
        else:
            flash("Examination slot deleted.", "success")
    return redirect(url_for("examiner_slots"))


@app.route("/examiner/students")
@role_required("examiner", require_approved_examiner=True)
def examiner_students():
    search = request.args.get("q", "").strip()
    bookings = (
        Booking.query.join(ExaminationSlot)
        .join(User, Booking.student_id == User.id)
        .outerjoin(StudentProfile, StudentProfile.user_id == User.id)
        .filter(
            ExaminationSlot.examiner_id == current_user.id,
            User.role == "student",
        )
    )
    if search:
        pattern = f"%{search}%"
        bookings = bookings.filter(
            or_(
                StudentProfile.full_name.ilike(pattern),
                StudentProfile.student_id.ilike(pattern),
            )
        )
    bookings = bookings.order_by(Booking.booked_at.desc()).all()
    return render_template(
        "examiner/students.html", bookings=bookings, search=search
    )


def _get_owned_booking_or_404(booking_id):
    booking = db.session.get(Booking, booking_id)
    if booking is None or booking.slot.examiner_id != current_user.id:
        abort(404)
    return booking


@app.route("/examiner/bookings/<int:booking_id>/evaluate", methods=["GET", "POST"])
@role_required("examiner", require_approved_examiner=True)
def examiner_evaluate_booking(booking_id):
    booking = _get_owned_booking_or_404(booking_id)
    if booking.booking_status != "active":
        flash("Cancelled bookings cannot be evaluated.", "danger")
        return redirect(url_for("examiner_evaluations"))
    if booking.evaluation is not None:
        flash("This booking has already been evaluated.", "info")
        return redirect(url_for("examiner_evaluations"))

    criteria = booking.examination.rubric_criteria
    if not criteria:
        flash("This examination has no rubric criteria yet.", "danger")
        return redirect(url_for("examiner_evaluations"))

    if request.method == "POST":
        detail_values = []
        total_marks = Decimal("0")
        for criterion in criteria:
            marks_value = request.form.get(f"marks_{criterion.id}", "").strip()
            if not marks_value:
                flash("Enter marks for every rubric criterion.", "danger")
                break
            try:
                marks_awarded = Decimal(marks_value)
            except InvalidOperation:
                flash("Marks must be valid numbers.", "danger")
                break
            if not marks_awarded.is_finite() or marks_awarded < 0:
                flash("Marks cannot be negative.", "danger")
                break
            if marks_awarded > criterion.maximum_marks:
                flash(
                    f"Marks for {criterion.criterion_name} cannot exceed "
                    f"{criterion.maximum_marks}.",
                    "danger",
                )
                break
            detail_values.append((criterion, marks_awarded))
            total_marks += marks_awarded
        else:
            evaluation = Evaluation(
                booking=booking,
                marks_obtained=total_marks,
                remarks=request.form.get("remarks", "").strip() or None,
                evaluated_at=application_now(),
            )
            for criterion, marks_awarded in detail_values:
                db.session.add(
                    EvaluationDetail(
                        evaluation=evaluation,
                        rubric_criterion=criterion,
                        marks_awarded=marks_awarded,
                    )
                )
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Evaluation submission failed.")
                flash(
                    "The evaluation could not be saved. It may already have been submitted.",
                    "danger",
                )
            else:
                flash("Evaluation submitted and locked.", "success")
                return redirect(url_for("examiner_evaluations"))

    return render_template(
        "examiner/evaluation_form.html", booking=booking, criteria=criteria
    )


@app.route("/examiner/evaluations")
@role_required("examiner", require_approved_examiner=True)
def examiner_evaluations():
    pending_bookings = (
        Booking.query.join(ExaminationSlot)
        .outerjoin(Evaluation)
        .filter(
            ExaminationSlot.examiner_id == current_user.id,
            Booking.booking_status == "active",
            Evaluation.id.is_(None),
        )
        .order_by(Booking.booked_at)
        .all()
    )
    completed_evaluations = (
        Evaluation.query.join(Booking)
        .join(ExaminationSlot)
        .filter(ExaminationSlot.examiner_id == current_user.id)
        .order_by(Evaluation.evaluated_at.desc())
        .all()
    )
    return render_template(
        "examiner/evaluations.html",
        pending_bookings=pending_bookings,
        completed_evaluations=completed_evaluations,
    )


@app.route("/student/dashboard")
@role_required("student")
def student_dashboard():
    student_bookings = Booking.query.filter_by(student_id=current_user.id)
    statistics = {
        "examinations": Examination.query.filter_by(is_published=True).count(),
        "active_bookings": student_bookings.filter_by(
            booking_status="active"
        ).count(),
        "cancelled_bookings": student_bookings.filter_by(
            booking_status="cancelled"
        ).count(),
        "upcoming_examinations": (
            student_bookings.join(Examination)
            .filter(
                Booking.booking_status == "active",
                Examination.examination_date >= application_now().date(),
            )
            .count()
        ),
        "published_results": (
            Evaluation.query.join(Booking)
            .filter(
                Booking.student_id == current_user.id,
                Evaluation.is_published.is_(True),
            )
            .count()
        ),
    }
    return render_template("student/dashboard.html", statistics=statistics)


def _published_examination_or_404(examination_id):
    examination = db.session.get(Examination, examination_id)
    if examination is None or not examination.is_published:
        abort(404)
    return examination


def _student_booking_is_open(examination, now=None):
    now = now or application_now()
    return examination.booking_start <= now <= examination.booking_end


def _available_slot_rows(examination, examiner):
    now = application_now()
    if not _student_booking_is_open(examination, now):
        return []

    slots = ExaminationSlot.query.filter_by(
        examination_id=examination.id,
        examiner_id=examiner.id,
        is_open=True,
    ).filter(ExaminationSlot.start_time > now).order_by(
        ExaminationSlot.start_time
    )
    available_slots = []
    for slot in slots:
        active_bookings = Booking.query.filter_by(
            slot_id=slot.id, booking_status="active"
        ).count()
        remaining_capacity = slot.capacity - active_bookings
        if remaining_capacity > 0:
            available_slots.append((slot, remaining_capacity))
    return available_slots


def _student_booking_or_404(booking_id):
    booking = db.session.get(Booking, booking_id)
    if booking is None or booking.student_id != current_user.id:
        abort(404)
    return booking


@app.route("/student/examinations")
@role_required("student")
def student_examinations():
    search = request.args.get("q", "").strip()
    examinations = Examination.query.join(Course).filter(
        Examination.is_published.is_(True)
    )
    if search:
        pattern = f"%{search}%"
        examinations = examinations.filter(
            or_(
                Examination.title.ilike(pattern),
                Course.course_name.ilike(pattern),
                Course.course_code.ilike(pattern),
            )
        )
    examinations = examinations.order_by(
        Examination.examination_date, Examination.title
    ).all()
    now = application_now()
    return render_template(
        "student/examinations.html",
        examinations=examinations,
        search=search,
        now=now,
    )


@app.route("/student/examinations/<int:examination_id>")
@role_required("student")
def student_examination_detail(examination_id):
    examination = _published_examination_or_404(examination_id)
    examiners = (
        User.query.join(ExaminationSlot, ExaminationSlot.examiner_id == User.id)
        .join(ExaminerProfile, ExaminerProfile.user_id == User.id)
        .filter(
            ExaminationSlot.examination_id == examination.id,
            User.role == "examiner",
            User.is_active.is_(True),
            ExaminerProfile.is_approved.is_(True),
        )
        .distinct()
        .order_by(ExaminerProfile.full_name)
        .all()
    )
    return render_template(
        "student/examination_detail.html",
        examination=examination,
        examiners=examiners,
        booking_open=_student_booking_is_open(examination),
    )


@app.route(
    "/student/examinations/<int:examination_id>/examiners/<int:examiner_id>/slots"
)
@role_required("student")
def student_available_slots(examination_id, examiner_id):
    examination = _published_examination_or_404(examination_id)
    examiner = (
        User.query.join(ExaminerProfile, ExaminerProfile.user_id == User.id)
        .filter(
            User.id == examiner_id,
            User.role == "examiner",
            User.is_active.is_(True),
            ExaminerProfile.is_approved.is_(True),
        )
        .first()
    )
    if examiner is None:
        abort(404)
    has_exam_slot = ExaminationSlot.query.filter_by(
        examination_id=examination.id, examiner_id=examiner.id
    ).first()
    if has_exam_slot is None:
        abort(404)

    available_slots = _available_slot_rows(examination, examiner)
    return render_template(
        "student/available_slots.html",
        examination=examination,
        examiner=examiner,
        available_slots=available_slots,
        booking_open=_student_booking_is_open(examination),
    )


@app.route(
    "/student/examinations/<int:examination_id>/book", methods=["POST"]
)
@role_required("student")
def student_book_slot(examination_id):
    try:
        slot_id = int(request.form.get("slot_id", ""))
        examiner_id = int(request.form.get("examiner_id", ""))
    except (TypeError, ValueError):
        flash("Choose a valid examiner and examination slot.", "danger")
        return redirect(url_for("student_examinations"))

    # SQLite's immediate write lock makes capacity checks and the insert atomic.
    db.session.rollback()
    try:
        db.session.execute(db.text("BEGIN IMMEDIATE"))
        examination = db.session.get(Examination, examination_id)
        slot = db.session.get(ExaminationSlot, slot_id)
        examiner = db.session.get(User, examiner_id)

        if examination is None or not examination.is_published:
            db.session.rollback()
            abort(404)
        if not _student_booking_is_open(examination):
            db.session.rollback()
            flash("Booking is not open for this examination.", "danger")
            return redirect(
                url_for("student_examination_detail", examination_id=examination.id)
            )
        if (
            slot is None
            or slot.examination_id != examination.id
            or slot.examiner_id != examiner_id
            or examiner is None
            or examiner.role != "examiner"
            or not examiner.is_active
            or examiner.examiner_profile is None
            or not examiner.examiner_profile.is_approved
        ):
            db.session.rollback()
            flash("That examiner and slot are not available for this examination.", "danger")
            return redirect(
                url_for("student_examination_detail", examination_id=examination.id)
            )
        existing_booking = Booking.query.filter_by(
            student_id=current_user.id,
            examination_id=examination.id,
            booking_status="active",
        ).first()
        if existing_booking:
            db.session.rollback()
            flash("You already have an active booking for this examination.", "danger")
            return redirect(url_for("student_booking_history"))

        if not slot.is_open or slot.start_time <= application_now():
            db.session.rollback()
            flash("That examination slot is closed or no longer available.", "danger")
            return redirect(
                url_for(
                    "student_available_slots",
                    examination_id=examination.id,
                    examiner_id=examiner.id,
                )
            )

        active_booking_count = Booking.query.filter_by(
            slot_id=slot.id, booking_status="active"
        ).count()
        if active_booking_count >= slot.capacity:
            slot.is_open = False
            db.session.commit()
            flash("That examination slot is full.", "danger")
            return redirect(
                url_for(
                    "student_available_slots",
                    examination_id=examination.id,
                    examiner_id=examiner.id,
                )
            )

        booking = Booking(
            student_id=current_user.id,
            examination_id=examination.id,
            slot_id=slot.id,
            booking_status="active",
            booked_at=application_now(),
        )
        db.session.add(booking)
        if active_booking_count + 1 >= slot.capacity:
            slot.is_open = False
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Student slot booking failed.")
        if Booking.query.filter_by(
            student_id=current_user.id,
            examination_id=examination_id,
            booking_status="active",
        ).first():
            flash("You already have an active booking for this examination.", "danger")
        else:
            flash("The slot could not be booked. Please try again.", "danger")
        return redirect(url_for("student_examinations"))

    flash("Your examination slot has been booked.", "success")
    return redirect(url_for("student_booking_history"))


@app.route("/student/bookings")
@role_required("student")
def student_booking_history():
    bookings = (
        Booking.query.filter_by(student_id=current_user.id)
        .join(Examination)
        .order_by(Examination.examination_date.desc(), Booking.booked_at.desc())
        .all()
    )
    now = application_now()
    return render_template("student/booking_history.html", bookings=bookings, now=now)


@app.route("/student/bookings/<int:booking_id>/cancel", methods=["POST"])
@role_required("student")
def student_cancel_booking(booking_id):
    booking = _student_booking_or_404(booking_id)
    if booking.booking_status != "active":
        flash("This booking is already cancelled.", "danger")
        return redirect(url_for("student_booking_history"))
    if application_now() >= booking.examination.booking_end:
        flash(
            "This booking can no longer be cancelled because the deadline has passed.",
            "danger",
        )
        return redirect(url_for("student_booking_history"))

    db.session.rollback()
    try:
        db.session.execute(db.text("BEGIN IMMEDIATE"))
        booking = _student_booking_or_404(booking_id)
        if booking.booking_status != "active":
            db.session.rollback()
            flash("This booking is already cancelled.", "danger")
            return redirect(url_for("student_booking_history"))
        if application_now() >= booking.examination.booking_end:
            db.session.rollback()
            flash(
                "This booking can no longer be cancelled because the deadline has passed.",
                "danger",
            )
            return redirect(url_for("student_booking_history"))

        booking.booking_status = "cancelled"
        active_booking_count = Booking.query.filter_by(
            slot_id=booking.slot_id, booking_status="active"
        ).count()
        if active_booking_count < booking.slot.capacity:
            booking.slot.is_open = True
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Student booking cancellation failed.")
        flash("The booking could not be cancelled. Please try again.", "danger")
        return redirect(url_for("student_booking_history"))

    flash("Your booking has been cancelled.", "success")
    return redirect(url_for("student_booking_history"))


@app.route("/student/schedule")
@role_required("student")
def student_schedule():
    bookings = (
        Booking.query.join(Examination)
        .filter(
            Booking.student_id == current_user.id,
            Booking.booking_status == "active",
            Examination.examination_date >= application_now().date(),
        )
        .order_by(Examination.examination_date, ExaminationSlot.start_time)
        .join(ExaminationSlot)
        .all()
    )
    return render_template("student/schedule.html", bookings=bookings)


@app.route("/student/results")
@role_required("student")
def student_results():
    evaluations = (
        Evaluation.query.join(Booking)
        .join(Examination)
        .filter(
            Booking.student_id == current_user.id,
            Evaluation.is_published.is_(True),
        )
        .order_by(Examination.examination_date.desc())
        .all()
    )
    return render_template("student/results.html", evaluations=evaluations)


@app.route("/student/results/<int:evaluation_id>")
@role_required("student")
def student_result_detail(evaluation_id):
    evaluation = db.session.get(Evaluation, evaluation_id)
    if (
        evaluation is None
        or evaluation.booking.student_id != current_user.id
        or not evaluation.is_published
    ):
        abort(404)
    return render_template("student/result_detail.html", evaluation=evaluation)


@app.route("/student/profile")
@role_required("student")
def student_profile():
    profile = current_user.student_profile
    if profile is None:
        abort(404)
    return render_template("student/profile.html", profile=profile)


@app.route("/student/profile/edit", methods=["GET", "POST"])
@role_required("student")
def student_profile_edit():
    profile = current_user.student_profile
    if profile is None:
        abort(404)
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()
        if not full_name:
            flash("Full name is required.", "danger")
        elif len(full_name) > 120 or len(phone) > 30:
            flash("Full name or phone number is too long.", "danger")
        else:
            profile.full_name = full_name
            profile.phone = phone or None
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Student profile update failed.")
                flash("Your profile could not be updated.", "danger")
            else:
                flash("Your profile has been updated.", "success")
                return redirect(url_for("student_profile"))
    return render_template("student/profile_form.html", profile=profile)


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


@app.errorhandler(403)
def forbidden(error):
    return render_template("403.html"), error.code


@app.errorhandler(RequestEntityTooLarge)
def upload_too_large(error):
    return render_template("413.html"), error.code


@app.cli.command("create-admin")
def create_admin():
    """Create the single administrator account."""
    if User.query.filter_by(role="admin").first():
        raise click.ClickException("An admin account already exists.")

    username = click.prompt("Admin username").strip()
    email = click.prompt("Admin email").strip().lower()
    password = click.prompt(
        "Admin password", hide_input=True, confirmation_prompt=True
    )

    if not all((username, email)) or not password.strip():
        raise click.ClickException("Username, email, and password are required.")
    if User.query.filter_by(username=username).first():
        raise click.ClickException("That username is already registered.")
    if User.query.filter_by(email=email).first():
        raise click.ClickException("That email address is already registered.")

    admin = User(
        username=username,
        email=email,
        password_hash=generate_password_hash(password),
        role="admin",
    )

    try:
        db.session.add(admin)
        db.session.commit()
    except SQLAlchemyError as error:
        db.session.rollback()
        app.logger.exception("Admin creation failed.")
        raise click.ClickException("Admin account could not be created.") from error

    click.echo("Admin account created.")


with app.app_context():
    db.create_all()


if __name__ == "__main__":
    app.run(debug=True)
