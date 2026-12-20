"""Validated inputs for sign up, login, profiles, and the admin dashboard."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator

from models.domain import AssessmentScope, DomainModel

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
Role = Literal["customer", "admin"]
PlanStatus = Literal["planning", "in_progress", "ready"]


def clean_email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL.match(value):
        raise ValueError("Enter a valid email address.")
    return value


def clean_text(value: str) -> str:
    value = value.strip()
    if not value or any(ord(character) < 32 for character in value):
        raise ValueError("Enter visible text.")
    return value


class _Email(DomainModel):
    email: str = Field(min_length=3, max_length=254)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        return clean_email(value)


class SignupIn(_Email):
    name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=200)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        return clean_text(value)


class LoginIn(_Email):
    password: str = Field(min_length=1, max_length=200)


class ProfileIn(_Email):
    name: str = Field(min_length=1, max_length=80)
    current_password: str = Field(min_length=1, max_length=200)  # Asked again before any profile change.

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str) -> str:
        return clean_text(value)


class AdminUnlockIn(DomainModel):
    password: str = Field(min_length=1, max_length=200)


class PasswordIn(DomainModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


class AdminUserCreate(SignupIn):
    role: Role = "customer"


class AdminUserUpdate(DomainModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    email: str | None = Field(default=None, min_length=3, max_length=254)
    role: Role | None = None
    password: str | None = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def check_name(cls, value: str | None) -> str | None:
        return None if value is None else clean_text(value)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str | None) -> str | None:
        return None if value is None else clean_email(value)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str | None) -> str | None:
        if not value:
            return None
        if len(value) < 8:
            raise ValueError("Use at least 8 characters.")
        return value


class AdminFolderCreate(DomainModel):
    name: str = Field(min_length=1, max_length=80)
    owner_id: str = Field(min_length=1, max_length=64)


class AdminFolderUpdate(DomainModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    owner_id: str | None = Field(default=None, min_length=1, max_length=64)


class AdminAssessmentCreate(DomainModel):
    title: str = Field(min_length=1, max_length=100)
    folder_id: str = Field(min_length=1, max_length=64)
    scope: AssessmentScope = Field(default_factory=AssessmentScope)


class AdminAssessmentUpdate(DomainModel):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    folder_id: str | None = Field(default=None, min_length=1, max_length=64)
    plan_status: PlanStatus | None = None
    notes: str | None = Field(default=None, max_length=20000)


class AdminDatasetUpdate(DomainModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    active: bool | None = None
