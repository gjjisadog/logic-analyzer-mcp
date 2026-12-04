"""Export an annotated PulseView session alongside the original digital samples."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

from pydantic import StrictInt
from typing_extensions import NotRequired, TypedDict

from .backend import require
from .srzip import write_sr


class Marker(TypedDict):
    label: str
    start_sample: StrictInt
    end_sample: NotRequired[StrictInt]


def viewer_action(capture_id, label, start, end=None):
    marker = {"label": label, "start_sample": start}
    if end is not None and end != start:
        marker["end_sample"] = end
    return {"tool": "logic_view_waveform", "arguments": {"capture_id": capture_id, "markers": [marker]}}


def _timestamp(sample, rate):
    # PulseView stores boost::multiprecision::cpp_dec_float<24> as a text
    # archive: six base-10^8 limbs, decimal exponent, sign, class and precision.
    base = 100_000_000
    exponent = 0
    while sample and sample < rate:
        sample *= base
        exponent -= 8
    while sample >= rate * base:
        rate *= base
        exponent += 8
    limbs = []
    for _ in range(6):
        digit, sample = divmod(sample, rate)
        limbs.append(str(digit))
        sample *= base
    return f"22 serialization::archive 10 0 0 0 0 {' '.join(limbs)} {exponent} 0 0 6"


def _qt_string(label):
    # QSettings INI escapes are UTF-16 code units. A leading @ needs doubling
    # to distinguish a literal string from a serialized QVariant.
    if label.startswith("@"):
        label = "@" + label
    units = label.encode("utf-16-be")
    return '"' + "".join(f"\\x{int.from_bytes(units[i:i+2], 'big'):04x}" for i in range(0, len(units), 2)) + '"'


def _setup(markers, rate, count):
    flags = []
    for marker in markers:
        require(isinstance(marker, dict) and {"label", "start_sample"} <= marker.keys()
                <= {"label", "start_sample", "end_sample"}, "Expected label, start_sample and optional end_sample")
        label = marker["label"]
        start, end = marker["start_sample"], marker.get("end_sample", marker["start_sample"])
        require(type(start) is int and type(end) is int and 0 <= start <= end < count, f"Expected 0 <= start_sample <= end_sample < {count}")
        require(isinstance(label, str) and 1 <= len(label) <= 128 and label.strip() and label.isprintable(),
                "Each marker needs a printable label of 1..128 characters")
        flags.append((start, label if start == end else f"{label} [start]"))
        if end != start:
            flags.append((end, f"{label} [end]"))

    if not markers:
        return "[General]\nmeta_objs=0\n"

    first = markers[0]["start_sample"]
    last = markers[0].get("end_sample", first)
    # Frame the first annotation, including some context on either side.
    span = min(count, max(128, 2 * (last - first + 1)))
    left = max(0, first - span // 4)
    sections = [f"[General]\nviews=1\nmeta_objs={len(flags) + int(last != first)}",
                f"[view0]\nscale={span / (rate * 640):.17g}\noffset={_timestamp(left, rate)}"]
    for idx, (sample, label) in enumerate(flags):
        sections.append(f"[meta_obj{idx}]\ntype=time_marker\nassoc_view=0\n"
                        f"time={_timestamp(sample, rate)}\ntext={_qt_string(label)}")
    if first != last:
        sections.append(f"[meta_obj{len(flags)}]\ntype=selection\nassoc_view=0\n"
                        f"start_time={_timestamp(first, rate)}\nend_time={_timestamp(last, rate)}")
    return "\n\n".join(sections) + "\n"


def _launch(waveform):
    override = os.environ.get("PULSEVIEW_BIN")
    executable = shutil.which(override or "pulseview")
    if not executable and not override and sys.platform == "darwin":
        for apps in (Path("/Applications"), Path.home() / "Applications"):
            executable = shutil.which(str(apps / "PulseView.app/Contents/MacOS/pulseview"))
            if executable:
                break
    if not executable:
        return {"launch_status": "unavailable", "launch_message": "Open the .sr in PulseView or set PULSEVIEW_BIN."}
    env = os.environ.copy()
    if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
    try:
        proc = subprocess.Popen([executable, "-c", "-D", "-i", str(waveform)], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    except OSError as exc:
        return {"launch_status": "failed", "launch_message": str(exc)}
    return {"launch_status": "started", "pid": proc.pid}


def export_view(backend, capture_id, markers, launch):
    require(len(markers) <= 64, "A view can contain up to 64 markers")
    meta = backend.metadata(capture_id)
    rate, count = meta["sample_rate_hz"], meta["actual_samples"]
    setup = _setup(markers, rate, count)
    folder = backend.data_dir / capture_id
    destination = folder / f"view-{uuid4().hex}"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staging = Path(tmp) / "session"
        staging.mkdir()
        write_sr(backend, capture_id, staging / "waveform.sr")
        (staging / "waveform.pvs").write_text(setup, encoding="ascii")
        staging.rename(destination)
    waveform = destination / "waveform.sr"
    return {"capture_id": capture_id, "evidence_source": meta["evidence_source"],
            "sample_rate_hz": rate, "actual_samples": count, "waveform_path": str(waveform),
            "setup_path": str(waveform.with_suffix(".pvs")), "markers": markers,
            **(_launch(waveform) if launch else {"launch_status": "not_requested"})}
