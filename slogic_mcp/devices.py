"""Offline model capabilities and the native capture contract for each driver."""
from dataclasses import dataclass
import sys

MAX_SAMPLES = 32_000_000
TRIGGERS = ("none", "rising", "falling", "high", "low", "edge")
DEFAULT_BACKEND = "slogic"  # Also identifies version-1 captures and legacy CLI status rows.


@dataclass(frozen=True)
class Model:
    rates_mhz: tuple[int, ...]
    limits_mhz: tuple[tuple[int, int], ...]
    threshold_v: tuple[float, float]
    by_enabled_count: bool = False
    windows_half_rate: bool = False
    note: str = ""
    threshold_step_v: float = 0.1
    trigger_types: tuple[str, ...] = TRIGGERS

    @property
    def rates(self):
        return tuple(rate * 1_000_000 for rate in self.rates_mhz)

    def profiles(self, *, portable=False):
        divisor = 2 if self.windows_half_rate and sys.platform == "win32" and not portable else 1
        profiles = []
        rates = self.rates
        for channels, ceiling_mhz in self.limits_mhz:
            ceiling = ceiling_mhz * 1_000_000 // divisor
            limits = {"max_enabled_channels": channels} if self.by_enabled_count else {
                "channels": channels, "channel_range": [0, channels - 1]}
            profiles.append({**limits, "max_sample_rate_hz": ceiling,
                             "sample_rates_hz": [rate for rate in rates if rate <= ceiling]})
        return profiles

    def select_profile(self, profiles, channels):
        if self.by_enabled_count:
            return next((p for p in profiles if len(channels) <= p["max_enabled_channels"]), None)
        for profile in profiles:
            low, high = physical_range(profile)
            if min(channels) >= low and max(channels) <= high:
                return profile
        return None


def physical_range(profile):
    # Older native status rows report only the number of physical channels.
    return profile.get("channel_range", (0, profile["channels"] - 1))


@dataclass(frozen=True)
class Driver:
    models: dict[str, Model]
    capture_command: str
    mode: str
    trigger_implementation: str
    sample_words: bool = False
    probe_command: str | None = None

    def capabilities(self, backend, name):
        model = self.models[name]
        limits = {"model": name, "backend": backend, "channels": max(n for n, _ in model.limits_mhz),
                  "mode": self.mode, "trigger_implementation": self.trigger_implementation,
                  "trigger_types": list(model.trigger_types), "threshold_range_v": list(model.threshold_v),
                  "threshold_step_v": model.threshold_step_v, "max_capture_samples": MAX_SAMPLES,
                  "channel_modes": model.profiles()}
        if model.note:
            limits["note"] = model.note
        return limits


_ATK_RATES_MHZ = (1, 2, 4, 5, 10, 20, 25, 40, 50, 100, 200, 250, 500, 1000)
DRIVERS = {
    "slogic": Driver({"SLogic16U3": Model(
        (5, 8, 10, 16, 20, 25, 32, 40, 50, 80, 100, 160, 200, 400, 800), ((4, 800), (8, 400), (16, 200)),
        (0.0, 6.0), windows_half_rate=True,
        note="Channel mode follows the HIGHEST channel index, not list length. "
             "These ceilings require USB3; logic_status reports actual link limits. "
             "Windows uses conservative half-bandwidth limits. Triggering is software based.")},
        "capture", "stream", "software", sample_words=True),
    "atk": Driver({
        "ATK-DL16": Model(_ATK_RATES_MHZ, ((16, 250),), (-5.0, 5.0), by_enabled_count=True),
        "ATK-DL16 Plus": Model(_ATK_RATES_MHZ, ((8, 1000), (16, 500)), (-5.0, 5.0), by_enabled_count=True),
    }, "atk-capture", "buffer", "hardware", probe_command="atk-info"),
    "dslogic": Driver({"DSLogic U2Pro16": Model(
        (1, 2, 4, 5, 10, 20, 25, 50, 100, 125, 250, 500, 1000), ((8, 1000), (16, 500)), (0.0, 5.0),
        note="Board-buffer acquisition. Rates above 500 MS/s require physical CH0..CH7.")},
        "dslogic-capture", "buffer", "hardware"),
}

DEFAULT_MODEL = next(iter(DRIVERS[DEFAULT_BACKEND].models))


def capabilities():
    return DRIVERS[DEFAULT_BACKEND].capabilities(DEFAULT_BACKEND, DEFAULT_MODEL)


def capability_profiles():
    return [driver.capabilities(backend, name) for backend, driver in DRIVERS.items() for name in driver.models]
