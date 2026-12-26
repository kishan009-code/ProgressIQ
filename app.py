from contextlib import contextmanager
from functools import wraps
import math
import os
import re

import mysql.connector
from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_wtf.csrf import CSRFError, CSRFProtect
from mysql.connector import IntegrityError
from mysql.connector.pooling import MySQLConnectionPool
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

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

# Session-cookie security settings.
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# HTTPS-only cookies should be enabled in production.
app.config["SESSION_COOKIE_SECURE"] = (
    os.getenv("FLASK_ENV", "development").lower() == "production"
)

# Keep the CSRF token valid for as long as the session, so a page left open
# for more than an hour can still be submitted.
app.config["WTF_CSRF_TIME_LIMIT"] = None

# Enable CSRF protection for all supported form submissions.
csrf = CSRFProtect(app)

# Slows down password guessing. Counts are kept in this process's memory, so
# they reset when the app restarts.
limiter = Limiter(get_remote_address, app=app, storage_uri="memory://")


# --------------------------------------------------
# 2. DATABASE CONNECTION POOL
# --------------------------------------------------

connection_pool = MySQLConnectionPool(
    pool_name="progressiq_pool",
    pool_size=5,
    host=os.getenv("DB_HOST", "localhost"),
    user=os.getenv("DB_USER", "root"),
    password=os.getenv("DB_PASSWORD"),
    database=os.getenv("DB_NAME", "progressiq"),
    # "Today" (CURDATE) and saved timestamps follow India time, even when the
    # database server itself runs on UTC.
    time_zone=os.getenv("DB_TIME_ZONE", "+05:30"),
)


def get_db_connection():
    """Get a connection from the MySQL connection pool."""
    return connection_pool.get_connection()


@contextmanager
def database_cursor(commit=False):
    """
    Provide a cursor and reliably clean up the cursor/connection.

    Set commit=True for INSERT, UPDATE, or DELETE operations.
    If an exception occurs, roll back the transaction and re-raise it.
    """
    db = None
    cursor = None

    try:
        db = get_db_connection()
        cursor = db.cursor()

        yield cursor

        if commit:
            db.commit()

    except Exception:
        if db is not None:
            try:
                db.rollback()
            except mysql.connector.Error:
                app.logger.exception("Database rollback failed.")
        raise

    finally:
        if cursor is not None:
            try:
                cursor.close()
            except mysql.connector.Error:
                app.logger.exception("Database cursor close failed.")

        if db is not None:
            try:
                # For pooled connections, close() returns the connection
                # to the pool rather than closing the underlying socket.
                db.close()
            except mysql.connector.Error:
                app.logger.exception("Database connection release failed.")


# --------------------------------------------------
# 3. AUTHENTICATION DECORATOR
# --------------------------------------------------


def is_api_request():
    """True for the JSON endpoints used by nutrition.js."""
    return request.path.startswith("/nutrition/")


def login_required(route_function):
    @wraps(route_function)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            # JavaScript requests need JSON, not a redirect to the login page.
            if is_api_request():
                return jsonify({"error": "Your session ended. Please log in again."}), 401

            flash("Please log in to continue.", "error")
            return redirect(url_for("login"))

        return route_function(*args, **kwargs)

    return wrapper


# --------------------------------------------------
# 4. VALIDATION HELPERS
# --------------------------------------------------

EMAIL_PATTERN = r"[^@\s]+@[^@\s]+\.[^@\s]+"

# Database quantity columns are DECIMAL(8,2), so anything below 0.01
# would be stored as zero.
MIN_QUANTITY = 0.01
MAX_SETS = 100
MAX_REPS = 1000


