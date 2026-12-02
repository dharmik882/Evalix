import unittest

from app import create_app
from app.extensions import db
from app.models import Course, ExaminerProfile, StudentProfile, User


class AuthenticationTests(unittest.TestCase):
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
        self.client = self.app.test_client()
        self.course = Course(course_code="CS101", name="Computer Science")
        db.session.add(self.course)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def register_student(self, **overrides):
        form_data = {
            "full_name": "Student One",
            "email": "student@example.test",
            "password": "student-password",
            "confirm_password": "student-password",
            "student_id": "STU-1",
            "course_id": str(self.course.id),
            "contact_number": "5551234",
        }
        form_data.update(overrides)
        return self.client.post("/register/student", data=form_data)

    def register_examiner(self, **overrides):
        form_data = {
            "full_name": "Examiner One",
            "email": "examiner@example.test",
            "password": "examiner-password",
            "confirm_password": "examiner-password",
            "department": "Computer Science",
            "contact_number": "5559876",
        }
        form_data.update(overrides)
        return self.client.post("/register/examiner", data=form_data)

    def login(self, email, password):
        return self.client.post(
            "/login", data={"email": email, "password": password}
        )

    def test_student_registration_saves_profile_and_hashes_password(self):
        response = self.register_student()
        user = User.query.filter_by(email="student@example.test").one()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(user.role, "student")
        self.assertNotEqual(user.password_hash, "student-password")
        self.assertTrue(user.check_password("student-password"))
        self.assertEqual(user.student_profile.full_name, "Student One")
        self.assertEqual(user.student_profile.student_id, "STU-1")
        self.assertEqual(user.student_profile.course.course_code, "CS101")

    def test_registration_rejects_duplicate_email_and_student_id(self):
        self.register_student()
        duplicate_email = self.register_student(student_id="STU-2")
        duplicate_student_id = self.register_student(
            email="another@example.test"
        )

        self.assertEqual(duplicate_email.status_code, 200)
        self.assertIn(b"already registered", duplicate_email.data)
        self.assertEqual(duplicate_student_id.status_code, 200)
        self.assertIn(b"student ID is already registered", duplicate_student_id.data)
        self.assertEqual(User.query.filter_by(role="student").count(), 1)

    def test_student_registration_checks_password_and_required_course(self):
        mismatch = self.register_student(confirm_password="different-password")
        no_course = self.register_student(course_id="")
        invalid_email = self.register_student(email="not-an-email")

        self.assertIn(b"passwords do not match", mismatch.data)
        self.assertIn(b"Select an available course", no_course.data)
        self.assertIn(b"valid email address", invalid_email.data)
        self.assertEqual(User.query.filter_by(role="student").count(), 0)

    def test_login_form_uses_csrf_protection(self):
        self.app.config["WTF_CSRF_ENABLED"] = True
        response = self.client.post(
            "/login",
            data={"email": "admin@example.test", "password": "safe-test-password-123"},
        )

        self.assertEqual(response.status_code, 400)

    def test_examiner_registration_is_pending_until_approved(self):
        response = self.register_examiner()
        user = User.query.filter_by(email="examiner@example.test").one()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(user.role, "examiner")
        self.assertFalse(user.examiner_profile.is_approved)

        self.login("examiner@example.test", "examiner-password")
        dashboard_response = self.client.get("/examiner/dashboard")
        self.assertEqual(dashboard_response.status_code, 302)
        self.assertIn("/examiner/pending", dashboard_response.headers["Location"])
        self.assertEqual(self.client.get("/examiner/pending").status_code, 200)

    def test_login_redirects_each_role_to_their_dashboard(self):
        student_response = self.register_student()
        self.assertEqual(student_response.status_code, 302)
        self.login("student@example.test", "student-password")
        response = self.client.get("/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/student/dashboard", response.headers["Location"])

        self.client.post("/logout")
        admin_response = self.login("admin@example.test", "safe-test-password-123")
        self.assertEqual(admin_response.status_code, 302)
        response = self.client.get("/dashboard")
        self.assertIn("/admin/dashboard", response.headers["Location"])

        examiner = User(
            username="approved@example.test",
            email="approved@example.test",
            role="examiner",
        )
        examiner.set_password("approved-password")
        examiner.examiner_profile = ExaminerProfile(
            full_name="Approved Examiner",
            department="Science",
            contact_number="5550000",
            is_approved=True,
        )
        db.session.add(examiner)
        db.session.commit()
        self.client.post("/logout")
        self.login("approved@example.test", "approved-password")
        response = self.client.get("/dashboard")
        self.assertIn("/examiner/dashboard", response.headers["Location"])

    def test_invalid_credentials_and_cross_role_access_are_rejected(self):
        self.register_student()
        response = self.login("student@example.test", "incorrect-password")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Invalid email or password", response.data)

        self.login("student@example.test", "student-password")
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)


if __name__ == "__main__":
    unittest.main()
