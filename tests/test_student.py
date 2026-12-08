import os
import re
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal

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


class StudentDashboardTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, WTF_CSRF_ENABLED=True)
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()

        self.student = self.create_user("student", "student")
        self.other_student = self.create_user("other", "student")
        self.examiner = self.create_user("examiner", "examiner", approved=True)
        self.unapproved_examiner = self.create_user(
            "unapproved", "examiner", approved=False
        )
        self.course = Course(
            course_code="CS201",
            course_name="Software Engineering",
            description="Software course",
        )
        db.session.add(self.course)
        db.session.flush()

        now = datetime.now().replace(second=0, microsecond=0)
        self.examination = Examination(
            course_id=self.course.id,
            title="Software Engineering Exam",
            description="Project assessment",
            slot_creation_start=now - timedelta(days=2),
            slot_creation_end=now + timedelta(days=2),
            booking_start=now - timedelta(days=1),
            booking_end=now + timedelta(days=1),
            examination_date=date.today() + timedelta(days=5),
            is_published=True,
        )
        self.unpublished_examination = Examination(
            course_id=self.course.id,
            title="Draft Examination",
            slot_creation_start=now - timedelta(days=2),
            slot_creation_end=now + timedelta(days=2),
            booking_start=now - timedelta(days=1),
            booking_end=now + timedelta(days=1),
            examination_date=date.today() + timedelta(days=6),
            is_published=False,
        )
        db.session.add_all([self.examination, self.unpublished_examination])
        db.session.flush()
        slot_start = datetime.combine(
            self.examination.examination_date, datetime.min.time()
        ) + timedelta(hours=10)
        self.slot = ExaminationSlot(
            examination_id=self.examination.id,
            examiner_id=self.examiner.id,
            start_time=slot_start,
            end_time=slot_start + timedelta(minutes=30),
            capacity=2,
            is_open=True,
        )
        unapproved_slot_start = slot_start + timedelta(hours=1)
        self.unapproved_slot = ExaminationSlot(
            examination_id=self.examination.id,
            examiner_id=self.unapproved_examiner.id,
            start_time=unapproved_slot_start,
            end_time=unapproved_slot_start + timedelta(minutes=30),
            capacity=2,
            is_open=True,
        )
        db.session.add_all([self.slot, self.unapproved_slot])
        db.session.commit()
        self.login(self.student)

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
        if role == "student":
            db.session.add(
                StudentProfile(
                    user_id=user.id,
                    student_id=f"{username}-id",
                    full_name=f"{username.title()} Person",
                    phone="555-0100",
                )
            )
        elif role == "examiner":
            db.session.add(
                ExaminerProfile(
                    user_id=user.id,
                    employee_id=f"{username}-employee",
                    full_name=f"{username.title()} Examiner",
                    department="Engineering",
                    is_approved=approved,
                )
            )
        db.session.commit()
        return user

    def csrf_token(self, path=None):
        if path is None:
            path = "/student/dashboard" if self.client.get_cookie("session") else "/login"
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match, f"{path} should render a CSRF token.")
        return match.group(1).decode()

    def post_form(self, path, data=None, token=None):
        if token is None:
            token = self.csrf_token()
        form_data = dict(data or {})
        form_data["csrf_token"] = token
        return self.client.post(path, data=form_data)

    def login(self, user):
        response = self.client.get("/login")
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        return self.client.post(
            "/login",
            data={
                "username": user.username,
                "password": "test-password",
                "csrf_token": match.group(1).decode(),
            },
        )

    def logout(self):
        self.post_form("/logout")

    def create_booking(self, student=None, examination=None, slot=None, status="active"):
        booking = Booking(
            student_id=(student or self.student).id,
            examination_id=(examination or self.examination).id,
            slot_id=(slot or self.slot).id,
            booking_status=status,
        )
        db.session.add(booking)
        db.session.commit()
        return booking

    def booking_form(self, slot=None, examiner=None):
        return {
            "slot_id": str((slot or self.slot).id),
            "examiner_id": str((examiner or self.examiner).id),
        }

    def test_student_dashboard_shows_own_counts(self):
        self.create_booking()
        self.create_booking(
            student=self.student,
            examination=self.unpublished_examination,
            slot=self.slot,
            status="cancelled",
        )
        response = self.client.get("/student/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Available examinations", response.data)
        self.assertIn(b"Active bookings", response.data)
        self.assertIn(b"Published results", response.data)

    def test_unauthenticated_student_page_redirects_to_login(self):
        self.logout()
        response = self.client.get("/student/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)

    def test_examiner_cannot_access_student_only_pages(self):
        self.logout()
        self.login(self.examiner)
        for path in (
            "/student/dashboard",
            "/student/examinations",
            "/student/bookings",
            "/student/schedule",
            "/student/results",
            "/student/profile",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)

    def test_admin_cannot_access_student_only_pages(self):
        admin = self.create_user("admin", "admin")
        self.logout()
        self.login(admin)
        self.assertEqual(self.client.get("/student/dashboard").status_code, 403)

    def test_booking_history_does_not_show_another_students_booking(self):
        other_course = Course(course_code="MA301", course_name="Private Course")
        db.session.add(other_course)
        db.session.flush()
        private_exam = Examination(
            course_id=other_course.id,
            title="Other Student Private Exam",
            slot_creation_start=datetime.now(),
            slot_creation_end=datetime.now() + timedelta(days=1),
            booking_start=datetime.now() - timedelta(days=1),
            booking_end=datetime.now() + timedelta(days=1),
            examination_date=date.today() + timedelta(days=7),
            is_published=True,
        )
        db.session.add(private_exam)
        db.session.flush()
        private_slot = ExaminationSlot(
            examination_id=private_exam.id,
            examiner_id=self.examiner.id,
            start_time=datetime.now() + timedelta(days=6),
            end_time=datetime.now() + timedelta(days=6, minutes=30),
            capacity=2,
        )
        db.session.add(private_slot)
        db.session.flush()
        private_booking = Booking(
            student_id=self.other_student.id,
            examination_id=private_exam.id,
            slot_id=private_slot.id,
            booking_status="active",
        )
        db.session.add(private_booking)
        db.session.commit()

        response = self.client.get("/student/bookings")
        self.assertNotIn(b"Other Student Private Exam", response.data)
        self.assertEqual(
            self.client.post(
                f"/student/bookings/{private_booking.id}/cancel",
                data={"csrf_token": self.csrf_token()},
            ).status_code,
            404,
        )

    def test_only_published_examinations_are_visible(self):
        response = self.client.get("/student/examinations")
        self.assertIn(b"Software Engineering Exam", response.data)
        self.assertNotIn(b"Draft Examination", response.data)

    def test_examination_search_matches_course_name_and_code(self):
        response = self.client.get("/student/examinations?q=CS201")
        self.assertIn(b"Software Engineering Exam", response.data)
        self.assertNotIn(b"Draft Examination", response.data)
        self.assertEqual(self.client.get("/student/examinations?q=missing").status_code, 200)
        self.assertNotIn(b"Software Engineering Exam", self.client.get(
            "/student/examinations?q=missing"
        ).data)

    def test_only_approved_examiners_with_exam_slots_are_listed(self):
        other_examiner = self.create_user("second", "examiner", approved=True)
        response = self.client.get(
            f"/student/examinations/{self.examination.id}"
        )
        self.assertIn(b"Examiner", response.data)
        self.assertNotIn(b"Unapproved Examiner", response.data)

        other_examiner_slot = ExaminationSlot(
            examination_id=self.unpublished_examination.id,
            examiner_id=other_examiner.id,
            start_time=datetime.now() + timedelta(days=5),
            end_time=datetime.now() + timedelta(days=5, minutes=30),
            capacity=2,
        )
        db.session.add(other_examiner_slot)
        db.session.commit()
        slots_response = self.client.get(
            f"/student/examinations/{self.examination.id}/examiners/{other_examiner.id}/slots"
        )
        self.assertEqual(slots_response.status_code, 404)

    def test_available_slots_show_only_the_selected_examiners_slots(self):
        response = self.client.get(
            f"/student/examinations/{self.examination.id}/examiners/{self.examiner.id}/slots"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Available capacity", response.data)
        self.assertIn(b"Book this slot", response.data)
        self.assertNotIn(b"Unapproved Examiner", response.data)

    def test_student_can_book_available_slot(self):
        response = self.post_form(
            f"/student/examinations/{self.examination.id}/book",
            self.booking_form(),
        )
        self.assertEqual(response.status_code, 302)
        booking = Booking.query.filter_by(student_id=self.student.id).one()
        self.assertEqual(booking.booking_status, "active")
        self.assertEqual(booking.slot_id, self.slot.id)

    def test_booking_outside_window_is_rejected(self):
        self.examination.booking_end = datetime.now() - timedelta(minutes=1)
        db.session.commit()
        response = self.post_form(
            f"/student/examinations/{self.examination.id}/book",
            self.booking_form(),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Booking.query.filter_by(student_id=self.student.id).count(), 0)

    def test_booking_unpublished_examination_is_rejected(self):
        response = self.post_form(
            f"/student/examinations/{self.unpublished_examination.id}/book",
            self.booking_form(),
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Booking.query.count(), 0)

    def test_closed_slot_cannot_be_booked(self):
        self.slot.is_open = False
        db.session.commit()
        self.post_form(
            f"/student/examinations/{self.examination.id}/book",
            self.booking_form(),
        )
        self.assertEqual(Booking.query.count(), 0)

    def test_full_slot_cannot_be_booked(self):
        self.slot.capacity = 1
        self.create_booking(student=self.other_student)
        self.post_form(
            f"/student/examinations/{self.examination.id}/book",
            self.booking_form(),
        )
        self.assertEqual(Booking.query.filter_by(student_id=self.student.id).count(), 0)

    def test_duplicate_active_booking_for_examination_is_rejected(self):
        self.create_booking()
        self.post_form(
            f"/student/examinations/{self.examination.id}/book",
            self.booking_form(),
        )
        self.assertEqual(
            Booking.query.filter_by(
                student_id=self.student.id,
                examination_id=self.examination.id,
                booking_status="active",
            ).count(),
            1,
        )

    def test_capacity_limit_prevents_overbooking(self):
        self.slot.capacity = 1
        db.session.commit()
        first_response = self.post_form(
            f"/student/examinations/{self.examination.id}/book",
            self.booking_form(),
        )
        self.assertEqual(first_response.status_code, 302)
        self.assertFalse(db.session.get(ExaminationSlot, self.slot.id).is_open)

        self.logout()
        self.login(self.other_student)
        second_response = self.post_form(
            f"/student/examinations/{self.examination.id}/book",
            self.booking_form(),
        )
        self.assertEqual(second_response.status_code, 302)
        self.assertEqual(
            Booking.query.filter_by(
                slot_id=self.slot.id, booking_status="active"
            ).count(),
            1,
        )

    def test_student_can_cancel_own_booking_before_deadline(self):
        booking = self.create_booking()
        response = self.post_form(
            f"/student/bookings/{booking.id}/cancel"
        )
        self.assertEqual(response.status_code, 302)
        db.session.refresh(booking)
        self.assertEqual(booking.booking_status, "cancelled")

    def test_cancellation_after_deadline_is_rejected(self):
        booking = self.create_booking()
        self.examination.booking_end = datetime.now() - timedelta(minutes=1)
        db.session.commit()
        self.post_form(f"/student/bookings/{booking.id}/cancel")
        db.session.refresh(booking)
        self.assertEqual(booking.booking_status, "active")

    def test_another_student_cannot_cancel_booking(self):
        booking = self.create_booking(student=self.other_student)
        response = self.post_form(f"/student/bookings/{booking.id}/cancel")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(db.session.get(Booking, booking.id).booking_status, "active")

    def test_cancelled_booking_is_preserved_in_history(self):
        booking = self.create_booking()
        self.post_form(f"/student/bookings/{booking.id}/cancel")
        db.session.expire_all()
        self.assertIsNotNone(db.session.get(Booking, booking.id))
        self.assertEqual(db.session.get(Booking, booking.id).booking_status, "cancelled")
        self.assertIn(b"Cancelled", self.client.get("/student/bookings").data)

    def test_cancelled_booking_reopens_slot_capacity(self):
        self.slot.capacity = 1
        booking = self.create_booking()
        self.slot.is_open = False
        db.session.commit()
        self.post_form(f"/student/bookings/{booking.id}/cancel")
        db.session.refresh(self.slot)
        self.assertTrue(self.slot.is_open)
        response = self.client.get(
            f"/student/examinations/{self.examination.id}/examiners/{self.examiner.id}/slots"
        )
        self.assertIn(b"1", response.data)

    def test_schedule_shows_own_active_upcoming_bookings(self):
        self.create_booking()
        response = self.client.get("/student/schedule")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Software Engineering Exam", response.data)

    def test_only_published_results_are_listed(self):
        booking = self.create_booking()
        hidden_booking = self.create_booking(
            student=self.other_student,
            examination=self.unpublished_examination,
        )
        published = Evaluation(
            booking_id=booking.id,
            marks_obtained=Decimal("8"),
            remarks="Good work",
            is_published=True,
        )
        unpublished = Evaluation(
            booking_id=hidden_booking.id,
            marks_obtained=Decimal("2"),
            is_published=False,
        )
        db.session.add_all([published, unpublished])
        db.session.commit()
        response = self.client.get("/student/results")
        self.assertIn(b"Software Engineering Exam", response.data)
        self.assertNotIn(b"Draft Examination", response.data)

    def test_student_cannot_view_another_students_result(self):
        booking = self.create_booking(student=self.other_student)
        evaluation = Evaluation(
            booking_id=booking.id,
            marks_obtained=Decimal("9"),
            is_published=True,
        )
        db.session.add(evaluation)
        db.session.commit()
        self.assertEqual(
            self.client.get(f"/student/results/{evaluation.id}").status_code, 404
        )

    def test_result_detail_displays_rubric_marks_and_remarks(self):
        booking = self.create_booking()
        criterion = RubricCriterion(
            examination_id=self.examination.id,
            criterion_name="Technical knowledge",
            maximum_marks=Decimal("10"),
        )
        db.session.add(criterion)
        db.session.flush()
        evaluation = Evaluation(
            booking_id=booking.id,
            marks_obtained=Decimal("8"),
            remarks="Clear explanation",
            is_published=True,
        )
        db.session.add(evaluation)
        db.session.flush()
        db.session.add(
            EvaluationDetail(
                evaluation_id=evaluation.id,
                rubric_criterion_id=criterion.id,
                marks_awarded=Decimal("8"),
            )
        )
        db.session.commit()
        response = self.client.get(f"/student/results/{evaluation.id}")
        self.assertIn(b"Technical knowledge", response.data)
        self.assertIn(b"Clear explanation", response.data)

    def test_profile_update_ignores_protected_fields(self):
        response = self.post_form(
            "/student/profile/edit",
            {
                "full_name": "Updated Student",
                "phone": "555-0123",
                "role": "admin",
                "student_id": "changed-id",
                "email": "changed@example.com",
                "password_hash": "not-a-hash",
            },
        )
        self.assertEqual(response.status_code, 302)
        profile = db.session.get(StudentProfile, self.student.student_profile.id)
        self.assertEqual(profile.full_name, "Updated Student")
        self.assertEqual(profile.phone, "555-0123")
        self.assertEqual(profile.student_id, "student-id")
        self.assertEqual(self.student.role, "student")
        self.assertEqual(self.student.email, "student@example.com")
        self.assertNotEqual(self.student.password_hash, "not-a-hash")

    def test_profile_rejects_empty_name(self):
        response = self.post_form(
            "/student/profile/edit", {"full_name": " ", "phone": ""}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.student.student_profile.full_name, "Student Person")

    def test_csrf_rejects_booking_post_without_token(self):
        response = self.client.post(
            f"/student/examinations/{self.examination.id}/book",
            data=self.booking_form(),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Booking.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
