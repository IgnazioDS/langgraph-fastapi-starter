from typing import Literal

from pydantic import BaseModel, Field

# PostgreSQL text columns cannot store NUL characters.
NO_NUL = r"^[^\x00]*$"


class RunAgentRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=255, pattern=NO_NUL)
    message: str = Field(..., min_length=1, max_length=10000, pattern=NO_NUL)
    # true: respond with Server-Sent Events instead of a single JSON body
    stream: bool = False


class CreateApiKeyRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, pattern=NO_NUL)
    role: Literal["user", "admin"] = "user"
    # Defaults to the tenant of the key making the request
    tenant_id: str | None = Field(default=None, min_length=1, max_length=100, pattern=NO_NUL)
