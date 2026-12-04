import json
import os
import shutil
import subprocess
import sys
from zipfile import ZipFile

import numpy as np
import pytest

from slogic_mcp import server as api


@pytest.fixture
def record(fake_backend, tmp_path):
    def save(signals, rate=1_000_000):
        probes = len(signals)
        words = np.zeros(len(signals[0]), dtype=np.uint8)
        for ch, signal in enumerate(signals):
            words |= np.asarray(signal, dtype=np.uint8) << ch
        path = tmp_path / "bench.sr"
        with ZipFile(path, "w") as archive:
            archive.writestr("version", "2")
            archive.writestr("metadata", "[global]\n[device 1]\ncapturefile=logic-1\n"
                             f"total probes={probes}\nunitsize=1\nsamplerate={rate} Hz\n" +
                             "".join(f"probe{i+1}=D:{i},x\n" for i in range(probes)))
            archive.writestr("logic-1-1", words.tobytes())
        return api.logic_import_sr(str(path))["capture_id"]
    return save


def spi(record, values=(0x9f, 0xfe, 0x11), times=(100, 160, 220), reset=20, scale=1, tail=400):
    clk, mosi, miso, rst = np.zeros((4, tail), dtype=np.uint8)
    rst[reset:] = 1
    for val, start in zip(values, times):
        for bit in range(8):
            t = start + 4 * bit
            clk[t:t+2] = 1
            mosi[t-1:t+3] = (val >> (7-bit)) & 1
            miso[t-1:t+3] = ((val ^ 255) >> (7-bit)) & 1
    return record([np.repeat(ch, scale) for ch in (clk, mosi, miso, rst)], 1_000_000 * scale)


def i2c(record, ack):
    clk, data = [1, 1, 1, 1], [1, 1, 0, 0]
    for b in [1, 0, 1, 0, 0, 0, 0, 0, int(not ack)]:
        clk += [0, 0, 1, 1]
        data += [b] * 4
    clk += [0, 1, 1, 1]
    data += [0, 0, 1, 1]
    return record([clk, data])


def uart(record, values, rate=30_000_000, bit=10):
    levels = [1]
    for value in values:
        levels += [0, *[(value >> i) & 1 for i in range(8)], 1]
    return record([np.repeat(levels, bit)], rate)


