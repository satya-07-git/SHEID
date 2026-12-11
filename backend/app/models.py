from datetime import datetime,timezone,timedelta
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field,model_validator,field_validator
class Strict(BaseModel):model_config=ConfigDict(extra='forbid')
class Login(Strict):
    identifier:str=Field(min_length=3,max_length=200)
    password:str=Field(min_length=1,max_length=200)
class Location(Strict):
    longitude:float=Field(ge=-180,le=180)
    latitude:float=Field(ge=-90,le=90)
    accuracy_m:float|None=Field(default=None,ge=0,le=100000)
    source:Literal['device_gps','manual_pin']='device_gps'
class Report(Strict):
    client_report_id:UUID
    device_id:UUID|None=None
    site_id:UUID
    category:str=Field(default='dust_event',pattern=r'^[a-z][a-z0-9_]{0,63}$')
    config_revision:int|None=Field(default=None,ge=1)
    observed_at:datetime
    location:Location|None=None
    landmark_text:str=Field(default='',max_length=500)
    description:str=Field(default='',max_length=2000)
    schema_version:Literal[1]=1
    privacy_notice_version:Literal['demo-1']='demo-1'
    @model_validator(mode='after')
    def valid(self):
        if not self.location and not self.landmark_text.strip():raise ValueError('Location or a nonempty landmark is required.')
        if not self.observed_at.tzinfo:raise ValueError('Observation time must include its time zone.')
        if self.observed_at>datetime.now(timezone.utc)+timedelta(days=1):raise ValueError('Check the observation time.')
        return self
class Version(Strict):
    expected_version:int=Field(ge=1)
    @field_validator('note','reason','instructions',check_fields=False)
    @classmethod
    def nonblank(cls,value):
        if not value.strip():raise ValueError('A nonempty explanation is required.')
        return value
    @field_validator('evidence_media_ids',check_fields=False)
    @classmethod
    def unique_evidence(cls,value):
        if len(value)!=len(set(value)):raise ValueError('Evidence IDs must be distinct.')
        return value
class Review(Version):
    decision:Literal['accept_for_inspection','unsupported']
    visual_relevance:Literal['relevant','uncertain','not_relevant']
    note:str=Field(min_length=1,max_length=2000)
class Assign(Version):
    assignee_id:UUID
    due_at:datetime
    task_kind:Literal['inspection']='inspection'
    instructions:str=Field(min_length=1,max_length=2000)
class Mitigation(Version):
    assignee_id:UUID
    due_at:datetime
    action_type:str=Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    instructions:str=Field(min_length=1,max_length=2000)
class Inspection(Version):
    finding:Literal['visible_dust_observed','not_observed_during_visit','unable_to_access','wrong_location','referred']
    visited_at:datetime
    note:str=Field(min_length=1,max_length=2000)
    evidence_media_ids:list[UUID]=Field(default_factory=list,max_length=3)
class Action(Version):
    action_type:str=Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    occurred_at:datetime
    note:str=Field(min_length=1,max_length=2000)
    evidence_media_ids:list[UUID]=Field(default_factory=list,max_length=3)
class Closure(Version):
    outcome:Literal['action_recorded','not_observed_during_visit','referred','wrong_location']
    note:str=Field(min_length=1,max_length=2000)
    evidence_media_ids:list[UUID]=Field(default_factory=list,max_length=3)
    exception_reason:str|None=Field(default=None,max_length=2000)
class Decision(Version):
    decision:Literal['approve','request_rework']
    reason:str=Field(min_length=1,max_length=2000)
class Reopen(Version):reason:str=Field(min_length=1,max_length=2000)
class Media(Strict):
    client_media_id:UUID
    mime:Literal['image/jpeg','image/png']
    size_bytes:int=Field(gt=0,le=5242880)
    sha256:str|None=Field(default=None,pattern='^[a-f0-9]{64}$')
    purpose:Literal['source','inspection_evidence','action_evidence']='source'
    task_id:UUID|None=None
    @model_validator(mode='after')
    def valid(self):
        if (self.purpose=='source')!=(self.task_id is None):raise ValueError('Proof media requires the matching task.')
        return self

Role = Literal['reporter','inspector','contractor','reviewer','tenant_admin']
class MembershipChange(Strict):
    site_id:UUID
    user_id:UUID
    role:Role
    active:bool
    expected_version:int=Field(ge=0)
    reason:str=Field(min_length=1,max_length=2000)
    @field_validator('reason')
    @classmethod
    def nonblank_reason(cls,value):
        if not value.strip():raise ValueError('An access-change reason is required.')
        return value.strip()

class Explain(Strict):
    reason:str=Field(min_length=1,max_length=2000)
    @field_validator('reason')
    @classmethod
    def nonblank(cls,value):
        if not value.strip():raise ValueError('A reason is required.')
        return value.strip()
class InvitationCreate(Explain):
    site_id:UUID
    email:str=Field(min_length=3,max_length=200)
    display_name:str=Field(min_length=1,max_length=120)
    role:Role
    @field_validator('email')
    @classmethod
    def email_address(cls,value):
        import re
        value=value.strip().lower()
        if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}",value):raise ValueError('Enter a valid email address.')
        return value
    @field_validator('display_name')
    @classmethod
    def name(cls,value):
        if not value.strip():raise ValueError('A name is required.')
        return value.strip()
class InvitationVersion(Explain):expected_version:int=Field(ge=1)
class Choice(Strict):
    code:str=Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    label:str=Field(min_length=1,max_length=80)
class FeatureFlags(Strict):
    priority_rules:bool=False
    related_observations:bool=False
    observation_map:bool=False
    visual_cue_ai:bool=False
class SiteConfiguration(Strict):
    features:FeatureFlags=Field(default_factory=FeatureFlags)
    categories:list[Choice]=Field(min_length=1,max_length=20)
    action_types:list[Choice]=Field(min_length=1,max_length=20)
    inspection_due_hours:int=Field(ge=1,le=720)
    mitigation_due_hours:int=Field(ge=1,le=720)
    response_contact:str=Field(default='',max_length=300)
    @model_validator(mode='after')
    def valid_choices(self):
        for choices in [self.categories,self.action_types]:
            if len({c.code for c in choices})!=len(choices):raise ValueError('Choice codes must be unique.')
            if any(not c.label.strip() for c in choices):raise ValueError('Choice labels cannot be blank.')
        return self
class ConfigurationProposal(Explain):
    expected_version:int=Field(ge=1)
    configuration:SiteConfiguration
class ConfigurationPublish(Explain):expected_version:int=Field(ge=1)
