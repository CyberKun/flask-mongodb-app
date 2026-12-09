from flask import Flask, request, jsonify  # Import necessary modules from Flask
from pymongo import MongoClient             # Import MongoClient to interact with MongoDB
from urllib.parse import quote_plus         # Escape special characters in credentials
from datetime import datetime               # Import datetime to get the current time
import os                                   # Import os to access environment variables

# Initialize the Flask application
app = Flask(__name__)


def build_mongo_uri():
    """Build the MongoDB connection string.

    Priority:
      1. MONGODB_URI, if set, is used as-is (handy for local development).
      2. Otherwise the URI is assembled from individual variables. In Kubernetes,
         MONGO_USERNAME / MONGO_PASSWORD come from a Secret and MONGO_HOST is the
         DNS name of the MongoDB Service.
    """
    uri = os.environ.get("MONGODB_URI")
    if uri:
        return uri

    host = os.environ.get("MONGO_HOST", "localhost")
    port = os.environ.get("MONGO_PORT", "27017")
    username = os.environ.get("MONGO_USERNAME")
    password = os.environ.get("MONGO_PASSWORD")
    auth_source = os.environ.get("MONGO_AUTH_SOURCE", "admin")

    if username and password:
        # quote_plus prevents characters such as '@' or ':' in the password
        # from breaking the URI.
        return (
            f"mongodb://{quote_plus(username)}:{quote_plus(password)}"
            f"@{host}:{port}/?authSource={auth_source}"
        )
    return f"mongodb://{host}:{port}/"


# Set up the MongoDB client (authenticated when credentials are provided)
client = MongoClient(build_mongo_uri(), serverSelectionTimeoutMS=5000)

# Connect to the database named 'flask_db'
db = client[os.environ.get("MONGO_DB", "flask_db")]

# Connect to the collection named 'data' within the database
collection = db.data


# Define the route for the root URL
@app.route('/')
def index():
    # Return a welcome message with the current time
    return f"Welcome to the Flask app! The current time is: {datetime.now()}"


# Define the route for the '/data' endpoint
# This endpoint supports both GET and POST methods
@app.route('/data', methods=['GET', 'POST'])
def data():
    if request.method == 'POST':
        # Get the JSON body; silent=True returns None instead of raising on bad JSON
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Request body must be a JSON object"}), 400
        # Insert the data into the 'data' collection in MongoDB
        collection.insert_one(data)
        # Return a success message with status code 201 (Created)
        return jsonify({"status": "Data inserted"}), 201
    elif request.method == 'GET':
        # Retrieve all documents from the 'data' collection, excluding '_id'
        data = list(collection.find({}, {"_id": 0}))
        # Return the data as a JSON response with status code 200 (OK)
        return jsonify(data), 200


# Run the Flask development server when executed directly.
# In the container, Gunicorn serves the app instead (see Dockerfile).
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
