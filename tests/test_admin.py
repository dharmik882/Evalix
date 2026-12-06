import io
import os
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "test-secret-key"

from app import app, db
from models import (
    Course,
    ExaminerProfile,
    Examination,
    RubricCriterion,
    StudentProfile,
    User,
)
from werkzeug.security import generate_password_hash


class AdminManagementTests(unittest.TestCase):
    def setUp(self):
        self.upload_directory = tempfile.TemporaryDirectory()
        app.config.update(
            TESTING=True,
            QUESTION_PAPER_UPLOAD_FOLDER=self.upload_directory.name,
        )
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        self.admin = self.create_user("admin", "admin", "admin@example.com")
        self.login(self.admin)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()
        self.upload_directory.cleanup()

    def create_user(self, username, role, email=None):
        user = User(
            username=username,
            email=email or f"{username}@example.com",
            password_hash=generate_password_hash("test-password"),
            role=role,
        )
        db.session.add(user)
        db.session.flush()
        if role == "student":
            db.session.add(
                StudentProfile(
                    user_id=user.id,
                    student_id=f"student-{user.id}",
                    full_name=f"{username.title()} Person",
                )
            )
        elif role == "examiner":
            db.session.add(
                ExaminerProfile(
                    user_id=user.id,
                    employee_id=f"examiner-{user.id}",
                    full_name=f"{username.title()} Person",
                    department="Engineering",
                )
            )
        db.session.commit()
        return user

    def login(self, user):
        response = self.post_form(
            "/login", data={"username": user.username, "password": "test-password"}
        )
        self.assertEqual(response.status_code, 302)

    def post_form(self, path, data=None, **kwargs):
        response = self.client.get("/login")
        match = re.search(
            rb'name="csrf_token" value="([^"]+)"', response.data
        )
        self.assertIsNotNone(match, "The login form must include a CSRF token.")
        submitted_data = dict(data or {})
        submitted_data["csrf_token"] = match.group(1).decode()
        return self.client.post(path, data=submitted_data, **kwargs)

    def course_form(self, course_code="CS101", course_name="Computer Science"):
        return {"course_code": course_code, "course_name": course_name}

    def create_course(self):
        response = self.post_form(
            "/admin/courses/new", data=self.course_form(), follow_redirects=True
        )
        self.assertEqual(response.status_code, 200)
        return Course.query.filter_by(course_code="CS101").one()

    def examination_form(self, course_id, **overrides):
        now = datetime.now().replace(second=0, microsecond=0)
        values = {
            "course_id": str(course_id),
            "title": "Final Examination",
            "description": "Written assessment",
            "slot_creation_start": (now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
            "slot_creation_end": (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),
            "booking_start": (now + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M"),
            "booking_end": (now + timedelta(days=4)).strftime("%Y-%m-%dT%H:%M"),
            "examination_date": (date.today() + timedelta(days=6)).isoformat(),
        }
        values.update(overrides)
        return values

    def create_examination(self, course_id):
        response = self.post_form(
            "/admin/examinations/new",
            data=self.examination_form(course_id),
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        return Examination.query.filter_by(title="Final Examination").one()

    def test_admin_can_access_dashboard_and_counts_are_database_driven(self):
        self.create_user("student1", "student")
        self.create_user("examiner1", "examiner")
        response = self.client.get("/admin/dashboard")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Total students", response.data)
        self.assertIn(b"1", response.data)

    def test_student_and_examiner_cannot_access_admin_pages(self):
        self.post_form("/logout")
        student = self.create_user("student1", "student")
        self.login(student)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/admin/courses").status_code, 403)

        self.post_form("/logout")
        examiner = self.create_user("examiner1", "examiner")
        self.login(examiner)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/admin/examiners").status_code, 403)

    def test_admin_can_create_edit_and_delete_course(self):
        self.create_course()
        course = Course.query.filter_by(course_code="CS101").one()
        search_response = self.client.get("/admin/courses?q=CS101")
        self.assertIn(b"Computer Science", search_response.data)
        self.assertNotIn(
            b"Updated Course",
            self.client.get("/admin/courses?q=missing").data,
        )

        response = self.post_form(
            f"/admin/courses/{course.id}/edit",
            data=self.course_form("CS102", "Updated Course"),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(course.course_name, "Updated Course")

        response = self.post_form(f"/admin/courses/{course.id}/delete")
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(db.session.get(Course, course.id))

    def test_management_forms_render(self):
        course = self.create_course()
        examination = self.create_examination(course.id)
        criterion = RubricCriterion(
            examination=examination,
            criterion_name="Accuracy",
            maximum_marks=Decimal("10"),
        )
        db.session.add(criterion)
        examiner = self.create_user("examiner1", "examiner")

        pages = (
            "/admin/courses/new",
            f"/admin/courses/{course.id}/edit",
            "/admin/examinations/new",
            f"/admin/examinations/{examination.id}/edit",
            f"/admin/examinations/{examination.id}/rubrics/new",
            f"/admin/examinations/{examination.id}/rubrics/{criterion.id}/edit",
            "/admin/examiners",
            f"/admin/examiners/{examiner.id}",
            "/admin/students",
        )
        for page in pages:
            with self.subTest(page=page):
                self.assertEqual(self.client.get(page).status_code, 200)

    def test_course_with_examinations_cannot_be_deleted(self):
        course = self.create_course()
        self.create_examination(course.id)
        response = self.post_form(
            f"/admin/courses/{course.id}/delete", follow_redirects=True
        )
        self.assertIn(b"cannot be deleted because it has examinations", response.data)
        self.assertIsNotNone(db.session.get(Course, course.id))

    def test_admin_can_create_and_publish_examination(self):
        course = self.create_course()
        examination = self.create_examination(course.id)
        response = self.post_form(
            f"/admin/examinations/{examination.id}/publish", follow_redirects=True
        )
        self.assertIn(b"Examination published.", response.data)
        self.assertTrue(examination.is_published)

    def test_invalid_examination_timeline_is_rejected(self):
        course = self.create_course()
        values = self.examination_form(course.id)
        values["slot_creation_end"] = values["slot_creation_start"]
        response = self.post_form(
            "/admin/examinations/new", data=values, follow_redirects=True
        )
        self.assertIn(b"Slot creation end must be after its start", response.data)
        self.assertEqual(Examination.query.count(), 0)

    def test_admin_can_add_edit_and_delete_rubric_criteria(self):
        course = self.create_course()
        examination = self.create_examination(course.id)
        create_response = self.post_form(
            f"/admin/examinations/{examination.id}/rubrics/new",
            data={
                "criterion_name": "Accuracy",
                "description": "Correctness of the answer",
                "maximum_marks": "10",
            },
        )
        self.assertEqual(create_response.status_code, 302)
        criterion = RubricCriterion.query.one()

        self.post_form(
            f"/admin/examinations/{examination.id}/rubrics/{criterion.id}/edit",
            data={
                "criterion_name": "Updated accuracy",
                "description": "Updated description",
                "maximum_marks": "12.5",
            },
        )
        self.assertEqual(criterion.criterion_name, "Updated accuracy")
        self.assertEqual(criterion.maximum_marks, Decimal("12.50"))

        self.post_form(
            f"/admin/examinations/{examination.id}/rubrics/{criterion.id}/delete"
        )
        self.assertEqual(RubricCriterion.query.count(), 0)

    def test_admin_can_approve_and_deactivate_examiner(self):
        examiner = self.create_user("examiner1", "examiner")
        response = self.post_form(
            f"/admin/examiners/{examiner.id}/approve", follow_redirects=True
        )
        self.assertIn(b"Examiner approved.", response.data)
        self.assertTrue(examiner.examiner_profile.is_approved)

        self.post_form(f"/admin/examiners/{examiner.id}/deactivate")
        self.assertFalse(examiner.is_active)
        self.post_form(f"/admin/examiners/{examiner.id}/reactivate")
        self.assertTrue(examiner.is_active)

    def test_admin_can_reject_pending_examiner_without_deleting_account(self):
        examiner = self.create_user("examiner1", "examiner")
        self.assertIn(
            b"1",
            self.client.get("/admin/dashboard").data,
        )
        response = self.post_form(
            f"/admin/examiners/{examiner.id}/reject", follow_redirects=True
        )
        self.assertIn(b"Pending examiner rejected", response.data)
        self.assertIsNotNone(db.session.get(User, examiner.id))
        self.assertFalse(examiner.is_active)
        self.assertFalse(examiner.examiner_profile.is_approved)
        dashboard = self.client.get("/admin/dashboard")
        self.assertIn(b"Pending approvals", dashboard.data)

    def test_admin_can_view_and_search_students_and_examiners(self):
        student = self.create_user("student1", "student")
        examiner = self.create_user("examiner1", "examiner")

        self.assertEqual(self.client.get("/admin/students").status_code, 200)
        self.assertIn(
            b"Student1 Person",
            self.client.get("/admin/students?q=student-").data,
        )
        student_detail = self.client.get(f"/admin/students/{student.id}")
        self.assertEqual(student_detail.status_code, 200)
        self.assertNotIn(student.password_hash.encode(), student_detail.data)

        self.assertEqual(self.client.get("/admin/examiners").status_code, 200)
        self.assertIn(
            b"Examiner1 Person",
            self.client.get("/admin/examiners?q=examiner-").data,
        )
        self.assertEqual(
            self.client.get(f"/admin/examiners/{examiner.id}").status_code, 200
        )

    def test_question_paper_upload_accepts_pdf_and_rejects_other_files(self):
        course = self.create_course()
        invalid_response = self.post_form(
            "/admin/examinations/new",
            data={
                **self.examination_form(course.id),
                "question_paper": (io.BytesIO(b"plain text"), "paper.txt"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"must be a PDF file", invalid_response.data)
        self.assertEqual(Examination.query.count(), 0)

        fake_pdf_response = self.post_form(
            "/admin/examinations/new",
            data={
                **self.examination_form(course.id),
                "question_paper": (io.BytesIO(b"not a pdf"), "paper.pdf"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"does not appear to be a valid PDF", fake_pdf_response.data)
        self.assertEqual(Examination.query.count(), 0)

        valid_response = self.post_form(
            "/admin/examinations/new",
            data={
                **self.examination_form(course.id),
                "question_paper": (
                    io.BytesIO(b"%PDF-1.4\nsample document"),
                    "../../question paper.pdf",
                ),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(valid_response.status_code, 200)
        examination = Examination.query.one()
        self.assertTrue(examination.question_paper_path.startswith("uploads/question_papers/"))
        stored_filename = os.path.basename(examination.question_paper_path)
        self.assertTrue(os.path.isfile(os.path.join(self.upload_directory.name, stored_filename)))
        pdf_response = self.client.get(
            f"/admin/examinations/{examination.id}/question-paper"
        )
        self.assertEqual(pdf_response.status_code, 200)
        pdf_response.close()

        self.post_form("/logout")
        self.assertEqual(
            self.client.get(
                f"/admin/examinations/{examination.id}/question-paper"
            ).status_code,
            302,
        )

    def test_question_paper_upload_size_limit_returns_413(self):
        course = self.create_course()
        response = self.post_form(
            "/admin/examinations/new",
            data={
                **self.examination_form(course.id),
                "question_paper": (
                    io.BytesIO(b"%PDF-" + b"x" * (5 * 1024 * 1024)),
                    "large.pdf",
                ),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 413)

    def test_post_requests_without_valid_csrf_tokens_are_rejected(self):
        missing_token_response = self.client.post(
            "/admin/courses/new", data=self.course_form()
        )
        self.assertEqual(missing_token_response.status_code, 400)

        invalid_token_response = self.client.post(
            "/login",
            data={
                "username": "admin",
                "password": "test-password",
                "csrf_token": "not-a-valid-token",
            },
        )
        self.assertEqual(invalid_token_response.status_code, 400)

    def test_post_forms_render_csrf_tokens(self):
        examiner = self.create_user("examiner1", "examiner")
        pages = (
            "/login",
            "/register/student",
            "/register/examiner",
            "/admin/courses/new",
            "/admin/examinations/new",
            f"/admin/examiners/{examiner.id}",
        )
        for page in pages:
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertEqual(response.status_code, 200)
                self.assertRegex(response.data, rb'name="csrf_token" value="[^"]+"')


if __name__ == "__main__":
    unittest.main()
