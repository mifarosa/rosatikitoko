"""Validation of everything the browser sends. Values end up in ffmpeg filters, so nothing is free-form."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .captions.fonts import DEFAULT_FONT, FONTS

Unit = Annotated[float, Field(ge=0, le=1)]
Seconds = Annotated[float, Field(ge=0, le=200000)]
Colour = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
Plate = Annotated[str, Field(pattern=r"^(#[0-9A-Fa-f]{6})?$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, allow_inf_nan=False)


class Fill(Model):
    x: Unit = 0.5
    y: Unit = 0.5
    zoom: float = Field(1.0, ge=1, le=4)


class Fit(Model):
    zoom: float = Field(1.0, ge=1, le=4)
    bg: Literal["blur", "black"] = "blur"


class Cam(Model):
    x: Unit
    y: Unit
    w: float = Field(ge=0.05, le=1)


class Split(Model):
    ratio: float = Field(0.36, ge=0.2, le=0.7)
    cam_first: bool = True
    cam: Cam
    game: Fill


class Layout(Model):
    mode: Literal["fill", "track", "split", "fit"] = "fill"
    fill: Fill
    fit: Fit
    split: Split


class Captions(Model):
    on: bool = True
    preset: str = Field("vurgu", max_length=40)
    mode: Literal["highlight", "box", "word", "reveal", "line"] = "highlight"
    font: str = DEFAULT_FONT
    size: float = Field(78, ge=24, le=200)
    upper: bool = True
    color: Colour = "#FFFFFF"
    active: Colour = "#FFD400"
    outline: Colour = "#000000"
    outline_w: float = Field(9, ge=0, le=24)
    shadow: float = Field(3, ge=0, le=20)
    plate: Plate = ""
    max_words: int = Field(4, ge=1, le=12)
    max_lines: int = Field(2, ge=1, le=3)
    pop: bool = True
    y: Unit = 0.68

    @model_validator(mode="after")
    def known_font(self) -> Captions:
        if self.font not in FONTS:
            self.font = DEFAULT_FONT
        return self


class Title(Model):
    on: bool = False
    text: str = Field("", max_length=300)
    y: Unit = 0.17
    size: float = Field(58, ge=24, le=140)
    color: Colour = "#000000"
    plate: Plate = "#FFFFFF"
    seconds: float = Field(0, ge=0, le=600)


class Handle(Model):
    on: bool = False
    text: str = Field("", max_length=60)
    y: Unit = 0.885


class Audio(Model):
    normalize: bool = True
    gain: float = Field(0, ge=-30, le=20)
    censor: Literal["off", "mute", "bleep"] = "off"


class Edit(Model):
    start: Seconds = Field(alias="in")
    out: Seconds
    cuts: list[tuple[Seconds, Seconds]] = Field(default_factory=list, max_length=400)
    speed: float = Field(1.0, ge=0.5, le=2.0)
    layout: Layout
    captions: Captions
    title: Title
    handle: Handle
    audio: Audio

    @model_validator(mode="after")
    def ordered(self) -> Edit:
        if self.out - self.start < 0.2:
            raise ValueError("Kesit çok kısa.")
        return self

    def as_dict(self) -> dict:
        data = self.model_dump(by_alias=True)
        data["cuts"] = [list(c) for c in data["cuts"]]
        return data


class WordIn(Model):
    id: int = Field(ge=0)
    s: Seconds
    e: Seconds
    w: str = Field(max_length=120)
    hide: bool | None = None
    br: bool | None = None
    bleep: bool | None = None


class Post(Model):
    caption: str = Field("", max_length=2200)
    hashtags: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=30)


class NewProject(Model):
    input: str = Field(min_length=1, max_length=4000)


class NewClip(Model):
    start: Seconds
    end: Seconds
    title: str = Field("", max_length=300)

    @model_validator(mode="after")
    def length(self) -> NewClip:
        if self.end - self.start < 1:
            raise ValueError("Kesit en az 1 saniye olmalı.")
        if self.end - self.start > 900:
            raise ValueError("Kesit en fazla 15 dakika olabilir.")
        return self


class ClipPatch(Model):
    name: str | None = Field(None, max_length=200)
    edit: Edit | None = None
    words: list[WordIn] | None = Field(None, max_length=20000)
    post: Post | None = None


class Speech(Model):
    language: str = Field("", pattern="^([a-z]{2,3}|auto)?$")


class CaptionPreview(Model):
    edit: Edit
    words: list[WordIn] = Field(max_length=20000)


class SettingsPatch(Model):
    whisper_model: Literal["large-v3-turbo", "medium", "small", "base"] | None = None
    language: Literal["tr", "en", "de", "fr", "es", "ar", "az", "ru", "auto"] | None = None
    max_height: Literal[1080, 1440, 2160] | None = None
    handle: str | None = Field(None, max_length=60)
    encoder: Literal["auto", "libx264"] | None = None
    cookies_browser: Literal["", "chrome", "safari", "firefox", "edge", "brave", "opera"] | None = None
    anthropic_api_key: str | None = Field(None, max_length=300)
    claude_model: Literal["claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"] | None = None
