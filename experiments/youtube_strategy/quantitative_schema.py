"""Model-derived estimates and deterministic aggregation; never a transcript archive."""
from typing import Literal
from pydantic import BaseModel, Field

WINDOW_SECONDS = 30
Confidence = Literal["high", "medium", "low", "unavailable"]

class QuantitativeValidationError(ValueError):
    """Only static, safe validation reason strings."""

class Window(BaseModel):
    index: int = Field(ge=0, strict=True, description="Zero-based window index from the supplied grid")
    confidence: Confidence

class AudioWindow(Window):
    word_count_estimate: int | None = Field(ge=0, strict=True, description="Estimated number of intelligible spoken words, null if unavailable")
    speech_seconds_estimate: int | None = Field(ge=0, strict=True)
    music_without_speech_seconds_estimate: int | None = Field(ge=0, strict=True)
    quiet_seconds_estimate: int | None = Field(ge=0, strict=True)

class VisualWindow(Window):
    presenter_to_camera_seconds_estimate: int | None = Field(ge=0, strict=True)
    hands_on_build_seconds_estimate: int | None = Field(ge=0, strict=True)
    prototype_demo_seconds_estimate: int | None = Field(ge=0, strict=True)
    technical_visual_seconds_estimate: int | None = Field(ge=0, strict=True)
    graphics_text_seconds_estimate: int | None = Field(ge=0, strict=True)
    successful_demo_seconds_estimate: int | None = Field(ge=0, strict=True, description="Subset of prototype demo duration")
    sampled_visual_changes_estimate: int | None = Field(ge=0, strict=True, description="Estimated changes between adjacent sampled frames within this window; not actual cuts")

class AudioResponse(BaseModel):
    word_count_basis: Literal["transcript_and_audio","transcript_only","audio_only","uncertain","unavailable"]
    windows: list[AudioWindow]
    limitations: list[str]

class VisualResponse(BaseModel):
    windows: list[VisualWindow]
    limitations: list[str]

AUDIO_METRICS = (
    "word_count_estimate", "speech_seconds_estimate", "music_without_speech_seconds_estimate",
    "quiet_seconds_estimate",
)
VISUAL_PARTITION_METRICS = (
    "presenter_to_camera_seconds_estimate", "hands_on_build_seconds_estimate",
    "prototype_demo_seconds_estimate", "technical_visual_seconds_estimate",
    "graphics_text_seconds_estimate",
)
VISUAL_METRICS = VISUAL_PARTITION_METRICS + (
    "successful_demo_seconds_estimate", "sampled_visual_changes_estimate",
)
MODELS = {"audio": AudioResponse, "visual": VisualResponse}

def window_grid(duration: int) -> list[tuple[int,int]]:
    if type(duration) is not int or duration <= 0:
        raise QuantitativeValidationError("invalid_verified_duration")
    return [(start, min(start + WINDOW_SECONDS, duration)) for start in range(0, duration, WINDOW_SECONDS)]

def rate(numerator: int, seconds: int) -> float | None:
    return round(numerator * 60 / seconds, 2) if seconds else None

def share(numerator: int, seconds: int) -> float | None:
    return round(numerator * 100 / seconds, 2) if seconds else None

