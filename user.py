"""User profile and local account credential model."""

from dataclasses import dataclass, replace
import hashlib
import hmac
import re
import secrets
from uuid import uuid4

from exceptions import ValidationError


@dataclass(frozen=True)
class User:
    """A local account with a stable ID and salted password hash."""

    name: str
    email: str
    user_id: str = ""
    password_salt: str = ""
    password_hash: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not isinstance(self.email, str):
            raise ValidationError("Name and email must be text.")
        if not all(
            isinstance(value, str)
            for value in (self.user_id, self.password_salt, self.password_hash)
        ):
            raise ValidationError("Stored profile fields are invalid.")
        name = self.name.strip()
        email = self.email.strip()
        if not name:
            raise ValidationError("Name is required.")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValidationError("Enter a valid email address.")
        if not self.user_id:
            object.__setattr__(self, "user_id", f"USR-{uuid4().hex[:12].upper()}")
        elif not self.user_id.strip():
            raise ValidationError("Sign-in ID cannot contain only whitespace.")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "email", email)

    def with_password(self, password: str) -> "User":
        """Return this user with a newly salted PBKDF2 password hash."""
        self.validate_password(password)
        salt = secrets.token_bytes(16)
        password_hash = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, 310_000
        ).hex()
        return replace(self, password_salt=salt.hex(), password_hash=password_hash)

    @staticmethod
    def validate_password(password: str) -> None:
        """Require a reasonable minimum password length."""
        if not isinstance(password, str) or len(password) < 8:
            raise ValidationError("Choose a password with at least 8 characters.")

    def verify_password(self, password: str) -> bool:
        """Verify a password without storing or comparing it in plain text."""
        if (
            not isinstance(password, str)
            or not self.password_hash
            or not self.password_salt
        ):
            return False
        try:
            salt = bytes.fromhex(self.password_salt)
        except ValueError:
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, 310_000
        ).hex()
        return hmac.compare_digest(candidate, self.password_hash)

    def to_dict(self) -> dict[str, str]:
        """Serialize profile and password hash for local persistence."""
        return {
            "user_id": self.user_id,
            "name": self.name,
            "email": self.email,
            "password_salt": self.password_salt,
            "password_hash": self.password_hash,
        }

    @classmethod
    def from_dict(cls, record: dict[str, str]) -> "User":
        """Load a profile, generating an ID for a legacy profile if needed."""
        if not isinstance(record.get("name"), str) or not isinstance(
            record.get("email"), str
        ):
            raise ValidationError("Stored user profile has invalid name or email fields.")
        for key in ("user_id", "password_salt", "password_hash"):
            if key in record and not isinstance(record[key], str):
                raise ValidationError(f"Stored user profile has an invalid {key} field.")
        try:
            return cls(
                name=record["name"],
                email=record["email"],
                user_id=record.get("user_id", ""),
                password_salt=record.get("password_salt", ""),
                password_hash=record.get("password_hash", ""),
            )
        except KeyError as error:
            raise ValidationError(f"Stored user profile is missing {error}.") from error
