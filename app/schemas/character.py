from typing import Literal, Optional
from datetime import datetime
import json
from pydantic import BaseModel, ConfigDict, Field, field_validator

# Upper bound on the raw chargen wizard blob a player may persist on a draft (player-writable).
_MAX_CHARGEN_STATE_BYTES = 256 * 1024  # 256 KB

# Upper bound on each player-writable structured JSON field (priorities/skills/spells/adept_powers/gear).
_MAX_JSON_FIELD_BYTES = 256 * 1024  # 256 KB per field


def _cap_json_bytes(v, field_name: str):
    """Reject a player-writable JSON field that would bloat the row past the byte cap."""
    if v is None:
        return v
    size = len(json.dumps(v, separators=(",", ":"), default=str).encode("utf-8"))
    if size > _MAX_JSON_FIELD_BYTES:
        raise ValueError(f"{field_name} is too large ({size} bytes; limit {_MAX_JSON_FIELD_BYTES})")
    return v


class CharacterBase(BaseModel):
    name: str = Field(max_length=200)
    # Real name (see the Character model): shown as "First 'Alias' Last" once real_name_known.
    first_name: Optional[str] = Field(default=None, max_length=100)
    last_name: Optional[str] = Field(default=None, max_length=100)
    real_name_known: bool = False
    is_pc: bool = True
    archetype: Optional[str] = Field(default=None, max_length=100)
    title: Optional[str] = Field(default=None, max_length=200)
    race: str = Field(default="Human", max_length=50)
    nationality: Optional[str] = Field(default=None, max_length=100)
    gender: Optional[str] = Field(default=None, max_length=50)
    age: Optional[int] = Field(default=None, ge=0, le=500)
    description: Optional[str] = None
    background: Optional[str] = None
    show_background: bool = False
    portrait_url: Optional[str] = Field(default=None, max_length=500)
    catalog_scope: Literal["core", "reference", "adventure"] = "reference"
    is_active: bool = True
    notes: Optional[str] = None
    source_adventure: Optional[str] = Field(default=None, max_length=100)
    owner_token: Optional[str] = Field(default=None, max_length=64)
    contact_skills: list[str] = []
    connection: int = Field(default=1, ge=1, le=6)
    computer_skill_enabled: bool = False
    computer_skill_rating: int = Field(default=0, ge=0, le=20)
    software_skill_enabled: bool = False
    software_skill_rating: int = Field(default=0, ge=0, le=20)
    matrix_skill_enabled: bool = False
    matrix_skill_rating: int = Field(default=0, ge=0, le=20)
    computer_br_skill_enabled: bool = False
    computer_br_skill_rating: int = Field(default=0, ge=0, le=20)
    math_spu_enabled: bool = False
    math_spu_rating: int = Field(default=0, ge=0, le=4)
    beta_grade_approved: bool = False
    delta_grade_approved: bool = False
    intelligence: int = Field(default=0, ge=0, le=20)
    quickness: int = Field(default=0, ge=0, le=12)
    willpower: int = Field(default=0, ge=0, le=20)
    body: int = Field(default=0, ge=0, le=12)
    strength: int = Field(default=0, ge=0, le=20)
    charisma: int = Field(default=0, ge=0, le=20)
    essence: float = Field(default=6.0, ge=0, le=6)
    body_index: float = Field(default=0.0, ge=0, le=100)
    magic_rating: int = Field(default=0, ge=0, le=20)
    magic_type: Optional[str] = Field(default=None, max_length=50)
    tradition: Optional[str] = Field(default=None, max_length=50)
    totem: Optional[str] = Field(default=None, max_length=50)
    nuyen: int = Field(default=0, ge=0)
    karma_pool: int = Field(default=1, ge=0)
    good_karma: int = Field(default=0, ge=0)
    physical_damage: int = Field(default=0, ge=0, le=10)
    stun_damage: int = Field(default=0, ge=0, le=10)
    physical_overflow: int = Field(default=0, ge=0)
    lifestyle_level: Optional[int] = Field(default=None, ge=0, le=5)
    lifestyle_permanent: bool = False
    is_draft: bool = False
    priorities: dict = {}
    skills: list = []
    spells: list = []
    adept_powers: list = []
    gear: dict = {}
    organization_id: Optional[int] = None
    # True = deliberately unaffiliated ("Independent"); False = ties unknown ("Unknown"). Only
    # meaningful when organization_id is null.
    is_independent: bool = False

    @field_validator("priorities", "skills", "spells", "adept_powers", "gear")
    @classmethod
    def _cap_json_fields(cls, v, info):
        return _cap_json_bytes(v, info.field_name)


