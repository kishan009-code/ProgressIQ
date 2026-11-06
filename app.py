
from flask import (
    Flask,
    render_template,
    request,
    session,
    redirect,
    url_for,
    flash
)

from flask_wtf.csrf import CSRFProtect
from mysql.connector import IntegrityError
from mysql.connector.pooling import MySQLConnectionPool
from werkzeug.security import generate_password_hash, check_password_hash

from contextlib import contextmanager
from functools import wraps

from dotenv import load_dotenv
import mysql.connector
import os
import re


# --------------------------------------------------
# 1. APPLICATION CONFIGURATION
# --------------------------------------------------

load_dotenv()

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv("FLASK_SECRET_KEY")

if not app.config["SECRET_KEY"]:
    raise RuntimeError("FLASK_SECRET_KEY is missing from .env")

if not os.getenv("DB_PASSWORD"):
    raise RuntimeError("DB_PASSWORD is missing from .env")


# Enable CSRF protection
csrf = CSRFProtect(app)


# --------------------------------------------------
# 2. DATABASE CONNECTION POOL
# --------------------------------------------------

connection_pool = MySQLConnectionPool(
    pool_name="progressiq_pool",
    pool_size=5,
    host="localhost",
    user="root",
    password=os.getenv("DB_PASSWORD"),
    database="progressiq"
)

print("MySQL connection pool created successfully!")


def get_db_connection():
    return connection_pool.get_connection()


@contextmanager
def database_cursor(commit=False):

    db = None
    cursor = None

    try:
        db = get_db_connection()
        cursor = db.cursor()

        yield cursor

        if commit:
            db.commit()

    except Exception:

        if db and db.is_connected():
            db.rollback()

        raise

    finally:

        if cursor:
            cursor.close()

        if db and db.is_connected():
            db.close()


# --------------------------------------------------
# 3. AUTHENTICATION DECORATOR
# --------------------------------------------------

def login_required(route_function):

    @wraps(route_function)
    def wrapper(*args, **kwargs):

        if "user_id" not in session:
            flash("Please log in to continue.", "error")
            return redirect(url_for("login"))

        return route_function(*args, **kwargs)

    return wrapper


# --------------------------------------------------
# 4. VALIDATION HELPERS
# --------------------------------------------------

def validate_workout_form():

    workout_name = request.form.get("workout_name", "").strip()
    exercise = request.form.get("exercise", "").strip()
    sets = request.form.get("sets", "").strip()
    reps = request.form.get("reps", "").strip()

    if not workout_name or not exercise or not sets or not reps:
        return None, "All workout fields are required."

    if len(workout_name) > 100 or len(exercise) > 100:
        return None, "Workout name and exercise must be within 100 characters."

    try:
        sets = int(sets)
        reps = int(reps)

    except ValueError:
        return None, "Sets and reps must be valid whole numbers."

    if sets < 1 or reps < 1:
        return None, "Sets and reps must be greater than zero."

    return (workout_name, exercise, sets, reps), None


# --------------------------------------------------
# 5. HOME PAGE
# --------------------------------------------------

@app.route("/")
def home():

    return render_template("Home.html")


# --------------------------------------------------
# 6. REGISTRATION
# --------------------------------------------------

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not username or not email or not password:
            flash("All fields are required!", "error")
            return render_template("Register.html")

        if len(username) > 50:
            flash("Username must be within 50 characters.", "error")
            return render_template("Register.html")

        if len(email) > 100 or not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+", email
        ):
            flash("Please enter a valid email address.", "error")
            return render_template("Register.html")

        if len(password) < 8:
            flash("Password must contain at least 8 characters!", "error")
            return render_template("Register.html")

        hashed_password = generate_password_hash(password)

        try:

            query = """
                INSERT INTO users (username, email, password)
                VALUES (%s, %s, %s)
            """

            with database_cursor(commit=True) as cursor:
                cursor.execute(
                    query,
                    (username, email, hashed_password)
                )

            flash("Registration successful! Please log in.", "success")
            return redirect(url_for("login"))

        except IntegrityError as error:

            if error.errno == 1062:
                flash("This email is already registered!", "error")
            else:
                app.logger.exception("Registration integrity error.")
                flash("Unable to register. Please try again.", "error")

        except mysql.connector.Error:
            app.logger.exception("Registration database error.")
            flash("Database error. Please try again.", "error")

    return render_template("Register.html")


# --------------------------------------------------
# 7. LOGIN
# --------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not email or not password:
            flash("Email and password are required.", "error")
            return render_template("Login.html")

        query = """
            SELECT id, username, email, password
            FROM users
            WHERE email = %s
        """

        try:

            with database_cursor() as cursor:

                cursor.execute(query, (email,))
                user = cursor.fetchone()

            if user and check_password_hash(user[3], password):

                # Start a fresh session after successful login
                session.clear()
                session["user_id"] = user[0]

                flash("Login successful!", "success")
                return redirect(url_for("dashboard"))

            flash("Invalid email or password!", "error")

        except mysql.connector.Error:
            app.logger.exception("Login database error.")
            flash("Database error. Please try again.", "error")

    return render_template("Login.html")


# --------------------------------------------------
# 8. DASHBOARD
# --------------------------------------------------

