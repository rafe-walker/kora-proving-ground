#!/usr/bin/env python3
"""A tiny Home Assistant API helper for the Proving Ground (standard library only).

  ha-api.py wait-http SECONDS            wait until the web server answers
  ha-api.py onboard                      create the throwaway user (the password is made up here)
  ha-api.py wait-running SECONDS         wait until Home Assistant reports RUNNING
  ha-api.py mqtt                         add the MQTT integration, pointed at the local broker
  ha-api.py wait-state ENTITY SECONDS    wait until an entity has a real state
  ha-api.py service DOMAIN SERVICE [JSON]  call a service; prints the status and the answer
  ha-api.py get PATH                     GET one API path

The user's password and the tokens live in /var/tmp/pg-ha/token.json on the
throwaway target and are never printed.
"""

import json
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8123"
CLIENT = "http://127.0.0.1:8123/"
STATE = Path("/var/tmp/pg-ha")
TOKEN_FILE = STATE / "token.json"


def http(method, path, body=None, token=None, form=None, timeout=20):
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    text = raw.decode("utf-8", "replace")
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def access_token():
    saved = json.loads(TOKEN_FILE.read_text())
    status, res = http(
        "POST",
        "/auth/token",
        form={"grant_type": "refresh_token", "refresh_token": saved["refresh_token"], "client_id": CLIENT},
    )
    if status != 200:
        raise RuntimeError(f"token refresh failed: {status}")
    return res["access_token"]


def wait_http(seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            status, res = http("GET", "/api/onboarding", timeout=5)
            if status == 200:
                return 0
        except Exception:
            pass
        time.sleep(3)
    print("the web server never answered", file=sys.stderr)
    return 1


def onboard():
    status, res = http("GET", "/api/onboarding")
    if status == 200 and isinstance(res, list) and all(s.get("done") for s in res):
        return 0
    password = "FAKE-" + secrets.token_hex(12)
    status, res = http(
        "POST",
        "/api/onboarding/users",
        body={"client_id": CLIENT, "name": "PG Admin", "username": "pgadmin", "password": password, "language": "en"},
    )
    if status != 200:
        print(f"onboarding user step failed: {status} {res}", file=sys.stderr)
        return 1
    status, tok = http(
        "POST",
        "/auth/token",
        form={"grant_type": "authorization_code", "code": res["auth_code"], "client_id": CLIENT},
    )
    if status != 200:
        print(f"token exchange failed: {status}", file=sys.stderr)
        return 1
    STATE.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps({"refresh_token": tok["refresh_token"]}))
    TOKEN_FILE.chmod(0o600)
    access = tok["access_token"]
    for step, body in (
        ("core_config", {}),
        ("analytics", {}),
        ("integration", {"client_id": CLIENT, "redirect_uri": CLIENT + "?auth_callback=1"}),
    ):
        try:
            http("POST", f"/api/onboarding/{step}", body=body, token=access)
        except Exception as exc:  # the rest of onboarding is cosmetic
            print(f"onboarding step {step}: {exc}", file=sys.stderr)
    return 0


def wait_running(seconds):
    end = time.time() + seconds
    last = ""
    while time.time() < end:
        try:
            status, res = http("GET", "/api/config", token=access_token(), timeout=8)
            if status == 200 and isinstance(res, dict):
                last = str(res.get("state"))
                if res.get("state") == "RUNNING":
                    return 0
        except Exception as exc:
            last = str(exc)[:80]
        time.sleep(3)
    print(f"Home Assistant never reported RUNNING (last: {last})", file=sys.stderr)
    return 1


def fill_section(schema):
    """Answer the required fields of a form section with the plainest choice."""
    out = {}
    for sub in schema:
        sel = sub.get("selector") or {}
        if "default" in sub:
            out[sub["name"]] = sub["default"]
        elif "boolean" in sel:
            out[sub["name"]] = False
        elif "select" in sel:
            opts = [o["value"] if isinstance(o, dict) else o for o in sel["select"].get("options", [])]
            out[sub["name"]] = "off" if "off" in opts else (opts[0] if opts else "")
        elif sub.get("required"):
            out[sub["name"]] = ""
    return out


def add_mqtt():
    token = access_token()
    status, flow = http("POST", "/api/config/config_entries/flow", body={"handler": "mqtt", "show_advanced_options": False}, token=token)
    last_form = flow
    for _ in range(6):
        if status != 200:
            print(f"mqtt flow failed: {status} {flow}", file=sys.stderr)
            print(f"last form was: {json.dumps(last_form)[:1500]}", file=sys.stderr)
            return 1
        kind = flow.get("type")
        if kind == "create_entry":
            return 0
        if kind == "abort":
            print(f"mqtt flow aborted: {flow.get('reason')}", file=sys.stderr)
            return 0 if flow.get("reason") == "single_instance_allowed" else 1
        if kind == "menu":
            body = {"next_step_id": flow["menu_options"][0]}
        else:
            body = {"broker": "127.0.0.1", "port": 1883}
            # Newer forms keep their extra settings in sections; an empty section takes the defaults.
            for field in flow.get("data_schema") or []:
                if field.get("type") == "expandable":
                    body[field["name"]] = fill_section(field.get("schema") or [])
        last_form = flow
        status, flow = http("POST", f"/api/config/config_entries/flow/{flow['flow_id']}", body=body, token=token)
    print(f"mqtt flow did not finish: {flow}", file=sys.stderr)
    return 1


def wait_state(entity, seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            status, res = http("GET", f"/api/states/{entity}", token=access_token(), timeout=8)
            if status == 200 and res.get("state") not in ("unknown", "unavailable"):
                return 0
        except Exception:
            pass
        time.sleep(3)
    print(f"{entity} never got a state", file=sys.stderr)
    return 1


def service(domain, name, payload):
    status, res = http("POST", f"/api/services/{domain}/{name}", body=payload or {}, token=access_token(), timeout=60)
    text = res if isinstance(res, str) else json.dumps(res)
    print(f"{status} {text[:600]}")
    return 0 if status < 500 else 3


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd = argv[1]
    if cmd == "wait-http":
        return wait_http(int(argv[2]))
    if cmd == "onboard":
        return onboard()
    if cmd == "wait-running":
        return wait_running(int(argv[2]))
    if cmd == "mqtt":
        return add_mqtt()
    if cmd == "wait-state":
        return wait_state(argv[2], int(argv[3]))
    if cmd == "service":
        return service(argv[2], argv[3], json.loads(argv[4]) if len(argv) > 4 else None)
    if cmd == "get":
        status, res = http("GET", argv[2], token=access_token())
        print(status, json.dumps(res)[:800] if not isinstance(res, str) else res[:800])
        return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