class CharacterCreate(CharacterBase):
    model_config = ConfigDict(extra='forbid')


class DossierContact(BaseModel):
    """A runner's chargen contact -> a real Contact row owned by the new PC."""
    model_config = ConfigDict(extra='forbid')
    name: str = Field(max_length=200)
    profession: Optional[str] = Field(default=None, max_length=100)
    contact_type: Optional[str] = Field(default=None, max_length=20)
    connection: int = Field(default=1, ge=1, le=6)
    loyalty: int = Field(default=1, ge=1, le=6)


class DossierCommit(CharacterCreate):
    """Full chargen commit: the character sheet plus the contacts to create with it."""
    contacts: list[DossierContact] = Field(default_factory=list, max_length=50)
    # Verbatim wizard state so a saved draft restores every typed input losslessly.
    chargen_state: dict = Field(default_factory=dict)

    @field_validator("chargen_state")
    @classmethod
    def _limit_chargen_state(cls, v: dict) -> dict:
        size = len(json.dumps(v, separators=(",", ":")).encode("utf-8"))
        if size > _MAX_CHARGEN_STATE_BYTES:
            raise ValueError(f"chargen_state is too large ({size} bytes; limit {_MAX_CHARGEN_STATE_BYTES})")
        return v


class RebuildContact(DossierContact):
    """A contact in a builder rebuild: ``id`` names an existing Contact row to edit in place;
    without one a new contact is created."""
    id: Optional[int] = Field(default=None, ge=1)


class DossierRebuild(CharacterCreate):
    """Full rebuild of a finished PC in the character builder (POST /characters/{id}/rebuild-dossier).

    The builder loads the runner as it is now -- creation attributes and skills, plus the
    sheet's current spells, powers and inventory, all treated as creation picks -- lets the
    player change anything, and sends the whole new sheet (the same fields a chargen commit
    sends). Good Karma, nuyen, Karma Pool and notes are never taken from the sheet fields here:
    the server adds ``karma_refund`` (Karma spent raising attributes and skills since creation,
    worked out by the builder) and ``nuyen_delta`` (the change in starting cash) to the current
    values instead. A negative ``nuyen_delta`` must be covered by the runner's current cash, and
    ``karma_refund`` can't exceed the Karma the runner has actually spent (_rebuild_refund_cap).
    """
    contacts: list[RebuildContact] = Field(default_factory=list, max_length=60)
    chargen_state: dict = Field(default_factory=dict)
    karma_refund: int = Field(default=0, ge=0, le=100000)
    nuyen_delta: int = Field(default=0, ge=-100_000_000, le=100_000_000)
    # The runner's `version` when the builder built its Review. A save is refused (409) if the
    # runner changed since -- e.g. Karma spent on the Dossier in another tab -- so the rebuild
    # never overwrites a sheet the player didn't review. Optional for older clients.
    expected_version: Optional[int] = Field(default=None, ge=0)

    @field_validator("chargen_state")
    @classmethod
    def _limit_chargen_state(cls, v: dict) -> dict:
        size = len(json.dumps(v, separators=(",", ":")).encode("utf-8"))
        if size > _MAX_CHARGEN_STATE_BYTES:
            raise ValueError(f"chargen_state is too large ({size} bytes; limit {_MAX_CHARGEN_STATE_BYTES})")
        return v


class CharacterUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    # Optimistic lock: the version the client read. When sent and the row has moved on (Karma
    # awarded, an attribute loss recorded, another tab's edit), the PATCH is refused with 409
    # instead of writing absolute values computed from a stale copy.
    expected_version: Optional[int] = Field(default=None, ge=0)
    name: Optional[str] = Field(default=None, max_length=200)
    first_name: Optional[str] = Field(default=None, max_length=100)
    last_name: Optional[str] = Field(default=None, max_length=100)
    real_name_known: Optional[bool] = None
    is_pc: Optional[bool] = None
    archetype: Optional[str] = Field(default=None, max_length=100)
    title: Optional[str] = Field(default=None, max_length=200)
    race: Optional[str] = Field(default=None, max_length=50)
    nationality: Optional[str] = Field(default=None, max_length=100)
    gender: Optional[str] = Field(default=None, max_length=50)
    age: Optional[int] = Field(default=None, ge=0, le=500)
    description: Optional[str] = None
    background: Optional[str] = None
    show_background: Optional[bool] = None
    portrait_url: Optional[str] = Field(default=None, max_length=500)
    catalog_scope: Optional[Literal["core", "reference", "adventure"]] = None
    is_active: Optional[bool] = None
    notes: Optional[str] = None
    source_adventure: Optional[str] = Field(default=None, max_length=100)
    owner_token: Optional[str] = Field(default=None, max_length=64)
    contact_skills: Optional[list[str]] = None
    connection: Optional[int] = Field(default=None, ge=1, le=6)
    computer_skill_enabled: Optional[bool] = None
    computer_skill_rating: Optional[int] = Field(default=None, ge=0, le=20)
    software_skill_enabled: Optional[bool] = None
    software_skill_rating: Optional[int] = Field(default=None, ge=0, le=20)
    matrix_skill_enabled: Optional[bool] = None
    matrix_skill_rating: Optional[int] = Field(default=None, ge=0, le=20)
    computer_br_skill_enabled: Optional[bool] = None
    computer_br_skill_rating: Optional[int] = Field(default=None, ge=0, le=20)
    math_spu_enabled: Optional[bool] = None
    math_spu_rating: Optional[int] = Field(default=None, ge=0, le=4)
    beta_grade_approved: Optional[bool] = None
    delta_grade_approved: Optional[bool] = None
    intelligence: Optional[int] = Field(default=None, ge=0, le=20)
    quickness: Optional[int] = Field(default=None, ge=0, le=12)
    willpower: Optional[int] = Field(default=None, ge=0, le=20)
    body: Optional[int] = Field(default=None, ge=0, le=12)
    strength: Optional[int] = Field(default=None, ge=0, le=20)
    charisma: Optional[int] = Field(default=None, ge=0, le=20)
    essence: Optional[float] = Field(default=None, ge=0, le=6)
    body_index: Optional[float] = Field(default=None, ge=0, le=100)
    magic_rating: Optional[int] = Field(default=None, ge=0, le=20)
    magic_type: Optional[str] = Field(default=None, max_length=50)
    tradition: Optional[str] = Field(default=None, max_length=50)
    totem: Optional[str] = Field(default=None, max_length=50)
    nuyen: Optional[int] = Field(default=None, ge=0)
    karma_pool: Optional[int] = Field(default=None, ge=0)
    good_karma: Optional[int] = Field(default=None, ge=0)
    physical_damage: Optional[int] = Field(default=None, ge=0, le=10)
    stun_damage: Optional[int] = Field(default=None, ge=0, le=10)
    physical_overflow: Optional[int] = Field(default=None, ge=0)
    lifestyle_level: Optional[int] = Field(default=None, ge=0, le=5)
    lifestyle_permanent: Optional[bool] = None
    is_draft: Optional[bool] = None
    priorities: Optional[dict] = None
    skills: Optional[list] = None
    spells: Optional[list] = None
    adept_powers: Optional[list] = None
    gear: Optional[dict] = None
    # Play-sheet karma-raise commits merge chargen_state.base (true pre-augmentation attribute
    # ratings) client-side and PATCH the whole blob back -- see play-sheet.html's commitModal().
    chargen_state: Optional[dict] = None
    organization_id: Optional[int] = None
    is_independent: Optional[bool] = None
    # GM only (NPCs): the runner whose player may edit this contact; null makes it GM-only again.
    origin_pc_id: Optional[int] = None

    @field_validator("real_name_known")
    @classmethod
    def _real_name_known_not_null(cls, v):
        # Omit the field to leave it alone; an explicit null can't be stored (NOT NULL column).
        if v is None:
            raise ValueError("real_name_known must be true or false")
        return v

    @field_validator("priorities", "skills", "spells", "adept_powers", "gear")
    @classmethod
    def _cap_json_fields(cls, v, info):
        return _cap_json_bytes(v, info.field_name)

    @field_validator("chargen_state")
    @classmethod
    def _limit_chargen_state(cls, v):
        if v is None:
            return v
        size = len(json.dumps(v, separators=(",", ":"), default=str).encode("utf-8"))
        if size > _MAX_CHARGEN_STATE_BYTES:
            raise ValueError(f"chargen_state is too large ({size} bytes; limit {_MAX_CHARGEN_STATE_BYTES})")
        return v