def validate_workout_form():
    """Validate workout form data and return (data, error)."""
    workout_name = request.form.get("workout_name", "").strip()
    exercise = request.form.get("exercise", "").strip()
    sets_input = request.form.get("sets", "").strip()
    reps_input = request.form.get("reps", "").strip()

    if not workout_name or not exercise or not sets_input or not reps_input:
        return None, "All workout fields are required."

    if len(workout_name) > 100 or len(exercise) > 100:
        return None, "Workout name and exercise must be within 100 characters."

    try:
        sets = int(sets_input)
        reps = int(reps_input)
    except ValueError:
        return None, "Sets and reps must be valid whole numbers."

    if sets < 1 or reps < 1:
        return None, "Sets and reps must be greater than zero."

    if sets > MAX_SETS or reps > MAX_REPS:
        return None, f"Use at most {MAX_SETS} sets and {MAX_REPS} reps."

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
    # Do not show the registration page to an already logged-in user.
    if "user_id" in session:
        return redirect(url_for("dashboard"))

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

        if len(email) > 100 or not re.fullmatch(EMAIL_PATTERN, email):
            flash("Please enter a valid email address.", "error")
            return render_template("Register.html")

        if len(password) < 8:
            flash("Password must contain at least 8 characters!", "error")
            return render_template("Register.html")

        hashed_password = generate_password_hash(password)

        query = """
            INSERT INTO users (username, email, password)
            VALUES (%s, %s, %s)
        """

        try:
            with database_cursor(commit=True) as cursor:
                cursor.execute(query, (username, email, hashed_password))

            flash("Registration successful! Please log in.", "success")
            return redirect(url_for("login"))

        except IntegrityError as error:
            # MySQL error 1062 means a unique-key/duplicate entry conflict.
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
@limiter.limit(
    "5 per minute; 20 per hour",
    methods=["POST"],
    # Only failed attempts count. A successful login redirects (302).
    deduct_when=lambda response: response.status_code != 302,
)
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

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
                # Start a fresh session after successful authentication.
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

        # Do not redirect to dashboard itself: that would repeat the
        # failing database request and create a redirect loop.
        return redirect(url_for("workouts"))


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
                    (user_id, workout_name, exercise, sets, reps),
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

        return render_template("workout_history.html", workouts=workouts)

    except mysql.connector.Error:
        app.logger.exception("Workout history database error.")
        flash("Unable to load workout history. Please try again.", "error")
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
                return render_template("edit_workout.html", workout=workout)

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
                        user_id,
                    ),
                )

            flash("Workout updated successfully!", "success")
            return redirect(url_for("workout_history"))

        return render_template("edit_workout.html", workout=workout)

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


