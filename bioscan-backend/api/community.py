from fastapi import APIRouter
from pymongo.errors import PyMongoError
from api.database import get_users_collection, get_scans_collection, reset_db_connection
from datetime import datetime

router = APIRouter()

def time_ago(dt):
    if not dt:
        return "Unknown"
    now = datetime.utcnow()
    diff = now - dt
    if diff.days > 0:
        return f"{diff.days} days ago"
    hours = diff.seconds // 3600
    if hours > 0:
        return f"{hours} hours ago"
    minutes = diff.seconds // 60
    if minutes > 0:
        return f"{minutes} min ago"
    return "Just now"

@router.get("/stats")
async def get_stats():
    users_col = get_users_collection()
    scans_col = get_scans_collection()
    if users_col is None or scans_col is None:
        return {
            "active_members": 0,
            "total_scans": 0,
            "disease_classes": 38,
            "system_uptime": "24/7"
        }

    try:
        total_users = users_col.count_documents({})
        total_scans = scans_col.count_documents({})
    except PyMongoError:
        reset_db_connection()
        return {
            "active_members": 0,
            "total_scans": 0,
            "disease_classes": 38,
            "system_uptime": "24/7"
        }

    return {
        "active_members": total_users,
        "total_scans": total_scans,
        "disease_classes": 38,
        "system_uptime": "24/7"
    }

@router.get("/recent-scans")
async def get_recent_scans():
    users_col = get_users_collection()
    scans_col = get_scans_collection()
    if scans_col is None:
        return {"scans": []}

    try:
        recent = list(scans_col.find({}, {"_id": 0}).sort("created_at", -1).limit(10))
    except PyMongoError:
        reset_db_connection()
        return {"scans": []}

    formatted_scans = []
    for scan in recent:
        email = scan.get("user_email")
        user = users_col.find_one({"email": email}) if email and users_col is not None else None

        name = user.get("name", "Unknown User") if user else "Unknown User"
        time_str = time_ago(scan.get("created_at"))

        formatted_scans.append({
            "user": name,
            "crop": scan.get("crop_name", "Unknown"),
            "disease": scan.get("disease_name", "Unknown"),
            "confidence": scan.get("confidence", 0),
            "time": time_str
        })

    return {"scans": formatted_scans}

@router.get("/top-contributors")
async def get_top_contributors():
    users_col = get_users_collection()
    scans_col = get_scans_collection()
    if scans_col is None:
        return {"contributors": []}

    pipeline = [
        {"$group": {"_id": "$user_email", "scan_count": {"$sum": 1}}},
        {"$sort": {"scan_count": -1}},
        {"$limit": 5}
    ]

    try:
        top = list(scans_col.aggregate(pipeline))
    except PyMongoError:
        reset_db_connection()
        return {"contributors": []}

    formatted = []
    for t in top:
        email = t["_id"]
        count = t["scan_count"]
        user = users_col.find_one({"email": email}) if email and users_col is not None else None

        name = user.get("name", "Unknown User") if user else "Unknown User"
        role = user.get("occupation", "Plant Enthusiast") if user else "Plant Enthusiast"

        if not role:
            role = "Plant Enthusiast"

        formatted.append({
            "name": name,
            "scans": count,
            "role": role
        })

    return {"contributors": formatted}
