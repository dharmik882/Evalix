# ExamSphere

ExamSphere is a Flask examination scheduling and evaluation portal. This repository
is being developed module by module.

## Phase 1–6: setup, administration, examiner, student, and booking workflow

### Requirements

- Python 3.10 or later
- Windows PowerShell (or another terminal)

### Setup

From the project directory:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Set credentials for the initial administrator account in the PowerShell session.
Use a private password with at least 12 characters; do not put real credentials in
source files:

```powershell
$env:EXAMSPHERE_ADMIN_USERNAME = "admin"
$env:EXAMSPHERE_ADMIN_EMAIL = "admin@example.com"
$env:EXAMSPHERE_ADMIN_PASSWORD = "choose-a-private-password"
$env:EXAMSPHERE_SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
```

Start the application:

```powershell
python run.py
```

The SQLite database file is stored in the Flask instance directory. Tables are
created from the SQLAlchemy models; no manual database setup is required. The
initial admin is created once, and its password is stored as a hash. Startup fails
with a clear error if the required admin settings or session secret are missing.

Visit `http://127.0.0.1:5000` to sign in or register. Student registration requires
an active course to exist in the database. Examiner accounts need administrator
approval before they can access their dashboard.

### Tests

```powershell
python -m unittest discover -s tests -v
```

The tests cover table creation, admin seeding, password hashing, model relationships,
registration validation, login, role-based redirects, and examiner approval gating.
Admin tests cover dashboard statistics, course and examination management,
eligibility assignment, examiner approval and activation, student search and
booking history, rubric restrictions, timeline validation, and private question
paper uploads/download access. Examiner tests cover role and approval gates,
assigned-examination privacy, slot validation and restrictions, booked-student
privacy, dashboard statistics, meeting link/status management, and rubric-based
evaluation submission.
Student tests cover role protection, examination availability and filters,
eligible examiner/slot selection, booking and capacity rules, cancellation,
booking history, concurrent capacity protection, results privacy, and profile
updates.

After signing in as the configured administrator, use the sidebar to manage courses,
examinations, examiners, students, and bookings. Examiners must be assigned eligible
courses before they can be assigned to an examination. Examination date/time inputs
are interpreted as UTC. Students can download a question paper only after its release
time, when the examination is published or completed, and when they have a booking.
Question papers are stored under the private Flask instance directory, not in
`static/`.

Approved examiners can view their assigned examinations, create slots only within
the configured slot-creation period, manage unbooked slots before student booking
starts, view students booked into their own slots, and manage meeting links and
statuses. Examination and slot times entered by examiners are interpreted as UTC.
Students can book only during each examination's configured booking period. Booking
and cancellation actions preserve their history, and slot writes are serialized by
SQLite transactions to prevent simultaneous overbooking. Examiners submit rubric
scores, remarks, and observations after completing the meeting; the result then
appears to that student.