def test_hybrid_link_crc_and_sr_cli(record, fake_backend, tmp_path, monkeypatch):
    # CRC from the firmware's cbb_GenerateCrc32 for 31 little-endian words.
    good = bytes(range(124)) + bytes.fromhex("6b6f232b")
    bad = good[:-1] + bytes([good[-1] ^ 1])

    def signal(bursts):
        levels = [1] * 10
        for data, last_stop in bursts:
            for value in data:
                levels.extend([0, *[(value >> i) & 1 for i in range(8)], 1])
            levels[-1] = last_stop
            levels.extend([1] * 8)
        return levels

    dsp = signal([(good, 1), (bad, 1), (good[:10], 1), (good + b"\0", 1), (good, 0), (good, 1)])
    arm = signal([(good, 1)])
    arm.extend([1] * (len(dsp) - len(arm)))
    cid = record([np.repeat(line, 4) for line in (dsp, arm)], rate=100_000_000)
    params = {"rx_channel": 0, "frame_bytes": 128, "baud_rate": 25_000_000,
              "min_idle_bits": 4, "crc": "crc32-cbb", "crc_byte_order": "little"}

    result = api.logic_decode_link(cid, **params, max_frames=1)
    assert result["success"] and result["evidence_source"] == "IMPORTED_SR"
    assert result["frame_count"] == 6 and result["frames_truncated"]
    assert result["frame_counts"] == {"crc_ok": 2, "crc_mismatch": 1, "short_frame": 1,
                                       "long_frame": 1, "uart_framing_error": 1}
    assert result["uart_framing_errors"] == 1
    assert result["crc_checked_count"] == 3 and result["crc_pass_rate"] == pytest.approx(2 / 3)
    frame, = result["frames"]
    assert frame["data_hex"] == good.hex() and frame["crc_computed"] == 0x2B236F6B
    assert frame["start_sample"] == 40 and frame["end_sample"] == 5158
    failure = result["first_bad_frame"]
    assert failure["status"] == "crc_mismatch" and failure["crc_received"] == 0x2A236F6B
    view = api.logic_view_waveform(**failure["viewer"]["arguments"])
    assert view["success"]
    wave = api.logic_inspect(**failure["waveform"]["arguments"])
    assert wave["success"] and wave["edges"][0]["sample_index"] == failure["start_sample"]
    assert api.logic_decode_link(cid, **{**params, "rx_channel": 1})["crc_pass_rate"] == 1

    cut = api.logic_decode_link(cid, **params, max_samples=100)
    assert cut["analysis_truncated"] and cut["frame_counts"]["short_frame"] == 1
    assert cut["crc_pass_rate"] is None
    assert api.logic_decode_link(cid, **{**params, "baud_rate": 26_000_000})["error_code"] == "INVALID_CONFIG"
    assert api.logic_decode_link(cid, **{**params, "frame_bytes": 127})["error_code"] == "INVALID_CONFIG"

    monkeypatch.setenv("SLOGIC_DATA_DIR", str(fake_backend.data_dir))
    cli = subprocess.run([sys.executable, "-m", "slogic_mcp", "decode-link", str(tmp_path / "bench.sr"),
                          "--channel", "1", "--baud-rate", "25000000", "--frame-bytes", "128",
                          "--min-idle-bits", "4", "--crc", "crc32-cbb", "--crc-byte-order", "little"],
                         capture_output=True, text=True, check=True, timeout=15)
    report = json.loads(cli.stdout)
    assert report["rx_channel"] == 1 and report["frame_counts"]["crc_ok"] == 1

    quiet = api.logic_decode_link(record([[1] * 200], rate=100_000_000), **params)
    assert quiet["frame_count"] == 0 and quiet["crc_pass_rate"] is None


@pytest.mark.parametrize("crc,order,expected", [
    ("crc16-ccitt-false", "big", "29b1"), ("crc16-modbus", "little", "374b"), ("crc32-ieee", "big", "cbf43926"),
])
def test_configurable_link_crc(record, crc, order, expected):
    frame = b"123456789" + bytes.fromhex(expected)
    result = api.logic_decode_link(uart(record, frame), rx_channel=0, baud_rate=3_000_000, frame_bytes=len(frame),
                                   min_idle_bits=4, crc=crc, crc_byte_order=order)
    assert result["crc_pass_rate"] == 1 and result["frames"][0]["data_hex"] == frame.hex()


def test_quick_decode_commands(record, fake_backend, tmp_path, monkeypatch):
    monkeypatch.setenv("SLOGIC_DATA_DIR", str(fake_backend.data_dir))

    def run(protocol, *options):
        return subprocess.run([sys.executable, "-m", "slogic_mcp", f"decode-{protocol}", str(tmp_path / "bench.sr"),
                               *options], capture_output=True, text=True, timeout=15)

    uart(record, [0x55, 0xA6])
    serial = run("uart", "--channel", "0", "--baud-rate", "3000000", "--max-packets", "1")
    assert serial.returncode == 0, serial.stderr
    result = json.loads(serial.stdout)
    assert result["packets"][0]["data"] == 0x55 and result["packets_truncated"] and result["packet_count"] == 2
    unspecified = run("link", "--channel", "0")
    assert unspecified.returncode == 2 and "--frame-bytes" in unspecified.stderr

    i2c(record, False)
    bus = run("i2c", "--scl", "0", "--sda", "1")
    assert bus.returncode == 0, bus.stderr
    address = next(p for p in json.loads(bus.stdout)["packets"] if p["type"] == "ADDRESS")
    assert address["address"] == 0x50 and address["ack"] is False

    spi(record, times=(100, 160, 220), values=(0x9F, 0xFE, 0x11))
    bus = run("spi", "--clk", "0", "--mosi", "1", "--miso", "2", "--mode", "1", "--max-samples", "145")
    assert bus.returncode == 0, bus.stderr
    result = json.loads(bus.stdout)
    packet, = result["packets"]
    assert result["analysis_truncated"] and (packet["mosi"], packet["miso"], packet["start_sample"]) == (0x9F, 0x60, 102)

    monkeypatch.setenv("SIGROK_CLI", "/nonexistent/sigrok-cli")
    for command, options in (("can", ("--bitrate", "500000")), ("1wire", ())):
        missing = run(command, "--channel", "0", *options)
        assert missing.returncode == 1 and json.loads(missing.stdout)["error_code"] == "DECODER_UNAVAILABLE"


