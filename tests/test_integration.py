import os
import re
import unittest
from datetime import datetime, timedelta
from decimal import Decimal

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "test-secret-key"

from app import app, application_now, db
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


class EndToEndWorkflowTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, WTF_CSRF_ENABLED=True)
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()

        self.assertIn(str(db.engine.url), ("sqlite://", "sqlite:///:memory:"))
        self.admin = self.create_user("admin", "admin")
        self.examiner = self.create_user("examiner", "examiner")
        self.student = self.create_user("student", "student")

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
                    employee_id=f"EMP-{user.id}",
                    full_name=(
                        "Alex Examiner"
                        if username == "examiner"
                        else f"{username.title()} Examiner"
                    ),
                    department="Engineering",
                    is_approved=approved,
                )
            )
        elif role == "student":
            db.session.add(
                StudentProfile(
                    user_id=user.id,
                    student_id=f"STU-{user.id}",
                    full_name=(
                        "Sam Student"
                        if username == "student"
                        else f"{username.title()} Student"
                    ),
                    phone="555-0100",
                )
            )
        db.session.commit()
        return user

    def csrf_token(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match, "The rendered login form should include a CSRF token.")
        return match.group(1).decode()

    def post_form(self, path, data=None, **kwargs):
        form_data = dict(data or {})
        form_data["csrf_token"] = self.csrf_token()
        return self.client.post(path, data=form_data, **kwargs)

    def login(self, user):
        response = self.post_form(
            "/login",
            {"username": user.username, "password": "test-password"},
        )
        self.assertEqual(response.status_code, 302)

    def logout(self):
        response = self.post_form("/logout")
        self.assertEqual(response.status_code, 302)

    def examination_form(self, course_id, now, **overrides):
        values = {
            "course_id": str(course_id),
            "title": "Integrated Project Examination",
            "description": "End-to-end assessment",
            "slot_creation_start": (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            "slot_creation_end": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            "booking_start": (now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"),
            "booking_end": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
            "examination_date": (application_now().date() + timedelta(days=4)).isoformat(),
        }
        values.update(overrides)
        return values

    def create_published_exam_with_slot(
        self, title, examiner=None, capacity=2, add_rubrics=False
    ):
        examiner = examiner or self.examiner
        now = application_now().replace(second=0, microsecond=0)
        course = Course(
            course_code=f"IT{Course.query.count() + 1:03}",
            course_name=f"{title} Course",
        )
        db.session.add(course)
        db.session.flush()
        examination = Examination(
            course_id=course.id,
            title=title,
            description="Integration-test examination",
            slot_creation_start=now - timedelta(days=3),
            slot_creation_end=now - timedelta(days=2),
            booking_start=now - timedelta(days=1),
            booking_end=now + timedelta(days=1),
            examination_date=application_now().date() + timedelta(days=5),
            is_published=True,
        )
        db.session.add(examination)
        db.session.flush()
        slot = ExaminationSlot(
            examination_id=examination.id,
            examiner_id=examiner.id,
            start_time=datetime.combine(
                examination.examination_date, datetime.min.time()
            ) + timedelta(hours=10),
            end_time=datetime.combine(
                examination.examination_date, datetime.min.time()
            ) + timedelta(hours=10, minutes=30),
            capacity=capacity,
        )
        db.session.add(slot)
        criteria = []
        if add_rubrics:
            criteria = [
                RubricCriterion(
                    examination_id=examination.id,
                    criterion_name="Accuracy",
                    maximum_marks=Decimal("10"),
                ),
                RubricCriterion(
                    examination_id=examination.id,
                    criterion_name="Explanation",
                    maximum_marks=Decimal("5"),
                ),
            ]
            db.session.add_all(criteria)
        db.session.commit()
        return examination, slot, criteria

    def test_cross_role_security_and_unauthenticated_redirects(self):
        other_examiner = self.create_user(
            "other_examiner", "examiner", approved=True
        )
        other_student = self.create_user("other_student", "student")
        self.examiner.examiner_profile.is_approved = True
        examination, own_slot, _ = self.create_published_exam_with_slot(
            "Private Other Student Examination", examiner=other_examiner
        )
        other_examiner_slot = ExaminationSlot(
            examination_id=examination.id,
            examiner_id=self.examiner.id,
            start_time=own_slot.start_time + timedelta(hours=1),
            end_time=own_slot.end_time + timedelta(hours=1),
            capacity=2,
        )
        db.session.add(other_examiner_slot)
        db.session.flush()
        other_booking = Booking(
            student_id=other_student.id,
            examination_id=examination.id,
            slot_id=own_slot.id,
            booking_status="active",
        )
        db.session.add(other_booking)
        db.session.flush()
        other_evaluation = Evaluation(
            booking_id=other_booking.id,
            marks_obtained=Decimal("7"),
            is_published=True,
        )
        db.session.add(other_evaluation)
        db.session.commit()

        for path in (
            "/admin/dashboard",
            "/examiner/dashboard",
            "/student/dashboard",
        ):
            with self.subTest(anonymous_path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login", response.location)

        anonymous_token = self.csrf_token()
        for action in ("publish", "unpublish"):
            response = self.client.post(
                f"/admin/evaluations/{other_evaluation.id}/{action}",
                data={"csrf_token": anonymous_token},
            )
            self.assertEqual(response.status_code, 302)
            self.assertIn("/login", response.location)

        self.login(self.student)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 403)
        for action in ("publish", "unpublish"):
            response = self.post_form(
                f"/admin/evaluations/{other_evaluation.id}/{action}"
            )
            self.assertEqual(response.status_code, 403)
        booking_history = self.client.get("/student/bookings")
        self.assertNotIn(b"Private Other Student Examination", booking_history.data)
        self.assertEqual(
            self.client.get(
                f"/student/results/{other_evaluation.id}"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.post_form(
                f"/student/bookings/{other_booking.id}/cancel"
            ).status_code,
            404,
        )

        self.logout()
        self.login(self.examiner)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/student/dashboard").status_code, 403)
        for action in ("publish", "unpublish"):
            response = self.post_form(
                f"/admin/evaluations/{other_evaluation.id}/{action}"
            )
            self.assertEqual(response.status_code, 403)
        self.assertEqual(
            self.client.get(f"/examiner/slots/{own_slot.id}/edit").status_code,
            404,
        )
        self.assertEqual(
            self.post_form(
                f"/examiner/slots/{own_slot.id}/delete"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/examiner/bookings/{other_booking.id}/evaluate"
            ).status_code,
            404,
        )

        self.logout()
        unapproved_examiner = self.create_user(
            "unapproved", "examiner", approved=False
        )
        self.login(unapproved_examiner)
        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/examiner/slots").status_code, 403)

    def test_mutating_routes_reject_posts_without_csrf_tokens(self):
        examination, slot, _ = self.create_published_exam_with_slot(
            "CSRF Integration Examination", add_rubrics=True
        )
        self.examiner.examiner_profile.is_approved = True
        booking = Booking(
            student_id=self.student.id,
            examination_id=examination.id,
            slot_id=slot.id,
            booking_status="active",
        )
        db.session.add(booking)
        db.session.flush()
        evaluation = Evaluation(
            booking_id=booking.id,
            marks_obtained=Decimal("3"),
        )
        db.session.add(evaluation)
        db.session.commit()

        self.login(self.admin)
        self.assertEqual(
            self.client.post(
                "/admin/courses/new",
                data={"course_code": "NO-CSRF", "course_name": "No token"},
            ).status_code,
            400,
        )
        for action in ("publish", "unpublish"):
            response = self.client.post(
                f"/admin/evaluations/{evaluation.id}/{action}"
            )
            self.assertEqual(response.status_code, 400)

        self.logout()
        self.login(self.examiner)
        self.assertEqual(
            self.client.post(
                "/examiner/slots/new",
                data={
                    "examination_id": examination.id,
                    "start_time": application_now().strftime("%Y-%m-%dT%H:%M"),
                    "end_time": (application_now() + timedelta(minutes=30)).strftime(
                        "%Y-%m-%dT%H:%M"
                    ),
                    "capacity": "1",
                },
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(f"/examiner/slots/{slot.id}/delete").status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                f"/examiner/bookings/{booking.id}/evaluate",
                data={"remarks": "Missing token"},
            ).status_code,
            400,
        )

        self.logout()
        self.login(self.student)
        self.assertEqual(
            self.client.post(
                f"/student/examinations/{examination.id}/book",
                data={
                    "slot_id": slot.id,
                    "examiner_id": self.examiner.id,
                },
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                f"/student/bookings/{booking.id}/cancel"
            ).status_code,
            400,
        )

    def test_booking_cancellation_capacity_and_evaluation_consistency(self):
        self.examiner.examiner_profile.is_approved = True
        db.session.commit()
        examination, slot, criteria = self.create_published_exam_with_slot(
            "Capacity and Evaluation Examination",
            capacity=1,
            add_rubrics=True,
        )
        second_student = self.create_user("second_student", "student")
        booking_path = f"/student/examinations/{examination.id}/book"

        self.login(self.student)
        first_booking_response = self.post_form(
            booking_path,
            {"slot_id": str(slot.id), "examiner_id": str(self.examiner.id)},
        )
        self.assertEqual(first_booking_response.status_code, 302)
        first_booking = Booking.query.filter_by(
            student_id=self.student.id,
            examination_id=examination.id,
            booking_status="active",
        ).one()
        db.session.refresh(slot)
        self.assertFalse(slot.is_open)

        self.logout()
        self.login(second_student)
        self.post_form(
            booking_path,
            {"slot_id": str(slot.id), "examiner_id": str(self.examiner.id)},
        )
        self.assertEqual(
            Booking.query.filter_by(
                slot_id=slot.id, booking_status="active"
            ).count(),
            1,
        )

        self.logout()
        self.login(self.student)
        cancellation_response = self.post_form(
            f"/student/bookings/{first_booking.id}/cancel"
        )
        self.assertEqual(cancellation_response.status_code, 302)
        db.session.refresh(first_booking)
        db.session.refresh(slot)
        self.assertEqual(first_booking.booking_status, "cancelled")
        self.assertTrue(slot.is_open)
        self.assertIsNotNone(db.session.get(Booking, first_booking.id))

        self.logout()
        self.login(second_student)
        self.post_form(
            booking_path,
            {"slot_id": str(slot.id), "examiner_id": str(self.examiner.id)},
        )
        second_booking = Booking.query.filter_by(
            student_id=second_student.id,
            examination_id=examination.id,
            booking_status="active",
        ).one()
        duplicate_response = self.post_form(
            booking_path,
            {"slot_id": str(slot.id), "examiner_id": str(self.examiner.id)},
        )
        self.assertEqual(duplicate_response.status_code, 302)
        self.assertEqual(
            Booking.query.filter_by(
                slot_id=slot.id, booking_status="active"
            ).count(),
            1,
        )

        self.logout()
        self.login(self.examiner)
        cancelled_evaluation = self.client.get(
            f"/examiner/bookings/{first_booking.id}/evaluate",
            follow_redirects=True,
        )
        self.assertIn(b"Cancelled bookings cannot be evaluated", cancelled_evaluation.data)
        self.assertEqual(Evaluation.query.count(), 0)

        evaluation_path = f"/examiner/bookings/{second_booking.id}/evaluate"
        invalid_marks_response = self.post_form(
            evaluation_path,
            {
                f"marks_{criteria[0].id}": "11",
                f"marks_{criteria[1].id}": "2",
            },
            follow_redirects=True,
        )
        self.assertIn(b"cannot exceed", invalid_marks_response.data)
        self.assertEqual(Evaluation.query.count(), 0)

        valid_marks = {
            f"marks_{criteria[0].id}": "8",
            f"marks_{criteria[1].id}": "4.5",
            "remarks": "Consistent evaluation",
        }
        self.post_form(evaluation_path, valid_marks)
        evaluation = Evaluation.query.filter_by(
            booking_id=second_booking.id
        ).one()
        self.assertEqual(evaluation.marks_obtained, Decimal("12.50"))
        self.assertEqual(EvaluationDetail.query.filter_by(
            evaluation_id=evaluation.id
        ).count(), 2)

        self.post_form(
            evaluation_path,
            {
                f"marks_{criteria[0].id}": "1",
                f"marks_{criteria[1].id}": "1",
                "remarks": "Should not replace the submitted evaluation",
            },
        )
        db.session.refresh(evaluation)
        self.assertEqual(evaluation.marks_obtained, Decimal("12.50"))
        self.assertEqual(evaluation.remarks, "Consistent evaluation")
        self.assertEqual(
            Evaluation.query.filter_by(booking_id=second_booking.id).count(), 1
        )

    def test_complete_admin_examiner_student_evaluation_result_workflow(self):
        now = application_now().replace(second=0, microsecond=0)

        # Admin creates the course, examination, rubric, and publishes the exam.
        self.login(self.admin)
        course_response = self.post_form(
            "/admin/courses/new",
            {"course_code": "INT101", "course_name": "Integration Testing"},
        )
        self.assertEqual(course_response.status_code, 302)
        course = Course.query.filter_by(course_code="INT101").one()

        examination_response = self.post_form(
            "/admin/examinations/new",
            self.examination_form(course.id, now),
        )
        self.assertEqual(examination_response.status_code, 302)
        examination = Examination.query.filter_by(
            title="Integrated Project Examination"
        ).one()

        rubric_response = self.post_form(
            f"/admin/examinations/{examination.id}/rubrics/new",
            {
                "criterion_name": "Technical accuracy",
                "description": "Correctness of the implementation",
                "maximum_marks": "10",
            },
        )
        self.assertEqual(rubric_response.status_code, 302)
        criterion_one = RubricCriterion.query.filter_by(
            examination_id=examination.id
        ).one()
        rubric_response = self.post_form(
            f"/admin/examinations/{examination.id}/rubrics/new",
            {
                "criterion_name": "Explanation",
                "description": "Clarity of explanation",
                "maximum_marks": "5",
            },
        )
        self.assertEqual(rubric_response.status_code, 302)
        criterion_two = RubricCriterion.query.filter_by(
            examination_id=examination.id,
            criterion_name="Explanation",
        ).one()

        publish_response = self.post_form(
            f"/admin/examinations/{examination.id}/publish"
        )
        self.assertEqual(publish_response.status_code, 302)
        db.session.refresh(examination)
        self.assertTrue(examination.is_published)

        approve_response = self.post_form(
            f"/admin/examiners/{self.examiner.id}/approve"
        )
        self.assertEqual(approve_response.status_code, 302)
        db.session.refresh(self.examiner)
        self.assertTrue(self.examiner.examiner_profile.is_approved)

        # The approved examiner creates their first slot for the published exam.
        self.logout()
        self.login(self.examiner)
        examiner_dashboard = self.client.get("/examiner/dashboard")
        self.assertIn(b"Integrated Project Examination", examiner_dashboard.data)
        self.assertEqual(
            ExaminationSlot.query.filter_by(
                examination_id=examination.id,
                examiner_id=self.examiner.id,
            ).count(),
            0,
        )
        slot_start = datetime.combine(
            examination.examination_date, datetime.min.time()
        ) + timedelta(hours=12)
        slot_form = {
            "examination_id": str(examination.id),
            "start_time": slot_start.strftime("%Y-%m-%dT%H:%M"),
            "end_time": (slot_start + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M"),
            "capacity": "2",
        }
        slot_response = self.post_form("/examiner/slots/new", slot_form)
        self.assertEqual(slot_response.status_code, 302)
        slot = ExaminationSlot.query.filter_by(
            examination_id=examination.id,
            examiner_id=self.examiner.id,
        ).one()
        self.assertGreater(slot.start_time.date(), examination.booking_end.date())
        self.assertIn(
            b"Integrated Project Examination",
            self.client.get("/examiner/slots").data,
        )

        # Close slot creation and open booking using valid admin-managed windows.
        self.logout()
        self.login(self.admin)
        revised_now = application_now().replace(second=0, microsecond=0)
        revised_form = self.examination_form(
            course.id,
            revised_now,
            slot_creation_start=(revised_now - timedelta(days=2)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            slot_creation_end=(revised_now - timedelta(minutes=1)).strftime(
                "%Y-%m-%dT%H:%M"
            ),
            booking_start=revised_now.strftime("%Y-%m-%dT%H:%M"),
            booking_end=(revised_now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
            examination_date=(application_now().date() + timedelta(days=4)).isoformat(),
        )
        edit_response = self.post_form(
            f"/admin/examinations/{examination.id}/edit", revised_form
        )
        self.assertEqual(edit_response.status_code, 302)
        db.session.refresh(examination)
        self.assertTrue(examination.is_published)

        # The student discovers the examiner's slot and books it.
        self.logout()
        self.login(self.student)
        examination_list = self.client.get("/student/examinations")
        self.assertIn(b"Integrated Project Examination", examination_list.data)
        detail_response = self.client.get(
            f"/student/examinations/{examination.id}"
        )
        self.assertIn(b"Alex Examiner", detail_response.data)
        slots_url = (
            f"/student/examinations/{examination.id}/examiners/"
            f"{self.examiner.id}/slots"
        )
        available_response = self.client.get(slots_url)
        self.assertIn(b"Book this slot", available_response.data)
        booking_response = self.post_form(
            f"/student/examinations/{examination.id}/book",
            {"slot_id": str(slot.id), "examiner_id": str(self.examiner.id)},
        )
        self.assertEqual(booking_response.status_code, 302)
        booking = Booking.query.filter_by(
            student_id=self.student.id,
            examination_id=examination.id,
            booking_status="active",
        ).one()
        self.assertEqual(booking.slot_id, slot.id)
        self.assertIn(b"Integrated Project Examination", self.client.get("/student/bookings").data)
        self.assertIn(b"Integrated Project Examination", self.client.get("/student/schedule").data)

        # Examiner evaluates the booked student once, using every rubric criterion.
        self.logout()
        self.login(self.examiner)
        examiner_students = self.client.get("/examiner/students")
        self.assertIn(b"Sam Student", examiner_students.data)
        evaluation_url = f"/examiner/bookings/{booking.id}/evaluate"
        evaluation_response = self.post_form(
            evaluation_url,
            {
                f"marks_{criterion_one.id}": "8.5",
                f"marks_{criterion_two.id}": "4",
                "remarks": "Well explained and correct.",
            },
        )
        self.assertEqual(evaluation_response.status_code, 302)
        evaluation = Evaluation.query.filter_by(booking_id=booking.id).one()
        self.assertEqual(evaluation.marks_obtained, Decimal("12.50"))
        self.assertEqual(evaluation.remarks, "Well explained and correct.")
        self.assertEqual(
            EvaluationDetail.query.filter_by(evaluation_id=evaluation.id).count(), 2
        )
        duplicate_response = self.post_form(
            evaluation_url,
            {
                f"marks_{criterion_one.id}": "10",
                f"marks_{criterion_two.id}": "5",
            },
        )
        self.assertEqual(duplicate_response.status_code, 302)
        self.assertEqual(Evaluation.query.filter_by(booking_id=booking.id).count(), 1)

        # Admin publishes the submitted result without changing its evaluation data.
        self.logout()
        self.login(self.admin)
        admin_evaluations = self.client.get("/admin/evaluations")
        self.assertIn(b"Integrated Project Examination", admin_evaluations.data)
        self.assertIn(b"Unpublished", admin_evaluations.data)
        self.assertIn(b"Publish", admin_evaluations.data)
        self.assertFalse(evaluation.is_published)
        self.assertEqual(
            self.post_form("/admin/evaluations/999999/publish").status_code,
            404,
        )
        self.assertEqual(
            self.post_form("/admin/evaluations/999999/unpublish").status_code,
            404,
        )

        self.logout()
        self.login(self.student)
        hidden_results = self.client.get("/student/results")
        self.assertNotIn(b"Integrated Project Examination", hidden_results.data)
        self.logout()
        self.login(self.admin)

        publish_response = self.post_form(
            f"/admin/evaluations/{evaluation.id}/publish"
        )
        self.assertEqual(publish_response.status_code, 302)
        db.session.refresh(evaluation)
        self.assertTrue(evaluation.is_published)
        self.assertEqual(evaluation.marks_obtained, Decimal("12.50"))
        self.assertEqual(evaluation.remarks, "Well explained and correct.")
        self.assertEqual(
            EvaluationDetail.query.filter_by(evaluation_id=evaluation.id).count(), 2
        )
        published_admin_page = self.client.get("/admin/evaluations")
        self.assertIn(b"Published", published_admin_page.data)
        self.assertIn(b"Unpublish", published_admin_page.data)

        self.logout()
        self.login(self.student)
        published_results = self.client.get("/student/results")
        self.assertIn(b"Integrated Project Examination", published_results.data)
        result_detail = self.client.get(f"/student/results/{evaluation.id}")
        self.assertIn(b"Technical accuracy", result_detail.data)
        self.assertIn(b"Explanation", result_detail.data)
        self.assertIn(b"8.5", result_detail.data)
        self.assertIn(b"Well explained and correct.", result_detail.data)

        self.logout()
        self.login(self.admin)
        unpublish_response = self.post_form(
            f"/admin/evaluations/{evaluation.id}/unpublish"
        )
        self.assertEqual(unpublish_response.status_code, 302)
        db.session.refresh(evaluation)
        self.assertFalse(evaluation.is_published)
        self.assertEqual(evaluation.marks_obtained, Decimal("12.50"))
        self.assertEqual(evaluation.remarks, "Well explained and correct.")
        self.assertEqual(
            EvaluationDetail.query.filter_by(evaluation_id=evaluation.id).count(), 2
        )

        self.logout()
        self.login(self.student)
        hidden_again = self.client.get("/student/results")
        self.assertNotIn(b"Integrated Project Examination", hidden_again.data)


if __name__ == "__main__":
    unittest.main()
