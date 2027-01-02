"""Real Chrome behavior of the public synthetic design-interface component.

This is one pytest case in the existing suite, not a consumer homologation.
No dependency installation, external navigation, privileged browser or sandbox override.
The confirmation harness is synthetic, not an application API or persistence.
Computed CSS and Chromium AX observations are not pixel analysis, screen-reader
homologation or evidence of OS-wide network/filesystem/credential isolation.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import runpy
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "operational-submit.html"
FIXTURE_SHA256 = "d9628488a69f2a430875b3a6edc4dda4cf28a8d64199e462668dc2d041102412"
FIXTURE_BYTES = 4257
TAB, ENTER, SPACE = "\ue004", "\ue007", "\ue00d"
ELEMENT_KEY = "element-6066-11e4-a52e-4f735466cecf"
SNAPSHOT = """
const box = id => {
  const e = document.getElementById(id), r = e.getBoundingClientRect();
  return [r.x, r.y, r.width, r.height];
};
const submit = document.getElementById('submit');
const status = document.getElementById('status');
const style = getComputedStyle(submit);
const background = getComputedStyle(document.getElementById('component')).backgroundColor;
return {
  viewport: [innerWidth, innerHeight],
  scrollWidth: document.documentElement.scrollWidth,
  reduced: matchMedia('(prefers-reduced-motion: reduce)').matches,
  variant: document.documentElement.dataset.negative,
  focus: document.activeElement.id,
  entered: document.getElementById('description').value === 'registro ficticio',
  inputFocusVisible: document.getElementById('description').matches(':focus-visible'),
  inputOutline: (() => {
    const s = getComputedStyle(document.getElementById('description'));
    return [s.outlineStyle, parseFloat(s.outlineWidth), s.outlineColor, parseFloat(s.outlineOffset)];
  })(),
  inputColors: (() => {
    const s = getComputedStyle(document.getElementById('description'));
    return [s.color, s.backgroundColor];
  })(),
  visibleFocus: submit.matches(':focus-visible'),
  outline: [style.outlineStyle, parseFloat(style.outlineWidth), style.outlineColor,
            parseFloat(style.outlineOffset)],
  colors: [style.color, style.backgroundColor, getComputedStyle(status).color,
           getComputedStyle(status).backgroundColor, background],
  duration: style.transitionDuration,
  boxes: ['component', 'description', 'submit', 'status'].map(box),
  pending: submit.getAttribute('aria-disabled'),
  counts: document.getElementById('result').textContent,
  status: status.textContent,
};
"""


class BrowserProtocolError(RuntimeError):
    """The real browser transport or capability is unavailable."""


class Driver:
    def __init__(self, port: int) -> None:
        self.port = port
        self.session = ""

    def request(self, method: str, route: str, body: Any = None) -> Any:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            payload = None if body is None else json.dumps(body)
            connection.request(method, route, payload, {"Content-Type": "application/json"})
            response = connection.getresponse()
            value = json.loads(response.read())["value"]
            if response.status != 200:
                category = value.get("error") if isinstance(value, dict) else None
                admitted = {"session not created", "invalid argument", "unknown error",
                            "unsupported operation", "unknown command", "timeout"}
                stage = "SESSION" if route == "/session" else "COMMAND"
                reason = category if isinstance(category, str) and category in admitted else "unclassified"
                raise BrowserProtocolError(f"WebDriver {stage}: {reason}")
            return value
        except (OSError, ValueError, KeyError, http.client.HTTPException) as exc:
            raise BrowserProtocolError("WebDriver transport unavailable") from exc
        finally:
            connection.close()

    def call(self, method: str, suffix: str, body: Any = None) -> Any:
        return self.request(method, f"/session/{self.session}{suffix}", body)

    def cdp(self, command: str, parameters: dict[str, Any]) -> Any:
        return self.call("POST", "/goog/cdp/execute", {"cmd": command, "params": parameters})

    def keys(self, *keys: str) -> None:
        actions = [
            {"type": event, "value": key}
            for key in keys
            for event in ("keyDown", "keyUp")
        ]
        self.call("POST", "/actions", {"actions": [{"type": "key", "id": "keyboard", "actions": actions}]})

    def click_confirmation(self) -> None:
        element = self.call("POST", "/element", {"using": "css selector", "value": "#confirm"})
        self.call("POST", f"/element/{element[ELEMENT_KEY]}/click", {})

    def snapshot(self) -> dict[str, Any]:
        return self.call("POST", "/execute/sync", {"script": SNAPSHOT, "args": []})


def available_binaries() -> tuple[str, str] | None:
    chrome = shutil.which("google-chrome") or shutil.which("google-chrome-stable")
    driver = shutil.which("chromedriver")
    if not driver and os.environ.get("CHROMEWEBDRIVER"):
        driver = shutil.which(str(Path(os.environ["CHROMEWEBDRIVER"]) / "chromedriver"))
    if not chrome or not driver or os.name != "posix":
        return None
    return str(Path(chrome).resolve(strict=True)), str(Path(driver).resolve(strict=True))


def local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for_driver(driver: Driver, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and process.poll() is None:
        try:
            if driver.request("GET", "/status")["ready"]:
                return
        except BrowserProtocolError:
            pass
        time.sleep(0.1)
    raise BrowserProtocolError("ChromeDriver did not start")


def signal_driver_group(pgid: int, sig: int) -> bool:
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        return False
    return True


def reap_driver(process: subprocess.Popen) -> None:
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired as exc:
        raise BrowserProtocolError("ChromeDriver leader did not exit during cleanup") from exc


def wait_for_group_exit(process: subprocess.Popen) -> bool:
    deadline = time.monotonic() + 3
    while True:
        process.poll()  # Reap the leader; its exit alone does not prove group exit.
        if not signal_driver_group(process.pid, 0):
            reap_driver(process)
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def cleanup_driver(process: subprocess.Popen) -> None:
    # Popen created this process group with start_new_session=True. Do not
    # enumerate/signal unrelated processes. This is best-effort group cleanup:
    # escaped descendants and reuse of a PID/group ID cannot be ruled out.
    # Stop signaling permanently as soon as absence is observed.
    if not signal_driver_group(process.pid, signal.SIGTERM):
        reap_driver(process)
        return
    if wait_for_group_exit(process):
        return
    if not signal_driver_group(process.pid, signal.SIGKILL):
        reap_driver(process)
        return
    if not wait_for_group_exit(process):
        reap_driver(process)
        raise BrowserProtocolError("ChromeDriver process group still present after bounded cleanup")


def clean_environment(home: Path) -> dict[str, str]:
    return {"HOME": str(home), "TMPDIR": str(home), "PATH": os.defpath, "LANG": "C.UTF-8"}


def launch_flags(home: Path) -> list[str]:
    return ["--headless", "--disable-background-networking", "--no-first-run",
            f"--user-data-dir={home / 'profile'}"]


def singleton_path_fits(home: Path) -> bool:
    # Worst of Chromium's branded/unbranded temp-name templates plus the
    # actual singleton filename, including separator bytes. Linux needs NUL.
    suffix = b"/org.chromium.Chromium.XXXXXX/SingletonSocket"
    return len(os.fsencode(home)) + len(suffix) < 108


def private_browser_home(home: Path) -> None:
    home.mkdir(mode=0o700)
    info = home.stat()
    assert not home.is_symlink() and info.st_uid == os.geteuid() and info.st_mode & 0o777 == 0o700
    assert singleton_path_fits(home), "Browser temporary path too long"


def direct_launch_receipt(returncode: int | None, sentinel_present: bool, timed_out: bool,
                          stderr_sample: bytes, truncated: bool) -> dict[str, Any]:
    # Observation categories only. No raw stderr, paths, URL, environment,
    # arbitrary exception strings or output is included in the receipt.
    sample = stderr_sample.lower()
    patterns = {
        "SOCKET_PATH_TOO_LONG": (b"socket path too long",),
        "SANDBOX_UNAVAILABLE": (b"no usable sandbox", b"setuid sandbox helper binary was found"),
        "NAMESPACE_PERMISSION": (b"failed to move to new namespace",),
        "LOADER_DEPENDENCY": (b"error while loading shared libraries",),
        "PERMISSION_DENIED": (b"permission denied", b"operation not permitted"),
        "PROFILE_SINGLETON": (b"failed to create a processsingleton", b"singleton lock held",
                              b"failed to create socket directory"),
    }
    found = [category for category, needles in patterns.items() if any(needle in sample for needle in needles)]
    if not found:
        found = ["UNCLASSIFIED" if sample else "NO_STDERR_OBSERVED"]
    return {
        "exit_code": returncode if returncode is not None and returncode >= 0 else None,
        "signal": -returncode if returncode is not None and returncode < 0 else None,
        "sentinel_present": sentinel_present,
        "timed_out": timed_out,
        "stderr_categories": found,
        "stderr_sample_truncated": truncated,
    }


def browser_preflight(tmp_path: Path, binaries: tuple[str, str], record: dict[str, Any]) -> None:
    if os.geteuid() == 0:
        raise BrowserProtocolError("PREFLIGHT: root browser refused")
    home = tmp_path / "preflight"
    private_browser_home(home)
    env = clean_environment(home)
    versions = []
    for executable in binaries:
        try:
            completed = subprocess.run([executable, "--version"], cwd=home, env=env,
                                       capture_output=True, check=True, timeout=10, text=True)
        except (OSError, subprocess.SubprocessError):
            raise BrowserProtocolError("PREFLIGHT: version unavailable") from None
        match = re.search(r"\b\d+\.\d+\.\d+\.\d+\b", completed.stdout)
        if not match:
            raise BrowserProtocolError("PREFLIGHT: version unrecognized")
        versions.append(match.group())
    record["launch_versions"] = versions
    record["launcher_sha256"] = [hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in binaries]
    if versions[0].split(".")[:3] != versions[1].split(".")[:3]:
        raise BrowserProtocolError("PREFLIGHT: browser/driver build differs")
    sentinel = "AC4_SYNTHETIC_BROWSER_PREFLIGHT"
    # Chrome 159's Unix-domain singleton socket must fit sun_path[108].
    # Keep a private short TMPDIR; never change sandbox or host policy.
    record["direct_tmpdir_bytes"] = len(os.fsencode(home))
    with tempfile.TemporaryFile(mode="w+b", dir=home) as stderr:
        try:
            process = subprocess.Popen(
                [binaries[0], *launch_flags(home), "--dump-dom", f"data:text/html,<p>{sentinel}</p>"],
                cwd=home, env=env, stdout=subprocess.PIPE, stderr=stderr, start_new_session=True,
            )
        except OSError:
            record["direct_launch"] = "LAUNCHER_OS_ERROR"
            raise BrowserProtocolError("PREFLIGHT: direct launcher unavailable") from None
        output = b""
        timed_out = False
        try:
            try:
                output, _ = process.communicate(timeout=20)
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                output = exc.stdout or b""
        finally:
            observed_returncode = process.returncode
            try:
                cleanup_driver(process)
            finally:
                stderr.seek(0)
                sample = stderr.read(65537)
                record["direct_launch_receipt"] = direct_launch_receipt(
                    observed_returncode, f"<p>{sentinel}</p>".encode() in output,
                    timed_out, sample[:65536], len(sample) > 65536,
                )
        diagnostic = json.dumps(record["direct_launch_receipt"], sort_keys=True, separators=(",", ":"))
        if timed_out:
            raise BrowserProtocolError("PREFLIGHT: direct launch timeout; " + diagnostic)
        if observed_returncode != 0 or not record["direct_launch_receipt"]["sentinel_present"]:
            raise BrowserProtocolError("PREFLIGHT: direct launch failed; " + diagnostic)
    record["direct_launch"] = "PASS"


@contextmanager
def browser(tmp_path: Path, binaries: tuple[str, str]):
    chrome, executable = binaries
    home = tmp_path / "home"
    private_browser_home(home)
    environment = clean_environment(home)
    driver = Driver(local_port())
    # ChromeDriver's default listener accepts local connections only.
    process = subprocess.Popen(
        [executable, f"--port={driver.port}"], cwd=home, env=environment,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    try:
        wait_for_driver(driver, process)
        result = driver.request("POST", "/session", {
            "capabilities": {"alwaysMatch": {
                "browserName": "chrome",
                "goog:chromeOptions": {"binary": chrome, "args": launch_flags(home)},
            }},
        })
        driver.session = result["sessionId"]
        caps = result["capabilities"]
        driver.call("POST", "/timeouts", {"script": 5000, "pageLoad": 5000, "implicit": 0})
        yield driver, caps
    finally:
        try:
            if driver.session:
                driver.call("DELETE", "")
        finally:
            cleanup_driver(process)


def load_fixture(driver: Driver, uri: str, variant: str, width: int, height: int, reduced: bool) -> None:
    driver.cdp("Emulation.setDeviceMetricsOverride", {
        "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
    })
    driver.cdp("Emulation.setEmulatedMedia", {
        "media": "", "features": [{"name": "prefers-reduced-motion", "value": "reduce" if reduced else "no-preference"}],
    })
    # Fragment navigation alone would preserve the previous synthetic state.
    driver.call("POST", "/url", {"url": "about:blank"})
    driver.call("POST", "/url", {"url": uri + ("#" + variant if variant else "")})


def navigate(driver: Driver, uri: str, variant: str, width: int, height: int, reduced: bool) -> None:
    load_fixture(driver, uri, variant, width, height, reduced)
    initial = driver.snapshot()
    assert initial["viewport"] == [width, height]
    assert initial["reduced"] is reduced
    assert initial["variant"] == variant
    assert initial["counts"] == "Aceitos: 0 · Confirmados: 0"
    assert initial["pending"] == "false"


def rgb(value: str) -> tuple[float, float, float, float]:
    match = re.fullmatch(r"rgba?\((\d+(?:\.\d+)?),\s*(\d+(?:\.\d+)?),\s*(\d+(?:\.\d+)?)(?:,\s*(\d+(?:\.\d+)?))?\)", value)
    assert match, "Unexpected computed color syntax"
    channels = tuple(float(item) for item in match.groups()[:3])
    alpha = float(match.group(4) or 1)
    assert all(0 <= channel <= 255 for channel in channels) and 0 <= alpha <= 1
    return (*channels, alpha)


def luminance(color: tuple[float, float, float, float]) -> float:
    values = [channel / 255 for channel in color[:3]]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in values]
    return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))


def contrast(foreground: str, background: str) -> float:
    fg, bg = rgb(foreground), rgb(background)
    assert bg[3] == 1, "Background must be opaque in this fixture"
    blended = tuple(fg[i] * fg[3] + bg[i] * (1 - fg[3]) for i in range(3))
    low, high = sorted((luminance((*blended, 1)), luminance(bg)))
    return (high + 0.05) / (low + 0.05)


def stable_layout(before: dict[str, Any], after: dict[str, Any]) -> bool:
    return all(abs(old - new) <= 0.5 for old_box, new_box in zip(before["boxes"], after["boxes"], strict=True)
               for old, new in zip(old_box, new_box, strict=True))


def visible_action(snapshot: dict[str, Any]) -> bool:
    width, height = snapshot["viewport"]
    x, y, w, h = snapshot["boxes"][2]
    return snapshot["scrollWidth"] <= width and 0 <= x < x + w <= width and 0 <= y < y + h <= height


def visual_measurements(snapshot: dict[str, Any], baseline: dict[str, Any], *, keyboard: bool) -> dict[str, Any]:
    style, outline_width, outline_color, offset = snapshot["outline"]
    text, button, feedback, feedback_bg, component = snapshot["colors"]
    focus_ratio = contrast(outline_color, component)
    return {
        "focus": snapshot["focus"] == "submit",
        "focus_visible": not keyboard or (snapshot["visibleFocus"] and style != "none"
                                         and outline_width >= 2 and offset >= 0 and focus_ratio >= 3),
        "focus_ratio": round(focus_ratio, 3),
        "button_ratio": round(contrast(text, button), 3),
        "status_ratio": round(contrast(feedback, feedback_bg), 3),
        "layout": stable_layout(baseline, snapshot) and visible_action(snapshot),
        "duration": snapshot["duration"],
    }


def evaluate_visual(snapshot: dict[str, Any], measure: dict[str, Any], reduced: bool) -> set[str]:
    errors = set()
    if not measure["focus"] or not measure["focus_visible"]:
        errors.add("focus")
    # Compare unrounded values for the actual assertion.
    text, button, feedback, feedback_bg, _ = snapshot["colors"]
    if contrast(text, button) < 4.5 or contrast(feedback, feedback_bg) < 4.5:
        errors.add("contrast")
    if not measure["layout"]:
        errors.add("layout")
    duration = measure["duration"]
    assert re.fullmatch(r"\d+(?:\.\d+)?s", duration), "Unexpected transition-duration syntax"
    if (float(duration[:-1]) == 0) != reduced:
        errors.add("motion")
    return errors


def behavior(snapshot: dict[str, Any], accepted: int, confirmed: int, pending: bool) -> set[str]:
    errors = set()
    if snapshot["counts"] != f"Aceitos: {accepted} · Confirmados: {confirmed}":
        errors.add("counts")
    if snapshot["pending"] != str(pending).lower():
        errors.add("pending")
    expected = ("Envio simulado em andamento." if pending else
                "Envio simulado concluído." if confirmed else "Pronto para enviar.")
    if snapshot["status"] != expected:
        errors.add("feedback")
    return errors


def ax_value(node: dict[str, Any], key: str) -> Any:
    return node.get(key, {}).get("value")


def ax_property(node: dict[str, Any], key: str) -> Any:
    values = [item["value"]["value"] for item in node.get("properties", []) if item["name"] == key]
    assert len(values) <= 1
    return values[0] if values else None


def ax_observation(driver: Driver, snapshot: dict[str, Any]) -> dict[str, bool]:
    response = driver.cdp("Accessibility.getFullAXTree", {})
    nodes = {node["nodeId"]: node for node in response["nodes"]}
    visible = [node for node in nodes.values() if not node["ignored"]]

    def one(role: str, name: str | None = None) -> dict[str, Any]:
        found = [node for node in visible if ax_value(node, "role") == role and
                 (name is None or ax_value(node, "name") == name)]
        assert len(found) == 1, "AX node missing/ambiguous"
        return found[0]

    field = one("textbox", "Descrição sintética")
    button = one("button", "Enviar simulação")
    root = driver.cdp("DOM.getDocument", {"depth": 0})["root"]["nodeId"]
    node_id = driver.cdp("DOM.querySelector", {"nodeId": root, "selector": "#status"})["nodeId"]
    assert isinstance(node_id, int) and node_id > 0, "Status DOM node missing"
    backend_id = driver.cdp("DOM.describeNode", {"nodeId": node_id})["node"]["backendNodeId"]
    assert isinstance(backend_id, int) and backend_id > 0, "Status backend node missing"
    matching = [node for node in visible if node.get("backendDOMNodeId") == backend_id and
                ax_value(node, "role") == "status"]
    assert len(matching) == 1, "Status AX node missing/ambiguous"
    status = matching[0]
    pending = snapshot["pending"] == "true"
    focus = field if snapshot["focus"] == "description" else button
    pending_ids = list(status.get("childIds", []))
    descendants = set()
    while pending_ids:
        node_id = pending_ids.pop()
        if node_id in descendants:
            continue
        descendants.add(node_id)
        pending_ids.extend(nodes[node_id].get("childIds", []))
    feedback = any(
        ax_value(nodes[node_id], "role") == "StaticText" and
        ax_value(nodes[node_id], "name") == snapshot["status"] for node_id in descendants
    )
    observation = {
        "input_label": ax_value(field, "name") == "Descrição sintética",
        "input_required": ax_property(field, "required") is True,
        "button_name": ax_value(button, "name") == "Enviar simulação",
        "button_focusable": ax_property(button, "focusable") is True,
        "focused": ax_property(focus, "focused") is True,
        "disabled_state": (ax_property(button, "disabled") is True) == pending,
        "status_live_polite": ax_property(status, "live") == "polite",
        "status_feedback": feedback,
    }
    assert all(observation.values()), observation
    return observation


def inspect_case(driver: Driver, uri: str, variant: str, width: int, height: int, reduced: bool) -> dict[str, Any]:
    navigate(driver, uri, variant, width, height, reduced)
    return inspect_loaded_case(driver, variant, width, height, reduced)


def inspect_loaded_case(driver: Driver, variant: str, width: int, height: int, reduced: bool) -> dict[str, Any]:
    driver.cdp("Accessibility.enable", {})
    driver.keys(TAB)
    focused = driver.snapshot()
    assert focused["focus"] == "description" and focused["inputFocusVisible"], "Tab failed to reach input"
    style, width_px, outline, offset = focused["inputOutline"]
    assert style != "none" and width_px >= 2 and offset >= 0
    assert contrast(outline, focused["colors"][4]) >= 3
    assert contrast(*focused["inputColors"]) >= 4.5
    ax_frames = [ax_observation(driver, focused)]
    driver.keys(*"registro ficticio", TAB)
    baseline = driver.snapshot()
    assert baseline["focus"] == "submit" and baseline["entered"], "Keyboard input or Tab failed"
    ax_frames.append(ax_observation(driver, baseline))
    driver.keys(ENTER)
    pending = driver.snapshot()
    ax_frames.append(ax_observation(driver, pending))
    driver.keys(SPACE)
    repeated = driver.snapshot()
    ax_frames.append(ax_observation(driver, repeated))
    driver.click_confirmation()
    confirmed = driver.snapshot()
    ax_frames.append(ax_observation(driver, confirmed))
    driver.keys(SPACE)
    second = driver.snapshot()
    ax_frames.append(ax_observation(driver, second))
    driver.click_confirmation()
    finished = driver.snapshot()
    ax_frames.append(ax_observation(driver, finished))
    frames = (baseline, pending, repeated, confirmed, second, finished)
    assert all(frame["viewport"] == [width, height] and frame["reduced"] is reduced for frame in frames)
    expected = ((0, 0, False), (1, 0, True), (1, 0, True), (1, 1, False), (2, 1, True), (2, 2, False))
    measures = [visual_measurements(frame, baseline, keyboard=index not in (3, 5))
                for index, frame in enumerate(frames)]
    visual = [evaluate_visual(frame, measure, reduced) for frame, measure in zip(frames, measures, strict=True)]
    actions = [behavior(frame, *values) for frame, values in zip(frames, expected, strict=True)]
    return {
        "variant": variant or "positive", "viewport": [width, height], "reduced": reduced,
        "visual_errors": [sorted(errors) for errors in visual],
        "behavior_errors": [sorted(errors) for errors in actions],
        "measurements": measures,
        "accessibility_tree": ax_frames,
        # Record only fixed-shape numerics/booleans or classifications, never arbitrary DOM text.
        "observed_pending": [frame["pending"] == "true" for frame in frames],
        "observed_counts": [parse_counts(frame["counts"]) for frame in frames],
        "observed_layout": [frame["boxes"] for frame in frames],
    }


def parse_counts(value: str) -> list[int]:
    matched = re.fullmatch(r"Aceitos: (\d+) · Confirmados: (\d+)", value)
    assert matched, "Unexpected synthetic counts"
    return [int(item) for item in matched.groups()]


def assert_discriminator(result: dict[str, Any], variant: str) -> None:
    visual = set().union(*(set(errors) for errors in result["visual_errors"]))
    behavior_errors = result["behavior_errors"]
    if variant in {"focus", "contrast", "layout", "motion"}:
        assert visual == {variant} and not any(behavior_errors), result
    elif variant == "handler":
        assert not visual and "counts" in behavior_errors[1] and "pending" in behavior_errors[1], result
    elif variant == "duplicate":
        assert not visual and not behavior_errors[1] and "counts" in behavior_errors[2], result
        assert result["observed_counts"][2] == [2, 0], result
    elif variant == "premature":
        assert not visual and behavior_errors[1] == ["feedback"], result
        assert result["observed_counts"][1] == [1, 0] and result["observed_pending"][1], result
    else:
        assert not visual and not any(behavior_errors), result


def safe_version(value: Any) -> str:
    # Capabilities are external data: version fields only, never paths, raw caps or command lines.
    match = re.match(r"\d+(?:\.\d+)+", value or "")
    return match.group(0) if match else "UNKNOWN"


class CheckoutIdentityError(RuntimeError):
    """Only an observed valid Git SHA and valid different event SHA establish stale checkout."""

    def __init__(self, reason: str, checkout: str | None, event_sha: str | None) -> None:
        self.receipt = {
            "result": "NOT_VERIFIABLE_STALE_CHECKOUT" if reason == "STALE_CHECKOUT" else "NOT_VERIFIABLE_CHECKOUT_IDENTITY",
            "checkout_identity_reason": reason,
            "observed_checkout_sha": checkout,
            "event_sha": event_sha,
        }
        super().__init__(self.receipt["result"] + ": " + reason)


def runner_metadata() -> dict[str, str]:
    def safe_env(name: str, pattern: str) -> str:
        value = os.environ.get(name, "")
        return value if re.fullmatch(pattern, value) else "UNKNOWN"

    raw_event = os.environ.get("GITHUB_SHA", "")
    event_sha = raw_event if re.fullmatch(r"[a-f0-9]{40}", raw_event) else None
    try:
        checkout = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).parent, capture_output=True, text=True,
            check=True, timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise CheckoutIdentityError("CHECKOUT_UNAVAILABLE", None, event_sha) from None
    if not re.fullmatch(r"[a-f0-9]{40}", checkout):
        raise CheckoutIdentityError("CHECKOUT_SHA_MALFORMED", None, event_sha)
    if event_sha is None:
        reason = "EVENT_SHA_MISSING" if not raw_event else "EVENT_SHA_MALFORMED"
        raise CheckoutIdentityError(reason, checkout, None)
    if checkout != event_sha:
        raise CheckoutIdentityError("STALE_CHECKOUT", checkout, event_sha)
    return {
        "checkout": checkout, "run_id": safe_env("GITHUB_RUN_ID", r"\d+"),
        "attempt": safe_env("GITHUB_RUN_ATTEMPT", r"\d+"),
        "runner_os": safe_env("RUNNER_OS", r"[A-Za-z0-9_-]{1,40}"),
        "runner_arch": safe_env("RUNNER_ARCH", r"[A-Za-z0-9_-]{1,40}"),
        "image_os": safe_env("ImageOS", r"[A-Za-z0-9_.-]{1,60}"),
        "image_version": safe_env("ImageVersion", r"[A-Za-z0-9_.-]{1,60}"),
    }


def direct_main_browser_scope(checkout: str) -> tuple[str, bool]:
    # Only the official opt-in measurement route may read the canonical local admission.
    guards = {
        "GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "crgasparoto-br/skill",
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
        "GITHUB_WORKFLOW_REF": "crgasparoto-br/skill/.github/workflows/controller-baseline.yml@refs/heads/main",
        "GITHUB_WORKFLOW_SHA": checkout, "GITHUB_SHA": checkout,
        "CONTROLLER_BASELINE_DIRECT_MAIN": "true", "CONTROLLER_BASELINE_EXPECTED_SHA": checkout,
        "GITHUB_RUN_ATTEMPT": "1",
    }
    if not re.fullmatch(r"[a-f0-9]{40}", checkout) or any(os.environ.get(key) != value for key, value in guards.items()):
        raise BrowserProtocolError("ADMISSION: unsupported direct-main measurement identity")
    root = FIXTURE.parents[3].resolve()
    relative = "scripts/measure_controller_baseline_ci.py"
    source = root / relative
    try:
        # Do not load a foreign or persistently modified local producer. The exact
        # trusted checkout was also bound by runner_metadata and the outer producer.
        committed = subprocess.run(
            ["git", "show", f"{checkout}:{relative}"], cwd=root, capture_output=True, check=True, timeout=5,
        ).stdout
        if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(root):
            raise BrowserProtocolError("ADMISSION: direct-main admission source unavailable")
        with source.open("rb") as stream:
            observed = stream.read(len(committed) + 1)
        if observed != committed:
            raise BrowserProtocolError("ADMISSION: direct-main admission source differs from checkout")
        canonical = runpy.run_path(str(source))
        data = canonical["direct_admission"](root)
    except (OSError, subprocess.SubprocessError, SystemExit, KeyError, ValueError, TypeError, ImportError, SyntaxError):
        raise BrowserProtocolError("ADMISSION: direct-main measurement admission failed") from None
    if data.get("subject_sha") != checkout or data.get("base_sha") != checkout or data.get("base_ref") != "main":
        raise BrowserProtocolError("ADMISSION: direct-main measurement material differs")
    # Measurement is full by definition, not an unchanged-scope push/PR diff.
    return checkout, True


def browser_scope(checkout: str) -> tuple[str, bool]:
    event_name = os.environ.get("GITHUB_EVENT_NAME")
    if event_name == "workflow_dispatch":
        return direct_main_browser_scope(checkout)
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path or event_name not in ("push", "pull_request"):
        raise BrowserProtocolError("ADMISSION: unsupported hosted event")
    # Read only the base identity from the public repository's authenticated
    # event; do not log payloads or accept shell interpolation.
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
        base = event["before"] if event_name == "push" else event["pull_request"]["base"]["sha"]
    except (OSError, ValueError, KeyError, TypeError):
        raise BrowserProtocolError("ADMISSION: missing base identity") from None
    if not isinstance(base, str) or not re.fullmatch(r"[a-f0-9]{40}", base):
        raise BrowserProtocolError("ADMISSION: invalid base identity")
    if base == "0" * 40:  # New branch has no predecessor: conservative execution.
        return base, True
    result = subprocess.run(
        ["git", "diff", "--quiet", base, checkout, "--",
         "design-interface", ".github/workflows/validate.yml", "scripts/run_tests_ci.py",
         "AGENTS.md", "docs/SECURITY.md", "docs/WEB_INDEPENDENT_AUDIT.md",
         "requirements.lock.txt", "pytest.ini", "pyproject.toml"],
        cwd=FIXTURE.parents[3], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
    )
    if result.returncode not in (0, 1):
        raise BrowserProtocolError("ADMISSION: exact scope diff unavailable")
    return base, result.returncode == 1


def evidence_summary(record: dict[str, Any], *, title: str = "#214 AC4 — synthetic component, not product homologation") -> None:
    location = os.environ.get("GITHUB_STEP_SUMMARY")
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    assert location, "NOT_RUN: hosted step summary location missing"
    runner_temp = os.environ.get("RUNNER_TEMP")
    summary = Path(location)
    assert runner_temp and summary.is_absolute() and summary.is_file() and not summary.is_symlink()
    assert summary.resolve().is_relative_to(Path(runner_temp).resolve()), "Hosted summary outside runner temp"
    # Only fixed-shape fields produced by the harness are serialized; no fixture text is rendered.
    with summary.open("a", encoding="utf-8") as stream:
        stream.write("\n### " + title + "\n")
        stream.write("\n```json\n" + json.dumps(record, ensure_ascii=True, allow_nan=False) + "\n```\n")


class BaselineUnavailableError(RuntimeError):
    """A missing or untrusted baseline must never authorize browser comparison."""


def admit_visual_baseline(path: Path, record: dict[str, Any]) -> bytes:
    record["expected_fixture_sha256"] = FIXTURE_SHA256
    record["fixture_sha256"] = None
    try:
        with path.open("rb") as stream:
            fixture = stream.read(FIXTURE_BYTES + 1)
    except FileNotFoundError:
        reason = "MISSING"
    except OSError:
        reason = "UNREADABLE"
    else:
        if len(fixture) <= FIXTURE_BYTES:
            record["fixture_sha256"] = hashlib.sha256(fixture).hexdigest()
        if len(fixture) == FIXTURE_BYTES and record["fixture_sha256"] == FIXTURE_SHA256:
            record["baseline_status"] = "VERIFIED"
            return fixture
        reason = "HASH_OR_SIZE_MISMATCH"
    record["baseline_status"] = "NOT_VERIFIABLE"
    record["baseline_reason"] = reason
    record["result"] = "NOT_VERIFIABLE_BASELINE"
    raise BaselineUnavailableError("NOT_VERIFIABLE_BASELINE: " + reason)


def test_real_component_keyboard_loading_and_reduced_motion() -> None:
    hosted = os.environ.get("GITHUB_ACTIONS") == "true"
    record: dict[str, Any] = {"fixture_sha256": None,
                              "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                              "scope": "synthetic-computed-css-keyboard-and-chromium-ax",
                              "route": "data:synthetic-operational-submit",
                              "result": "NOT_RUN", "cases": []}
    try:
        if hosted:
            record.update(runner_metadata())
            assert "UNKNOWN" not in (record["run_id"], record["attempt"])
        fixture = admit_visual_baseline(FIXTURE, record)
        if not hosted:
            pytest.skip("NOT_RUN: browser qualification requires the official hosted event")
        base, applicable = browser_scope(record["checkout"])
        record["scope_base"] = base
        if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
            record["scope_mode"] = "direct-main-full-measurement"
        if not applicable:
            record["result"] = "NOT_APPLICABLE_UNCHANGED_SCOPE"
            pytest.skip("NOT_RUN: exact browser/design/runner scope unchanged")
        binaries = available_binaries()
        if not binaries:
            raise BrowserProtocolError("PREFLIGHT: Chrome or ChromeDriver unavailable")
        # pytest's nested TMPDIR was too long for Chromium's singleton socket.
        # mkdtemp creates mode 0700; keep both browser profiles under this
        # distinct short root and remove it after bounded process cleanup.
        with tempfile.TemporaryDirectory(prefix="skill-ac4-", dir="/tmp") as directory:
            tmp_path = Path(directory)
            info = tmp_path.stat()
            assert not tmp_path.is_symlink() and info.st_uid == os.geteuid() and info.st_mode & 0o777 == 0o700
            assert len(os.fsencode(tmp_path)) <= 48, "Short private browser root unavailable"
            browser_preflight(tmp_path, binaries, record)
            with browser(tmp_path, binaries) as (driver, caps):
                record["result"] = "INCOMPLETE_OR_FAILED"
                record["browser_version"] = safe_version(caps.get("browserVersion"))
                record["driver_version"] = safe_version(caps.get("chrome", {}).get("chromedriverVersion"))
                assert [record["browser_version"], record["driver_version"]] == record["launch_versions"]
                uri = "data:text/html;base64," + base64.b64encode(fixture).decode("ascii")
                cases = [("", width, height, reduced) for width, height in ((1440, 900), (1366, 768), (390, 844))
                         for reduced in (False, True)]
                cases.extend((variant, 390, 844, variant == "motion") for variant in
                             ("focus", "contrast", "layout", "motion", "handler", "duplicate", "premature"))
                for case in cases:
                    result = inspect_case(driver, uri, *case)
                    result["verdict"] = "MISMATCH"
                    record["cases"].append(result)
                    assert_discriminator(result, case[0])
                    result["verdict"] = "NEGATIVE_DETECTED" if case[0] else "PASS"
                assert len(record["cases"]) == 13
        record["result"] = "PASS_SYNTHETIC"
    except CheckoutIdentityError as exc:
        record.update(exc.receipt)
        pytest.fail(str(exc))
    except BaselineUnavailableError as exc:
        pytest.fail(str(exc))
    except BrowserProtocolError as exc:
        # Capabilities/setup are never mistaken for a failed negative or an affirmative result.
        record["result"] = "NOT_RUN_OR_INCOMPLETE"
        record["capability_error"] = str(exc)
        pytest.fail(str(exc))
    finally:
        evidence_summary(record)


# Declared synthetic visual contract: only the following transformations are
# authorized for this experiment. The baseline fixture and #214 oracles remain
# unchanged; these hashes are fixed before executing the before/after test.
DESIGN_VARIANTS = {
    "polish": ("border-radius: .5rem; padding: 1rem;", "border-radius: .75rem; padding: 1rem;",
              "57a084e993ff8e5dc353283d6815d07cc9b1e0e6890e23253f41d9b34393a364"),
    "restyle": ("font-weight: 600; color: #fff; background: #15436b; border: 2px solid #15436b;", "font-weight: 700; color: #fff; background: #184d73; border: 2px solid #184d73;",
              "2a1cfa99b532b86a0b9e2f371972df6fbafe22efee181d53dc84b69b5ea66494"),
    "recompose": ("<button id=\"submit\" type=\"submit\" aria-disabled=\"false\">Enviar simulação</button>\n<p id=\"status\" role=\"status\" aria-live=\"polite\">Pronto para enviar.</p>\n", "<p id=\"status\" role=\"status\" aria-live=\"polite\">Pronto para enviar.</p>\n<button id=\"submit\" type=\"submit\" aria-disabled=\"false\">Enviar simulação</button>\n",
              "3a77f818546d8a9942c8f2adf75a034d93e9bb4d6fd240d42412d79e08cd0d0a"),
    "identity": ("body { margin: 0; background: #eef2f6; color: #152d43;", "body { margin: 0; background: #eef2f6; color: #25405a;",
              "15fdc3f00d874e369331b41f880f17bcbbe680b7810eaa1a8ad4b9b08c341a21"),
    "content": ("<label for=\"description\">Descrição sintética</label>", "<label for=\"description\">Dado de teste</label>",
              "bcc07c349ec389467419d1462d3c86aaa7c4bf360dbad15f9dd5f592814ed485"),
    "delete": ("<input id=\"description\" type=\"text\" required autocomplete=\"off\">\n", "",
              "bf89ed0f73b541e8a30d45b3b250aefcd31bb46d91e7f9e5814e20d8c0a95038"),
    "handler": ("if (mode === 'handler' || (pending && mode !== 'duplicate')) return;", "if (mode !== 'handler' || (pending && mode !== 'duplicate')) return;",
              "1f73d50836a4de10d194855392631b93214f86defcbf87917a924eb5dec1c3a9"),
    "clipping": ("#component { background: #fff; border: 1px solid #53687c; border-radius: .5rem; padding: 1rem; }", "#component { background: #fff; border: 1px solid #53687c; border-radius: .5rem; padding: 1rem; max-height: 96px; overflow: hidden; }",
              "a0248b75b6ad495b0afb27ad9c80a817f0c8fef524b736afec50923075ccf1f1"),
}

DESIGN_INVENTORY = """
const byId = id => document.getElementById(id);
const component = byId('component'), form = byId('form'), field = byId('description'),
      label = form.querySelector('label'), button = byId('submit'), status = byId('status');