def test_field_search_following_and_late_waveform_jump(record):
    base = 1_000_020
    cid = spi(record, times=(base, base + 60, base + 120), tail=base + 200)
    found = api.logic_search_events(cid, "spi", {"mosi": "0x9F"}, {"miso_channel": 2}, following=2)
    assert found["match_count"] == 1
    hit, = found["hits"]
    assert hit["start_sample"] == base and hit["end_sample"] == base + 28
    assert [e["miso"] for e in hit["following"]] == [1, 0xee]
    assert hit["start_s"] == base / 1_000_000
    waveform = api.logic_inspect(**hit["waveform"]["arguments"])
    assert waveform["success"] and waveform["edges"][0]["sample_index"] == base
    assert not api.logic_search_events(cid, "spi", {"miso": 0})["success"]
    assert not api.logic_search_events(cid, "spi", {"mosii": 0})["success"]


def test_i2c_nack_search_and_zero_error_assertion(record):
    good, bad = i2c(record, True), i2c(record, False)
    hit, = api.logic_search_events(bad, "i2c", {"ack": False})["hits"]
    assert hit["type"] == "ADDRESS" and hit["address"] == 0x50
    for cid, verdict in ((good, "pass"), (bad, "fail")):
        result = api.logic_assert_events(cid, "i2c", {"ack": False}, max_count=0)
        assert result["verdict"] == verdict
    idle = record([[1]*200, [1]*200])
    assert api.logic_assert_events(idle, "i2c", {"ack": False}, max_count=0)["verdict"] == "inconclusive"
    assert not api.logic_search_events(idle, "i2c", {"ack": "false"})["success"]


def test_deadline_and_insufficient_evidence(record):
    cid = spi(record, times=(20100,), values=(0x9f,), reset=100, tail=20200)
    def check(**kwargs):
        return api.logic_assert_events(cid, "spi", min_count=1, **kwargs)
    assert check(anchor_channel=3, within_ms=20)["passed"]
    assert check(anchor_channel=3, within_ms=19.999)["verdict"] == "fail"
    assert check(anchor_channel=3, within_ms=21)["reason"] == "capture_ends_before_deadline"
    assert check(anchor_channel=3, edge="falling", within_ms=20)["reason"] == "anchor_not_observed"


def test_align_across_rates_and_identify_first_difference(record):
    ref = spi(record)
    def compare(cid, **kwargs):
        return api.logic_compare_captures(ref, cid, "spi", anchor_channel=3, tolerance_us=2, **kwargs)
    shifted = spi(record, times=(150, 210, 270), reset=70, scale=2)
    assert compare(shifted)["verdict"] == "match"
    assert api.logic_compare_captures(ref, shifted, "spi")["verdict"] == "match"
    only_prefix = compare(shifted, max_events=2)
    assert only_prefix["verdict"] == "inconclusive" and only_prefix["events_truncated"]
    missing = spi(record, values=(0x9f, 0x11), times=(100, 220))
    diff = compare(missing)["first_difference"]
    assert diff["kind"] == "missing_event" and diff["reference_event"]["mosi"] == 0xfe
    assert api.logic_compare_captures(missing, ref, "spi")["first_difference"]["kind"] == "extra_event"
    changed = compare(spi(record, values=(0x9f, 0x00, 0x11)))["first_difference"]
    assert changed["changed_fields"] == {"mosi": [0xfe, 0]}
    late = compare(spi(record, times=(100, 171, 220)))["first_difference"]
    assert late["kind"] == "late_event" and late["offset_difference_us"] == pytest.approx(11)
    assert compare(spi(record, times=(100,), values=(0x9f,), tail=145))["verdict"] == "inconclusive"


