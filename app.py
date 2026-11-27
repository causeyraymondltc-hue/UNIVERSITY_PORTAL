from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, session
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
import requests
import os
import uuid

app = Flask(__name__)
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")
app.secret_key = os.getenv("FLASK_SECRET_KEY", "dev-only-change-this")
load_dotenv()

# University application fee
APPLICATION_FEE = 15000

# Paystack secret key
PAYSTACK_SECRET_KEY = os.getenv("PAYSTACK_SECRET_KEY")
# Database connection
def get_db():
    conn = sqlite3.connect("university.db")
    conn.row_factory = sqlite3.Row
    return conn


# Create database
def create_database():
    conn = get_db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fullname TEXT,
            email TEXT,
            phone TEXT,
            course TEXT,
            application_number TEXT,
            payment_reference TEXT,
            payment_status TEXT DEFAULT 'Pending'
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS student_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fullname TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        )
    """)

    # Add admission status to existing student database
    columns = [row["name"] for row in conn.execute(
        "PRAGMA table_info(students)"
    ).fetchall()]

    if "admission_status" not in columns:
        conn.execute("""
            ALTER TABLE students
            ADD COLUMN admission_status TEXT DEFAULT 'Pending'
        """)
    conn.commit()
    conn.close()


# Homepage
@app.route("/")
def home():
    return render_template("index.html")


# Student application
@app.route("/apply", methods=["POST"])
def apply():

    fullname = request.form["fullname"]
    email = request.form["email"]
    phone = request.form["phone"]
    course = request.form["course"]

    application_number = "UNI" + str(uuid.uuid4().hex[:8]).upper()

    reference = str(uuid.uuid4().hex)

    conn = get_db()

    conn.execute("""
        INSERT INTO students
        (fullname, email, phone, course,
         application_number, payment_reference)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        fullname,
        email,
        phone,
        course,
        application_number,
        reference
    ))

    conn.commit()
    conn.close()

    return redirect(url_for(
        "payment",
        reference=reference
    ))


# Payment page
@app.route("/payment/<reference>")
def payment(reference):

    if not PAYSTACK_SECRET_KEY:
        return "Payment configuration is missing.", 500

    conn = get_db()

    student = conn.execute(
        "SELECT * FROM students WHERE payment_reference=?",
        (reference,)
    ).fetchone()

    conn.close()

    if not student:
        return "Application not found.", 404

    if student["payment_status"] == "Paid":
        return "This application has already been paid."

    # Initialize Paystack payment
    response = requests.post(
        "https://api.paystack.co/transaction/initialize",

        headers={
            "Authorization": "Bearer " + PAYSTACK_SECRET_KEY,
            "Content-Type": "application/json"
        },

        json={
            "email": student["email"],
            "amount": APPLICATION_FEE * 100,
            "currency": "NGN",
            "reference": reference,
            "callback_url": url_for(
                "verify_payment",
                _external=True
            )
        },

        timeout=30
    )

    data = response.json()

    if response.ok and data.get("status"):
        return redirect(
            data["data"]["authorization_url"]
        )

    return "Unable to initialize payment.", 502


# Verify payment
@app.route("/verify")
def verify_payment():

    reference = request.args.get("reference")

    if not reference or not PAYSTACK_SECRET_KEY:
        return "Invalid payment reference.", 400

    conn = get_db()

    student = conn.execute(
        "SELECT * FROM students WHERE payment_reference=?",
        (reference,)
    ).fetchone()

    if not student:
        conn.close()
        return "Application not found.", 404

    if student["payment_status"] == "Paid":
        conn.close()
        return "Payment already confirmed."

    response = requests.get(
        f"https://api.paystack.co/transaction/verify/{reference}",

        headers={
            "Authorization": "Bearer " + PAYSTACK_SECRET_KEY
        },

        timeout=30
    )

    data = response.json()

    if (
        response.ok
        and data.get("status")
        and data["data"]["status"] == "success"
        and data["data"]["reference"] == reference
        and data["data"]["amount"] == APPLICATION_FEE * 100
        and data["data"]["currency"] == "NGN"
        and data["data"]["customer"]["email"].lower()
        == student["email"].lower()
    ):

        conn.execute("""
            UPDATE students
            SET payment_status='Paid'
            WHERE payment_reference=?
        """, (reference,))

        conn.commit()
        conn.close()

        return redirect(url_for("receipt", reference=reference))

    conn.close()

    return "Payment not successful. Please contact the admission office."
