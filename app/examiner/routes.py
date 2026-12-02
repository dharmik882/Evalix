from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from flask import (
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from app.examiner import examiner
from app.extensions import db
from app.models import (
    Booking,
    Evaluation,
    EvaluationDetail,
    Examination,
    ExaminationSlot,
    MeetingSession,
)


@examiner.before_request
@login_required
def require_approved_examiner():
    if current_user.role != "examiner":
        abort(403)
    if (
        current_user.examiner_profile is None
        or not current_user.examiner_profile.is_approved
    ):
        return redirect(url_for("auth.pending_approval"))


def current_examiner():
    return current_user.examiner_profile


def to_utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_datetime(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M").replace(
            tzinfo=timezone.utc
        )
    except (TypeError, ValueError):
        return None


def get_assigned_examination(examination_id):
    examination = db.get_or_404(Examination, examination_id)
    if examination not in current_examiner().examinations:
        abort(404)
    return examination


def get_owned_slot(slot_id):
    slot = db.get_or_404(ExaminationSlot, slot_id)
    if (
        slot.examiner_id != current_examiner().id
        or slot.examination not in current_examiner().examinations
    ):
        abort(404)
    return slot


def get_owned_booking(booking_id):
    booking = db.get_or_404(Booking, booking_id)
    if (
        booking.slot.examiner_id != current_examiner().id
        or booking.slot.examination not in current_examiner().examinations
        or booking.status not in ("booked", "completed")
    ):
        abort(404)
    return booking


def validate_slot(
    examination,
    starts_at,
    ends_at,
    capacity,
    slot=None,
    check_creation_window=True,
):
    errors = []
    now = datetime.now(timezone.utc)

    if starts_at is None or ends_at is None:
        errors.append("Enter valid slot start and end times.")
        return errors
    if starts_at <= now or ends_at <= starts_at:
        errors.append("The slot must start in the future and end after it starts.")
    if not (to_utc(examination.starts_at) <= starts_at
            and ends_at <= to_utc(examination.ends_at)):
        errors.append("The slot must fall within the examination schedule.")
    if capacity < 1:
        errors.append("Capacity must be at least one student.")
    elif capacity > 2**63 - 1:
        errors.append("Capacity exceeds the supported database range.")

    creation_start = to_utc(examination.slot_creation_starts_at)
    creation_end = to_utc(examination.slot_creation_ends_at)
    if check_creation_window and not creation_start <= now <= creation_end:
        errors.append("Slots can only be created during the configured creation period.")
    if examination.status != "published":
        errors.append("Slots can only be managed for active examinations.")

    overlap_query = ExaminationSlot.query.filter(
        ExaminationSlot.examiner_id == current_examiner().id,
        ExaminationSlot.starts_at < ends_at,
        ExaminationSlot.ends_at > starts_at,
    )
    if slot:
        overlap_query = overlap_query.filter(ExaminationSlot.id != slot.id)
    if overlap_query.first():
        errors.append("This time overlaps another slot assigned to you.")

    return errors


def slot_is_editable(slot):
    return (
        not slot.bookings
        and datetime.now(timezone.utc)
        < to_utc(slot.examination.booking_starts_at)
    )


@examiner.route("/")
@examiner.route("/dashboard")
def dashboard():
    profile = current_examiner()
    assigned_examination_ids = [examination.id for examination in profile.examinations]
    active_bookings = Booking.query.join(ExaminationSlot).filter(
        ExaminationSlot.examiner_id == profile.id,
        ExaminationSlot.examination_id.in_(assigned_examination_ids),
        Booking.status == "booked",
    )
    pending_evaluations = (
        Booking.query.join(ExaminationSlot)
        .outerjoin(Evaluation)
        .filter(
            ExaminationSlot.examiner_id == profile.id,
            ExaminationSlot.examination_id.in_(assigned_examination_ids),
            Booking.status == "completed",
            or_(Evaluation.id.is_(None), Evaluation.submitted_at.is_(None)),
        )
        .count()
    )
    completed_evaluations = (
        Evaluation.query.join(Booking)
        .join(ExaminationSlot)
        .filter(
            ExaminationSlot.examiner_id == profile.id,
            ExaminationSlot.examination_id.in_(assigned_examination_ids),
            Evaluation.submitted_at.isnot(None),
        )
        .count()
    )
    statistics = {
        "examinations": len(profile.examinations),
        "slots": ExaminationSlot.query.filter(
            ExaminationSlot.examiner_id == profile.id,
            ExaminationSlot.examination_id.in_(assigned_examination_ids),
        ).count(),
        "booked_students": active_bookings.count(),
        "pending_evaluations": pending_evaluations,
        "completed_evaluations": completed_evaluations,
    }
    return render_template("examiner/dashboard.html", statistics=statistics)


@examiner.route("/examinations")
def examinations():
    return render_template(
        "examiner/examinations.html",
        examinations=sorted(
            current_examiner().examinations,
            key=lambda item: item.starts_at,
        ),
    )


@examiner.route("/examinations/<int:examination_id>")
def examination_detail(examination_id):
    examination = get_assigned_examination(examination_id)
    slots = (
        ExaminationSlot.query.filter_by(
            examination_id=examination.id,
            examiner_id=current_examiner().id,
        )
        .order_by(ExaminationSlot.starts_at)
        .all()
    )
    return render_template(
        "examiner/examination_detail.html",
        examination=examination,
        slots=slots,
        editable_slot_ids={
            slot.id for slot in slots if slot_is_editable(slot)
        },
    )


@examiner.route(
    "/examinations/<int:examination_id>/slots/new", methods=["GET", "POST"]
)
def create_slot(examination_id):
    examination = get_assigned_examination(examination_id)
    if request.method == "POST":
        starts_at = parse_datetime(request.form.get("starts_at", ""))
        ends_at = parse_datetime(request.form.get("ends_at", ""))
        try:
            capacity = int(request.form.get("capacity", ""))
        except ValueError:
            capacity = 0
        errors = validate_slot(
            examination, starts_at, ends_at, capacity, check_creation_window=True
        )
        if errors:
            for error in errors:
                flash(error, "danger")
        else:
            slot = ExaminationSlot(
                examination=examination,
                examiner=current_examiner(),
                starts_at=starts_at,
                ends_at=ends_at,
                capacity=capacity,
                is_open=True,
            )
            db.session.add(slot)
            db.session.commit()
            flash("Examination slot created.", "success")
            return redirect(
                url_for(
                    "examiner.examination_detail",
                    examination_id=examination.id,
                )
            )
    return render_template(
        "examiner/slot_form.html",
        examination=examination,
        slot=None,
        form_data=request.form,
    )


@examiner.route("/slots/<int:slot_id>/edit", methods=["GET", "POST"])
def edit_slot(slot_id):
    slot = get_owned_slot(slot_id)
    if not slot_is_editable(slot):
        abort(409, "Slots with bookings or a started booking period cannot be edited.")

    if request.method == "POST":
        starts_at = parse_datetime(request.form.get("starts_at", ""))
        ends_at = parse_datetime(request.form.get("ends_at", ""))
        try:
            capacity = int(request.form.get("capacity", ""))
        except ValueError:
            capacity = 0
        errors = validate_slot(
            slot.examination,
            starts_at,
            ends_at,
            capacity,
            slot=slot,
            check_creation_window=False,
        )
        if errors:
            for error in errors:
                flash(error, "danger")
        else:
            slot.starts_at = starts_at
            slot.ends_at = ends_at
            slot.capacity = capacity
            db.session.commit()
            flash("Examination slot updated.", "success")
            return redirect(
                url_for(
                    "examiner.examination_detail",
                    examination_id=slot.examination_id,
                )
            )
    return render_template(
        "examiner/slot_form.html",
        examination=slot.examination,
        slot=slot,
        form_data=request.form,
    )


@examiner.post("/slots/<int:slot_id>/delete")
def delete_slot(slot_id):
    slot = get_owned_slot(slot_id)
    if not slot_is_editable(slot):
        abort(409, "Slots with bookings or a started booking period cannot be deleted.")
    examination_id = slot.examination_id
    db.session.delete(slot)
    db.session.commit()
    flash("Examination slot deleted.", "success")
    return redirect(
        url_for("examiner.examination_detail", examination_id=examination_id)
    )


@examiner.route("/slots")
def slots():
    assigned_examination_ids = [
        examination.id for examination in current_examiner().examinations
    ]
    examiner_slots = (
        ExaminationSlot.query.filter(
            ExaminationSlot.examiner_id == current_examiner().id,
            ExaminationSlot.examination_id.in_(assigned_examination_ids),
        )
        .order_by(ExaminationSlot.starts_at)
        .all()
    )
    return render_template(
        "examiner/slots.html",
        slots=examiner_slots,
        editable_slot_ids={
            slot.id for slot in examiner_slots if slot_is_editable(slot)
        },
    )


@examiner.route("/slots/<int:slot_id>/bookings")
def slot_bookings(slot_id):
    slot = get_owned_slot(slot_id)
    slot_bookings = (
        Booking.query.filter(
            Booking.slot_id == slot.id,
            Booking.status.in_(("booked", "completed")),
        )
        .order_by(Booking.booked_at)
        .all()
    )
    return render_template(
        "examiner/bookings.html",
        bookings=slot_bookings,
        slot=slot,
    )


@examiner.route("/bookings")
def bookings():
    assigned_examination_ids = [
        examination.id for examination in current_examiner().examinations
    ]
    bookings = (
        Booking.query.join(ExaminationSlot)
        .filter(
            ExaminationSlot.examiner_id == current_examiner().id,
            ExaminationSlot.examination_id.in_(assigned_examination_ids),
            Booking.status.in_(("booked", "completed")),
        )
        .order_by(ExaminationSlot.starts_at)
        .all()
    )
    return render_template("examiner/bookings.html", bookings=bookings)


@examiner.route("/bookings/<int:booking_id>")
def booking_detail(booking_id):
    booking = get_owned_booking(booking_id)
    return render_template("examiner/booking_detail.html", booking=booking)


@examiner.route("/bookings/<int:booking_id>/evaluation", methods=["GET", "POST"])
def evaluate_booking(booking_id):
    booking = get_owned_booking(booking_id)
    if booking.status != "completed":
        flash("Complete the examination meeting before submitting an evaluation.", "warning")
        return redirect(url_for("examiner.booking_detail", booking_id=booking.id))

    evaluation = booking.evaluation
    if evaluation and evaluation.submitted_at is not None:
        abort(409, "This evaluation has already been submitted.")

    criteria = sorted(
        booking.slot.examination.rubric,
        key=lambda criterion: criterion.id,
    )
    if request.method == "POST":
        remarks = request.form.get("remarks", "").strip()
        observations = request.form.get("observations", "").strip()
        errors = []
        scores = []
        if len(remarks) > 5000 or len(observations) > 5000:
            errors.append("Remarks and observations cannot exceed 5000 characters.")

        for criterion in criteria:
            raw_score = request.form.get(f"score_{criterion.id}", "").strip()
            comment = request.form.get(f"comment_{criterion.id}", "").strip()
            try:
                score = Decimal(raw_score)
            except InvalidOperation:
                errors.append(f"Enter a valid score for {criterion.criterion}.")
                continue
            if not score.is_finite() or score < 0 or score > Decimal(str(criterion.max_score)):
                errors.append(
                    f"The score for {criterion.criterion} must be between 0 and "
                    f"{criterion.max_score}."
                )
                continue
            if len(comment) > 2000:
                errors.append(
                    f"The comment for {criterion.criterion} cannot exceed 2000 characters."
                )
                continue
            scores.append((criterion, score, comment))

        if criteria:
            total_score = sum((score for _, score, _ in scores), Decimal("0"))
        else:
            try:
                total_score = Decimal(request.form.get("total_score", "").strip())
            except InvalidOperation:
                total_score = Decimal("-1")
            if not total_score.is_finite() or total_score < 0:
                errors.append("Enter a valid total score.")
        if total_score.is_finite() and total_score > Decimal(
            str(booking.slot.examination.total_marks)
        ):
            errors.append("The total score cannot exceed the examination's maximum marks.")

        if errors:
            for error in errors:
                flash(error, "danger")
        else:
            if evaluation is None:
                evaluation = Evaluation(
                    booking=booking,
                    examiner=current_examiner(),
                )
            evaluation.total_score = float(total_score)
            evaluation.remarks = remarks or None
            evaluation.observations = observations or None
            evaluation.submitted_at = datetime.now(timezone.utc)
            evaluation.details.clear()
            for criterion, score, comment in scores:
                evaluation.details.append(
                    EvaluationDetail(
                        rubric_criterion=criterion,
                        score=float(score),
                        comment=comment or None,
                    )
                )
            db.session.add(evaluation)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash("This evaluation could not be saved.", "danger")
            else:
                flash("Evaluation submitted and published to the student.", "success")
                return redirect(
                    url_for("examiner.booking_detail", booking_id=booking.id)
                )

    return render_template(
        "examiner/evaluation_form.html",
        booking=booking,
        evaluation=evaluation,
        criteria=criteria,
        form_data=request.form,
    )


@examiner.route("/meetings")
def meetings():
    assigned_examination_ids = [
        examination.id for examination in current_examiner().examinations
    ]
    meetings = (
        Booking.query.join(ExaminationSlot)
        .filter(
            ExaminationSlot.examiner_id == current_examiner().id,
            ExaminationSlot.examination_id.in_(assigned_examination_ids),
            Booking.status.in_(("booked", "completed")),
        )
        .order_by(ExaminationSlot.starts_at)
        .all()
    )
    return render_template("examiner/meetings.html", bookings=meetings)


@examiner.route("/bookings/<int:booking_id>/meeting", methods=["GET", "POST"])
def manage_meeting(booking_id):
    booking = get_owned_booking(booking_id)

    meeting = booking.meeting_session
    if request.method == "POST":
        link = request.form.get("meeting_link", "").strip()
        status = request.form.get("status", "")
        parsed_link = urlparse(link)
        if len(link) > 500:
            flash("Meeting link cannot exceed 500 characters.", "danger")
        elif link and (
            parsed_link.scheme not in ("http", "https") or not parsed_link.netloc
        ):
            flash("Enter a valid HTTP or HTTPS meeting link.", "danger")
        elif status not in ("scheduled", "completed", "cancelled"):
            flash("Select a valid meeting status.", "danger")
        else:
            if meeting is None:
                meeting = MeetingSession(
                    booking=booking,
                    examiner=current_examiner(),
                )
            meeting.meeting_link = link or None
            meeting.status = status
            if status == "completed":
                booking.status = "completed"
            elif status == "scheduled" and booking.status == "completed":
                booking.status = "booked"
            db.session.add(meeting)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash("A meeting record already exists for this booking.", "danger")
            else:
                flash("Meeting details updated.", "success")
                return redirect(url_for("examiner.meetings"))

    return render_template(
        "examiner/meeting_form.html",
        booking=booking,
        meeting=meeting,
        form_data=request.form,
    )