def test_activity_and_uart_trials(record):
    cid = record([[1]*200, [0]*200, np.arange(200) % 8 < 2])
    rows = api.logic_channel_activity(cid)["channels"]
    assert [c["state"] for c in rows] == ["static_high", "static_low", "active"]
    assert rows[2]["clock_like"] and rows[2]["clock_hz"] == 125000
    assert api.logic_uart_baud_candidates(cid)["status"] == "insufficient_edges"
    fast = uart(record, list(range(64)))
    result = api.logic_uart_baud_candidates(fast)
    best = result["candidates"][0]
    assert best["baud_rate"] == 3_000_000 and best["measured_bit_ns"] == pytest.approx(333.333, rel=1e-4)
    assert best["preview_hex"][:3] == ["0x00", "0x01", "0x02"] and best["framing_errors"] == 0
    assert api.logic_decode(fast, "uart", baud_rate=3_000_000)["packet_count"] == 64
    repeated = api.logic_uart_baud_candidates(uart(record, [0xe6]*30))
    assert repeated["status"] == "ambiguous"
    assert {1_500_000, 3_000_000} <= {x["baud_rate"] for x in repeated["candidates"]}


def test_external_unavailable(monkeypatch):
    monkeypatch.setenv("SIGROK_CLI", "/nonexistent/sigrok-cli")
    assert api.logic_decoders()["error_code"] == "DECODER_UNAVAILABLE"
    assert api.logic_decoders("uart:rx=0")["error_code"] == "INVALID_CONFIG"


@pytest.mark.skipif(not shutil.which(os.getenv("SIGROK_CLI") or "sigrok-cli"), reason="optional sigrok-cli")
def test_installed_decoder_replays_onewire(record):
    found = {d["id"] for d in api.logic_decoders()["decoders"]}
    assert {"onewire_link", "can"} <= found
    info = api.logic_decoders("onewire_link")
    assert "owr" in info["required_channels"] and "overdrive" in info["options"]
    cid = record([np.repeat([1, 0, 1, 0, 1], [50, 500, 35, 120, 600])])
    assert api.logic_decode_external(cid, "onewire_link", {}, {})["error_code"] == "INVALID_CONFIG"
    result = api.logic_decode_external(cid, "onewire_link", {"owr": 0}, {"overdrive": "no"})
    assert result["success"], result
    reset = next(r for r in result["annotations"] if r["text"] == "Reset")
    assert reset["start_sample"] == 50 and reset["end_sample"] == 550
    assert any("presen" in r["text"].lower() for r in result["annotations"])
    stacked = api.logic_decode_external(cid, "onewire_link", {"owr": 0}, stack=["onewire_network"])
    assert stacked["success"] and stacked["stack"] == ["onewire_network"]
    assert not api.logic_decode_external(cid, "onewire_link", {"owr": 0}, stack=["can"])["success"]


def test_clock_tolerance_and_different_spi_transactions(record):
    ref = spi(record, values=(1, 2), times=(100, 10100), tail=10300)
    actual = spi(record, values=(1, 2), times=(100, 10101), tail=10300)
    args = dict(reference_id=ref, actual_id=actual, protocol="spi", tolerance_us=0)
    assert api.logic_compare_captures(**args, clock_tolerance_ppm=100)["verdict"] == "match"
    delayed = api.logic_compare_captures(**args, clock_tolerance_ppm=0)["first_difference"]
    assert delayed["kind"] == "late_event" and delayed["actual_interval_us"] == pytest.approx(10001)

    clock = np.tile([0, 1, 1, 0], 16)
    cs = np.zeros_like(clock)
    first = record([clock, cs, cs])
    cs2 = cs.copy()
    cs2[31:33] = 1
    second = record([clock, cs, cs2])
    result = api.logic_compare_captures(first, second, "spi", options={"cs_channel": 2})
    assert result["first_difference"]["changed_fields"] == {"transaction_start": [False, True]}


