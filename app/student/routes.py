from datetime import date, datetime, time, timedelta, timezone

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.extensions import db
from app.models import (
    Booking,
    Course,
    Evaluation,
    Examination,
    ExaminationSlot,
    ExaminerProfile,
    User,
)
from app.student import student


ACTIVE_BOOKING_STATUSES = ("booked", "completed")


@student.before_request
@login_required
def require_student():
    if current_user.role != "student" or current_user.student_profile is None:
        abort(403)


def current_student():
    return current_user.student_profile


def to_utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def booking_period_is_open(examination, now=None):
    now = now or datetime.now(timezone.utc)
    return (
        examination.status == "published"
        and examination.course.is_active
        and to_utc(examination.booking_starts_at) <= now
        < to_utc(examination.booking_ends_at)
    )


def student_has_active_booking(examination):
    return (
        Booking.query.join(ExaminationSlot)
        .filter(
            Booking.student_id == current_student().id,
            Booking.status.in_(ACTIVE_BOOKING_STATUSES),
            ExaminationSlot.examination_id == examination.id,
        )
        .first()
        is not None
    )


def available_slots_query(examination, examiner_id=None, now=None):
    now = now or datetime.now(timezone.utc)
    occupied_count = (
        select(func.count(Booking.id))
        .where(
            Booking.slot_id == ExaminationSlot.id,
            Booking.status.in_(ACTIVE_BOOKING_STATUSES),
        )
        .correlate(ExaminationSlot)
        .scalar_subquery()
    )
    query = (
        ExaminationSlot.query.join(ExaminerProfile)
        .join(User, ExaminerProfile.user_id == User.id)
        .filter(
            ExaminationSlot.examination_id == examination.id,
            ExaminationSlot.is_open.is_(True),
            ExaminationSlot.starts_at > now,
            ExaminationSlot.starts_at >= examination.starts_at,
            ExaminationSlot.ends_at <= examination.ends_at,
            ExaminerProfile.is_approved.is_(True),
            User.is_active.is_(True),
            ExaminerProfile.examinations.any(Examination.id == examination.id),
            ExaminerProfile.eligible_courses.any(
                Course.id == examination.course_id
            ),
            occupied_count < ExaminationSlot.capacity,
        )
    )
    if examiner_id is not None:
        query = query.filter(ExaminationSlot.examiner_id == examiner_id)
    return query.order_by(ExaminationSlot.starts_at)


def lock_slot_for_booking(slot_id):
    # SQLite serializes writers; take its write lock before checking capacity.
    db.session.execute(
        update(ExaminationSlot)
        .where(ExaminationSlot.id == slot_id)
        .values(is_open=ExaminationSlot.is_open)
        .execution_options(synchronize_session=False)
    )


def lock_slot_for_cancellation(booking_id):
    slot_id = select(Booking.slot_id).where(Booking.id == booking_id).scalar_subquery()
    db.session.execute(
        update(ExaminationSlot)
        .where(ExaminationSlot.id == slot_id)
        .values(is_open=ExaminationSlot.is_open)
        .execution_options(synchronize_session=False)
    )


def available_examinations(search_text="", course_id=None, exam_date=None):
    now = datetime.now(timezone.utc)
    query = (
        Examination.query.join(Course)
        .filter(
            Examination.status == "published",
            Course.is_active.is_(True),
            Examination.booking_starts_at <= now,
            Examination.booking_ends_at > now,
        )
        .order_by(Examination.starts_at, Examination.title)
    )
    if search_text:
        query = query.filter(Examination.title.ilike(f"%{search_text}%"))
    if course_id:
        query = query.filter(Examination.course_id == course_id)
    if exam_date:
        start_of_day = datetime.combine(exam_date, time.min, timezone.utc)
        end_of_day = start_of_day + timedelta(days=1)
        query = query.filter(
            Examination.starts_at >= start_of_day,
            Examination.starts_at < end_of_day,
        )

    examinations = []
    for examination in query.all():
        if (
            not student_has_active_booking(examination)
            and available_slots_query(examination, now=now).first() is not None
        ):
            examinations.append(examination)
    return examinations


