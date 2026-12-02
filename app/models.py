from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, login_manager


examination_examiner = db.Table(
    "examination_examiner",
    db.Column(
        "examination_id",
        db.Integer,
        db.ForeignKey("examination.id"),
        primary_key=True,
    ),
    db.Column(
        "examiner_id",
        db.Integer,
        db.ForeignKey("examiner_profile.id"),
        primary_key=True,
    ),
)

examiner_course = db.Table(
    "examiner_course",
    db.Column(
        "examiner_id",
        db.Integer,
        db.ForeignKey("examiner_profile.id"),
        primary_key=True,
    ),
    db.Column(
        "course_id",
        db.Integer,
        db.ForeignKey("course.id"),
        primary_key=True,
    ),
)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(254), unique=True, nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (
        db.CheckConstraint(
            "role IN ('admin', 'examiner', 'student')", name="check_user_role"
        ),
    )

    student_profile = db.relationship(
        "StudentProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )
    examiner_profile = db.relationship(
        "ExaminerProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class StudentProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False
    )
    full_name = db.Column(db.String(120), nullable=False)
    student_id = db.Column(db.String(40), unique=True, nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False)
    contact_number = db.Column(db.String(30), nullable=False)

    user = db.relationship("User", back_populates="student_profile")
    course = db.relationship("Course", back_populates="students")
    bookings = db.relationship("Booking", back_populates="student")


class ExaminerProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False
    )
    full_name = db.Column(db.String(120), nullable=False)
    department = db.Column(db.String(120), nullable=False)
    contact_number = db.Column(db.String(30), nullable=False)
    is_approved = db.Column(db.Boolean, nullable=False, default=False)

    user = db.relationship("User", back_populates="examiner_profile")
    slots = db.relationship("ExaminationSlot", back_populates="examiner")
    evaluations = db.relationship("Evaluation", back_populates="examiner")
    meetings = db.relationship("MeetingSession", back_populates="examiner")
    eligible_courses = db.relationship(
        "Course",
        secondary=examiner_course,
        back_populates="eligible_examiners",
    )
    examinations = db.relationship(
        "Examination",
        secondary=examination_examiner,
        back_populates="examiners",
    )


class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    examinations = db.relationship("Examination", back_populates="course")
    students = db.relationship("StudentProfile", back_populates="course")
    eligible_examiners = db.relationship(
        "ExaminerProfile",
        secondary=examiner_course,
        back_populates="eligible_courses",
    )


class Examination(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    slot_creation_starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    slot_creation_ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    booking_starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    booking_ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    cancellation_deadline = db.Column(db.DateTime(timezone=True), nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False, default=30)
    total_marks = db.Column(db.Float, nullable=False, default=100)
    question_paper_releases_at = db.Column(db.DateTime(timezone=True))
    status = db.Column(db.String(20), nullable=False, default="draft")

    __table_args__ = (
        db.CheckConstraint("ends_at > starts_at", name="check_examination_dates"),
        db.CheckConstraint(
            "status IN ('draft', 'published', 'completed', 'cancelled')",
            name="check_examination_status",
        ),
        db.CheckConstraint(
            "duration_minutes > 0", name="check_examination_duration"
        ),
        db.CheckConstraint("total_marks > 0", name="check_examination_total_marks"),
    )

    course = db.relationship("Course", back_populates="examinations")
    examiners = db.relationship(
        "ExaminerProfile",
        secondary=examination_examiner,
        back_populates="examinations",
    )
    rubric = db.relationship(
        "ExaminationRubric",
        back_populates="examination",
        cascade="all, delete-orphan",
    )
    slots = db.relationship("ExaminationSlot", back_populates="examination")
    question_paper = db.relationship(
        "QuestionPaper",
        back_populates="examination",
        uselist=False,
        cascade="all, delete-orphan",
    )


class QuestionPaper(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examination.id"), unique=True, nullable=False
    )
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(80), unique=True, nullable=False)
    uploaded_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    examination = db.relationship("Examination", back_populates="question_paper")


