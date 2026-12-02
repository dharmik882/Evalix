import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.utils import secure_filename

from app.admin import admin
from app.extensions import db
from app.models import (
    Booking,
    Course,
    Examination,
    ExaminationRubric,
    ExaminationSlot,
    ExaminerProfile,
    QuestionPaper,
    StudentProfile,
    User,
)


@admin.before_request
@login_required
def require_admin():
    if current_user.role != "admin":
        abort(403)


def parse_datetime(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(
            tzinfo=timezone.utc
        )
    except (TypeError, ValueError):
        return None


def to_utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def commit_changes(error_message):
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(error_message, "danger")
        return False
    return True


@admin.route("/")
@admin.route("/dashboard")
def dashboard():
    statistics = {
        "courses": Course.query.count(),
        "examinations": Examination.query.count(),
        "examiners": ExaminerProfile.query.count(),
        "students": StudentProfile.query.count(),
        "slots": ExaminationSlot.query.count(),
        "bookings": Booking.query.count(),
    }
    return render_template("admin/dashboard.html", statistics=statistics)


@admin.route("/courses")
def courses():
    search_text = request.args.get("q", "").strip()
    query = Course.query
    if search_text:
        search_pattern = f"%{search_text}%"
        query = query.filter(
            or_(
                Course.name.ilike(search_pattern),
                Course.course_code.ilike(search_pattern),
            )
        )
    return render_template(
        "admin/courses.html",
        courses=query.order_by(Course.course_code).all(),
        search_text=search_text,
    )


@admin.route("/courses/new", methods=["GET", "POST"])
def create_course():
    if request.method == "POST":
        course_code = request.form.get("course_code", "").strip().upper()
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()

        if not course_code or not name:
            flash("Course code and name are required.", "danger")
        elif len(course_code) > 30 or len(name) > 120:
            flash("Course code or name is too long.", "danger")
        else:
            db.session.add(
                Course(
                    course_code=course_code,
                    name=name,
                    description=description or None,
                )
            )
            if commit_changes("That course code is already in use."):
                flash("Course created.", "success")
                return redirect(url_for("admin.courses"))

    return render_template("admin/course_form.html", course=None)


@admin.route("/courses/<int:course_id>/edit", methods=["GET", "POST"])
def edit_course(course_id):
    course = db.get_or_404(Course, course_id)
    if request.method == "POST":
        course_code = request.form.get("course_code", "").strip().upper()
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()

        if not course_code or not name:
            flash("Course code and name are required.", "danger")
        elif len(course_code) > 30 or len(name) > 120:
            flash("Course code or name is too long.", "danger")
        else:
            course.course_code = course_code
            course.name = name
            course.description = description or None
            if commit_changes("That course code is already in use."):
                flash("Course updated.", "success")
                return redirect(url_for("admin.courses"))

    return render_template("admin/course_form.html", course=course)


@admin.post("/courses/<int:course_id>/delete")
def delete_course(course_id):
    course = db.get_or_404(Course, course_id)
    if course.examinations or course.students or course.eligible_examiners:
        flash(
            "This course cannot be deleted while students, examiners, or examinations depend on it.",
            "danger",
        )
    else:
        db.session.delete(course)
        if commit_changes("The course could not be deleted because it is in use."):
            flash("Course deleted.", "success")
    return redirect(url_for("admin.courses"))


def get_examiner_options(examination=None):
    eligible = ExaminerProfile.query.join(User).filter(
        ExaminerProfile.is_approved.is_(True),
        User.is_active.is_(True),
        ExaminerProfile.eligible_courses.any(),
    )
    options = {profile.id: profile for profile in eligible.all()}
    if examination:
        for profile in examination.examiners:
            options[profile.id] = profile
    return sorted(options.values(), key=lambda profile: profile.full_name.lower())


def parse_exam_form(examination=None):
    form = request.form
    fields = {
        "title": form.get("title", "").strip(),
        "description": form.get("description", "").strip(),
        "course_id": form.get("course_id", type=int),
        "starts_at": parse_datetime(form.get("starts_at", "")),
        "ends_at": parse_datetime(form.get("ends_at", "")),
        "slot_creation_starts_at": parse_datetime(
            form.get("slot_creation_starts_at", "")
        ),
        "slot_creation_ends_at": parse_datetime(
            form.get("slot_creation_ends_at", "")
        ),
        "booking_starts_at": parse_datetime(form.get("booking_starts_at", "")),
        "booking_ends_at": parse_datetime(form.get("booking_ends_at", "")),
        "cancellation_deadline": parse_datetime(
            form.get("cancellation_deadline", "")
        ),
        "question_paper_releases_at": None,
        "duration_minutes": None,
        "total_marks": None,
        "status": form.get("status", "draft"),
    }

    release_value = form.get("question_paper_releases_at", "").strip()
    if release_value:
        fields["question_paper_releases_at"] = parse_datetime(release_value)
    try:
        fields["duration_minutes"] = int(form.get("duration_minutes", ""))
        fields["total_marks"] = Decimal(form.get("total_marks", ""))
    except (ValueError, InvalidOperation):
        pass

    examiner_ids = []
    try:
        examiner_ids = [int(value) for value in form.getlist("examiner_ids")]
    except ValueError:
        pass
    fields["examiner_ids"] = examiner_ids

    errors = []
    if not fields["title"] or len(fields["title"]) > 150:
        errors.append("Enter an examination title of at most 150 characters.")
    if not fields["course_id"] or db.session.get(Course, fields["course_id"]) is None:
        errors.append("Select a valid course.")
    datetime_fields = (
        "starts_at",
        "ends_at",
        "slot_creation_starts_at",
        "slot_creation_ends_at",
        "booking_starts_at",
        "booking_ends_at",
        "cancellation_deadline",
    )
    if any(fields[name] is None for name in datetime_fields):
        errors.append("Enter valid dates and times for all required timelines.")
    elif not (
        fields["starts_at"] < fields["ends_at"]
        and fields["slot_creation_starts_at"] < fields["slot_creation_ends_at"]
        and fields["booking_starts_at"] < fields["booking_ends_at"]
        and fields["slot_creation_ends_at"] <= fields["booking_starts_at"]
        and fields["booking_ends_at"] <= fields["starts_at"]
        and fields["booking_starts_at"]
        <= fields["cancellation_deadline"]
        <= fields["booking_ends_at"]
    ):
        errors.append(
            "Timelines must be ordered: slot creation, booking, then examination. "
            "The cancellation deadline must fall within the booking period."
        )
    if release_value and fields["question_paper_releases_at"] is None:
        errors.append("Enter a valid question paper release date and time.")
    if (
        fields["duration_minutes"] is None
        or fields["duration_minutes"] <= 0
    ):
        errors.append("Duration must be a positive number of minutes.")
    if (
        fields["total_marks"] is None
        or not fields["total_marks"].is_finite()
        or fields["total_marks"] <= 0
    ):
        errors.append("Total marks must be greater than zero.")
    if fields["status"] not in ("draft", "published", "completed", "cancelled"):
        errors.append("Select a valid examination status.")

    selected_examiners = ExaminerProfile.query.join(User).filter(
        ExaminerProfile.id.in_(fields["examiner_ids"] or [-1]),
        ExaminerProfile.is_approved.is_(True),
        User.is_active.is_(True),
        ExaminerProfile.eligible_courses.any(
            Course.id == fields["course_id"]
        ),
    ).all()
    available_examiners = {profile.id: profile for profile in selected_examiners}
    if examination:
        for profile in examination.examiners:
            available_examiners[profile.id] = profile
    selectable_ids = set(available_examiners)
    selected_examiners = [
        available_examiners[examiner_id]
        for examiner_id in fields["examiner_ids"]
        if examiner_id in available_examiners
    ]
    if set(fields["examiner_ids"]) - selectable_ids:
        errors.append(
            "Choose only active, approved examiners who are eligible for the course."
        )
    if len(set(fields["examiner_ids"])) != len(fields["examiner_ids"]):
        errors.append("An examiner can only be assigned once.")
    if len(fields["examiner_ids"]) != len(form.getlist("examiner_ids")):
        errors.append("Select valid examiner records.")
    if examination:
        current_rubric_total = sum(
            (Decimal(str(item.max_score)) for item in examination.rubric),
            Decimal("0"),
        )
        if (
            fields["total_marks"] is not None
            and fields["total_marks"].is_finite()
            and current_rubric_total > fields["total_marks"]
        ):
            errors.append("Total marks cannot be lower than the existing rubric total.")
        for slot in examination.slots:
            if slot.examiner_id not in fields["examiner_ids"]:
                errors.append(
                    "An examiner with existing slots cannot be unassigned."
                )
                break
            if (
                fields["starts_at"]
                and fields["ends_at"]
                and (
                    to_utc(slot.starts_at) < fields["starts_at"]
                    or to_utc(slot.ends_at) > fields["ends_at"]
                )
            ):
                errors.append(
                    "Examination dates cannot exclude an existing examiner slot."
                )
                break

    return fields, selected_examiners, errors


def save_examination(examination=None):
    if request.method == "POST":
        fields, selected_examiners, errors = parse_exam_form(examination)
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template(
                "admin/examination_form.html",
                examination=examination,
                courses=Course.query.order_by(Course.course_code).all(),
                examiners=get_examiner_options(examination),
                form_data=request.form,
            )

        if examination is None:
            examination = Examination()
        examination.title = fields["title"]
        examination.description = fields["description"] or None
        examination.course_id = fields["course_id"]
        for field_name in (
            "starts_at",
            "ends_at",
            "slot_creation_starts_at",
            "slot_creation_ends_at",
            "booking_starts_at",
            "booking_ends_at",
            "cancellation_deadline",
            "question_paper_releases_at",
            "duration_minutes",
            "total_marks",
            "status",
        ):
            setattr(examination, field_name, fields[field_name])
        examination.examiners = selected_examiners
        db.session.add(examination)
        if commit_changes("The examination could not be saved. Check its values."):
            flash("Examination saved.", "success")
            return redirect(url_for("admin.examination_detail", examination_id=examination.id))

    return render_template(
        "admin/examination_form.html",
        examination=examination,
        courses=Course.query.order_by(Course.course_code).all(),
        examiners=get_examiner_options(examination),
        form_data=request.form,
    )


@admin.route("/examinations")
def examinations():
    search_text = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    query = Examination.query.join(Course)
    if search_text:
        pattern = f"%{search_text}%"
        query = query.filter(
            or_(Examination.title.ilike(pattern), Course.name.ilike(pattern),
                Course.course_code.ilike(pattern))
        )
    if status in ("draft", "published", "completed", "cancelled"):
        query = query.filter(Examination.status == status)
    return render_template(
        "admin/examinations.html",
        examinations=query.order_by(Examination.starts_at.desc()).all(),
        search_text=search_text,
        selected_status=status,
    )


@admin.route("/examinations/new", methods=["GET", "POST"])
def create_examination():
    return save_examination()


@admin.route("/examinations/<int:examination_id>", methods=["GET"])
def examination_detail(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    return render_template("admin/examination_detail.html", examination=examination)


@admin.route("/examinations/<int:examination_id>/edit", methods=["GET", "POST"])
def edit_examination(examination_id):
    return save_examination(db.get_or_404(Examination, examination_id))


@admin.post("/examinations/<int:examination_id>/toggle-status")
def toggle_examination_status(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    if examination.status == "draft":
        examination.status = "published"
    elif examination.status == "published":
        examination.status = "draft"
    else:
        flash("Completed or cancelled examinations cannot be activated.", "danger")
        return redirect(url_for("admin.examination_detail", examination_id=examination.id))
    db.session.commit()
    flash("Examination status updated.", "success")
    return redirect(url_for("admin.examination_detail", examination_id=examination.id))


@admin.route(
    "/examinations/<int:examination_id>/rubric", methods=["GET", "POST"]
)
def manage_rubric(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    if request.method == "POST":
        criterion = request.form.get("criterion", "").strip()
        description = request.form.get("description", "").strip()
        try:
            max_score = Decimal(request.form.get("max_score", ""))
        except InvalidOperation:
            max_score = Decimal("0")
        if (
            not criterion
            or len(criterion) > 120
            or not max_score.is_finite()
            or max_score <= 0
        ):
            flash("Enter a criterion and a maximum score greater than zero.", "danger")
        elif (
            sum(
                (Decimal(str(item.max_score)) for item in examination.rubric),
                Decimal("0"),
            )
            + max_score
            > Decimal(str(examination.total_marks))
        ):
            flash("Rubric criteria cannot exceed the examination's total marks.", "danger")
        else:
            db.session.add(
                ExaminationRubric(
                    examination=examination,
                    criterion=criterion,
                    description=description or None,
                    max_score=float(max_score),
                )
            )
            if commit_changes(
                "That criterion already exists for this examination."
            ):
                flash("Rubric criterion added.", "success")
                return redirect(
                    url_for("admin.manage_rubric", examination_id=examination.id)
                )
    return render_template("admin/rubric.html", examination=examination)


@admin.route(
    "/rubric/<int:criterion_id>/edit", methods=["GET", "POST"]
)
def edit_rubric(criterion_id):
    criterion = db.get_or_404(ExaminationRubric, criterion_id)
    if criterion.evaluation_details:
        flash("A criterion used in an evaluation cannot be edited.", "danger")
        return redirect(
            url_for("admin.manage_rubric", examination_id=criterion.examination_id)
        )
    if request.method == "POST":
        name = request.form.get("criterion", "").strip()
        description = request.form.get("description", "").strip()
        try:
            max_score = Decimal(request.form.get("max_score", ""))
        except InvalidOperation:
            max_score = Decimal("0")
        if (
            not name
            or len(name) > 120
            or not max_score.is_finite()
            or max_score <= 0
        ):
            flash("Enter a criterion and a maximum score greater than zero.", "danger")
        elif (
            sum(
                (
                    Decimal(str(item.max_score))
                    for item in criterion.examination.rubric
                    if item.id != criterion.id
                ),
                Decimal("0"),
            )
            + max_score
            > Decimal(str(criterion.examination.total_marks))
        ):
            flash("Rubric criteria cannot exceed the examination's total marks.", "danger")
        else:
            criterion.criterion = name
            criterion.description = description or None
            criterion.max_score = float(max_score)
            if commit_changes(
                "That criterion already exists for this examination."
            ):
                flash("Rubric criterion updated.", "success")
                return redirect(
                    url_for(
                        "admin.manage_rubric",
                        examination_id=criterion.examination_id,
                    )
                )
    return render_template("admin/rubric_form.html", rubric=criterion)


@admin.post("/rubric/<int:criterion_id>/delete")
def delete_rubric(criterion_id):
    criterion = db.get_or_404(ExaminationRubric, criterion_id)
    examination_id = criterion.examination_id
    if criterion.evaluation_details:
        flash("A criterion used in an evaluation cannot be deleted.", "danger")
    else:
        db.session.delete(criterion)
        if commit_changes("The criterion could not be deleted."):
            flash("Rubric criterion deleted.", "success")
    return redirect(url_for("admin.manage_rubric", examination_id=examination_id))


@admin.route("/examiners")
def examiners():
    search_text = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    query = ExaminerProfile.query.join(User)
    if search_text:
        pattern = f"%{search_text}%"
        query = query.filter(
            or_(
                ExaminerProfile.full_name.ilike(pattern),
                ExaminerProfile.department.ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    if status == "pending":
        query = query.filter(ExaminerProfile.is_approved.is_(False))
    elif status == "approved":
        query = query.filter(ExaminerProfile.is_approved.is_(True))
    elif status == "inactive":
        query = query.filter(User.is_active.is_(False))
    profiles = query.order_by(ExaminerProfile.full_name).all()
    return render_template(
        "admin/examiners.html",
        examiners=profiles,
        search_text=search_text,
        selected_status=status,
    )


@admin.route("/examiners/<int:examiner_id>")
def examiner_detail(examiner_id):
    examiner = db.get_or_404(ExaminerProfile, examiner_id)
    assigned_slots = ExaminationSlot.query.filter_by(examiner_id=examiner.id).all()
    return render_template(
        "admin/examiner_detail.html",
        examiner=examiner,
        assigned_slots=assigned_slots,
        courses=Course.query.filter_by(is_active=True).order_by(Course.course_code).all(),
    )


@admin.post("/examiners/<int:examiner_id>/eligible-courses")
def update_examiner_courses(examiner_id):
    examiner = db.get_or_404(ExaminerProfile, examiner_id)
    course_ids = []
    try:
        course_ids = [int(value) for value in request.form.getlist("course_ids")]
    except ValueError:
        flash("Select valid courses.", "danger")
        return redirect(url_for("admin.examiner_detail", examiner_id=examiner.id))

    courses = Course.query.filter(
        Course.id.in_(course_ids or [-1]),
        Course.is_active.is_(True),
    ).all()
    if len(courses) != len(set(course_ids)):
        flash("Select only active, existing courses.", "danger")
    elif len(course_ids) != len(set(course_ids)):
        flash("A course can only be selected once.", "danger")
    else:
        assigned_exam_ids = {item.id for item in examiner.examinations}
        changed_eligibility = {
            course.id for course in examiner.eligible_courses
        } != set(course_ids)
        if changed_eligibility and assigned_exam_ids:
            assigned_courses = {
                item.course_id for item in examiner.examinations
            }
            if not assigned_courses.issubset(set(course_ids)):
                flash(
                    "Keep course eligibility for all examinations already assigned.",
                    "danger",
                )
                return redirect(
                    url_for("admin.examiner_detail", examiner_id=examiner.id)
                )
        examiner.eligible_courses = courses
        db.session.commit()
        flash("Examiner course eligibility updated.", "success")
    return redirect(url_for("admin.examiner_detail", examiner_id=examiner.id))


@admin.post("/examiners/<int:examiner_id>/approve")
def approve_examiner(examiner_id):
    examiner = db.get_or_404(ExaminerProfile, examiner_id)
    examiner.is_approved = True
    db.session.commit()
    flash("Examiner approved.", "success")
    return redirect(url_for("admin.examiner_detail", examiner_id=examiner.id))


@admin.post("/examiners/<int:examiner_id>/toggle-active")
def toggle_examiner_active(examiner_id):
    examiner = db.get_or_404(ExaminerProfile, examiner_id)
    examiner.user.is_active = not examiner.user.is_active
    db.session.commit()
    flash(
        "Examiner account activated."
        if examiner.user.is_active
        else "Examiner account deactivated.",
        "success",
    )
    return redirect(url_for("admin.examiner_detail", examiner_id=examiner.id))


@admin.route("/students")
def students():
    search_text = request.args.get("q", "").strip()
    query = StudentProfile.query.join(User).join(Course)
    if search_text:
        pattern = f"%{search_text}%"
        query = query.filter(
            or_(
                StudentProfile.full_name.ilike(pattern),
                StudentProfile.student_id.ilike(pattern),
                User.email.ilike(pattern),
                Course.course_code.ilike(pattern),
                Course.name.ilike(pattern),
            )
        )
    return render_template(
        "admin/students.html",
        students=query.order_by(StudentProfile.full_name).all(),
        search_text=search_text,
    )


@admin.route("/students/<int:student_id>")
def student_detail(student_id):
    student = db.get_or_404(StudentProfile, student_id)
    bookings = (
        Booking.query.join(ExaminationSlot)
        .filter(Booking.student_id == student.id)
        .order_by(Booking.booked_at.desc())
        .all()
    )
    return render_template(
        "admin/student_detail.html", student=student, bookings=bookings
    )


@admin.route("/bookings")
def bookings():
    search_text = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    query = (
        Booking.query.join(StudentProfile)
        .join(ExaminationSlot)
        .join(Examination)
        .join(ExaminerProfile, ExaminationSlot.examiner_id == ExaminerProfile.id)
    )
    if search_text:
        pattern = f"%{search_text}%"
        query = query.join(User, StudentProfile.user_id == User.id).filter(
            or_(
                StudentProfile.full_name.ilike(pattern),
                StudentProfile.student_id.ilike(pattern),
                User.email.ilike(pattern),
                Examination.title.ilike(pattern),
                ExaminerProfile.full_name.ilike(pattern),
            )
        )
    if status in ("booked", "cancelled", "completed"):
        query = query.filter(Booking.status == status)
    return render_template(
        "admin/bookings.html",
        bookings=query.order_by(Booking.booked_at.desc()).all(),
        search_text=search_text,
        selected_status=status,
    )


@admin.route(
    "/examinations/<int:examination_id>/question-paper",
    methods=["GET", "POST"],
)
def manage_question_paper(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    if request.method == "POST":
        uploaded_file = request.files.get("question_paper")
        if uploaded_file is None or not uploaded_file.filename:
            flash("Choose a PDF question paper to upload.", "danger")
        else:
            original_filename = secure_filename(uploaded_file.filename)
            if not original_filename or not original_filename.lower().endswith(".pdf"):
                flash("Only PDF question papers are accepted.", "danger")
            else:
                signature = uploaded_file.stream.read(5)
                uploaded_file.stream.seek(0)
                if signature != b"%PDF-":
                    flash("The selected file is not a valid PDF.", "danger")
                else:
                    upload_folder = current_app.config.get(
                        "QUESTION_PAPER_UPLOAD_FOLDER",
                        os.path.join(current_app.instance_path, "question_papers"),
                    )
                    os.makedirs(upload_folder, exist_ok=True)
                    stored_filename = f"{uuid.uuid4().hex}.pdf"
                    saved_path = os.path.join(upload_folder, stored_filename)
                    uploaded_file.save(saved_path)
                    old_filename = (
                        examination.question_paper.stored_filename
                        if examination.question_paper
                        else None
                    )
                    if examination.question_paper:
                        examination.question_paper.original_filename = original_filename
                        examination.question_paper.stored_filename = stored_filename
                    else:
                        examination.question_paper = QuestionPaper(
                            original_filename=original_filename,
                            stored_filename=stored_filename,
                        )
                    try:
                        db.session.commit()
                    except SQLAlchemyError:
                        db.session.rollback()
                        if os.path.exists(saved_path):
                            os.remove(saved_path)
                        raise
                    if old_filename:
                        old_path = os.path.join(upload_folder, old_filename)
                        if os.path.exists(old_path):
                            os.remove(old_path)
                    flash("Question paper uploaded.", "success")
                    return redirect(
                        url_for(
                            "admin.examination_detail",
                            examination_id=examination.id,
                        )
                    )
    return render_template("admin/question_paper.html", examination=examination)


@admin.post("/question-papers/<int:paper_id>/delete")
def delete_question_paper(paper_id):
    paper = db.get_or_404(QuestionPaper, paper_id)
    examination_id = paper.examination_id
    upload_folder = current_app.config.get(
        "QUESTION_PAPER_UPLOAD_FOLDER",
        os.path.join(current_app.instance_path, "question_papers"),
    )
    stored_filename = paper.stored_filename
    db.session.delete(paper)
    db.session.commit()
    stored_path = os.path.join(upload_folder, stored_filename)
    if os.path.exists(stored_path):
        os.remove(stored_path)
    flash("Question paper deleted.", "success")
    return redirect(
        url_for("admin.examination_detail", examination_id=examination_id)
    )
