from datetime import datetime,timezone,timedelta
from typing import Literal
from uuid import UUID
from pydantic import BaseModel,ConfigDict,Field,model_validator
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
    category:Literal['dust_event','road_condition','other']='dust_event'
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
class Version(Strict):expected_version:int=Field(ge=1)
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
    action_type:Literal['road_cleaning_recorded','suppression_activity_recorded','monitoring_requested','referral_recorded']
    instructions:str=Field(min_length=1,max_length=2000)
class Inspection(Version):
    finding:Literal['visible_dust_observed','not_observed_during_visit','unable_to_access','wrong_location','referred']
    visited_at:datetime
    note:str=Field(min_length=1,max_length=2000)
    evidence_media_ids:list[UUID]=Field(default_factory=list,max_length=3)
class Action(Version):
    action_type:Literal['road_cleaning_recorded','suppression_activity_recorded','monitoring_requested','referral_recorded']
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
class CaseLink(Version):
    target_case_id:UUID
    link_type:Literal['nearby_repeat','duplicate_candidate','related']='nearby_repeat'
    reason:str=Field(min_length=1,max_length=2000)
class PriorityOverride(Version):
    priority_band:Literal['inspect_first','routine','lower']|None=None
    reason:str=Field(min_length=1,max_length=2000)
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