class ExaminationRubric(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examination.id"), nullable=False
    )
    criterion = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    max_score = db.Column(db.Float, nullable=False)

    __table_args__ = (
        db.CheckConstraint("max_score > 0", name="check_rubric_max_score"),
        db.UniqueConstraint(
            "examination_id", "criterion", name="unique_examination_criterion"
        ),
    )

    examination = db.relationship("Examination", back_populates="rubric")
    evaluation_details = db.relationship(
        "EvaluationDetail", back_populates="rubric_criterion"
    )


class ExaminationSlot(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examination.id"), nullable=False
    )
    examiner_id = db.Column(
        db.Integer, db.ForeignKey("examiner_profile.id"), nullable=False
    )
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    capacity = db.Column(db.Integer, nullable=False, default=1)
    is_open = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (
        db.CheckConstraint("ends_at > starts_at", name="check_slot_dates"),
        db.CheckConstraint("capacity > 0", name="check_slot_capacity"),
    )

    examination = db.relationship("Examination", back_populates="slots")
    examiner = db.relationship("ExaminerProfile", back_populates="slots")
    bookings = db.relationship("Booking", back_populates="slot")


class Booking(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    slot_id = db.Column(db.Integer, db.ForeignKey("examination_slot.id"), nullable=False)
    student_id = db.Column(
        db.Integer, db.ForeignKey("student_profile.id"), nullable=False
    )
    status = db.Column(db.String(20), nullable=False, default="booked")
    booked_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    cancelled_at = db.Column(db.DateTime(timezone=True))

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('booked', 'cancelled', 'completed')",
            name="check_booking_status",
        ),
    )

    slot = db.relationship("ExaminationSlot", back_populates="bookings")
    student = db.relationship("StudentProfile", back_populates="bookings")
    evaluation = db.relationship(
        "Evaluation", back_populates="booking", uselist=False
    )
    meeting_session = db.relationship(
        "MeetingSession", back_populates="booking", uselist=False
    )


class MeetingSession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(
        db.Integer, db.ForeignKey("booking.id"), unique=True, nullable=False
    )
    examiner_id = db.Column(
        db.Integer, db.ForeignKey("examiner_profile.id"), nullable=False
    )
    meeting_link = db.Column(db.String(500))
    status = db.Column(db.String(20), nullable=False, default="scheduled")
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        db.CheckConstraint(
            "status IN ('scheduled', 'completed', 'cancelled')",
            name="check_meeting_status",
        ),
    )

    booking = db.relationship("Booking", back_populates="meeting_session")
    examiner = db.relationship("ExaminerProfile", back_populates="meetings")


class Evaluation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(
        db.Integer, db.ForeignKey("booking.id"), unique=True, nullable=False
    )
    examiner_id = db.Column(
        db.Integer, db.ForeignKey("examiner_profile.id"), nullable=False
    )
    total_score = db.Column(db.Float)
    remarks = db.Column(db.Text)
    observations = db.Column(db.Text)
    submitted_at = db.Column(db.DateTime(timezone=True))

    booking = db.relationship("Booking", back_populates="evaluation")
    examiner = db.relationship("ExaminerProfile", back_populates="evaluations")
    details = db.relationship(
        "EvaluationDetail",
        back_populates="evaluation",
        cascade="all, delete-orphan",
    )


class EvaluationDetail(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    evaluation_id = db.Column(
        db.Integer, db.ForeignKey("evaluation.id"), nullable=False
    )
    rubric_criterion_id = db.Column(
        db.Integer, db.ForeignKey("examination_rubric.id"), nullable=False
    )
    score = db.Column(db.Float, nullable=False)
    comment = db.Column(db.Text)

    __table_args__ = (
        db.CheckConstraint("score >= 0", name="check_evaluation_score"),
        db.UniqueConstraint(
            "evaluation_id",
            "rubric_criterion_id",
            name="unique_evaluation_criterion",
        ),
    )

    evaluation = db.relationship("Evaluation", back_populates="details")
    rubric_criterion = db.relationship(
        "ExaminationRubric", back_populates="evaluation_details"
    )


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None