const box = e => {
  if (!e) return null;
  const r = e.getBoundingClientRect();
  return [r.x, r.y, r.width, r.height];
};
const act = button ? button.getBoundingClientRect() : null;
const outer = component.getBoundingClientRect();
const inView = Boolean(act && act.width > 0 && act.height > 0 &&
  act.x >= 0 && act.y >= 0 && act.right <= innerWidth && act.bottom <= innerHeight);
const hit = inView ? document.elementFromPoint(act.x + act.width / 2, act.y + act.height / 2) : null;
const clip = getComputedStyle(component).overflowY === 'hidden' &&
  Boolean(act && act.top >= outer.bottom);
return {
  viewport: [innerWidth, innerHeight],
  reduced: matchMedia('(prefers-reduced-motion: reduce)').matches,
  scope: document.documentElement.dataset.negative,
  counts: byId('result').textContent,
  pending: component.dataset.pending,
  identity: [getComputedStyle(document.body).color, component.getAttribute('aria-labelledby')],
  content: [byId('heading').textContent, label?.textContent ?? null, button?.textContent ?? null,
            status?.textContent ?? null],
  controls: [form.tagName, label?.htmlFor ?? null, field?.id ?? null, field?.type ?? null,
             field?.required ?? null, field?.form?.id ?? null, button?.id ?? null,
             button?.type ?? null, button?.form?.id ?? null, status?.id ?? null,
             status?.getAttribute('role') ?? null, status?.getAttribute('aria-live') ?? null],
  style: [getComputedStyle(component).borderRadius, button ? getComputedStyle(button).borderTopColor : null,
          button ? getComputedStyle(button).fontWeight : null],
  boxes: [component, field, button, status].map(box),
  action_visible: inView && Boolean(button && hit && button.contains(hit)),
  action_clipped: clip && !Boolean(button && hit && button.contains(hit)),
};
"""


def design_variant(fixture: bytes, name: str) -> tuple[str, str]:
    original, replacement, expected = DESIGN_VARIANTS[name]
    before, after = original.encode(), replacement.encode()
    assert fixture.count(before) == 1, "Synthetic transformation is not uniquely anchored"
    candidate = fixture.replace(before, after, 1)
    assert hashlib.sha256(candidate).hexdigest() == expected, "Synthetic candidate digest mismatch"
    return "data:text/html;base64," + base64.b64encode(candidate).decode("ascii"), expected


def capture_design_inventory(driver: Driver) -> dict[str, Any]:
    result = driver.call("POST", "/execute/sync", {"script": DESIGN_INVENTORY, "args": []})
    driver.cdp("Accessibility.enable", {})
    nodes = [node for node in driver.cdp("Accessibility.getFullAXTree", {})["nodes"] if not node["ignored"]]
    root = driver.cdp("DOM.getDocument", {"depth": 0})["root"]["nodeId"]

    def named(selector: str, role: str) -> str | None:
        dom_id = driver.cdp("DOM.querySelector", {"nodeId": root, "selector": selector})["nodeId"]
        if dom_id == 0:
            return None
        backend = driver.cdp("DOM.describeNode", {"nodeId": dom_id})["node"]["backendNodeId"]
        found = [node for node in nodes if node.get("backendDOMNodeId") == backend and ax_value(node, "role") == role]
        assert len(found) <= 1, "Required AX control ambiguous"
        return ax_value(found[0], "name") if found else None

    result["ax_names"] = [named("#description", "textbox"), named("#submit", "button")]
    return result


def design_inventory(driver: Driver, uri: str, width: int, height: int, reduced: bool) -> dict[str, Any]:
    load_fixture(driver, uri, "", width, height, reduced)
    result = capture_design_inventory(driver)
    assert result["viewport"] == [width, height] and result["reduced"] is reduced
    assert result["scope"] == "" and result["pending"] == "false"
    assert result["counts"] == "Aceitos: 0 · Confirmados: 0"
    return result


class IncompatibleComparisonError(RuntimeError):
    """The observed initial states cannot support the synthetic comparison."""

    def __init__(self, fields: list[str]) -> None:
        self.fields = fields
        super().__init__("NOT_VERIFIABLE_INCOMPATIBLE_COMPARISON: " + ",".join(fields))


def admit_design_comparison(before: dict[str, Any], after: dict[str, Any]) -> None:
    # This fixture's declared comparison is exclusively the same initial
    # empty/ready state and normal variant, not an arbitrary replay contract.
    fields = []
    for key in ("viewport", "reduced", "scope", "pending", "counts"):
        a, b = before.get(key), after.get(key)
        if key == "viewport":
            valid = all(isinstance(v, list) and len(v) == 2 and
                        all(type(n) is int and n > 0 for n in v) for v in (a, b))
        elif key == "reduced":
            valid = type(a) is bool and type(b) is bool
        else:
            expected = {"scope": "", "pending": "false", "counts": "Aceitos: 0 · Confirmados: 0"}[key]
            valid = a == b == expected
        if not valid or a != b:
            fields.append(key)
    if fields:
        raise IncompatibleComparisonError(fields)


def design_errors(before: dict[str, Any], after: dict[str, Any], depth: str) -> set[str]:
    admit_design_comparison(before, after)
    assert depth in {"polish", "restyle", "recompose"}
    errors = set()
    if after["identity"] != before["identity"]:
        errors.add("identity")
    if after["controls"] != before["controls"]:
        errors.add("control")
    if after["content"] != before["content"] or after["ax_names"] != before["ax_names"]:
        errors.add("content")
    if not after["action_visible"]:
        errors.add("visibility")
    if after["controls"] == before["controls"]:
        # Polish may change radius only; restyle may also change the approved
        # action palette/weight; recomposition preserves existing styles.
        if depth == "polish" and after["style"][1:] != before["style"][1:]:
            errors.add("style")
        if depth == "restyle" and after["style"][0] != before["style"][0]:
            errors.add("style")
        if depth == "recompose" and after["style"] != before["style"]:
            errors.add("style")
    if all(box is not None for box in after["boxes"]):
        if depth in {"polish", "restyle"}:
            if not stable_layout(before, after):
                errors.add("placement")
        else:
            # The only approved recomposition is the status moved above the
            # action; field still precedes action, and the action stays visible.
            if not (before["boxes"][3][1] > before["boxes"][2][1] and
                    after["boxes"][1][1] < after["boxes"][2][1] and
                    after["boxes"][3][1] < after["boxes"][2][1]):
                errors.add("placement")
    return errors


def design_case(driver: Driver, fixture: bytes, record: dict[str, Any]) -> None:
    width, height, reduced = 390, 844, True
    baseline_uri = "data:text/html;base64," + base64.b64encode(fixture).decode("ascii")
    before = design_inventory(driver, baseline_uri, width, height, reduced)
    assert before["identity"] == ["rgb(21, 45, 67)", "heading"]
    assert before["content"] == ["Registro de teste", "Descrição sintética", "Enviar simulação", "Pronto para enviar."]
    assert before["controls"] == ["FORM", "description", "description", "text", True, "form",
                                  "submit", "submit", "form", "status", "status", "polite"]
    assert before["ax_names"] == ["Descrição sintética", "Enviar simulação"]
    assert before["action_visible"] and not before["action_clipped"]
    assert before["style"] == ["8px", "rgb(21, 67, 107)", "600"]
    baseline = inspect_loaded_case(driver, "", width, height, reduced)
    assert_discriminator(baseline, "")
    record["baseline"] = {"sha256": FIXTURE_SHA256, "layout": before["boxes"], "result": baseline,
                          "viewport": [width, height], "reduced": reduced}
    cases = [
        ("polish", "polish", None), ("restyle", "restyle", None), ("recompose", "recompose", None),
        ("identity", "polish", "identity"), ("content", "restyle", "content"),
        ("restyle", "polish", "style"), ("recompose", "polish", "placement"),
        ("delete", "restyle", "control"),
        ("handler", "polish", "business"), ("clipping", "polish", "visibility"),
    ]
    for name, depth, expected in cases:
        uri, candidate_sha = design_variant(fixture, name)
        after = design_inventory(driver, uri, width, height, reduced)
        errors = design_errors(before, after, depth)
        entry = {"variant": name, "depth": depth, "sha256": candidate_sha,
                 "baseline_sha256": FIXTURE_SHA256, "viewport": [width, height], "reduced": reduced,
                 "errors": sorted(errors), "layout": after["boxes"], "action_visible": after["action_visible"],
                 "action_clipped": after["action_clipped"], "verdict": "MISMATCH",
                 "criterion": "#216 AC1" if name == "clipping" else "#215 AC6"}
        record["cases"].append(entry)
        if expected is None:
            assert not errors, entry
            if name == "polish":
                assert after["style"] == ["12px", *before["style"][1:]]
            elif name == "restyle":
                assert after["style"] == [before["style"][0], "rgb(24, 77, 115)", "700"]
            else:
                assert name == "recompose" and after["style"] == before["style"]
            outcome = inspect_loaded_case(driver, "", width, height, reduced)
            assert_discriminator(outcome, "")
            assert outcome["observed_counts"] == baseline["observed_counts"]
            assert outcome["observed_pending"] == baseline["observed_pending"]
            assert outcome["accessibility_tree"] == baseline["accessibility_tree"]
            entry["result"] = outcome
        elif expected == "business":
            # Same visible inventory, real keyboard actions, but no effect.
            assert not errors and after["style"] == before["style"]
            outcome = inspect_loaded_case(driver, "", width, height, reduced)
            assert_discriminator(outcome, "handler")
            entry["result"] = outcome
        else:
            assert expected in errors, entry
            if name in {"identity", "content", "restyle", "recompose"}:
                assert errors == {expected}, entry
            if name == "delete":
                assert after["boxes"][1] is None and after["ax_names"][0] is None, entry
            if name == "clipping":
                assert after["action_clipped"] and not after["action_visible"], entry
        entry["verdict"] = "NEGATIVE_DETECTED" if expected else "PASS"
    assert len(record["cases"]) == 10
    compare_observed_contexts(driver, baseline_uri, before, record)


def compare_observed_contexts(driver: Driver, uri: str, before: dict[str, Any], record: dict[str, Any]) -> None:
    # Separate compatibility observations; no changes to existing depth cases.
    receipt: list[dict[str, Any]] = []
    record["compatibility"] = receipt

    def context(observed: dict[str, Any]) -> dict[str, Any]:
        return {key: observed[key] for key in ("viewport", "reduced", "scope", "pending", "counts")}

    def rejected(name: str, after: dict[str, Any], fields: list[str]) -> None:
        with pytest.raises(IncompatibleComparisonError) as incompatible:
            design_errors(before, after, "polish")
        assert incompatible.value.fields == fields
        receipt.append({"case": name, "fixture_sha256": FIXTURE_SHA256,
                        "before": context(before), "after": context(after),
                        "verdict": "NOT_VERIFIABLE_INCOMPATIBLE_COMPARISON", "fields": fields})

    unchanged = design_inventory(driver, uri, 390, 844, True)
    assert design_errors(before, unchanged, "polish") == set()
    receipt.append({"case": "unchanged", "fixture_sha256": FIXTURE_SHA256,
                    "before": context(before), "after": context(unchanged), "verdict": "COMPARABLE"})
    for name, width, height, reduced, fields in (
        ("viewport", 390, 845, True, ["viewport"]),
        ("motion", 390, 844, False, ["reduced"]),
    ):
        after = design_inventory(driver, uri, width, height, reduced)
        # Only context differs: the previous visual comparator would accept this.
        assert stable_layout(before, after)
        assert all(before[key] == after[key] for key in ("identity", "controls", "content", "ax_names", "style"))
        assert after["action_visible"]
        rejected(name, after, fields)

    design_inventory(driver, uri, 390, 844, True)
    driver.keys(TAB)
    focused = driver.snapshot()
    assert focused["focus"] == "description" and focused["inputFocusVisible"]
    driver.keys(*"registro ficticio", TAB)
    assert driver.snapshot()["focus"] == "submit"
    driver.keys(ENTER)
    pending = capture_design_inventory(driver)
    assert pending["pending"] == "true" and pending["counts"] == "Aceitos: 1 · Confirmados: 0"
    assert pending["content"][3] == "Envio simulado em andamento."
    rejected("actual-pending", pending, ["pending", "counts"])
    assert len(receipt) == 4


def test_real_visual_depth_before_after() -> None:
    hosted = os.environ.get("GITHUB_ACTIONS") == "true"
    record: dict[str, Any] = {"fixture_sha256": None,
                              "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                              "scope": "synthetic-before-after-visual-depth-and-action-clipping",
                              "integration": "NOT_EXERCISED_SYNTHETIC_CONTRACT_ONLY",
                              "route": "data:synthetic-operational-submit", "result": "NOT_RUN", "cases": []}
    try:
        if hosted:
            record.update(runner_metadata())
            assert "UNKNOWN" not in (record["run_id"], record["attempt"])
        fixture = admit_visual_baseline(FIXTURE, record)
        if not hosted:
            pytest.skip("NOT_RUN: browser qualification requires the official hosted event")
        base, applicable = browser_scope(record["checkout"])
        record["scope_base"] = base
        if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
            record["scope_mode"] = "direct-main-full-measurement"
        if not applicable:
            record["result"] = "NOT_APPLICABLE_UNCHANGED_SCOPE"
            pytest.skip("NOT_RUN: exact browser/design/runner scope unchanged")
        binaries = available_binaries()
        if not binaries:
            raise BrowserProtocolError("PREFLIGHT: Chrome or ChromeDriver unavailable")
        with tempfile.TemporaryDirectory(prefix="skill-ac4-", dir="/tmp") as directory:
            tmp_path = Path(directory)
            info = tmp_path.stat()
            assert not tmp_path.is_symlink() and info.st_uid == os.geteuid() and info.st_mode & 0o777 == 0o700
            assert len(os.fsencode(tmp_path)) <= 48, "Short private browser root unavailable"
            browser_preflight(tmp_path, binaries, record)
            with browser(tmp_path, binaries) as (driver, caps):
                record["result"] = "INCOMPLETE_OR_FAILED"
                record["browser_version"] = safe_version(caps.get("browserVersion"))
                record["driver_version"] = safe_version(caps.get("chrome", {}).get("chromedriverVersion"))
                assert [record["browser_version"], record["driver_version"]] == record["launch_versions"]
                design_case(driver, fixture, record)
        record["result"] = "PASS_SYNTHETIC"
    except IncompatibleComparisonError as exc:
        record["result"] = "NOT_VERIFIABLE_INCOMPATIBLE_COMPARISON"
        record["incompatible_fields"] = exc.fields
        pytest.fail(str(exc))
    except CheckoutIdentityError as exc:
        record.update(exc.receipt)
        pytest.fail(str(exc))
    except BaselineUnavailableError as exc:
        pytest.fail(str(exc))
    except BrowserProtocolError as exc:
        record["result"] = "NOT_RUN_OR_INCOMPLETE"
        record["capability_error"] = str(exc)
        pytest.fail(str(exc))
    finally:
        evidence_summary(record, title="#215 AC6 / #216 AC1 partial — synthetic before/after, not product homologation")


@pytest.mark.parametrize("entrypoint", [
    test_real_component_keyboard_loading_and_reduced_motion,
    test_real_visual_depth_before_after,
])
@pytest.mark.parametrize("kind,reason", [
    ("missing", "MISSING"), ("unreadable", "UNREADABLE"),
    ("changed", "HASH_OR_SIZE_MISMATCH"), ("oversized", "HASH_OR_SIZE_MISMATCH"),
])
def test_unverifiable_baseline_emits_bounded_receipt_before_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entrypoint: Any, kind: str, reason: str,
) -> None:
    # Disposable local fixture and step-summary file only. No actual hosted
    # identity, browser, product integration or approval is being simulated.
    path = tmp_path / "baseline.html"
    if kind == "unreadable":
        path.mkdir()  # A real directory cannot be read as the baseline file.
    elif kind == "changed":
        path.write_bytes(b"x" * FIXTURE_BYTES)
    elif kind == "oversized":
        path.write_bytes(b"x" * (FIXTURE_BYTES + 2))
    summary = tmp_path / "summary"
    summary.write_text("", encoding="utf-8")

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail("Unverifiable baseline reached browser admission")

    monkeypatch.setitem(globals(), "FIXTURE", path)
    monkeypatch.setitem(globals(), "runner_metadata", lambda: {
        "checkout": "synthetic-test", "run_id": "synthetic-test", "attempt": "synthetic-test",
    })
    monkeypatch.setitem(globals(), "browser_scope", forbidden)
    monkeypatch.setitem(globals(), "available_binaries", forbidden)
    monkeypatch.setitem(globals(), "browser_preflight", forbidden)
    monkeypatch.setitem(globals(), "browser", forbidden)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    with pytest.raises(pytest.fail.Exception, match=f"^NOT_VERIFIABLE_BASELINE: {reason}$"):
        entrypoint()
    text = summary.read_text(encoding="utf-8")
    receipt = json.loads(text.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert receipt["result"] == "NOT_VERIFIABLE_BASELINE"
    assert receipt["baseline_status"] == "NOT_VERIFIABLE" and receipt["baseline_reason"] == reason
    assert receipt["expected_fixture_sha256"] == FIXTURE_SHA256
    actual_sha = hashlib.sha256(b"x" * FIXTURE_BYTES).hexdigest() if kind == "changed" else None
    assert receipt["fixture_sha256"] == actual_sha
    assert receipt["cases"] == [] and "scope_base" not in receipt and "browser_version" not in receipt
    assert str(path) not in text and "PASS_SYNTHETIC" not in text


def test_exact_baseline_admission_preserves_bytes_without_approval(tmp_path: Path) -> None:
    fixture = FIXTURE.read_bytes()
    path = tmp_path / "baseline.html"
    path.write_bytes(fixture)
    record: dict[str, Any] = {"result": "NOT_RUN", "cases": []}
    assert admit_visual_baseline(path, record) == fixture
    assert record == {"result": "NOT_RUN", "cases": [], "expected_fixture_sha256": FIXTURE_SHA256,
                      "fixture_sha256": FIXTURE_SHA256, "baseline_status": "VERIFIED"}


def test_design_comparison_admission_rejects_invalid_initial_context() -> None:
    baseline = {"viewport": [390, 844], "reduced": True, "scope": "",
                "pending": "false", "counts": "Aceitos: 0 · Confirmados: 0"}
    admit_design_comparison(baseline, dict(baseline))
    for key, value in (("viewport", [390, 845]), ("reduced", False), ("scope", "handler"),
                       ("pending", "true"), ("counts", "Aceitos: 1 · Confirmados: 0")):
        with pytest.raises(IncompatibleComparisonError) as mismatch:
            admit_design_comparison(baseline, {**baseline, key: value})
        assert mismatch.value.fields == [key]
        absent = {name: item for name, item in baseline.items() if name != key}
        with pytest.raises(IncompatibleComparisonError) as missing:
            admit_design_comparison(baseline, absent)
        assert missing.value.fields == [key]
    both_pending = {**baseline, "pending": "true"}
    with pytest.raises(IncompatibleComparisonError) as pending:
        admit_design_comparison(both_pending, both_pending)
    assert pending.value.fields == ["pending"]


@pytest.mark.parametrize("entrypoint", [
    test_real_component_keyboard_loading_and_reduced_motion,
    test_real_visual_depth_before_after,
])
@pytest.mark.parametrize("kind,reason,result", [
    ("stale", "STALE_CHECKOUT", "NOT_VERIFIABLE_STALE_CHECKOUT"),
    ("missing", "EVENT_SHA_MISSING", "NOT_VERIFIABLE_CHECKOUT_IDENTITY"),
    ("malformed", "EVENT_SHA_MALFORMED", "NOT_VERIFIABLE_CHECKOUT_IDENTITY"),
])
def test_checkout_identity_refuses_before_baseline_or_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entrypoint: Any, kind: str, reason: str, result: str,
) -> None:
    # Actual local Git identity; only deliberately incompatible event metadata
    # and a disposable summary file. No authenticated run/approval is claimed.
    actual = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).parent, capture_output=True, text=True,
        check=True, timeout=5,
    ).stdout.strip()
    assert re.fullmatch(r"[a-f0-9]{40}", actual)
    stale = subprocess.run(
        ["git", "rev-parse", "HEAD^"], cwd=Path(__file__).parent, capture_output=True, text=True,
        check=True, timeout=5,
    ).stdout.strip()
    assert re.fullmatch(r"[a-f0-9]{40}", stale) and stale != actual
    malformed = "not-a-sha-synthetic"
    if kind == "missing":
        monkeypatch.delenv("GITHUB_SHA", raising=False)
    else:
        monkeypatch.setenv("GITHUB_SHA", stale if kind == "stale" else malformed)
    summary = tmp_path / "summary"
    summary.write_text("", encoding="utf-8")

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail("Invalid checkout reached baseline or browser admission")

    for name in ("admit_visual_baseline", "browser_scope", "available_binaries", "browser_preflight", "browser"):
        monkeypatch.setitem(globals(), name, forbidden)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    with pytest.raises(pytest.fail.Exception, match=f"^{result}: {reason}$"):
        entrypoint()
    text = summary.read_text(encoding="utf-8")
    receipt = json.loads(text.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert receipt["result"] == result and receipt["checkout_identity_reason"] == reason
    assert receipt["observed_checkout_sha"] == actual
    assert receipt["event_sha"] == (stale if kind == "stale" else None)
    assert receipt["fixture_sha256"] is None and receipt["cases"] == []
    assert "scope_base" not in receipt and "browser_version" not in receipt
    assert malformed not in text and "PASS_SYNTHETIC" not in text


def test_checkout_identity_exact_local_git_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    actual = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=Path(__file__).parent, capture_output=True, text=True,
        check=True, timeout=5,
    ).stdout.strip()
    assert re.fullmatch(r"[a-f0-9]{40}", actual)
    monkeypatch.setenv("GITHUB_SHA", actual)
    metadata = runner_metadata()
    assert metadata["checkout"] == actual
    assert "result" not in metadata and "checkout_identity_reason" not in metadata


def test_direct_main_browser_scope_uses_exact_readonly_measurement_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Actual disposable Git objects and event bytes; this tests admission only,
    # not a hosted run, Chromium result, or product approval.
    root = tmp_path / "repo"
    source = root / "scripts/measure_controller_baseline_ci.py"
    source.parent.mkdir(parents=True)
    original = (Path(__file__).resolve().parents[2] / "scripts/measure_controller_baseline_ci.py").read_bytes()
    source.write_bytes(original)
    fixture = root / "design-interface/tests/fixtures/operational-submit.html"
    fixture.parent.mkdir(parents=True)
    fixture.write_bytes(FIXTURE.read_bytes())

    def git(*arguments: str) -> str:
        return subprocess.run(["git", *arguments], cwd=root, capture_output=True, text=True,
                              check=True, timeout=5).stdout.strip()

    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    git("add", ".")
    git("commit", "-qm", "synthetic admission base")
    base = git("rev-parse", "HEAD")
    (root / "unrelated.txt").write_text("unrelated", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "unrelated change")
    checkout = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", checkout)
    event = tmp_path / "event.json"
    payload = {"ref": "refs/heads/main", "repository": {"full_name": "crgasparoto-br/skill"},
               "inputs": {"direct_main": "true", "expected_sha": checkout}}
    event.write_text(json.dumps(payload), encoding="utf-8")
    env = {
        "GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "crgasparoto-br/skill",
        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_EVENT_PATH": str(event),
        "GITHUB_REF": "refs/heads/main", "GITHUB_WORKFLOW_REF":
            "crgasparoto-br/skill/.github/workflows/controller-baseline.yml@refs/heads/main",
        "GITHUB_SHA": checkout, "GITHUB_WORKFLOW_SHA": checkout, "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "1", "GITHUB_WORKFLOW": "Measure controller baseline", "GITHUB_JOB": "measure",
        "CONTROLLER_BASELINE_DIRECT_MAIN": "true", "CONTROLLER_BASELINE_EXPECTED_SHA": checkout,
        "RUNNER_ENVIRONMENT": "github-hosted", "RUNNER_OS": "Linux", "RUNNER_ARCH": "X64",
        "ImageOS": "ubuntu26", "ImageVersion": "20261214.36.1",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for key in ("GITHUB_BASE_REF", "GITHUB_HEAD_REF", "PYTEST_ADDOPTS", "PYTEST_PLUGINS",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD", "PYTHONPATH", "PYTHONHOME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("platform.system", lambda: "Linux")
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    monkeypatch.setattr("platform.python_version", lambda: "3.12.16")
    monkeypatch.setitem(globals(), "FIXTURE", fixture)
    # No runner output directory is allocated or mutated by this read-only recheck.
    assert browser_scope(checkout) == (checkout, True)
    assert git("status", "--porcelain", "--untracked-files=all") == ""

    for key, value in (
        ("GITHUB_EVENT_NAME", "schedule"), ("GITHUB_REF", "refs/heads/develop"),
        ("GITHUB_REPOSITORY", "example/repo"), ("GITHUB_WORKFLOW_REF", "other/workflow@refs/heads/main"),
        ("GITHUB_WORKFLOW_SHA", base), ("GITHUB_SHA", base), ("CONTROLLER_BASELINE_EXPECTED_SHA", base),
        ("CONTROLLER_BASELINE_DIRECT_MAIN", "false"), ("GITHUB_RUN_ATTEMPT", "2"),
        ("GITHUB_RUN_ID", "0"), ("GITHUB_JOB", "other"),
    ):
        with monkeypatch.context() as invalid:
            invalid.setenv(key, value)
            with pytest.raises(BrowserProtocolError, match="ADMISSION:"):
                browser_scope(checkout)
    for invalid_payload in (
        {**payload, "ref": "develop"},
        {**payload, "repository": {"full_name": "example/repo"}},
        {**payload, "inputs": {"direct_main": "true", "expected_sha": base}},
        {**payload, "inputs": {"direct_main": "false", "expected_sha": checkout}},
    ):
        event.write_text(json.dumps(invalid_payload), encoding="utf-8")
        with pytest.raises(BrowserProtocolError, match="measurement admission failed"):
            browser_scope(checkout)
    event.write_text(json.dumps(payload), encoding="utf-8")
    assert browser_scope(checkout) == (checkout, True)

    # The same unrelated-only diff in an ordinary push/PR still has no browser applicability.
    for event_name, ordinary in (("push", {"before": base}), ("pull_request", {"pull_request": {"base": {"sha": base}}})):
        with monkeypatch.context() as ordinary_env:
            ordinary_env.setenv("GITHUB_EVENT_NAME", event_name)
            event.write_text(json.dumps(ordinary), encoding="utf-8")
            assert browser_scope(checkout) == (base, False)
    event.write_text(json.dumps(payload), encoding="utf-8")
    source.write_bytes(original + b"\n# synthetic persistent drift\n")
    with pytest.raises(BrowserProtocolError, match="source differs from checkout"):
        browser_scope(checkout)
