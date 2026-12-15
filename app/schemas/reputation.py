from typing import Optional
from datetime import date
from pydantic import BaseModel, ConfigDict, Field


class ReputationBase(BaseModel):
    # Street cred -20..+20 (professional reputation); notoriety 0..20 (infamy). Separate scales.
    street_cred: int = Field(default=0, ge=-20, le=20)
    notoriety: int = Field(default=0, ge=0, le=20)
    public_awareness: int = Field(default=0, ge=0)
    heat: int = Field(default=0, ge=0, le=10)
    pa_updated_at: Optional[date] = None
    heat_updated_at: Optional[date] = None
    pa_stamped_tick: int = Field(default=0, ge=0)
    heat_stamped_tick: int = Field(default=0, ge=0)
    notes: Optional[str] = None


class ReputationCreate(ReputationBase):
    model_config = ConfigDict(extra="forbid")

    character_id: int


class ReputationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    street_cred: Optional[int] = Field(default=None, ge=-20, le=20)
    notoriety: Optional[int] = Field(default=None, ge=0, le=20)
    public_awareness: Optional[int] = Field(default=None, ge=0)
    heat: Optional[int] = Field(default=None, ge=0, le=10)
    pa_updated_at: Optional[date] = None
    heat_updated_at: Optional[date] = None
    pa_stamped_tick: Optional[int] = Field(default=None, ge=0)
    heat_stamped_tick: Optional[int] = Field(default=None, ge=0)
    notes: Optional[str] = None


class ReputationRead(BaseModel):
    """What's stored, unbounded: the scales are enforced on write (Create/Update), and a read must
    never fail on an older row from before a bound existed."""
    id: int
    character_id: int
    street_cred: int = 0
    notoriety: int = 0
    public_awareness: int = 0
    heat: int = 0
    pa_updated_at: Optional[date] = None
    heat_updated_at: Optional[date] = None
    pa_stamped_tick: int = 0
    heat_stamped_tick: int = 0
    notes: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class OrgStandingBase(BaseModel):
    character_id: int
    organization_id: int
    standing: int = 0
    standings_updated_at: Optional[date] = None
    notes: Optional[str] = None
    known: bool = True


class OrgStandingCreate(OrgStandingBase):
    model_config = ConfigDict(extra="forbid")


class OrgStandingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    standing: Optional[int] = None
    standings_updated_at: Optional[date] = None
    notes: Optional[str] = None
    known: Optional[bool] = None


class OrgStandingRead(OrgStandingBase):
    id: int
    model_config = ConfigDict(from_attributes=True)
