"""
Echo cancellation switch rule (M2.7, owner decision 2026-12-21).

The echo canceller runs for every microphone, and only while the Windows DEFAULT PLAYBACK endpoint (the physical one,
never the Getsu cable) is a speaker-type output:
  ON  when its form factor is SPEAKERS or DIGITAL_AUDIO_DISPLAY_DEVICE (HDMI / DP monitor speakers), its bus is not
      Bluetooth and it is not virtual;
  OFF for headphones, headset, handset, line level, SPDIF, unknown, any Bluetooth output, virtual devices, and
      whenever the form factor cannot be read.
The config value "echo_cancel" is "auto" (apply the rule) or "off" (never on).
"""
from typing import Any, Dict, Optional, Tuple

from src.win_audio import DeviceBusType, EndpointFormFactor

ECHO_CANCEL_AUTO = "auto"
ECHO_CANCEL_OFF = "off"
ECHO_CANCEL_MODES = (ECHO_CANCEL_AUTO, ECHO_CANCEL_OFF)

_SPEAKER_FORM_FACTORS = (EndpointFormFactor.SPEAKERS, EndpointFormFactor.DIGITAL_AUDIO_DISPLAY_DEVICE)
_BLUETOOTH_BUSES = (DeviceBusType.BLUETOOTH_HFP, DeviceBusType.BLUETOOTH_A2DP, DeviceBusType.BLUETOOTH_LE)

_FORM_FACTOR_NAMES = {
    EndpointFormFactor.REMOTE_NETWORK_DEVICE: "remote network device",
    EndpointFormFactor.SPEAKERS: "speakers",
    EndpointFormFactor.LINE_LEVEL: "line level",
    EndpointFormFactor.HEADPHONES: "headphones",
    EndpointFormFactor.MICROPHONE: "microphone",
    EndpointFormFactor.HEADSET: "headset",
    EndpointFormFactor.HANDSET: "handset",
    EndpointFormFactor.UNKNOWN_DIGITAL_PASSTHROUGH: "digital passthrough",
    EndpointFormFactor.SPDIF: "SPDIF",
    EndpointFormFactor.DIGITAL_AUDIO_DISPLAY_DEVICE: "display speakers",
    EndpointFormFactor.UNKNOWN_FORM_FACTOR: "unknown",
}


def form_factor_name(form_factor: Optional[int]) -> str:
    if form_factor is None:
        return "unreadable"
    return _FORM_FACTOR_NAMES.get(form_factor, f"form factor {form_factor}")


def echo_wanted(mode: str, form_factor: Optional[int], bus: Optional[str], virtual: bool) -> Tuple[bool, str]:
    """
    The switch rule as a pure function. Returns (on, reason); the reason is a short text for the log and diagnostics.
    Any mode other than "off" is treated as "auto" (config migration and sanitize keep the value valid).
    """
    if mode == ECHO_CANCEL_OFF:
        return False, "off in settings"
    if form_factor is None:
        return False, "output type unreadable"
    if virtual:
        return False, "virtual output"
    if bus in _BLUETOOTH_BUSES:
        return False, "Bluetooth output"
    if form_factor in _SPEAKER_FORM_FACTORS:
        return True, f"output is {form_factor_name(form_factor)}"
    return False, f"output is {form_factor_name(form_factor)}"


class DefaultOutput:
    """Snapshot of the Windows default playback endpoint, read without changing anything."""

    def __init__(self, endpoint_id: Optional[str], name: str, bus: Optional[str], form_factor: Optional[int],
                 virtual: bool):
        self.endpoint_id = endpoint_id
        self.name = name
        self.bus = bus
        self.form_factor = form_factor
        self.virtual = bool(virtual)

    def as_dict(self) -> Dict[str, Any]:
        """Diagnostics view. No audio and no endpoint name: only the type data the rule uses."""
        return {"form_factor": self.form_factor, "bus": self.bus, "virtual": self.virtual}


def read_default_output() -> DefaultOutput:
    """
    Reads the default playback endpoint (eRender, eConsole) and its form factor and bus through win_audio.
    Read-only. Fields that Windows does not answer stay None, so the rule turns the canceller off.
    """
    from src import win_audio
    from src.devices import _is_virtual

    endpoint_id, name = win_audio.native_get_current_default_playback()
    if not endpoint_id:
        return DefaultOutput(None, name or "", None, None, False)
    entries = win_audio.native_list_active_endpoints(is_input=False)
    match = next((e for e in entries if e.get("id") == endpoint_id), None)
    if match is None:
        return DefaultOutput(endpoint_id, name or "", None, None, False)
    bus = match.get("bus")
    form_factor = match.get("form_factor")
    virtual = _is_virtual(match.get("name") or name or "", bus or DeviceBusType.UNKNOWN)
    return DefaultOutput(endpoint_id, match.get("name") or name or "", bus, form_factor, virtual)