def normalize_quantitative(profile: str, result: AudioResponse | VisualResponse, duration: int) -> dict:
    """Anchor all bins to verified runtime; missing bins remain unknown, never imputed."""
    grid = window_grid(duration)
    found = {}
    for raw in result.windows:
        if raw.index >= len(grid) or raw.index in found:
            raise QuantitativeValidationError("duplicate_or_out_of_range_window")
        found[raw.index] = raw
    metrics = AUDIO_METRICS if profile == "audio" else VISUAL_METRICS
    rows = []
    observed_seconds = 0
    totals = dict.fromkeys(metrics, 0)
    residual_key = "other_sound_seconds_estimate" if profile == "audio" else "other_visual_seconds_estimate"
    totals[residual_key] = 0
    for i,(start,end) in enumerate(grid):
        n = end-start
        raw = found.get(i)
        row = {"index":i,"start_seconds":start,"end_seconds":end,"window_seconds":n}
        if raw is None or raw.confidence == "unavailable":
            if raw is not None and any(getattr(raw,key) is not None for key in metrics):
                raise QuantitativeValidationError("unavailable_window_has_values")
            row.update(confidence="unavailable", **dict.fromkeys(metrics + (residual_key,),None))
            if profile == "audio":
                row.update(words_per_video_minute_estimate=None, words_per_speaking_minute_estimate=None)
            rows.append(row)
            continue
        values = {key:getattr(raw,key) for key in metrics}
        if any(value is None for value in values.values()):
            # Partial metrics are not treated as a complete time partition.
            raise QuantitativeValidationError("observed_window_missing_values")
        if profile == "audio":
            words, speech, music, quiet = (values[key] for key in AUDIO_METRICS)
            if speech == 0 and words != 0:
                raise QuantitativeValidationError("words_with_zero_speech")
            accounted = speech + music + quiet
        else:
            accounted = sum(values[key] for key in VISUAL_PARTITION_METRICS)
            if values["successful_demo_seconds_estimate"] > values["prototype_demo_seconds_estimate"]:
                raise QuantitativeValidationError("successful_demo_exceeds_all_demos")
            if values["sampled_visual_changes_estimate"] > max(n-1,0):
                raise QuantitativeValidationError("visual_changes_exceed_1fps_bound")
        if accounted > n:
            raise QuantitativeValidationError("estimated_time_partition_exceeds_window")
        observed_seconds += n
        values[residual_key] = n-accounted
        row.update(confidence=raw.confidence, **values)
        for key,value in values.items(): totals[key] += value
        if profile == "audio":
            row.update(words_per_video_minute_estimate=rate(words,n),
                       words_per_speaking_minute_estimate=rate(words,speech))
        rows.append(row)
    if not observed_seconds:
        raise QuantitativeValidationError("no_observed_windows")
    summary = {
        "runtime_seconds":duration,"observed_window_seconds":observed_seconds,
        "coverage_pct":share(observed_seconds,duration),
        "coverage":"complete_estimated" if observed_seconds == duration else "partial_estimated",
        **totals,
    }
    warnings = []
    if profile == "audio":
        words = totals["word_count_estimate"]
        speech = totals["speech_seconds_estimate"]
        if result.word_count_basis == "unavailable":
            raise QuantitativeValidationError("word_count_source_unavailable")
        summary.update(
            word_count_basis=result.word_count_basis,
            words_per_observed_video_minute_estimate=rate(words,observed_seconds),
            words_per_full_video_minute_estimate=rate(words,duration) if observed_seconds==duration else None,
            words_per_speaking_minute_estimate=rate(words,speech),
            speech_pct_of_observed_time_estimate=share(speech,observed_seconds),
            music_without_speech_pct_of_observed_time_estimate=share(totals["music_without_speech_seconds_estimate"],observed_seconds),
            quiet_pct_of_observed_time_estimate=share(totals["quiet_seconds_estimate"],observed_seconds),
        )
        if any((row.get("words_per_speaking_minute_estimate") or 0)>350 for row in rows):
            warnings.append("one_or_more_windows_above_350_estimated_spoken_wpm_spot_check")
        if result.word_count_basis in {"audio_only","uncertain"}:
            warnings.append("transcript_basis_not_confirmed")
    else:
        summary["visual_pct_of_observed_time_estimate"] = {
            key.removesuffix("_seconds_estimate"):share(totals[key],observed_seconds)
            for key in VISUAL_PARTITION_METRICS + (residual_key,)
        }
        summary["successful_demo_pct_of_observed_time_estimate"]=share(totals["successful_demo_seconds_estimate"],observed_seconds)
        summary["sampled_visual_changes_per_observed_minute_estimate"]=rate(totals["sampled_visual_changes_estimate"],observed_seconds)
    return {"summary":summary,"windows":rows,"warnings":warnings,"limitations":result.limitations}
