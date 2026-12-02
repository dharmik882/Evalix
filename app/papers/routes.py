import os
from datetime import datetime, timezone

from flask import abort, current_app, send_from_directory
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Booking, ExaminationSlot, QuestionPaper
from app.papers import papers


@papers.get("/<int:paper_id>")
@login_required
def download(paper_id):
    paper = db.get_or_404(QuestionPaper, paper_id)
    examination = paper.examination
    allowed = current_user.role == "admin"

    if current_user.role == "examiner":
        profile = current_user.examiner_profile
        allowed = bool(
            profile
            and profile.is_approved
            and current_user.is_active
            and any(item.id == examination.id for item in profile.examinations)
        )
    elif current_user.role == "student":
        profile = current_user.student_profile
        release_time = examination.question_paper_releases_at
        if release_time and release_time.tzinfo is None:
            release_time = release_time.replace(tzinfo=timezone.utc)
        allowed = bool(
            profile
            and release_time
            and examination.status in ("published", "completed")
            and datetime.now(timezone.utc) >= release_time
            and Booking.query.join(ExaminationSlot)
            .filter(
                Booking.student_id == profile.id,
                Booking.status.in_(("booked", "completed")),
                ExaminationSlot.examination_id == examination.id,
            )
            .first()
        )

    if not allowed:
        abort(403)

    upload_folder = current_app.config.get(
        "QUESTION_PAPER_UPLOAD_FOLDER",
        os.path.join(current_app.instance_path, "question_papers"),
    )
    return send_from_directory(
        upload_folder,
        paper.stored_filename,
        as_attachment=True,
        download_name=paper.original_filename,
    )