class CharacterRead(CharacterBase):
    id: int
    # Optimistic-lock counter; the builder's re-edit echoes it back as DossierRebuild.expected_version.
    version: int = 0
    # Total Karma ever awarded (POST /award-karma). A rebuild can refund at most what has been
    # spent of it: awarded + starting Good Karma - unspent Good Karma.
    karma_earned: int = 0
    # Permanent attribute losses (Character.attribute_losses); read-only here, the GM records and
    # removes them through /characters/{id}/attribute-losses.
    attribute_losses: list[dict] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    organization_name: Optional[str] = None
    # What every page shows: "First 'Alias' Last" once the real name is known, else the alias.
    display_name: str = ""
    lifestyle_name: Optional[str] = None
    lifestyle_monthly_cost: int = 0
    is_claimed: bool = False
    # Owning UserToken row id; filled only for admins listing drafts (so a GM can see/reassign owners).
    owner_token_id: Optional[int] = None
    # PCs in the character list: the owning player's name (their token's label), shown on the
    # world-state Team cards. Never the token itself.
    owner_name: Optional[str] = None
    # NPCs only: the runner whose chargen made this contact (read-only; set server-side).
    origin_pc_id: Optional[int] = None
    # Pydantic V2: Field(exclude=True) prevents owner_token from appearing in API responses
    owner_token: Optional[str] = Field(default=None, exclude=True)
    model_config = ConfigDict(from_attributes=True)


class CharacterOwnerAssign(BaseModel):
    """GM reassignment of a PC to a player token (null unowns it)."""
    model_config = ConfigDict(extra='forbid')
    token_id: Optional[int] = None


class ChargenStateRead(BaseModel):
    """The raw character-builder wizard state for resuming a draft losslessly."""
    state: dict = Field(default_factory=dict)


class CharacterSummary(BaseModel):
    id: int
    name: str
    is_pc: bool
    archetype: Optional[str] = None
    race: str
    catalog_scope: Literal["core", "reference", "adventure"]
    is_active: bool
    model_config = ConfigDict(from_attributes=True)


class KarmaAward(BaseModel):
    """Karma awarded to a character; split between Good Karma and the Karma Pool (SR2 p.190).
    Negative takes back part of an earlier award (a correction), with its Pool share."""
    model_config = ConfigDict(extra="forbid")
    karma: int = Field(ge=-2500, le=2500)

    @field_validator("karma")
    @classmethod
    def _nonzero(cls, v: int) -> int:
        if v == 0:
            raise ValueError("karma must not be 0")
        return v


class AttributeLossCreate(BaseModel):
    """One point of an attribute lost for good (SR2 p.113): the GM names the attribute and why."""
    model_config = ConfigDict(extra="forbid")
    attr: Literal["body", "quickness", "strength", "charisma", "intelligence", "willpower", "reaction"]
    reason: str = Field(min_length=1, max_length=200)

    @field_validator("reason")
    @classmethod
    def _reason_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("reason must not be blank")
        return v


class KarmaDonation(BaseModel):
    """Karma Pool points given permanently to the Team Karma Pool (SR2 p.191)."""
    model_config = ConfigDict(extra="forbid")
    points: int = Field(ge=1)
