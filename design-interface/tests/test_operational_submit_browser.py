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


def navigate(driver: Driver, uri: str, variant: str, width: int, height: int, reduced: bool) -> None:
    driver.cdp("Emulation.setDeviceMetricsOverride", {
        "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
    })
    driver.cdp("Emulation.setEmulatedMedia", {
        "media": "", "features": [{"name": "prefers-reduced-motion", "value": "reduce" if reduced else "no-preference"}],
    })
    # Fragment navigation alone would preserve the previous synthetic state.
    driver.call("POST", "/url", {"url": "about:blank"})
    driver.call("POST", "/url", {"url": uri + ("#" + variant if variant else "")})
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


def runner_metadata() -> dict[str, str]:
    def safe_env(name: str, pattern: str) -> str:
        value = os.environ.get(name, "")
        return value if re.fullmatch(pattern, value) else "UNKNOWN"

    checkout = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=FIXTURE.parent, capture_output=True, text=True,
        check=True, timeout=5,
    ).stdout.strip()
    assert re.fullmatch(r"[a-f0-9]{40}", checkout)
    assert checkout == safe_env("GITHUB_SHA", r"[a-f0-9]{40}"), "Hosted exact-SHA mismatch"
    return {
        "checkout": checkout, "run_id": safe_env("GITHUB_RUN_ID", r"\d+"),
        "attempt": safe_env("GITHUB_RUN_ATTEMPT", r"\d+"),
        "runner_os": safe_env("RUNNER_OS", r"[A-Za-z0-9_-]{1,40}"),
        "runner_arch": safe_env("RUNNER_ARCH", r"[A-Za-z0-9_-]{1,40}"),
        "image_os": safe_env("ImageOS", r"[A-Za-z0-9_.-]{1,60}"),
        "image_version": safe_env("ImageVersion", r"[A-Za-z0-9_.-]{1,60}"),
    }


def browser_scope(checkout: str) -> tuple[str, bool]:
    event_name = os.environ.get("GITHUB_EVENT_NAME")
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


def evidence_summary(record: dict[str, Any]) -> None:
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
        stream.write("\n### #214 AC4 — synthetic component, not product homologation\n")
        stream.write("\n```json\n" + json.dumps(record, ensure_ascii=True, allow_nan=False) + "\n```\n")


def test_real_component_keyboard_loading_and_reduced_motion() -> None:
    hosted = os.environ.get("GITHUB_ACTIONS") == "true"
    fixture = FIXTURE.read_bytes()
    fingerprint = hashlib.sha256(fixture).hexdigest()
    assert fingerprint == FIXTURE_SHA256
    record: dict[str, Any] = {"fixture_sha256": fingerprint,
                              "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                              "scope": "synthetic-computed-css-keyboard-and-chromium-ax",
                              "route": "data:synthetic-operational-submit",
                              "result": "NOT_RUN", "cases": []}
    try:
        if not hosted:
            pytest.skip("NOT_RUN: browser qualification requires the official hosted event")
        record.update(runner_metadata())
        assert "UNKNOWN" not in (record["run_id"], record["attempt"])
        base, applicable = browser_scope(record["checkout"])
        record["scope_base"] = base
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
    except BrowserProtocolError as exc:
        # Capabilities/setup are never mistaken for a failed negative or an affirmative result.
        record["result"] = "NOT_RUN_OR_INCOMPLETE"
        record["capability_error"] = str(exc)
        pytest.fail(str(exc))
    finally:
        evidence_summary(record)
