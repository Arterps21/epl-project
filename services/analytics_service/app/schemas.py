from pydantic import BaseModel, ConfigDict, Field


class JobRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    team: str = Field(min_length=2, max_length=100)
    season: str = Field(pattern=r"^\d{4}/\d{2}$")


class JobMessage(JobRequest):
    job_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    # Old queued messages did not carry an attempt number.
    attempt: int = Field(default=1, ge=1, le=3)
