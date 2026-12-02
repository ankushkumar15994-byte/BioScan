import jwt
import requests
import os
from datetime import datetime, timedelta
from fastapi import APIRouter, HTTPException, status, Depends, Request, UploadFile, File
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, EmailStr
from typing import Optional
from passlib.context import CryptContext
from pymongo.errors import DuplicateKeyError, PyMongoError
from .database import get_users_collection, reset_db_connection

router = APIRouter()

# Password hashing
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# JWT Setup
SECRET_KEY = os.environ.get("JWT_SECRET", "super-secret-key-change-in-production")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 1 week

# Models
class UserCreate(BaseModel):
    name: str
    email: EmailStr
    password: str

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class Token(BaseModel):
    access_token: str
    token_type: str
    name: str

class GoogleLogin(BaseModel):
    access_token: str

class UserProfileUpdate(BaseModel):
    name: str
    occupation: Optional[str] = None

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/login")

def _require_users_collection():
    """Return the MongoDB users collection or raise an actionable HTTP error."""
    users_col = get_users_collection()
    if users_col is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable. Verify MONGO_URI in .env and ensure MongoDB Atlas is active.",
        )
    return users_col


def _handle_mongo_error(exc: PyMongoError):
    """Reset cached DB connection on transient/network errors and raise HTTP 503."""
    reset_db_connection()
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"Database connection error: {exc}",
    )


def get_current_user(token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str = payload.get("sub")
        if email is None:
            raise credentials_exception
    except jwt.PyJWTError:
        raise credentials_exception

    users_col = get_users_collection()
    if users_col is None:
        raise credentials_exception

    try:
        user = users_col.find_one({"email": email})
    except PyMongoError:
        reset_db_connection()
        raise credentials_exception

    if user is None:
        raise credentials_exception
    return user

async def get_optional_user(request: Request):
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        return None
    token = auth_header.split(" ")[1]
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email: str = payload.get("sub")
        users_col = get_users_collection()
        if email and users_col is not None:
            return users_col.find_one({"email": email})
    except PyMongoError:
        reset_db_connection()
    except Exception:
        pass
    return None

def verify_password(plain_password, hashed_password):
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except Exception:
        return False

def get_password_hash(password):
    return pwd_context.hash(password)

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt

@router.post("/register", response_model=Token)
def register_user(user: UserCreate):
    users_col = _require_users_collection()

    try:
        existing_user = users_col.find_one({"email": user.email})
    except PyMongoError as e:
        _handle_mongo_error(e)

    if existing_user:
        raise HTTPException(status_code=400, detail="Email already registered")

    # Hash password and save
    hashed_password = get_password_hash(user.password)
    user_dict = {
        "name": user.name,
        "email": user.email,
        "password": hashed_password,
        "created_at": datetime.utcnow()
    }

    try:
        users_col.insert_one(user_dict)
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Email already registered")
    except PyMongoError as e:
        _handle_mongo_error(e)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create user: {e}")

    # Generate token
    access_token = create_access_token(data={"sub": user.email})
    return {"access_token": access_token, "token_type": "bearer", "name": user.name}

@router.post("/login", response_model=Token)
def login_user(user: UserLogin):
    users_col = _require_users_collection()

    try:
        db_user = users_col.find_one({"email": user.email})
    except PyMongoError as e:
        _handle_mongo_error(e)

    if not db_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not verify_password(user.password, db_user["password"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token = create_access_token(data={"sub": user.email})
    return {"access_token": access_token, "token_type": "bearer", "name": db_user.get("name", "User")}

@router.post("/google", response_model=Token)
def google_auth(data: GoogleLogin):
    users_col = _require_users_collection()

    response = requests.get(
        "https://www.googleapis.com/oauth2/v3/userinfo",
        headers={"Authorization": f"Bearer {data.access_token}"}
    )
    if not response.ok:
        raise HTTPException(status_code=400, detail="Invalid Google token")

    user_info = response.json()
    email = user_info.get("email")
    name = user_info.get("name")

    if not email:
        raise HTTPException(status_code=400, detail="Google account has no email")

    try:
        db_user = users_col.find_one({"email": email})
        if not db_user:
            user_dict = {
                "name": name,
                "email": email,
                "password": "", # No password for google-auth users
                "created_at": datetime.utcnow()
            }
            users_col.insert_one(user_dict)
            db_user = user_dict
    except PyMongoError as e:
        _handle_mongo_error(e)

    access_token = create_access_token(data={"sub": email})
    return {"access_token": access_token, "token_type": "bearer", "name": db_user.get("name", "User")}

@router.get("/profile")
def get_profile(current_user: dict = Depends(get_current_user)):
    return {
        "email": current_user.get("email"),
        "name": current_user.get("name"),
        "created_at": current_user.get("created_at"),
        "occupation": current_user.get("occupation"),
        "avatar_url": current_user.get("avatar_url")
    }

@router.put("/profile")
def update_profile(profile_data: UserProfileUpdate, current_user: dict = Depends(get_current_user)):
    users_col = _require_users_collection()

    update_fields = {"name": profile_data.name}
    if profile_data.occupation is not None:
        update_fields["occupation"] = profile_data.occupation

    try:
        users_col.update_one(
            {"email": current_user["email"]},
            {"$set": update_fields}
        )
    except PyMongoError as e:
        _handle_mongo_error(e)
    return {"success": True, "name": profile_data.name, "occupation": profile_data.occupation}

import base64

@router.post("/avatar")
async def upload_avatar(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    users_col = _require_users_collection()

    content = await file.read()

    # Limit file size to ~5MB to avoid blowing up the MongoDB document size
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Image file is too large. Maximum size is 5MB.")

    base64_encoded = base64.b64encode(content).decode("utf-8")
    mime_type = file.content_type or "image/jpeg"
    avatar_data_url = f"data:{mime_type};base64,{base64_encoded}"

    try:
        users_col.update_one(
            {"email": current_user["email"]},
            {"$set": {"avatar_url": avatar_data_url}}
        )
    except PyMongoError as e:
        _handle_mongo_error(e)

    return {"success": True, "avatar_url": avatar_data_url}
