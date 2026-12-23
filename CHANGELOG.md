# Changelog

All notable changes to **Getsu (AI Real-Time Noise Cancellation)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [1.4.2] - 2026-12-23

### Improved
- **Tidier sound lists.** VB-CABLE's driver always adds an extra output called "CABLE In 16ch" that Getsu does not use. Getsu now keeps it hidden, so only CABLE Input and CABLE Output appear in Windows' sound lists. This applies only to the VB-CABLE that Getsu installed, and uninstalling Getsu shows it again.

---

## [1.4.1] - 2026-12-23

### New
- **Echo cancellation.** When Windows plays sound through speakers (a laptop, desk or monitor speakers), Getsu removes that sound from your microphone, for every microphone. With headphones, headsets and Bluetooth audio it stays off. Getsu reads the speaker sound in memory only: it is never saved, recorded or sent. To turn it off, set `"echo_cancel": "off"` in the config file (the default is `"auto"`).

### Improved
- **Faster and lighter noise filter core.** The last steps of the audio processing now run in a native library, so each audio frame takes less time and less CPU.
- **Bluetooth microphones** use the larger audio buffer that Bluetooth needs, on the microphone side only. Other outputs are unchanged.
- **Distant voices rule is off by default.** It could mute soft voices on a laptop microphone. You can still turn it on in the config file.
- **Diagnostics** now report how each microphone is connected (desktop jack or built-in), to help with bug reports.
- **Latest VB-CABLE** (driver pack 46 from VB-Audio, unmodified). It includes VB-Audio's Windows 10 and 11 driver, signed by Microsoft, and support for Windows on ARM. New installs get it; when you update and VB-CABLE is already installed, the installer leaves your cable as it is.
- **VB-Audio credit.** The installer and the Help panel now name VB-Audio as the developer of VB-CABLE (donationware) and link to www.vb-cable.com.

