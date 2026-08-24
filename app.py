from flask import Flask, render_template, request,session,redirect,url_for
from werkzeug.security import generate_password_hash,check_password_hash
import mysql.connector
import os
from dotenv import load_dotenv

app = Flask(__name__)

load_dotenv()

app.secret_key = "progressiq-secret-key"

db = mysql.connector.connect(
    host="localhost",
    user="root",
    password=os.getenv("DB_PASSWORD"),
    database="progressiq"
)
print("MySQL connected:", db.is_connected())
@app.route("/")
def home():
    return render_template("Home.html")


@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form["email"]
        password = request.form["password"]

        cursor = db.cursor()

        query = "SELECT * FROM users WHERE email = %s"

        cursor.execute(query, (email,))

        user = cursor.fetchone()

        cursor.close()

        if user and check_password_hash(user[3], password):
            print("Login successful!")
            session["user_id"] = user[0]
        else:
            print("Invalid email or password!")

    return render_template("Login.html")

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        username = request.form["username"]
        email = request.form["email"]
        password = request.form["password"]

        hashed_password = generate_password_hash(password)

        cursor = db.cursor()

        query = """
            INSERT INTO users (username, email, password, created_at)
            VALUES (%s, %s, %s, CURDATE())
        """

        cursor.execute(query, (username, email, hashed_password))
        db.commit()

        cursor.close()

        print("User registered successfully!")

    return render_template("Register.html")

@app.route("/dashboard")
def dashboard():

    if "user_id" not in session:
        return "Please login first."

    user_id = session["user_id"]

    cursor = db.cursor()

    query = "SELECT username, email FROM users WHERE id = %s"

    cursor.execute(query, (user_id,))

    user = cursor.fetchone()

    cursor.close()

    return render_template("dashboard.html", user=user)

@app.route("/logout")
def logout():

    session.clear()

    return "You have been logged out."

@app.route("/workouts")
def workouts():

    if "user_id" not in session:
        return "Please login first."

    return render_template("workouts.html")

@app.route("/add-workout", methods=["GET", "POST"])
def add_workout():

    if "user_id" not in session:
        return "Please login first."

    if request.method == "POST":

        workout_name = request.form["workout_name"]
        exercise = request.form["exercise"]
        sets = request.form["sets"]
        reps = request.form["reps"]

        user_id = session["user_id"]

        cursor = db.cursor()

        query = """
            INSERT INTO workouts
            (user_id, workout_name, exercise, sets, reps)
            VALUES (%s, %s, %s, %s, %s)
        """

        cursor.execute(
            query,
            (user_id, workout_name, exercise, sets, reps)
        )

        db.commit()

        cursor.close()

        print("Workout saved successfully!")

        return redirect(url_for("workout_history"))
    
    return render_template("add_workout.html")

@app.route("/workout-history")
def workout_history():

    if "user_id" not in session:
        return "Please login first."

    user_id = session["user_id"]

    cursor = db.cursor()

    query = """
        SELECT id,workout_name, exercise, sets, reps, created_at
        FROM workouts
        WHERE user_id = %s
        ORDER BY created_at DESC
    """

    cursor.execute(query, (user_id,))

    workouts = cursor.fetchall()

    cursor.close()

    return render_template("workout_history.html", workouts=workouts)

@app.route("/edit-workout/<int:workout_id>", methods=["GET", "POST"])
def edit_workout(workout_id):

    if "user_id" not in session:
        return "Please login first."

    user_id = session["user_id"]

    cursor = db.cursor()

    query = """
        SELECT id, workout_name, exercise, sets, reps, created_at
        FROM workouts
        WHERE id = %s AND user_id = %s
    """

    cursor.execute(query, (workout_id, user_id))

    workout = cursor.fetchone()

    cursor.close()

    if not workout:
        return "Workout not found."

    if request.method == "POST":

        workout_name = request.form["workout_name"]
        exercise = request.form["exercise"]
        sets = request.form["sets"]
        reps = request.form["reps"]

        cursor = db.cursor()

        query = """
            UPDATE workouts
            SET workout_name = %s,
                exercise = %s,
                sets = %s,
                reps = %s
            WHERE id = %s AND user_id = %s
        """

        cursor.execute(
            query,
            (workout_name, exercise, sets, reps, workout_id, user_id)
        )

        db.commit()

        cursor.close()

        print("Workout updated successfully!")

        return redirect(url_for("workout_history"))

    return render_template("edit_workout.html", workout=workout)

@app.route("/delete-workout/<int:workout_id>")
def delete_workout(workout_id):

    if "user_id" not in session:
        return "Please login first."

    user_id = session["user_id"]

    cursor = db.cursor()

    query = """
        DELETE FROM workouts
        WHERE id = %s AND user_id = %s
    """

    cursor.execute(query, (workout_id, user_id))

    db.commit()

    cursor.close()

    print("Workout deleted successfully!")

    return redirect(url_for("workout_history"))


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
        debug=True
    )
