from typing import Literal
from pydantic import BaseModel, Field, model_validator

BeatKind = Literal["hook","setup","problem","plan","exploration","explanation","build","test","setback","revision","payoff","reflection","promotion","other","unknown"]
EventKind = Literal["promise","question","answer","setback","reveal","humor","music_change","silence","cta","sponsor","other"]
Confidence = Literal["high","medium","low"]

class Beat(BaseModel):
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)
    kind: BeatKind
    description: str = Field(description="Concise original paraphrase of what changes in the story")
    visual_evidence: str = Field(description="Observable visuals, or unknown")
    audio_evidence: str = Field(description="Observable audio, or unknown; no transcript reproduction")
    confidence: Confidence

class Event(BaseModel):
    seconds: float = Field(ge=0)
    kind: EventKind
    description: str
    confidence: Confidence

class Characterization(BaseModel):
    duration_estimate_seconds: float = Field(gt=0, description="Estimated video duration; not independently verified")
    coverage: Literal["complete_estimated","partial","uncertain"]
    summary: str
    initial_promise: str
    hook_assessment: str
    payoff_assessment: str
    technical_explanation_style: str
    editing_observations: str
    audio_observations: str
    narrative_beats: list[Beat]
    notable_events: list[Event]
    limitations: list[str]

    @model_validator(mode="after")
    def validate_timeline(self):
        last = 0.0
        for beat in self.narrative_beats:
            if beat.start_seconds < last - 0.001 or beat.end_seconds <= beat.start_seconds:
                raise ValueError("Beats must be ordered, positive-duration and non-overlapping")
            if beat.end_seconds > self.duration_estimate_seconds + 5:
                raise ValueError("Beat ends beyond estimated video duration")
            last = beat.end_seconds
        last_event = -1.0
        for event in self.notable_events:
            if event.seconds < last_event or event.seconds > self.duration_estimate_seconds + 5:
                raise ValueError("Event timestamp out of bounds or out of order")
            last_event = event.seconds
        if self.coverage == "complete_estimated":
            if not self.narrative_beats or self.narrative_beats[0].start_seconds > 5 or last < self.duration_estimate_seconds - 5:
                raise ValueError("Complete coverage requires beginning and ending timestamps")
            for left, right in zip(self.narrative_beats, self.narrative_beats[1:]):
                if right.start_seconds - left.end_seconds > 5:
                    raise ValueError("Complete coverage must not contain major timeline gaps")
        return self