@app.route("/nutrition/search")
@login_required
def search_foods():
    user_id = session["user_id"]
    search_term = request.args.get("q", "").strip()
    ingredient_only = request.args.get("ingredient_only") == "1"

    if len(search_term) < 2:
        return jsonify([])

    query = """
        SELECT f.id, f.food_name, f.calories, f.protein,
               f.carbs, f.fats, f.serving_size, f.serving_unit
        FROM foods f
        LEFT JOIN custom_recipes cr ON f.id = cr.food_id
        WHERE (f.user_id IS NULL OR f.user_id = %s)
          AND f.food_name LIKE %s
          AND (%s = 0 OR cr.food_id IS NULL)
        ORDER BY (f.food_name LIKE %s) DESC, f.food_name
        LIMIT 10
    """

    # Treat % and _ typed by the user as ordinary characters.
    escaped_term = (
        search_term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    contains_pattern = f"%{escaped_term}%"
    starts_pattern = f"{escaped_term}%"

    try:
        with database_cursor() as cursor:
            cursor.execute(
                query, (user_id, contains_pattern, ingredient_only, starts_pattern)
            )
            foods = cursor.fetchall()

        return jsonify([
            {
                "id": food[0], "food_name": food[1],
                "calories": float(food[2]), "protein": float(food[3]),
                "carbs": float(food[4]), "fats": float(food[5]),
                "serving_size": float(food[6]), "serving_unit": food[7],
            }
            for food in foods
        ])
    except mysql.connector.Error:
        app.logger.exception("Food search database error.")
        return jsonify({"error": "Unable to search foods."}), 500


@app.route("/nutrition/log", methods=["POST"])
@login_required
def log_food():

    user_id = session["user_id"]

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request data."}), 400
    food_id = data.get("food_id")
    quantity = data.get("quantity")
    meal_type = data.get("meal_type")

    if food_id is None or quantity is None or meal_type is None:
        return jsonify({"error": "All fields are required."}), 400

    if isinstance(food_id, bool) or isinstance(quantity, bool):
        return jsonify({"error": "Invalid food ID or quantity."}), 400

    try:
        parsed_food_id = int(food_id)
        quantity = float(quantity)
    except (ValueError, TypeError, OverflowError):
        return jsonify({"error": "Invalid food ID or quantity."}), 400

    if str(parsed_food_id) != str(food_id).strip():
        return jsonify({"error": "Food ID must be a whole number."}), 400

    food_id = parsed_food_id
    if (
        food_id <= 0
        or not math.isfinite(quantity)
        or quantity < MIN_QUANTITY
        or quantity > 999999.99
    ):
        return jsonify({"error": "Food ID and quantity must be within valid limits."}), 400

    if meal_type not in ["Breakfast", "Lunch", "Dinner", "Snack"]:
        return jsonify({"error": "Invalid meal type."}), 400

    try:
        # Step 1: Verify food ownership/access
        food_query = """
            SELECT id
            FROM foods
            WHERE id = %s
            AND (user_id IS NULL OR user_id = %s)
        """

        with database_cursor() as cursor:
            cursor.execute(food_query, (food_id, user_id))
            food = cursor.fetchone()

        if food is None:
            return jsonify({"error": "Food not found or access denied."}), 404

        # Step 2: Insert food log
        insert_query = """
            INSERT INTO food_logs
            (user_id, food_id, quantity, meal_type)
            VALUES (%s, %s, %s, %s)
        """

        with database_cursor(commit=True) as cursor:
            cursor.execute(insert_query, (user_id, food_id, quantity, meal_type))

        return jsonify({"message": "Food added successfully!"}), 201

    except mysql.connector.Error:
        app.logger.exception("Food logging database error.")

        return jsonify({"error": "Unable to save food log."}), 500


@app.route("/nutrition/logs", methods=["GET"])
@login_required
def get_food_logs():

    user_id = session["user_id"]

    query = """
        SELECT
            fl.id,
            f.food_name,
            fl.quantity,
            fl.meal_type,
            fl.consumed_at,
            f.calories,
            f.protein,
            f.carbs,
            f.fats,
            f.serving_size,
            f.serving_unit
        FROM food_logs AS fl
        JOIN foods AS f ON fl.food_id = f.id
        WHERE fl.user_id = %s
        AND DATE(fl.consumed_at) = CURDATE()
        ORDER BY fl.consumed_at DESC
    """

    try:
        with database_cursor() as cursor:
            cursor.execute(query, (user_id,))
            logs = cursor.fetchall()

        results = [
            {
                "id": log[0],
                "food_name": log[1],
                "quantity": float(log[2]),
                "meal_type": log[3],
                "consumed_at": log[4].isoformat(),
                "calories": float(log[5]),
                "protein": float(log[6]),
                "carbs": float(log[7]),
                "fats": float(log[8]),
                "serving_size": float(log[9]),
                "serving_unit": log[10],
            }
            for log in logs
        ]

        return jsonify(results), 200

    except mysql.connector.Error:
        app.logger.exception("Food log retrieval error.")

        return jsonify({"error": "Unable to retrieve food logs."}), 500


@app.route("/nutrition/logs/<int:log_id>", methods=["DELETE"])
@login_required
def delete_food_log(log_id):

    user_id = session["user_id"]

    query = """
        DELETE FROM food_logs
        WHERE id = %s AND user_id = %s
    """

    try:
        with database_cursor(commit=True) as cursor:
            cursor.execute(query, (log_id, user_id))

            if cursor.rowcount == 0:
                return jsonify({"error": "Food log not found."}), 404

        return jsonify({"message": "Food log deleted successfully!"}), 200

    except mysql.connector.Error:
        app.logger.exception("Food log deletion error.")

        return jsonify({"error": "Unable to delete food log."}), 500


@app.route("/nutrition/logs/<int:log_id>", methods=["PUT"])
@login_required
def update_food_log(log_id):

    user_id = session["user_id"]

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request data."}), 400

    quantity = data.get("quantity")
    meal_type = data.get("meal_type")

    if quantity is None or meal_type is None:
        return jsonify({"error": "Quantity and meal type are required."}), 400

    if isinstance(quantity, bool):
        return jsonify({"error": "Invalid quantity."}), 400

    try:
        quantity = float(quantity)
    except (ValueError, TypeError, OverflowError):
        return jsonify({"error": "Invalid quantity."}), 400

    if not math.isfinite(quantity) or quantity < MIN_QUANTITY or quantity > 999999.99:
        return jsonify({"error": "Quantity must be at least 0.01 and within the allowed limit."}), 400

    if meal_type not in ["Breakfast", "Lunch", "Dinner", "Snack"]:
        return jsonify({"error": "Invalid meal type."}), 400

    query = """
        UPDATE food_logs
        SET quantity = %s, meal_type = %s
        WHERE id = %s AND user_id = %s
    """

    try:
        with database_cursor(commit=True) as cursor:
            cursor.execute(query, (quantity, meal_type, log_id, user_id))

            updated_rows = cursor.rowcount

        if updated_rows == 0:
            # Check whether the record exists but already has these values.
            check_query = """
                SELECT id
                FROM food_logs
                WHERE id = %s AND user_id = %s
            """

            with database_cursor() as cursor:
                cursor.execute(check_query, (log_id, user_id))
                existing_log = cursor.fetchone()

            if existing_log is None:
                return jsonify({"error": "Food log not found."}), 404

        return jsonify({"message": "Food log updated successfully!"}), 200

    except mysql.connector.Error:
        app.logger.exception("Food log update error.")

        return jsonify({"error": "Unable to update food log."}), 500


@app.route("/nutrition")
@login_required
def nutrition():
    return render_template("nutrition.html")


@app.route("/nutrition/custom-food", methods=["POST"])
@login_required
def create_custom_food():

    user_id = session["user_id"]

    # 1. Read and validate JSON data
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request data."}), 400

    # 2. Validate recipe name
    recipe_name = data.get("recipe_name")

    if not isinstance(recipe_name, str):
        return jsonify({"error": "Recipe name must be text."}), 400

    recipe_name = recipe_name.strip()

    if not recipe_name:
        return jsonify({"error": "Recipe name is required."}), 400

    if len(recipe_name) > 100:
        return jsonify({"error": "Recipe name cannot exceed 100 characters."}), 400

    # 3. Validate serving count
    servings = data.get("servings", 1)

    if isinstance(servings, bool):
        return jsonify({"error": "Invalid serving count."}), 400

    try:
        parsed_servings = int(servings)
    except (ValueError, TypeError, OverflowError):
        return jsonify({"error": "Invalid serving count."}), 400

    if str(parsed_servings) != str(servings).strip() or parsed_servings <= 0:
        return jsonify({"error": "Servings must be a positive integer."}), 400

    if parsed_servings > 100:
        return jsonify({"error": "Servings cannot exceed 100."}), 400

    servings = parsed_servings

    # 4. Validate ingredients list
    ingredients = data.get("ingredients")

    if not isinstance(ingredients, list) or not ingredients:
        return jsonify({"error": "At least one ingredient is required."}), 400

    if len(ingredients) > 30:
        return jsonify({"error": "A recipe cannot have more than 30 ingredients."}), 400

    validated_ingredients = []

    for ingredient in ingredients:

        if not isinstance(ingredient, dict):
            return jsonify({"error": "Invalid ingredient data."}), 400

        food_id = ingredient.get("food_id")
        quantity = ingredient.get("quantity")

        if food_id is None or quantity is None:
            return (
                jsonify({"error": "Each ingredient must have a food ID and quantity."}),
                400,
            )

        # Reject booleans because bool is a subclass of int in Python
        if isinstance(food_id, bool) or isinstance(quantity, bool):
            return jsonify({"error": "Invalid food ID or quantity."}), 400

        try:
            parsed_food_id = int(food_id)
            parsed_quantity = float(quantity)
        except (ValueError, TypeError, OverflowError):
            return jsonify({"error": "Invalid food ID or quantity."}), 400

        # Ensure food ID is an actual integer, not a decimal or malformed string
        if str(parsed_food_id) != str(food_id).strip():
            return jsonify({"error": "Invalid food ID."}), 400

        if (
            parsed_food_id <= 0
            or not math.isfinite(parsed_quantity)
            or parsed_quantity < MIN_QUANTITY
            or parsed_quantity > 100000
        ):
            return (
                jsonify(
                    {
                        "error": "Each quantity must be at least 0.01 and at most 100000."
                    }
                ),
                400,
            )

        validated_ingredients.append(
            {"food_id": parsed_food_id, "quantity": round(parsed_quantity, 2)}
        )

    # 5. Get unique ingredient food IDs
    food_ids = list({ingredient["food_id"] for ingredient in validated_ingredients})

    placeholders = ", ".join(["%s"] * len(food_ids))

    # 6. Retrieve accessible, non-recipe foods
    try:
        with database_cursor() as cursor:

            cursor.execute(
                f"""
                SELECT
                    f.id,
                    f.food_name,
                    f.calories,
                    f.protein,
                    f.carbs,
                    f.fats,
                    f.serving_size,
                    f.serving_unit
                FROM foods f
                LEFT JOIN custom_recipes cr
                    ON f.id = cr.food_id
                WHERE f.id IN ({placeholders})
                  AND (f.user_id IS NULL OR f.user_id = %s)
                  AND cr.food_id IS NULL
                """,
                tuple(food_ids) + (user_id,),
            )

            food_rows = cursor.fetchall()

        food_data = {}

        for row in food_rows:
            food_data[row[0]] = {
                "food_name": row[1],
                "calories": float(row[2]),
                "protein": float(row[3]),
                "carbs": float(row[4]),
                "fats": float(row[5]),
                "serving_size": float(row[6]),
                "serving_unit": row[7],
            }

        # Ensure every ingredient exists and belongs to the current user
        # or is a built-in food
        if len(food_data) != len(food_ids):
            return (
                jsonify(
                    {"error": "One or more ingredients are invalid or inaccessible."}
                ),
                400,
            )

        # 7. Validate serving sizes
        for food in food_data.values():
            if not math.isfinite(food["serving_size"]) or food["serving_size"] <= 0:
                return (
                    jsonify({"error": "An ingredient has an invalid serving size."}),
                    400,
                )

        # 8. Calculate total nutrition
        total_calories = 0
        total_protein = 0
        total_carbs = 0
        total_fats = 0

        for ingredient in validated_ingredients:

            food = food_data[ingredient["food_id"]]

            multiplier = ingredient["quantity"] / food["serving_size"]

            total_calories += food["calories"] * multiplier
            total_protein += food["protein"] * multiplier
            total_carbs += food["carbs"] * multiplier
            total_fats += food["fats"] * multiplier

        # 9. Calculate nutrition per serving
        calories_per_serving = total_calories / servings
        protein_per_serving = total_protein / servings
        carbs_per_serving = total_carbs / servings
        fats_per_serving = total_fats / servings

        # Ensure calculated values fit the foods table DECIMAL(8,2)
        calculated_values = [
            calories_per_serving,
            protein_per_serving,
            carbs_per_serving,
            fats_per_serving,
        ]

        if any(
            not math.isfinite(value) or value < 0 or value >= 1000000
            for value in calculated_values
        ):
            return (
                jsonify(
                    {
                        "error": "Calculated nutrition values are outside the allowed range."
                    }
                ),
                400,
            )

        # 10. Check for duplicate custom food or recipe names
        with database_cursor() as cursor:

            cursor.execute(
                """
                SELECT id
                FROM foods
                WHERE user_id = %s
                  AND LOWER(food_name) = LOWER(%s)
                """,
                (user_id, recipe_name),
            )

            existing_recipe = cursor.fetchone()

        if existing_recipe:
            return (
                jsonify({"error": "You already have a food or recipe with this name."}),
                409,
            )

        # 11. Save recipe and ingredients in one transaction
        with database_cursor(commit=True) as cursor:

            # Insert calculated recipe into foods table
            cursor.execute(
                """
                INSERT INTO foods (
                    user_id,
                    food_name,
                    calories,
                    protein,
                    carbs,
                    fats,
                    serving_size,
                    serving_unit
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    user_id,
                    recipe_name,
                    round(calories_per_serving, 2),
                    round(protein_per_serving, 2),
                    round(carbs_per_serving, 2),
                    round(fats_per_serving, 2),
                    1,
                    "serving",
                ),
            )

            recipe_food_id = cursor.lastrowid

            # Insert recipe metadata
            cursor.execute(
                """
                INSERT INTO custom_recipes (
                    food_id,
                    servings
                )
                VALUES (%s, %s)
                """,
                (recipe_food_id, servings),
            )

            # Insert individual recipe ingredients
            for ingredient in validated_ingredients:

                cursor.execute(
                    """
                    INSERT INTO custom_recipe_ingredients (
                        recipe_food_id,
                        ingredient_food_id,
                        quantity
                    )
                    VALUES (%s, %s, %s)
                    """,
                    (recipe_food_id, ingredient["food_id"], ingredient["quantity"]),
                )

    except mysql.connector.Error:
        app.logger.exception("Custom recipe creation failed.")
        return jsonify({"error": "Unable to create recipe. Please try again."}), 500

    # 12. Return success response
    return (
        jsonify(
            {
                "message": "Custom recipe created successfully.",
                "recipe_food_id": recipe_food_id,
                "recipe_name": recipe_name,
                "servings": servings,
                "nutrition_per_serving": {
                    "calories": round(calories_per_serving, 2),
                    "protein": round(protein_per_serving, 2),
                    "carbs": round(carbs_per_serving, 2),
                    "fats": round(fats_per_serving, 2),
                },
            }
        ),
        201,
    )


# --------------------------------------------------
# 15. ERROR HANDLING
# --------------------------------------------------


def error_response(message, status_code):
    """JSON for nutrition.js requests, an HTML page for everything else."""
    if is_api_request():
        return jsonify({"error": message}), status_code

    return (
        render_template("error.html", message=message, status_code=status_code),
        status_code,
    )


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    return error_response(
        "This page has expired. Reload it (or log in again) and retry.", 400
    )


@app.errorhandler(HTTPException)
def handle_http_error(error):
    messages = {
        404: "We could not find that page.",
        405: "That action is not allowed here.",
        429: "Too many attempts. Please wait a minute and try again.",
        500: "Something went wrong on our side. Please try again.",
    }
    return error_response(messages.get(error.code, error.description), error.code)


# --------------------------------------------------
# 16. RUN APPLICATION
# --------------------------------------------------

if __name__ == "__main__":
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() in {
        "1",
        "true",
        "yes",
    }

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=debug_mode,
    )