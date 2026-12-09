"""Real-time call co-pilot analysis (v1.1.0, enterprise live mode).

Technical boundary (also in README): WeChat voice/video calls run on
WeChat's own call channel. The iLink bot receives no call audio and
cannot monitor a call by itself. Two supported paths:

1. Live co-pilot: during a call the user explicitly starts local
   capture on their own device (microphone + speaker loopback, start
   and stop pressed by the user). Audio frames are fed to this plugin
   (see AudioSource; FileAudioSource reads frames a local recorder
   appends to a file/pipe). Streaming transcription produces rolling
   subtitle summaries pushed to WeChat, highlights for keywords and
   money/date/commitment mentions, and instant action-item drafts.
   When the call ends, structured notes (conclusions, action items,
   key numbers, emotion trend) are pushed to WeChat.
2. Recording analysis: the user sends a call recording file to the
   bot; it is transcribed (long recordings segmented) and turned
   into the same notes.

Compliance hard lines: only calls the user personally takes part in;
capture starts only after the user confirms the other party's
consent in WeChat (the plugin supplies a consent script and records
the confirmation); no covert listening, no third-party interception,
no audio outside the user-started window. Recordings and transcripts
are stored locally, encrypted at rest (PBKDF2 + AES via the vault
crypto), exportable and deletable in one command. Users must follow
local recording-consent law.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import time
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..provider import ProviderError
from . import office
from .privacy import EncryptedStore, VaultCryptoError

CONSENT_SCRIPT = (
    "开始陪跑前，先征求对方同意，你可以这样说："
    "「这次通话我想开个 AI 助手帮我记要点和待办，会本地转写成纪要，你介意吗？」\n"
    "对方同意后，回复「通话陪跑 确认」我就开始采集；不同意就回复「通话陪跑 取消」。"
    "未确认前我不会采集任何音频。录音与转写只存在你本地加密保存，可随时删除。"
    "请遵守当地录音法规，只分析你本人参与的通话。"
)

LEGAL_NOTE = ("合规提示：只分析你本人参与的通话；采集前请征得对方同意；"
              "不做隐蔽监听或第三方通话拦截；请遵守当地录音法规。")

NO_ASR_MSG = ("录音转写需要语音模型：请在 Muse 里用 hook 驱动运行，"
              "或为守护进程配置 LLM_API_KEY（OpenAI 兼容转写接口）后再试。"
              "没有语音模型时我不会假装转写。")


class CallError(Exception):
    pass


# ------------------------------------------------------------------ segments

@dataclass
class Segment:
    seq: int
    start: float
    end: float
    text: str
    speaker: str = ""
    confidence: float = 1.0

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class Highlight:
    kind: str            # keyword | money | date | commitment | action
    text: str
    segment_seq: int
    detail: str = ""


@dataclass
class CallNotes:
    note_id: str
    created_at: float
    duration: float
    conclusions: list[str]
    actions: list[dict]
    key_numbers: list[str]
    emotion_trend: str
    highlights: list[dict]
    transcript: str
    mode: str = "recording"      # live | recording
    consent_confirmed: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "CallNotes":
        return cls(
            note_id=str(d.get("note_id", "")),
            created_at=float(d.get("created_at", 0.0)),
            duration=float(d.get("duration", 0.0)),
            conclusions=list(d.get("conclusions", [])),
            actions=list(d.get("actions", [])),
            key_numbers=list(d.get("key_numbers", [])),
            emotion_trend=str(d.get("emotion_trend", "")),
            highlights=list(d.get("highlights", [])),
            transcript=str(d.get("transcript", "")),
            mode=str(d.get("mode", "recording")),
            consent_confirmed=bool(d.get("consent_confirmed", False)),
        )

    def render(self, with_transcript: bool = False) -> str:
        lines = [f"【通话纪要】时长 {self.duration:.0f} 秒"
                 f"（{'实时陪跑' if self.mode == 'live' else '录音分析'}）"]
        lines.append("结论：" + ("；".join(self.conclusions)
                                 if self.conclusions else "（未识别到明确结论）"))
        if self.actions:
            lines.append("行动项：")
            for a in self.actions:
                dl = f"（截止 {a['deadline']}）" if a.get("deadline") else ""
                lines.append(f"- {a.get('owner', '待定')}：{a.get('task', '')}{dl}")
        else:
            lines.append("行动项：（无）")
        lines.append("关键数字：" + ("、".join(self.key_numbers)
                                     if self.key_numbers else "（无）"))
        lines.append(f"情绪走向：{self.emotion_trend}")
        if with_transcript:
            lines.append("\n转写全文：\n" + self.transcript)
        return "\n".join(lines)


# --------------------------------------------------------------- transcribers

class Transcriber:
    """Streaming + file transcription interface."""

    name = "none"

    def available(self) -> bool:
        return False

    def transcribe_chunk(self, audio: bytes, seq: int,
                         offset: float) -> Segment | None:
        raise CallError(NO_ASR_MSG)

    def transcribe_file(self, audio: bytes, filename: str = "") -> list[Segment]:
        raise CallError(NO_ASR_MSG)


SYNTH_MAGIC = b"SYNTHFILE:"
SYNTH_CHUNK_MAGIC = b"SYNTH:"


def synthesize_audio(lines: list[tuple[float, float, str, str]]) -> bytes:
    """Build a synthetic recording (tests/demo): start|end|speaker|text."""
    body = "\n".join(f"{s}|{e}|{sp}|{t}" for s, e, sp, t in lines)
    return SYNTH_MAGIC + body.encode("utf-8")


def synthesize_chunk(start: float, end: float, speaker: str, text: str) -> bytes:
    return SYNTH_CHUNK_MAGIC + f"{start}|{end}|{speaker}|{text}".encode("utf-8")


def synthesize_wav(seconds: float, sample_rate: int = 16000) -> bytes:
    """A real silent WAV of the given length (segmentation tests)."""
    frames = int(seconds * sample_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


class MockTranscriber(Transcriber):
    """Deterministic transcriber for synthetic audio (tests and demo).

    Synthetic chunks/files embed their ground-truth text (see
    synthesize_*), so latency and analysis can be measured end to end
    without a speech model. Real audio returns an explicit degradation
    error instead of pretending to transcribe.
    """

    name = "mock-synthetic"

    def available(self) -> bool:
        return True

    def transcribe_chunk(self, audio: bytes, seq: int,
                         offset: float) -> Segment | None:
        if not audio.startswith(SYNTH_CHUNK_MAGIC):
            raise CallError(NO_ASR_MSG)
        raw = audio[len(SYNTH_CHUNK_MAGIC):].decode("utf-8", "replace")
        parts = raw.split("|", 3)
        if len(parts) < 4:
            return None
        start, end = float(parts[0]), float(parts[1])
        return Segment(seq=seq, start=offset + start, end=offset + end,
                       text=parts[3].strip(), speaker=parts[2].strip())

    def transcribe_file(self, audio: bytes, filename: str = "") -> list[Segment]:
        if not audio.startswith(SYNTH_MAGIC):
            raise CallError(NO_ASR_MSG)
        body = audio[len(SYNTH_MAGIC):].decode("utf-8", "replace")
        out = []
        for i, line in enumerate(body.splitlines()):
            parts = line.split("|", 3)
            if len(parts) < 4 or not parts[3].strip():
                continue
            out.append(Segment(seq=i, start=float(parts[0]),
                               end=float(parts[1]), text=parts[3].strip(),
                               speaker=parts[2].strip()))
        return out


class ProviderTranscriber(Transcriber):
    """OpenAI-compatible speech transcription through a Provider."""

    name = "provider"

    def __init__(self, provider):
        self.provider = provider

    def available(self) -> bool:
        return bool(self.provider and self.provider.available())

    def transcribe_chunk(self, audio: bytes, seq: int,
                         offset: float) -> Segment | None:
        if not self.available():
            raise CallError(NO_ASR_MSG)
        try:
            segs = self.provider.transcribe(audio, "chunk.wav")
        except ProviderError as e:
            raise CallError(str(e))
        if not segs:
            return None
        first = segs[0]
        return Segment(seq=seq, start=offset + float(first.get("start", 0.0)),
                       end=offset + float(first.get("end", 0.0)),
                       text=str(first.get("text", "")).strip(),
                       speaker=str(first.get("speaker", "")))

    def transcribe_file(self, audio: bytes, filename: str = "") -> list[Segment]:
        if not self.available():
            raise CallError(NO_ASR_MSG)
        try:
            segs = self.provider.transcribe(audio, filename or "audio.wav")
        except ProviderError as e:
            raise CallError(str(e))
        return [Segment(seq=i, start=float(s.get("start", 0.0)),
                        end=float(s.get("end", 0.0)),
                        text=str(s.get("text", "")).strip(),
                        speaker=str(s.get("speaker", "")))
                for i, s in enumerate(segs) if str(s.get("text", "")).strip()]


def default_transcriber(provider=None) -> Transcriber:
    if provider is not None and provider.available():
        return ProviderTranscriber(provider)
    return MockTranscriber()


# --------------------------------------------------------------- segmentation

def wav_duration(audio: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(audio), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate())
    except (wave.Error, EOFError, ZeroDivisionError):
        return None


def segment_audio(audio: bytes, max_segment_seconds: float = 300.0,
                  assumed_bytes_per_second: int = 32000
                  ) -> list[tuple[float, bytes]]:
    """Split a recording into (offset_seconds, chunk) windows.

    WAV files split on frame boundaries; synthetic files split on
    their embedded timeline; anything else splits on a documented
    byte-rate estimate (16 kHz 16-bit mono = 32 KB/s).
    """
    if max_segment_seconds <= 0:
        raise CallError("max_segment_seconds must be positive")
    if audio.startswith(SYNTH_MAGIC):
        body = audio[len(SYNTH_MAGIC):].decode("utf-8", "replace")
        groups: dict[int, list[str]] = {}
        for line in body.splitlines():
            parts = line.split("|", 3)
            if len(parts) < 4:
                continue
            start = float(parts[0])
            groups.setdefault(int(start // max_segment_seconds), []).append(line)
        return [(idx * max_segment_seconds,
                 SYNTH_MAGIC + "\n".join(lines).encode("utf-8"))
                for idx, lines in sorted(groups.items())]
    duration = wav_duration(audio)
    if duration is not None:
        if duration <= max_segment_seconds:
            return [(0.0, audio)]
        out = []
        with wave.open(io.BytesIO(audio), "rb") as wf:
            params = wf.getparams()
            rate = wf.getframerate()
            frames_per = int(max_segment_seconds * rate)
            offset = 0.0
            while True:
                frames = wf.readframes(frames_per)
                if not frames:
                    break
                buf = io.BytesIO()
                with wave.open(buf, "wb") as part:
                    part.setparams(params)
                    part.writeframes(frames)
                out.append((offset, buf.getvalue()))
                offset += len(frames) / (rate * params.sampwidth * params.nchannels)
        return out
    window = int(max_segment_seconds * assumed_bytes_per_second)
    return [(i * max_segment_seconds, audio[i * window:(i + 1) * window])
            for i in range(max(1, (len(audio) + window - 1) // window))]


def merge_segments(segments: list[Segment]) -> list[Segment]:
    """Sort, renumber, and trim text duplicated across segment seams."""
    ordered = sorted(segments, key=lambda s: (s.start, s.seq))
    out: list[Segment] = []
    for seg in ordered:
        text = seg.text.strip()
        if not text:
            continue
        if out:
            prev = out[-1].text
            # Drop a leading repeat of the previous segment's tail.
            for cut in range(min(len(prev), len(text)), 3, -1):
                if prev.endswith(text[:cut]):
                    text = text[cut:].strip()
                    break
            if not text:
                continue
        out.append(Segment(seq=len(out), start=seg.start, end=seg.end,
                           text=text, speaker=seg.speaker,
                           confidence=seg.confidence))
    return out


# ---------------------------------------------------------- incremental analysis

DEFAULT_KEYWORDS = ("合同", "报价", "付款", "交付", "截止", "风险", "投诉",
                    "退款", "签约", "预算", "排期", "上线")

_MONEY_RE = re.compile(
    r"(?:¥|￥|人民币|CNY|RMB)?\s*"
    r"(\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(万元|万|亿元|亿|元|块钱|块|美元|USD|美金)")
_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
_CN_MONEY_RE = re.compile(
    r"([零一二两三四五六七八九十百千万亿点]+)\s*(万元|万|亿元|亿|元|块钱|块)")
_DATE_RES = (
    re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}"),
    re.compile(r"\d{1,2}月\d{1,2}[日号]"),
    re.compile(r"(今天|明天|后天|大后天|下周[一二三四五六日天]|本周[一二三四五六日天]|月底|下个月|下周|周[一二三四五六日天])"),
    re.compile(r"\d{1,2}[:：]\d{2}"),
)
_COMMITMENT_PATTERNS = (
    "我保证", "我承诺", "我答应", "一定", "肯定", "包在我身上", "没问题",
    "放心", "准时", "说到做到", "我负责到底",
)
_ACTION_HINTS = ("我来", "我去", "我负责", "你负责", "记得", "别忘了",
                 "麻烦你", "需要你", "请你", "回头", "稍后发", "发给我")
_CONCLUSION_HINTS = ("决定", "结论", "就这么定", "同意", "通过", "确认",
                     "定下来", "按这个", "没意见")
_POS_WORDS = ("好", "不错", "满意", "开心", "感谢", "顺利", "同意", "认可",
              "期待", "放心", "没问题", "很棒", "支持")
_NEG_WORDS = ("不行", "不满", "生气", "失望", "担心", "风险", "问题", "拒绝",
              "投诉", "退款", "延期", "压力", "麻烦", "糟糕", "反对")


def _cn_number(text: str) -> float | None:
    """Parse a simple Chinese numeral (三万五 / 十二 / 二十万)."""
    if not text or any(c not in _CN_DIGITS and c not in "十百千万亿点"
                       for c in text):
        return None
    total, section, number = 0.0, 0.0, 0.0
    units = {"十": 10, "百": 100, "千": 1000}
    for ch in text:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
        elif ch in units:
            section += (number or 1) * units[ch]
            number = 0.0
        elif ch == "万":
            section = (section + number) * 10000
            total += section
            section, number = 0.0, 0.0
        elif ch == "亿":
            section = (section + number) * 100000000
            total += section
            section, number = 0.0, 0.0
        elif ch == "点":
            return None  # decimals in Chinese numerals: keep literal only
    return total + section + number


def extract_money(text: str) -> list[str]:
    out: list[str] = []
    seen: set = set()
    for m in _MONEY_RE.finditer(text or ""):
        raw = m.group(0).strip()
        num = m.group(1).replace(",", "")
        unit = m.group(2)
        try:
            value = float(num)
        except ValueError:
            continue
        if unit in ("万", "万元"):
            value *= 10000
        elif unit in ("亿", "亿元"):
            value *= 100000000
        label = f"¥{value:,.0f}" if unit not in ("美元", "USD", "美金") \
            else f"${value:,.0f}"
        key = (raw, label)
        if key not in seen:
            seen.add(key)
            out.append(f"{raw}（{label}）" if raw != label else label)
    for m in _CN_MONEY_RE.finditer(text or ""):
        raw = m.group(0).strip()
        value = _cn_number(m.group(1))
        if value is None:
            continue
        unit = m.group(2)
        if unit in ("万", "万元") and value < 10000:
            value *= 10000
        elif unit in ("亿", "亿元") and value < 100000000:
            value *= 100000000
        label = f"¥{value:,.0f}"
        key = (raw, label)
        if key not in seen:
            seen.add(key)
            out.append(f"{raw}（{label}）")
    return out


def extract_dates(text: str) -> list[str]:
    out: list[str] = []
    for pat in _DATE_RES:
        for m in pat.finditer(text or ""):
            token = m.group(0)
            if token not in out:
                out.append(token)
    return out


def emotion_score(text: str) -> int:
    score = 0
    for w in _POS_WORDS:
        score += (text or "").count(w)
    for w in _NEG_WORDS:
        score -= (text or "").count(w)
    return score


def emotion_label(score: int) -> str:
    if score >= 3:
        return "积极"
    if score >= 1:
        return "偏积极"
    if score <= -3:
        return "紧张"
    if score <= -1:
        return "偏消极"
    return "平稳"


class IncrementalAnalyzer:
    """Streaming highlights + action drafts over transcript segments."""

    def __init__(self, keywords: list[str] | None = None):
        self.keywords = list(keywords) if keywords else list(DEFAULT_KEYWORDS)
        self.segments: list[Segment] = []
        self.highlights: list[Highlight] = []
        self.actions: list[dict] = []
        self._emotion_scores: list[int] = []

    def set_keywords(self, keywords: list[str]) -> None:
        self.keywords = [k for k in keywords if k]

    def feed(self, segment: Segment) -> list[Highlight]:
        self.segments.append(segment)
        self._emotion_scores.append(emotion_score(segment.text))
        fresh: list[Highlight] = []
        for kw in self.keywords:
            if kw and kw in segment.text:
                fresh.append(Highlight("keyword", kw, segment.seq,
                                       f"命中关键词「{kw}」"))
        for money in extract_money(segment.text):
            fresh.append(Highlight("money", money, segment.seq, "金额提醒"))
        for date in extract_dates(segment.text):
            fresh.append(Highlight("date", date, segment.seq, "时间提醒"))
        for pat in _COMMITMENT_PATTERNS:
            if pat in segment.text:
                fresh.append(Highlight("commitment", pat, segment.seq,
                                       "承诺类表述"))
                break
        drafts = office.extract_actions(segment.text)
        if not drafts and any(h in segment.text for h in _ACTION_HINTS):
            owner = "我" if segment.speaker in ("我", "me", "self") else "对方"
            drafts = [{"owner": owner, "task": segment.text.strip(),
                       "deadline": (extract_dates(segment.text) or [""])[0]}]
        for d in drafts:
            self.actions.append(d)
            fresh.append(Highlight("action", d.get("task", ""), segment.seq,
                                   f"行动项草稿：{d.get('owner', '')}"))
        self.highlights.extend(fresh)
        return fresh

    def emotion_trend(self) -> str:
        if not self._emotion_scores:
            return "平稳（无足够样本）"
        half = max(1, len(self._emotion_scores) // 2)
        first = sum(self._emotion_scores[:half]) / half
        rest = self._emotion_scores[half:] or self._emotion_scores[-1:]
        second = sum(rest) / len(rest)
        overall = emotion_label(round(sum(self._emotion_scores) /
                                      len(self._emotion_scores)))
        if second - first >= 1.0:
            trend = "逐渐升温"
        elif first - second >= 1.0:
            trend = "逐渐走低"
        else:
            trend = "整体平稳"
        return f"{trend}（整体{overall}）"

    def rolling_summary(self, last_n: int = 3) -> str:
        recent = self.segments[-last_n:]
        if not recent:
            return "（暂无转写内容）"
        lines = []
        for s in recent:
            who = f"{s.speaker}：" if s.speaker else ""
            lines.append(f"[{s.start:.0f}s] {who}{s.text}")
        fresh = [h for h in self.highlights
                 if h.segment_seq >= (recent[0].seq if recent else 0)]
        if fresh:
            lines.append("提醒：" + "；".join(
                f"{h.detail} {h.text}" for h in fresh[-5:]))
        return "\n".join(lines)

    def build_notes(self, mode: str = "live",
                    consent_confirmed: bool = False,
                    clock=time.time) -> CallNotes:
        merged = merge_segments(self.segments)
        conclusions = []
        for s in merged:
            if any(h in s.text for h in _CONCLUSION_HINTS):
                conclusions.append(s.text.strip())
        if not conclusions and merged:
            conclusions = [merged[-1].text.strip()]
        numbers: list[str] = []
        for s in merged:
            for item in extract_money(s.text) + extract_dates(s.text):
                if item not in numbers:
                    numbers.append(item)
        transcript = "\n".join(
            (f"{s.speaker}：{s.text}" if s.speaker else s.text) for s in merged)
        duration = max((s.end for s in merged), default=0.0)
        digest = hashlib.sha256(transcript.encode("utf-8")).hexdigest()[:8]
        return CallNotes(
            note_id=f"call-{int(clock())}-{digest}",
            created_at=clock(), duration=duration,
            conclusions=conclusions[:5], actions=list(self.actions),
            key_numbers=numbers, emotion_trend=self.emotion_trend(),
            highlights=[asdict(h) for h in self.highlights],
            transcript=transcript, mode=mode,
            consent_confirmed=consent_confirmed)


# ------------------------------------------------------------- capture session

class CaptureSession:
    """Consent-gated capture state machine.

    States: idle -> awaiting_consent -> recording <-> paused -> stopped.
    Audio fed outside `recording` is rejected and counted, which makes
    the zero-capture guarantee directly assertable.
    """

    def __init__(self, transcriber: Transcriber | None = None,
                 analyzer: IncrementalAnalyzer | None = None,
                 clock=time.time):
        self.transcriber = transcriber or MockTranscriber()
        self.analyzer = analyzer or IncrementalAnalyzer()
        self.state = "idle"
        self.consent_confirmed = False
        self.frames_accepted = 0
        self.frames_rejected = 0
        self._seq = 0
        self._offset = 0.0
        self._clock = clock
        self.started_at = 0.0

    def request_start(self) -> str:
        if self.state in ("recording", "paused"):
            return "陪跑已经在进行中。发「通话陪跑 停止」结束并生成纪要。"
        self.state = "awaiting_consent"
        self.consent_confirmed = False
        return CONSENT_SCRIPT

    def confirm_consent(self) -> bool:
        if self.state != "awaiting_consent":
            return False
        self.consent_confirmed = True
        self.state = "recording"
        self.started_at = self._clock()
        return True

    def cancel(self) -> None:
        if self.state == "awaiting_consent":
            self.state = "idle"
            self.consent_confirmed = False

    def pause(self) -> bool:
        if self.state != "recording":
            return False
        self.state = "paused"
        return True

    def resume(self) -> bool:
        if self.state != "paused":
            return False
        self.state = "recording"
        return True

    def feed(self, audio: bytes) -> list[Highlight]:
        """Feed one audio frame; returns fresh highlights (live push)."""
        if self.state != "recording":
            self.frames_rejected += 1
            raise CallError(
                f"未在采集状态（{self.state}），音频已拒绝，未做任何采集")
        segment = self.transcriber.transcribe_chunk(audio, self._seq,
                                                    self._offset)
        self.frames_accepted += 1
        self._seq += 1
        if segment is None:
            return []
        self._offset = max(self._offset, segment.end)
        return self.analyzer.feed(segment)

    def stop(self) -> CallNotes:
        if self.state not in ("recording", "paused"):
            raise CallError(f"当前状态 {self.state}，没有进行中的陪跑可停止")
        self.state = "stopped"
        return self.analyzer.build_notes(mode="live", consent_confirmed=True,
                                         clock=self._clock)

    def status_text(self) -> str:
        return (f"通话陪跑状态：{self.state}；已采集帧 {self.frames_accepted}，"
                f"已拒绝帧 {self.frames_rejected}；"
                f"已转写 {len(self.analyzer.segments)} 段，"
                f"提醒 {len(self.analyzer.highlights)} 条。")


class FileAudioSource:
    """Reads audio frames a local recorder appends to a file/pipe.

    The user's recorder (any tool that writes frames to a file, e.g.
    a virtual-cable capture) stays in charge of the microphone; the
    bridge only consumes frames while a consented session records.
    """

    def __init__(self, path: str | Path, frame_bytes: int = 65536):
        self.path = Path(path)
        self.frame_bytes = frame_bytes
        self._pos = 0

    def poll(self) -> list[bytes]:
        if not self.path.exists():
            return []
        data = self.path.read_bytes()
        if len(data) < self._pos:      # file rotated/truncated
            self._pos = 0
        fresh = data[self._pos:]
        frames = []
        while len(fresh) >= self.frame_bytes:
            frames.append(fresh[:self.frame_bytes])
            fresh = fresh[self.frame_bytes:]
        self._pos = len(data) - len(fresh)
        return frames


# -------------------------------------------------------------------- storage

def _local_key(data_dir: Path, passphrase: str) -> str:
    """Passphrase from env, else a per-install random key file (0600)."""
    if passphrase:
        return passphrase
    env = os.environ.get("WMB_VAULT_PASSPHRASE", "")
    if env:
        return env
    key_path = data_dir / "call-key.json"
    if key_path.exists():
        try:
            return str(json.loads(key_path.read_text(encoding="utf-8"))["key"])
        except (json.JSONDecodeError, OSError, KeyError):
            pass
    key = secrets.token_hex(32)
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps({"key": key}).encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    return key


class CallStore:
    """Encrypted local storage for call notes (vault crypto at rest)."""

    def __init__(self, data_dir: str | Path, passphrase: str = ""):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.store = EncryptedStore(self.dir, _local_key(self.dir, passphrase),
                                    name="call-notes")
        try:
            self.data = self.store.load()
        except VaultCryptoError:
            self.data = {}
        self.data.setdefault("notes", {})

    def save(self, notes: CallNotes) -> str:
        self.data["notes"][notes.note_id] = notes.to_dict()
        self.store.save(self.data)
        return notes.note_id

    def list_notes(self) -> list[dict]:
        out = []
        for n in self.data["notes"].values():
            out.append({"note_id": n["note_id"],
                        "created_at": n["created_at"],
                        "duration": n["duration"], "mode": n["mode"],
                        "conclusions": len(n.get("conclusions", [])),
                        "actions": len(n.get("actions", []))})
        return sorted(out, key=lambda x: x["created_at"], reverse=True)

    def get(self, note_id: str) -> CallNotes | None:
        raw = self.data["notes"].get(note_id)
        return CallNotes.from_dict(raw) if raw else None

    def delete(self, note_id: str) -> bool:
        if note_id not in self.data["notes"]:
            return False
        del self.data["notes"][note_id]
        self.store.save(self.data)
        return True

    def export(self, note_id: str) -> str:
        notes = self.get(note_id)
        if notes is None:
            raise CallError(f"没有这条纪要：{note_id}")
        return json.dumps(notes.to_dict(), ensure_ascii=False, indent=2)

    def wipe(self) -> None:
        self.data = {"notes": {}}
        self.store.wipe()


# --------------------------------------------------------- recording analysis

def analyze_recording(audio: bytes, filename: str = "",
                      transcriber: Transcriber | None = None,
                      keywords: list[str] | None = None,
                      max_segment_seconds: float = 300.0,
                      clock=time.time) -> CallNotes:
    """Transcribe a recording (segmented when long) into call notes."""
    if not audio:
        raise CallError("没有收到录音文件。把录音文件发给我，再发「录音分析」。")
    transcriber = transcriber or MockTranscriber()
    analyzer = IncrementalAnalyzer(keywords)
    segments: list[Segment] = []
    for offset, chunk in segment_audio(audio, max_segment_seconds):
        part = transcriber.transcribe_file(chunk, filename)
        for s in part:
            segments.append(Segment(seq=len(segments),
                                    start=offset + s.start,
                                    end=offset + s.end, text=s.text,
                                    speaker=s.speaker,
                                    confidence=s.confidence))
    if not segments:
        raise CallError("录音里没有识别到语音内容。")
    for s in merge_segments(segments):
        analyzer.feed(s)
    return analyzer.build_notes(mode="recording", consent_confirmed=False,
                                clock=clock)


def notes_reply(notes: CallNotes) -> str:
    return notes.render() + f"\n纪要编号：{notes.note_id}（发「通话纪要 查看 {notes.note_id}」看全文）"
