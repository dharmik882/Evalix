import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO

from app import create_app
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
    QuestionPaper,
    StudentProfile,
    User,
)


class AdminFeatureTests(unittest.TestCase):
    def setUp(self):
        self.uploads = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "test-secret-key",
                "WTF_CSRF_ENABLED": False,
                "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                "ADMIN_USERNAME": "admin",
                "ADMIN_EMAIL": "admin@example.test",
                "ADMIN_PASSWORD": "safe-test-password-123",
                "QUESTION_PAPER_UPLOAD_FOLDER": self.uploads.name,
            }
        )
        self.context = self.app.app_context()
        self.context.push()
        self.client = self.app.test_client()
        response = self.client.post(
            "/login",
            data={"email": "admin@example.test", "password": "safe-test-password-123"},
        )
        self.assertEqual(response.status_code, 302)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()
        self.uploads.cleanup()

    def create_course(self, code="CS101", name="Computer Science"):
        course = Course(course_code=code, name=name)
        db.session.add(course)
        db.session.commit()
        return course

    def create_examiner(
        self, email="examiner@example.test", approved=True, courses=()
    ):
        user = User(username=email, email=email, role="examiner")
        user.set_password("examiner-password")
        user.examiner_profile = ExaminerProfile(
            full_name="Examiner One",
            department="Computer Science",
            contact_number="5551234",
            is_approved=approved,
        )
        user.examiner_profile.eligible_courses = list(courses)
        db.session.add(user)
        db.session.commit()
        return user.examiner_profile

    def create_student(self, course, student_id="STU-1", email="student@example.test"):
        user = User(username=email, email=email, role="student")
        user.set_password("student-password")
        user.student_profile = StudentProfile(
            full_name="Student One",
            student_id=student_id,
            course=course,
            contact_number="5554321",
        )
        db.session.add(user)
        db.session.commit()
        return user.student_profile

    def exam_form(self, course, examiner=None, **overrides):
        now = datetime.now(timezone.utc)
        form_data = {
            "title": "Final oral examination",
            "description": "End of course evaluation",
            "course_id": str(course.id),
            "starts_at": (now + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M"),
            "ends_at": (now + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M"),
            "slot_creation_starts_at": now.strftime("%Y-%m-%dT%H:%M"),
            "slot_creation_ends_at": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            "booking_starts_at": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),
            "booking_ends_at": (now + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M"),
            "cancellation_deadline": (now + timedelta(hours=1, minutes=30)).strftime("%Y-%m-%dT%H:%M"),
            "duration_minutes": "30",
            "total_marks": "100",
            "status": "draft",
        }
        if examiner:
            form_data["examiner_ids"] = str(examiner.id)
        form_data.update(overrides)
        return form_data

    def create_examination(self, course, examiner=None):
        if examiner and course not in examiner.eligible_courses:
            examiner.eligible_courses.append(course)
            db.session.commit()
        form_data = self.exam_form(course, examiner)
        response = self.client.post("/admin/examinations/new", data=form_data)
        self.assertEqual(response.status_code, 302)
        return Examination.query.filter_by(title=form_data["title"]).one()

    def test_dashboard_shows_all_six_statistics(self):
        course = self.create_course()
        examiner = self.create_examiner(courses=[course])
        student = self.create_student(course)
        examination = self.create_examination(course, examiner)
        slot = ExaminationSlot(
            examination=examination,
            examiner=examiner,
            starts_at=examination.starts_at,
            ends_at=examination.starts_at + timedelta(minutes=30),
        )
        slot.bookings.append(Booking(student=student))
        db.session.add(slot)
        db.session.commit()

        response = self.client.get("/admin/dashboard")

        self.assertEqual(response.status_code, 200)
        for label in (
            b"Courses",
            b"Examinations",
            b"Examiners",
            b"Students",
            b"Examination slots",
            b"Bookings",
        ):
            self.assertIn(label, response.data)

    def test_admin_routes_require_admin_role(self):
        self.client.post("/logout")
        response = self.client.get("/admin/courses")
        self.assertEqual(response.status_code, 302)

        course = self.create_course()
        student = self.create_student(course)
        self.client.post(
            "/login",
            data={"email": student.user.email, "password": "student-password"},
        )
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)

    def test_course_create_edit_search_and_delete(self):
        response = self.client.post(
            "/admin/courses/new",
            data={"course_code": "cs101", "name": "Computer Science"},
        )
        self.assertEqual(response.status_code, 302)
        course = Course.query.filter_by(course_code="CS101").one()

        response = self.client.get("/admin/courses?q=computer")
        self.assertIn(b"Computer Science", response.data)
        self.assertNotIn(b"No courses found", response.data)

        self.client.post(
            f"/admin/courses/{course.id}/edit",
            data={"course_code": "CS102", "name": "Advanced Computing"},
        )
        self.assertEqual(course.course_code, "CS102")
        self.assertEqual(course.name, "Advanced Computing")

        self.client.post(f"/admin/courses/{course.id}/delete")
        self.assertIsNone(db.session.get(Course, course.id))

    def test_course_with_dependent_students_cannot_be_deleted(self):
        course = self.create_course()
        student = self.create_student(course)

        self.client.post(f"/admin/courses/{course.id}/delete")

        self.assertIsNotNone(db.session.get(Course, course.id))
        self.assertIsNotNone(db.session.get(StudentProfile, student.id))

    def test_course_with_eligible_examiners_cannot_be_deleted(self):
        course = self.create_course()
        examiner = self.create_examiner(courses=[course])

        self.client.post(f"/admin/courses/{course.id}/delete")

        self.assertIsNotNone(db.session.get(Course, course.id))
        self.assertIn(course, examiner.eligible_courses)

    def test_examination_create_edit_and_invalid_timeline(self):
        course = self.create_course()
        examiner = self.create_examiner(courses=[course])
        form_data = self.exam_form(course, examiner, status="published")
        response = self.client.post("/admin/examinations/new", data=form_data)
        self.assertEqual(response.status_code, 302)
        examination = Examination.query.filter_by(
            title="Final oral examination"
        ).one()
        self.assertEqual(examination.status, "published")
        self.assertEqual(examination.duration_minutes, 30)
        self.assertEqual(examination.examiners, [examiner])
        self.assertEqual(self.client.get("/admin/examinations").status_code, 200)
        self.assertEqual(
            self.client.get(f"/admin/examinations/{examination.id}").status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f"/admin/examinations/{examination.id}/edit").status_code,
            200,
        )

        edit_data = self.exam_form(course, examiner, title="Updated examination")
        self.client.post(f"/admin/examinations/{examination.id}/edit", data=edit_data)
        self.assertEqual(examination.title, "Updated examination")

        invalid_data = self.exam_form(
            course,
            title="Invalid timeline",
            booking_starts_at="2030-01-03T00:00",
            booking_ends_at="2030-01-02T00:00",
        )
        invalid_response = self.client.post(
            "/admin/examinations/new", data=invalid_data
        )
        self.assertIn(b"Timelines must be ordered", invalid_response.data)
        self.assertIsNone(
            Examination.query.filter_by(title="Invalid timeline").first()
        )

    def test_examination_status_can_be_activated_and_deactivated(self):
        course = self.create_course()
        examination = self.create_examination(course)

        self.client.post(
            f"/admin/examinations/{examination.id}/toggle-status"
        )
        self.assertEqual(examination.status, "published")
        self.client.post(
            f"/admin/examinations/{examination.id}/toggle-status"
        )
        self.assertEqual(examination.status, "draft")

    def test_examiner_approval_and_deactivation(self):
        examiner = self.create_examiner(approved=False)

        self.client.post(f"/admin/examiners/{examiner.id}/approve")
        self.assertTrue(examiner.is_approved)

        self.client.post(f"/admin/examiners/{examiner.id}/toggle-active")
        self.assertFalse(examiner.user.is_active)
        self.client.post(f"/admin/examiners/{examiner.id}/toggle-active")
        self.assertTrue(examiner.user.is_active)

        self.assertIn(b"Examiner One", self.client.get("/admin/examiners").data)
        self.assertIn(
            b"Examiner One",
            self.client.get(f"/admin/examiners/{examiner.id}").data,
        )

    def test_examiner_course_eligibility_can_be_assigned(self):
        course = self.create_course()
        examiner = self.create_examiner(approved=False)

        response = self.client.post(
            f"/admin/examiners/{examiner.id}/eligible-courses",
            data={"course_ids": str(course.id)},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(examiner.eligible_courses, [course])

    def test_student_search_and_booking_history(self):
        course = self.create_course()
        student = self.create_student(course, student_id="STU-SEARCH")
        examiner = self.create_examiner()
        examination = self.create_examination(course, examiner)
        slot = ExaminationSlot(
            examination=examination,
            examiner=examiner,
            starts_at=examination.starts_at,
            ends_at=examination.starts_at + timedelta(minutes=30),
        )
        slot.bookings.append(Booking(student=student))
        db.session.add(slot)
        db.session.commit()

        response = self.client.get("/admin/students?q=STU-SEARCH")
        self.assertIn(b"STU-SEARCH", response.data)
        detail = self.client.get(f"/admin/students/{student.id}")
        self.assertIn(b"Final oral examination", detail.data)
        self.assertIn(b"Examiner One", detail.data)
        booking_search = self.client.get("/admin/bookings?q=STU-SEARCH")
        self.assertIn(b"Final oral examination", booking_search.data)

    def test_rubric_can_be_added_edited_and_deleted(self):
        course = self.create_course()
        examination = self.create_examination(course)
        response = self.client.post(
            f"/admin/examinations/{examination.id}/rubric",
            data={"criterion": "Knowledge", "max_score": "40"},
        )
        self.assertEqual(response.status_code, 302)
        criterion = ExaminationRubric.query.filter_by(
            examination_id=examination.id
        ).one()
        self.assertEqual(criterion.max_score, 40)
        self.assertEqual(
            self.client.get(
                f"/admin/examinations/{examination.id}/rubric"
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f"/admin/rubric/{criterion.id}/edit").status_code,
            200,
        )

        self.client.post(
            f"/admin/rubric/{criterion.id}/edit",
            data={"criterion": "Understanding", "max_score": "50"},
        )
        self.assertEqual(criterion.criterion, "Understanding")
        self.assertEqual(criterion.max_score, 50)

        self.client.post(f"/admin/rubric/{criterion.id}/delete")
        self.assertIsNone(db.session.get(ExaminationRubric, criterion.id))

    def test_rubric_in_use_cannot_be_changed_or_deleted(self):
        course = self.create_course()
        examiner = self.create_examiner()
        student = self.create_student(course)
        examination = self.create_examination(course, examiner)
        criterion = ExaminationRubric(
            examination=examination, criterion="Knowledge", max_score=20
        )
        slot = ExaminationSlot(
            examination=examination,
            examiner=examiner,
            starts_at=examination.starts_at,
            ends_at=examination.starts_at + timedelta(minutes=30),
        )
        booking = Booking(student=student, slot=slot)
        evaluation = Evaluation(booking=booking, examiner=examiner)
        evaluation.details.append(
            EvaluationDetail(rubric_criterion=criterion, score=15)
        )
        db.session.add_all([slot, criterion])
        db.session.commit()

        self.client.post(
            f"/admin/rubric/{criterion.id}/edit",
            data={"criterion": "Changed", "max_score": "20"},
        )
        self.client.post(f"/admin/rubric/{criterion.id}/delete")

        self.assertEqual(criterion.criterion, "Knowledge")
        self.assertIsNotNone(db.session.get(ExaminationRubric, criterion.id))

    def test_question_paper_upload_is_private_and_student_release_is_enforced(self):
        course = self.create_course()
        examiner = self.create_examiner()
        student = self.create_student(course)
        examination = self.create_examination(course, examiner)
        examination.status = "published"
        slot = ExaminationSlot(
            examination=examination,
            examiner=examiner,
            starts_at=examination.starts_at,
            ends_at=examination.starts_at + timedelta(minutes=30),
        )
        slot.bookings.append(Booking(student=student))
        db.session.add(slot)
        db.session.commit()

        upload_response = self.client.post(
            f"/admin/examinations/{examination.id}/question-paper",
            data={
                "question_paper": (
                    BytesIO(b"%PDF-1.4\nExam paper"),
                    "exam-paper.pdf",
                )
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_response.status_code, 302)
        paper = examination.question_paper
        saved_path = os.path.join(self.uploads.name, paper.stored_filename)
        self.assertTrue(os.path.isfile(saved_path))
        self.assertNotEqual(paper.stored_filename, paper.original_filename)
        admin_download = self.client.get(f"/papers/{paper.id}")
        self.assertEqual(admin_download.status_code, 200)
        admin_download.close()

        self.client.post("/logout")
        self.client.post(
            "/login",
            data={"email": student.user.email, "password": "student-password"},
        )
        response = self.client.get(f"/papers/{paper.id}")
        self.assertEqual(response.status_code, 403)

        examination.question_paper_releases_at = datetime.now(
            timezone.utc
        ) - timedelta(minutes=1)
        db.session.commit()
        response = self.client.get(f"/papers/{paper.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"%PDF-1.4\nExam paper")
        response.close()

        response = self.client.get(f"/static/question_papers/{paper.stored_filename}")
        self.assertEqual(response.status_code, 404)

        self.client.post("/logout")
        unbooked_student = self.create_student(
            course, student_id="STU-2", email="unbooked@example.test"
        )
        self.client.post(
            "/login",
            data={
                "email": unbooked_student.user.email,
                "password": "student-password",
            },
        )
        self.assertEqual(self.client.get(f"/papers/{paper.id}").status_code, 403)

    def test_question_paper_rejects_non_pdf_upload(self):
        course = self.create_course()
        examination = self.create_examination(course)
        self.assertEqual(
            self.client.get(
                f"/admin/examinations/{examination.id}/question-paper"
            ).status_code,
            200,
        )

        response = self.client.post(
            f"/admin/examinations/{examination.id}/question-paper",
            data={"question_paper": (BytesIO(b"not a pdf"), "paper.pdf")},
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"not a valid PDF", response.data)
        self.assertIsNone(examination.question_paper)

    def test_question_paper_upload_respects_request_size_limit(self):
        course = self.create_course()
        examination = self.create_examination(course)
        self.app.config["MAX_CONTENT_LENGTH"] = 100

        response = self.client.post(
            f"/admin/examinations/{examination.id}/question-paper",
            data={
                "question_paper": (
                    BytesIO(b"%PDF-" + b"x" * 200),
                    "large-paper.pdf",
                )
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 413)
        self.assertIsNone(examination.question_paper)


if __name__ == "__main__":
    unittest.main()