def test_multiple_overlapping_search_hits(record):
    cid = spi(record, values=(1, 1, 1))
    result = api.logic_search_events(cid, "spi", {"mosi": 1}, max_hits=2, following=2)
    assert result["match_count"] == 3 and result["hits_truncated"]
    assert [len(hit["following"]) for hit in result["hits"]] == [2, 1]


def test_decoder_catalog_and_annotation_limits_without_install(record, monkeypatch):
    from io import BytesIO
    from slogic_mcp import sigrok

    listing = b"Supported protocol decoders:\r\n  test_bus   Test Bus\r\n\r\n"
    info = ("ID: test_bus\nName: Test\nPossible decoder input IDs:\n- logic\n"
            "Required channels:\n- bus (BUS): Data pin\nOptional channels:\nNone.\n"
            "Options:\n- speed: Bus speed (default 1000)\n")
    def cli(args):
        if args == ["--list-supported"]:
            text = sigrok._read(BytesIO(listing), 1000)[0]
        elif args == ["--show", "-P", "test_bus"]:
            text = info
        else:
            assert args[2:] == ["-P", "test_bus:bus=CH1:speed=2000", "--protocol-decoder-samplenum"]
            with ZipFile(args[1]) as archive:
                assert b"probe2=CH1" in archive.read("metadata")
            text = "1-5 test_bus: First\n7-9 test_bus: Second\n"
        return text, False, ""
    monkeypatch.setattr(sigrok, "run_cli", cli)
    cid = record([[0]*100, [1]*100])
    assert api.logic_decoders()["decoders"] == [{"id": "test_bus", "name": "Test Bus"}]
    args = dict(capture_id=cid, decoder="test_bus", pins={"bus": 1})
    assert not api.logic_decode_external(**args, options={"typo": 1})["success"]
    assert not api.logic_decode_external(**args, options={"speed": "1:bus=CH0"})["success"]
    result = api.logic_decode_external(**args, options={"speed": 2000}, max_annotations=1)
    assert result["annotations_truncated"] and result["annotations"][0]["start_s"] == 1e-6


def test_marked_view_from_nack_and_comparison(record, fake_backend):
    from configparser import ConfigParser
    from pathlib import Path

    good, bad = i2c(record, True), i2c(record, False)
    hit, = api.logic_search_events(bad, "i2c", {"ack": False})["hits"]
    action = hit["viewer"]
    assert action["tool"] == "logic_view_waveform"
    marker, = action["arguments"]["markers"]
    assert marker == {"label": "I2C ADDRESS 0x50 NACK", "start_sample": hit["start_sample"],
                      "end_sample": hit["sample_index"]}
    view = api.logic_view_waveform(**action["arguments"])
    assert view["success"] and view["launch_status"] == "not_requested"
    sr, pvs = Path(view["waveform_path"]), Path(view["setup_path"])
    assert sr.with_suffix(".pvs") == pvs
    setup = ConfigParser(interpolation=None)
    setup.read(pvs, encoding="ascii")
    assert setup["General"]["meta_objs"] == "3"
    assert setup["meta_obj0"]["type"] == "time_marker" and setup["meta_obj2"]["type"] == "selection"
    assert setup["meta_obj0"]["time"] == setup["meta_obj2"]["start_time"]
    assert setup["meta_obj1"]["time"] == setup["meta_obj2"]["end_time"]
    with ZipFile(sr) as archive:
        assert b"probe1=D:0,x" in archive.read("metadata")
    replay = api.logic_import_sr(str(sr))
    assert replay["sha256"] == fake_backend.metadata(bad)["sha256"]
    second = api.logic_view_waveform(bad, [{"label": "另一处", "start_sample": 0}])
    assert Path(second["setup_path"]).parent != pvs.parent and pvs.is_file()
    difference = api.logic_compare_captures(good, bad, "i2c")["first_difference"]
    assert difference["reference_event"]["viewer"]["arguments"]["capture_id"] == good
    assert difference["actual_event"]["viewer"]["arguments"]["capture_id"] == bad
    assert api.logic_assert_events(bad, "i2c", {"ack": False}, max_count=0)["viewer"]["arguments"]["markers"][0]["end_sample"] == hit["sample_index"]
    timeout = api.logic_assert_events(good, "i2c", {"ack": False}, min_count=1, within_ms=.035)
    assert timeout["viewer"]["arguments"]["markers"][0]["start_sample"] == 35


