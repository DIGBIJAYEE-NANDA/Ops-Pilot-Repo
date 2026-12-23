"""OpsPilot API — Phase 1 (Foundation) slice.

Provides health, JWT authentication and an honest empty-state overview.
Monitoring data arrives in Phase 2 (Prometheus); nothing here fabricates
live metrics.
"""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .database import Base, engine, get_db
from .models import User
from .schemas import (
    LoginRequest,
    ModuleStatus,
    OverviewOut,
    RegisterRequest,
    TokenOut,
    UserOut,
)
from .security import create_access_token, decode_access_token, hash_password, verify_password

# Core modules from the OpsPilot plan, with the roadmap phase that delivers each.
MODULES: list[ModuleStatus] = [
    ModuleStatus(name="Infrastructure monitoring", function="CPU, RAM, disk and network", phase=2, status="planned"),
    ModuleStatus(name="Docker monitoring", function="Container health and resource usage", phase=2, status="planned"),
    ModuleStatus(name="Kubernetes monitoring", function="Pod, deployment and node health", phase=5, status="planned"),
    ModuleStatus(name="Database monitoring", function="Connections, queries and availability", phase=2, status="planned"),
    ModuleStatus(name="Log intelligence", function="Centralised logs and correlation IDs", phase=3, status="planned"),
    ModuleStatus(name="Incident management", function="Alerts, ownership and resolution", phase=4, status="planned"),
    ModuleStatus(name="AI-powered RCA", function="Evidence-based root-cause suggestions", phase=5, status="planned"),
    ModuleStatus(name="Notification engine", function="Email and other alert channels", phase=4, status="planned"),
]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # MVP slice: create tables on startup. Alembic migrations are the
    # next step once the schema starts evolving (see README).
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="OpsPilot API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )
    email = decode_access_token(authorization.split(" ", 1)[1].strip())
    if email is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    return user


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "opspilot-backend"}


@app.post("/api/auth/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> TokenOut:
    email = payload.email.lower()
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )
    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        hashed_password=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return TokenOut(access_token=create_access_token(user.email), user=UserOut.model_validate(user))


@app.post("/api/auth/login", response_model=TokenOut)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> TokenOut:
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Account is inactive"
        )
    return TokenOut(access_token=create_access_token(user.email), user=UserOut.model_validate(user))


@app.get("/api/auth/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(current_user)


@app.get("/api/overview", response_model=OverviewOut)
def overview(_current_user: User = Depends(get_current_user)) -> OverviewOut:
    # Honest empty state: no collectors are wired up yet (Phase 2+),
    # so counts are genuinely zero rather than sample data.
    return OverviewOut(
        services=0,
        incidents=0,
        alerts=0,
        phase="Phase 1 – Foundation",
        modules=MODULES,
    )