# Payment receipt page
@app.route("/receipt/<reference>")
def receipt(reference):

    conn = get_db()

    student = conn.execute(
        "SELECT * FROM students WHERE payment_reference=?",
        (reference,)
    ).fetchone()

    conn.close()

    if not student:
        return "Application not found.", 404

    if student["payment_status"] != "Paid":
        return "Payment has not been confirmed.", 403

    return render_template(
        "receipt.html",
        student=student,
        amount=APPLICATION_FEE
    )

# Student registration
@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":
        fullname = request.form["fullname"].strip()
        email = request.form["email"].strip().lower()
        password = request.form["password"]

        if len(password) < 8:
            return "Password must be at least 8 characters.", 400

        conn = get_db()

        try:
            conn.execute("""
                INSERT INTO student_accounts
                (fullname, email, password)
                VALUES (?, ?, ?)
            """, (
                fullname,
                email,
                generate_password_hash(password)
            ))

            conn.commit()

        except sqlite3.IntegrityError:
            conn.close()
            return "This email already has an account.", 400

        conn.close()

        return redirect(url_for("login"))

    return render_template("register.html")


# Student login
@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]

        conn = get_db()

        student = conn.execute("""
            SELECT * FROM student_accounts
            WHERE email = ?
        """, (email,)).fetchone()

        conn.close()

        if student and check_password_hash(
            student["password"], password
        ):
            session.clear()
            session["student_email"] = student["email"]
            session["student_name"] = student["fullname"]

            return redirect(url_for("dashboard"))

        return "Invalid email or password.", 401

    return render_template("login.html")


# Student dashboard
@app.route("/dashboard")
def dashboard():

    if "student_email" not in session:
        return redirect(url_for("login"))

    conn = get_db()

    application = conn.execute("""
        SELECT * FROM students
        WHERE email = ?
        ORDER BY id DESC
        LIMIT 1
    """, (session["student_email"],)).fetchone()

    conn.close()

    return render_template(
        "dashboard.html",
        application=application,
        student_name=session["student_name"]
    )


# Student logout
@app.route("/logout")
def logout():

    session.clear()

    return redirect(url_for("home"))

# =========================
# ADMIN LOGIN
# =========================

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():

    if request.method == "POST":

        password = request.form.get("password", "")

        if ADMIN_PASSWORD and password == ADMIN_PASSWORD:
            session.clear()
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))

        return render_template(
            "admin_login.html",
            error="Incorrect admin password."
        ), 401

    return render_template("admin_login.html")


# =========================
# ADMIN DASHBOARD
# =========================

@app.route("/admin/dashboard")
def admin_dashboard():

    if not session.get("is_admin"):
        return redirect(url_for("admin_login"))

    search = request.args.get("search", "").strip()

    conn = get_db()

    if search:
        applications = conn.execute("""
            SELECT * FROM students
            WHERE fullname LIKE ?
               OR email LIKE ?
               OR application_number LIKE ?
            ORDER BY id DESC
        """, (
            f"%{search}%",
            f"%{search}%",
            f"%{search}%"
        )).fetchall()
    else:
        applications = conn.execute("""
            SELECT * FROM students
            ORDER BY id DESC
        """).fetchall()

    total = conn.execute(
        "SELECT COUNT(*) FROM students"
    ).fetchone()[0]

    paid = conn.execute("""
        SELECT COUNT(*) FROM students
        WHERE payment_status = 'Paid'
    """).fetchone()[0]

    admitted = conn.execute("""
        SELECT COUNT(*) FROM students
        WHERE admission_status = 'Admitted'
    """).fetchone()[0]

    conn.close()

    return render_template(
        "admin_dashboard.html",
        applications=applications,
        total=total,
        paid=paid,
        admitted=admitted,
        search=search
    )


# =========================
# UPDATE ADMISSION DECISION
# =========================

@app.route("/admin/update-status/<int:student_id>", methods=["POST"])
def update_admission_status(student_id):

    if not session.get("is_admin"):
        return redirect(url_for("admin_login"))

    status = request.form.get("status")

    allowed_statuses = [
        "Pending",
        "Admitted",
        "Rejected"
    ]

    if status not in allowed_statuses:
        return "Invalid admission status.", 400

    conn = get_db()

    conn.execute("""
        UPDATE students
        SET admission_status = ?
        WHERE id = ?
    """, (status, student_id))

    conn.commit()
    conn.close()

    return redirect(url_for("admin_dashboard"))


# =========================
# ADMIN LOGOUT
# =========================

@app.route("/admin/logout")
def admin_logout():

    session.pop("is_admin", None)

    return redirect(url_for("admin_login"))


create_database()

if __name__ == "__main__":
    create_database()
    app.run(debug=False)