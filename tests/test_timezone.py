import os
import re
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["SECRET_KEY"] = "test-secret-key"

from app import app, application_now, db
from models import (
    Booking,
    Course,
    ExaminerProfile,
    Examination,
    ExaminationSlot,
    StudentProfile,
    User,
)
from werkzeug.security import generate_password_hash


class ApplicationTimezoneTests(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True, WTF_CSRF_ENABLED=True)
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        self.examiner = self.create_user("examiner", "examiner")
        self.student = self.create_user("student", "student")
        self.base_time = datetime(2032, 5, 1, 10, 0)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def create_user(self, username, role):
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
                    full_name="Timezone Examiner",
                    department="Engineering",
                    is_approved=True,
                )
            )
        elif role == "student":
            db.session.add(
                StudentProfile(
                    user_id=user.id,
                    student_id=f"{username}-id",
                    full_name="Timezone Student",
                )
            )
        db.session.commit()
        return user

    def csrf_token(self):
        response = self.client.get("/login")
        match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def post_form(self, path, data):
        return self.client.post(
            path,
            data={**data, "csrf_token": self.csrf_token()},
        )

    def login(self, user):
        response = self.post_form(
            "/login",
            {"username": user.username, "password": "test-password"},
        )
        self.assertEqual(response.status_code, 302)

    def logout(self):
        self.assertEqual(self.post_form("/logout", {}).status_code, 302)

    def make_examination(
        self,
        title,
        slot_creation_start,
        slot_creation_end,
        booking_start,
        booking_end,
        slot_start,
    ):
        course = Course(
            course_code=f"TZ{Course.query.count() + 1:03}",
            course_name=f"{title} Course",
        )
        db.session.add(course)
        db.session.flush()
        examination = Examination(
            course_id=course.id,
            title=title,
            slot_creation_start=slot_creation_start,
            slot_creation_end=slot_creation_end,
            booking_start=booking_start,
            booking_end=booking_end,
            examination_date=date(2032, 5, 10),
            is_published=True,
        )
        db.session.add(examination)
        db.session.flush()
        slot = ExaminationSlot(
            examination_id=examination.id,
            examiner_id=self.examiner.id,
            start_time=slot_start,
            end_time=slot_start + timedelta(minutes=30),
            capacity=2,
        )
        db.session.add(slot)
        db.session.commit()
        return examination, slot

    def test_application_clock_returns_naive_ist_on_a_utc_server(self):
        old_tz = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()
        try:
            utc_now = datetime.now(timezone.utc)
            app_now = application_now()
            expected_ist_now = utc_now.astimezone(
                ZoneInfo("Asia/Kolkata")
            ).replace(tzinfo=None)
            self.assertIsNone(app_now.tzinfo)
            self.assertLessEqual(abs(app_now - expected_ist_now), timedelta(seconds=2))

            server_local_now = datetime.now()
            offset = app_now - server_local_now
            self.assertLessEqual(
                abs(offset - timedelta(hours=5, minutes=30)),
                timedelta(seconds=2),
            )
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()

    def test_examiner_slot_creation_window_uses_ist_boundaries(self):
        start_exam, _ = self.make_examination(
            "Slot Window Start",
            self.base_time,
            self.base_time + timedelta(hours=1),
            self.base_time + timedelta(hours=2),
            self.base_time + timedelta(hours=3),
            datetime(2032, 5, 10, 9, 0),
        )
        end_exam, _ = self.make_examination(
            "Slot Window End",
            self.base_time - timedelta(hours=1),
            self.base_time,
            self.base_time + timedelta(hours=1),
            self.base_time + timedelta(hours=2),
            datetime(2032, 5, 10, 9, 0),
        )
        outside_exam, _ = self.make_examination(
            "Slot Window Closed",
            self.base_time,
            self.base_time + timedelta(hours=1),
            self.base_time + timedelta(hours=2),
            self.base_time + timedelta(hours=3),
            datetime(2032, 5, 10, 9, 0),
        )
        self.login(self.examiner)

        for index, (examination, frozen_now) in enumerate((
            (start_exam, self.base_time),
            (end_exam, self.base_time),
        )):
            slot_start = datetime.combine(
                examination.examination_date, datetime.min.time()
            ) + timedelta(hours=10 + index, minutes=10)
            with self.subTest(exam=examination.title, boundary=frozen_now):
                with patch("app.application_now", return_value=frozen_now):
                    response = self.post_form(
                        "/examiner/slots/new",
                        {
                            "examination_id": str(examination.id),
                            "start_time": slot_start.strftime("%Y-%m-%dT%H:%M"),
                            "end_time": (slot_start + timedelta(minutes=30)).strftime(
                                "%Y-%m-%dT%H:%M"
                            ),
                            "capacity": "1",
                        },
                    )
                self.assertEqual(response.status_code, 302)
                self.assertEqual(
                    ExaminationSlot.query.filter_by(
                        examination_id=examination.id,
                        examiner_id=self.examiner.id,
                    ).count(),
                    2,
                )

        closed_start = outside_exam.booking_start + timedelta(minutes=10)
        with patch(
            "app.application_now", return_value=self.base_time - timedelta(microseconds=1)
        ):
            closed_response = self.post_form(
                "/examiner/slots/new",
                {
                    "examination_id": str(outside_exam.id),
                    "start_time": closed_start.strftime("%Y-%m-%dT%H:%M"),
                    "end_time": (closed_start + timedelta(minutes=30)).strftime(
                        "%Y-%m-%dT%H:%M"
                    ),
                    "capacity": "1",
                },
            )
        self.assertEqual(closed_response.status_code, 200)
        self.assertEqual(
            ExaminationSlot.query.filter_by(
                examination_id=outside_exam.id,
                examiner_id=self.examiner.id,
            ).count(),
            1,
        )

    def test_student_booking_window_uses_ist_inclusive_boundaries(self):
        cases = (
            ("Booking At Start", self.base_time, self.base_time + timedelta(hours=1),
             self.base_time, True),
            ("Booking At End", self.base_time - timedelta(hours=1), self.base_time,
             self.base_time, True),
            ("Before Booking", self.base_time, self.base_time + timedelta(hours=1),
             self.base_time - timedelta(microseconds=1), False),
            ("After Booking", self.base_time - timedelta(hours=1), self.base_time,
             self.base_time + timedelta(microseconds=1), False),
        )
        self.login(self.student)
        for index, (title, booking_start, booking_end, frozen_now, should_book) in enumerate(
            cases
        ):
            examination, slot = self.make_examination(
                title,
                self.base_time - timedelta(days=2),
                self.base_time - timedelta(days=1),
                booking_start,
                booking_end,
                self.base_time + timedelta(days=9, hours=index),
            )
            with self.subTest(title=title, frozen_now=frozen_now):
                with patch("app.application_now", return_value=frozen_now):
                    response = self.post_form(
                        f"/student/examinations/{examination.id}/book",
                        {
                            "slot_id": str(slot.id),
                            "examiner_id": str(self.examiner.id),
                        },
                    )
                self.assertEqual(response.status_code, 302)
                booking_count = Booking.query.filter_by(
                    examination_id=examination.id,
                    student_id=self.student.id,
                    booking_status="active",
                ).count()
                self.assertEqual(booking_count, int(should_book))

    def test_admin_rejects_timezone_aware_schedule_form_values(self):
        admin = self.create_user("admin", "admin")
        course = Course(course_code="TZ999", course_name="Timezone Course")
        db.session.add(course)
        db.session.commit()
        self.login(admin)
        local_time = self.base_time.strftime("%Y-%m-%dT%H:%M")
        form = {
            "course_id": str(course.id),
            "title": "Aware Schedule",
            "description": "",
            "slot_creation_start": f"{local_time}+05:30",
            "slot_creation_end": (
                self.base_time + timedelta(hours=1)
            ).strftime("%Y-%m-%dT%H:%M"),
            "booking_start": (
                self.base_time + timedelta(hours=2)
            ).strftime("%Y-%m-%dT%H:%M"),
            "booking_end": (
                self.base_time + timedelta(hours=3)
            ).strftime("%Y-%m-%dT%H:%M"),
            "examination_date": "2032-05-10",
        }
        response = self.post_form("/admin/examinations/new", form)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"without a timezone offset", response.data)
        self.assertEqual(Examination.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