def test_viewer_launch_and_validation(record, monkeypatch):
    import sys
    from pathlib import Path
    from types import SimpleNamespace
    from slogic_mcp import viewer

    cid = record([[1]*8])
    for mark in ({"label": "x", "start_sample": 8}, {"label": "x", "start_sample": 7, "end_sample": 6},
                 {"label": "x", "start_sample": False}, {"label": "\n", "start_sample": 0}):
        assert api.logic_view_waveform(cid, [mark])["error_code"] == "INVALID_CONFIG"
    monkeypatch.setenv("PULSEVIEW_BIN", "/no-such-install/pulseview")
    view = api.logic_view_waveform(cid, launch=True)
    assert view["success"] and view["launch_status"] == "unavailable" and Path(view["waveform_path"]).is_file()
    argv = []
    def start(args, **kwargs):
        assert kwargs["stdout"] == viewer.subprocess.DEVNULL
        argv.extend(args)
        return SimpleNamespace(pid=42)
    monkeypatch.setenv("PULSEVIEW_BIN", sys.executable)
    monkeypatch.setattr(viewer.subprocess, "Popen", start)
    view = api.logic_view_waveform(cid, launch=True)
    assert argv == [sys.executable, "-c", "-D", "-i", view["waveform_path"]]
    assert view["launch_status"] == "started" and view["pid"] == 42


def test_pulseview_timestamp_and_label_encoding():
    from slogic_mcp.viewer import _qt_string, _timestamp
    # Native PulseView Timestamp serialization uses six limbs, also for zero.
    prefix = "22 serialization::archive 10 0 0 0 0 "
    assert _timestamp(0, 3) == prefix + "0 0 0 0 0 0 0 0 0 6"
    assert _timestamp(1, 800_000_000) == prefix + "12500000 0 0 0 0 0 -16 0 0 6"
    assert _timestamp(1, 3) == prefix + "33333333 33333333 33333333 33333333 33333333 33333333 -8 0 0 6"
    assert _qt_string("@标🔎") == r'"\x0040\x0040\x6807\xd83d\xdd0e"'


def test_viewers_for_overlap_and_missing_event(record):
    cid = record([[1, 1, 1, 1, 1], [0, 0, 0, 1, 1]])
    args = api.logic_measure_pair(cid)["viewer"]["arguments"]
    assert args["markers"] == [{"label": "CH0 and CH1 simultaneously HIGH", "start_sample": 3, "end_sample": 4}]
    assert api.logic_assert(cid, no_overlap_with_channel=1)["viewer"]["arguments"] == args
    ref = spi(record)
    actual = spi(record, values=(0x9f, 0x11), times=(150, 270), reset=70, scale=2)
    diff = api.logic_compare_captures(ref, actual, "spi", anchor_channel=3)["first_difference"]
    assert diff["kind"] == "missing_event" and diff["actual_event"] is None
    aligned = diff["aligned_viewer"]["arguments"]
    assert aligned["capture_id"] == actual
    assert (aligned["markers"][0]["start_sample"], aligned["markers"][0]["end_sample"]) == (420, 476)