def get_available_examination(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    if (
        not booking_period_is_open(examination)
        or student_has_active_booking(examination)
        or available_slots_query(examination).first() is None
    ):
        abort(404)
    return examination


def get_eligible_examiner(examination, examiner_id):
    examiner = (
        ExaminerProfile.query.join(User)
        .filter(
            ExaminerProfile.id == examiner_id,
            ExaminerProfile.is_approved.is_(True),
            User.is_active.is_(True),
            ExaminerProfile.examinations.any(Examination.id == examination.id),
            ExaminerProfile.eligible_courses.any(
                Course.id == examination.course_id
            ),
        )
        .first()
    )
    if examiner is None:
        abort(404)
    return examiner


def booking_error(slot, now=None):
    now = now or datetime.now(timezone.utc)
    examination = slot.examination
    examiner = slot.examiner

    if not booking_period_is_open(examination, now):
        return "Student booking is not currently open for this examination."
    if (
        not examiner.is_approved
        or not examiner.user.is_active
        or examination not in examiner.examinations
        or examination.course not in examiner.eligible_courses
    ):
        return "This examiner is no longer eligible for the examination."
    if (
        not slot.is_open
        or to_utc(slot.starts_at) <= now
        or to_utc(slot.starts_at) < to_utc(examination.starts_at)
        or to_utc(slot.ends_at) > to_utc(examination.ends_at)
    ):
        return "This slot is closed or is no longer available."
    if (
        Booking.query.filter(
            Booking.slot_id == slot.id,
            Booking.status.in_(ACTIVE_BOOKING_STATUSES),
        ).count()
        >= slot.capacity
    ):
        return "This slot is full."
    if student_has_active_booking(examination):
        return "You already have a booking for this examination."

    overlaps = (
        Booking.query.join(ExaminationSlot)
        .filter(
            Booking.student_id == current_student().id,
            Booking.status.in_(ACTIVE_BOOKING_STATUSES),
            ExaminationSlot.starts_at < slot.ends_at,
            ExaminationSlot.ends_at > slot.starts_at,
        )
        .first()
    )
    if overlaps is not None:
        return "This slot overlaps another examination in your schedule."
    return None


def get_student_booking(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if booking.student_id != current_student().id:
        abort(404)
    return booking


@student.route("/")
@student.route("/dashboard")
def dashboard():
    now = datetime.now(timezone.utc)
    profile = current_student()
    active_bookings = Booking.query.filter_by(
        student_id=profile.id, status="booked"
    )
    upcoming_examinations = (
        Booking.query.join(ExaminationSlot)
        .filter(
            Booking.student_id == profile.id,
            Booking.status == "booked",
            ExaminationSlot.starts_at > now,
        )
        .count()
    )
    published_results = (
        Evaluation.query.join(Booking)
        .filter(
            Booking.student_id == profile.id,
            Evaluation.submitted_at.isnot(None),
        )
        .count()
    )
    examination_list = available_examinations()
    statistics = {
        "examinations": len(examination_list),
        "slots": sum(
            available_slots_query(examination, now=now).count()
            for examination in examination_list
        ),
        "upcoming": upcoming_examinations,
        "bookings": active_bookings.count(),
        "results": published_results,
    }
    return render_template(
        "student/dashboard.html",
        statistics=statistics,
        upcoming_bookings=(
            Booking.query.join(ExaminationSlot)
            .filter(
                Booking.student_id == profile.id,
                Booking.status == "booked",
                ExaminationSlot.starts_at > now,
            )
            .order_by(ExaminationSlot.starts_at)
            .limit(5)
            .all()
        ),
    )


@student.route("/examinations")
def examinations():
    search_text = request.args.get("q", "").strip()
    course_id = request.args.get("course_id", type=int)
    date_text = request.args.get("date", "").strip()
    exam_date = None
    if date_text:
        try:
            exam_date = date.fromisoformat(date_text)
        except ValueError:
            flash("Enter a valid examination date.", "danger")

    return render_template(
        "student/examinations.html",
        examinations=available_examinations(
            search_text=search_text,
            course_id=course_id,
            exam_date=exam_date,
        ),
        courses=Course.query.filter_by(is_active=True)
        .order_by(Course.name)
        .all(),
        search_text=search_text,
        selected_course_id=course_id,
        selected_date=date_text,
    )


@student.route("/examinations/<int:examination_id>")
def examination_detail(examination_id):
    examination = get_available_examination(examination_id)
    return render_template("student/examination_detail.html", examination=examination)


@student.route("/examinations/<int:examination_id>/examiners")
def examiners(examination_id):
    examination = get_available_examination(examination_id)
    available_slots = available_slots_query(examination).all()
    slots_by_examiner = {}
    for slot in available_slots:
        slots_by_examiner.setdefault(slot.examiner, []).append(slot)
    return render_template(
        "student/examiners.html",
        examination=examination,
        examiner_slots=sorted(
            slots_by_examiner.items(),
            key=lambda item: item[0].full_name.lower(),
        ),
    )


@student.route(
    "/examinations/<int:examination_id>/examiners/<int:examiner_id>/slots"
)
def examiner_slots(examination_id, examiner_id):
    examination = get_available_examination(examination_id)
    examiner = get_eligible_examiner(examination, examiner_id)
    slots = available_slots_query(examination, examiner_id=examiner.id).all()
    if not slots:
        abort(404)
    return render_template(
        "student/slots.html",
        examination=examination,
        examiner=examiner,
        slots=slots,
    )


@student.route("/slots/<int:slot_id>/confirm", methods=["GET", "POST"])
def confirm_booking(slot_id):
    if request.method == "POST":
        try:
            lock_slot_for_booking(slot_id)
        except OperationalError:
            db.session.rollback()
            flash("The slot is busy. Please refresh and try again.", "warning")
            return redirect(url_for("student.examinations"))

    slot = db.get_or_404(ExaminationSlot, slot_id)
    if request.method == "POST":
        db.session.refresh(slot)
        examination = slot.examination
    else:
        examination = get_available_examination(slot.examination_id)
        get_eligible_examiner(examination, slot.examiner_id)
    error = booking_error(slot)
    if error:
        if request.method == "POST":
            db.session.rollback()
            flash(error, "danger")
            return redirect(url_for("student.examinations"))
        abort(404)

    if request.method == "POST":
        occupied_before_booking = (
            Booking.query.filter(
                Booking.slot_id == slot.id,
                Booking.status.in_(ACTIVE_BOOKING_STATUSES),
            ).count()
        )
        booking = Booking(student=current_student(), slot=slot, status="booked")
        db.session.add(booking)
        if occupied_before_booking + 1 >= slot.capacity:
            slot.is_open = False
        try:
            db.session.commit()
        except (IntegrityError, OperationalError):
            db.session.rollback()
            flash(
                "The slot could not be booked. It may have just been taken.",
                "danger",
            )
            return redirect(
                url_for(
                    "student.examiner_slots",
                    examination_id=examination.id,
                    examiner_id=slot.examiner_id,
                )
            )
        flash("Your examination slot has been booked.", "success")
        return redirect(url_for("student.booking_detail", booking_id=booking.id))

    return render_template("student/booking_confirmation.html", slot=slot)


@student.route("/bookings")
def bookings():
    view = request.args.get("view", "all")
    if view not in ("all", "upcoming", "previous", "cancelled"):
        view = "all"
    now = datetime.now(timezone.utc)
    query = Booking.query.join(ExaminationSlot).filter(
        Booking.student_id == current_student().id
    )
    if view == "upcoming":
        query = query.filter(
            Booking.status == "booked",
            ExaminationSlot.starts_at > now,
        )
    elif view == "previous":
        query = query.filter(
            or_(
                Booking.status == "completed",
                (
                    (Booking.status == "booked")
                    & (ExaminationSlot.starts_at <= now)
                ),
            )
        )
    elif view == "cancelled":
        query = query.filter(Booking.status == "cancelled")
    return render_template(
        "student/bookings.html",
        bookings=query.order_by(ExaminationSlot.starts_at.desc()).all(),
        selected_view=view,
    )


@student.route("/bookings/<int:booking_id>")
def booking_detail(booking_id):
    booking = get_student_booking(booking_id)
    can_cancel = (
        booking.status == "booked"
        and datetime.now(timezone.utc)
        < to_utc(booking.slot.examination.cancellation_deadline)
    )
    return render_template(
        "student/booking_detail.html",
        booking=booking,
        can_cancel=can_cancel,
    )


@student.post("/bookings/<int:booking_id>/cancel")
def cancel_booking(booking_id):
    try:
        lock_slot_for_cancellation(booking_id)
    except OperationalError:
        db.session.rollback()
        flash("The booking is busy. Please refresh and try again.", "warning")
        return redirect(url_for("student.bookings"))
    booking = get_student_booking(booking_id)
    db.session.refresh(booking)
    booking_id = booking.id
    now = datetime.now(timezone.utc)
    if booking.status != "booked":
        db.session.rollback()
        flash("Only active bookings can be cancelled.", "danger")
    elif now >= to_utc(booking.slot.examination.cancellation_deadline):
        db.session.rollback()
        flash("The cancellation deadline has passed.", "danger")
    else:
        booking.status = "cancelled"
        booking.cancelled_at = now
        slot = booking.slot
        if (
            booking_period_is_open(slot.examination, now)
            and to_utc(slot.starts_at) > now
            and Booking.query.filter(
                Booking.slot_id == slot.id,
                Booking.status.in_(ACTIVE_BOOKING_STATUSES),
                Booking.id != booking.id,
            ).count()
            < slot.capacity
        ):
            slot.is_open = True
        try:
            db.session.commit()
        except (IntegrityError, OperationalError):
            db.session.rollback()
            flash("The booking could not be cancelled. Please try again.", "danger")
            return redirect(url_for("student.booking_detail", booking_id=booking_id))
        flash("Your booking has been cancelled.", "success")
    return redirect(url_for("student.booking_detail", booking_id=booking_id))


def student_results_query():
    return (
        Evaluation.query.join(Booking)
        .join(ExaminationSlot)
        .filter(
            Booking.student_id == current_student().id,
            Evaluation.submitted_at.isnot(None),
        )
        .order_by(ExaminationSlot.starts_at.desc())
    )


@student.route("/results")
def results():
    return render_template(
        "student/results.html",
        evaluations=student_results_query().all(),
    )


@student.route("/results/<int:evaluation_id>")
def result_detail(evaluation_id):
    evaluation = student_results_query().filter_by(id=evaluation_id).first_or_404()
    return render_template("student/result_detail.html", evaluation=evaluation)


@student.route("/profile", methods=["GET", "POST"])
def profile():
    student_profile = current_student()
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        contact_number = request.form.get("contact_number", "").strip()
        if not full_name or not contact_number:
            flash("Name and contact number are required.", "danger")
        elif len(full_name) > 120 or len(contact_number) > 30:
            flash("One or more fields exceed the allowed length.", "danger")
        else:
            student_profile.full_name = full_name
            student_profile.contact_number = contact_number
            db.session.commit()
            flash("Your profile has been updated.", "success")
            return redirect(url_for("student.profile"))
    return render_template(
        "student/profile.html",
        profile=student_profile,
        form_data=request.form,
    )
