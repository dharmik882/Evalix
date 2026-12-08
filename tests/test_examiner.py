import os
import re
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "test-secret-key"

from app import app, db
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
)
from werkzeug.security import generate_password_hash


class ExaminerDashboardTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()

        self.examiner = self.create_user("examiner", "examiner", approved=True)
        self.student = self.create_user("student", "student")
        self.course = Course(course_code="CS201", course_name="Software Engineering")
        db.session.add(self.course)
        db.session.flush()
        now = datetime.now().replace(second=0, microsecond=0)
        self.examination = Examination(
            course_id=self.course.id,
            title="Software Engineering Exam",
            description="Project assessment",
            slot_creation_start=now - timedelta(days=1),
            slot_creation_end=now + timedelta(days=1),
            booking_start=now + timedelta(days=2),
            booking_end=now + timedelta(days=3),
            examination_date=date.today() + timedelta(days=5),
            is_published=True,
        )
        self.other_examination = Examination(
            course_id=self.course.id,
            title="Unassigned Exam",
            slot_creation_start=now - timedelta(days=1),
            slot_creation_end=now + timedelta(days=1),
            booking_start=now + timedelta(days=2),
            booking_end=now + timedelta(days=3),
            examination_date=date.today() + timedelta(days=5),
        )
        db.session.add_all([self.examination, self.other_examination])
        db.session.flush()
        self.slot = ExaminationSlot(
            examination_id=self.examination.id,
            examiner_id=self.examiner.id,
            start_time=datetime.combine(
                self.examination.examination_date, datetime.min.time()
            ) + timedelta(hours=10),
            end_time=datetime.combine(
                self.examination.examination_date, datetime.min.time()
            ) + timedelta(hours=10, minutes=30),
            capacity=2,
        )
        db.session.add(self.slot)
        self.criterion_one = RubricCriterion(
            examination_id=self.examination.id,
            criterion_name="Understanding",
            description="Knowledge of the topic",
            maximum_marks=Decimal("10"),
        )
        self.criterion_two = RubricCriterion(
            examination_id=self.examination.id,
            criterion_name="Presentation",
            maximum_marks=Decimal("5"),
        )
        db.session.add_all([self.criterion_one, self.criterion_two])
        db.session.commit()
        self.login(self.examiner)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def create_user(self, username, role, approved=False):
        user = User(
            username=username,
            email=f"{username}@example.com",
            password_hash=generate_password_hash("test-password"),
            role=role,
        )
        db.session.add(user)
        db.session.flush()
        if role == "examiner":
            db.session.add(
                ExaminerProfile(
                    user_id=user.id,
                    employee_id=f"{username}-employee",
                    full_name=f"{username.title()} Person",
                    department="Engineering",
                    is_approved=approved,
                )
            )
        elif role == "student":
            db.session.add(
                StudentProfile(
                    user_id=user.id,
                    student_id=f"{username}-id",
                    full_name=f"{username.title()} Person",
                )
            )
        db.session.commit()
        return user

    def get_csrf_token(self, path="/login"):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match, f"{path} should render a CSRF token.")
        return match.group(1).decode()

    def post_form(self, path, data=None, token=None, **kwargs):
        if token is None:
            token = self.get_csrf_token()
        form_data = dict(data or {})
        form_data["csrf_token"] = token
        return self.client.post(path, data=form_data, **kwargs)

    def login(self, user):
        self.post_form(
            "/login",
            {"username": user.username, "password": "test-password"},
            token=self.get_csrf_token("/login"),
        )

    def create_booking(self, status="active"):
        booking = Booking(
            student_id=self.student.id,
            examination_id=self.examination.id,
            slot_id=self.slot.id,
            booking_status=status,
        )
        db.session.add(booking)
        db.session.commit()
        return booking

    def valid_slot_form(self, **overrides):
        slot_start = datetime.combine(
            self.examination.examination_date, datetime.min.time()
        ) + timedelta(hours=11)
        values = {
            "examination_id": str(self.examination.id),
            "start_time": slot_start.strftime("%Y-%m-%dT%H:%M"),
            "end_time": (slot_start + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            "capacity": "3",
        }
        values.update(overrides)
        return values

    def test_approved_examiner_can_access_dashboard_and_counts(self):
        self.create_booking()
        response = self.client.get("/examiner/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Assigned examinations", response.data)
        self.assertIn(b"Pending evaluations", response.data)
        self.assertIn(b"Completed evaluations", response.data)
        self.assertIn(b">1<", response.data)

    def test_unapproved_examiner_is_blocked(self):
        self.post_form("/logout")
        unapproved = self.create_user("unapproved", "examiner")
        self.login(unapproved)
        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/examiner/slots").status_code, 403)
        response = self.post_form(
            "/examiner/slots/new", self.valid_slot_form()
        )
        self.assertEqual(response.status_code, 403)

    def test_assigned_examinations_only_and_other_exam_is_not_accessible(self):
        response = self.client.get("/examiner/examinations")
        self.assertIn(b"Software Engineering Exam", response.data)
        self.assertNotIn(b"Unassigned Exam", response.data)

        self.examination.slot_creation_end = datetime.now() - timedelta(minutes=1)
        db.session.commit()
        response = self.client.get("/examiner/examinations")
        self.assertIn(b"Software Engineering Exam", response.data)
        self.assertIn(
            b"Software Engineering Exam",
            self.client.get("/examiner/dashboard").data,
        )

    def test_approved_examiner_can_create_first_slot_for_open_published_exam(self):
        self.other_examination.is_published = True
        db.session.commit()
        self.assertFalse(
            ExaminationSlot.query.filter_by(
                examiner_id=self.examiner.id,
                examination_id=self.other_examination.id,
            ).first()
        )

        response = self.post_form(
            "/examiner/slots/new",
            self.valid_slot_form(examination_id=str(self.other_examination.id)),
        )
        self.assertEqual(response.status_code, 302)
        first_slot = ExaminationSlot.query.filter_by(
            examiner_id=self.examiner.id,
            examination_id=self.other_examination.id,
        ).one()
        self.assertEqual(first_slot.examiner_id, self.examiner.id)

        dashboard = self.client.get("/examiner/dashboard")
        self.assertIn(b"Unassigned Exam", dashboard.data)
        examination_list = self.client.get("/examiner/examinations")
        self.assertIn(b"Unassigned Exam", examination_list.data)

    def test_examiner_cannot_create_slot_for_unpublished_exam(self):
        response = self.post_form(
            "/examiner/slots/new",
            self.valid_slot_form(examination_id=str(self.other_examination.id)),
            follow_redirects=True,
        )
        self.assertIn(b"Only published examinations", response.data)
        self.assertEqual(
            ExaminationSlot.query.filter_by(
                examiner_id=self.examiner.id,
                examination_id=self.other_examination.id,
            ).count(),
            0,
        )

    def test_examiner_can_create_slot_only_with_valid_values_and_open_period(self):
        response = self.post_form(
            "/examiner/slots/new", self.valid_slot_form(), follow_redirects=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            ExaminationSlot.query.filter_by(examiner_id=self.examiner.id).count(), 2
        )

        invalid_capacity = self.post_form(
            "/examiner/slots/new",
            self.valid_slot_form(capacity="0"),
            follow_redirects=True,
        )
        self.assertIn(b"capacity must be greater than zero", invalid_capacity.data)
        invalid_times = self.post_form(
            "/examiner/slots/new",
            self.valid_slot_form(end_time=self.valid_slot_form()["start_time"]),
            follow_redirects=True,
        )
        self.assertIn(b"end time must be after its start", invalid_times.data)
        timezone_value = self.valid_slot_form()
        timezone_value["start_time"] += "+00:00"
        timezone_response = self.post_form(
            "/examiner/slots/new", timezone_value, follow_redirects=True
        )
        self.assertIn(b"without a timezone offset", timezone_response.data)

        self.examination.slot_creation_end = datetime.now() - timedelta(minutes=1)
        db.session.commit()
        closed_period = self.post_form(
            "/examiner/slots/new", self.valid_slot_form(), follow_redirects=True
        )
        self.assertIn(b"slot creation period for this examination is closed", closed_period.data)

    def test_examiner_can_create_slot_after_booking_window_on_exam_date(self):
        slot_values = self.valid_slot_form()
        start_time = datetime.fromisoformat(slot_values["start_time"])
        self.assertGreater(start_time, self.examination.booking_end)
        response = self.post_form(
            "/examiner/slots/new", slot_values, follow_redirects=True
        )
        self.assertEqual(response.status_code, 200)
        created_slot = ExaminationSlot.query.filter_by(
            examiner_id=self.examiner.id,
            examination_id=self.examination.id,
        ).order_by(ExaminationSlot.id.desc()).first()
        self.assertEqual(created_slot.start_time.date(), self.examination.examination_date)

    def test_examiner_rejects_slots_not_on_exam_date(self):
        valid_start = datetime.fromisoformat(
            self.valid_slot_form()["start_time"]
        )
        start_time = valid_start + timedelta(days=1)
        response = self.post_form(
            "/examiner/slots/new",
            self.valid_slot_form(
                start_time=start_time.strftime("%Y-%m-%dT%H:%M"),
                end_time=(start_time + timedelta(minutes=30)).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
            ),
            follow_redirects=True,
        )
        self.assertIn(b"Slots must take place on the examination date.", response.data)

    def test_examiner_rejects_slot_that_is_not_in_the_future(self):
        start_time = datetime.combine(
            self.examination.examination_date, datetime.min.time()
        ) + timedelta(hours=10)
        frozen_now = start_time + timedelta(minutes=5)
        self.examination.slot_creation_start = frozen_now - timedelta(hours=1)
        self.examination.slot_creation_end = frozen_now + timedelta(hours=1)
        db.session.commit()
        with patch("app.application_now", return_value=frozen_now):
            response = self.post_form(
                "/examiner/slots/new",
                self.valid_slot_form(
                    start_time=start_time.strftime("%Y-%m-%dT%H:%M"),
                    end_time=(start_time + timedelta(minutes=30)).strftime(
                        "%Y-%m-%dT%H:%M"
                    ),
                ),
                follow_redirects=True,
            )
        self.assertIn(b"Slot start time must be in the future.", response.data)

        self.assertEqual(
            ExaminationSlot.query.filter_by(examiner_id=self.examiner.id).count(),
            1,
        )

    def test_examiner_can_update_slot_after_booking_window_on_exam_date(self):
        start_time = datetime.combine(
            self.examination.examination_date, datetime.min.time()
        ) + timedelta(hours=12)
        self.assertGreater(start_time, self.examination.booking_end)
        response = self.post_form(
            f"/examiner/slots/{self.slot.id}/edit",
            {
                "examination_id": str(self.examination.id),
                "start_time": start_time.strftime("%Y-%m-%dT%H:%M"),
                "end_time": (start_time + timedelta(minutes=30)).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "capacity": str(self.slot.capacity),
            },
        )
        self.assertEqual(response.status_code, 302)
        db.session.refresh(self.slot)
        self.assertEqual(self.slot.start_time, start_time)

    def test_examiner_cannot_update_slot_to_another_date(self):
        original_start = self.slot.start_time
        original_end = self.slot.end_time
        start_time = original_start + timedelta(days=1)
        response = self.post_form(
            f"/examiner/slots/{self.slot.id}/edit",
            {
                "examination_id": str(self.examination.id),
                "start_time": start_time.strftime("%Y-%m-%dT%H:%M"),
                "end_time": (start_time + timedelta(minutes=30)).strftime(
                    "%Y-%m-%dT%H:%M"
                ),
                "capacity": str(self.slot.capacity),
            },
            follow_redirects=True,
        )
        self.assertIn(b"Slots must take place on the examination date.", response.data)
        db.session.refresh(self.slot)
        self.assertEqual(self.slot.start_time, original_start)
        self.assertEqual(self.slot.end_time, original_end)

    def test_examiner_cannot_create_overlapping_slots(self):
        overlapping_values = self.valid_slot_form(
            start_time=(self.slot.start_time + timedelta(minutes=10)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            end_time=(self.slot.start_time + timedelta(minutes=20)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
        )
        response = self.post_form(
            "/examiner/slots/new", overlapping_values, follow_redirects=True
        )
        self.assertIn(b"overlaps another slot", response.data)
        self.assertEqual(
            ExaminationSlot.query.filter_by(examiner_id=self.examiner.id).count(),
            1,
        )

    def test_examiner_cannot_edit_or_delete_another_examiners_slot(self):
        other_examiner = self.create_user("examiner2", "examiner", approved=True)
        other_slot = ExaminationSlot(
            examination_id=self.examination.id,
            examiner_id=other_examiner.id,
            start_time=self.slot.start_time + timedelta(hours=1),
            end_time=self.slot.end_time + timedelta(hours=1),
            capacity=1,
        )
        db.session.add(other_slot)
        db.session.commit()
        self.assertEqual(
            self.client.get(f"/examiner/slots/{other_slot.id}/edit").status_code,
            404,
        )
        self.assertEqual(
            self.post_form(f"/examiner/slots/{other_slot.id}/delete").status_code,
            404,
        )

    def test_slot_with_active_booking_cannot_be_modified_or_deleted(self):
        self.create_booking()
        edit_response = self.client.get(f"/examiner/slots/{self.slot.id}/edit")
        self.assertEqual(edit_response.status_code, 302)
        delete_response = self.post_form(
            f"/examiner/slots/{self.slot.id}/delete", follow_redirects=True
        )
        self.assertIn(b"active bookings cannot be deleted", delete_response.data)
        self.assertIsNotNone(db.session.get(ExaminationSlot, self.slot.id))

    def test_booked_students_are_scoped_searchable_and_do_not_expose_hashes(self):
        self.create_booking()
        response = self.client.get("/examiner/students?q=student-id")
        self.assertIn(b"Student Person", response.data)
        self.assertIn(b"student-id", response.data)
        self.assertNotIn(self.student.password_hash.encode(), response.data)

        other_examiner = self.create_user("examiner2", "examiner", approved=True)
        other_slot = ExaminationSlot(
            examination_id=self.examination.id,
            examiner_id=other_examiner.id,
            start_time=self.slot.start_time + timedelta(hours=1),
            end_time=self.slot.end_time + timedelta(hours=1),
            capacity=1,
        )
        db.session.add(other_slot)
        db.session.flush()
        other_student = self.create_user("another", "student")
        db.session.add(
            Booking(
                student_id=other_student.id,
                examination_id=self.examination.id,
                slot_id=other_slot.id,
                booking_status="active",
            )
        )
        db.session.commit()
        response = self.client.get("/examiner/students")
        self.assertNotIn(b"Another Person", response.data)

    def test_evaluation_validates_marks_calculates_total_and_prevents_duplicates(self):
        booking = self.create_booking()
        url = f"/examiner/bookings/{booking.id}/evaluate"
        invalid_negative = self.post_form(
            url,
            {
                f"marks_{self.criterion_one.id}": "-1",
                f"marks_{self.criterion_two.id}": "2",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Marks cannot be negative", invalid_negative.data)
        invalid_over_maximum = self.post_form(
            url,
            {
                f"marks_{self.criterion_one.id}": "11",
                f"marks_{self.criterion_two.id}": "2",
            },
            follow_redirects=True,
        )
        self.assertIn(b"cannot exceed", invalid_over_maximum.data)
        self.assertEqual(Evaluation.query.count(), 0)

        response = self.post_form(
            url,
            {
                f"marks_{self.criterion_one.id}": "8.5",
                f"marks_{self.criterion_two.id}": "4",
                "remarks": "Good work",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Evaluation submitted and locked", response.data)
        evaluation = Evaluation.query.one()
        self.assertEqual(evaluation.marks_obtained, Decimal("12.50"))
        self.assertEqual(evaluation.remarks, "Good work")
        self.assertEqual(EvaluationDetail.query.filter_by(evaluation_id=evaluation.id).count(), 2)

        repeat_response = self.client.get(url, follow_redirects=True)
        self.assertIn(b"already been evaluated", repeat_response.data)
        self.assertEqual(Evaluation.query.count(), 1)

        self.post_form("/logout")
        admin = self.create_user("admin", "admin")
        self.login(admin)
        admin_response = self.client.get("/admin/evaluations")
        self.assertEqual(admin_response.status_code, 200)
        self.assertIn(b"Software Engineering Exam", admin_response.data)
        self.assertIn(b"12.50", admin_response.data)

    def test_cancelled_booking_cannot_be_evaluated(self):
        booking = self.create_booking(status="cancelled")
        response = self.client.get(
            f"/examiner/bookings/{booking.id}/evaluate", follow_redirects=True
        )
        self.assertIn(b"Cancelled bookings cannot be evaluated", response.data)
        self.assertEqual(Evaluation.query.count(), 0)

    def test_evaluation_access_is_limited_to_own_booking(self):
        other_examiner = self.create_user("examiner2", "examiner", approved=True)
        other_slot = ExaminationSlot(
            examination_id=self.examination.id,
            examiner_id=other_examiner.id,
            start_time=self.slot.start_time + timedelta(hours=1),
            end_time=self.slot.end_time + timedelta(hours=1),
            capacity=1,
        )
        db.session.add(other_slot)
        db.session.flush()
        other_student = self.create_user("another", "student")
        booking = Booking(
            student_id=other_student.id,
            examination_id=self.examination.id,
            slot_id=other_slot.id,
            booking_status="active",
        )
        db.session.add(booking)
        db.session.commit()
        self.assertEqual(
            self.client.get(f"/examiner/bookings/{booking.id}/evaluate").status_code,
            404,
        )

    def test_csrf_and_student_admin_role_restrictions(self):
        no_token = self.client.post("/examiner/slots/new", data=self.valid_slot_form())
        self.assertEqual(no_token.status_code, 400)

        self.post_form("/logout")
        student = self.create_user("student2", "student")
        self.login(student)
        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/examiner/evaluations").status_code, 403)

        self.post_form("/logout")
        admin = self.create_user("admin", "admin")
        self.login(admin)
        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/examiner/slots").status_code, 403)


if __name__ == "__main__":
    unittest.main()
