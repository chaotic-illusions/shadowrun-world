from typing import Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ContactBase(BaseModel):
    name: str = Field(max_length=200)
    profession: Optional[str] = Field(default=None, max_length=100)
    contact_type: Optional[str] = Field(default=None, max_length=20)
    race: Optional[str] = Field(default=None, max_length=50)
    loyalty: int = 1
    connection: int = 1
    description: Optional[str] = None
    notes: Optional[str] = None
    owner_id: int
    npc_id: Optional[int] = None
    location_id: Optional[int] = None
    organization_id: Optional[int] = None
    is_active: bool = True

    @field_validator("loyalty", "connection")
    @classmethod
    def rating_in_range(cls, v: int) -> int:
        if not 1 <= v <= 6:
            raise ValueError("Rating must be between 1 and 6")
        return v


class ContactCreate(ContactBase):
    model_config = ConfigDict(extra="forbid")


class ContactUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, max_length=200)
    profession: Optional[str] = Field(default=None, max_length=100)
    contact_type: Optional[str] = Field(default=None, max_length=20)
    race: Optional[str] = Field(default=None, max_length=50)
    loyalty: Optional[int] = None
    connection: Optional[int] = None
    description: Optional[str] = None
    notes: Optional[str] = None
    npc_id: Optional[int] = None
    location_id: Optional[int] = None
    organization_id: Optional[int] = None
    is_active: Optional[bool] = None

    @field_validator("loyalty", "connection", mode="before")
    @classmethod
    def rating_in_range(cls, v: int) -> int:
        # Omit the field to leave it alone; an explicit null can't be stored (NOT NULL columns).
        if v is None or not 1 <= v <= 6:
            raise ValueError("Rating must be between 1 and 6")
        return v


class ContactRead(ContactBase):
    id: int
    # The linked NPC's display name ("First 'Alias' Last" once their real name is known), else name.
    display_name: str = ""
    model_config = ConfigDict(from_attributes=True)
