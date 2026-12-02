import unittest
from datetime import datetime, timedelta, timezone

from app import create_admin_account, create_app
from app.extensions import db
from app.models import (
    Booking,
    Course,
    Evaluation,
    EvaluationDetail,
    Examination,
    ExaminationRubric,
    ExaminationSlot,
    ExaminerProfile,
    StudentProfile,
    User,
)


class DatabaseModelTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-secret-key",
                "WTF_CSRF_ENABLED": False,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "ADMIN_USERNAME": "admin",
                "ADMIN_EMAIL": "admin@example.test",
                "ADMIN_PASSWORD": "safe-test-password-123",
            }
        )
        self.context = self.app.app_context()
        self.context.push()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def test_tables_are_created_and_admin_is_seeded_with_hashed_password(self):
        table_names = set(db.inspect(db.engine).get_table_names())
        expected_tables = {
            "user",
            "student_profile",
            "examiner_profile",
            "course",
            "examination",
            "examination_rubric",
            "examination_slot",
            "booking",
            "meeting_session",
            "evaluation",
            "evaluation_detail",
        }
        admin = User.query.filter_by(username="admin").one()

        self.assertTrue(expected_tables.issubset(table_names))
        self.assertEqual(admin.role, "admin")
        self.assertNotEqual(admin.password_hash, "safe-test-password-123")
        self.assertTrue(admin.check_password("safe-test-password-123"))

    def test_model_relationships_connect_examination_to_evaluation(self):
        student_user = User(
            username="student1",
            email="student@example.test",
            role="student",
        )
        student_user.set_password("student-password")

        examiner_user = User(
            username="examiner1",
            email="examiner@example.test",
            role="examiner",
        )
        examiner_user.set_password("examiner-password")
        examiner_user.examiner_profile = ExaminerProfile(
            full_name="Examiner One",
            department="Computer Science",
            contact_number="5551234",
            is_approved=True,
        )

        now = datetime.now(timezone.utc)
        course = Course(course_code="CS101", name="Computer Science")
        student_user.student_profile = StudentProfile(
            full_name="Student One",
            student_id="STU-1",
            contact_number="5554321",
            course=course,
        )
        examination = Examination(
            title="Oral examination",
            starts_at=now,
            ends_at=now + timedelta(hours=1),
            slot_creation_starts_at=now,
            slot_creation_ends_at=now + timedelta(minutes=10),
            booking_starts_at=now,
            booking_ends_at=now + timedelta(minutes=20),
            cancellation_deadline=now + timedelta(minutes=15),
        )
        course.examinations.append(examination)
        rubric_criterion = ExaminationRubric(
            criterion="Understanding", max_score=10
        )
        examination.rubric.append(rubric_criterion)
        slot = ExaminationSlot(
            examiner=examiner_user.examiner_profile,
            starts_at=now,
            ends_at=now + timedelta(minutes=15),
            capacity=1,
        )
        examination.slots.append(slot)
        booking = Booking(student=student_user.student_profile)
        slot.bookings.append(booking)
        evaluation = Evaluation(examiner=examiner_user.examiner_profile)
        booking.evaluation = evaluation
        evaluation.details.append(
            EvaluationDetail(rubric_criterion=rubric_criterion, score=8)
        )

        db.session.add_all([student_user, examiner_user, course])
        db.session.commit()

        self.assertEqual(booking.slot.examination.course.name, "Computer Science")
        self.assertEqual(
            booking.evaluation.details[0].rubric_criterion.criterion,
            "Understanding",
        )
        self.assertEqual(booking.evaluation.examiner.full_name, "Examiner One")

    def test_missing_admin_configuration_fails_clearly(self):
        with self.assertRaisesRegex(RuntimeError, "Set EXAMSPHERE_ADMIN_USERNAME"):
            create_app(
                {
                    "TESTING": True,
                    "SECRET_KEY": "test-secret-key",
                    "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                    "ADMIN_USERNAME": None,
                    "ADMIN_EMAIL": None,
                    "ADMIN_PASSWORD": None,
                }
            )

    def test_existing_admin_is_not_duplicated_or_reset(self):
        admin = User.query.filter_by(username="admin").one()
        original_hash = admin.password_hash
        create_admin_account(
            {
                "ADMIN_USERNAME": "admin",
                "ADMIN_EMAIL": "admin@example.test",
                "ADMIN_PASSWORD": "a-different-password-456",
            },
            User,
        )

        saved_admin = User.query.filter_by(username="admin").one()
        self.assertEqual(User.query.filter_by(role="admin").count(), 1)
        self.assertEqual(saved_admin.password_hash, original_hash)
        self.assertTrue(saved_admin.check_password("safe-test-password-123"))


if __name__ == "__main__":
    unittest.main()