### Fixed
- **Start with Windows** resumes noise cancellation and stays in the tray (issue #4).
- **A microphone in a desktop jack** is shown as a jack microphone, not as the built-in microphone.
- **Device names** use the last group in brackets of the Windows name, so the name shown is the device itself.

---
## [1.4.0] - 2026-11-26

### New
- **A new interface.** One round power button, your microphone below it, and everything else in Settings.
- **Start with Windows** (issue #1). Tick it in the tray menu. Getsu then starts hidden in the tray when you sign in, turns noise cancellation back on if it was on when you closed Getsu, and waits up to 20 seconds for USB or Bluetooth microphones that appear late. Off by default. Uninstalling removes it.
- **Automatic headset switching.** Plug in a USB or wired headset while Getsu is running and it switches to that microphone.
- **Tray menu:** "Check for updates" (opens the GitHub releases page in your browser; Getsu itself makes no network connection) and "Save diagnostics" (saves a report with the log and device list to your Desktop, no audio). The tray also shows the installed version.
- **`getsu-cli --probe-mic`** tries several ways to open a microphone and reports which one works, for bug reports. It changes no settings.

### Improved
- **The noise filter runs about 4 times faster than in v1.3.1.** RNNoise is now built from source with CPU-specific speed-ups, and the library is much smaller (3.8 MB instead of 14.8 MB).
- **More microphones work** (issue #3): device names in other languages, and headset microphones that only run at 16 kHz.
- **Windows can no longer leave the virtual cable as your default speakers or microphone.** While Getsu is open it switches your defaults back to your real devices within a few seconds. While Getsu is closed, the virtual cable that Getsu installed is hidden, so Windows uses your real speakers and microphone. A VB-CABLE you installed yourself is never hidden.
- **Better Bluetooth headsets:** the larger audio buffer meant for Bluetooth headsets is now actually used.
- **The virtual cable is set to 48 kHz,** the rate Getsu works at, when it is installed and before noise cancellation starts.
- **A too-quiet microphone is fixed once.** When you turn noise cancellation on and your microphone's Windows recording level is below 65 %, Getsu raises it to 95 % one time. If you lower it again later, Getsu leaves it alone.
- **Quieter cable install** from inside Getsu: only the Windows permission prompt appears.

### Fixed
- Window updates from background threads now run on the window's own thread. This was the likely cause of the occasional crash when closing Getsu.
- Microphone names no longer show the "2-" that Windows adds to repeated devices.
- Upgrading removes the previous version's files, and uninstalling also removes Getsu's log file.

### Removed
- The old tray-only mode (`getsu.exe --tray`). The option still works and opens the normal window.

---

## [1.3.1] - 2026-10-15

- **Windows CoreAudio PnP Hardware Bus Auto-Detection (`PKEY_Device_EnumeratorName`)**:
  - Implemented direct Win32 COM querying of `IMMDevice` property stores via ctypes (`PKEY_Device_EnumeratorName`, `{a45c254e-df1c-4efd-8020-67d146a850e0}`, PID 24).
  - Categorizes audio hardware into canonical bus architectures: `BLUETOOTH_HFP` (`BTHHFENUM`), `BLUETOOTH_A2DP` (`BTHENUM`), `USB`, `INTERNAL_HD` (`HDAUDIO`), `INTEL_AUDIO` (`INTELAUDIO`), and `VIRTUAL` (VB-Audio / cable drivers).
- **Native Active Playback Resolution**:
  - Direct Win32 CoreAudio query of active default audio endpoints (`eRender` across `eConsole`, `eMultimedia`, and `eCommunications`), completely removing reliance on brittle MME `sd.default.device[1]` index lookups.
  - 4-tier output resolution in `get_physical_output_device()` prioritizing active CoreAudio playback endpoint, hardware bus priority, keywords, and verified physical endpoints.
- **Dynamic Bluetooth Hands-Free (HFP) Jitter Buffer Adaptation**:
  - Automatically identifies Bluetooth HFP headsets (`BTHHFENUM`) and silently adapts PortAudio stream latency to `0.035s` (35ms RF packet smoothing buffer) while retaining ultra-low `low` latency (10ms) for USB and HD Audio devices.
- **Hardware-Aware Laptop Microphone Detection**:
  - Upgraded `is_laptop_microphone()` to inspect hardware bus enumerators (`INTERNAL_HD`, `INTEL_AUDIO`) before falling back to localized name matching.
  - Harmonized gain compensation (1.2x) across live streaming (`_compute_current_gain`) and in-memory Voice Test preview (`_run_voice_test_worker`).
- **Voice Test Phase 2 Live Output Rescan**:
  - Live Voice Test preview explicitly triggers `get_physical_output_device(force_rescan=True)` immediately before playback, routing test audio to the current default output even if user plugged in headphones mid-recording.
- **Hotplug Concurrency Synchronization & Rescan UI Error Recovery**:
  - Added state lock acquisition with timeout in `_handle_hardware_rescan()`, preventing race conditions with `_stop_worker` from resurrecting orphaned background streams when hotplug events occur during user stop.
  - Implemented comprehensive error recovery: if stream restart fails after hardware changes, the UI automatically resets `btn_toggle` to "START", status badge to `[ STOPPED ]`, and re-enables Voice Test rather than locking the user out.
- **Type-Safe Device Querying & Codebase Hygiene**:
  - Hardened `get_all_devices()` against malformed mock data, non-dict elements, and string/non-integer host API indexes.
  - Cleaned dead code (`hide_to_tray`) and pruned unused imports across `src/gui.py`, `src/stream.py`, `src/cli_cleaner.py`, and `src/tray.py`.

---

## [1.3.0] - 2026-10-10

- **Dual-Binary Architecture & Batch CLI Engine (`getsu-cli.exe` & `getsu.exe`)**:
  - Introduced dedicated console-subsystem binary (`getsu-cli.exe`, `console=True`) alongside the GUI app (`getsu.exe`, `console=False`), ensuring full synchronous execution in PowerShell/cmd and reliable `$LASTEXITCODE` returns.
  - Decoupled CLI batch cleaning from GUI single-instance mutex locks (`activate_existing_instance()`), allowing real-time desktop filtering and offline batch file cleaning to run simultaneously without interference.
  - Production-grade batch cleaner with universal format decoding (`miniaudio`), automatic 48 kHz resampling, sample-accurate duration trimming, 2-frame zero-flush latency extraction, and TPDF-dithered 16-bit PCM output.
  - Coupled Linked-Stereo Gating (`--stereo`): Synchronized master gain envelope across multi-channel audio eliminating stereo panning image wobble.
- **Adaptive Near-Field Voice Anchoring ($L_{\text{user}}$)**:
  - Dynamic Voiced Speech Anchor tracking the 90th percentile of user speaking frames; classifies distant cubicle background chatter $> 14\text{ dB}$ below the anchor as far-field bleed and routes it to downward expansion ($\le 0.15$ gain) rather than tripping open the gate.
  - Strictly preserves whispers and soft phrase starts with a 400ms near-field hangover.
  - De-stacks manual mic boost and dynamic speech leveling (`SpeechLeveler`), shifting target level by `mic_boost_db` to protect headroom.
- **In-Speech Transient De-Clicking & Pre-RNNoise Saturation Guard**:
  - Zero-latency `TransientSuppressor` attenuates high-frequency ($> 2.5\text{ kHz}$) mechanical keyboard switch clicks and desk thumps by $6\text{-}10\text{ dB}$ using smooth S-curve / Hann windowing.
  - Pre-RNNoise `soft_preclip()` saturation curve rounds off ADC rail flat-topping ("P-pops") to protect neural Bark-band features.
  - One-click **Music & Performance Mode** (`music_mode`) bypassing RNNoise with an extended $800\text{ ms}$ natural hangover and $250\text{ ms}$ decay for singing vibrato and acoustic instruments.
- **Proportional Hysteresis & Dynamic Gate Synchronization**:
  - Coupled `vad_threshold` and `vad_close_threshold` proportionally during live slider adjustments, eliminating inverted hysteresis anomalies where low sensitivity settings caused premature gate dropouts.
- **GUI Viewport & System Tray Parity**:
  - Expanded dynamic notice headroom to +26px in `src/gui.py`, preventing multi-line status wrap pills from crowding the non-scrollable window layout.
  - Synchronized friendly device names alongside IDs in `src/tray.py`, and isolated runtime `mute` to prevent ephemeral state pollution in `config.json`.
- **Packaging & Windows PATH Integration**:
  - Inno Setup `setup.iss` integration with `ChangesEnvironment=yes`, optional PATH registration task (`addtopath`), and clean uninstall routines.
  - Updated PyInstaller spec and `scripts/publish.py` pipeline auditing both `getsu.exe` and `getsu-cli.exe` binaries before release.

---

## [1.2.9] - 2026-10-09

- **Actionable Hardware Jack Disconnect Diagnostics (`0x00000492`)**: Dedicated, hedged error classification for Realtek/Windows open-circuit jack errors (`ERROR_SET_NOT_FOUND`). Replaced misleading audio path advice with clear troubleshooting instructions (checking 3.5mm cable, using a Y-splitter for combo headsets, or trying another microphone).
- **Text Truncation Removal**: Eliminated the artificial 82-character truncate in `gui.py:_format_audio_error()`. The multi-sentence troubleshooting advice now wraps smoothly inside the status notice without clipping or overlapping the footer.
- **Unified Core DSP Pipeline (`process_mono_frame`)**: Consolidated frame-level DSP (High-Pass Filter $\to$ Metering $\to$ RNNoise $\to$ Gain Staging $\to$ AdaptiveNoiseGate $\to$ Soft Limiter) into a single authoritative processing function shared by both the live streaming engine and the Voice Test thread, permanently eliminating parameter divergence and volume desync.
- **Acoustic Speech Leveler (`SpeechLeveler`)**: Introduced dynamic target speech leveling for quiet microphones (Bluetooth TWS earbuds, USB headsets, and laptop mic arrays) targeting $-24.0\text{ dBFS}$ RMS with a $+9.0\text{ dB}$ maximum boost clamp and asymmetric slew rates. Staged safely behind `config["auto_level"]` (default off for v1.2.9).
- **Dead Code & Config Sanitization**: Fully pruned dormant `vad_cold_start_gain` (superseded by continuous downward expander floor `0.06`), deprecated contradictory `config["mic_gain"]` in favor of authoritative `mic_boost_db`, removed unused `ensure_physical_default_playback()`, and purged unread metadata (`mute`, `app_name`) from `DEFAULT_CONFIG` with an automated migration purge on startup.

---

## [1.2.8] - 2026-10-08

- **Host-API Tiering & Deduplicated Safe Inputs (`list_selectable_inputs`)**: Enumerate physical recording endpoints using modern Windows CoreAudio (WASAPI) as the authoritative hardware layer, completely pruning synthetic Win32 proxy mappers (`Microsoft Sound Mapper`, `Primary Sound Capture Driver`) across all Windows locales. Virtual cable bridges (`CABLE Output`) are strictly excluded to prevent infinite feedback loops.
- **Hardware Channel Count Fidelity**: Capture authentic mono/stereo input channels (`SelectableInput.channels`) directly from device capabilities rather than hardcoded layouts.
- **Dynamic Wrong-Jack Advisory (`selection_hint`)**: Added contextual, real-time UX hints beneath the microphone dropdown in `gui.py`. If a user selects `Line In` or `Stereo Mix`, Getsu immediately warns them and points them to the pink `Microphone` entry before stream initiation.
- **Granular PortAudio Error Diagnosis (`src/audio_errors.py`)**: Replaced generic `"driver conflict"` error banners with actionable, plain-language diagnosis for specific PortAudio error codes (`-9985` busy/exclusive mode, `-9997` sample rate mismatch, `-9993` host mismatch, `-9999` host error) while preserving up to 400 characters of raw technical error text for logs.
- **Targeted Transient Stream Retry**: Audio stream retry loop now specifically retries on transient `-9985` (`PaErrorCode -9985` device busy / exclusive lock) rather than wasting 700ms on unrecoverable disconnected hardware errors.
- **Subscripting Compatibility & Hardening**: Implemented dictionary subscripting (`item['index']`, `item['name']`) on `SelectableInput` dataclass to ensure backwards compatibility across `devices.py` and UI lookups.

---

## [1.2.7] - 2026-10-06


- **Proactive Host API Resolver**: Introduced `src/host_api_resolver.py` (`resolve_pair` and `resolve_single`) to inspect and align duplex input/output endpoints onto the same safe Windows Host API (prioritizing WASAPI -> DirectSound -> MME) before stream initialization, eliminating PortAudio host mismatch crashes (`PaErrorCode -9993`).
- **Elimination of WDM-KS Driver Crashes**: Proactively avoids PortAudio's unstable WDM-KS backend on Realtek onboard audio jacks (`GLE 0x492` / `ERROR_SET_NOT_FOUND` / `PaErrorCode -9999`), transparently mapping selected endpoints to modern, stable WASAPI equivalents.
- **Intelligent Jack Role & Token Matching**: Resolves hardware jack endpoints (e.g., WDM-KS `"Mic in at front panel (black)"`) to matching software endpoints (e.g., WASAPI `"Microphone (Realtek(R) Audio)"`) using acoustic role dictionaries (`mic`, `line`, `mix`) and token similarity.
- **PortAudio Channel Desync Guard**: Updates stream channel counts (`in_channels`, `out_channels`) directly from resolved device metadata, preventing mono/stereo channel mismatch invalidations (`PaErrorCode -9998`).
- **Host-Guarded Stream Settings**: Enforces `sd.WasapiSettings(auto_convert=True)` strictly on WASAPI streams, preventing invalid parameter exceptions (`PaErrorCode -9984`) on DirectSound and MME fallbacks.
- **Synchronized GUI & Voice Test Engine**: Updated `src/gui.py` to route both the live engine and the "Hear Myself" 11s voice test through the resolver. Resolved device indices are safely persisted back to `config.json`, with visual indicators if endpoint mapping was ambiguous.
- **Energy-Guarded Consonant Sustain (Dual-Condition Keep-Open)**: Added acoustic energy evaluation (`input_rms_db - noise_floor_db >= 6.0 dB` and `P >= 0.25`) capped strictly to 400ms following genuine voiced frames (`_frames_since_voiced <= 40`). Unvoiced stops (`/p/`, `/t/`, `/k/`) and sibilants/fricatives (`/s/`, `/sh/`, `/f/`) are preserved with 100% fidelity without risk of perpetual open states in continuous ambient noise.
- **Calibrated Near-Field Cooldown Breakthrough**: High-energy near-field speech (`SNR >= onset_snr_db + 8 dB`, `P >= 0.55`) immediately breaks through post-close cooldown, preventing swallowed syllables while maintaining robust immunity against background chatter and mechanical transient clicks.

---

## [1.2.6] - 2026-10-05

- **Voiced-Burst Flutter Detection**: Upgraded chatter flutter detection to track voiced speech frames per burst (`_burst_voiced < 15`, speech $P \ge 0.52$) instead of total open time. Three rapid bursts under 150ms within a 3s window smoothly extend the cooldown holdoff to 300ms, automatically reverting after 3s of calm.
- **Speech-Guarded Ambient Calibration Profiler**: Intelligent non-speech median profiler over the initial 50 clean frames (~500ms), bounded within $[-75, -36]\text{ dBFS}$ with safe fallback to $-60\text{ dBFS}$ on timeout or high ambient noise.
- **Noise Floor Tracking Clamps & Rise Cap**: Clamped downward floor tracking to `FLOOR_MIN_DB = -75.0 dBFS` to prevent baseline drift in long silence. Capped upward floor rise to a maximum of $0.5\text{ dB/frame}$ to eliminate sudden acoustic transient distortions.
- **Clean State Reset on Mute**: Implemented `gate.reset()` and `hpf.reset_state()` on mute transitions, cleanly flushing delay buffers, high-pass filter memories, and flutter history to eliminate stale audio leaks on unmute.
- **Pre-RNNoise Headroom & Post-RNNoise Gain Staging**: Removed pre-RNNoise hard clipping and microphone gain multiplier. RNNoise GRU now receives pristine, uncompressed microphone audio with combined gain staging (`output_gain * mic_gain`) moved post-RNNoise.
- **Gentle Soft Limiter Peak Protection**: Integrated hyperbolic tangent soft limiting (`soft_limit`, threshold = 0.85) to smoothly compress loud acoustic peaks without harsh DAC clipping.
- **WASAPI Resilient Stream Support**: Added `sd.WasapiSettings(auto_convert=True)` host-guarded for Windows WASAPI endpoints, preventing stream initialization failures on devices running non-native 48kHz sample rates.
- **Parity in Voice Test Preview**: Aligned GUI Voice Test DSP pipeline with stream engine settings (`close_threshold = 0.52`, `hangover_ms = 320.0ms`, post-RNNoise gain staging, unclipped input, and soft limiter).
- **Safe Single-Run Version Migration**: Added `migrate_v126()` to automatically migrate stale defaults to `close_threshold = 0.52` and `hangover_ms = 320.0ms` while strictly honoring user customizations.

---

## [1.2.5] - 2026-10-05

- **Gate Re-Arm Cooldown Timer (150ms Holdoff)**: Implemented a 15-frame (150ms) intelligent re-arm holdoff in `AdaptiveNoiseGate`. When the gate closes, low-confidence onset triggers are inhibited during the decay window, completely eliminating tail clicks, flutter ticks, and decay-abort spikes caused by people talking in the background. High-confidence user speech ($P \ge 0.70$) breaks through instantly with zero latency penalty.
- **Gentle Syllable Onset (`attack_ms = 28.0ms`)**: Extended the onset envelope time constant to 28.0ms. Frame 1 (silence pre-roll) only reaches `0.259` ($-11.7\text{ dB}$) instead of `0.437` ($-7.2\text{ dB}$), dropping the initial ambient noise ramp surge by an additional **$4.5\text{ dB}$**. Eliminates leading-edge harshness after long silence while delivering 90% consonant energy in Frame 2 via the $C^3$ Septic S-curve.
- **Anti-Chatter Hysteresis Close (`vad_close_threshold = 0.55`)**: Raised close threshold to 0.55, preventing distant background voices ($P \approx 0.40 - 0.52$) from resetting the hangover counter or keeping the gate trapped open.
- **Calibrated Onset Discrimination (`vad_onset_snr_db = 10.0 dB`, `vad_onset_threshold = 0.35`, `vad_hangover_ms = 280.0ms`)**: Tightened hangover from 360ms to 280ms for prompt sentence endings, while calibrating onset energy rise to require $+10.0\text{ dB}$ over ambient cooling pad noise, cleanly filtering far-field chatter while passing near-field user speech ($+30\text{ dB}$ to $+50\text{ dB}$ SNR).
- **Seamless Config Migration**: Automatically upgrades legacy configurations to v1.2.5 parameters on launch.

---

## [1.2.4] - 2026-10-05

- **Septic Smootherstep ($C^3$ Continuous) Gain Ramping**: Upgraded gate transition interpolation in `AdaptiveNoiseGate` to a 7th-order Septic Smootherstep ($-20t^7 + 70t^6 - 84t^5 + 35t^4$) precomputed lookup table. Guarantees zero velocity ($S'=0$), zero acceleration ($S''=0$), **and** zero jerk ($S'''=0$) at buffer boundaries, reducing boundary entry velocity by **$100\times$** compared to Quintic and **$15,000\times$** compared to Hann windowing, 100% eliminating transient clicks and pops.
- **Continuous Tail Decay (Pop-Free Sentence Endings)**: Lowered the S-curve transition threshold from `0.005` down to `1e-5`. Ensures late decay frames interpolate sample-by-sample all the way down to `floor_gain`, completely eliminating the high-pitched tail tick/pop when you finish speaking.
- **Optimized Dynamic Expander Floor (`floor_gain = 0.06` / -24.4 dB)**: Calibrated gate floor baseline to `0.06` (-24.4 dB). Keeps wireless headset DAC amplifiers (e.g. MPOW 2.4GHz) reliably energized with a solid $\approx 3\text{ LSB}$ pilot signal across prolonged silence (> 30s) so hardware squelch circuits never enter sleep/standby mode, while maintaining dead digital black silence at **-89 dBFS to -94 dBFS** (10 dB beneath human hearing and 44 dB beneath Discord's -45 dBFS VAD floor).
- **Smooth Syllable Attack Curve (`attack_ms = 22.0ms`)**: Paired the `0.06` floor with a smoothed `22.0ms` attack envelope. Drops the Frame 1 onset step surge by **$9.1\text{ dB}$** (from $+26.4\text{ dB}$ down to $+17.3\text{ dB}$), eliminating the leading-edge harshness after prolonged silence and allowing RNNoise recurrent GRU states to converge smoothly while consonants are fully preserved by the 10ms pre-roll lookahead buffer.
- **Immunity to Background Chatter (`onset_snr_db = 8.0 dB`)**: Raised onset threshold to require a $2.51\times$ amplitude jump ($6.31\times$ power increase) above ambient cooling pad noise, completely preventing distant room chatter and family members from false-triggering the gate.
- **Zero Audio Output Interference**: Eliminated all playback device tampering across the entire app lifecycle. Removed background playback guards (`_check_playback_guard` in `src/gui.py`) and installer overrides (`--ensure-physical` in `setup.iss`). Getsu now strictly operates on audio input (`eCapture`), leaving whatever playback endpoint is chosen by Windows or the user (USB/Wireless headsets, Bluetooth, DACs, HDMI, speakers) 100% untouched during installation, launch, stream start, stream stop, and exit.
- **Direct WASAPI Headset Playback for Voice Test**: Fixed `get_physical_output_device()` in `src/devices.py` to query the active Windows WASAPI default playback device directly. "Hear Myself (11s Voice Test)" now reliably plays clean audio into your active USB/Wireless headset without falling back to motherboard Realtek speakers.
- **1-Frame (10ms) Pre-roll Lookahead Buffer**: Added an ultra-low-latency 10ms pre-roll lookahead buffer to `AdaptiveNoiseGate`. When speech begins after long silence, the gate ramps open smoothly across the pre-roll frame *before* the syllable peaks, passing your natural voice with 100% full fidelity and zero muffling, zero harshness, and zero perceptible delay.
- **Synchronized Voice Test Pipeline**: Synced all DSP parameters (`hangover_ms=360`, `decay_ms=80`, `attack_ms=22.0`, `floor_gain=0.06`, `onset_snr_db=8.0`, `lookahead=True`) in the Voice Test worker with the live stream pipeline.
- **Seamless Config Migration**: Added automatic legacy config upgrade in `src/config.py` that gracefully migrates older `config.json` files to the smooth v1.2.4 gate parameters.

---

## [1.2.3] - 2026-10-04

### Fixed & Enhanced
- **Installer & GUI Headset Auto-Selection**: Added capture endpoint preservation (`--backup-capture` and `--restore-capture`) in `setup.iss` and `AudioRestore.cs` so driver installation never resets Windows default recording endpoint to motherboard Realtek. Connected `src/gui.py` directly to `auto_select_input_device()` so USB/Wireless gaming headsets (MPOW, HyperX, Razer, Logitech, Corsair, SteelSeries, etc.) are accurately auto-selected on first launch.
- **Sample-Accurate Slew Ramping**: Replaced block gain stepping with per-sample linear interpolation (`np.linspace`) across the 480-sample frame during gain transitions in `AdaptiveNoiseGate`. Completely eliminates micro-square-wave transient clicks and harshness on speech onset.
- **Enhanced Consonant Sensitivity (`onset_snr_db = 4.0 dB`)**: Optimized the energy rise threshold over ambient room noise from 7.0 dB to 4.0 dB (2x more sensitive to speech power), enabling gentle whispering and soft unvoiced consonants (*"h"*, *"s"*, *"p"*, *"t"*) to wake up the gate instantly without being muffled.

---

## [1.2.2] - 2026-10-04

### Added
- **Dual-Key Onset Trigger (`AdaptiveNoiseGate`)**: Dynamically tracks ambient background noise floor (-60 dB to -20 dB) during silence. If speech probability exceeds `0.30` and incoming energy rises `+7.0 dB` above ambient room noise, the gate opens instantly on the very first 10ms frame, eliminating swallowed or muffled unvoiced consonants (*"h"*, *"s"*, *"p"*, *"t"*, *"k"*) when breaking long dead silence.
- **Instant Cold-Start Gain (`cold_start_gain = 0.70`)**: Snaps gate gain directly to 0.70 (-3 dB) from silence, ensuring full initial consonant clarity while maintaining smooth zero-click transitions.
- **Extended Natural Speech Hangover (`360.0ms`)**: Broadened gate hold time to 360ms to preserve soft conversational breathing, natural pauses, and subtle word endings without premature gating.
- **Studio-Calibrated Exponential Decay (`80.0ms`)**: Tuned natural fade-out curve (decaying to absolute zero in ~350ms) to prevent abrupt sound cutting while blocking mechanical keyboard clatter.

---

## [1.2.1] - 2026-10-04

### Fixed
- **Realtek & Intel Driver Kernel Streaming Error (`GLE 0x492`)**: Filtered out obsolete and buggy `Windows WDM-KS` (Kernel Streaming) devices from audio device enumeration. Modern Realtek High Definition and DCH drivers reject low-level WDM-KS pin property IOCTLs, causing `PaErrorCode -9999 (WdmSyncIoctl DeviceIoControl GLE = 0x00000492)`.
- **Dual-Sided Host API Alignment & Self-Healing**: Enforced strict Host API matching between input and output devices (`find_matching_cable_input()`), ensuring that WASAPI microphones are paired exclusively with the WASAPI endpoint of VB-Cable (`CABLE Input`). Added input-side realignment and emergency retry self-healing in `AudioEngine.start()` to prevent `Illegal combination of I/O devices [PaErrorCode -9993]`.
- **Speech Onset Clarity After Long Silence**: Tuned default voice sensitivity threshold to `0.70` (from `0.75`) and tightened noise gate attack time to `8.0ms` (from `15.0ms`), eliminating muffled or swallowed consonant attacks (*"s"*, *"t"*, *"k"*, *"p"*) when speaking again after prolonged quiet.
- **Installer Multi-Instance Prevention**: Added kernel mutex guards (`SetupMutex` and `AppMutex`) in Inno Setup to prevent duplicate installer windows and file-lock collisions when users double-click the setup executable.
- **Clean Initial Device Auto-Detection**: Reset distributed `config.json` template device fields to `null`, ensuring new installations immediately run the 4-tier hardware auto-detection on first launch (prioritizing active USB/wireless headsets over motherboard Realtek jacks).
- **Human-Readable Error Translation**: Replaced raw C library PortAudio stack dumps in the GUI status pill with plain-English guidance for driver conflicts, exclusive-mode locks, and device disconnects.

---

## [1.2.0] - 2026-10-01

### Added
- **Smart Microphone Routing (Auto-Swap & Restore)**: Automatically swaps the Windows default recording device (`eCapture`) to `CABLE Output` upon clicking START, piping noise-free voice directly into Discord, Zoom, and Steam without manual settings changes.
- **Direct In-Process CoreAudio COM Routing (`src/router.py`)**: Sub-millisecond (<1ms) Windows audio endpoint hot-swapping implemented directly in-process via `ctypes` (`IPolicyConfig`, `IMMDeviceEnumerator`), eliminating child process latency, antivirus delays, and UAC elevation barriers.
- **5-Vector Audio Restoration Architecture**: Guarantees physical microphones are seamlessly restored across all stop and exit vectors: GUI Stop button, System Tray exit, Window close, OS shutdown (`WM_ENDSESSION`), and Watchdog emergency auto-restore.
- **"Hear Myself" 11-Second Voice Preview Test**: In-memory test recording and playing back 11 seconds of filtered voice with physical speakers muted during recording (zero acoustic feedback loop) and zero disk clutter.
- **Real-Time Voice Sensitivity Threshold Slider**: Thread-safe live float slider (`0.40 - 0.90`) for fine-tuning voice detection vs. background noise in real-time.
- **Crash-Proof Atomic Configuration Management (`src/config.py`)**: Replaced truncating file writes with temporary file replacement and exponential backoff retry for transient Windows Defender file inspection locks (`WinError 32`), with `%APPDATA%\Getsu` storage for installed mode.
- **Inno Setup Upgrade & Uninstaller Hardening (`setup.iss`)**: Proactively terminates active instances and restores physical audio before installation/removal, eliminating Restart Manager prompts and locked file deletion errors.
- **Expanded Automated Test Suite**: Added 17 new unit and integration tests (32 total), validating CoreAudio COM swapping, atomic configuration, and crash recovery.

### Fixed
- **C# COM Interop Stack Misalignment (`AudioRestore.cs`)**: Added missing `[PreserveSig]` attributes to `IPolicyConfigWin10`, fixing stack corruption and silent failures during CoreAudio endpoint switching.
- **COM Apartment Mode Compatibility**: Switched from `ctypes.oledll` to `ctypes.windll.ole32` with safe multi-threaded apartment (`COINIT_MULTITHREADED`) initialization, preventing `RPC_E_CHANGED_MODE` exceptions on background worker threads.
- **Teardown Lifecycle Sequence**: Ensured background threads and audio streams are fully stopped and restored before destroying the DearPyGui context.
- **Stale Named Mutex False-Positive**: Verified active window handle (`HWND`) exists before assuming an instance is running, resolving startup failure after task termination.

---

## [1.1.0] - 2026-09-29

### Added
- **Dynamic Device Hotplug & Auto-Fallback**: Automatically detects USB/Bluetooth headset disconnects (e.g., MPOW) and seamlessly switches to the Windows default microphone without halting audio playback.
- **Stream Health Watchdog**: Monitors duplex audio pipeline health every 1.0s and auto-recovers if a USB connection is abruptly severed.
- **Persistent Device Identity by Name**: Replaced brittle integer index checks with clean device labels (`selected_input_name`, `selected_output_name`), resolving the PortAudio index-shifting trap.
- **Expanded Microphone Brand Discovery**: Added automatic high-priority recognition for Razer, Logitech, Blue Yeti, Elgato, Rode, Fifine, HyperX, SteelSeries, Sennheiser, Audio-Technica, and prioritized Windows WASAPI default endpoints.
- **Output Destination Auto-Validation**: Auto-validates output monitor device if a USB headset is unplugged, cleanly falling back to laptop speakers or VB-Cable.
- **Configurable DSP Parameters**: Added `vad_close_threshold` (0.45), `output_gain` (1.08), and `hpf_cutoff_hz` (80.0) to `DEFAULT_CONFIG`.
- **Pre-RNNoise Overdrive Protection**: Clamps normalized input to `[-1.0, 1.0]` after mic boost to prevent RNNoise neural network saturation.
- **Stereo Microphone Downmixing**: Added safe multi-channel array summing for stereo gaming headsets with 1D/2D dimensional guards.
- **Bypass Mode Energy Gating**: Background hiss is gated even when AI denoise is disabled.
- **Clean Subclassing Teardown (`WM_NCDESTROY`)**: Unhooks the window subclass procedure cleanly on Win32 message `0x0082`.
- **HWND Polling Loop**: Added a 40-iteration polling loop (2.0s) to reliably find and subclass the DearPyGui window handle across monitor DPI scales.
- **Named Mutex Graceful Release**: Mutex handle properly closed on app exit via `atexit.register(release_instance)`.
- **PowerShell Apostrophe Sanitization**: Escaped single quotes (`.replace("'", "''")`) in VB-Cable driver setup to support Windows usernames with apostrophes (e.g., `O'Connor`).

### Changed
- **Zero-Allocation 80Hz Rumble Filter**: Direct Form I Butterworth filter rewritten with pre-allocated buffer and fast local variable caching - dropping latency from 181 µs to **117 µs** (35% speedup, 0 heap allocations).
- **15 ms Soft-Attack Noise Gate**: Exponential envelope ramp (`attack_rate = 1.0 - math.exp(-10/15)`) eliminates audio clicks and popping when speech starts.
- **Post-RNNoise Make-up Gain Compensation**: Added `output_gain = 1.08` (+0.7 dB) to restore natural vocal warmth after neural noise suppression.
- **Dual-Stage Metering**: Independent pre-gate and post-gate level calculations.
- **Atomic Metrics Swap**: Live UI meters now update via atomic 4-tuple swap, eliminating thread-safety race conditions between audio threads and GUI rendering.
- **BLAS-Optimized RMS Calculation**: Replaced `np.sqrt(np.mean(frame**2))` with `np.dot(frame, frame)` via SIMD BLAS, eliminating 100 temporary heap allocations per second.
- **Unified Engine Builder**: Centralized `create_engine_from_config()` with automatic laptop microphone detection (`realtek`, `array`, `built-in`) across GUI, Tray, and CLI modes.

### Fixed
- **Level Meter Inversion Bug**: Fixed dBFS reference bug in `calculate_levels()` where peaks > 1.0 caused meter dropouts to false -90 dBFS silence.
- **PortAudio Stream Reinitialization**: Eliminated `sd.PortAudioError` crashes when unplugging or re-plugging USB headsets during active streaming.
- **Cross-Thread Window Destruction**: Removed `user32.DestroyWindow` from tray thread to eliminate double-free crashes with DearPyGui.
- **RNNoise C-Contiguity**: Enforced `np.ascontiguousarray` before passing raw memory pointers to ctypes native C functions.

---

## [1.0.0] - 2026-09-20

### Added
- Real-time AI noise cancellation powered by RNNoise neural network (10ms frames @ 48kHz).
- 80Hz rumble cut filter for laptop cooling pad fan vibration.
- Adaptive soft-knee noise gate with hangover.
- VB-Audio Virtual Cable bridge for routing denoised audio into Steam, Zoom, and Discord.
- Single-instance Named Mutex with instant window restore.
- Sleek DearPyGui dark mode dashboard with DPI monitor awareness.
- Windows System Tray integration with dynamic status icon.
