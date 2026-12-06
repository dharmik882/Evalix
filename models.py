from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin


db = SQLAlchemy()


class User(UserMixin, db.Model):
    __table_args__ = (
        db.CheckConstraint(
            "role IN ('admin', 'examiner', 'student')", name="valid_user_role"
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(
        db.DateTime, server_default=db.func.current_timestamp(), nullable=False
    )

    student_profile = db.relationship(
        "StudentProfile", back_populates="user", uselist=False
    )
    examiner_profile = db.relationship(
        "ExaminerProfile", back_populates="user", uselist=False
    )
    examination_slots = db.relationship("ExaminationSlot", back_populates="examiner")
    student_bookings = db.relationship("Booking", back_populates="student")


class StudentProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False
    )
    student_id = db.Column(db.String(50), unique=True, nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(30))

    user = db.relationship("User", back_populates="student_profile")


class ExaminerProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False
    )
    employee_id = db.Column(db.String(50), unique=True, nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    department = db.Column(db.String(120), nullable=False)
    is_approved = db.Column(db.Boolean, default=False, nullable=False)

    user = db.relationship("User", back_populates="examiner_profile")


class Course(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_code = db.Column(db.String(30), unique=True, nullable=False)
    course_name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)

    examinations = db.relationship("Examination", back_populates="course")


class Examination(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("course.id"), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    slot_creation_start = db.Column(db.DateTime, nullable=False)
    slot_creation_end = db.Column(db.DateTime, nullable=False)
    booking_start = db.Column(db.DateTime, nullable=False)
    booking_end = db.Column(db.DateTime, nullable=False)
    examination_date = db.Column(db.Date, nullable=False)
    question_paper_path = db.Column(db.String(255))
    is_published = db.Column(db.Boolean, default=False, nullable=False)

    course = db.relationship("Course", back_populates="examinations")
    rubric_criteria = db.relationship("RubricCriterion", back_populates="examination")
    examination_slots = db.relationship(
        "ExaminationSlot", back_populates="examination"
    )
    bookings = db.relationship("Booking", back_populates="examination")


class RubricCriterion(db.Model):
    __table_args__ = (
        db.CheckConstraint("maximum_marks > 0", name="positive_maximum_marks"),
    )

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examination.id"), nullable=False
    )
    criterion_name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    maximum_marks = db.Column(db.Numeric(8, 2), nullable=False)

    examination = db.relationship("Examination", back_populates="rubric_criteria")
    evaluation_details = db.relationship(
        "EvaluationDetail", back_populates="rubric_criterion"
    )


class ExaminationSlot(db.Model):
    __table_args__ = (
        db.CheckConstraint("capacity > 0", name="positive_slot_capacity"),
    )

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examination.id"), nullable=False
    )
    examiner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    start_time = db.Column(db.DateTime, nullable=False)
    end_time = db.Column(db.DateTime, nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    is_open = db.Column(db.Boolean, default=True, nullable=False)

    examination = db.relationship("Examination", back_populates="examination_slots")
    examiner = db.relationship("User", back_populates="examination_slots")
    bookings = db.relationship("Booking", back_populates="slot")


class Booking(db.Model):
    __table_args__ = (
        db.Index(
            "unique_active_booking_per_student_examination",
            "student_id",
            "examination_id",
            unique=True,
            sqlite_where=db.text("booking_status = 'active'"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examination.id"), nullable=False
    )
    slot_id = db.Column(
        db.Integer, db.ForeignKey("examination_slot.id"), nullable=False
    )
    booking_status = db.Column(db.String(20), nullable=False)
    booked_at = db.Column(
        db.DateTime, server_default=db.func.current_timestamp(), nullable=False
    )

    student = db.relationship("User", back_populates="student_bookings")
    examination = db.relationship("Examination", back_populates="bookings")
    slot = db.relationship("ExaminationSlot", back_populates="bookings")
    evaluation = db.relationship("Evaluation", back_populates="booking", uselist=False)


class Evaluation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(
        db.Integer, db.ForeignKey("booking.id"), unique=True, nullable=False
    )
    marks_obtained = db.Column(db.Numeric(8, 2), nullable=False)
    remarks = db.Column(db.Text)
    is_published = db.Column(db.Boolean, default=False, nullable=False)
    evaluated_at = db.Column(
        db.DateTime, server_default=db.func.current_timestamp(), nullable=False
    )

    booking = db.relationship("Booking", back_populates="evaluation")
    details = db.relationship("EvaluationDetail", back_populates="evaluation")


class EvaluationDetail(db.Model):
    __table_args__ = (
        db.UniqueConstraint(
            "evaluation_id",
            "rubric_criterion_id",
            name="unique_criterion_per_evaluation",
        ),
        db.CheckConstraint("marks_awarded >= 0", name="nonnegative_marks_awarded"),
    )

    id = db.Column(db.Integer, primary_key=True)
    evaluation_id = db.Column(
        db.Integer, db.ForeignKey("evaluation.id"), nullable=False
    )
    rubric_criterion_id = db.Column(
        db.Integer, db.ForeignKey("rubric_criterion.id"), nullable=False
    )
    marks_awarded = db.Column(db.Numeric(8, 2), nullable=False)

    evaluation = db.relationship("Evaluation", back_populates="details")
    rubric_criterion = db.relationship(
        "RubricCriterion", back_populates="evaluation_details"
    )
