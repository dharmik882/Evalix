import unittest
from datetime import datetime, timedelta, timezone

from app import create_app
from app.extensions import db
from app.models import (
    Booking,
    Course,
    Evaluation,
    Examination,
    ExaminationRubric,
    ExaminationSlot,
    ExaminerProfile,
    MeetingSession,
    StudentProfile,
    User,
)


class ExaminerFeatureTests(unittest.TestCase):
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
        self.examiner = self.create_examiner()
        self.examination = self.create_examination(self.examiner)
        self.login(self.examiner.user.email)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def create_examiner(self, email="examiner@example.test", approved=True):
        user = User(username=email, email=email, role="examiner")
        user.set_password("examiner-password")
        user.examiner_profile = ExaminerProfile(
            full_name="Examiner One",
            department="Computer Science",
            contact_number="5551234",
            is_approved=approved,
        )
        db.session.add(user)
        db.session.commit()
        return user.examiner_profile

    def create_examination(self, examiner, title="Final oral examination"):
        now = datetime.now(timezone.utc)
        examination = Examination(
            course=self.course,
            title=title,
            description="End of course evaluation",
            starts_at=now + timedelta(hours=2),
            ends_at=now + timedelta(hours=8),
            slot_creation_starts_at=now - timedelta(hours=1),
            slot_creation_ends_at=now + timedelta(hours=1),
            booking_starts_at=now + timedelta(hours=1),
            booking_ends_at=now + timedelta(hours=2),
            cancellation_deadline=now + timedelta(hours=1, minutes=30),
            duration_minutes=30,
            total_marks=100,
            status="published",
        )
        examination.examiners.append(examiner)
        db.session.add(examination)
        db.session.commit()
        return examination

    def create_student(self, student_id="STU-1", email="student@example.test"):
        user = User(username=email, email=email, role="student")
        user.set_password("student-password")
        user.student_profile = StudentProfile(
            full_name=f"Student {student_id}",
            student_id=student_id,
            course=self.course,
            contact_number="5554321",
        )
        db.session.add(user)
        db.session.commit()
        return user.student_profile

    def create_slot(self, examination=None, examiner=None, starts_at=None):
        examination = examination or self.examination
        examiner = examiner or self.examiner
        starts_at = starts_at or examination.starts_at + timedelta(hours=1)
        slot = ExaminationSlot(
            examination=examination,
            examiner=examiner,
            starts_at=starts_at,
            ends_at=starts_at + timedelta(minutes=30),
            capacity=2,
            is_open=True,
        )
        db.session.add(slot)
        db.session.commit()
        return slot

    def login(self, email):
        return self.client.post(
            "/login",
            data={"email": email, "password": "examiner-password"},
        )

    def slot_form(self, start_offset_hours=4, **overrides):
        starts_at = datetime.now(timezone.utc) + timedelta(hours=start_offset_hours)
        ends_at = starts_at + timedelta(minutes=30)
        data = {
            "starts_at": starts_at.strftime("%Y-%m-%dT%H:%M"),
            "ends_at": ends_at.strftime("%Y-%m-%dT%H:%M"),
            "capacity": "2",
        }
        data.update(overrides)
        return data

    def test_examiner_routes_require_login_correct_role_and_approval(self):
        self.client.post("/logout")
        response = self.client.get("/examiner/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

        student = self.create_student()
        self.client.post(
            "/login",
            data={"email": student.user.email, "password": "student-password"},
        )
        self.assertEqual(self.client.get("/examiner/dashboard").status_code, 403)

        self.client.post("/logout")
        pending = self.create_examiner("pending@example.test", approved=False)
        self.login(pending.user.email)
        response = self.client.get("/examiner/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/examiner/pending", response.headers["Location"])

    def test_dashboard_shows_assigned_examiner_statistics(self):
        first_slot = self.create_slot()
        second_slot = self.create_slot(
            starts_at=self.examination.starts_at + timedelta(hours=2)
        )
        third_slot = self.create_slot(
            starts_at=self.examination.starts_at + timedelta(hours=3)
        )
        student_one = self.create_student("STU-1", "student1@example.test")
        student_two = self.create_student("STU-2", "student2@example.test")
        student_three = self.create_student("STU-3", "student3@example.test")
        first_booking = Booking(
            student=student_one, slot=first_slot, status="booked"
        )
        pending_booking = Booking(
            student=student_two, slot=second_slot, status="completed"
        )
        submitted_booking = Booking(
            student=student_three, slot=third_slot, status="completed"
        )
        submitted_booking.evaluation = Evaluation(
            examiner=self.examiner,
            total_score=90,
            submitted_at=datetime.now(timezone.utc),
        )
        db.session.add_all([first_booking, pending_booking, submitted_booking])
        db.session.commit()

        response = self.client.get("/examiner/dashboard")

        self.assertEqual(response.status_code, 200)
        for label in (
            b"Assigned examinations",
            b"Slots created",
            b"Booked students",
            b"Pending evaluations",
            b"Completed evaluations",
        ):
            self.assertIn(label, response.data)
        self.assertIn(b">3</p>", response.data)
        self.assertIn(b">1</p>", response.data)

    def test_examiners_only_view_assigned_examinations_and_their_slots(self):
        unassigned_examiner = self.create_examiner("other@example.test")
        other_examination = self.create_examination(
            unassigned_examiner, title="Private examination"
        )

        response = self.client.get(
            f"/examiner/examinations/{other_examination.id}"
        )
        self.assertEqual(response.status_code, 404)

        slots_response = self.client.get("/examiner/slots")
        self.assertEqual(slots_response.status_code, 200)
        self.assertNotIn(b"Private examination", slots_response.data)

    def test_slot_creation_checks_schedule_window_capacity_and_overlap(self):
        response = self.client.post(
            f"/examiner/examinations/{self.examination.id}/slots/new",
            data=self.slot_form(),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.client.get(f"/examiner/examinations/{self.examination.id}").status_code,
            200,
        )
        self.assertEqual(
            ExaminationSlot.query.filter_by(examiner_id=self.examiner.id).count(),
            1,
        )

        overlap_data = self.slot_form(start_offset_hours=4)
        response = self.client.post(
            f"/examiner/examinations/{self.examination.id}/slots/new",
            data=overlap_data,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"overlaps another slot", response.data)

        invalid_capacity = self.slot_form(
            start_offset_hours=5, capacity="0"
        )
        response = self.client.post(
            f"/examiner/examinations/{self.examination.id}/slots/new",
            data=invalid_capacity,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Capacity must be at least one", response.data)

    def test_slot_creation_is_rejected_outside_admin_configured_window(self):
        self.examination.slot_creation_starts_at = (
            datetime.now(timezone.utc) + timedelta(hours=1)
        )
        db.session.commit()

        response = self.client.post(
            f"/examiner/examinations/{self.examination.id}/slots/new",
            data=self.slot_form(),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"configured creation period", response.data)
        self.assertEqual(ExaminationSlot.query.count(), 0)

    def test_slots_with_bookings_cannot_be_edited_or_deleted(self):
        slot = self.create_slot()
        booking = Booking(student=self.create_student(), slot=slot)
        db.session.add(booking)
        db.session.commit()

        edit_response = self.client.post(
            f"/examiner/slots/{slot.id}/edit", data=self.slot_form()
        )
        delete_response = self.client.post(
            f"/examiner/slots/{slot.id}/delete"
        )

        self.assertEqual(edit_response.status_code, 409)
        self.assertEqual(delete_response.status_code, 409)

    def test_booked_student_data_is_limited_to_examiners_own_slots(self):
        owned_slot = self.create_slot()
        owned_booking = Booking(
            student=self.create_student(), slot=owned_slot
        )
        db.session.add(owned_booking)

        other_examiner = self.create_examiner("other@example.test")
        other_examination = self.create_examination(
            other_examiner, title="Other examiner examination"
        )
        other_slot = self.create_slot(
            examination=other_examination, examiner=other_examiner
        )
        other_booking = Booking(
            student=self.create_student("STU-2", "other-student@example.test"),
            slot=other_slot,
        )
        db.session.add_all([owned_booking, other_booking])
        db.session.commit()

        response = self.client.get("/examiner/bookings")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Student STU-1", response.data)
        self.assertNotIn(b"Student STU-2", response.data)
        own_slot_response = self.client.get(
            f"/examiner/slots/{owned_slot.id}/bookings"
        )
        self.assertEqual(own_slot_response.status_code, 200)
        self.assertIn(b"Student STU-1", own_slot_response.data)
        self.assertEqual(
            self.client.get(
                f"/examiner/slots/{other_slot.id}/bookings"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/examiner/bookings/{other_booking.id}"
            ).status_code,
            404,
        )

    def test_meeting_link_and_status_are_validated_and_saved(self):
        slot = self.create_slot()
        booking = Booking(student=self.create_student(), slot=slot)
        db.session.add(booking)
        db.session.commit()

        invalid_response = self.client.post(
            f"/examiner/bookings/{booking.id}/meeting",
            data={"meeting_link": "javascript:alert(1)", "status": "scheduled"},
        )
        self.assertEqual(invalid_response.status_code, 200)
        self.assertIn(b"valid HTTP or HTTPS meeting link", invalid_response.data)
        self.assertIsNone(MeetingSession.query.first())

        valid_response = self.client.post(
            f"/examiner/bookings/{booking.id}/meeting",
            data={
                "meeting_link": "https://meet.example.test/session",
                "status": "scheduled",
            },
        )
        self.assertEqual(valid_response.status_code, 302)
        self.assertEqual(
            booking.meeting_session.meeting_link,
            "https://meet.example.test/session",
        )

        completed_response = self.client.post(
            f"/examiner/bookings/{booking.id}/meeting",
            data={"meeting_link": "", "status": "completed"},
        )
        self.assertEqual(completed_response.status_code, 302)
        self.assertEqual(booking.meeting_session.status, "completed")
        self.assertEqual(booking.status, "completed")

    def test_completed_examiner_booking_can_be_evaluated_and_published(self):
        student = self.create_student()
        slot = self.create_slot()
        booking = Booking(student=student, slot=slot, status="completed")
        criterion = ExaminationRubric(
            examination=self.examination,
            criterion="Understanding",
            description="Knowledge of the subject",
            max_score=10,
        )
        db.session.add_all([booking, criterion])
        db.session.commit()

        form_response = self.client.get(
            f"/examiner/bookings/{booking.id}/evaluation"
        )
        self.assertEqual(form_response.status_code, 200)
        self.assertIn(b"Understanding", form_response.data)

        invalid_response = self.client.post(
            f"/examiner/bookings/{booking.id}/evaluation",
            data={f"score_{criterion.id}": "11", "remarks": "Remark"},
        )
        self.assertEqual(invalid_response.status_code, 200)
        self.assertIn(b"must be between 0 and 10", invalid_response.data)
        self.assertIsNone(booking.evaluation)

        response = self.client.post(
            f"/examiner/bookings/{booking.id}/evaluation",
            data={
                f"score_{criterion.id}": "9",
                f"comment_{criterion.id}": "Strong answer",
                "remarks": "Good work",
                "observations": "Explained the reasoning clearly",
            },
        )
        self.assertEqual(response.status_code, 302)
        evaluation = booking.evaluation
        self.assertEqual(evaluation.total_score, 9)
        self.assertIsNotNone(evaluation.submitted_at)
        self.assertEqual(evaluation.details[0].comment, "Strong answer")

        self.client.post("/logout")
        student_client = self.app.test_client()
        student_login = student_client.post(
            "/login",
            data={"email": student.user.email, "password": "student-password"},
        )
        self.assertEqual(student_login.status_code, 302)
        dashboard_response = student_client.get("/dashboard")
        self.assertEqual(dashboard_response.status_code, 302)
        self.assertIn("/student/dashboard", dashboard_response.headers["Location"])
        results_response = student_client.get("/student/results")
        self.assertEqual(results_response.status_code, 200)
        self.assertIn(b"Final oral examination", results_response.data)
        self.assertIn(b"9", results_response.data)


if __name__ == "__main__":
    unittest.main()
