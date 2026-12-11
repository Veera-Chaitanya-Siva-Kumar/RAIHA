from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.auth import (
    LogoutRequest,
    RefreshTokenRequest,
    TokenPairResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
)
from app.schemas.common import ErrorResponse, MessageResponse
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        409: {"model": ErrorResponse, "description": "Email already registered"},
        422: {"description": "Validation error"},
    },
    summary="Register a new user account",
)
def register(payload: UserRegisterRequest, db: Session = Depends(get_db)):
    user = auth_service.register_user(db, payload)
    return UserResponse.model_validate(user)


@router.post(
    "/login",
    response_model=TokenPairResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Invalid email or password"},
        403: {"model": ErrorResponse, "description": "User account is inactive"},
    },
    summary="Authenticate user and issue JWT access and refresh tokens",
)
def login(payload: UserLoginRequest, db: Session = Depends(get_db)):
    return auth_service.authenticate_user(
        db, email=payload.email, password=payload.password
    )


@router.post(
    "/refresh",
    response_model=TokenPairResponse,
    responses={
        401: {
            "model": ErrorResponse,
            "description": "Invalid, expired, or revoked refresh token",
        },
    },
    summary="Rotate refresh token and issue a fresh token pair",
)
def refresh(payload: RefreshTokenRequest, db: Session = Depends(get_db)):
    return auth_service.rotate_refresh_token(db, payload.refresh_token)


@router.post(
    "/logout",
    response_model=MessageResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Invalid refresh token"},
    },
    summary="Revoke active refresh token family and log out",
)
def logout(
    payload: LogoutRequest,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_active_user),
):
    auth_service.revoke_refresh_token(db, payload.refresh_token)
    return MessageResponse(message="Logged out successfully.")


@router.get(
    "/me",
    response_model=UserResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Inactive user"},
    },
    summary="Get the currently authenticated user profile",
)
def me(current_user: User = Depends(get_current_active_user)):
    return UserResponse.model_validate(current_user)
