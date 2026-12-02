import os
import threading
from pathlib import Path
from dotenv import load_dotenv
from pymongo import MongoClient

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_ENV_PATH = _BACKEND_DIR / ".env"
load_dotenv(_ENV_PATH)

db_client = None
db = None
users_collection = None
scans_collection = None
_db_lock = threading.Lock()
_index_ensured = False


def reset_db_connection():
    """Clear cached MongoDB handles so the next request can reconnect."""
    global db_client, db, users_collection, scans_collection, _index_ensured
    with _db_lock:
        if db_client is not None:
            try:
                db_client.close()
            except Exception:
                pass
        db_client = None
        db = None
        users_collection = None
        scans_collection = None
        _index_ensured = False


def connect_db(force: bool = False):
    """Initialize or lazily reconnect to MongoDB Atlas."""
    global db_client, db, users_collection, scans_collection, _index_ensured

    if not force and users_collection is not None and scans_collection is not None and _index_ensured:
        return users_collection, scans_collection

    with _db_lock:
        if not force and users_collection is not None and scans_collection is not None and _index_ensured:
            return users_collection, scans_collection

        load_dotenv(_ENV_PATH, override=False)
        mongo_uri = os.environ.get("MONGO_URI")
        if not mongo_uri:
            print("WARNING: MONGO_URI is not set in the environment variables. Authentication will fail.")
            return None, None

        try:
            client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
            client.admin.command("ping")
            database = client["bioscan_db"]
            users_col = database["users"]
            scans_col = database["scans"]
            users_col.create_index("email", unique=True)

            db_client = client
            db = database
            users_collection = users_col
            scans_collection = scans_col
            _index_ensured = True
            print("Connected to MongoDB Atlas!")
            return users_collection, scans_collection
        except Exception as e:
            print(f"Failed to connect to MongoDB: {e}")
            db_client = None
            db = None
            users_collection = None
            scans_collection = None
            _index_ensured = False
            return None, None


def get_users_collection():
    """Return the users collection, attempting reconnection if not yet connected."""
    users_col, _ = connect_db()
    return users_col


def get_scans_collection():
    """Return the scans collection, attempting reconnection if not yet connected."""
    _, scans_col = connect_db()
    return scans_col


# Attempt initial connection on module import
connect_db()
