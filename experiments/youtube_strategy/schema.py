import re
from typing import Literal
from pydantic import BaseModel, Field, model_validator

BeatKind = Literal["hook","setup","problem","plan","exploration","explanation","build","test","setback","revision","payoff","reflection","promotion","other","unknown"]
EventKind = Literal["promise","question","answer","setback","reveal","humor","music_change","silence","cta","sponsor","other"]
Confidence = Literal["high","medium","low"]

class TimelineValidationError(ValueError):
    """Safe, static validation reason; never contains generated text."""

def parse_timecode(value: str) -> int:
    match = re.fullmatch(r"([0-9]{2,}):([0-5][0-9])", value)
    if not match:
        raise TimelineValidationError("invalid_timecode_format")
    return int(match[1]) * 60 + int(match[2])

def format_timecode(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"

class BeatEvidence(BaseModel):
    kind: BeatKind
    description: str = Field(description="Concise original paraphrase of what changes in the story")
    visual_evidence: str = Field(description="Observable visuals, or unknown")
    audio_evidence: str = Field(description="Observable audio, or unknown; no transcript reproduction")
    confidence: Confidence

class EventEvidence(BaseModel):
    kind: EventKind
    description: str
    confidence: Confidence

class TimecodedBeat(BeatEvidence):
    start_timecode: str = Field(description="Absolute video playback time in MM:SS, e.g. 02:05")
    end_timecode: str = Field(description="Absolute video playback time in MM:SS, e.g. 02:30")

class TimecodedEvent(EventEvidence):
    timecode: str = Field(description="Absolute video playback time in MM:SS, e.g. 02:12")

class Beat(TimecodedBeat):
    start_seconds: int = Field(ge=0, strict=True)
    end_seconds: int = Field(gt=0, strict=True)

class Event(TimecodedEvent):
    seconds: int = Field(ge=0, strict=True)

class Narrative(BaseModel):
    coverage: Literal["complete_estimated","partial","uncertain"]
    summary: str
    initial_promise: str
    hook_assessment: str
    payoff_assessment: str
    technical_explanation_style: str
    editing_observations: str
    audio_observations: str
    limitations: list[str]

class TimecodedCharacterization(Narrative):
    """Model response only. The model does not supply the runtime or numeric seconds."""
    narrative_beats: list[TimecodedBeat]
    notable_events: list[TimecodedEvent]

class Characterization(Narrative):
    """Stored analysis: runtime is externally supplied, seconds are programmatically derived."""
    duration_seconds: int = Field(gt=0, strict=True)
    narrative_beats: list[Beat]
    notable_events: list[Event]

    @model_validator(mode="after")
    def validate_timeline(self):
        last = 0
        for beat in self.narrative_beats:
            if (parse_timecode(beat.start_timecode) != beat.start_seconds or
                    parse_timecode(beat.end_timecode) != beat.end_seconds):
                raise TimelineValidationError("timecode_seconds_mismatch")
            if beat.end_seconds > self.duration_seconds:
                raise TimelineValidationError("beat_outside_verified_duration")
            if beat.start_seconds < last or beat.end_seconds <= beat.start_seconds:
                raise TimelineValidationError("beats_out_of_order_or_overlapping")
            if self.coverage == "complete_estimated" and beat.start_seconds != last:
                raise TimelineValidationError("complete_coverage_has_gap")
            last = beat.end_seconds
        last_event = -1
        for event in self.notable_events:
            if parse_timecode(event.timecode) != event.seconds:
                raise TimelineValidationError("timecode_seconds_mismatch")
            if event.seconds > self.duration_seconds:
                raise TimelineValidationError("event_outside_verified_duration")
            if event.seconds < last_event:
                raise TimelineValidationError("events_out_of_order")
            last_event = event.seconds
        if self.coverage == "complete_estimated" and (
            not self.narrative_beats or last != self.duration_seconds
        ):
            raise TimelineValidationError("complete_coverage_missing_endpoint")
        return self

def normalize(response: TimecodedCharacterization, duration_seconds: int) -> Characterization:
    """Preserve model timecodes; never stretch, clamp, or reinterpret an out-of-range timeline."""
    raw = response.model_dump()
    raw["duration_seconds"] = duration_seconds
    for beat in raw["narrative_beats"]:
        beat["start_seconds"] = parse_timecode(beat["start_timecode"])
        beat["end_seconds"] = parse_timecode(beat["end_timecode"])
    for event in raw["notable_events"]:
        event["seconds"] = parse_timecode(event["timecode"])
    return Characterization.model_validate(raw)