@app.route("/dashboard")
@login_required
def dashboard():

    user_id = session["user_id"]

    query = """
        SELECT username, email
        FROM users
        WHERE id = %s
    """

    try:

        with database_cursor() as cursor:

            cursor.execute(query, (user_id,))
            user = cursor.fetchone()

        if not user:

            session.clear()
            flash("User account not found. Please log in again.", "error")
            return redirect(url_for("login"))

        return render_template("dashboard.html", user=user)

    except mysql.connector.Error:
        app.logger.exception("Dashboard database error.")
        flash("Unable to load dashboard. Please try again.", "error")
        return redirect(url_for("dashboard"))


# --------------------------------------------------
# 9. LOGOUT
# --------------------------------------------------

@app.route("/logout", methods=["POST"])
@login_required
def logout():

    session.clear()

    flash("You have been logged out successfully.", "success")

    return redirect(url_for("login"))


# --------------------------------------------------
# 10. WORKOUTS PAGE
# --------------------------------------------------

@app.route("/workouts")
@login_required
def workouts():

    return render_template("workouts.html")


# --------------------------------------------------
# 11. ADD WORKOUT
# --------------------------------------------------

@app.route("/add-workout", methods=["GET", "POST"])
@login_required
def add_workout():

    if request.method == "POST":

        workout_data, error = validate_workout_form()

        if error:
            flash(error, "error")
            return render_template("add_workout.html")

        workout_name, exercise, sets, reps = workout_data
        user_id = session["user_id"]

        query = """
            INSERT INTO workouts
            (user_id, workout_name, exercise, sets, reps)
            VALUES (%s, %s, %s, %s, %s)
        """

        try:

            with database_cursor(commit=True) as cursor:

                cursor.execute(
                    query,
                    (user_id, workout_name, exercise, sets, reps)
                )

            flash("Workout added successfully!", "success")

            return redirect(url_for("workout_history"))

        except mysql.connector.Error:
            app.logger.exception("Add workout database error.")
            flash("Unable to save workout. Please try again.", "error")

    return render_template("add_workout.html")


# --------------------------------------------------
# 12. WORKOUT HISTORY
# --------------------------------------------------

@app.route("/workout-history")
@login_required
def workout_history():

    user_id = session["user_id"]

    query = """
        SELECT id, workout_name, exercise, sets, reps, created_at
        FROM workouts
        WHERE user_id = %s
        ORDER BY created_at DESC
    """

    try:

        with database_cursor() as cursor:

            cursor.execute(query, (user_id,))
            workouts = cursor.fetchall()

        return render_template(
            "workout_history.html",
            workouts=workouts
        )

    except mysql.connector.Error:
        app.logger.exception("Workout history database error.")
        flash("Unable to load workout history.", "error")
        return redirect(url_for("workouts"))


# --------------------------------------------------
# 13. EDIT WORKOUT
# --------------------------------------------------

@app.route("/edit-workout/<int:workout_id>", methods=["GET", "POST"])
@login_required
def edit_workout(workout_id):

    user_id = session["user_id"]

    select_query = """
        SELECT id, workout_name, exercise, sets, reps, created_at
        FROM workouts
        WHERE id = %s AND user_id = %s
    """

    try:

        with database_cursor() as cursor:

            cursor.execute(select_query, (workout_id, user_id))
            workout = cursor.fetchone()

        if not workout:
            flash("Workout not found.", "error")
            return redirect(url_for("workout_history"))

        if request.method == "POST":

            workout_data, error = validate_workout_form()

            if error:
                flash(error, "error")
                return render_template(
                    "edit_workout.html",
                    workout=workout
                )

            workout_name, exercise, sets, reps = workout_data

            update_query = """
                UPDATE workouts
                SET workout_name = %s,
                    exercise = %s,
                    sets = %s,
                    reps = %s
                WHERE id = %s AND user_id = %s
            """

            with database_cursor(commit=True) as cursor:

                cursor.execute(
                    update_query,
                    (
                        workout_name,
                        exercise,
                        sets,
                        reps,
                        workout_id,
                        user_id
                    )
                )

            flash("Workout updated successfully!", "success")

            return redirect(url_for("workout_history"))

        return render_template(
            "edit_workout.html",
            workout=workout
        )

    except mysql.connector.Error:
        app.logger.exception("Edit workout database error.")
        flash("Unable to edit workout. Please try again.", "error")
        return redirect(url_for("workout_history"))


# --------------------------------------------------
# 14. DELETE WORKOUT
# --------------------------------------------------

@app.route("/delete-workout/<int:workout_id>", methods=["POST"])
@login_required
def delete_workout(workout_id):

    user_id = session["user_id"]

    query = """
        DELETE FROM workouts
        WHERE id = %s AND user_id = %s
    """

    try:

        with database_cursor(commit=True) as cursor:

            cursor.execute(query, (workout_id, user_id))
            deleted = cursor.rowcount

        if deleted:
            flash("Workout deleted successfully!", "success")
        else:
            flash("Workout not found.", "error")

        return redirect(url_for("workout_history"))

    except mysql.connector.Error:
        app.logger.exception("Delete workout database error.")
        flash("Unable to delete workout. Please try again.", "error")
        return redirect(url_for("workout_history"))


# --------------------------------------------------
# 15. RUN APPLICATION
# --------------------------------------------------

if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )
