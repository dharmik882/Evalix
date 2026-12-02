import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import tempfile
from threading import Barrier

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
    StudentProfile,
    User,
)


class StudentFeatureTests(unittest.TestCase):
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
        self.other_course = Course(course_code="MA101", name="Mathematics")
        db.session.add_all([self.course, self.other_course])
        db.session.commit()
        self.student = self.create_student()
        self.examiner = self.create_examiner(eligible_courses=[self.course])
        self.examination = self.create_examination(self.examiner)
        self.slot = self.create_slot(self.examination, self.examiner)
        self.login(self.student.user.email)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def create_student(self, student_id="STU-1", email="student@example.test"):
        user = User(username=email, email=email, role="student")
        user.set_password("student-password")
        user.student_profile = StudentProfile(
            full_name="Student One",
            student_id=student_id,
            course=self.course,
            contact_number="5551234",
        )
        db.session.add(user)
        db.session.commit()
        return user.student_profile

    def create_examiner(
        self,
        email="examiner@example.test",
        eligible_courses=(),
        approved=True,
        active=True,
    ):
        user = User(
            username=email,
            email=email,
            role="examiner",
            is_active=active,
        )
        user.set_password("examiner-password")
        user.examiner_profile = ExaminerProfile(
            full_name="Examiner One",
            department="Computer Science",
            contact_number="5555678",
            is_approved=approved,
            eligible_courses=list(eligible_courses),
        )
        db.session.add(user)
        db.session.commit()
        return user.examiner_profile

    def create_examination(
        self,
        examiner,
        title="Final oral examination",
        course=None,
        status="published",
        starts_offset_hours=4,
        booking_starts_offset_hours=-1,
        booking_ends_offset_hours=1,
    ):
        now = datetime.now(timezone.utc)
        examination = Examination(
            course=course or self.course,
            title=title,
            description="End of course evaluation",
            starts_at=now + timedelta(hours=starts_offset_hours),
            ends_at=now + timedelta(hours=starts_offset_hours + 2),
            slot_creation_starts_at=now - timedelta(days=1),
            slot_creation_ends_at=now + timedelta(days=1),
            booking_starts_at=now + timedelta(hours=booking_starts_offset_hours),
            booking_ends_at=now + timedelta(hours=booking_ends_offset_hours),
            cancellation_deadline=now + timedelta(minutes=30),
            duration_minutes=30,
            total_marks=100,
            status=status,
        )
        examination.examiners.append(examiner)
        db.session.add(examination)
        db.session.commit()
        return examination

    def create_slot(
        self,
        examination,
        examiner,
        capacity=1,
        starts_at=None,
        is_open=True,
    ):
        starts_at = starts_at or examination.starts_at + timedelta(minutes=30)
        slot = ExaminationSlot(
            examination=examination,
            examiner=examiner,
            starts_at=starts_at,
            ends_at=starts_at + timedelta(minutes=30),
            capacity=capacity,
            is_open=is_open,
        )
        db.session.add(slot)
        db.session.commit()
        return slot

    def login(self, email):
        return self.client.post(
            "/login",
            data={"email": email, "password": "student-password"},
        )

    def test_student_routes_require_login_and_student_role(self):
        self.client.post("/logout")
        response = self.client.get("/student/dashboard")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

        self.client.post(
            "/login",
            data={"email": "admin@example.test", "password": "safe-test-password-123"},
        )
        self.assertEqual(self.client.get("/student/profile").status_code, 403)

    def test_dashboard_and_examination_search_filters_only_bookable_exams(self):
        another_exam = self.create_examination(
            self.examiner, title="Practical examination", starts_offset_hours=6
        )
        self.create_slot(another_exam, self.examiner)
        future_window_exam = self.create_examination(
            self.examiner,
            title="Not open yet",
            starts_offset_hours=8,
            booking_starts_offset_hours=2,
            booking_ends_offset_hours=3,
        )
        self.create_slot(future_window_exam, self.examiner)

        dashboard = self.client.get("/student/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        for label in (
            b"Available examinations",
            b"Available slots",
            b"Upcoming examinations",
            b"Total booked slots",
            b"Published results",
        ):
            self.assertIn(label, dashboard.data)

        searched = self.client.get("/student/examinations?q=Practical")
        self.assertIn(b"Practical examination", searched.data)
        self.assertNotIn(b"Final oral examination", searched.data)

        date_filter = self.examination.starts_at.strftime("%Y-%m-%d")
        dated = self.client.get(f"/student/examinations?date={date_filter}")
        self.assertIn(b"Final oral examination", dated.data)
        self.assertNotIn(b"Not open yet", dated.data)

        course_filter = self.client.get(
            f"/student/examinations?course_id={self.other_course.id}"
        )
        self.assertNotIn(b"Final oral examination", course_filter.data)

    def test_only_approved_eligible_assigned_examiners_and_open_slots_are_listed(self):
        unapproved = self.create_examiner(
            "pending@example.test",
            eligible_courses=[self.course],
            approved=False,
        )
        unapproved_slot = self.create_slot(self.examination, unapproved)

        ineligible = self.create_examiner(
            "ineligible@example.test",
            eligible_courses=[self.other_course],
        )
        ineligible_slot = self.create_slot(self.examination, ineligible)
        self.create_slot(self.examination, self.examiner, is_open=False)
        full_slot = self.create_slot(self.examination, self.examiner, capacity=1)
        second_student = self.create_student("STU-2", "second@example.test")
        db.session.add(Booking(student=second_student, slot=full_slot))
        db.session.commit()

        response = self.client.get(
            f"/student/examinations/{self.examination.id}/examiners"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Examiner One", response.data)
        self.assertNotIn(b"pending@example.test", response.data)
        self.assertNotIn(b"ineligible@example.test", response.data)
        self.assertEqual(
            self.client.get(
                f"/student/examinations/{self.examination.id}/examiners/{unapproved.id}/slots"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/student/slots/{unapproved_slot.id}/confirm").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/student/slots/{ineligible_slot.id}/confirm").status_code,
            404,
        )

    def test_student_can_confirm_booking_and_full_slot_closes(self):
        confirmation = self.client.get(f"/student/slots/{self.slot.id}/confirm")
        self.assertEqual(confirmation.status_code, 200)
        self.assertIn(b"Confirm your booking", confirmation.data)

        response = self.client.post(f"/student/slots/{self.slot.id}/confirm")

        self.assertEqual(response.status_code, 302)
        booking = Booking.query.filter_by(student_id=self.student.id).one()
        self.assertEqual(booking.status, "booked")
        self.assertFalse(self.slot.is_open)
        booking_page = self.client.get(response.headers["Location"])
        self.assertEqual(booking_page.status_code, 200)
        self.assertIn(b"Final oral examination", booking_page.data)
        self.assertIn(b"202", booking_page.data)

    def test_capacity_two_slot_stays_open_until_both_places_are_taken(self):
        self.slot.capacity = 2
        db.session.commit()

        self.client.post(f"/student/slots/{self.slot.id}/confirm")
        self.assertTrue(self.slot.is_open)

        second_student = self.create_student("STU-2", "second@example.test")
        self.client.post("/logout")
        self.login(second_student.user.email)
        self.client.post(f"/student/slots/{self.slot.id}/confirm")

        self.assertFalse(self.slot.is_open)
        self.assertEqual(
            Booking.query.filter_by(
                slot_id=self.slot.id,
                status="booked",
            ).count(),
            2,
        )

    def test_simultaneous_booking_requests_cannot_exceed_capacity(self):
        with tempfile.TemporaryDirectory() as directory:
            database_path = os.path.join(directory, "concurrent.sqlite")
            app = create_app(
                {
                    "TESTING": True,
                    "SECRET_KEY": "test-secret-key",
                    "WTF_CSRF_ENABLED": False,
                    "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
                    "SQLALCHEMY_ENGINE_OPTIONS": {
                        "connect_args": {"timeout": 10}
                    },
                    "ADMIN_USERNAME": "admin",
                    "ADMIN_EMAIL": "admin@example.test",
                    "ADMIN_PASSWORD": "safe-test-password-123",
                }
            )
            now = datetime.now(timezone.utc)
            with app.app_context():
                course = Course(course_code="CS202", name="Concurrency")
                examiner_user = User(
                    username="examiner@example.test",
                    email="examiner@example.test",
                    role="examiner",
                )
                examiner_user.set_password("examiner-password")
                examiner_user.examiner_profile = ExaminerProfile(
                    full_name="Examiner",
                    department="Science",
                    contact_number="5550000",
                    is_approved=True,
                    eligible_courses=[course],
                )
                examination = Examination(
                    course=course,
                    title="Concurrent booking",
                    starts_at=now + timedelta(hours=4),
                    ends_at=now + timedelta(hours=6),
                    slot_creation_starts_at=now - timedelta(days=1),
                    slot_creation_ends_at=now + timedelta(days=1),
                    booking_starts_at=now - timedelta(minutes=1),
                    booking_ends_at=now + timedelta(hours=1),
                    cancellation_deadline=now + timedelta(minutes=30),
                    status="published",
                )
                examination.examiners.append(examiner_user.examiner_profile)
                slot = ExaminationSlot(
                    examination=examination,
                    examiner=examiner_user.examiner_profile,
                    starts_at=now + timedelta(hours=4, minutes=30),
                    ends_at=now + timedelta(hours=5),
                    capacity=1,
                    is_open=True,
                )
                students = []
                for number in (1, 2):
                    user = User(
                        username=f"student{number}@example.test",
                        email=f"student{number}@example.test",
                        role="student",
                    )
                    user.set_password("student-password")
                    user.student_profile = StudentProfile(
                        full_name=f"Student {number}",
                        student_id=f"STU-{number}",
                        course=course,
                        contact_number="5551111",
                    )
                    students.append(user)
                db.session.add_all([course, examiner_user, examination, slot, *students])
                db.session.commit()
                slot_id = slot.id
                db.session.remove()

            clients = [app.test_client(), app.test_client()]
            for number, client in enumerate(clients, start=1):
                client.post(
                    "/login",
                    data={
                        "email": f"student{number}@example.test",
                        "password": "student-password",
                    },
                )

            barrier = Barrier(2)

            def submit_booking(client):
                barrier.wait()
                return client.post(f"/student/slots/{slot_id}/confirm")

            with ThreadPoolExecutor(max_workers=2) as executor:
                responses = list(executor.map(submit_booking, clients))

            self.assertTrue(all(response.status_code == 302 for response in responses))
            with app.app_context():
                bookings = Booking.query.filter_by(
                    slot_id=slot_id,
                    status="booked",
                ).all()
                saved_slot = db.session.get(ExaminationSlot, slot_id)
                self.assertEqual(len(bookings), 1)
                self.assertFalse(saved_slot.is_open)
                db.session.remove()
                db.engine.dispose()

    def test_duplicate_and_overlapping_examination_bookings_are_rejected(self):
        second_slot = self.create_slot(
            self.examination,
            self.examiner,
            capacity=2,
            starts_at=self.slot.starts_at + timedelta(hours=1),
        )
        self.client.post(f"/student/slots/{self.slot.id}/confirm")
        duplicate = self.client.post(
            f"/student/slots/{second_slot.id}/confirm",
            follow_redirects=True,
        )
        self.assertEqual(duplicate.status_code, 200)
        self.assertIn(b"already have a booking", duplicate.data)
        self.assertEqual(Booking.query.filter_by(student_id=self.student.id).count(), 1)

        overlapping_exam = self.create_examination(
            self.examiner,
            title="Overlapping examination",
            starts_offset_hours=4,
        )
        overlapping_slot = self.create_slot(
            overlapping_exam,
            self.examiner,
            starts_at=self.slot.starts_at + timedelta(minutes=10),
        )
        response = self.client.post(
            f"/student/slots/{overlapping_slot.id}/confirm",
            follow_redirects=True,
        )
        self.assertIn(b"overlaps another examination", response.data)
        self.assertEqual(Booking.query.filter_by(student_id=self.student.id).count(), 1)

    def test_booking_window_is_checked_again_on_submission(self):
        self.examination.booking_starts_at = (
            datetime.now(timezone.utc) + timedelta(hours=1)
        )
        db.session.commit()

        response = self.client.post(
            f"/student/slots/{self.slot.id}/confirm",
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"booking is not currently open", response.data)
        self.assertEqual(Booking.query.count(), 0)

    def test_cancellation_keeps_history_and_reopens_slot(self):
        self.client.post(f"/student/slots/{self.slot.id}/confirm")
        booking = Booking.query.filter_by(student_id=self.student.id).one()

        response = self.client.post(
            f"/student/bookings/{booking.id}/cancel",
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(booking.status, "cancelled")
        self.assertIsNotNone(booking.cancelled_at)
        self.assertTrue(self.slot.is_open)
        self.assertEqual(Booking.query.filter_by(id=booking.id).count(), 1)
        cancelled_history = self.client.get("/student/bookings?view=cancelled")
        self.assertIn(b"Final oral examination", cancelled_history.data)

    def test_cancellation_after_deadline_is_rejected(self):
        self.client.post(f"/student/slots/{self.slot.id}/confirm")
        booking = Booking.query.filter_by(student_id=self.student.id).one()
        booking.slot.examination.cancellation_deadline = (
            datetime.now(timezone.utc) - timedelta(minutes=1)
        )
        db.session.commit()

        response = self.client.post(
            f"/student/bookings/{booking.id}/cancel",
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(booking.status, "booked")
        self.assertIn(b"cancellation deadline has passed", response.data)

    def test_history_results_and_profile_are_scoped_to_current_student(self):
        booking = Booking(student=self.student, slot=self.slot)
        criterion = ExaminationRubric(
            examination=self.examination,
            criterion="Understanding",
            max_score=10,
        )
        evaluation = Evaluation(
            booking=booking,
            examiner=self.examiner,
            total_score=9,
            remarks="Good work",
            observations="Clear explanation",
            submitted_at=datetime.now(timezone.utc),
        )
        evaluation.details.append(
            EvaluationDetail(
                rubric_criterion=criterion,
                score=9,
                comment="Strong understanding",
            )
        )
        db.session.add_all([booking, criterion, evaluation])
        db.session.commit()

        result_response = self.client.get("/student/results")
        self.assertEqual(result_response.status_code, 200)
        self.assertIn(b"Final oral examination", result_response.data)
        detail_response = self.client.get(f"/student/results/{evaluation.id}")
        self.assertEqual(detail_response.status_code, 200)
        self.assertIn(b"Strong understanding", detail_response.data)

        another_student = self.create_student("STU-3", "third@example.test")
        other_booking = Booking(student=another_student, slot=self.create_slot(
            self.examination,
            self.examiner,
            capacity=3,
            starts_at=self.slot.starts_at + timedelta(hours=1),
        ))
        other_evaluation = Evaluation(
            booking=other_booking,
            examiner=self.examiner,
            total_score=7,
            submitted_at=datetime.now(timezone.utc),
        )
        db.session.add(other_evaluation)
        db.session.commit()
        self.assertEqual(
            self.client.get(f"/student/results/{other_evaluation.id}").status_code,
            404,
        )

        profile_response = self.client.post(
            "/student/profile",
            data={
                "full_name": "Updated Student",
                "contact_number": "5559999",
                "email": "attacker@example.test",
                "student_id": "OTHER",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Updated Student", profile_response.data)
        self.assertEqual(self.student.full_name, "Updated Student")
        self.assertEqual(self.student.contact_number, "5559999")
        self.assertEqual(self.student.user.email, "student@example.test")
        self.assertEqual(self.student.student_id, "STU-1")


if __name__ == "__main__":
    unittest.main()
